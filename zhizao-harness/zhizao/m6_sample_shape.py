"""Clip test coupons from the trusted assembly in an isolated CAD working directory."""
from __future__ import annotations

import math
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from .m1_geometry import _component, _cylinders, _identifier, _measure, _number, _read_component, _single
from .m1_rules import EPS_MM as EPS
from .m6_sample_walls import MARGIN
from .m6_types import obj, seq, MAX_FIT_SAMPLES


def _vector(raw):
    if not isinstance(raw,(tuple,list)) or len(raw)!=3:
        raise ValueError("坐标或旋转应有三个分量")
    return [_number(n) for n in raw]


def _ends(b,k):
    return b["center"][k]-b["length"]/2,b["center"][k]+b["length"]/2


def _bands(raw):
    rows=seq(raw,4096,"试印孔段",1)  # Same maximum as the source solid's face count.
    for b in rows:
        obj(b,"center diameter length axis internal direction","试印孔段")
        if b.get("axis") not in ("x","y","z") or b.get("internal") is not True:
            raise ValueError("试印需要沿世界坐标轴的完整内孔")
        _vector(b.get("center"))
        if not all(0<_number(b.get(key))<=10000 for key in ("length","diameter")):
            raise ValueError("孔段尺寸无效")
        if "direction" in b:
            direction=_vector(b["direction"])
            j="xyz".index(b["axis"])
            if any(abs(abs(v)-int(i==j))>EPS for i,v in enumerate(direction)):
                raise ValueError("孔段方向与声明轴不一致")
    axis=rows[0]["axis"]
    k="xyz".index(axis)
    ordered=sorted(rows,key=lambda b:b["center"][k])
    start=ordered[0]["center"]
    for a,b in zip(ordered,ordered[1:]):
        if (b["axis"]!=axis or math.hypot(*(v-start[i] for i,v in enumerate(b["center"]) if i!=k))>EPS
                or abs(_ends(a,k)[1]-_ends(b,k)[0])>EPS):
            raise ValueError("孔段必须同轴相邻，不能有缺口或重叠")
    return k,ordered


def _match(shape,cq,k,requested):
    """Require all attached bands, not just a matching pilot under a counterbore."""
    center=requested[0]["center"]
    same=[b for b in _cylinders(shape,cq) if b["internal"] and b["axis"]=="xyz"[k]
          and math.hypot(*(v-center[j] for j,v in enumerate(b["center"]) if j!=k))<=EPS]
    matches=[]
    for wanted in requested:
        found=[b for b in same if math.dist(b["center"],wanted["center"])<=EPS and
               all(abs(b[n]-wanted[n])<=EPS for n in ("diameter","length"))]
        if len(found)!=1:
            raise ValueError("STEP 未读回唯一且尺寸相符的完整孔段")
        matches.append(found[0])
        same.remove(found[0])
    lo,hi=_ends(matches[0],k)[0],_ends(matches[-1],k)[1]
    if any(_ends(b,k)[0]<=hi+EPS and _ends(b,k)[1]>=lo-EPS for b in same):
        raise ValueError("孔段声明不完整或同一位置有多个孔壁")
    return matches


def _matrix(loc):
    tr=loc.wrapped.Transformation()
    return [[tr.Value(i,j) for j in range(1,5)] for i in range(1,4)]


def _verify_stl(path,bounds,loc,k,bands,tolerance):
    """Check the exported mesh in local coordinates and both rims in world space."""
    import numpy as np
    if not 84<path.stat().st_size<=50000084:
        raise ValueError("试印网格为空或过大")
    data=path.read_bytes()
    count=struct.unpack_from("<I",data,80)[0]
    if not count or len(data)!=84+count*50:
        raise ValueError("试印 STL 面片数不符")
    faces=np.frombuffer(data,dtype=[("coords","<f4",(4,3)),("attribute","<u2")],offset=84)
    if not np.isfinite(faces["coords"]).all():
        raise ValueError("试印网格坐标无效")
    points=faces["coords"][:,1:].reshape(-1,3).astype(float)
    rounding=max(1e-5,float(np.abs(points).max())*2e-7)
    if any(np.max(np.abs(bound-bounds[key]))>tolerance+rounding for bound,key in
           ((points.min(axis=0),"min"),(points.max(axis=0),"max"))):
        raise ValueError("STL 外形与局部样件尺寸不符")
    matrix=np.array(_matrix(loc))
    world=points@matrix[:,:3].T+matrix[:,3]
    u,v=[j for j in range(3) if j!=k]
    for b in bands:
        for end in _ends(b,k):
            rim=world[np.abs(world[:,k]-end)<=rounding]
            x,y=rim[:,u]-b["center"][u],rim[:,v]-b["center"][v]
            on_circle=np.abs(np.hypot(x,y)-b["diameter"]/2)<=rounding
            angles=np.sort(np.arctan2(y[on_circle],x[on_circle]))
            if len(angles)<8 or np.diff(angles,append=angles[0]+math.tau).max()>.4:
                raise ValueError("STL 未保留完整的孔段边缘")
    return data


def _make(cq,world,row,folder):
    obj(row,"part offset rotation bands freeform backing","试印样件")
    pid=_identifier(row.get("part"))
    if pid not in world:
        raise ValueError("总装 STEP 没有该零件")
    shape,placement=world[pid]
    shape=_single(shape,cq)
    pos=cq.Location(*_vector(row.get("offset")),*_vector(row.get("rotation")))
    delta=_matrix(pos.inverse*placement)
    if any(abs(v-int(i==j))>(EPS if j==3 else 1e-8)
           for i,values in enumerate(delta) for j,v in enumerate(values)):
        raise ValueError("零件位姿与本版总装 STEP 不一致")
    freeform=row.get("freeform",False)
    if type(freeform) is not bool:
        raise ValueError("外形类型标记无效")
    k,requested=_bands(row.get("bands"))
    bands=_match(shape,cq,k,requested)
    # Margins bound an intersection. No material is added at an open end,
    # a thin floor, the edge of a part or an irregular outer surface.
    margin=max(b["diameter"] for b in bands)/2+MARGIN
    low=[value-margin for value in bands[0]["center"]]
    size=[2*margin]*3
    low[k]=_ends(bands[0],k)[0]-2
    size[k]=_ends(bands[-1],k)[1]+2-low[k]
    if backing:=row.get("backing"):
        side,extent=backing["side"],_number(backing["extent_mm"])
        if type(side) is not int or side not in (-1,1) or not 2<extent<=11:
            raise ValueError("试样背壁取样范围无效")
        if side<0:
            low[k]-=extent-2
        size[k]+=extent-2
    box=cq.Solid.makeBox(*size,tuple(low))
    crop=_single(shape.intersect(box),cq)
    _match(crop,cq,k,bands)
    local=_single(crop.moved(pos.inverse),cq)
    expected=_measure(local)
    step=folder/"crop.step"
    cq.exporters.export(local,str(step))
    restored=_single(_read_component(step,cq),cq)
    actual=_measure(restored)
    if (any(abs(a-b)>.0005 for key in ("min","max","size") for a,b in zip(expected[key],actual[key]))
            or not math.isclose(expected["volume"],actual["volume"],rel_tol=1e-5,abs_tol=1e-5)):
        raise ValueError("样件 STEP 重读尺寸或体积不一致")
    _match(restored.moved(pos),cq,k,bands)
    stl=folder/"crop.stl"
    tolerance,angular=(.01,.10) if freeform else (.03,.15)
    if not restored.exportStl(str(stl),tolerance=tolerance,angularTolerance=angular,relative=False,parallel=False):
        raise ValueError("样件 STL 导出失败")
    return _verify_stl(stl,actual,pos,k,bands,tolerance)


def _read_world(stage,cq):
    source=stage/"assembly.step"
    if source.is_symlink() or not source.is_file():
        raise ValueError("试印需要本版总装 STEP")
    world={}
    for shape,name,loc,_ in cq.Assembly.load(str(source)):
        key=_identifier(name.split("/")[-1])
        if key in world:
            raise ValueError("总装 STEP 零件 ID 重复")
        world[key]=(_component([shape.moved(loc)],cq),loc)
    return world


def worker(task):
    """No model source, external paths or caller-chosen output names are accepted."""
    import cadquery as cq
    stage=Path.cwd()
    requests=seq(task.get("samples"),MAX_FIT_SAMPLES,"试印样件")
    if not requests:
        return {"samples":[]}
    try:
        world=_read_world(stage,cq)
    except Exception:
        return {"samples":[{"index":i,"ok":False,"reason":"本版总装 STEP 缺失、无效或零件 ID 重复"}
                           for i in range(len(requests))]}
    results=[]
    for i,row in enumerate(requests):
        target=stage/f"sample-{i}.stl"
        try:
            # A nearby wall may belong to a different island after clipping.
            # If so, keep the verified bore coupon and make no wall claim.
            retained=False
            try:
                with TemporaryDirectory(prefix="coupon-",dir=stage) as tmp:
                    data=_make(cq,world,row,Path(tmp))
                retained=bool(row.get("backing"))
            except Exception:
                if not row.get("backing"):
                    raise
                with TemporaryDirectory(prefix="coupon-",dir=stage) as tmp:
                    data=_make(cq,world,{k:v for k,v in row.items() if k!="backing"},Path(tmp))
            stream=target.open("xb")
            try:
                with stream:
                    stream.write(data)
            except OSError:
                target.unlink(missing_ok=True)
                raise
            results.append({"index":i,"ok":True,**({"backing":True} if retained else {})})
        except ValueError as exc:
            results.append({"index":i,"ok":False,"reason":str(exc).partition("\n")[0][:100] or "样件几何未通过"})
        except Exception:
            results.append({"index":i,"ok":False,"reason":"样件裁取、重读或导出失败"})
    return {"samples":results}
