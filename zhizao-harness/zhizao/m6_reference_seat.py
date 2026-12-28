"""Projected support at a reference component's closest planar mounting face.

Runs only in an existing isolated CAD job. Geometry comes from the placed
reference and the assembly readback, never from catalogue dimensions.
"""
from dataclasses import dataclass
from math import isfinite, sqrt

from . import m1_reserve_solids as reserve, m6_candidate_clearance as clearance


_EPS = 1e-6
_ANGULAR = 1e-9
_SCOPE = ("按参考件主平面与指定安装件最近的平行承面计算净投影，扣除孔与槽。"
          "正间隙不代表接触。未验证胶层、受力、安装强度、实际商品或公差。")


@dataclass
class _Plane:
    n: object
    origin: object
    faces: list
    upper: float = 0.
    patch: object = None


def _parallel(n, m):
    return n.cross(m).Length <= _ANGULAR


def _planes(shape, budget):
    """Collect trimmed coplanar faces with the same outward normal."""
    groups = []
    faces = shape.Faces()
    if len(faces) > 4096:
        raise TimeoutError
    for f in faces:
        if f.geomType() != "PLANE":
            continue
        budget.check_time()
        n, origin = f.normalAt().normalized(), f.Center()
        for plane in groups:
            if (_parallel(n, plane.n) and n.dot(plane.n) > 0
                    and abs(n.dot(origin-plane.origin)) <= _EPS):
                break
        else:
            if len(groups) >= 512:
                raise TimeoutError
            plane = _Plane(n, origin, [])
            groups.append(plane)
        plane.faces.append(f)
        plane.upper += f.Area()
    return groups


def _boolean(cq, budget, op, base, tools):
    from OCP.TopTools import TopTools_ListOfShape
    budget.check_time()
    budget.left -= len(tools)
    if budget.left < 0:
        raise TimeoutError
    args, other = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(base.wrapped)
    for tool in tools:
        other.Append(tool.wrapped)
    op.SetArguments(args)
    op.SetTools(other)
    op.SetNonDestructive(True)
    op.SetRunParallel(False)
    op.Build()
    budget.check_time()
    if not op.IsDone() or op.Shape().IsNull():
        raise ValueError
    shape = cq.Shape.cast(op.Shape())
    if not shape.isValid() or not isfinite(shape.Area()):
        raise ValueError
    return shape


def _patch(cq, budget, plane):
    """Union before measuring. Seams and overlapping solids earn no extra area."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    if plane.patch is None:
        first, *others = plane.faces
        union = (_boolean(cq, budget, BRepAlgoAPI_Fuse(), first, others) if others else first)
        if not 0 < union.Area() <= plane.upper + max(1e-8, plane.upper*1e-9):
            raise ValueError
        plane.patch = union
    return plane.patch


def _largest(cq, budget, planes):
    best, choices = 0., []
    for plane in sorted(planes, key=lambda p: -p.upper):
        tol = max(1e-8, best*1e-9)
        if plane.upper < best-tol:
            break
        area = _patch(cq, budget, plane).Area()
        if area > best+tol:
            choices.clear()
        if area >= best-tol:
            choices.append(plane)
            best = max(area, best)
    return choices


def _principal(cq, budget, planes):
    # A blind recess can make the mounting side smaller than the opposite
    # face. Retain the principal patch on each side of each dominant axis.
    top = _largest(cq, budget, planes)
    if len(top) > 12:
        raise TimeoutError
    choices = {id(p): p for p in top}
    for p in top:
        reverse = [q for q in planes if _parallel(p.n, q.n) and p.n.dot(q.n) < 0]
        for q in _largest(cq, budget, reverse):
            choices[id(q)] = q
    return list(choices.values())


def _blocked(cq, world, mount, overlap, direction):
    """Any intervening solid makes an unobstructed projection unproven."""
    for face in overlap.Faces():
        prism = cq.Solid.extrudeLinear(face.outerWire(), face.innerWires(), direction)
        if not prism.isValid() or abs(prism.Volume()-face.Area()*direction.Length) > max(
                1e-8, face.Area()*direction.Length*1e-7):
            raise ValueError
        bounds = reserve.geometry._measure(prism)
        for name, (solid, box) in world.pieces.items():
            if name not in (world.part, mount) and reserve._overlaps(bounds, box):
                if world.budget.common(cq, prism, solid):
                    return True
    return False


def evaluate(cq, placed, world, mount):
    """Measure an unambiguous nearest face pair, with no engineering verdict."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    row = dict(status="unknown", part=world.part, mount=mount, assembly_sha256=world.assembly_sha256,
               area_mm2=None, gap_mm=None, reference_area_mm2=None, normal=None, scope=_SCOPE,
               reason="未找到与安装件最近距离相符的平行主承面。")
    if not isinstance(mount, str) or mount == world.part or mount not in world.pieces:
        return dict(row, reason="未指定独立且可核对的安装件。")
    try:
        budget = world.budget
        budget.check_time()
        support, box = world.pieces[mount]
        gap = clearance._distance(placed, support)
        budget.check_time()
        if gap <= _EPS:
            if (reserve._overlaps(reserve.geometry._measure(placed), box)
                    and budget.common(cq, placed, support)):
                return dict(row, reason="参考件与安装件有实体相交，无法核对承面。")
            gap = 0.
        faces = _principal(cq, budget, _planes(placed, budget))
        if not faces:
            return dict(row, reason="参考件无可识别的平面基准。")
        others = _planes(support, budget)
        matches = []
        for face in faces:
            n, patch = face.n, face.patch
            for other in others:
                if not _parallel(n, other.n) or n.dot(other.n) >= 0:
                    continue
                offset = n.dot(other.origin-face.origin)
                if abs(offset-gap) > _EPS:
                    continue
                facing = _patch(cq, budget, other).translate(n*(-offset))
                overlap = _boolean(cq, budget, BRepAlgoAPI_Common(), patch, [facing])
                area = overlap.Area()
                if area > min(patch.Area(), facing.Area()) + max(1e-8, area*1e-9):
                    raise ValueError
                if area > 1e-8:
                    matches.append((face, overlap))
        if not matches:
            return row
        if len(matches) != 1:
            return dict(row, reason="多个方向或层面同为最近承面，需明确安装基准。")
        face, overlap = matches[0]
        area = overlap.Area()
        # A distant enclosure wall can face a component without being its seat.
        if gap > sqrt(area):
            return dict(row, reason="法向间隙大于重叠面积等效正方形的边长，不能据此识别承面。")
        if gap and _blocked(cq, world, mount, overlap, face.n*gap):
            return dict(row, reason="承面间有其他已建模实体遮挡，未认定为直接支承。")
        budget.check_time()
        return dict(row, status="measured", area_mm2=area, gap_mm=gap,
                    reference_area_mm2=face.patch.Area(), normal=list(face.n.toTuple()),
                    reason="已按实际修剪面核对净投影和法向间距。")
    except TimeoutError:
        return dict(row, reason="承面复核超出本次几何计算预算。")
    except Exception:
        return dict(row, reason="未取得完整有效的承面几何，不能比较支承面积。")
