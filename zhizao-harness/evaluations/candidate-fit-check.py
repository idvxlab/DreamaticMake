"""Integration check on disposable copies of two released assemblies.

Run with the CAD interpreter and --out NEW_DIRECTORY --penguin PROJECT --cat PROJECT.
Only the official manufacturer's public catalogue and STEP download go online.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sys
from time import monotonic

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from zhizao import m1, m2_resources as resources, m2_interfaces


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("out","penguin","cat"):
        parser.add_argument("--"+key,type=Path,required=True)
    args=parser.parse_args()
    out=args.out.resolve()
    roots=(args.penguin.resolve(strict=True),args.cat.resolve(strict=True))
    if any(out.is_relative_to(src) for src in roots) or roots[0].name==roots[1].name:
        raise ValueError("Require different sources and a fresh output outside both projects")
    out.mkdir(parents=True,exist_ok=False)
    os.environ["ZHIZAO_LIBRARY"]=str(out/"library")
    stores=[]
    for root in roots:
        if not (root/".m1"/"state.json").is_file():
            raise ValueError("Missing project state")
        stores.append(m1.Store(shutil.copytree(root,out/root.name)))
    summary={"marketplace":False,"physical":False,"projects":[]}
    store=stores[0]
    work={"revision":store.read()["revision"]}

    def call(name,/,**kw):
        result=resources.invoke(store,work,name,kw,standalone=True)
        if "error" in result or result.get("status","ok")!="ok":
            raise RuntimeError((name,result.get("error",result.get("reason"))))
        return result

    def dump(name,value):
        (out/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf-8")

    model="Raspberry Pi Pico"
    rows=call("search",query=model,publisher="Raspberry Pi")["results"]
    docs=[call("read",url=next(r["url"] for r in rows if r["catalog_model"]==m))
          for m in (model,model+" H")]
    links=[next(item for item in doc["links"] if item["kind"]=="step") for doc in docs]
    assert links[0]["url"]==links[1]["url"] and docs[0]["version"]!=docs[1]["version"]
    asset=call("fetch_step",url=links[0]["url"],name=model+" 系列参考模型",version=docs[0]["version"],
               document=docs[0]["version"],applicability="试排",simplifications="款式未核实")
    ident=asset["id"]
    assert asset["reference_only"]
    try:
        m2_interfaces.from_asset(asset)
    except ValueError as exc:
        assert "同系列共用模型" in str(exc)
        summary["binding_rejected"]=str(exc)
    else:
        raise AssertionError("shared model was accepted for binding")
    summary.update(models=[dict(model=d["model"],url=d["url"],version=d["version"]) for d in docs],
                   asset=ident,sha256=asset["step_sha256"],network_receipts=work["tool_history"])
    dump("source.json",summary)
    print("Family model verified, binding denied",ident,flush=True)

    for i,store in enumerate(stores):
        before=(store.meta/"state.json").read_bytes()
        state=store.read()
        report=m1.current(store,state)
        work={"revision":state["revision"],"offline":True,"readonly":True}
        start=monotonic()
        item=call("measure",a="board",candidate=ident)
        trial=item["trial"]
        assert trial["reference_only"] and trial["candidate_sha256"]==asset["step_sha256"]
        assert trial["revision"]==state["revision"]
        assert trial["assembly_sha256"]==sha256((store.folder(state)/"assembly.step").read_bytes()).hexdigest()
        best=trial["poses"][0]
        receipt=work["tool_history"][-1]
        assert len(best["comparison"]["pairs"])==len(report["design"]["parts"])-1
        assert best["pose"]["datum"]["axis"]=="-Z"
        assert best["assessment"]==("whole_part_mismatch" if i else "anchor_changed"),best["assessment"]
        if i:
            assert best["whole_part"]["target_mm"]==[62,29,18]
            assert best["comparison"]["contacts"]==["pad"]
        else:
            assert best["tools"][0]["axial_delta_mm"]==.3 and best["reserve"]["status"]=="within_size"
            # Upper-bound plug overmould on the estimated opening centre.
            # Test the side wall in isolation, then extend to the reference face.
            probes=[]
            for stop in (-35,-26.8):
                bounds=[-48,-4,13.76,stop,7,20.76]
                checked=call("measure",a="board",candidate=ident,probe=bounds,
                             **{key:best["pose"][key] for key in ("rotation","offset")})
                example=checked["trial"]["poses"][0]
                assert example["comparison"]["status"]=="clear"
                probe=example["probe"]
                assert probe["checked_parts"]==16 and probe["status"]=="interference"
                assert "body" in probe["blockers"]
                probes.append(dict(result=probe,receipt=work["tool_history"][-1]))
            dump("conditional-plug.json",dict(project=trial["project"],revision=trial["revision"],
                candidate=ident,assembly_sha256=trial["assembly_sha256"],pose=best["pose"],part="board",
                assumptions="11 × 7 mm 对称包胶中心取内腔上下表面中点，高 17.26 mm。沿 X 轴直入。真实插合轴及包胶长度未知。",probes=probes))
        assert before==(store.meta/"state.json").read_bytes() and store.verify(state)["ok"]
        assert before==(roots[i]/".m1"/"state.json").read_bytes()
        dump(store.base.name+".json",item)
        summary["projects"].append(dict(project=store.base.name,revision=trial["revision"],part=trial["part"],
            seconds=round(monotonic()-start,3),unchanged=True,poses=len(trial["poses"]),
            first=best["assessment"],receipt=receipt))
        dump("verified.json",summary)
        print(store.base.name,best["note"],flush=True)


if __name__=="__main__":
    main()
