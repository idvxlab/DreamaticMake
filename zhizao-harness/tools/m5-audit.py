"""Offline verification of the two immutable releases of m5-collaboration.py."""
from hashlib import sha256
from pathlib import Path
import argparse
import json
import re

import cadquery as cq
from OCP.BRepBndLib import BRepBndLib
from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Cylinder


ROOT=Path(__file__).resolve().parents[1]


def load(path):
    return json.loads(path.read_bytes())


def bounds(shape):
    box=Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped,box,False,False)
    xyz=box.Get()
    return {"min":list(xyz[:3]),"max":list(xyz[3:]),"span":[b-a for a,b in zip(xyz[:3],xyz[3:])]}


def openings(case):
    # Look only for full analytic cylindrical boundaries parallel to Y.
    result=[]
    for face in case.Faces():
        surface=BRepAdaptor_Surface(face.wrapped,True)
        if surface.GetType()!=GeomAbs_Cylinder:
            continue
        cyl=surface.Cylinder()
        axis=cyl.Axis().Direction().Coord()
        if abs(axis[1])<.999999 or surface.LastUParameter()-surface.FirstUParameter()<6.28318:
            continue
        b=bounds(face)
        if b["span"][2]<3.99 or b["span"][2]>4.01:
            continue
        result.append({"diameter_mm":2*cyl.Radius(),"bounds":b})
    return result


def inspect(folder,entry):
    release=folder/entry["path"]
    manifest=release/"manifest.json"
    if sha256(manifest.read_bytes()).hexdigest()!=entry["sha256"]:
        raise ValueError("清单哈希不符")
    hashes=load(manifest)["hashes"]
    for key,digest in hashes.items():
        if sha256((release/key).read_bytes()).hexdigest()!=digest:
            raise ValueError("文件摘要不符")
    assembly=release/"assembly.step"
    objects={name.split("/")[-1]:shape.moved(pose) for shape,name,pose,_ in cq.Assembly.load(str(assembly))}
    case=objects["case"]
    module=objects["module"]
    box=bounds(case)
    cuts=[]
    for h in (.1,.5,1,1.5,2,3,5,15,32):
        z=box["min"][2]+h
        section=case.intersect(cq.Face.makePlane(basePnt=(0,0,z),dir=(0,0,1)))
        cuts.append({"height_mm":h,"depth_mm":bounds(section)["span"][1] if section.Faces() else None})
    report=load(release/"appearance.json")
    return {"revision":entry["revision"],"path":entry["path"],"verified_files":len(hashes),
            "assembly_sha256":hashes["assembly.step"],"component_step_sha256":hashes["module.step"],
            "bounds_mm":box,"section_depths":cuts,"opening_candidates":openings(case),
            "module_clearance_mm":case.distance(module),
            "module_overlap_mm3":case.intersect(module).Volume(),
            "ids":sorted(objects),"references":[{"view":v["view"],"iou":v.get("iou")} for v in report["references"]],
            "lock_results":[{k:v.get(k) for k in ("view","status","iou","revision","features","base_sha256")}
                            for v in report["locks"]]}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("slug")
    args=p.parse_args()
    if not re.fullmatch(r"v9-[a-z][a-z0-9_-]{0,38}",args.slug):
        raise ValueError("需要独立验收项目")
    folder=ROOT/".runs"/"m1"/args.slug
    output=ROOT/".runs"/("m5-"+args.slug)
    state=load(folder/".m1"/"state.json")
    releases=[inspect(folder,entry) for entry in state["history"]]
    result={"project":args.slug,"releases":releases,"status":state.get("last_status"),
            "scope":"尺寸及净距独立读回。底部各截面深度是形状变化的证据，审美仍由本人判断。锁定值来自交付外观报告。"}
    if len(releases)==2:
        first,second=releases
        result["same_component"]=first["component_step_sha256"]==second["component_step_sha256"]
        result["thinner_by_mm"]=first["bounds_mm"]["span"][1]-second["bounds_mm"]["span"][1]
        result["front_baseline_matched"]=all(v["base_sha256"]==first["assembly_sha256"] and
                                             v["status"]=="pass" for v in second["lock_results"]) and bool(second["lock_results"])
    (output/"audit.json").write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    for r in releases:
        print("revision",r["revision"],"mm",r["bounds_mm"]["span"],"clearance",r["module_clearance_mm"],
              "overlap",r["module_overlap_mm3"],"openings",r["opening_candidates"])
        print("bottom depth",[(s["height_mm"],round(s["depth_mm"],4)) for s in r["section_depths"]])
    print("delta",result.get("thinner_by_mm"),"matches",result.get("front_baseline_matched"))


if __name__=="__main__":
    main()
