"""Re-evaluate a retained public JD example against live public manufacturer sources.

No live marketplace session or project mutation. Only in an isolated test store
do we replay the selected historical evidence and simulate an adjacent variant.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"tests")]
from test_m2_catalog_bridge import lookup,setup,TABLE
from zhizao import m2_discovery,m2_fit,m2_resources,m2_research,m2_sources,m2_study_sources
from zhizao.m1_store import Store


def main():
    folder=ROOT/".runs"/"coordination-1222"
    live=json.loads((folder/"edge-jd-section-2.jsonl").read_text(encoding="utf-8").splitlines()[-1])["outcome"]["evidence"]
    table=deepcopy(TABLE)
    assert (live["variant"],live["heading"],live["product"],live["link"])==(
        table["selected"],table["sections"][0]["heading"],table["title"],table["link"])
    assert live["quotes"]==table["sections"][0]["lines"] and len(live["quotes"])==15
    table["sections"][0]["lines"]=live["quotes"]
    start=time.monotonic()
    with TemporaryDirectory() as tmp:
        root=Path(tmp)
        os.environ["ZHIZAO_LIBRARY"]=str(root/"library")
        store=Store(root/"catalog-replay")
        work=setup()
        study,report=lookup(store,work,table=table)
        resolved=m2_study_sources.resolve(store,report,study=study)
        rule=dict(label="工作电压",source="原案例供电要求",key="voltage",kind="exact",hard=True,op="=",unit="V",value=5)
        m2_fit.review(study,dict(requirements=[rule],interface={}),resolved)
        steps=[{k:t[k] for k in ("name","query","url","model","status","reason","version","elapsed_s","cached") if k in t}
               for t in work["tool_history"] if t["name"]!="market_read"]
        archive=[]
        for t in steps:
            if t["name"]=="read" and t.get("version"):
                doc=m2_research.load(m2_resources.library(),t["version"])
                m2_research.verify_snapshot(doc,t["version"])
                archive.append({k:doc[k] for k in ("url","title","model","observed_at","version","source_sha256")})
        notes=[{k:lead[k] for k in ("publisher","url","model","matched","locators") if k in lead}
               for lead in resolved["leads"]]
        result=dict(mode="historical_market_fixture_live_manufacturer",project="tide-1221",revision=0,part="servo",
                    market_source="edge-jd-section-2.jsonl",market_live=False,selected=live["variant"],rows=len(live["quotes"]),
                    other_section="test excerpt",documents=archive,steps=steps,actions=study["review"]["actions"],
                    candidates=notes,verified=study["verified"],engineering_documents=len(resolved["documents"]),
                    choice_hint=study["choices"][0]["review"].get("catalog_hint"),
                    model_calls=0,elapsed_s=round(time.monotonic()-start,3))
        repeat="--repeat" in sys.argv
        if repeat:
            started=time.monotonic()
            again=setup()
            with patch.object(m2_sources,"fetch",side_effect=AssertionError("external fetch on second pass")) as fetch, \
                    patch.object(m2_discovery,"web_search",side_effect=AssertionError("web search on second pass")) as web:
                second,saved=lookup(store,again,table=table)
                check=m2_study_sources.resolve(store,saved,study=second)
                m2_fit.review(second,dict(requirements=[rule],interface={}),check)
            reuse=[{k:t.get(k) for k in ("name","cached","version")} for t in again["tool_history"]
                   if t["name"] in ("search","read")]
            replay=result["cache_replay"]=dict(steps=reuse,network_calls=fetch.call_count+web.call_count,
                    choice_hint=second["choices"][0]["review"].get("catalog_hint"),verified=second["verified"],
                    engineering_documents=len(check["documents"]),elapsed_s=round(time.monotonic()-started,3))
            assert len(reuse)==4 and all(t["cached"] for t in reuse)
            assert [t["version"] for t in reuse if t["name"]=="read"]==[d["version"] for d in archive]
            assert replay["network_calls"]==0 and not check["documents"] and not second["verified"]
            assert replay["choice_hint"]==result["choice_hint"] and "厂家货号待确认" in replay["choice_hint"]
            assert len(check["leads"])==1 and check["leads"][0]["matched"] is False
        out=folder/("catalog-recheck-final.json" if repeat else "catalog-recheck.json")
        out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print(out)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        assert not result["verified"] and not result["engineering_documents"]
        assert len(notes)==1 and notes[0]["model"]=="SER0006" and notes[0]["matched"] is False
        assert [s.get("query") for s in steps if s["name"]=="search"]==["DF9GMS","micro servo"]


if __name__=="__main__":
    main()
