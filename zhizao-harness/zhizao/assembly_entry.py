"""Find conservative outside approaches to the sampled insertion strokes.

All offsets are translations from the final pose in the assembly STEP frame.
Never check against a future component or treat a bench move as a hull move.
"""
from hashlib import sha256
from math import ceil, isfinite
import json


def _extent(boxes,parts,offset):
    return [[fn(getattr(boxes[p],axis+edge) for p in parts)+d for axis,d in zip("xyz",offset)]
            for fn,edge in ((min,"min"),(max,"max"))]


def _apart(left,right):
    return any(x>v+1e-5 or u>y+1e-5 for x,y,u,v in zip(*left,*right))


def _approaches(fixed,at,via):
    """Try short routes first. Never overshoot a straight stroke and reverse."""
    directions=[]
    for axis in (2,1,0):
        for sign in (1,-1):
            if via[axis]*sign<0 and sum(bool(x) for x in via)==1:
                continue
            gap=(fixed[1][axis]-at[0][axis] if sign>0 else at[1][axis]-fixed[0][axis])
            distance=ceil((gap+2)*10-1e-5)/10
            start=list(via)
            start[axis]+=sign*distance
            directions.append((distance,start))
    return [s for _,s in sorted(directions,key=lambda r:r[0])]


def _sweep(moving,installed,via,start,boxes,world,cq,budget):
    """Each moving box swept along one axis is a single solid prism."""
    for pid in moving:
        low,high=_extent(boxes,[pid],via)
        shift=[a-b for a,b in zip(start,via)]
        low=[v+min(0,d) for v,d in zip(low,shift)]
        high=[v+max(0,d) for v,d in zip(high,shift)]
        prism=None
        for other in installed:
            if _apart((low,high),_extent(boxes,[other],(0,0,0))):
                continue
            if not budget[0]:
                return "limit"
            budget[0]-=1
            try:
                if prism is None:
                    prism=cq.Solid.makeBox(*(b-a for a,b in zip(low,high)),tuple(low))
                clearance=prism.distance(world[other])
            except Exception:
                return "geometry"
            if not isfinite(clearance):
                return "geometry"
            if clearance<=1e-5:
                return (pid,other)
    return None


def _digest(row,source):
    return sha256(json.dumps([row,source],sort_keys=True,allow_nan=False).encode()).hexdigest()


def extend(sequence,world,boxes,cq,checks,source):
    if sequence.get("status")!="ordered":
        return
    budget=[128]
    paths={row["id"]:row for row in sequence["paths"]}
    groups={g["root"]:g for g in sequence.get("subassemblies",[])}
    for section in [*groups.values(),sequence]:
        for step in section["steps"]:
            keys=step["paths"]
            if step["action"]!="place" or not keys or not step["installed"]:
                continue
            installed=step["installed"]
            moving=(groups[step["part"]]["parts"] if section is sequence and step["part"] in groups
                    else [step["part"]])
            offsets={tuple(paths[k]["from"]) for k in keys}
            fixed=_extent(boxes,installed,(0,0,0))
            if len(offsets)==1:
                via=list(offsets.pop())
                at=_extent(boxes,moving,via)
                if _apart(at,fixed):
                    continue
            else:
                via=None
            key="motion/entry/"+keys[0]
            row=dict(check=key,paths=keys,moving=moving,installed=installed,via_mm=via,
                     status="pending",attempts=[])
            label="、".join(moving)
            if via is None:
                detail=f"{label} 有多个不同的装入起点，尚未确定唯一外部路线。"
            else:
                detail=f"{label} 的末段起点在已装件包围盒内。未找到可确认的直线入口。"
                for start in _approaches(fixed,at,via):
                    hit=_sweep(moving,installed,via,start,boxes,world,cq,budget)
                    if hit is None:
                        row.update(status="extended",start_mm=start)
                        detail=(f"{label} 从相对终位 {start} mm 送至 {via} mm。"
                                "新增段各移动件的扫掠包围盒与当时已装实体分离。末段仍按采样检查。")
                        break
                    if isinstance(hit,str):
                        row["attempts"].append(dict(start_mm=start,unverified=hit))
                        detail+=("计算次数已达上限。" if hit=="limit" else "几何距离未能计算。")
                        if hit=="limit":
                            break
                    else:
                        row["attempts"].append(dict(start_mm=start,pair=list(hit)))
                if row["status"]=="pending":
                    blocked=sorted({a["pair"][1] for a in row["attempts"] if "pair" in a})
                    if blocked:
                        detail+="复核与 "+"、".join(blocked)+" 的空间，包络重叠不等同于实体碰撞。"
            step["entry"]=row
            checks.append(dict(id=key,name=label+" 外部装入通道",parts=sorted([*moving,*installed]),
                               status="pass" if row["status"]=="extended" else "pending",
                               detail=detail,value=None,unit="",entry_sha256=_digest(row,source)))


def checked_start(receipt,step,moving,via):
    """Consume a checked extension only in its original step and STEP revision."""
    row=step.get("entry") or {}
    if row.get("status")!="extended" or not step.get("paths"):
        return None
    key="motion/entry/"+step["paths"][0]
    start=row.get("start_mm")
    if (row.get("check")!=key or row.get("paths")!=step["paths"] or row.get("moving")!=sorted(moving)
            or row.get("installed")!=step["installed"] or row.get("via_mm")!=via
            or not isinstance(start,list) or len(start)!=3 or not via
            or not all(type(x) in (float,int) and isfinite(x) for x in start)
            or sum(a!=b for a,b in zip(start,via))!=1):
        return None
    proof=next((c for c in receipt.get("checks",[]) if c["id"]==key),{})
    if (proof.get("status")=="pass" and proof.get("parts")==sorted([*moving,*step["installed"]])
            and proof.get("entry_sha256")==_digest(row,receipt.get("source_sha256"))):
        return list(start)
    return None
