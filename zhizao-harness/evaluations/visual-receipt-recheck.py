"""Replay public selected rows on a temporary copy of the original order.

The adjacent section, frame and decisions are fixtures. No contact with JD,
no new product evidence, no model, browser profile or user project writes.
"""
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import timedelta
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
from test_m2_visible_section import TABLE
from test_m2_visual_agent import choice
from test_supervised_visual import live,screen
from tools.visual_loopback import Session
from zhizao import m1, m2_purchase, m2_visible_section, m2_visual_receipt as receipt
from zhizao.m2_visual_agent import VisualTask


def capture(store,source,table,heading,*,after=None):
    def decide(request,png):
        assert request["section_read"] and request["query"]==source["goal"]["query"]
        assert request["requirements"]==source["goal"]["requirements"]
        return choice("read_section",variant=heading),{}
    task=VisualTask.from_purchase(store,revision=source["revision"],part=source["part"],
        sheet_id=source["sheet_id"],environment="JD",retain=True,decide=decide)
    sink=receipt.Pending(store,task)
    review=live.Review(task,timeout=5)
    session=Session(task,review,confirm=lambda:sink.commit(review))
    try:
        code,pair=session.dispatch("/pair",None,{"nonce":session.nonce})
        assert code==200
        def post(route,payload):
            deadline=monotonic()+6
            while monotonic()<deadline:
                code,response=session.dispatch(route,"Bearer "+pair["key"],payload)
                assert code==200,(route,code)
                if response["status"]!="pending":
                    return response
                route,payload="/poll",{}
            raise TimeoutError("visual replay timed out")
        first=post("/step",dict(screen(0),table=deepcopy(table)))
        assert first["command"]["action"]=="read_section"
        ack=post("/step",dict(serial=first["serial"],version=first["command"]["version"],
                             result="applied",table=deepcopy(table)))
        assert ack.pop("status")=="confirm" and sink.version is None
        result=post("/confirm",dict(ack,table=deepcopy(table)))
        assert result["retained"] is True
    finally:
        session.close()
    if after is not None:
        after(sink)
    return sink.version


def main():
    started=monotonic()
    folder=ROOT/".runs/coordination-1222"
    log=[json.loads(s) for s in (folder/"edge-jd-section-2.jsonl").read_text(encoding="utf-8").splitlines()]
    source=log[0]
    evidence=log[-1]["outcome"]["evidence"]
    table=deepcopy(TABLE)
    assert source["environment"]=="JD" and not source["simulated"]
    assert evidence==m2_visible_section.extract(table,evidence["heading"],"JD")
    project=ROOT/".runs/m1/tide-1221"
    original=(project/".m1/state.json").read_bytes()
    with TemporaryDirectory() as temp:
        store=m1.Store(Path(temp)/project.name)
        store.path.write_bytes(original)
        if (project/".m1/operations").is_dir():
            copytree(project/".m1/operations",store.meta/"operations",symlinks=True)
        state=store.read()
        assert state["revision"]==source["revision"]==0
        active=m1.current(store,state)
        def sheet():
            return m2_purchase.view(store,store.read(),active)[1]
        before=sheet()
        assert before["id"]==source["sheet_id"]
        i=next(i for i,item in enumerate(state["purchase"]["items"]) if item.get("part")==source["part"])
        with redirect_stdout(StringIO()):
            version=capture(store,source,table,evidence["heading"])
        refreshed=sheet()
        assert refreshed["id"]==before["id"]
        result=refreshed["items"][i].pop("visual_review")
        assert result["version"]==version and result["quotes"]==evidence["quotes"]
        assert refreshed["items"]==before["items"] and result["review"]["status"]=="blocked"
        assert "8000mA" in result["review"]["power_check"]
        assert "22.6*12.2" not in str(result)
        hints=receipt.guidance(store,state,active,state["work"])
        assert len(hints)==1 and hints[0]["part"]==source["part"] and hints[0]["recheck_peak_current"]
        assert "DF9GMS" not in str(hints) and "item.jd.com" not in str(hints)
        with patch.object(receipt,"_now",return_value=receipt._now()+timedelta(hours=1)):
            assert "visual_review" not in sheet()["items"][i]
            assert not receipt.guidance(store,state,active,state["work"])
        assert original==store.path.read_bytes()==(project/".m1/state.json").read_bytes()
        return dict(mode="isolated_replay_of_historical_public_rows",project=project.name,revision=state["revision"],
                    part=source["part"],line=i+1,count=len(before["items"]),source_rows=len(evidence["quotes"]),
                    live_market=False,model_calls=0,synthetic=["other section","frame","decisions","confirmation"],
                    unchanged_source=True,unchanged_order=True,expired_hidden=True,elapsed_s=round(monotonic()-started,3),
                    review=result["review"],planner_signals=[{k:v for k,v in h.items() if k not in ("expires_at","version")} for h in hints])


if __name__=="__main__":
    print(json.dumps(main(),ensure_ascii=False,indent=2))
