"""Read-only substitution trials against a verified assembly, independent of supplier identity."""
from hashlib import sha256
from itertools import product
import math
from pathlib import Path

from . import m1_geometry as geometry, m1_reserve_solids as reserve
from .m1_store import _check


def _turns():
    """The 24 proper signed axis permutations, in the same XYZ order as cq.Location."""
    seen = set()
    for rx,ry,rz in product((0,90,-90,180), repeat=3):
        indices = [1,2,3]
        for i,steps in enumerate((rx,ry,rz)):
            a,b=(i+1)%3,(i+2)%3
            for _ in range((steps//90)%4):
                indices[a],indices[b]=-indices[b],indices[a]
        order=tuple(indices)
        if order not in seen:
            seen.add(order)
            yield (rx,ry,rz),order


def _profile(shape):
    """Measure exposed planar datums. Never treat an interior PCB as the bottom of a module."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    m=geometry._measure(shape)
    middle=[(x+y)/2 for x,y in zip(m["min"],m["max"])]
    area={}
    for f in shape.Faces():
        if f.geomType()!="PLANE":
            continue
        n=f.normalAt().toTuple()
        k=max(range(3),key=lambda j:abs(n[j]))
        if any(abs(n[j])>1e-8 for j in range(3) if j!=k):
            continue
        side=(k+1)*(1 if n[k]>0 else -1)
        limit=m["max" if side>0 else "min"][k]
        if abs(f.Center().toTuple()[k]-limit)>1e-5:
            continue
        value=f.Area()
        if value<=area.get(side,{}).get("area",0):
            continue
        bounds=Bnd_Box()
        BRepBndLib.AddOptimal_s(f.wrapped,bounds,False,False)
        lo,hi=bounds.Get()[:3],bounds.Get()[3:]
        area[side]=dict(area=value,point=[(x+y)/2 for x,y in zip(lo,hi)],
                        ratio=value/math.prod(v for j,v in enumerate(m["size"]) if j!=k))
    return dict(center=middle,faces=area,size=m["size"])


def _transform(vector, order):
    return [vector[abs(j)-1]*(1 if j>0 else -1) for j in order]


def _poses(old, candidate):
    """Rank axes by size, then align corresponding broad outer faces and compare their overhangs."""
    ref,new=_profile(old),_profile(candidate)
    pairs=[]
    for rot,order in _turns():
        size=list(map(abs,_transform(new["size"],order)))
        # Relative errors capped at 1 can perversely prefer putting a thin
        # board on edge inside a much thicker module. Squared log ratios
        # preserve the ordering of the three lengths, independent of units.
        error=sum(math.log(a/b)**2 for a,b in zip(size,ref["size"]))
        signs={k:order[k-1] for k in (1,2,3)}
        signs.update({-k:-v for k,v in signs.copy().items()})
        ranks=[]
        for axis in (-3,3,-2,2,-1,1):
            face=ref["faces"].get(axis)
            alt=new["faces"].get(signs[axis])
            if face and alt and min(face["ratio"],alt["ratio"])>=.25:
                ranks.append((min(face["area"],alt["area"]),axis,face,alt))
        if ranks:
            weight,axis,face,alt=max(ranks,key=lambda r:r[0])
            src,dst=alt["point"],face["point"]
            datum=dict(method="outer_plane",axis=("-" if axis<0 else "+")+"XYZ"[abs(axis)-1],
                       reference_area_mm2=face["area"],candidate_area_mm2=alt["area"],
                       world_mm=dst,local_mm=src)
        else:
            weight=0
            src,dst=new["center"],ref["center"]
            datum=dict(method="bounds_center",world_mm=dst,local_mm=src)
        translation=[a-b for a,b in zip(dst,_transform(src,order))]
        delta=[a+b-c for a,b,c in zip(_transform(new["center"],order),translation,ref["center"])]
        # An asymmetric projection (e.g. connector overhang) helps rank the
        # two ends. It is not evidence of which one the buyer will receive.
        score=(round(error,8),-round(weight,6),round(math.hypot(*delta),6))
        pairs.append((score,dict(rotation=list(rot),offset=translation,datum=datum)))
    pairs.sort(key=lambda v:v[0])
    best=pairs[0][0]
    tied=sum(score==best for score,_ in pairs)
    # Always retain genuinely different placements even for identical outer sizes.
    return [v for score,v in pairs if score[:2]==best[:2]][:4],tied


def _requirements(task, placed, measurements, cq):
    slot=task["slot"]
    rows={}
    if slot.get("size"):
        size=reserve._vector(slot["size"],.00001,100000)
        delta=[round(a-b,6) for a,b in zip(measurements["size"],size)]
        rows["reserve"]=dict(size_mm=size,excess_mm=[max(x,0) for x in delta],
                             status="over" if max(delta)>1e-5 else "within_size")
    if req:=slot.get("user_envelope"):
        local=placed.moved(cq.Location(*task["old_offset"],*task["old_rotation"]).inverse)
        observed=geometry._measure(local)["size"]
        expected=reserve._vector(req["local_mm"],.00001,100000)
        rows["whole_part"]=dict(target_mm=expected,readback_mm=observed,
            status="different" if max(abs(x-y) for x,y in zip(observed,expected))>1e-5 else "same_size",
            source_revision=req.get("source_revision"))
    return rows


def worker(task):
    import cadquery as cq
    from . import m6_candidate_clearance as clearance, m6_candidate_port
    path=Path.cwd()/"fit-candidate.step"
    if sha256(path.read_bytes()).hexdigest()!=task["candidate_sha256"]:
        raise ValueError("候选模型摘要不符")
    candidate=geometry._read_component(path,cq)
    reserve._verify(geometry._measure(candidate),task["source_mm"])
    world=clearance.load_world(cq,task["part"],task["parts"],assembly_sha256=task["assembly_sha256"])
    old=clearance.original(world)
    poses,tied=([task["pose"]],1) if task.get("pose") else _poses(old,candidate)
    rows=[]
    for pose in poses:
        position=cq.Location(*pose["offset"],*pose["rotation"])
        follow=task.get("follow")
        if follow:
            carrier=follow["carrier"]
            before=cq.Location(*reserve._vector(carrier["offset"]),*reserve._vector(carrier["rotation"]))
            change=cq.Location(*task["old_offset"],*task["old_rotation"])*before.inverse
            position=change*position
        placed=candidate.moved(position)
        comparison=clearance.compare_world(cq,placed,world)
        row=dict(pose=pose,comparison=comparison)
        if comparison["complete"]:
            row.update(_requirements(task,placed,comparison["candidate_mm"],cq))
            row["tools"]=m6_candidate_port.evaluate(cq,old,placed,task["tools"])
            gaps={p["part"]:p["distance_mm"] for p in comparison["pairs"]}
            row["separations"]=[dict(part=part,required_mm=v,measured_mm=gaps[part],
                status="short" if gaps[part]<v-1e-5 else "not_short")
                for part,v in task["gaps"] if part in gaps]
            if follow:
                box,frame=_sweep(cq,world,change,task["probe"],follow)
                row["probe"]={**_probe_report(cq,clearance,world,placed,box),**frame}
                if mount:=task["slot"].get("mount"):
                    from . import m6_reference_seat
                    row["reference_seat"]=m6_reference_seat.evaluate(cq,placed,world,mount)
            elif task.get("probe"):
                row["probe"]=_probe(cq,clearance,world,placed,task["probe"])
        rows.append(row)
        if not comparison["complete"]:
            break
    return dict(poses=rows,planned=len(poses),equally_ranked=tied,
                orientation_count=1 if task.get("pose") else 24)


def _bounds(values):
    if not isinstance(values,list) or len(values)!=6:
        raise ValueError("试探空间需给出世界坐标下的两角 XYZ")
    lo,hi=reserve._vector(values[:3]),reserve._vector(values[3:])
    reserve._vector([b-a for a,b in zip(lo,hi)],.001,10000)
    return lo+hi


def _sweep(cq,world,change,values,follow):
    """Move a face with its carrier, then extend its straight sweep outside all current parts."""
    bounds=_bounds(values)
    lo,hi=bounds[:3],bounds[3:]
    axis,width=follow["axis"],follow["width"]
    if type(axis) is not int or not 1<=abs(axis)<=3 or type(width) is not int or width not in range(3):
        raise ValueError("通道方向无效")
    i,sign=abs(axis)-1,1 if axis>0 else -1
    if i==width:
        raise ValueError("通道宽度方向应垂直于插入方向")
    section=[hi[k]-lo[k] for k in (width,3-i-width)]
    if (not isinstance(follow["section_mm"],list) or len(follow["section_mm"])!=2
            or any(type(n) not in (int,float) or not math.isclose(x,n,abs_tol=1e-6)
                   for x,n in zip(section,follow["section_mm"]))):
        raise ValueError("通道截面与原始试排不一致")
    center=[(a+b)/2 for a,b in zip(lo,hi)]
    center[i]=lo[i] if sign>0 else hi[i]
    def point(v):
        return cq.Vertex.makeVertex(*v).moved(change).Center()
    start=point(center)
    def direction(j,scale):
        v=center.copy()
        v[j]+=scale
        return (point(v)-start).normalized()
    outward,across=direction(i,sign),direction(width,1)
    xyz=outward.toTuple()
    distance=max(sum((bounds["max" if u>0 else "min"][k]-x)*u
                     for k,(u,x) in enumerate(zip(xyz,start.toTuple())))
                 for _,bounds in world.pieces.values())
    length=max(hi[i]-lo[i],distance+1.)
    plane=cq.Plane(origin=start,xDir=across,normal=outward)
    box=cq.Workplane(plane).rect(*section).extrude(length).val()
    return box,dict(start_mm=list(start.toTuple()),width_axis=list(across.toTuple()),
                    direction=list(xyz),travel_mm=length)


def _probe(cq,clearance,world,placed,values):
    bounds=_bounds(values)
    lo,hi=bounds[:3],bounds[3:]
    box=cq.Solid.makeBox(*(b-a for a,b in zip(lo,hi)),cq.Vector(*lo))
    return dict(_probe_report(cq,clearance,world,placed,box),bounds_mm=bounds)


def _probe_report(cq,clearance,world,placed,box):
    check=clearance.compare_world(cq,box,world,replacement=placed)
    result={k:check[k] for k in ("complete","status","blockers","contacts","min_distance_mm")}
    result.update(assumption=True,
                  scope="仅核对假设长方体与替换后各件的空间关系。真实插头形状、插合深度和移动方式待核对。")
    if not check["complete"]:
        result["reason"]=check["reason"]
    else:
        # Touching a mating face should not hide the distance to the nearest wall.
        nearby=min(p["distance_mm"] for p in check["pairs"] if p["part"]!=world.part)
        result["nearest_other_mm"]=nearby
        result["pairs"]=[p for p in check["pairs"] if p["status"]!="clear"
                        or p["distance_mm"]==nearby or p["part"]==world.part]
        result["checked_parts"]=len(check["pairs"])
    return result


def _arguments(args):
    if "b" in args or "page" in args:
        raise ValueError("外部件试排只指定被替换零件 a，不能同时比较 b 或分页")
    if "rotation" in args or "offset" in args:
        return dict(rotation=reserve._vector(args.get("rotation"),-3600,3600),
                    offset=reserve._vector(args.get("offset")),datum=dict(method="specified"))
    return None


def compare(folder,report,record,step,args,*,follow=None):
    """Return deterministic static facts, never a model binding or an approval."""
    key=args["a"]
    pose=_arguments(args)
    probe=_bounds(args["probe"]) if "probe" in args else None
    if probe and not pose:
        raise ValueError("试探空间需同时指定候选 rotation 和 offset")
    matching=[p for p in report["design"]["parts"] if p["id"]==key]
    if len(matching)!=1:
        raise ValueError("需要装配中唯一的被替换零件 ID")
    part=matching[0]
    parts=reserve._evidence(report["measurements"])
    if key not in parts or len(parts)<2:
        raise ValueError("需要总装中有读回记录的原件和相邻零件")
    slots=[s for s in (report.get("integration") or {}).get("slots",[]) if s.get("part")==key]
    slot=slots[0] if len(slots)==1 else {}
    src=record["measurement"]
    tools=[dict(index=i,**{k:t[k] for k in ("at","axis","radius","length")}) for i,t in
           enumerate((report["design"].get("motion") or {}).get("tools",[])) if t.get("part")==key]
    gaps=[(m["b"] if m["a"]==key else m["a"],m["value"])
          for m in report["design"].get("mates",[]) if m["kind"]=="gap" and key in (m["a"],m["b"])]
    path=folder/"assembly.step"
    _check(path)
    if path.stat().st_size>geometry._MAX_ARTIFACTS:
        raise ValueError("总装超出读取限制")
    assembly=sha256(path.read_bytes()).hexdigest()
    original=(report.get("motion") or {}).get("source_sha256")
    if original and original!=assembly:
        raise ValueError("总装与当前运动报告不同")
    result=reserve._run_step_worker(folder,parts,"candidate_fit",candidate_bytes=step,part=key,
          assembly_sha256=assembly,candidate_sha256=record["step_sha256"],
          source_mm={k:src[k] for k in ("min","max","size","volume","solids")},
          old_offset=part.get("offset",[0,0,0]),old_rotation=part.get("rotation",[0,0,0]),
          slot={k:slot[k] for k in ("size","user_envelope","mount") if k in slot},tools=tools,gaps=gaps,
          pose=pose,probe=probe,follow=follow)
    from . import m2_assets
    reference=m2_assets.reference_only(record)
    for row in result["poses"]:
        row["assessment"],row["note"]=_assessment(row)
        if probe:
            state=row.get("probe",{}).get("status","unknown")
            row["note"]+={"interference":"假设通道与零件相交。","contact":"假设通道接触零件。",
                "clear":"假设通道与已建模零件分离。","unknown":"假设通道未完成核对。"}[state]
    return dict(project=report["project"],revision=report["revision"],part=key,
                candidate=record["id"],candidate_sha256=record["step_sha256"],assembly_sha256=assembly,
                automatic=not pose,previous_size_mm=parts[key]["size"],reference_only=reference,**result,
                scope="仅对当前几何做静态假设试排。外包未超限不证明实际安装。需另核同款、承托、配合、插接和装入路径。未更改装配或选型。")


def _assessment(row):
    """Describe this one placement. Never turn best-effort alignment into an approval."""
    comparison=row["comparison"]
    if not comparison["complete"]:
        return "unknown","未能完成逐件比较，不能判断能否装入。"
    if row.get("whole_part",{}).get("status")=="different":
        return "whole_part_mismatch","候选外形与指定的整件尺寸不符，不能直接替换。"
    if comparison["blockers"]:
        return "interference","这个位置与其他零件相交，需调整后复查。"
    if row.get("reserve",{}).get("status")=="over":
        return "over_reservation","候选超过预留尺寸，需重新安排空间。"
    if any(g["status"]=="short" for g in row["separations"]):
        return "insufficient_gap","这个位置未留足设计要求的净距。"
    for t in row["tools"]:
        if t["status"]=="changed":
            return "anchor_changed",t["note"]
    if comparison["contacts"]:
        return "contact","候选与邻件接触，需确认接触面和实际固定方式。"
    return "position_unverified","未见静态相交，仍需核对安装位置、固定和插接。"
