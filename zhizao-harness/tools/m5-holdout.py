"""Read-only reference STEP and one clean DSH run. No project repair or second ask."""
from argparse import ArgumentParser
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
import json
import re
import subprocess
import time

import cadquery as cq
import numpy as np
from PIL import Image, ImageDraw


ROOT=Path(__file__).resolve().parents[1]
SIZE=900
AXES={"front":(0,2),"side":(1,2),"top":(0,1)}
CONTRACT={"provided":["front","height_mm"],"withheld":["side","top","three_sections","originating_STEP"],
          "iou_min":.90,"landmark_max":.05,"section_relative_error_max":.05,"height_error_mm":.1,
          "z_fractions":[.15,.5,.85],"landmarks":[.02,.1,.25,.5,.75,.9,.98],
          "alignment":"No rotation or rescaling. Center bounding boxes in XY, align lowest Z. World mm.",
          "scope":"Measured shape, not user style approval. Unknown interfaces and internal voids are withheld.",
          "failure":"A missing release is incomplete. The holdout never edits or resumes a project."}


def write(path,obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def exact_bounds(shape):
    # A triangulated OCC shape's default box includes tessellation deflection.
    # Measurements must always be made on the analytic geometry.
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box
    bounds=Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped,bounds,False,False)
    xyz=bounds.Get()
    return np.array(xyz[:3]),np.array(xyz[3:])


def extent(shape):
    low,high=exact_bounds(shape)
    return high-low


def read_shape(path):
    # Use independently imported STEP bodies, not preview vertices or model code.
    raw=cq.importers.importStep(str(path)).val()
    lo,hi=exact_bounds(raw)
    return raw.translate((-(lo[0]+hi[0])/2,-(lo[1]+hi[1])/2,-lo[2]))


def mesh(shape):
    vertices,faces=shape.tessellate(.006,.05)
    return np.array([p.toTuple() for p in vertices])[np.asarray(faces)]


def frame(tris,view):
    xy=np.vstack([t.reshape(-1,3) for t in tris])[:,AXES[view]]
    low,high=xy.min(0),xy.max(0)
    return (low+high)*.5, float(max(high-low)/(SIZE-84))


def render(tris,view,camera):
    origin,pixel=camera
    xy=np.rint((tris[:,:,AXES[view]]-origin)*[1,-1]/pixel+(SIZE-1)/2).astype("int32")
    im=Image.new("L",(SIZE,SIZE),0)
    draw=ImageDraw.Draw(im)
    for tri in xy:
        draw.polygon(tri.flatten().tolist(),fill=255)
    return np.asarray(im)>0


def save(mask,path):
    Image.fromarray(np.where(mask[:,:,None],[26,61,82],[255,255,255]).astype("uint8")).save(path)


def begin(trial,source,project):
    if trial.exists() or (ROOT/project).exists():
        raise FileExistsError("隔离目录或项目已存在，不能覆盖。")
    trial.mkdir(parents=True)
    shape=read_shape(source)
    height=round(float(extent(shape)[2]),3)
    tris=mesh(shape)
    front=render(tris,"front",frame([tris],"front"))
    ref=trial/"input.png"
    save(front,ref)
    message=(f"照这张正视图给我做一个总高 {height:g} 毫米的单件立体外形样件，正面轮廓重叠至少 90%，"
             "其他视角你按合理假设补足并说明不确定处，直接生成并交付能旋转的三维模型、STEP 和打印网格。"
             "只做离线设计，禁止联网检索或采购。")
    request_id=str(uuid4())
    filename=digest(ref)+".png"
    visual={"references":[{"file":filename,"view":"front","min_iou":.90}]}
    protocol={"started_utc":datetime.now(timezone.utc).isoformat(),"height_mm":height,
              "source":str(source.relative_to(ROOT)),"source_sha256":digest(source),
              "contract":CONTRACT,"message":message,"visual":visual,"request_id":request_id,
              "project":str(project.as_posix())}
    write(trial/"protocol.json",protocol)
    # Same content-addressed reference store and per-request inbox used by the
    # workbench. No source paths, STEP data or other views enter the project.
    meta=ROOT/project/".m1"
    (meta/"references").mkdir(parents=True)
    (meta/"inputs").mkdir()
    (meta/"references"/filename).write_bytes(ref.read_bytes())
    write(meta/"inputs"/(request_id+".json"),visual)
    args=["node","tools/dsh-run.cjs","--","--project",project.as_posix(),
          "--revision","0","--request-id",request_id,"m1","ask","--",message]
    print("Starting isolated DSH ask",project,request_id,"protocol",digest(trial/"protocol.json"),flush=True)
    start=time.monotonic()
    with (trial/"response.json").open("xb") as out, (trial/"stderr.txt").open("xb") as err:
        p=subprocess.run(args,cwd=ROOT,stdout=out,stderr=err,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    timing={"elapsed_s":round(time.monotonic()-start,3),"exit_code":p.returncode,
            "finished_utc":datetime.now(timezone.utc).isoformat(),"protocol_sha256":digest(trial/"protocol.json")}
    write(trial/"timing.json",timing)
    print(timing,flush=True)
    if (trial/"response.json").stat().st_size:
        r=read(trial/"response.json")
        print(r.get("status"),r.get("revision"),r.get("message","")[:300],flush=True)


def compare(truth,prediction,view,trial,contract):
    camera=frame([truth,prediction],view)
    a,b=render(truth,view,camera),render(prediction,view,camera)
    save(a,trial/(view+"-withheld.png" if view!="front" else "front-source.png"))
    save(b,trial/(view+"-delivery.png"))
    palette=np.array([[250,250,250],[220,107,41],[45,105,194],[25,93,88]],dtype="uint8")
    Image.fromarray(palette[a.astype("uint8")+2*b.astype("uint8")]).save(trial/(view+"-diff.png"))
    overlap=float((a&b).sum()/(a|b).sum())
    def landmark(mask,p):
        yy,xx=np.where(mask)
        y=round(yy.min()+(yy.max()-yy.min())*p)
        x=np.flatnonzero(mask[y])
        return [float(x.min()),float(y),float(x.max())] if x.size else None
    points=[]
    y,x=np.where(a)
    span=float(max(x.max()-x.min(),y.max()-y.min()))
    for t in contract["landmarks"]:
        left,right=landmark(a,t),landmark(b,t)
        offset=(float(max(np.hypot(left[k]-right[k],left[1]-right[1]) for k in (0,2))/span)
                if left and right else 1.)
        points.append({"height":t,"reference":left,"delivered":right,"relative_error":offset})
    max_error=max(p["relative_error"] for p in points)
    return {"provided":view=="front","iou":overlap,"landmark_max":max_error,
            "mm_per_pixel":camera[1],"landmarks":points,
            "pass":overlap>=contract["iou_min"] and max_error<=contract["landmark_max"]}


def section(shape,z):
    result=shape.intersect(cq.Face.makePlane(basePnt=(0,0,z),dir=(0,0,1)))
    if not result.Faces():
        return None
    width,depth,_=extent(result)
    voids=sum(len(f.innerWires()) for f in result.Faces())
    return {"width_mm":float(width),"depth_mm":float(depth),"material_mm2":result.Area(),"closed_voids":voids}


def evaluate(trial):
    protocol=read(trial/"protocol.json")
    timing=read(trial/"timing.json")
    if digest(trial/"protocol.json")!=timing["protocol_sha256"]:
        raise ValueError("原始协议发生变化")
    source=ROOT/protocol["source"]
    if digest(source)!=protocol["source_sha256"]:
        raise ValueError("原始实体发生变化")
    run=read(trial/"response.json")
    result={"protocol_sha256":timing["protocol_sha256"],"status":run.get("status"),"revision":run.get("revision"),
            "runtime":timing,"model_metrics":run.get("metrics"),"project":protocol["project"],
            "independent_pass":False,"style_approval":"unknown","unknown_interfaces":"withheld"}
    if run.get("revision")!=1 or run.get("status")!="published":
        result["note"]="No first release. Do not repair or substitute the model's output."
        write(trial/"evaluation.json",result)
        print(result["note"],run.get("status"),run.get("message","")[:400])
        return
    entry=next(r for r in run["history"] if r["revision"]==1)
    folder=ROOT/protocol["project"]/entry["path"]
    if digest(folder/"manifest.json")!=entry["sha256"]:
        raise ValueError("发布记录与清单不一致")
    manifest=read(folder/"manifest.json")
    for name,expected in manifest["hashes"].items():
        if digest(folder/name)!=expected:
            raise ValueError("交付文件与清单不一致")
    path=folder/"assembly.step"
    result.update(delivery_sha256=digest(path),manifest_files_verified=len(manifest["hashes"]),
                  withheld_until_release=timing["finished_utc"])
    actual=read_shape(path)
    truth=read_shape(source)
    model=mesh(actual)
    baseline=mesh(truth)
    contract=protocol["contract"]
    height=float(extent(truth)[2])
    nominal=float(extent(actual)[2])
    result["height"]={"truth_mm":height,"delivered_mm":nominal,"pass":abs(height-nominal)<=contract["height_error_mm"]}
    result["views"]={v:compare(baseline,model,v,trial,contract) for v in AXES}
    cuts=[]
    for t in contract["z_fractions"]:
        z=t*height
        a,b=section(truth,z),section(actual,z)
        errors={field:abs(b[field]-a[field])/a[field] for field in ("width_mm","depth_mm")} if a and b else {}
        cuts.append({"z_mm":z,"reference":a,"delivered":b,"relative_errors":errors,
                    "pass":bool(errors and max(errors.values())<=contract["section_relative_error_max"])})
    result["sections"]=cuts
    result["independent_pass"]=bool(result["height"]["pass"] and all(v["pass"] for v in result["views"].values()) and
                                    all(row["pass"] for row in cuts))
    result["note"]="Sections grade width and depth. Void counts and material area are observations only. No fit, style or manufacturing approval."
    write(trial/"evaluation.json",result)
    print("Manifest files verified",result["manifest_files_verified"],"height",result["height"])
    for view,v in result["views"].items():
        print(view,"IoU",round(v["iou"],4),"max landmark",round(v["landmark_max"],4),"pass",v["pass"])
    for row in cuts:
        print("section z",round(row["z_mm"],3),row["relative_errors"],"pass",row["pass"])
    print("overall",result["independent_pass"])


def main():
    parser=ArgumentParser()
    parser.add_argument("action",choices=["begin","evaluate"])
    parser.add_argument("slug")
    parser.add_argument("--source",type=Path)
    args=parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,38}",args.slug):
        raise ValueError("请使用新的测试代号。")
    trial=ROOT/".runs"/("m5-holdout-"+args.slug)
    project=Path(".runs/m1")/("v9-"+args.slug)
    if args.action=="begin":
        if args.source is None:
            raise ValueError("需给出已有真实三维 STEP 路径。")
        begin(trial,args.source.resolve(),project)
    else:
        evaluate(trial)


if __name__=="__main__":
    main()
