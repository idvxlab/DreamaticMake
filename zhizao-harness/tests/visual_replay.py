"""Compare two offline layouts, and optionally an independent delisting exercise."""
import argparse
import base64
from hashlib import sha256
import sys
import json
from pathlib import Path
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from zhizao.m2_cua import _public_png

def session(folder):
    data=json.loads((folder/"result.json").read_bytes())
    if data.get("simulated") is not True or data.get("status")!="candidate":
        raise ValueError("只展示完成的本地模拟，不能导出真实站点或登录画面。")
    for index,step in enumerate(data["trace"],1):
        file=folder/f"local-{index:02d}.png"
        with Image.open(file) as img:
            img.load()
            step["width"],step["height"]=img.size
        raw=_public_png(base64.b64encode(file.read_bytes()).decode(),step["width"],step["height"])
        if index!=step["step"] or sha256(raw).hexdigest()[:16]!=step["frame"]:
            raise ValueError("画面和操作不属于同一次观察")
        step["src"]="data:image/png;base64,"+base64.b64encode(raw).decode("ascii")
    if sha256(raw).hexdigest()!=data["frame_sha256"] or data["trace"][-1]["action"]!="read":
        raise ValueError("未找到同版可读参数表")
    return data


def main():
    p=argparse.ArgumentParser()
    p.add_argument("runs",nargs=2,type=Path)
    p.add_argument("--stock-change",type=Path)
    p.add_argument("--output",required=True,type=Path)
    args=p.parse_args()
    a,b=map(session,args.runs)
    if a["scope"]!=b["scope"] or a["evidence"]!=b["evidence"]:
        raise ValueError("本对照页只展示同一个需求得到相同候选的两组轨迹")
    runs=[a,b]
    if args.stock_change:
        case=session(args.stock_change)
        if (case.get("stock_change") is not True or case.get("saw_delisting") is not True
                or case.get("environment")!="simulation" or case["evidence"]!=a["evidence"]):
            raise ValueError("下架演练必须在本地实际遇到缺货并重新选到同一款式")
        runs.append(case)
    page=Path(__file__).with_name("fixtures").joinpath("visual-replay.html").read_text(encoding="utf-8")
    payload=json.dumps(runs,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")
    args.output.write_text(page.replace("/*RECORDS*/[]",payload),encoding="utf-8")


if __name__=="__main__":
    main()
