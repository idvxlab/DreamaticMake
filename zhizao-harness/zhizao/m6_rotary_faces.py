"""Flag possible rubbing between opposed, coaxial shoulders in a placed assembly.

Uses the existing STEP readback. Area and centroid do not reconstruct a trimmed
face, so even a close annular match is advisory. No prediction of bearing loads.
"""
from __future__ import annotations

import math

from . import m1_mounting
from .m1_rules import EPS_MM as EPS


_MISSING = (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _vector(vec):
    return len(vec) == 3 and all(_number(x) for x in vec)


def _axial(vec, k, sign):
    return _vector(vec) and all(abs(x - (sign if j == k else 0)) < 1e-8 for j, x in enumerate(vec))


def _centered(point, origin, k):
    return _vector(point) and math.hypot(*(point[j]-origin[j] for j in range(3) if j != k)) <= EPS


def _end(wall, k, sign):
    return wall["center"][k] + sign * wall["length"] / 2


def _edge_radius(body, origin, k, at, sign, opening, *, inside):
    """Match one circular plane to a coaxial wall on its material side.

    For an outer shoulder, opening is the inner radius. For a tip/stop,
    opening is the outer radius and the inner rim may be absent (solid disk).
    """
    axis = "xyz"[k]
    faces = [f for f in body["planes"] if f["axis"] == axis and _axial(f["normal"], k, sign)
             and _centered(f["center"], origin, k) and abs(f["center"][k]-at) <= EPS]
    if len(faces) != 1:
        return None
    area = faces[0]["area"]
    if not _number(area) or area <= 0:
        return None
    def matches(radius):
        expected = math.pi * ((opening**2-radius**2) if inside else (radius**2-opening**2))
        return expected > 0 and math.isclose(area, expected, abs_tol=1e-6, rel_tol=1e-7)
    if inside and matches(0):
        return 0.
    radii = [c["diameter"]/2 for c in body["cylinders"] if c["internal"] is inside and c["axis"] == axis
             and _number(c["diameter"]) and c["diameter"] > 0 and _number(c["length"]) and c["length"] > EPS
             and _centered(c["center"], origin, k) and abs(_end(c,k,sign)-at) <= EPS
             and matches(c["diameter"]/2)]
    return radii[0] if len(radii) == 1 else None


def _shoulder(bodies, walls, origin, k, direction):
    # At the root the outer shaft surface extends away from the shoulder,
    # whereas the supporting boss ends there. The bore starts at the same level.
    shaft, bore = walls
    a, b = bodies
    start, mouth = (_end(c, k, -direction) for c in walls)
    if abs(start-mouth) > EPS:
        return
    r, s = shaft["diameter"]/2, bore["diameter"]/2
    root = _edge_radius(a, origin, k, start, direction, r, inside=False)
    lip = _edge_radius(b, origin, k, mouth, -direction, s, inside=False)
    if root is None or lip is None or min(root,lip) <= max(r,s)+EPS:
        return
    evidence = dict(plane_mm=round(start,7), separation_mm=round(abs(start-mouth),7))
    tip, stop = (_end(c, k, direction) for c in walls)
    gap = direction*(stop-tip)
    if gap > EPS:
        # A longer through bore alone does not establish a recessed stop.
        left = _edge_radius(a, origin, k, tip, direction, r, inside=True)
        right = _edge_radius(b, origin, k, stop, -direction, s, inside=True)
        if left is not None and right is not None and max(left,right) < min(r,s)-EPS:
            evidence["tip_gap_mm"] = round(gap,7)
    return evidence


def _pair(report, index, mate, sections):
    a, b, axis = mate["a"], mate["b"], mate["axis"]
    if type(mate["count"]) is not int or mate["count"] != 1 or axis not in ("x","y","z"):
        return
    k = "xyz".index(axis)
    pair = {a,b}
    data = report["measurements"]
    bodies = data["parts"]
    fit, = (c for c in report["checks"] if c["id"] == f"mate/{index}/shaft_fit/{a}/{b}")
    joint, = (j for j in report["motion"]["spec"]["joints"] if pair.intersection(j["parts"]))
    rotating, = pair.intersection(joint["parts"])
    lo, hi = joint["range"]
    origin = joint["origin"]
    if (joint["kind"] != "rotate" or not _vector(origin) or not (_number(lo) and _number(hi))
            or abs(hi-lo) <= 1e-8 or not any(_axial(joint["axis"], k, s) for s in (-1,1))):
        return
    current, = (c for c in data["pairs"] if {c["a"],c["b"]} == pair)
    if (not _number(current["clearance"]) or abs(current["clearance"]) > EPS
            or not _number(current["overlap"]) or abs(current["overlap"]) > 1e-7):
        return
    section = sections.get(index)
    if (fit["status"] != "pass" or fit["parts"] != [a,b] or fit.get("shared_section") != section
            or not m1_mounting._checked_pair(mate,bodies,section)):
        return
    walls = []
    for side in ("a","b"):
        body = bodies[mate[side]]
        (i,c), = m1_mounting._faces(body,mate,side,section).items()
        # Partial bands prove engagement but do not identify the actual end plane.
        if i >= len(body["cylinders"]) or not _centered(c["center"],origin,k):
            return
        walls.append(c)
    for direction in (-1,1):
        face = _shoulder((bodies[a],bodies[b]), walls, origin, k, direction)
        if not face:
            continue
        stationary = b if rotating == a else a
        detail = (f"装配 STEP 在 {axis.upper()}={face['plane_mm']:g} mm 处读到相向的同轴端面。"
                  f"{rotating} 随关节转动，{stationary} 在模型中固定，两面可能相贴。")
        if "tip_gap_mm" in face:
            detail += f"轴端与孔内台阶的轴向距离约 {face['tip_gap_mm']:g} mm，不能假定由轴端承托。"
        detail += ("断电试装时核对实际转动件、支承面与轴向间隙。按器件允许的方法检查转动，勿强扭减速机构。"
                   "发现刮擦或卡滞立即停装。"
                   "未验证接触面积、承载或摩擦。")
        yield dict(id=f"rotary_face/{index}/{a}/{b}/{'low' if direction==1 else 'high'}",
                   name=f"{a} ↔ {b} 旋转端面间距", parts=[a,b], status="pending",
                   value=face["separation_mm"], unit="mm", detail=detail)


def review(report):
    """No finding means no supported indication, never a clearance certification."""
    try:
        design = report["design"]
        if not design.get("motion") or report["motion"]["spec"] != design["motion"]:
            return []
        mates = design.get("mates",[])
        sections = m1_mounting._verified_sections(report, mates, report["measurements"]["parts"])
    except _MISSING:
        return []
    results = []
    for index,mate in enumerate(mates):
        try:
            if mate["kind"] == "shaft_fit":
                results.extend(_pair(report,index,mate,sections))
        except _MISSING:
            # Incomplete geometry from older releases must not be upgraded to proof.
            continue
    return results
