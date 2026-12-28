"""Read-only check of the preserved failed project and the isolated DSH continuation."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

import cadquery as cq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from zhizao import m1, m1_completion
from zhizao.m1_store import Store


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def verify():
    root=ROOT/".runs/repair-20261221"
    protocol=read(root/"protocol.json")
    original=ROOT/protocol["source"]/".m1/state.json"
    assert sha(original)==protocol["original"]
    before=read(original)
    before["work"]["offline"]=True
    raw=json.dumps(before,ensure_ascii=False,indent=2).replace("\n","\r\n").encode("utf8")
    assert sha256(raw).hexdigest()==protocol["before_resume"]
    store=Store(root/"blue-whale")
    state=store.read()
    work,old=state["work"],before["work"]
    assert work["requests"]==old["requests"] and work["offline"]
    assert state["revision"]==0 and work["status"]=="blocked"
    assert work["trace"][:protocol["trace"]]==old["trace"]
    assert work["max_builds"]==work["attempt"]==protocol["max_builds"]
    assert not any(t.get("permission")=="network" for t in work["tool_history"][protocol["initial_tools"]:])
    active,report=m1.checked_candidate(store,state)
    steps=[r for r in work["trace"] if r["action"]=="inspect_step"]
    assert len(steps)==8 and active.name==steps[-1]["stage"]
    assert all(s["errors"]==[] for s in (steps[3],steps[5],steps[6],steps[7]))
    assert steps[4]["errors"]
    results={}
    for n in (3,4,6,7,8):
        path=store.meta/("rejected" if n==3 else "staging")/steps[n-1]["stage"]
        r=read(path/"engineering.json")
        design=r["design"]
        assert m1.digest(design)==steps[n-1]["design"]
        if n==3:
            start=design
        else:
            m1_completion.protect_repair(start,design)
        if n==4:
            assert {p["id"]:p["code"] for p in start["parts"]}=={p["id"]:p["code"] for p in design["parts"]}
        step=path/"assembly.step"
        assert sha(step)==r["motion"]["source_sha256"]
        world={name.rsplit("/",1)[-1]:obj.moved(loc) for obj,name,loc,_ in cq.Assembly.load(str(step))}
        a,b=world["back"],world["servo"]
        mm3=sum(shape.Volume() for shape in a.intersect(b).Solids())
        mm=a.distance(b)
        if n==3:
            assert abs(mm3-4.46229335)<1e-6
        else:
            assert mm3<=1e-6 and abs(mm-2.074833476)<1e-5
        results[n]={"stage":path.name,"step":sha(step),"clearance_mm":mm,"overlap_mm3":mm3,
                    "servo_offset_mm":next(p["offset"] for p in design["parts"] if p["id"]=="servo"),
                    "checks":dict(Counter(c["status"] for c in r["checks"]))}
    assert report["systems"]["firmware"]["compile"]["status"]=="pass"
    for pid,receipt in report["systems"]["prints"].items():
        assert receipt["slice_status"]=="pass" and sha(active/(pid+".stl"))==receipt["source_sha256"]
        assert sha(active/receipt["print_stl"])==receipt["stl_sha256"]
    delta={k:work["metrics"]["tokens"][k]-old["metrics"]["tokens"].get(k,0) for k in work["metrics"]["tokens"]}
    return {"revision":state["revision"],"outcome":work["status"],"builds":results,
            "continuation_calls":work["metrics"]["calls"]-old["metrics"]["calls"],
            "continuation_s":work["metrics"]["elapsed_s"],"tokens":delta,
            "resources":[t["name"] for t in work["tool_history"][protocol["initial_tools"]:]],
            "remaining":[i["id"] for i in work["plan"] if i["status"]!="done"]}


if __name__=="__main__":
    print(json.dumps(verify(),ensure_ascii=False,indent=2))
