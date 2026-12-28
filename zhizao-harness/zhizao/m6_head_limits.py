"""Reusable finished-head diameter screens derived from individual STEP seats.

No BOM text, inferred screw series or global part box is a seat measurement.
The nominal interval applies to the measured flat shoulder, not to another
axial seat a larger or smaller head might encounter. Neither interval is an
approval of thread engagement, clamping load, strength, or assembly access.
"""
from __future__ import annotations

from decimal import Decimal
from itertools import combinations
import math

from .m1_rules import EPS_MM


_EPS=Decimal(str(EPS_MM))
_FEATURE={"bore":"承面孔口","edge":"承面外边","neighbor":"相邻开口","entry":"沉孔入口",
          "peer_head":"相邻同径螺钉头"}


def _mm(value):
    if type(value) not in (int,float) or not math.isfinite(value):
        raise ValueError("缺少有限的毫米读数")
    return Decimal(str(value))


def _positive(value):
    number=_mm(value)
    if number<=0:
        raise ValueError("尺寸须为正数")
    return number


def contains(interval,diameter_mm):
    """Test a diameter without padding either bound with a geometry tolerance."""
    if not isinstance(interval,dict) or interval.get("status") not in ("known","empty"):
        return None
    try:
        d=_mm(diameter_mm)
        return _mm(interval["min_mm"])<d<=_mm(interval["max_mm"])
    except (KeyError,ValueError,OverflowError):
        return None


def _plane(g,h):
    s=h.get("head_seat") or {}
    if (s.get("method")!="step_plane_ring" or
            (s.get("status"),s.get("reason")) not in
            (("pass",None),("pending","overhang"),("pending","neighbor"))):
        raise ValueError("没有唯一可量的平面承托记录")
    if _mm(g.get("washer_mm",0))!=0:
        raise ValueError("不能以头径替代垫片的实际内外径")
    mouth=h.get("mouth_probes",{}).get(g["head"]) or {}
    if (mouth.get("method")=="step_axis" and mouth.get("part")==g["head"]
            and _mm(mouth.get("distance_mm"))<=_EPS):
        raise ValueError("头侧轴向孔口被自身实体封闭")
    bore=_positive(s.get("bore_diameter_mm"))
    edge=_positive(s.get("edge_distance_mm"))
    head=_positive(s.get("head_diameter_mm"))
    if ("head_diameter_mm" in g and abs(_positive(g["head_diameter_mm"])-head)>_EPS or
            "edge_margin_mm" in s and abs(_mm(s["edge_margin_mm"])-edge+head/2)>_EPS or
            "edge_land_mm" in s and abs(_mm(s["edge_land_mm"])-edge+bore/2)>_EPS):
        raise ValueError("承面读数与本组孔径或头径不一致")
    upper={"edge":2*edge}
    if "neighbor_margin_mm" in s:
        # The signed clearance was measured from the *current* head radius.
        upper["neighbor"]=head+2*_mm(s["neighbor_margin_mm"])
    elif s.get("reason")=="neighbor":
        raise ValueError("缺相邻开口的距离")
    if min(upper.values())<bore-2*_EPS:
        raise ValueError("承面边界与完整圆孔证据矛盾")
    if (s["status"]=="pass" and min(upper.values())<head-2*_EPS or
            s.get("reason")=="overhang" and upper["edge"]>=head or
            s.get("reason")=="neighbor" and upper["neighbor"]>=head):
        raise ValueError("承面结论与实测边距不一致")
    return bore,upper


def _profile(g,h,bore):
    """Only use the head part. A blind threaded pilot is not a clearance bore."""
    pid=g["head"]
    parts=h.get("profiles",{}).get(pid) or []
    if not parts:
        raise ValueError("没有头侧孔段")
    recess=_mm(h.get("recess_mm"))
    if recess<0:
        raise ValueError("沉孔深度无效")
    depth=Decimal(0)
    entry,throat=[],[]
    for band in parts:
        diameter=_positive(band.get("diameter_mm"))
        (entry if depth<recess-_EPS else throat).append(diameter)
        if len(throat)==1 and abs(depth-recess)>_EPS:
            raise ValueError("孔段起点与承面不一致")
        depth+=_positive(band.get("length_mm"))
    if not throat or abs(throat[0]-bore)>_EPS:
        raise ValueError("头侧通孔与承面孔径不对应")
    return entry,throat,depth-recess


def _offset(g,h,throat,length):
    """Worst parallel translation of a cylindrical shank in this through stack.

    This is a what-if screen, not a tolerance, observed displacement, or a
    required amount of play. No tilt, thread centring or far-side constraint
    is inferred. Verify the measured span really runs to the mating face.
    """
    pid=g["head"]
    mouth=h.get("mouth_probes",{}).get(pid) or {}
    if (mouth.get("method") not in ("step_axis","box_clear") or mouth.get("part")
            or "distance_mm" in mouth or not mouth.get("limit_mm") or _mm(mouth["limit_mm"])<=0):
        raise ValueError("头侧孔口未证实开放")
    center=h.get("center") or []
    seat=h["head_seat"].get("center_mm") or []
    axis=g.get("axis")
    if axis not in ("x","y","z") or len(center)!=3 or len(seat)!=3:
        raise ValueError("缺少承面到配合面的轴向位置")
    k="xyz".index(axis)
    distance=[abs(_mm(a)-_mm(b)) for a,b in zip(center,seat)]
    if abs(distance[k]-length)>_EPS or any(v>_EPS for i,v in enumerate(distance) if i!=k):
        raise ValueError("头侧孔段没有连续到达配合面")
    rod=_positive(g.get("diameter_mm"))
    if any(c.get("field")=="diameter_mm" and abs(_positive(c.get("mm"))-rod)>_EPS
           for c in (g.get("bom") or {}).get("nominals",[])):
        raise ValueError("声明杆径与清单尺寸不一致")
    space=min(throat)-rod
    if space<0:
        raise ValueError("杆径大于已测头侧通孔")
    return space/2


def _peers(planes):
    """Equal heads on the same side of a common plane must also clear each other."""
    for group in planes.values():
        for (a,ax,az),(b,bx,bz) in combinations(group,2):
            if abs(az-bz)>_EPS:
                continue
            distance=sum((x-y)**2 for x,y in zip(ax,bx)).sqrt()
            yield a,b,distance


def _interval(rows,peers,screen=False):
    lower,upper=[],[]
    for ref,bore,bounds,offset in rows:
        e=offset if screen else Decimal(0)
        location={**ref,"offset_mm":float(e)} if screen else ref
        lower.append((bore+2*e,dict(location,feature="bore")))
        upper.extend((value-2*e,dict(location,feature=name)) for name,value in bounds.items())
    for a,b,distance in peers:
        first,second=rows[a],rows[b]
        link=dict(first[0],feature="peer_head",peer=second[0])
        if screen:
            distance-=first[3]+second[3]
            link.update(offset_mm=float(first[3]),peer_offset_mm=float(second[3]))
        upper.append((distance,link))
    lo=max(v for v,_ in lower)
    hi=min(v for v,_ in upper)
    return dict(status="known" if lo<hi else "empty",min_mm=float(lo),max_mm=float(hi),
                min_inclusive=False,max_inclusive=True,
                lower_by=[r for v,r in lower if v==lo],upper_by=[r for v,r in upper if v==hi])


def _describe(interval):
    if interval["status"]=="empty":
        return "无共同区间"
    return f" ({interval['min_mm']:.12g}, {interval['max_mm']:.12g}] mm"


def _summary(result):
    if result["nominal"] is None:
        return "头径范围待核。"+result["unknown"][0]+"。"
    nominal=result["nominal"]
    label="加工后成品" if result["scope"]=="finished" else "同轴平底"
    def where(which):
        r=nominal[which][0]
        peer=f"与第 {r['peer']['hole']} 孔" if r.get("peer") else ""
        return f"{r['head']} 第 {r['hole']} 孔{peer}的{_FEATURE[r['feature']]}"
    text=(f"{label}头径{_describe(nominal)}，下限不含、上限含。"
          f"下限来自{where('lower_by')}，上限来自{where('upper_by')}。")
    if result["scope"]=="finished":
        text+="不可作为毛坯头径要求。"
    if result["offset_screen"]:
        text+="按杆孔间隙作平行偏移筛查"+_describe(result["offset_screen"])+"，仅供复核。"
    else:
        text+="偏移筛查证据不足。"
    return text+"仅限当前承面，仍需核对公差、工具和强度。"


def _limits(groups,line):
    rows,unknown,missing=[],[],[]
    planes={}
    scopes={"finished" if g.get("head_processing") else "nominal" for g in groups}
    scope="mixed" if len(scopes)>1 else next(iter(scopes),"nominal")
    if not groups:
        unknown.append("没有对应的紧固孔组")
    if scope=="mixed":
        unknown.append("同一行含直接安装与加工后安装两种要求，需分开核对毛坯和成品")
    expected=0
    rods=set()
    for g in groups:
        head=g.get("head")
        holes=g.get("holes")
        count=g.get("count")
        if (not head or g.get("kind") not in ("self_tap","threaded","bolt_nut") or
                type(count) is not int or count<1 or not isinstance(holes,list)):
            unknown.append("孔组用途、头侧或孔数未确定")
            continue
        expected+=count
        if len(holes)!=count:
            unknown.append(f"{head} 声明 {count} 孔，只有 {len(holes)} 条记录")
        for n,h in enumerate(holes,1):
            prefix=f"{head} 第 {n} 孔"
            ref=dict(mate=g.get("mate"),head=head,hole=n)
            try:
                bore,bounds=_plane(g,h)
            except (ValueError,AttributeError,TypeError,OverflowError) as exc:
                unknown.append(f"{prefix} · {exc}")
                continue
            offset=None
            try:
                entry,throat,length=_profile(g,h,bore)
                if entry:
                    bounds["entry"]=min(entry)
                offset=_offset(g,h,throat,length)
                rods.add(_positive(g["diameter_mm"]))
            except (ValueError,AttributeError,TypeError,OverflowError) as exc:
                missing.append(f"{prefix} · {exc}")
            axis=g.get("axis")
            directions=h.get("directions")
            side=directions.get(head) if isinstance(directions,dict) else None
            center=h["head_seat"].get("center_mm")
            if (axis in ("x","y","z") and side in ("+"+axis.upper(),"−"+axis.upper(),"-"+axis.upper())
                    and isinstance(center,(list,tuple)) and len(center)==3):
                try:
                    at=list(map(_mm,center))
                    level=at.pop("xyz".index(axis))
                    planes.setdefault((head,axis,side[0]=="+"),[]).append((len(rows),at,level))
                except (ValueError,OverflowError):
                    unknown.append(f"{prefix} · 承面孔心坐标不可用")
            rows.append((ref,bore,bounds,offset))
    peers=list(_peers(planes))
    if any(distance<=_EPS for _,_,distance in peers):
        unknown.append("同一位置有重复孔记录")
    if len(rods)>1:
        missing.append("同一采购行的各孔组声明了不同杆径，不能推导共同偏移范围")
    nominal=_interval(rows,peers) if rows and not unknown else None
    screen=_interval(rows,peers,True) if nominal and not missing else None
    result=dict(line=line,groups=len(groups),holes=expected,measured=len(rows),scope=scope,
                status=nominal["status"] if nominal else "unknown",nominal=nominal,
                offset_screen=screen,unknown=unknown,offset_unknown=missing)
    result["summary"]=_summary(result)
    return result


def group_limits(group):
    """Nominal and optional clearance-offset bounds for one current hole group."""
    if not isinstance(group,dict):
        return _limits([],None)
    return _limits([group],group.get("line"))


def bill_limits(groups,line):
    """Intersect every measured hole on this exact 1-based bill line."""
    if type(line) is not int or line<1:
        return _limits([],None)
    rows=[g for g in groups or [] if isinstance(g,dict) and type(g.get("line")) is int and g["line"]==line]
    return _limits(rows,line)
