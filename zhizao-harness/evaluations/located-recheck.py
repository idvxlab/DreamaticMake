"""Offline, hypothetical measurements in a temporary copy of flipper-1221.

Only the harness computes target diameters. The two specific CAD expressions in
the fixture act as a deterministic planner substitute, not as a product feature.
No measured fact, modified CAD, trial, candidate or order is committed.
"""
from pathlib import Path
from copy import deepcopy
from hashlib import sha256
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import json,shutil,sys,time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from zhizao import m1, m1_integration as integration, m1_located, m2_interfaces, m1_completion
from zhizao.m1_rules import digest
BASE=ROOT/".runs/coordination-1222"


def check(ok,message):
    if not ok:
        raise RuntimeError(str(message))


def arms(records):
    return {k[1]:v for k,v in m1_located._seats(records,"servo").items() if k[0]=="shaft_diameter"}


def fixture(draft,action):
    decision=deepcopy(draft)
    decision["rules"]=[]
    values=(action["measured_mm"],action["printed_target_mm"])
    for pid,old,new in (("servo","circle(5.9)",values[0]),("body","circle(6.5)",values[1])):
        p=next(p for p in decision["parts"] if p["id"]==pid)
        check(p["code"].count(old)==1,"CAD fixture has changed")
        p["code"]=p["code"].replace(old,f"circle({new/2:g})")
    pair=decision["mates"][action["mate"]]
    check((pair["a"],pair["b"])==("servo","body"),"wrong peer")
    pair.update(diameter_a=values[0],diameter_b=values[1])
    return decision


def main(dest):
    started=time.monotonic()
    dest.mkdir(parents=True,exist_ok=False)
    original=m1.Store(BASE/"home-choice"/"flipper-1221")
    before=original.path.read_bytes()
    state=original.read()
    check(state["revision"]==21 and state["work"]["offline"] and state["work"]["status"]=="paused" and
          original.verify(state)["ok"] and not m2_interfaces.pins(original),"unexpected initial project")
    info=dict(project=original.base.name,base=21,candidate=22,part="servo",state_hash=sha256(before).hexdigest(),
              note="假设读数，仅验证系统。测试脚本代填两处 CAD 表达式。未使用真实模型、商家或实物，没有发布。",
              checker=m1._CHECKER_REVISION,synthetic=True,model_calls=0)
    with TemporaryDirectory() as root:
        path=Path(root)/original.base.name
        shutil.copytree(original.base,path)
        store=m1.Store(path)
        state=store.read()
        active=m1.current(store,state)
        work=state["work"]
        check(active["revision"]==21 and store.verify(state)["ok"],"copy changed")
        view=m1._engineering_view(active)["integration"]
        refs=next(s["fit_references"] for s in view["slots"] if s["part"]=="servo")
        check(len([r for r in refs if r["key"]=="shaft_diameter" and r["locatable"]])==2,"form")
        info.update(baseline=arms(active),references=refs,release=state["history"][-1]["sha256"])
        data=dict(part="servo",release=info["release"],previous="",readings={},operator="isolated-test",
                  text="仅测试用的模拟轴颈和输出轴读数，不是实物数据。",
                  locations=[dict(peer=p,key="shaft_diameter",axis="y",value=v)
                             for p,v in [("body","12.00"),("horn","4.800")]])
        response=m2_interfaces.measure(store,data,21)
        work["decision_pins"]=response["pins"]
        work["checker_revision"]=m1._CHECKER_REVISION
        context=integration.context(work,active)
        action,=context["located_fits"]
        check(action["printed_target_mm"]==13.2 and action["diametral_clearance_mm"]==1.2,action)
        info["plan"]=action
        draft=deepcopy(work["draft"])
        before_checks=[]
        rows=m1_located.compare("servo",context["sizing"]["servo"]["locations"],active,before_checks,[])
        check([r["status"] for r in rows]==["fail","pass"] and len(before_checks)==1,rows)
        info.update(old_rows=rows,old_gaps=before_checks)
        # The first candidate retains the old geometry. The receipt must
        # block trial output even if the unchanged solids still fit each other.
        trial1=store.stage()
        first=m1.simulate(store,deepcopy(state),active,deepcopy(draft),trial1)
        problems=first["integration"]["gaps"]
        check(any("servo 与 body" in g and "STEP" in g for g in problems) and
              not first["trial"]["available"] and not (trial1/"trial.zip").exists(),problems)
        info.update(first_build_gaps=problems,first_trial=False)
        observation={k:first[k] for k in ("checks","integration","measurements")}
        integration.observe(work,observation)
        retry=m1_completion.assess(work,observation)
        next_action,=integration.context(work,active)["located_fits"]
        check(retry["state"]=="repair" and retry["design_tasks"][0]["parts"]==["servo","body"]
              and next_action==action,"no scoped repair after first build")
        info.update(retry=retry["state"],repair_tasks=retry["design_tasks"])
        print("unchanged blocked",problems,flush=True)
        decision=fixture(draft,next_action)
        candidate=m1.proposal(work,active,decision,False)
        check(candidate["mates"]==decision["mates"],"prior mates were not reconciled")
        m1_completion.protect_repair(work["repair_scope"],candidate,
            resize=integration.resize_targets(work),defer_paths=True)
        work["draft"]=candidate
        stage=store.stage()
        report=m1.simulate(store,state,active,candidate,stage)
        slot=next(s for s in report["integration"]["slots"] if s["part"]=="servo")
        after=arms(report)
        check(after["horn"]==info["baseline"]["horn"],"horn fit drift")
        check(after["body"]==dict(info["baseline"]["body"],diameter_mm=12,peer_diameter_mm=13.2),after)
        check([r["status"] for r in slot["mounting"]]==["pass","pass"],slot["mounting"])
        observation={k:report[k] for k in ("checks","integration","measurements")}
        integration.observe(work,observation)
        complete=m1_completion.assess(work,observation)
        check(complete["state"]=="review" and not integration.context(work,active).get("located_fits"),
              "resolved task did not close")
        info.update(next_state=complete["state"])
        info.update(after=after,rows=slot["mounting"],gaps=report["integration"]["gaps"],
                    failures=m1.failures(report),trial=report["trial"]["available"],
                    physical=report.get("workshop",{}).get("physical_status"),
                    appearance=(report.get("appearance",{}).get("preservation") or {}).get("revision"),
                    motion=(report.get("motion_preservation") or {}).get("revision"),
                    checkout=report["integration"]["recheck"].get("servo",{}),
                    checks={s:sum(c["status"]==s for c in report["checks"]) for s in ("pass","fail","pending")},
                    stage_design=digest(candidate),step=sha256((stage/"assembly.step").read_bytes()).hexdigest())
        print("second",info["checks"],info["gaps"],info["failures"],info["trial"],report["trial"].get("reasons"),flush=True)
        if not info["trial"]:
            from zhizao import m6_trial
            print("workshop",report.get("workshop",{}).get("status"),
                  "slices",[(k,p.get("slice_status")) for k,p in report["systems"]["prints"].items()],
                  "electrical",report["systems"].get("status"),flush=True)
            if not m6_trial._validate(report,work,not info["gaps"] and not info["failures"]):
                m6_trial._pack(stage,report)
        check(not info["gaps"] and not info["failures"] and info["trial"],"second build")
        with ZipFile(stage/"trial.zip") as bundle:
            files=json.loads(bundle.read("checksums.json"))["sha256"]
            check(set(files)==set(bundle.namelist())-{"checksums.json"} and
                  all(sha256(bundle.read(n)).hexdigest()==h for n,h in files.items()),"checksums")
            book=json.loads(bundle.read("workshop.json"))
            parts=book["installation"]["slots"]
            shared=next(s for s in parts if s["part"]=="servo")
            check([r["mm"] for r in shared["reference"]["locations"]]==[12,4.8],"missing measurements")
            for value in (data["operator"],data["text"],response["interface"]["binding"]):
                check(not any(value.encode() in bundle.read(f) for f in files),"private annotation exported")
            info.update(zip_files=len(files),physical=book["physical_status"],
                        recheck_samples=[t["id"] for t in book["tests"] if
                                t["id"].startswith("sample/") and "servo" in t.get("review_sources",[])])
            check(info["recheck_samples"] and info["physical"]=="untested","trial was promoted")
            info["guide_lines"]=[s for s in bundle.read("workshop.md").decode().splitlines()
                                if "操作者实测" in s and "STEP 读回" in s]
            check(len(info["guide_lines"])==2,"operator guide is incomplete")
        check(store.read()["revision"]==21 and store.verify(state)["ok"],"unexpected publication")
    info.update(unchanged=before==original.path.read_bytes() and not m2_interfaces.pins(original),
                seconds=round(time.monotonic()-started,3))
    check(info["unchanged"],"source mutation")
    (dest/"audit.json").write_text(json.dumps(info,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    print(dest,info["seconds"])


if __name__=="__main__":
    main(BASE/sys.argv[1])
