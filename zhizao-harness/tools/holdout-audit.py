"""Read back delivery geometry and user-visible state for the registered blind tour."""
from hashlib import sha256
import json
import math
from pathlib import Path
import sys

import cadquery as cq


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def bsize(s):
    b = s.BoundingBox()
    return [round(x,4) for x in (b.xlen,b.ylen,b.zlen)]


def cylinders(s):
    result = []
    for face in s.Faces():
        if face.geomType() == "CYLINDER":
            surface = face._geomAdaptor()
            direction = surface.Axis().Direction().Coord()
            if abs(direction[2]) > .99999:
                x,y,_ = surface.Axis().Location().Coord()
                result.append([round(x,4),round(y,4),round(2*surface.Radius(),4),round(face.BoundingBox().zlen,4)])
    return sorted(result)


def inspect(folder, prefix=""):
    rows = read(folder/(prefix+"tour.json"))
    turns = [r for r in rows if r["label"].startswith("turn")]
    metrics = [r["response"].get("metrics") or r["lastEvent"].get("metrics") or {} for r in turns]
    result = {"case":folder.name, "turns":[r["response"].get("status") for r in turns],
              "calls":sum(m.get("calls",0) for m in metrics),
              "inputTokens":sum((m.get("usage") or {}).get("input_tokens",0)
                                 + (m.get("repair",{}).get("usage") or {}).get("input_tokens",0) for m in metrics),
              "turnWallSeconds":round(sum(t["wallS"] for t in turns),3)}
    state = next(r["response"] for r in rows if r["label"]=="status")
    result["revision"] = state.get("revision",0)
    result["messages"] = [{k:r["response"][k] for k in ("status","message","note","answer","question","next_step")
                            if k in r["response"]} for r in turns]
    if not state.get("delivery"):
        return result
    out = folder/state["delivery"]
    mf = read(out/"manifest.json")
    report = read(folder/(prefix+"browser.json"))
    result["verify"] = next(r["response"] for r in rows if r["label"]=="verify")["status"]
    result["browser"] = json.loads(report["stdout"]) if report["exitCode"]==0 else report["error"]
    result["kind"],result["params"] = mf["kind"], mf["params"] if mf["kind"]!="recipe" else {"name":mf["params"]["name"]}
    result["printFiles"] = list(mf["artifacts"]["parts"])
    result["pendingPurchase"] = sum(r["remaining_qty"] for r in mf["bom"] if r.get("mode")=="buy")
    solids = cq.importers.importStep(str(out/mf["artifacts"]["assembly"])).solids().vals()
    result["solids"] = [bsize(s) for s in solids]
    if folder.name=="guide-pin" and result["solids"].count([22,18,12]) and result["solids"].count([8,8,22]):
        pin = solids[result["solids"].index([8,8,22])]
        block = solids[result["solids"].index([22,18,12])]
        bb,bp = block.BoundingBox(),pin.BoundingBox()
        result["holeAndPin"] = {"verticalCylinders":cylinders(block),"inserted":round(bb.zmax-bp.zmin,4),
                                 "exposed":round(bp.zmax-bb.zmax,4),"overlapVolume":round(pin.intersect(block).Volume(),5),
                                 "centerOffsetXY":round(math.hypot((bb.xmin+bb.xmax-bp.xmin-bp.xmax)/2,
                                                                   (bb.ymin+bb.ymax-bp.ymin-bp.ymax)/2),4)}
        if prefix=="recheck-":
            # Recompute the originally generated design locally. The DSH user
            # tour itself has already run, with no spec injected into the model.
            sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
            from zhizao.recipe import build_recipe
            cad = build_recipe(read(out/"recipe.json"),folder/"geometry-recheck")
            result["recomputedClearance"]=[c for c in cad["checks"] if "装入路径" in c["name"]]
    if folder.name=="ambiguous-mount":
        result["actualHoles"] = cylinders(solids[0])
    if folder.name=="inventory-after-print" and prefix!="first-turn-":
        result["printingProgress"] = state.get("completed")
        baseline = turns[0]["response"].get("delivery")
        if prefix=="recheck-":
            baseline = read(folder/"recovery-tour.json")[0]["response"]["delivery"]
        first = folder/baseline
        previous = read(first/"manifest.json")
        def hashes(directory,manifest):
            return {k:sha256((directory/file["stl"]).read_bytes()).hexdigest() for k,file in manifest["artifacts"]["parts"].items()}
        result["sameMeshes"] = hashes(first,previous)==hashes(out,mf)
        result["remainingBefore"] = {r["id"]:r["remaining_qty"] for r in previous["bom"] if r.get("mode")=="buy"}
        result["remainingAfter"] = {r["id"]:r["remaining_qty"] for r in mf["bom"] if r.get("mode")=="buy"}
    return result


if __name__=="__main__":
    root=Path(sys.argv[1])
    results=[inspect(f.parent) for f in sorted(root.glob("*/tour.json"))]
    for path in sorted(root.glob("*/recovery-tour.json")):
        r=inspect(path.parent,"recovery-")
        r["case"]+=" (supplemental recovery)"
        results.append(r)
    for pattern,prefix,label in (("*/recheck-tour.json","recheck-","post-fix"),
                                 ("fresh-first-turn/*/first-turn-tour.json","first-turn-","fresh first-turn replay")):
        for path in sorted(root.glob(pattern)):
            r=inspect(path.parent,prefix)
            r["case"]+=f" ({label})"
            results.append(r)
    (root/"audit.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
    for r in results:
        print(r["case"],r["turns"],r["calls"],r["turnWallSeconds"],r.get("verify"))
