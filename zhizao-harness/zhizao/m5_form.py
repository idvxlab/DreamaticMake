"""Bounded, declarative freeform sections for the isolated CAD worker."""
from __future__ import annotations

from math import cos, sin, radians, pi, hypot, isfinite
import json


def number(x, lo=-10000, hi=10000, name="尺寸"):
    if type(x) not in (int, float) or not lo <= x <= hi or not isfinite(x):
        raise ValueError(f"{name} 需为 {lo:g} 至 {hi:g} 范围的数值")
    return x


def rows(value, lo, hi, name):
    if not isinstance(value, list) or not lo <= len(value) <= hi:
        raise ValueError(f"{name} 需 {lo} 至 {hi} 项")
    return value


def _contour(station):
    # Parameter by polar angle to avoid the singular radial derivative
    # of the customary signed-power parametrization near the axes.
    z, cx, cy, width, depth, power, *twist = rows(station, 6, 7, "外形截面")
    number(z), number(cx), number(cy)
    number(width, .2, 5000), number(depth, .2, 5000)
    number(power, 1.4, 8, "超椭圆指数")
    angle = radians(number(twist[0], -360, 360) if twist else 0)
    points = []
    for i in range(48):
        theta = 2*pi*i/48
        c, s = cos(theta), sin(theta)
        r = .5/(abs(c)**power+abs(s)**power)**(1/power)
        x, y = width*c*r, depth*s*r
        points.append((cx+x*cos(angle)-y*sin(angle), cy+x*sin(angle)+y*cos(angle)))
    return z, points


def _cage(station):
    z, points = rows(station, 2, 2, "自由截面")
    number(z)
    rows(points, 5, 64, "控制点")
    for p in points:
        for x in rows(p, 2, 2, "XY 点"):
            number(x)
    area2 = sum(x*v-y*u for (x,y),(u,v) in zip(points, points[1:]+points[:1]))
    if area2 < .02 or any(hypot(x-u, y-v) < .01 for (x,y),(u,v) in zip(points, points[1:]+points[:1])):
        raise ValueError("自由截面需逆时针排列，不重复首点或相邻点")
    return z, points


def validate_form(code):
    if not isinstance(code, str) or not code.startswith("form:") or len(code) > 12000:
        raise ValueError("自由外形需为 form: 加有限长度的 JSON 对象")
    try:
        spec = json.loads(code[5:])
    except (ValueError, RecursionError):
        raise ValueError("无法解析 form: 截面参数") from None
    if not isinstance(spec, dict) or set(spec)-{"sections","rings","wall","floor","ports","bores"}:
        raise ValueError("form: 仅支持 sections 或 rings、wall、floor、ports、bores")
    if ("sections" in spec) == ("rings" in spec):
        raise ValueError("form: 需给出一组 sections 或 rings")
    if "sections" in spec:
        stations = [_contour(s) for s in rows(spec["sections"], 2, 14, "外形截面")]
    else:
        stations = [_cage(s) for s in rows(spec["rings"], 2, 14, "自由截面")]
    for (z1,p), (z2,q) in zip(stations,stations[1:]):
        if z2-z1 < .05 or len(p)!=len(q):
            raise ValueError("各截面 Z 需严格递增，间距至少 0.05 mm，自由截面控制点数需一致")
    wall = number(spec.get("wall",0), 0, 500, "水平缩进")
    floor = number(spec.get("floor",0), 0, 5000, "底厚")
    if floor and not wall or floor >= stations[-1][0]-stations[0][0]-.025:
        raise ValueError("底厚要求有内腔，且须小于外形高度")
    for port in rows(spec.get("ports",[]),0,16,"矩形开口"):
        for index,n in enumerate(rows(port,6,6,"开口 [x,y,z,宽,深,高]")):
            number(n, .02 if index >= 3 else -10000)
    for bore in rows(spec.get("bores",[]),0,16,"定位孔"):
        direction,*coords = rows(bore,6,6,"定位孔 [方向,x,y,z,直径,长度]")
        if direction not in ("x","y","z"):
            raise ValueError("定位孔方向仅 x、y、z")
        for index,n in enumerate(coords):
            number(n, .02 if index>=3 else -10000)
    return spec, stations


def _interpolate(stations, height):
    for (z,a),(zz,b) in zip(stations,stations[1:]):
        if z <= height <= zz:
            t = (height-z)/(zz-z)
            return [[(1-t)*x+t*u, (1-t)*y+t*v] for (x,y),(u,v) in zip(a,b)]
    raise ValueError("底部位置超出外形")


def solid(code, cq):
    """A single, editable, smooth OCC loft; dimensions always interpreted in mm."""
    spec, stations = validate_form(code)

    def wire(z, points, inset=0):
        xmin, xmax = min(x for x,y in points), max(x for x,y in points)
        ymin, ymax = min(y for x,y in points), max(y for x,y in points)
        if min(xmax-xmin,ymax-ymin) < 2*inset+.02:
            raise ValueError("截面缩进后无可用内腔，请扩宽或减小缩进")
        sx, sy = 1-2*inset/(xmax-xmin), 1-2*inset/(ymax-ymin)
        pts = [cq.Vector(x*sx+(1-sx)*(xmin+xmax)/2, y*sy+(1-sy)*(ymin+ymax)/2,z) for x,y in points]
        # A closed periodic interpolant keeps the seam tangent continuous.
        edge = cq.Edge.makeSpline(pts,periodic=True,parameters=[i/len(pts) for i in range(len(pts)+1)])
        return cq.Wire.assembleEdges([edge])

    def loft(wires):
        # Through-sections in BRep, not a triangle-per-face conversion.
        shape = cq.Solid.makeLoft(wires,ruled=False)
        if not shape.isValid():
            raise ValueError("外形放样无效，请检查截面方向、相邻截面的扭转及自交")
        return shape

    result = loft([wire(z,pts) for z,pts in stations])
    wall = spec.get("wall",0)
    if wall:
        floor = spec.get("floor",0)
        inner = list(stations)
        if floor:
            start = stations[0][0]+floor
            inner = [(start,_interpolate(stations,start))]+[(z,pts) for z,pts in stations if z>start+.001]
        result = result.cut(loft([wire(z,pts,wall) for z,pts in inner]))
    def cut_opening(body,tool):
        cut=body.cut(tool)
        if body.Volume()-cut.Volume()<=1e-7:
            raise ValueError("孔或开口未切除材料，请核对其中心、尺寸和方向")
        return cut
    for x,y,z,w,d,h in spec.get("ports",[]):
        result = cut_opening(result,cq.Solid.makeBox(w,d,h,(x-w/2,y-d/2,z-h/2)))
    for axis,x,y,z,d,length in spec.get("bores",[]):
        direction = tuple(int(k==axis) for k in "xyz")
        origin = tuple(p-axis*length/2 for p,axis in zip((x,y,z),direction))
        result = cut_opening(result,cq.Solid.makeCylinder(d/2,length,origin,direction))
    bodies = result.Solids()
    if len(bodies)!=1 or bodies[0].Volume()<=0 or not bodies[0].isValid():
        raise ValueError("外形或接口切除后不是单一有效实体")
    return bodies[0]
