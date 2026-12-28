"""Reach the real resume/planner boundary without launching purchases or a model."""
from contextlib import redirect_stdout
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
catalog=runpy.run_path(str(HERE/"visual-catalog-recheck.py"))
from zhizao import m1,m2_discovery,m2_sources,m2_research,m2_resources
from test_m2_catalog_bridge import URL,OTHER,OTHER_NAME,fixture


def boundary(store):
    payloads=[]
    def observer(payload):
        payloads.append(payload)
        m1.execute(store.base,"pause",expected=0)
        raise m1.Interrupted
    initial=store.read()["work"]
    started=monotonic()
    with redirect_stdout(StringIO()):
        snapshot=m1.execute(store.base,"resume",expected=0,planner=observer,max_builds=19)
    saved=store.read()
    work=saved["work"]
    return dict(status=snapshot.get("status"),message=snapshot.get("message"),attempt=work["attempt"],
        previous=initial["attempt"],checker_before=initial.get("checker_revision"),checker_after=work.get("checker_revision"),
        elapsed_s=round(monotonic()-started,3),revision=saved["revision"],planner_count=len(payloads),
        signals=[{k:v for k,v in h.items() if k not in ("version","expires_at")} for p in payloads for h in p.get("visual_candidates",[])],
        ready=bool(work.get("ready")),layout=bool(work.get("layout")),has_draft=bool(work.get("draft")))


def main():
    project=ROOT/".runs/m1/tide-1221"
    snapshot=(project/".m1/state.json").read_bytes()
    with TemporaryDirectory() as temp,patch.dict(os.environ,ZHIZAO_LIBRARY=str(Path(temp)/"library")), \
            patch.object(m2_discovery,"market",side_effect=AssertionError("unexpected market")), \
            patch.object(m2_discovery,"web_search",side_effect=AssertionError("unexpected web")):
        store=m1.Store(Path(temp)/project.name)
        store.path.write_bytes(snapshot)
        ready=store.read()["work"]["ready"]["id"]
        for path in ("operations","private-assets","staging/"+ready):
            copytree(project/".m1"/path,store.meta/path,symlinks=True)
        pages={URL:fixture().encode(),OTHER:fixture(OTHER,OTHER_NAME,"SER0043",
               ["Operating Voltage: 4.8V~6V","Operating Angle: 360° continuous rotation","Product Size: 22.6*12.2*27.3"]).encode()}
        with patch.object(m2_sources,"fetch",side_effect=pages.__getitem__):
            for url in pages:
                m2_research.read(m2_resources.library(),url)
        result=dict(project=project.name,mode="isolated_resume_to_planner_boundary",model_calls=0,
                    simulated=["browser","model decisions","manufacturer snapshots","planner observer"])
        with patch.object(m2_sources,"fetch",side_effect=AssertionError("unexpected network")):
            result["refresh"]=boundary(store)
            print(json.dumps(result["refresh"],ensure_ascii=False),flush=True)
            assert result["refresh"]["planner_count"]==1
            report=catalog["run"](store,catalog["TABLE"])
            result["before_resume"]=report["planner"]
            result["resume"]=boundary(store)
            result["unchanged_source"]=(project/".m1/state.json").read_bytes()==snapshot
            print(json.dumps(result,ensure_ascii=False,indent=2))
            assert result["unchanged_source"]
            assert result["resume"]["revision"]==0 and result["resume"]["planner_count"]==1
            assert result["before_resume"] and result["before_resume"]==result["resume"]["signals"]
            assert result["resume"]["signals"][0]["manufacturer_check"]=="lead"
            assert result["resume"]["signals"][0]["reservation_check"]=="orientation_check"


if __name__=="__main__":
    main()
