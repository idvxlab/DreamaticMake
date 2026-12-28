"""Replay the current order on a disposable copy, with explicitly synthetic tables.

No live decisions, vendor claims, extension installation, or project writes.
This checks row transfer, retention, resumption and expiry, not product fit.
"""
from contextlib import redirect_stdout
from datetime import timedelta
from hashlib import sha256
from io import StringIO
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
from tools.visual_loopback import Session
from zhizao import m1,m2_interfaces,m2_purchase,m2_visual_receipt as receipt


def table(index):
    options=[f"样件甲{index+1}号",f"样件乙{index+1}号"]
    return dict(title="离线模拟样件 "+options[0],link=f"https://item.jd.com/{3000+index}.html",
                selected=options[0],options=options,sections=[
                  dict(heading=v,lines=["长度："+str(index+5+j*20)+"mm","重量："+str(index+1+j)+"g"])
                  for j,v in enumerate(options)])


def main():
    started=monotonic()
    source=ROOT/".runs/m1/tide-1221"
    original=(source/".m1/state.json").read_bytes()
    assert not json.loads(original)["revision"] and not (source/".m1/bindings.json").exists()
    stats=dict(synthetic=True,browser=False,model_calls=0,external=False,project=source.name,revision=0,
               state_sha256=sha256(original).hexdigest(),runs=[])
    with TemporaryDirectory() as home:
        store=m1.Store(Path(home)/source.name)
        store.path.write_bytes(original)
        copytree(source/".m1/operations",store.meta/"operations",symlinks=True)
        def sheet():
            return m2_purchase.view(store,store.read(),{})[1]
        initial=sheet()
        def companion():
            return m1.view(store,store.read())["purchase_check"]
        empty=companion()
        assert empty["scope"]=="order" and not any("offer" in row for row in empty["rows"])
        stats["sheet"]=initial["id"]
        count=len(initial["items"])
        assert count==18
        planned=[row.get("next_query",row["query"]) for row in initial["items"]]
        all_rows=list(range(count))
        position=0
        seen=[]
        def page_for(index):
            data=table(index)
            if len(stats["runs"])>=2:
                # The fixture only checks the declared length. A mock 8 mm
                # fastener is not evidence of a usable product or thread.
                assert index in (12,13)
                data["link"]=f"https://item.jd.com/{4000+index}.html"
                data["sections"][0]["lines"][0]="长度：8mm"
            return data
        def decide(request,_png):
            assert request["query"]==planned[position] and request["previous"]==[]
            assert request["section_read"]
            if len(stats["runs"])>=2:
                feedback=request["selection_feedback"]
                assert not feedback["same_product"] and feedback["conflicts"]==["长度=8 mm"]
            else:
                assert "selection_feedback" not in request
            seen.append(position)
            return choice("read_section",variant=page_for(position)["selected"]),{}

        def perform(task,review,log,*,batch,confirm):
            nonlocal position
            session=Session(task,review,batch=batch,confirm=confirm)
            try:
                code,reply=session.dispatch("/pair",None,{"nonce":session.nonce})
                assert code==200
                for k,(index,part,query,_old) in enumerate(batch.rows):
                    position=index
                    assert reply["batch"]==dict(count=len(batch.rows),position=k+1)
                    assert reply["query"]==planned[index] and session.review.serial==0
                    assert session.task._visual_target["line"]==index+1 and session.task._source["part"]==(part or None)
                    auth="Bearer "+reply["key"]
                    def post(route,packet):
                        until=monotonic()+4
                        while monotonic()<until:
                            code,result=session.dispatch(route,auth,packet)
                            assert code==200,(index,route,code)
                            if result["status"]!="pending":
                                return result
                            route,packet="/poll",{}
                        raise TimeoutError()
                    if index==4 and not stats["runs"]:
                        assert post("/hold",dict(reason="site_challenge"))["status"]=="noted"
                        assert post("/stop",{})["status"]=="stopped"
                        return
                    data=page_for(index)
                    action=post("/step",dict(screen(0),table=data))
                    assert action["status"]=="proposal" and action["command"]["action"]=="read_section",(index,action)
                    challenge=post("/step",dict(serial=1,version=action["command"]["version"],result="applied",table=data))
                    assert challenge.pop("status")=="confirm"
                    outcome=post("/confirm",dict(challenge,table=data))
                    assert outcome["retained"] is True
                    if k+1<len(batch.rows):
                        reply=post("/next",dict(nonce=outcome["next"]))
                        assert auth!="Bearer "+reply["key"]
                    else:
                        assert session.finished and "next" not in outcome
            finally:
                session.close()

        for expected in [all_rows[:4],all_rows[4:],[12,13],[]]:
            seen.clear()
            with redirect_stdout(StringIO()):
                out=live.batch_review(store,revision=0,sheet_id=initial["id"],indices=all_rows,limit=1,
                    decide=decide,serve=perform,catalog=False)
            assert seen==expected and list(map(int,out["versions"]))==expected
            stats["runs"].append(dict(attempted=out["attempted"],total=out["total"],saved=len(out["versions"]),
                                      reason=out["reason"],lines=[i+1 for i in expected]))
            assert store.path.read_bytes()==original and not m2_interfaces.pins(store)
            if len(stats["runs"]) in (1,2):
                # Check the next authorization after a simulated long pause
                # without altering a receipt or backdating any live project.
                with patch.object(receipt,"_now",return_value=receipt._now()+timedelta(minutes=45)):
                    next_batch=live.Batch(store,0,initial["id"],all_rows,1,decide,None)
                    pending=[r[0] for r in next_batch.rows]
                    assert pending==(all_rows[4:] if len(stats["runs"])==1 else [12,13])
                    stats["runs"][-1]["after_45m_next_lines"]=[i+1 for i in pending]
            if len(stats["runs"])==2:
                before=companion()
                assert [r["line"] for r in before["rows"] if r["status"]=="conflict"]==[13,14]
                stats["before_retry"]=before["summary"]
        after=sheet()
        assert after["id"]==initial["id"]
        full=companion()
        assert full["sheet"]==empty["sheet"] and full["version"]!=empty["version"]
        assert full["expires_at"]==after["next_expiry"]
        for i,r in enumerate(after["items"]):
            candidate=r["visual_review"]
            expected=page_for(i) if i in (12,13) else table(i)
            assert candidate["variant"]==expected["selected"] and candidate["link"]==expected["link"]
            assert candidate["review"]["status"]=="blocked"
            if i in (12,13):
                assert candidate["excluded"]==[dict(conflicts=["长度=8 mm"],different_product=True)]
                assert "另看其他商品" in str(full["rows"][i]["issues"])
            else:
                assert "excluded" not in candidate
                assert before["rows"][i]==full["rows"][i]
            detail=full["rows"][i]
            assert detail["line"]==i+1 and not detail["effects"] and "selected" not in detail
            assert all(detail["offer"][k]==candidate[k] for k in ("variant","link","quotes","version"))
        stats["synthetic_purchase_check"]=full["summary"]
        stats["candidates"]=len(after["items"])
        stats["untouched_order"]=True
        with patch.object(receipt,"_now",return_value=receipt._now()+timedelta(hours=1)):
            rows=sheet()["items"]
            assert all("visual_review" not in row and row.get("visual_refresh_due") for row in rows)
            assert all(row["visual_history"]["status"]=="history" and
                       "link" not in row["visual_history"] for row in rows)
            expired=companion()
            assert expired["version"]!=full["version"] and expired["sheet"]==full["sheet"]
            assert not any("offer" in row for row in expired["rows"])
            assert all("重新检索" in row["action"] for row in expired["rows"])
            stats["expired_removed"]=len(rows)
            stats["historical_extracts_after_1h"]=sum("visual_history" in row for row in rows)
            assert not receipt.guidance(store,store.read(),{},store.read()["work"])
        with patch.object(receipt,"_now",return_value=receipt._now()+timedelta(hours=25)):
            rows=sheet()["items"]
            assert all("visual_history" not in row and "visual_review" not in row for row in rows)
            stats["historical_extracts_after_25h"]=0
    assert original==(source/".m1/state.json").read_bytes()
    stats["seconds"]=round(monotonic()-started,3)
    print(json.dumps(stats,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
