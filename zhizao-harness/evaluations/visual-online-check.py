"""Validate a newly activated order up to the first real browser observation.

No mock listings, writeback, network or model calls. Rows after the first are
checked individually against the same project generation, never marked done.
"""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from zhizao import m1, m2_visual_agent, m2_visual_receipt, m2_purchase, m2_order

spec=importlib.util.spec_from_file_location("visual_review",ROOT/"tools"/"visual-review.py")
host=importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


def forbidden(*args,**kwargs):
    raise AssertionError("No live decision expected")


def check(folder, revision, sheet_id, indices):
    store=m1.Store(folder)
    state=store.read()
    active=m1.current(store,state)
    record=state["purchase"]
    assert m2_order.from_offline(record,active)
    assert record["platforms"]==["JD"] and not record["offline"]
    assert state["purchase_archive"][-1]["offline"]
    assert state["purchase_archive"][-1]["items"]==record["items"]
    sheet=m2_purchase.view(store,state,active)[1]
    assert sheet["id"]==sheet_id
    with contextlib.redirect_stdout(io.StringIO()):
        batch=host.Batch(store,revision,sheet_id,indices,18,forbidden,None)
        first,_,_=batch.next_row()
    assert [r[0] for r in batch.rows]==indices
    tasks=[]
    for i,part,query,_ in batch.rows:
        task=m2_visual_agent.VisualTask.from_purchase(store,revision=revision,sheet_id=sheet_id,
            part=part or None,row_index=None if part else i,environment="JD",
            decide=forbidden,retain=True,check=batch.guard)
        assert task.goal["query"]==query and m2_visual_receipt.Pending(store,task).index==i
        tasks.append(dict(line=i+1,part=part or "",name=sheet["items"][i]["name"],
                          scope=task.scope,goal=task.goal))
    assert len({row["scope"] for row in tasks})==len(tasks) and tasks[0]["scope"]==first.scope
    assert not batch.attempted and not batch.versions and store.read()==state
    return dict(revision=revision,issued=record["offline_origin"]["sheet"],working=sheet_id,
                rows=tasks,attempted=0,candidates=0,observations=0)


if __name__=="__main__":
    print(json.dumps(check(Path(sys.argv[1]),int(sys.argv[2]),sys.argv[3],json.loads(sys.argv[4])),ensure_ascii=False))
