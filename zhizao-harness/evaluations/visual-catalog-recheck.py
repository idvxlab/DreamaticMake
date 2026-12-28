"""Exercise the production post-confirmation lookup and offline cache with separate projects.

The public catalog probe is an independent technical test. The original JD-only
order is byte-for-byte copied for a second pass under an explicit network ban.
The historical JD section is replayed. No live marketplace or model is used.
"""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
import os
from pathlib import Path
import runpy
from shutil import copytree
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
replay=runpy.run_path(str(HERE/"visual-receipt-recheck.py"))
from zhizao import m1,m2_fit,m2_purchase,m2_sources,m2_discovery,m2_visual_catalog as catalog,m2_visual_receipt as receipt
from zhizao import m2_visible_section
from test_m2_visible_section import TABLE


def run(store,table,*,sample=None):
    before=store.path.read_bytes()
    state=store.read()
    active=m1.current(store,state)
    sheet=m2_purchase.view(store,state,active)[1]
    order=state["purchase"]
    i=next(i for i,item in enumerate(order["items"]) if item.get("part")=="servo")
    row=sheet["items"][i]
    ctx=m2_fit.context(order["items"][i],m2_fit.project_inputs(store,state,active,order))
    source=dict(revision=state["revision"],part="servo",sheet_id=sheet["id"],
        goal=dict(query=row.get("next_query",row["query"]),requirements=row.get("criteria",
                  [r["label"] for r in ctx["requirements"] if r["hard"]])))
    events=[]
    trace=[]
    def after(sink):
        result=catalog.investigate(sink,progress=lambda **info:events.append(info))
        assert result is not None
        trace.extend({k:t[k] for k in ("name","status","cached","query","model","url","elapsed_s","version") if k in t}
                     for t in result)
    started=monotonic()
    with redirect_stdout(StringIO()):
        version=replay["capture"](store,source,deepcopy(table),"180°",after=after)
    refreshed=m2_purchase.view(store,state,active)[1]
    candidate=refreshed["items"][i].pop("visual_review")
    previous=sheet["items"][i].pop("visual_review",None)
    assert not previous or previous["version"]!=version
    assert candidate["version"]==version
    assert refreshed["items"]==sheet["items"] and refreshed["id"]==sheet["id"]
    assert before==store.path.read_bytes()
    hints=receipt.guidance(store,state,active,state.get("work") or {})
    if sample is not None:
        sample.update(name=row["name"],query=row["query"],quantity=row["quantity"],visual_review=candidate)
    return dict(project=store.base.name,revision=state["revision"],line=i+1,part="servo",steps=trace,events=events,
                pending=candidate["review"]["gaps"],technical=candidate["review"]["technical"],
                review=candidate["review"]["status"],state_unchanged=True,official_order_unchanged=True,
                planner=[{k:v for k,v in h.items() if k not in ("version","expires_at")} for h in hints],
                elapsed_s=round(monotonic()-started,3))


def main():
    folder=ROOT/".runs/coordination-1222"
    project=ROOT/".runs/m1/tide-1221"
    snapshot=(project/".m1/state.json").read_bytes()
    evidence=json.loads((folder/"edge-jd-section-2.jsonl").read_text(encoding="utf8").splitlines()[-1])["outcome"]["evidence"]
    assert evidence==m2_visible_section.extract(TABLE,"180°","JD") and len(evidence["quotes"])==15
    with TemporaryDirectory() as temp,patch.dict(os.environ,ZHIZAO_LIBRARY=str(Path(temp)/"library")), \
            patch.object(m2_discovery,"market",side_effect=AssertionError("unexpected marketplace access")), \
            patch.object(m2_discovery,"web_search",side_effect=AssertionError("unexpected web search")):
        sample=m1.Store(Path(temp)/"catalog-sample")
        state=sample.read()
        state["entries"]=[dict(role="user",text="对照厂商资料核对微型舵机能否在 5 V 下工作。")]
        state["purchase"]=dict(entry=1,source_entries=[0],revision=0,source_revision=0,batch="a"*32,
            platforms=["JD"],receipts=[],notes=[],items=[dict(name="舵机",part="servo",quantity="1 件",
            query="5V 微型舵机",urls=[],specified="",detail="摆动",specs=[dict(value="工作电压 5V",basis="design")])])
        sample.save(state)
        original=m1.Store(Path(temp)/project.name)
        original.path.write_bytes(snapshot)
        copytree(project/".m1/operations",original.meta/"operations",symlinks=True)
        with patch("socket.socket.connect",side_effect=AssertionError("network forbidden")) as offline:
            cold=run(original,TABLE)
            assert offline.call_count==0 and cold["technical"]["status"]=="restricted"
        with patch.object(m2_sources,"fetch",wraps=m2_sources.fetch) as fetch:
            first=run(sample,TABLE)
            fetches=[arg.args[0] for arg in fetch.call_args_list]
        with patch("socket.socket.connect",side_effect=AssertionError("network forbidden")) as offline:
            sample={}
            warm=run(original,TABLE,sample=sample)
            assert offline.call_count==0
        assert original.path.read_bytes()==snapshot==(project/".m1/state.json").read_bytes()
        result=dict(mode="historical_seller_scope_separated_catalog_verification",market_live=False,
                    seller_rows=15,synthetic=["other section","frame","decisions","confirmation","separate technical sample"],
                    model_calls=0,original_state_unchanged=True,network_in_jd_only_project=0,cold=cold,
                    catalog_fetches=fetches,public_catalog=first,warm=warm)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        assert fetches and all(u.startswith("https://www.dfrobot.com/") for u in fetches)
        assert first["technical"]["status"]==warm["technical"]["status"]=="lead"
        assert [d["status"] for d in warm["technical"]["documents"]]==["conflict","lead"]
        assert all(r["review"]=="blocked" for r in (cold,first,warm))
        assert cold["pending"]==warm["pending"] and warm["planner"][0]["manufacturer_check"]=="lead"
        assert warm["planner"][0]["reservation_check"]=="orientation_check"
        assert all(t["name"] in ("knowledge","document") for t in cold["steps"]+warm["steps"])
        (folder/"visual-catalog-sample.json").write_text(json.dumps(sample,ensure_ascii=False,indent=2)+"\n",encoding="utf8")


if __name__=="__main__":
    main()
