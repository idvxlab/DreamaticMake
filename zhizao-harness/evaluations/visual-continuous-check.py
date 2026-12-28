"""Check a long JD queue on a disposable, released offline project.

The published BOM and its bindings are real. Clock, public screens and model
answers are simulated. No private browser state, network access or vendor facts.
"""
from contextlib import ExitStack
from datetime import timedelta
from hashlib import sha256
import argparse
import json
from pathlib import Path
from shutil import copytree
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"tests")]
from test_m2_visual_agent import choice
from test_supervised_visual import live,screen
from tools import visual_loopback as bridge
from zhizao import m1,m2_purchase,m2_visual_receipt as receipt


def simulate(source,seconds):
    if not 1<=seconds<360:
        raise ValueError("每行模拟时间需小于空闲上限")
    started=monotonic()
    raw=(source/".m1/state.json").read_bytes()
    original=json.loads(raw)
    rev=original["revision"]
    assert rev>0 and original["purchase"].get("offline") is True and original["purchase"]["revision"]==rev
    assert not original.get("purchase_job") and not original.get("work")
    folder=(source/original["active"]).resolve(strict=True)
    assert folder.parent==source/"deliveries" and folder.name.startswith(f"r{rev:03d}-")
    wall=receipt._now()
    now=0
    records=[]
    with ExitStack() as cleanup:
        home=cleanup.enter_context(TemporaryDirectory())
        cleanup.enter_context(patch("socket.socket.connect",side_effect=AssertionError("offline")))
        cleanup.enter_context(patch("subprocess.Popen",side_effect=AssertionError("no external process")))
        store=m1.Store(Path(home)/source.name)
        store.path.write_bytes(raw)
        copytree(folder,store.base/original["active"])
        assert store.verify(store.read())["ok"]
        active=m1.current(store,store.read())
        def view():
            return m2_purchase.view(store,store.read(),active)[1]
        original_sheet=view()
        result=m1.execute(store.base,"purchase_visual_online",original_sheet["id"],rev,"evaluation-continuous")
        assert result["status"]=="prepared"
        snapshot=store.path.read_bytes()
        sheet=view()
        items=sheet["items"]
        count=len(items)
        assert 2<=count<=64
        assert store.read()["purchase"]["items"]==original["purchase"]["items"]
        cleanup.enter_context(patch.object(bridge,"monotonic",side_effect=lambda:now))
        cleanup.enter_context(patch.object(receipt,"_now",side_effect=lambda:wall+timedelta(seconds=now)))
        cleanup.enter_context(patch.object(live,"datetime")).now.side_effect=lambda tz:receipt._now()
        cleanup.enter_context(patch.object(live,"log"))
        # A synthetic package mass is deliberately insufficient to approve a part.
        def decide(*args,**kwargs):
            return choice("read_section",variant=variant),{}
        batch=live.Batch(store,rev,sheet["id"],list(range(count)),1,decide,None)
        assert len(batch.rows)==count
        task,review,confirm=batch.next_row()
        session=bridge.Session(task,review,confirm=confirm,batch=batch,continuous=True)
        cleanup.callback(session.close)
        code,reply=session.dispatch("/pair",None,dict(nonce=session.nonce))
        assert code==200
        end=session.deadline
        keys=set()
        for pos,(index,part,query,_) in enumerate(batch.rows,1):
            assert reply["batch"]==dict(count=count,position=pos,minutes=bridge._batch_minutes(count))
            assert reply["key"] not in keys and session.deadline==end and session.review.serial==0
            keys.add(reply["key"])
            auth="Bearer "+reply["key"]
            assert reply["query"]==query==(items[index].get("next_query") or items[index]["query"])
            assert session.task._visual_target["line"]==index+1
            assert session.task._source["part"]==(part or None)
            def post(path,payload):
                timeout=monotonic()+15
                while monotonic()<timeout:
                    code,data=session.dispatch(path,auth,payload)
                    assert code==200,(pos,path,code)
                    if data["status"]!="pending":
                        return data
                    path,payload="/poll",{}
                raise TimeoutError(path)
            now+=seconds
            assert not session.expired(),(pos,now,end)
            variant=f"试验款甲{pos}号"
            other=f"试验款乙{pos}号"
            table=dict(title="隔离试验 "+variant,link=f"https://item.jd.com/{3010+index}.html",
                       options=[variant,other],selected=variant,
                       sections=[dict(heading=v,lines=[f"重量：{n}g",f"包装数量：{n}件"])
                                 for n,v in enumerate((variant,other),1)])
            act=post("/step",dict(screen(0),table=table))
            assert act["status"]=="proposal" and act["command"]["action"]=="read_section",(pos,act["status"])
            challenge=post("/step",dict(serial=1,version=act["command"]["version"],result="applied",table=table))
            assert challenge.pop("status")=="confirm"
            out=post("/confirm",dict(challenge,table=table))
            assert out.get("retained") is True
            current=view()
            candidate=current["items"][index]["visual_review"]
            assert candidate["version"]==batch.versions[str(index)]
            assert candidate["variant"]==variant and candidate["review"]["status"]=="blocked"
            assert all(not r.get("study") for r in current["items"])
            records.append(dict(line=index+1,part=part or "",name=items[index]["name"],second=now,
                          active=sum("visual_review" in r for r in current["items"]),
                          archived=sum("visual_history" in r for r in current["items"])))
            if pos<count:
                reply=post("/next",dict(nonce=out["next"]))
            else:
                assert session.finished and "next" not in out
        assert len(batch.versions)==count and store.path.read_bytes()==snapshot
        by_line={r["line"]:r for r in records}
        for line,item in enumerate(view()["items"],1):
            old=now-by_line[line]["second"]>=900
            assert old==bool(item.get("visual_history")) and old!=bool(item.get("visual_review"))
            assert not item.get("visual_history",{}).get("link")
        follow=live.Batch(store,rev,sheet["id"],list(range(count)),1,decide,None)
        assert [x[0]+1 for x in follow.rows]==[r["line"] for r in records if now-r["second"]>=900]
        assert store.verify(store.read())["ok"]
    assert (source/".m1/state.json").read_bytes()==raw
    return dict(project=source.name,revision=rev,unchanged=True,sha256=sha256(raw).hexdigest(),
                synthetic=True,external_access=False,real_model=False,browser=False,verified_items=0,
                minutes=bridge._batch_minutes(count),unique_row_keys=len(keys),seconds_per_row=seconds,
                simulated_seconds=now,elapsed_seconds=round(monotonic()-started,2),progress=records,
                optional_refresh=[x[0]+1 for x in follow.rows])


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--seconds-per-row",type=int,default=173)
    args=parser.parse_args()
    print(json.dumps(simulate(args.source.resolve(strict=True),args.seconds_per_row),ensure_ascii=False,indent=2))
