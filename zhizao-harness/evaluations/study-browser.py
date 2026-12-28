"""Offline marketplace fixture. --vision delegates only visual decisions to the configured model."""
import argparse
from pathlib import Path
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from zhizao import m1,m2_browser,codex_backend
from zhizao.m1_store import Store


def launch(linkless=False):
    args=["node",str(ROOT/"tests/fixtures/market-study-session.cjs")]
    if linkless:
        args.append("--linkless")
    return subprocess.Popen(args,cwd=ROOT,
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))


def scripted(exe,prompt,request,schema,*,image_png=None,**extra):
    if "action" in schema["properties"]:
        x,y=(463,27) if "提交商品搜索" in request else (210,27) if "输入框" in request else (138,98)
        return dict(action="click",x=x,y=y),{}
    data=json.loads(request)
    if "choices" in schema["properties"]:
        assert image_png and "联轴器" in data["cards"][0]["title"]
        return {"choices":[dict(index=0,reason="联轴器")],"rejected":[dict(index=1,reason="用途不符")]},{}
    if "index" in schema["properties"]:
        assert data["options"][1]["label"]=="加长款"
        return dict(index=1,reason="需要加长款"),{}
    assert data["selected"]=="加长款" and image_png and data["images"]
    key=next(k for k,v in data["parameters"].items() if "内径" in v)
    return dict(verdict="candidate",reason="可复核孔径",unknown=["需确认公差"],impact=["复核轴径"],
                fields=[dict(name="内径",value="3",unit="mm",source=key,quote=data["parameters"][key],variant="加长款")]),{}


def run(vision,linkless=False):
    from contextlib import nullcontext
    with TemporaryDirectory() as tmp, patch.object(m2_browser,"_start",side_effect=lambda:launch(linkless)), \
            patch.dict(os.environ,ZHIZAO_TAOBAO_MODE="cua"), \
            (nullcontext() if vision else patch.object(codex_backend,"plan_json",side_effect=scripted)):
        base=Path(tmp)/"coupling"
        item=dict(name="联轴器",part="coupling",quantity="1 件",line=0,urls=[],specified="",
                  specs=[dict(value="3mm",basis="design")],
                  detail="装入 3 mm 轴，需加长款。核对内径、外径和总长，判断还缺哪些装配条件。")
        steps=iter(["source","clarify"])
        def planner(ctx):
            return dict(action=next(steps),message="复核装配",purchases=[item]),{}
        result=m1.execute(base,"ask","设计一套传动机构，仅在淘宝选型一个 3mm 加长款联轴器",planner=planner)
        state=Store(base).read()
        study=result["purchase"]["items"][0].get("study") if result.get("purchase") else None
        trace=state["work"]["trace"]
        print(json.dumps(dict(site="isolated fixture",vision="model" if vision else "scripted",
            stages=[(t.get("stage") or t.get("name"),t.get("status"),t.get("reason"))for t in trace if t["action"] in ("cua","tool")],
            study=study,metrics=state["work"]["metrics"]),ensure_ascii=False,indent=2))
        assert study and study["stage"]=="read" and not study["verified"]
        if linkless:
            assert study["opened_from_image"] and len(study["choices"])==1
            assert study["choices"][0]["url"]=="https://item.taobao.com/item.htm?id=7123"
            assert [r["stage"] for r in trace if r["action"]=="cua"]==[
                "focus","submit","screen","product","variant","detail"]
        d=study["choices"][0]["detail"]
        assert d["selected"]=="加长款" and d["images"]
        assert any(f["value"]=="3" and f["unit"]=="mm" for f in d["fields"])


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--vision",action="store_true")
    parser.add_argument("--linkless",action="store_true")
    args=parser.parse_args()
    run(args.vision,args.linkless)
