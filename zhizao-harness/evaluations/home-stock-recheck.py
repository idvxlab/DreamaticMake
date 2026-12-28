"""Offline inspection of the exact paused household-tools draft. Never publish."""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import time
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from zhizao import m1, m1_fabrication, m1_seat_guard


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def check(condition,reason):
    if not condition:
        raise ValueError(reason)


def main(run,output):
    start=time.monotonic()
    case=run/"home-choice"
    protocol=json.loads((case/"protocol.json").read_bytes())
    project=case/"flipper-1221"
    store=m1.Store(project)
    initial=digest(project/".m1/state.json")
    seed=run/"entry-acceptance/flipper-1221/.m1/state.json"
    check(digest(seed)==protocol["original_state"],"seed changed")
    state=store.read()
    work=state["work"]
    check(state["revision"]==protocol["revision"]==21 and work["status"]=="paused"
          and work["requests"][-1]==protocol["prompt"] and work["offline"],"unexpected run")
    previous,original=m1.checked_candidate(store,state,allow_reference=True)
    check(original["design"]==work["draft"] and store.verify(state)["ok"],"invalid draft or published base")
    check(not original["trial"]["available"] and any(t["id"].startswith("head_seat/")
          for t in original["integration"]["design_tasks"]),"unexpected prior result")
    check(not output.is_relative_to(project),"keep the audit outside the source")
    output.mkdir(parents=True,exist_ok=False)
    stage=output/"candidate"
    stage.mkdir()
    bill=deepcopy(work["source_items"])
    active=m1.current(store,state)
    work["checker_revision"]=m1._CHECKER_REVISION
    # simulate writes only to this new directory. No planner, session, save or release calls.
    report=m1.simulate(store,state,active,deepcopy(work["draft"]),stage)
    check(work["source_items"]==bill and original["design"]==report["design"],"input drift")
    check(digest(project/".m1/state.json")==initial and digest(seed)==protocol["original_state"]
          and m1.checked_candidate(store,store.read(),allow_reference=True)[1]==original,"source changed")
    gaps=report["integration"]["gaps"]
    print("gaps",gaps,"tasks",report["integration"].get("design_tasks"),"trial",report["trial"].get("reasons"),flush=True)
    check(not m1.failures(report) and not gaps and not report["integration"].get("design_tasks")
          and not report.get("assembly_tasks") and not m1_fabrication.tasks(work,report)
          and not m1_seat_guard.pending(work,report,items=bill),"unresolved engineering conflicts")
    check(report["appearance"]["preservation"]["status"]==report["motion_preservation"]["status"]=="pass"
          and report["systems"]["firmware"]["compile"]["status"]=="pass","preservation or compile")
    check(report["trial"]["available"],"trial not available")
    workshop=json.loads((stage/"workshop.json").read_bytes())
    groups=workshop["fasteners"]["groups"]
    servo,=[g for g in groups if g["line"]==17]
    check(sorted((g["line"],g["count"]) for g in groups if g["line"])==[(10,4),(11,2),(17,2)]
          and all(g["status"]==("pass" if g["line"] else "none") for g in groups),"fastener groups")
    limits=servo["stock_limits"]
    check(limits["status"]=="pass" and [h["radial_cover_mm"] for h in limits["holes"]]==[.30,.30]
          and all(h["lower"]==h["upper"]=="pass" for h in limits["holes"]),"head bounds")
    row=workshop["buy"][16]
    check(row["stock_fit_note"] and not row.get("processing_note") and row["status"]=="pending","purchase state")
    check(workshop["physical_status"]=="untested","invalid test state")
    view=output/"zip-view"
    view.mkdir()
    with ZipFile(stage/"trial.zip") as z:
        check(z.testzip() is None and z.read("assembly.step")== (stage/"assembly.step").read_bytes(),"zip or STEP")
        hashes=json.loads(z.read("checksums.json"))["sha256"]
        check(set(hashes)==set(z.namelist())-{"checksums.json"}
              and all(sha256(z.read(name)).hexdigest()==h for name,h in hashes.items()),"package integrity")
        check(any("无源触点" in line and "常开自复位" in line for line in
                  z.read("purchase.csv").decode("utf-8-sig").splitlines() if line.startswith("3,")),
              "missing switch interface")
        for name in ("workshop.json","preview.html","purchase.csv","workshop.md"):
            (view/name).write_bytes(z.read(name))
        exported=json.loads(z.read("workshop.json"))
        steps=exported["walkthrough"]["steps"]
        check(exported["walkthrough"]==workshop["walkthrough"] and
              all("先核对成品" in steps[i]["action"] and "清单第 17 项" in steps[i]["action"] for i in (2,3)),
              "guide steps")
        line=next(s for s in z.read("purchase.csv").decode("utf-8-sig").splitlines() if row["name"] in s)
        check(all(t in line for t in ("头部直径≥3.5 mm","头部直径≤3.6 mm","头部高度≤1.6 mm"))
              and not any(t in line for t in ("毛坯核对","头部直径=3.6","头部高度=1.6","加工后头径")),"CSV limits")
        mesh=[n for n in z.namelist() if n.endswith(".stl")]
        check(sum(n.startswith("print/") for n in mesh)==10 and sum(n.startswith("samples/") for n in mesh)==6,
              "print or trial meshes missing")
    info={"mode":"Offline deterministic review of an unchanged draft. No planner or publication.",
          "project":store.base.name,"base":state["revision"],"paused_state":initial,"seed":protocol["original_state"],
          "draft":digest(previous/"design.json"),"reviewed_design":digest(stage/"design.json"),
          "checker":m1._CHECKER_REVISION,"original_checker":store.read()["work"]["checker_revision"],
          "statuses":Counter(c["status"] for c in report["checks"]),"purchase":Counter(r["status"] for r in workshop["buy"]),
          "physical":workshop["physical_status"],"tests":len(workshop["tests"]),"meshes":mesh,
          "appearance":report["appearance"]["preservation"]["revision"],"motion":report["motion_preservation"]["revision"],
          "head_limits":limits,"criteria":row["criteria"],"seat":row.get("seat_note"),
          "steps":len(steps),"zip":digest(stage/"trial.zip"),"step":digest(stage/"assembly.step"),
          "seconds":round(time.monotonic()-start,3)}
    (output/"audit.json").write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({k:info[k] for k in ("base","statuses","purchase","physical","tests","steps","seconds")},ensure_ascii=False))


if __name__=="__main__":
    main(*(Path(v).resolve() for v in sys.argv[1:]))
