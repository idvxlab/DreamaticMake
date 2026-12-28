"""Choose a more informative local coupon from equivalent, already matched bores."""
from __future__ import annotations

from hashlib import sha256
from math import cos, radians, sin, tau
import struct

from .m1_store import _check
from .m6_types import ident

VERSION = "stl-sections-v1"
MARGIN = 3.5  # Inscribed radial allowance in the STEP coupon.
_DEPTHS = (.173, .503, .827)


def _world_mesh(stage, source, request):
    """Undo the slicer's signed permutation, then apply the component's assembly pose."""
    pid = ident(request["part"])
    path = stage / "print" / pid / "print.stl"
    if source["print_stl"] != path.relative_to(stage).as_posix():
        raise ValueError("试印原件路径不符")
    _check(path.parent.parent, directory=True)
    _check(path.parent, directory=True)
    _check(path)
    if not 84 < path.stat().st_size <= 84 + 50 * 200000:
        raise ValueError("超出局部截面预检范围")
    data = path.read_bytes()
    n = struct.unpack_from("<I", data, 80)[0]
    if len(data) != 84 + n * 50 or sha256(data).hexdigest() != source["stl_sha256"]:
        raise ValueError("整件打印网格与本版不符")
    return oriented_mesh(data, source, request)


def oriented_mesh(data, source, request):
    """Restore either the production print or its identically oriented coupon."""
    import numpy as np
    if (not 84 < len(data) <= 84 + 50 * 200000 or
            len(data)!=84+struct.unpack_from("<I",data,80)[0]*50):
        raise ValueError("局部截面网格无效或超限")
    faces = np.frombuffer(data, dtype=[("p", "<f4", (4, 3)), ("attr", "<u2")], offset=84)
    up = source["up"]
    k = "XYZ".index(up[1])
    order = [(k + 1) % 3, (k + 2) % 3, k]
    signs = [1, 1, 1] if up[0] == "+" else [1, -1, -1]
    if up[0] not in "+-" or len(up) != 2 or source["axis_order"] != order or source["axis_sign"] != signs:
        raise ValueError("整件打印朝向不符")
    local = np.empty((len(faces), 3, 3), dtype=float)
    local[:, :, order] = faces["p"][:, 1:] * signs
    # cq.Location uses extrinsic XYZ Euler angles (degrees).
    x, y, z = map(radians, request["rotation"])
    rx = np.array([[1, 0, 0], [0, cos(x), -sin(x)], [0, sin(x), cos(x)]])
    ry = np.array([[cos(y), 0, sin(y)], [0, 1, 0], [-sin(y), 0, cos(y)]])
    rz = np.array([[cos(z), -sin(z), 0], [sin(z), cos(z), 0], [0, 0, 1]])
    world = local @ (rz @ ry @ rx).T + request["offset"]
    if not np.isfinite(world).all():
        raise ValueError("整件打印网格坐标无效")
    return world


def _section(triangles, center, depth, radius):
    """Distance from the nominal bore to the nearest outward crossing in this plane.

    Coordinates are cyclically permuted so the bore runs along the third axis.
    The inward-facing ring must subtend a full turn about its own declared centre.
    """
    import numpy as np
    above = triangles[:, :, 2] > depth
    lone = above == (above.sum(axis=1) == 1)[:, None]
    i = lone.argmax(axis=1)
    rows = np.arange(len(i))
    a = triangles[rows, i]
    b, c = (triangles[rows, (i + j) % 3] - a for j in (1, 2))
    normal = np.cross(b, c)[:, :2]
    p, q = (a[:, :2] - center + d[:, :2] * ((depth - a[:, 2]) / d[:, 2])[:, None] for d in (b, c))
    facing = np.einsum("ij,ij->i", normal, p)
    # Restrict the ring to the STL chord tolerance. Ignore tangent/point contacts.
    on_ring = (facing < 0) & (np.abs(np.linalg.norm(p, axis=1) - radius) <= .04) & (
        np.abs(np.linalg.norm(q, axis=1) - radius) <= .04)
    turns = np.arctan2(p[:, 0] * q[:, 1] - p[:, 1] * q[:, 0], np.einsum("ij,ij->i", p, q))
    turns *= np.where(a[:, 2] > depth, 1, -1)
    if abs(abs(turns[on_ring].sum()) - tau) > 1e-4:
        raise ValueError("截面不能确认完整孔周")
    v = q - p
    squared = np.einsum("ij,ij->i", v, v)
    exits = (facing > 0) & (squared > 1e-18)
    if not exits.any():
        raise ValueError("截面缺少外侧边界")
    p, v = p[exits], v[exits]
    t = np.clip(-np.einsum("ij,ij->i", p, v) / squared[exits], 0, 1)
    wall = float(np.linalg.norm(p + v * t[:, None], axis=1).min()) - radius
    if not wall > 0:
        raise ValueError("孔周截面不明确")
    return wall


def choose(stage, source, options):
    """Return a stable selection and reproducible, scoped evidence. Never rank partial data."""
    import numpy as np
    evidence = {"candidates": len(options), "status": "unknown"}
    first = options[0]
    if sum(len(o["bands"]) for o in options) > 64:
        return first, evidence
    try:
        k = "xyz".index(first["bands"][0]["axis"])
        axes = [(k + 1) % 3, (k + 2) % 3, k]
        mesh = _world_mesh(stage, source, first)[:, :, axes]
        low, high = mesh[:, :, 2].min(axis=1), mesh[:, :, 2].max(axis=1)
        scores = []
        # The same long facets can intersect every plane. Bound the cumulative
        # section work as well as the number of bores and input mesh size.
        remaining = 500000
        for request in options:
            wall = MARGIN
            for band in request["bands"]:
                center = np.asarray(band["center"])[axes]
                for f in _DEPTHS:
                    depth = center[2] + (f - .5) * band["length"]
                    crosses = (low <= depth) & (high > depth)
                    remaining -= int(crosses.sum())
                    if remaining < 0:
                        return first, evidence
                    wall = min(wall, _section(mesh[crosses], center[:2], depth, band["diameter"] / 2))
            scores.append(round(wall, 3))
    except (OSError, ValueError, IndexError, KeyError, TypeError, OverflowError):
        return first, evidence
    # Do not distinguish remote walls outside the guaranteed coupon margin.
    best = min(scores)
    evidence.update(status="sampled", sections_per_band=len(_DEPTHS),
                    near_wall_mm=best if best < MARGIN else None)
    return options[scores.index(best)], evidence
