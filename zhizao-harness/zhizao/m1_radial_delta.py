"""Prove a single radial edit in a common (usually assembly) coordinate system.

Run inside the resource-limited CAD worker. The caller binds the part, revision,
measurement and mate. No source code, paths or mutable face indices enter here.
"""
import math

from . import m1_geometry as geometry


_POS = 1e-6       # mm, accommodates a six-decimal STEP readback
_VOLUME = 1e-6    # mm³, absolute limit for a residual solid


def _spec(spec):
    def number(x):
        return type(x) in (int,float) and math.isfinite(x) and abs(x)<=100000
    if not isinstance(spec,dict):
        raise ValueError("缺少圆柱改动范围")
    geometry._identifier(spec.get("part"))
    center=spec.get("center")
    if (spec.get("axis") not in ("x","y","z") or type(spec.get("internal")) is not bool
            or type(spec.get("band")) is not bool or not isinstance(center,(list,tuple)) or len(center)!=3
            or not all(number(x) for x in center) or not all(number(spec.get(k)) and _POS<spec[k]<=10000
                                                           for k in ("length","old_mm","new_mm"))
            or abs(spec["old_mm"]-spec["new_mm"])<=_POS):
        raise ValueError("圆柱改动的轴、中心、长度或直径无效")
    if spec["band"] and (not spec["internal"] or spec["new_mm"]<=spec["old_mm"]):
        raise ValueError("局部延伸的完整圆周段只允许内孔扩孔")


def _near(a,b):
    return len(a)==len(b) and all(abs(x-y)<=_POS for x,y in zip(a,b))


def _extended_range(solid,wall,k,cq):
    """Resolve the ONE trimmed wall carrying this full band, including its rib.

    V can be negative and need not increase in the positive world direction.
    Only a verified, single stepped rim can extend the tool beyond the band.
    """
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder
    center=wall["center"]
    limits=(center[k]-wall["length"]/2,center[k]+wall["length"]/2)
    found=[]
    for face in solid.Faces():
        surface=BRepAdaptor_Surface(face.wrapped,True)
        if surface.GetType()!=GeomAbs_Cylinder:
            continue
        cylinder=surface.Cylinder()
        direction=cylinder.Axis().Direction().Coord()
        origin=cylinder.Location().Coord()
        u0,u1=surface.FirstUParameter(),surface.LastUParameter()
        if (geometry._axis(direction)!=wall["axis"] or abs(cylinder.Radius()*2-wall["diameter"])>_POS
                or abs(u1-u0-math.tau)>1e-7 or any(abs(center[j]-origin[j])>_POS for j in range(3) if j!=k)):
            continue
        v0,v1=surface.FirstVParameter(),surface.LastVParameter()
        span=geometry._ring_span(face,face.Edges(),cylinder,v0,v1)
        if not span or not _near(sorted(origin[k]+t*direction[k] for t in span),limits):
            continue
        point=cq.Vector(surface.Value((u0+u1)/2,sum(span)/2))
        if face.normalAt(point).dot(point-cq.Vector(*center))>=0:
            continue
        bounds=sorted(origin[k]+t*direction[k] for t in (v0,v1))
        if not _near(bounds,limits):
            found.append(tuple(bounds))
    if len(found)!=1:
        raise ValueError("未能唯一定位含完整圆周段的原位内孔壁")
    return found[0]


def _locate(solid,spec,diameter,cq):
    bands=[]
    walls=geometry._cylinders(solid,cq,bands)
    selected=[c for c in (bands if spec["band"] else walls)
              if c["axis"]==spec["axis"] and c["internal"] is spec["internal"]
              and abs(c["diameter"]-diameter)<=_POS and abs(c["length"]-spec["length"])<=_POS
              and _near(c["center"],spec["center"])]
    if len(selected)!=1:
        raise ValueError("原位未找到唯一的完整圆周段，请核对内外径、中心和两端面")
    wall=selected[0]
    k="xyz".index(wall["axis"])
    middle=wall["center"][k]
    bounds=(_extended_range(solid,wall,k,cq) if spec["band"] else
            (middle-wall["length"]/2,middle+wall["length"]/2))
    return wall,bounds


def axis_range(shape,spec,cq):
    """Return the original wall's true world-axis endpoints, in ascending order."""
    try:
        _spec(spec)
        return _locate(geometry._single(shape,cq),spec,spec["old_mm"],cq)[1]
    except ValueError:
        raise
    except Exception as err:
        raise ValueError("无法读取原圆柱面的轴向范围") from err


def _volume(shape):
    values=[s.Volume() for s in shape.Solids()]
    if any(not 0<v<=1e12 for v in values):
        raise ValueError("差集含无效实体体积")
    return math.fsum(values)


def _boolean(cq,left,right,*,common=False):
    """Distinguish a valid empty compound from a failed native operation."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common,BRepAlgoAPI_Cut
    from OCP.TopTools import TopTools_ListOfShape
    args,tools=TopTools_ListOfShape(),TopTools_ListOfShape()
    args.Append(left.wrapped)
    tools.Append(right.wrapped)
    op=BRepAlgoAPI_Common() if common else BRepAlgoAPI_Cut()
    op.SetArguments(args)
    op.SetTools(tools)
    op.SetNonDestructive(True)
    op.SetRunParallel(False)
    op.Build()
    if not op.IsDone() or op.Shape().IsNull():
        raise ValueError("圆柱改动的实体布尔运算未完成")
    shape=cq.Shape.cast(op.Shape())
    if not shape.isValid():
        raise ValueError("圆柱改动的实体布尔运算结果无效")
    return shape


def _proof(before,after,spec,cq):
    _spec(spec)
    a,b=geometry._single(before,cq),geometry._single(after,cq)
    wall,bounds=_locate(a,spec,spec["old_mm"],cq)
    new,changed=_locate(b,spec,spec["new_mm"],cq)
    if (not _near(bounds,changed) or not _near(wall["center"],new["center"])
            or abs(wall["length"]-new["length"])>_POS):
        raise ValueError("改动移动了圆柱轴线、全周段或实际端面")

    k="xyz".index(wall["axis"])
    start=list(wall["center"])
    start[k]=bounds[0]
    direction=tuple(int(j==k) for j in range(3))
    depth=bounds[1]-bounds[0]
    small,large=sorted((wall["diameter"]/2,spec["new_mm"]/2))
    def cylinder(r):
        return cq.Solid.makeCylinder(r,depth,pnt=tuple(start),dir=direction)
    ring=_boolean(cq,cylinder(large),cylinder(small))
    full=math.pi*depth*(large-small)*(large+small)
    if not math.isclose(_volume(ring),full,rel_tol=1e-7,abs_tol=1e-9):
        raise ValueError("理论圆环体积与刀具体积不符")
    # For a stepped rim some of the ring is air. Only original material in
    # the trimmed wall's true axial extent may be removed. A full straight
    # wall must gain/lose the whole annulus, including at blind-hole ends.
    expected=_boolean(cq,a,ring,common=True) if spec["band"] else ring
    required=_volume(expected)
    if required<=_VOLUME or len(expected.Solids())!=1:
        raise ValueError("圆环改动过小或涉及不连续的实体区域")
    removing=(spec["new_mm"]>spec["old_mm"])==spec["internal"]
    removed,added=_boolean(cq,a,b),_boolean(cq,b,a)
    remove_mm3,add_mm3=_volume(removed),_volume(added)
    delta,opposite=(removed,add_mm3) if removing else (added,remove_mm3)
    if opposite>_VOLUME or not delta.Solids():
        raise ValueError("发现反向增减料或缺少指定圆环改动")
    outside=_volume(_boolean(cq,delta,expected))
    missing=_volume(_boolean(cq,expected,delta))
    if outside+opposite>_VOLUME or missing>_VOLUME:
        raise ValueError(f"圆环范围外改动 {outside+opposite:g} mm³，范围内缺失 {missing:g} mm³")
    # Compare the independently computed positive solid volumes. Subtracting
    # the masses of two whole parts can lose precision on complex trimmed faces.
    if not math.isclose(_volume(delta),required,rel_tol=1e-7,abs_tol=_VOLUME):
        raise ValueError("实际增减料实体与规定圆环的体积不一致")
    return dict(status="pass",part=spec["part"],internal=wall["internal"],axis=wall["axis"],
                center=list(wall["center"]),length=wall["length"],axis_range_mm=list(bounds),
                old_mm=wall["diameter"],new_mm=new["diameter"],band=spec["band"],
                expected_mm3=required,removed_mm3=remove_mm3,added_mm3=add_mm3,
                outside_mm3=outside+opposite,missing_mm3=missing)


def validate(before,after,spec,cq):
    """Check both directed STEP differences, never the net mass change."""
    try:
        return _proof(before,after,spec,cq)
    except ValueError:
        raise
    except Exception as err:
        raise ValueError("无法完成圆柱改动的独立实体差集复核") from err
