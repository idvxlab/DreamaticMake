"""Two fixed prompts for the appearance + existing component acceptance case."""
from datetime import datetime,timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
import argparse
import json
import math
import re
import subprocess
import time
from PIL import Image,ImageDraw


ROOT=Path(__file__).resolve().parents[1]
INITIAL=("给我已经绑定的微型按键开关板做一个顶部敞口的小展示护壳，正面尽量像这张参考图，总高 38 毫米，"
         "正面留一个直径 4 毫米的圆形观察孔。把这块板实际装进模型，检查能否放得下，板子和壳的侧壁至少留 0.5 毫米间隙。"
         "仅做静态外观和装配样件，不接线，不采购，不联网，请直接交付可旋转的总装、STEP 和壳体打印文件。")
FOLLOWUP="正面我很满意，但是侧面太厚了，底部再圆润一点"


def write(path,value):
    with path.open("x",encoding="utf-8") as f:
        json.dump(value,f,ensure_ascii=False,indent=2)


def stimulus(file):
    # A dimensionless front-elevation style card. No solid, numerical shape
    # parameters or part program is supplied to the agent.
    image=Image.new("RGB",(600,800),"white")
    draw=ImageDraw.Draw(image)
    edge=[]
    for i in range(601):
        t=i/600
        y=100+600*t
        half=205-26*t-26*(1-math.sqrt(1-min(1,max(0,(t-.93)/.07))**2))
        edge.append((round(300-half),round(y)))
    edge+=list(reversed([(600-x,y) for x,y in edge]))
    draw.polygon(edge,fill="#356b78")
    draw.ellipse((268,488,332,552),fill="#f7fafb")
    image.save(file)


def invoke(trial,project,turn):
    meta=ROOT/project/".m1"
    if turn==0:
        if trial.exists() or (meta/"state.json").exists() and json.loads((meta/"state.json").read_bytes())["revision"]:
            raise ValueError("需要全新独立项目")
        trial.mkdir(parents=True)
        pins=json.loads((meta/"bindings.json").read_bytes())
        module=pins["module"]
        image=trial/"reference.png"
        stimulus(image)
        name=sha256(image.read_bytes()).hexdigest()+".png"
        (meta/"references").mkdir()
        (meta/"references"/name).write_bytes(image.read_bytes())
        write(trial/"protocol.json",dict(
            project=project.as_posix(),asset=module["asset_id"],image=name,
            prompts=[INITIAL,FOLLOWUP],requests=[{"references":[{"view":"front","file":name}]},
            {"locks":[{"view":"front","min_iou":.995,"features":True}],
             "feedback":[{"view":"side","rect":[.04,.70,.92,.28],"text":"底部再圆润一点"}]}],
            scope="前视重叠 99.5%，保留可测孔与开口，侧面变薄并检查截面，外观满意度待本人确认。"))
    protocol=json.loads((trial/"protocol.json").read_bytes())
    if turn==1:
        initial=json.loads((trial/"response-0.json").read_bytes())
        if initial["revision"]!=1 or initial["status"]!="published":
            raise ValueError("无成功首版，禁止伪造下一次确认")
    request_id=str(uuid4())
    (meta/"inputs").mkdir(exist_ok=True)
    write(trial/("request-%d.json"%turn),{"request_id":request_id,"revision":turn,
                                        "started_utc":datetime.now(timezone.utc).isoformat()})
    write(meta/"inputs"/(request_id+".json"),protocol["requests"][turn])
    args=["node","tools/dsh-run.cjs","--","--project",project.as_posix(),"--revision",str(turn),
          "--request-id",request_id,"m1","ask","--",protocol["prompts"][turn]]
    started=time.monotonic()
    print("DSH",project,"turn",turn,request_id,flush=True)
    with (trial/("response-%d.json"%turn)).open("xb") as out,(trial/("stderr-%d.txt"%turn)).open("xb") as err:
        r=subprocess.run(args,cwd=ROOT,stdout=out,stderr=err,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    write(trial/("timing-%d.json"%turn),dict(seconds=round(time.monotonic()-started,3),code=r.returncode))
    result=json.loads((trial/("response-%d.json"%turn)).read_bytes())
    print(result.get("status"),result.get("revision"),result.get("message","")[:600],flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("slug")
    p.add_argument("turn",type=int,choices=[0,1])
    args=p.parse_args()
    if not re.fullmatch(r"v9-[a-z][a-z0-9_-]{0,38}",args.slug):
        raise ValueError("仅允许专用验收项目")
    invoke(ROOT/".runs"/("m5-"+args.slug),Path(".runs/m1")/args.slug,args.turn)
