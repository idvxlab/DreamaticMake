"""Offline integration check for a previously blocked bill and its autonomous revision.

Usage: python evaluations/seat-repair-audit.py RUN_ROOT OUTPUT
RUN_ROOT contains entry-acceptance, seat-repair, and seat-release. OUTPUT must be new.
The planner here replays the recorded design and the two changed bill rows only.
No live model, web lookup or message to the original project occurs during the replay.
"""
from collections import Counter
from copy import deepcopy
from csv import reader
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from shutil import copytree, ignore_patterns
import sys
from time import monotonic
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zhizao import m1, m1_seat_guard


def state_hash(directory):
    return sha256((directory/".m1/state.json").read_bytes()).hexdigest()


def read(directory, rev):
    store=m1.Store(directory)
    state=store.read()
    assert state["revision"]==rev
    return store,state,m1.current(store,state),store.folder(state)


def main(root, output):
    started=monotonic()
    protocol=json.loads((root/"seat-repair/protocol.json").read_bytes())
    original=Path(protocol["source"]).resolve()
    live=root/"seat-repair"/original.name
    packet=root/"seat-release"/original.name
    assert original==root/"entry-acceptance"/original.name
    assert not any(output==p or p in output.parents for p in (original,live,packet))
    old,first,base,_=read(original,21)
    _,prior=m1.checked_candidate(old,first,allow_reference=True)
    assert any(t["id"]=="head_seat/23" for t in prior["integration"]["design_tasks"])
    _,model,second,folder=read(live,22)
    run=json.loads((folder/"run.json").read_bytes())
    metrics=run["metrics"]
    assert metrics["calls"]==5 and metrics["builds"]==1
    assert metrics["cad_views"][-1]["source_sha256"]==sha256((folder/"assembly.step").read_bytes()).hexdigest()
    assert base["design"]["parts"]==second["design"]["parts"]
    before={p:state_hash(p) for p in (original,live,packet)}
    assert before[original]==protocol["original_state"]
    output.mkdir(parents=True)
    copy=output/original.name
    copytree(original,copy,ignore=ignore_patterns("writer.lock"))
    assert state_hash(copy)==before[original]
    rows=model["purchase"]["items"]
    def revision(index):
        return dict(line=index if index==10 else 0,**{k:v for k,v in rows[index-1].items() if k!="query"})
    calls=[]
    source=first["work"]["source_items"]
    target=deepcopy(second["design"])
    # The unchanged rules are already on the inherited draft.
    target["rules"]=[]
    actions=[dict(action="source",purchase_mode="update",purchases=[revision(10),revision(17)]),
             dict(action="build",**target),dict(action="publish")]
    def recorded(payload):
        assert payload["offline"]
        if len(calls)>=len(actions):
            raise AssertionError(str(payload.get("observations",[]))[-750:])
        step=actions[len(calls)]
        action=step["action"]
        assert action in payload["operations"], (action,payload["operations"],str(payload.get("observations",[]))[-500:])
        calls.append(dict(action=action,lines=len(payload["current_purchase"])))
        return dict(step,message="离线回放已记录的改稿，供回归验证"),{}
    result=m1.execute(copy,"ask",protocol["prompt"],expected=21,request_id="replay-seat",planner=recorded)
    assert result["status"]=="published", (result["status"],result.get("message"))
    _,state,report,dest=read(copy,22)
    assert report.get("seat_guard") and not report["integration"]["design_tasks"]
    assert report["design"]==second["design"]
    actual=state["purchase"]["items"]
    assert len(actual)==17 and len(source)==16
    assert [i+1 for i,row in enumerate(source) if row!=actual[i]]==[10]
    assert "加工后" not in actual[16]["query"]
    assert [c["lines"] for c in calls]==[16,17,17]
    scratch=dict(project=report["project"],revision=21,source_items=actual)
    m1_seat_guard.remember(scratch,prior)
    assert sorted(r["count"] for r in scratch["seat_guard"]["groups"].values())==[2,4]
    assert not m1_seat_guard.pending(scratch,report,items=actual)
    assert m1_seat_guard.pending(scratch,report,items=source)
    summary=verify(packet,second,folder)
    assert all(before[p]==state_hash(p) for p in before)
    summary.update(original_state_unchanged=True,model_run=metrics,project=original.name,
                   replay=dict(calls=calls,unchanged_rows=15,stale_bill_rejected=True,
                               model_calls=0,held_groups=[2,4],path=str(dest.relative_to(output))),
                   seconds=round(monotonic()-started,3))
    (output/"audit.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(summary["replay"],summary["seconds"])


def verify(packet,second,folder):
    store,state,report,dest=read(packet,23)
    assert report["design"]==second["design"]
    assembly=(folder/"assembly.step").read_bytes()
    assert assembly==(dest/"assembly.step").read_bytes()
    preservation=report["appearance"]["preservation"]
    assert preservation["revision"]==21 and preservation["status"]=="pass" and not preservation["changed"]
    assert len(preservation["views"])==4 and all(c["status"]=="pass" for c in report["appearance"]["checks"])
    motion=report["motion_preservation"]
    assert motion["status"]=="pass" and motion["revision"]==16
    assert report["systems"]["firmware"]["compile"]["status"]=="pass"
    with ZipFile(dest/"trial.zip") as z:
        assert not z.testzip() and z.read("assembly.step")==assembly
        data=json.loads(z.read("workshop.json"))
        guide=z.read("workshop.md").decode()
        bill=list(reader(StringIO(z.read("purchase.csv").decode("utf-8-sig"))))[1:]
        assert sum(n.endswith("/print.stl") for n in z.namelist())==10
        assert sum(n.endswith("/fit.stl") for n in z.namelist())==6
    groups={g["mate"]:g for g in data["fasteners"]["groups"]}
    assert all(groups[i]["status"]=="pass" for i in (13,22,23))
    assert [(groups[i]["line"],groups[i]["count"]) for i in (22,23)]==[(10,4),(17,2)]
    assert [h["head_seat"]["edge_margin_mm"] for h in groups[23]["holes"]]==[.2,.2]
    finish=groups[23]["head_processing"]
    assert finish["status"]=="pass" and [h["radial_cover_mm"] for h in finish["holes"]]==[.3,.3]
    assert len(bill)==17 and "4.4 mm" in bill[-1][11] and "3.6" not in bill[-1][11] and "3.5～3.6 mm" in bill[-1][12]
    query=m1.view(store,state)["purchase"]["items"][-1]["next_query"]
    assert all(s not in query for s in ("3.5","3.6","加工后"))
    assert any("不能直接安装毛坯" in s and s in guide for s in data["blockers"])
    holds=[i for i,s in enumerate(data["walkthrough"]["steps"],1) if s.get("hold") and "先验收加工件" in s["action"]]
    assert holds==[3,4]
    # The shared ZIP deliberately omits the working copy's sourcing records.
    shopping=json.loads((dest/"workshop.json").read_bytes())["buy"]
    assert data["physical_status"]=="untested" and all(r["status"]!="verified" for r in shopping)
    assert len(shopping)==len(bill) and all(r[4]=="待核对" for r in bill)
    return dict(revision=23,release=str(dest.relative_to(packet)),sha256=sha256(assembly).hexdigest(),
                unchanged_step=True,appearance=preservation["revision"],motion=motion["revision"],
                checks=Counter(x["status"] for x in report["checks"]),physical=data["physical_status"],
                purchase=Counter(x["status"] for x in shopping),next_query=query,holds=holds)


if __name__=="__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[1:]))
