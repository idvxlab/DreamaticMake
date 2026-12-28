"""Orthographic samples strictly behind unchanged, enclosed cover openings."""
from .m5_feedback import EDGE


def _same_surface(vertices, left, right):
    """Allow reordered triangles and provably equivalent planar diagonal flips."""
    import numpy as np
    if np.array_equal(left, right):
        return True
    if left.shape != right.shape:
        return False

    def triangles(faces):
        ids = np.ascontiguousarray(np.sort(faces, axis=1), dtype=np.int32)
        return ids.view("V12").ravel()

    # OCCT can choose a different diagonal on an unchanged planar quadrangle.
    # All differences must pair up into convex, coplanar two-triangle patches.
    _, i, j = np.intersect1d(triangles(left), triangles(right), return_indices=True)
    if len(left)-len(i) > 8192:
        return False
    old = np.delete(left, i, axis=0)
    new = np.delete(right, j, axis=0)
    if not len(old):
        return True
    fresh = {tuple(sorted(f)) for f in new}
    if len(fresh) != len(new):
        return False
    adjacency = {}
    for k, (a, b, c) in enumerate(old):
        for x, y, z in ((a, b, c), (b, c, a), (c, a, b)):
            adjacency.setdefault(tuple(sorted((x, y))), []).append((k, z))
    used = set()
    for (a, b), pair in adjacency.items():
        if len(pair) != 2:
            continue
        (u, c), (v, d) = pair
        if u in used or v in used or c == d:
            continue
        q, r = tuple(sorted((a, c, d))), tuple(sorted((b, c, d)))
        if q not in fresh or r not in fresh:
            continue
        # The diagonals must cross strictly inside both segments. Non-planar
        # or concave patches would change a surface by choosing the other one.
        p, s, t, w = vertices[[a, b, c, d]]
        n = np.cross(s-p, t-p)
        length = np.linalg.norm(n)
        if (length < 1e-12 or abs(n @ (w-p)) > 1e-9*length or
                n @ np.cross(s-p, w-p) >= 0 or
                np.cross(w-t, p-t) @ np.cross(w-t, s-t) >= 0):
            return False
        used.update((u, v))
        fresh.difference_update((q, r))
    return len(used) == len(old) and not fresh


def _openings(points, faces, solid):
    """Keep eight-connected escape paths open, including subpixel edge slits."""
    import numpy as np
    from PIL import Image, ImageDraw
    from scipy import ndimage
    # Edge-on walls disappear in a pixel-centre raster. Reopen the outline
    # of each projected patch during flood fill so even a hairline slit to
    # the outside cannot be mistaken for a sealed rim. Never exempt the rim.
    a, b, c = points[faces].transpose(1, 0, 2)
    det = (b[:, 0]-a[:, 0])*(c[:, 1]-a[:, 1])-(b[:, 1]-a[:, 1])*(c[:, 0]-a[:, 0])
    keep = np.abs(det) > 1e-10
    f = faces[keep].astype(np.int64)
    g = np.roll(f, -1, axis=1)
    side = (f < g) == (det[keep, None] > 0)
    edges = np.minimum(f, g)*len(points)+np.maximum(f, g)
    boundary = np.setxor1d(edges[side], edges[~side])
    if not len(boundary) or len(boundary) > 50000:
        return np.zeros(EDGE*EDGE, dtype=bool)
    lines = Image.new("1", (EDGE, EDGE))
    draw = ImageDraw.Draw(lines)
    xy = np.rint(points).astype(int).tolist()
    for edge in boundary.tolist():
        start, end = divmod(edge, len(points))
        draw.line((*xy[start], *xy[end]), fill=1)
    eight = np.ones((3, 3), dtype=bool)
    rim = ndimage.binary_dilation(np.asarray(lines), structure=eight)
    closed = ndimage.binary_fill_holes(solid.reshape(EDGE, EDGE) & ~rim, structure=eight)
    return closed.ravel() & ~solid


def aperture_mask(old, meshes, cover, axes, sign, center, scale, a, za, b, zb):
    """Both rays must hit real surfaces beyond the entire cover's rear plane.

    Camera, part index order, and scaled depths follow m5_preservation._layers.
    The caller separately authenticates cover identity, placement, and colour.
    """
    try:
        return _mask(old, meshes, cover, axes, sign, center, scale, a, za, b, zb)
    except (KeyError, TypeError, IndexError, AttributeError, ImportError, ArithmeticError,
            RuntimeError, OSError, MemoryError) as exc:
        raise ValueError("盖件通孔或投影视线证据不足") from exc


def _mask(old, meshes, cover, axes, sign, center, scale, a, za, b, zb):
    import numpy as np
    from .m5_preservation import _layers
    empty = np.zeros(EDGE*EDGE, dtype=bool)
    if (cover not in old or cover not in meshes or sorted(axes) != [0, 1, 2]
            or len(sign) != 3 or any(s not in (-1, 1) for s in sign) or np.shape(center) != (3,)):
        return empty
    vertices, faces = old[cover]
    other, revised = meshes[cover]
    if (not np.array_equal(vertices, other) or not np.isfinite(vertices).all()
            or not np.isfinite(scale) or scale <= 0
            or any(np.shape(v) != empty.shape for v in (a, b, za, zb))):
        return empty
    if (vertices.ndim != 2 or vertices.shape[1] != 3 or not 0 < len(vertices) <= 1050000
            or any(f.ndim != 2 or f.shape[1] != 3 or not 0 < len(f) <= 350000
                   or f.dtype.kind not in "iu" or f.min() < 0 or f.max() >= len(vertices)
                   for f in (faces, revised))):
        return empty
    points = (vertices[:, axes]*sign-center)*scale
    points[:, :2] += (EDGE-1)/2
    if (not np.isfinite(points).all() or points[:, :2].min() < 1 or points[:, :2].max() >= EDGE-1
            or not _same_surface(vertices, faces, revised)):
        return empty
    keys = sorted(set(old) | set(meshes))
    valid_old = [i for i, k in enumerate(keys, 1) if k in old and k != cover]
    valid_new = [i for i, k in enumerate(keys, 1) if k in meshes and k != cover]
    rear = points[:, 2].min()-max(1e-7*scale, 1e-8)
    behind = (np.isin(a, valid_old) & np.isin(b, valid_new) & np.isfinite(za)
              & np.isfinite(zb) & (za < rear) & (zb < rear))
    if not behind.any():
        return empty
    visible, _ = _layers(old, [cover], axes, sign, center, scale)
    return behind & _openings(points[:, :2], faces, visible != 0)
