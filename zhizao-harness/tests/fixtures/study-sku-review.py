"""Local-only Chrome fixture. Pass --vision to use the configured model on real SKU crops."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))

from zhizao import codex_backend, m2_browser, m2_study


def launch():
    return subprocess.Popen(["node",str(ROOT/"tests/fixtures/market-study-session.cjs"),"--groups"],cwd=ROOT,
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))


def scripted(exe,prompt,request,schema,*,image_png=None,**extra):
    data=json.loads(request)
    if "state" in schema["properties"]:
        assert image_png and data["indicators"]==["展开规格"]
        return dict(state="expand",reason="展开选项"),{}
    if "index" in schema["properties"]:
        assert image_png and data["images"]==[0,1]
        return dict(index=1,reason="仅用于固定对照"),{}
    return dict(verdict="candidate",reason="孔径可查",fields=[dict(name="内径",value="3",unit="mm",source="参数表第1行",
        quote=data["parameters"]["参数表第1行"],variant=data["selected"])],impact=[],unknown=[]),{}


def run(vision):
    def report(row,stage,metrics):
        print(json.dumps(dict(stage=stage,metrics=metrics),ensure_ascii=False),flush=True)
    def no_gate(row,why):
        raise RuntimeError("unexpected fixture event "+why)
    started=monotonic()
    with patch.object(m2_browser,"_start",side_effect=launch),patch.dict(os.environ,ZHIZAO_TAOBAO_MODE="cua"), \
            (nullcontext() if vision else patch.object(codex_backend,"plan_json",side_effect=scripted)), \
            m2_browser.session(check=lambda:None,on_gate=no_gate,on_vision=report) as browser:
        row=dict(discovery=True,platform="Taobao",query="联轴器",url="https://item.taobao.com/item.htm?id=7123")
        item=dict(name="联轴器",part="coupling",query="联轴器",quantity="1 件",detail="选择总长25mm的加长款，要含螺丝，核对是否适合3mm轴。",
                  specs=[dict(value=s,basis="user")for s in ("加长款","总长25mm","含螺丝")])
        with m2_study.capture({"revision":0,"order_id":"fixture"},item):
            read=browser.probe(row)
            print(json.dumps(dict(status=read.get("status"),stages=browser.study.stages,vision=vision,
                                  elapsed_s=round(monotonic()-started,3),result=browser.study.result),ensure_ascii=False))
            assert read["status"]=="results_observed"
            assert browser.study.stages==["sku","variant","variant","detail"]
            d=browser.study.result["detail"]
            assert d["selected"]=="型号=乙款 | 包装=含螺丝" and d["sku_review"]["status"]=="confirmed"
            assert any(f["variant"]==d["selected"] and f["value"]=="3" for f in d["fields"])


if __name__=="__main__":
    run("--vision" in sys.argv)
