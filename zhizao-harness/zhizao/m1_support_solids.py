"""Coverage of a specified rectangular bottom on horizontal assembly STEP faces.

All masks use the actual bottom's world placement. Only boundaries of the
named solids are inspected. No inference about pressure, glue or load paths.
"""
from itertools import combinations
import math

from . import m1_reserve_solids as reserve


_EPS = 1e-6  # mm, nominal coincident planes only


def _empty(part, spec):
    return dict(part=part, mount=spec.get("mount"), through=spec.get("through"),
                size_mm=spec.get("size_mm", []), required_mm2=None, status="unknown",
                missing_mm2=None, base_missing_mm2=None, mount_missing_mm2=None,
                through_top_missing_mm2=None, through_bottom_missing_mm2=None, gap_mm=None,
                reason="缺少有效的本版 STEP、零件或矩形底面要求，未核实完整承托。")


def screen_many(folder, measurements, supports):
    """Check {part: {mount, size_mm: [length, width], gap_mm?, through?}}.

    gap_mm describes the total bottom-to-support separation. A named through
    layer must bridge that entire distance, in the same XY position. A positive
    gap alone can only establish projected coverage, never face contact.
    """
    if not isinstance(supports, dict) or not supports:
        return {}
    rows = {k: _empty(k, {}) for k in supports}
    try:
        parts = reserve._evidence(measurements)
        todo = {}
        for key, spec in supports.items():
            if key not in parts or not isinstance(spec, dict):
                continue
            mount, through = spec.get("mount"), spec.get("through")
            if not isinstance(mount, str) or mount not in parts or mount == key:
                continue
            if through is not None and (not isinstance(through, str) or through not in parts
                                        or through in (key, mount)):
                continue
            size, gap = spec.get("size_mm"), spec.get("gap_mm")
            if (not isinstance(size, (list, tuple)) or len(size) != 2 or
                    not all(type(x) in (int, float) and .01 <= x <= 10000 for x in size)
                    or gap is not None and (type(gap) not in (int, float) or not 0 <= gap <= 10000)):
                continue
            todo[key] = dict(mount=mount, size_mm=list(size), gap_mm=gap, through=through)
            rows[key] = _empty(key, todo[key])
            rows[key]["required_mm2"] = size[0]*size[1]
        if todo:
            checked = reserve._run_step_worker(folder, parts, "support_solids", supports=todo)
            if checked.keys() == todo.keys():
                rows.update(checked)
    except reserve._UNAVAILABLE:
        pass
    return rows


def _planes(shape, sign, *, at=None):
    """Take only material-facing horizontal faces, with all outer/inner wires."""
    planes = []
    for face in shape.Faces():
        if face.geomType() != "PLANE":
            continue
        n = face.normalAt()
        if sign*n.z <= 0 or math.hypot(n.x, n.y) > 1e-9:
            continue
        z = face.Center().z
        if at is None or abs(z-at) <= _EPS:
            planes.append((z, face))
            if len(planes) > 256:
                raise ValueError("待核平面过多")
    return planes


def _footprint(cq, faces, z, size):
    """Orient the test rectangle by the real base edges, not the housing AABB."""
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box
    shape = cq.Compound.makeCompound([f for _, f in faces])
    edges = [e for _, f in faces for e in f.outerWire().Edges() if e.geomType() == "LINE"]
    # A full rectangle has two orthogonal directions. Rotation about world Z
    # is permitted, but the measured rectangle may never slide to improve fit.
    yaw = 0.
    if edges:
        edge = max(edges, key=lambda e: e.Length())
        d = edge.endPoint()-edge.startPoint()
        # A seam between two bottom patches can be the diagonal, longer
        # than either side. For a complete rectangle the point farthest
        # from any vertex is a corner. Recover a side from the opposite
        # corners and the vertex farthest off that diagonal.
        if len(faces) > 1:
            points = [v.Center() for v in shape.Vertices()]
            a = max(points, key=lambda p: (p-points[0]).Length)
            diagonal = max((p-a for p in points), key=lambda v: v.Length)
            if abs(diagonal.Length-math.hypot(*size)) <= _EPS:
                side = max((p-a for p in points), key=lambda v: diagonal.cross(v).Length)
                if diagonal.cross(side).Length > _EPS:
                    d = side
        yaw = math.degrees(math.atan2(d.y, d.x))
    local = shape.rotate((0, 0, 0), (0, 0, 1), -yaw)
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(local.wrapped, box, False, False)
    x0, y0, _, x1, y1, _ = box.Get()
    spans = [x1-x0, y1-y0]
    ordered = sorted(size, reverse=spans[0] >= spans[1])
    wire = cq.Workplane("XY", origin=((x0+x1)/2, (y0+y1)/2, z)).rect(*ordered).val()
    rect = cq.Face.makeFromWires(wire).rotate((0, 0, 0), (0, 0, 1), yaw)
    return rect, spans, all(abs(a-b) <= _EPS for a, b in zip(spans, ordered))


def _subtract(cq, budget, rect, tools, tol):
    """Subtract all patches as a set. Shared patches must not earn double area."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.TopTools import TopTools_ListOfShape
    if not tools:
        return rect
    budget.check_time()
    budget.left -= len(tools)
    if budget.left < 0:
        raise ValueError("承托核对超出计算预算")
    args, cuts = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(rect.wrapped)
    for shape in tools:
        cuts.Append(shape.wrapped)
    op = BRepAlgoAPI_Cut()
    op.SetArguments(args)
    op.SetTools(cuts)
    op.SetNonDestructive(True)
    op.SetRunParallel(False)
    op.Build()
    budget.check_time()
    if not op.IsDone() or op.Shape().IsNull():
        raise ValueError("承托求差未完成")
    left = cq.Shape.cast(op.Shape())
    if not left.isValid() or not 0 <= left.Area() <= rect.Area()+tol:
        raise ValueError("承托求差结果无效")
    return left


def _separated_sheets(cq, budget, rect, layer, low, high):
    """A pair of unconnected skins can have perfect top and bottom faces."""
    if len(layer.Solids()) == 1:
        return False
    prism = cq.Solid.extrudeLinear(rect.outerWire(), [], (0, 0, low-high))
    solids = budget.common(cq, prism, layer)
    bounds = [reserve.geometry._measure(s) for s in solids]
    level = low
    for b in sorted(bounds, key=lambda b: b["min"][2]):
        if b["min"][2] > level+_EPS:
            return True
        level = max(level, b["max"][2])
    return level < high-_EPS


def _check(cq, world, part, spec, budget):
    row = _empty(part, spec)
    required = row["required_mm2"] = math.prod(spec["size_mm"])
    tol = max(1e-8, required*1e-9)
    body, measured = world[part]
    mount, through = spec["mount"], spec["through"]
    expected = spec["gap_mm"]
    z = measured["min"][2]
    bottom = _planes(body, -1, at=z)
    if not bottom:
        return dict(row, status="fail", base_missing_mm2=required, missing_mm2=required,
                    reason="零件最低处没有朝下的水平承托面。")
    rect, spans, matched = _footprint(cq, bottom, z, spec["size_mm"])
    row["base_span_mm"] = [round(n, 6) for n in spans]
    row["bottom_z_mm"] = round(z, 6)
    if not rect.isValid() or abs(rect.Area()-required) > tol:
        raise ValueError("底面基准无效")
    missing = []

    def deficit(patches):
        return _subtract(cq, budget, rect, [f.translate((0, 0, z-level)) for level, f in patches], tol)

    def record(kind, left):
        area = left.Area()
        row[kind+"_missing_mm2"] = 0. if area <= tol else round(area, 8)
        if area > tol:
            missing.append(left)

    record("base", deficit(bottom))
    errors = []
    if not matched:
        errors.append("模块最低平面的实际长宽与要求不符")
    if row["base_missing_mm2"]:
        errors.append("模块底面有缺口或未形成完整矩形")
    layer_bottom = None
    if through:
        layer, dims = world[through]
        layer_top, layer_bottom = dims["max"][2], dims["min"][2]
        record("through_top", deficit(_planes(layer, 1, at=layer_top)))
        record("through_bottom", deficit(_planes(layer, -1, at=layer_bottom)))
        if abs(layer_top-z) > _EPS:
            errors.append("中间层上表面与模块底面未贴合")
        elif _separated_sheets(cq, budget, rect, layer, layer_bottom, layer_top):
            errors.append("中间层在承托区域内沿高度断开")
        if row["through_top_missing_mm2"] or row["through_bottom_missing_mm2"]:
            errors.append("中间层未在同一位置完整覆盖底面")
    # A shelf can lie deep inside a housing. Its top is not the housing's
    # extreme Z. Search from the bottom down for the first overlapping plane.
    planes = sorted((p for p in _planes(world[mount][0], 1) if p[0] <= z+_EPS),
                    key=lambda p: -p[0])
    gap = None
    while planes:
        level = planes[0][0]
        n = next((i for i, (h, _) in enumerate(planes) if level-h > _EPS), len(planes))
        left = deficit(planes[:n])
        planes = planes[n:]
        if left.Area() >= required-tol:
            continue
        gap = max(0., z-level)
        row["gap_mm"] = round(gap, 7)
        record("mount", left)
        if expected is not None and abs(expected-gap) > _EPS:
            errors.append("实际托面间距与声明不符")
        if through and abs(layer_bottom-level) > _EPS:
            errors.append("中间层下表面与托面未贴合")
        break
    if gap is None:
        record("mount", rect)
    if row["mount_missing_mm2"]:
        errors.append("托面未完整覆盖底面")
    # The same part may also own a separate post or boss. Its intrusion must
    # not be hidden by a complete coplanar shelf in the same STEP compound.
    for a, b in combinations([part, mount]+([through] if through else []), 2):
        one, ax = world[a]
        two, bx = world[b]
        if reserve._overlaps(ax, bx) and budget.common(cq, one, two):
            errors.append(f"{a} 与 {b} 实体相交")
    # A hole present in two surfaces is one hole in the assembled footprint.
    common = _subtract(cq, budget, rect, missing, tol).Area()
    row["missing_mm2"] = 0. if required-common <= tol else round(required-common, 8)
    if errors:
        return dict(row, status="fail", reason="，".join(errors)+"。")
    if gap > _EPS and not through:
        if expected is None:
            return dict(row, reason="托面投影完整，但存在未声明的间距，无法核实贴合。")
        return dict(row, status="projected", reason="托面投影完整，声明的间隔内未核实连续承托。")
    return dict(row, status="pass", reason=("模块、单层垫片与托面" if through else "模块与托面")+
                "在同一矩形区域完整贴合。仅核对水平几何面，不证明粘接、承压或强度。")


def worker(task):
    """Called by the bounded CAD worker on independent, verified STEP copies."""
    import cadquery as cq
    budget = reserve._Budget()
    world = reserve._world(cq, task["parts"])
    results = {}
    for key, spec in task["supports"].items():
        try:
            budget.check_time()
            results[key] = _check(cq, world, key, spec, budget)
        except reserve._UNAVAILABLE:
            results[key] = _empty(key, spec)
            results[key]["required_mm2"] = math.prod(spec["size_mm"])
    return results
