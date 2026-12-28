"""Local geometry of a declared, directly anchored tool approach.

Inputs are in assembly coordinates. Neither a tool cylinder nor a planar
face identifies an electrical connector, its mating axis, or its pinout.
"""
from __future__ import annotations

import math

from . import m1_geometry


_EPS = 0.0005  # STEP readback precision in mm, not a manufacturing tolerance.


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and abs(value) <= 100000


def _input(cq, tool):
    for key in ("at", "axis"):
        v = tool[key]
        if not isinstance(v, (list, tuple)) or len(v) != 3 or not all(map(_number, v)):
            raise ValueError("invalid vector")
    if not all(_number(tool[k]) and tool[k] > _EPS for k in ("length", "radius")):
        raise ValueError("invalid tool")
    axis = cq.Vector(*tool["axis"])
    if abs(axis.Length - 1) > 1e-5:
        raise ValueError("invalid axis")
    return cq.Vector(*tool["at"]), axis.normalized()


def _face(cq, shape, at, axis):
    """Return a unique face only at an interior point on its material side."""
    point = cq.Vertex.makeVertex(*at.toTuple())
    contacts = [f for f in shape.facesIntersectedByLine(at, axis)
                if f.distance(point) <= _EPS]
    if len(contacts) != 1:
        return None
    face = contacts[0]
    if (face.geomType() != "PLANE" or (face.normalAt() - axis).Length > 1e-5
            or any(w.distance(point) <= _EPS for w in face.Wires())):
        return None
    return face


def _outer(shape, probe, frame):
    # Read the local silhouette along the declared axis. The farthest point of
    # the whole part could belong to a tab on the opposite side of the board.
    cut = shape.intersect(probe)
    if not cut.Solids():
        return None
    if not cut.isValid():
        raise ValueError("invalid intersection")
    return m1_geometry._measure(frame.toLocalCoords(cut))["max"][2]


def _compare(cq, original, candidate, tool):
    at, axis = _input(cq, tool)
    face = _face(cq, original, at, axis)
    if face is None:
        return dict(status="unknown", note="旧工具起点未唯一落在朝向工具的外平面内，不能据此定位入口。")
    frame = cq.Plane(origin=at, normal=axis)
    depth = 2 * tool["radius"]
    probe = cq.Solid.makeCylinder(tool["radius"], depth + tool["length"], at - axis * depth, axis)
    initial = _outer(original, probe, frame)
    if initial is None or abs(initial) > _EPS:
        return dict(status="unknown", note="旧起点与工具范围内的外沿不一致，无法确定直接入口。")
    outer = _outer(candidate, probe, frame)
    if outer is None:
        return dict(status="changed", note="替代件在原工具起点附近没有对应实体，须重新定位入口。")
    if outer >= tool["length"] - _EPS:
        return dict(status="changed", note="替代件已占到原工具通道末端，外沿超出可比较范围，须重新定位。")
    delta = outer - initial
    values = dict(axial_delta_mm=round(delta, 6))
    if abs(delta) > _EPS:
        direction = "向外突出" if delta > 0 else "向内退让"
        return dict(**values, status="changed",
                    note=f"原工具范围内的外沿{direction} {abs(delta):.4g} mm，须重新核对入口与插拔空间。")
    other = _face(cq, candidate, at, axis)
    if other is None:
        if candidate.distance(cq.Vertex.makeVertex(*at.toTuple())) > _EPS:
            return dict(**values, status="changed", note="外沿相近，但原工具起点不再贴合替代件表面，须重新核对入口。")
        return dict(**values, status="unknown", note="外沿相近，原工具起点处没有唯一可比的朝外平面。")
    shift = other.Center() - face.Center()
    axial = shift.dot(axis)
    lateral = (shift - axis * axial).Length
    # Compare trimmed faces, including openings. Equal area and centroid alone
    # could hide an orientation change or a different cutout.
    projected = other.translate(axis * -axial)
    overlap = face.intersect(projected).Area()
    difference = face.Area() + projected.Area() - 2 * overlap
    if not (math.isfinite(lateral) and math.isfinite(difference)) or difference < -1e-5:
        raise ValueError("invalid projected area")
    values.update(transverse_delta_mm=round(lateral, 6), footprint_delta_mm2=round(max(0., difference), 6))
    if lateral > _EPS or difference > max(1e-6, face.Area() * 1e-8):
        return dict(**values, status="changed",
                    note=f"入口参考面形心横移 {lateral:.4g} mm，投影差异 {max(0., difference):.4g} mm²，需复核。")
    return dict(**values, status="same", note="仅原工具起点、局部外沿和参考面投影相符，接口型号和实际插拔仍待核实。")


def evaluate(cq, old_shape, candidate, tools):
    """Return one JSON row per original tool, preserving its global index."""
    if not tools:
        return []
    rows = []
    try:
        valid = all(s is not None and not s.isNull() and s.Solids() and s.isValid()
                    for s in (old_shape, candidate))
    except Exception:
        valid = False
    for tool in tools:
        index = tool.get("index") if isinstance(tool, dict) else None
        if type(index) is not int or index < 0:
            index = None
        try:
            if not valid or index is None:
                raise ValueError("missing geometry or identity")
            result = _compare(cq, old_shape, candidate, tool)
        except Exception:
            # Geometry kernel failures are missing evidence, never a pass.
            result = dict(status="unknown", note="工具参数或实体几何不足，无法复核入口。")
        rows.append(dict(index=index, **result))
    return rows
