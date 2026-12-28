"""Local styling interchange. The input is one capped envelope, never a manufactured shell.

Run python -m zhizao.m5_exchange --help. Paths belong to the local operator. No
paths, executable code, certificates or file access are added to the CAD DSL.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import argparse
import json
from pathlib import Path
import re

from .m5_form import number, solid, validate_form
from .m5_mesh import content, _to_surface

SCALE = {"mm": 1., "cm": 10., "m": 1000., "in": 25.4}
MAX_TRI = 200_000
MAX_BYTES = 24*1024*1024


def _obj(raw):
    vertices, faces = [], []
    for row in raw.decode("utf-8-sig").splitlines():
        words = row.partition("#")[0].split()
        if not words:
            continue
        tag, *fields = words
        if tag == "v" and len(fields) == 3:
            vertices.append(tuple(map(float, fields)))
        elif tag == "f" and len(fields) in (3, 4):
            idx = [int(token.partition("/")[0]) for token in fields]
            if any(i == 0 or i > len(vertices) or i < -len(vertices) for i in idx):
                raise ValueError("OBJ 面引用不存在的顶点")
            a, b, c, *d = [i-1 if i > 0 else len(vertices)+i for i in idx]
            faces.append((a, b, c))
            if d:
                faces.append((a, c, d[0]))
        elif tag not in ("o", "g", "s", "vn", "vt", "mtllib", "usemtl"):
            raise ValueError("请仅导出 OBJ 三角面或四边形，顶点使用三个坐标")
        # Never follow a material or texture path.
        if len(vertices) > MAX_TRI*2 or len(faces) > MAX_TRI:
            raise ValueError("请简化网格到 20 万三角面以内")
    return vertices, faces


def _signature(design):
    return sha256(json.dumps(design, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def _rhino(raw, units, up, part, baseline_hash):
    try:
        import rhino3dm as r
    except ImportError:
        raise ValueError("3DM 输入需在当前环境安装 rhino3dm，也可仅导出所选外包络为 OBJ。") from None
    doc = r.File3dm.FromByteArray(raw)
    if not doc or up != "Z":
        raise ValueError("需有效的 Z 向上 3DM 文档")
    unit = {"mm": "Millimeters", "cm": "Centimeters", "m": "Meters", "in": "Inches"}
    if doc.Settings.ModelUnitSystem.name != unit[units]:
        raise ValueError("3DM 文档单位与指定单位不符")
    baseline = doc.Strings["zhizao_baseline_sha256"]
    if baseline and baseline_hash and baseline != baseline_hash:
        raise ValueError("3DM 工程参考层对应的设计基线已变，请重新回传当前版本并复核接口")
    matches = [o.Geometry for o in doc.Objects if o.Attributes.Name == part]
    if len(matches) != 1 or not isinstance(matches[0], r.Mesh):
        raise ValueError(f"3DM 需有唯一名为 {part} 的网格对象，曲面请先细分导出")
    mesh = matches[0]
    if len(mesh.Vertices) > MAX_TRI*2 or len(mesh.Faces) + mesh.Faces.QuadCount > MAX_TRI:
        raise ValueError("请简化网格到 20 万三角面以内")
    mesh.Faces.ConvertQuadsToTriangles()
    return [(p.X, p.Y, p.Z) for p in mesh.Vertices], [f[:3] for f in mesh.Faces]


def envelope(raw, suffix, part, *, units, up, baseline_hash=None):
    """Validate topology after welding exact UV seam duplicates, in part-local mm."""
    import numpy as np
    if units not in SCALE or up not in ("Y", "Z"):
        raise ValueError("请明确源单位 mm/cm/m/in 和右手坐标的向上轴 Y/Z")
    if len(raw) > MAX_BYTES:
        raise ValueError("外包络文件大于 24 MiB，请先简化")
    if suffix.lower() == ".obj":
        v, f = _obj(raw)
    elif suffix.lower() == ".3dm":
        v, f = _rhino(raw, units, up, part, baseline_hash)
    else:
        raise ValueError("外包络仅支持 .obj 和 .3dm 网格")
    if not 4 <= len(f) <= MAX_TRI or not v:
        raise ValueError("外包络需要 4 至 200000 个三角面")
    v, f = np.asarray(v, dtype=float), np.asarray(f, dtype=np.int32)
    if f.min() < 0 or f.max() >= len(v) or not np.isfinite(v).all() or np.max(np.abs(v)) > 10000 / SCALE[units]:
        raise ValueError("外包络坐标越界、非有限或面索引无效")
    if up == "Y":
        v = v[:, [0, 2, 1]] * [1., -1., 1.]
    v, ids = np.unique(v*SCALE[units], axis=0, return_inverse=True)
    f = ids.reshape(-1)[f]
    a, b, c = v[f].transpose(1, 0, 2)
    if np.min(np.linalg.norm(np.cross(b-a, c-a), axis=1)) < 1e-10:
        raise ValueError("外包络含退化三角形")
    pairs = np.concatenate((f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]))
    # Edge correspondence also lets the cutter stitch triangles without a
    # tolerance that could join adjacent branches of a narrow concavity.
    edges, inv, n = np.unique(np.sort(pairs, axis=1), axis=0, return_counts=True, return_inverse=True)
    inv = inv.reshape(-1)
    if (np.any(n != 2) or np.any(np.bincount(inv, weights=np.sign(pairs[:, 0]-pairs[:, 1])))
            or len(v)-len(edges)+len(f) != 2):
        raise ValueError("需单个封闭、方向一致、无孔洞的外包络，请在工程层开孔及抽壳")
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    graph = coo_matrix((np.ones(len(edges)), edges.T), shape=(len(v), len(v)))
    if connected_components(graph, directed=False, return_labels=False) != 1:
        raise ValueError("外包络不能包含独立网格或孤立顶点")
    z = v[:, 2]
    for end in (z.min(), z.max()):
        if not np.any(np.all(abs(z[f]-end) < 1e-7, axis=1)):
            raise ValueError("当前仅支持上下端均有水平封口的外包络")
    return v, f, edges, inv.reshape(3, -1).T


def _section(v, edges, by_face, z, count):
    """Slice once, walk a single cycle, then sample from the right mid-height seam."""
    import numpy as np
    # Avoid slicing exactly through a vertex. The displacement is bounded by
    # 0.00001 mm, also at the first and last cap.
    lo, hi = v[:, 2].min(), v[:, 2].max()
    levels = np.unique(np.r_[max(z-1e-5, lo), np.clip(v[:, 2], max(z-1e-5, lo), min(z+1e-5, hi)), min(z+1e-5, hi)])
    idx = np.argmax(np.diff(levels))
    cut = (levels[idx]+levels[idx+1])/2
    above = v[:, 2] > cut
    cross = above[edges[:, 0]] != above[edges[:, 1]]
    mask = cross[by_face]
    pairs = by_face[mask].reshape(-1, 2)
    adjacent = {}
    for i, j in pairs:
        adjacent.setdefault(i, []).append(j)
        adjacent.setdefault(j, []).append(i)
    if len(adjacent) < 3 or any(len(xs) != 2 for xs in adjacent.values()):
        raise ValueError(f"Z={z:g} mm 处截面无法闭合")
    order, current = [], next(iter(adjacent))
    while current in adjacent:
        order.append(current)
        a, b = adjacent.pop(current)
        current = a if len(order) == 1 or a != order[-2] else b
    if adjacent or current != order[0]:
        raise ValueError(f"Z={z:g} mm 处有多个轮廓，请拆分为独立外包络")
    a, b = v[edges[order]].transpose(1, 0, 2)
    xy = (a+(b-a)*((cut-a[:, 2])/(b[:, 2]-a[:, 2]))[:, None])[:, :2]
    x, y = xy.T
    if np.dot(x, np.roll(y, -1))-np.dot(y, np.roll(x, -1)) < 0:
        xy = xy[::-1]
    path = np.vstack([xy, xy[0]])
    s = np.r_[0., np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    yc = (y.min()+y.max())/2
    signs = path[:, 1] > yc
    cuts = np.flatnonzero(signs[1:] != signs[:-1])
    if not len(cuts) or s[-1] < .1:
        raise ValueError("轮廓过小或无法确定放样接缝")
    t = (yc-path[cuts, 1])/(path[cuts+1, 1]-path[cuts, 1])
    seam = (s[cuts]+t*(s[cuts+1]-s[cuts]))[(path[cuts, 0]+t*(path[cuts+1, 0]-path[cuts, 0])).argmax()]
    sample = (seam+np.arange(count)*(s[-1]/count)) % s[-1]
    return [round(float(z), 5), np.round(np.column_stack([np.interp(sample, s, axis) for axis in path.T]), 4).tolist()]


def _code(spec):
    return "form:"+json.dumps(spec, separators=(",", ":"), allow_nan=False)


def fit(design, part, source, *, units, up, tolerance, sections=9, points=40):
    """Only replace the outer perimeter. Keep locations, bores, ports and mates."""
    import cadquery as cq
    import numpy as np
    if type(sections) != int or type(points) != int or not 2 <= sections <= 14 or not 5 <= points <= 64:
        raise ValueError("截面数量需为 2–14，每圈采点数量需为 5–64")
    number(tolerance, .001, 50, "双向采样允许偏差 mm")
    candidate = deepcopy(design)
    matches = [item for item in candidate["parts"] if item["id"] == part]
    if len(matches) != 1 or not re.fullmatch("[a-zA-Z][a-zA-Z0-9_]{0,47}", part):
        raise ValueError("外形需对应设计中唯一的零件 ID")
    target = matches[0]
    if not str(target.get("code", "")).startswith("form:"):
        raise ValueError("请先给出 form: 外壳基线，避免覆盖普通工程程序或采购件")
    spec, _ = validate_form(target["code"])
    features = {k: v for k, v in spec.items() if k not in ("rings", "sections")}
    source = Path(source)
    raw = content(source, MAX_BYTES)
    v, f, edges, by_face = envelope(raw, source.suffix, part, units=units, up=up, baseline_hash=_signature(design))
    heights = np.linspace(v[:, 2].min(), v[:, 2].max(), sections)
    rings = [_section(v, edges, by_face, z, points) for z in heights]
    target["code"] = _code(dict(rings=rings, **features))
    validate_form(target["code"])
    # Retain the unopened outer surface for comparison. An inner wall, floor
    # or intentionally drilled bore must not count as a styling deviation.
    smooth = solid(_code(dict(rings=rings)), cq)
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    mesh = BRepMesh_IncrementalMesh(smooth.wrapped, .01, False, .08, False)
    if not mesh.IsDone():
        raise ValueError("外包络曲面无法细分")
    coords, tri = smooth.tessellate(.02, .1)
    if not tri or len(tri) > 350000:
        raise ValueError("外包络曲面细分超出预算，请减少截面或采点")
    loft = np.array([p.toTuple() for p in coords]), np.asarray(tri)
    a, b = _to_surface((v, f), loft), _to_surface(loft, (v, f))
    error = max(a["max_mm"], b["max_mm"])
    if error > tolerance:
        raise ValueError(f"外包络双向采样偏差 {error:.5g} mm 超过 {tolerance:g} mm，请调整截面或分件")
    if features:
        solid(target["code"], cq)  # refuse detached or non-cutting interfaces before hand-off
    appearance = candidate.setdefault("appearance", {})
    automatic = [p["id"] for p in candidate["parts"] if p.get("code", "").startswith("form:")]
    names = appearance.setdefault("mesh", automatic)
    if part not in names:
        names.append(part)
    report = dict(schema=1, part=part, format=source.suffix.lower(), source_sha256=sha256(raw).hexdigest(),
                  source_units=units, source_up=up, coordinate_map="x,-z,y" if up == "Y" else "x,y,z",
                  scale_to_mm=SCALE[units], frame="零件局部坐标，毫米，Z 向上",
                  offset_mm=target["offset"], rotation_deg=target.get("rotation", [0, 0, 0]),
                  input_triangles=len(f), sections=sections, points=points, features=features,
                  source_to_loft=a, loft_to_source=b, max_mm=error, tolerance_mm=tolerance,
                  scope="未抽壳和开孔前的外包络，双向抽样非全局界限，尚需按完整装配复建并反读 STEP。")
    return candidate, report



def _json(path):
    return json.loads(content(Path(path), 500_000).decode("utf-8-sig"))


def _write(path, data):
    with path.open("x", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, allow_nan=False, indent=2)


def prepare(design, part, source, dest, **options):
    """Create a private proposal; never edit or publish a user's project here."""
    dest, source = Path(dest), Path(source)
    candidate, report = fit(design, part, source, **options)
    raw = content(source, MAX_BYTES)
    if sha256(raw).hexdigest() != report["source_sha256"]:
        raise ValueError("导入期间外包络已改变，请重试")
    dest.mkdir(exist_ok=False)
    with (dest/("source"+report["format"])).open("xb") as out:
        out.write(raw)
    _write(dest/"baseline.json", design)
    _write(dest/"design.json", candidate)
    report["baseline_sha256"] = sha256(content(dest/"baseline.json")).hexdigest()
    report["proposal_sha256"] = sha256(content(dest/"design.json")).hexdigest()
    _write(dest/"transfer.json", report)
    return candidate, report


def verify(bundle, project, *, revision=None):
    """Re-fit from the preserved source and bind the result to a checked release."""
    from .m1_store import Store
    from .m5 import normalize
    from .kinematics import normalize as normalize_motion
    root = Path(bundle)
    transfer = _json(root/"transfer.json")
    suffix = transfer["format"]
    if suffix not in (".obj", ".3dm"):
        raise ValueError("外形来源格式不合法")
    for name, key in (("source"+suffix, "source"), ("baseline.json", "baseline"), ("design.json", "proposal")):
        if sha256(content(root/name, MAX_BYTES)).hexdigest() != transfer[key+"_sha256"]:
            raise ValueError(f"{name} 已变更，请重新拟合")
    part = transfer["part"]
    expected, measured = fit(_json(root/"baseline.json"), part, root/("source"+suffix),
                             units=transfer["source_units"], up=transfer["source_up"],
                             tolerance=transfer["tolerance_mm"], sections=transfer["sections"], points=transfer["points"])
    if expected != _json(root/"design.json"):
        raise ValueError("无法从外包络和工程基线复现提案")
    if not (Path(project)/".m1"/"state.json").is_file():
        raise ValueError("请指定既有发布工程")
    store = Store(project)
    state = store.read()
    revision = state["revision"] if revision is None else revision
    release = store.at(state, revision)
    if not store.verify(state, revision)["ok"]:
        raise ValueError("交付文件与发布记录不一致")
    actual = _json(release/"design.json")
    for key in ("parts", "mates", "rules", "motion", "systems", "appearance"):
        value = expected.get(key)
        if key == "appearance":
            value = normalize(value, expected["parts"])
        elif key == "motion":
            value = normalize_motion(value, expected["parts"])
        elif key == "parts":
            for p in value:
                if p.get("rotation") == [0, 0, 0]:
                    p.pop("rotation")
        if (actual.get(key) or None) != (value or None):
            raise ValueError(f"交付版 {key} 与外形提案不符，请按最新工程基线重新拟合")
    check = json.loads(content(release/"appearance.json"))
    digest = sha256(content(release/"assembly.step")).hexdigest()
    geometry = [g for g in check["geometry"] if g["part"] == part]
    if (check["sha256"] != digest or check["status"] != "pass"
            or len(geometry) != 1 or geometry[0]["status"] != "pass"):
        raise ValueError("外观、装配 STEP 或制造网格缺少通过记录")
    return dict(project=store.base.name, revision=revision, sha256=digest, part=part,
                transfer=measured, stl_to_step_sample_mm=geometry[0]["max_mm"],
                manufacturing_sha256=geometry[0]["stl_sha256"], checks=check["checks"],
                scope="复算外包络，核对发布版零件、位姿、工程约束和制造网格。外观偏好与实物试装仍待确认。")


def reference(bundle, project, output, *, revision=None):
    """Write a Rhino file in the editable skin's frame with locked STEP context."""
    from .m1_store import Store
    audit = verify(bundle, project, revision=revision)
    store = Store(project)
    release = store.at(store.read(), audit["revision"])
    design = _json(release/"design.json")
    part = audit["part"]
    info = audit["transfer"]
    source = content(Path(bundle)/("source"+info["format"]), MAX_BYTES)
    if sha256(source).hexdigest() != info["source_sha256"]:
        raise ValueError("回传时来源网格已改变")
    v, f, _, _ = envelope(source, info["format"], part, units=info["source_units"], up=info["source_up"])
    meshes = local_meshes(release, design, part, audit["sha256"])
    return write_rhino(output, audit, design, part, (v, f), meshes)


def local_meshes(release, design, part, step_hash):
    """Reference geometry comes from the released assembly STEP, in the editable frame."""
    import cadquery as cq
    import numpy as np
    from .m5_mesh import load
    parts = {p["id"]: p for p in design["parts"]}
    _, meshes, observed = load(release, parts)
    if step_hash != observed:
        raise ValueError("回传时 STEP 已更改")
    item = parts[part]
    transform = cq.Location(*item["offset"], *item.get("rotation", [0, 0, 0])).wrapped.Transformation().Inverted()
    mat = np.array([[transform.Value(i+1, j+1) for j in range(4)] for i in range(3)])
    return {key: (vertices @ mat[:, :3].T+mat[:, 3], faces) for key, (vertices, faces) in meshes.items()}


def write_rhino(output, audit, design, part, skin, meshes):
    from tempfile import TemporaryDirectory
    try:
        import rhino3dm as r
    except ImportError:
        raise ValueError("3DM 回传需安装可选依赖 rhino3dm") from None
    output = Path(output)
    if output.suffix.lower() != ".3dm":
        raise ValueError("回传文件请使用 .3dm 后缀")
    step_hash = audit["sha256"]
    parts = {p["id"]: p for p in design["parts"]}
    doc = r.File3dm()
    doc.Settings.ModelUnitSystem = r.UnitSystem.Millimeters
    doc.ApplicationName = "Zhizao / STEP review"
    doc.Strings["assembly_sha256"] = step_hash
    doc.Strings["zhizao_baseline_sha256"] = _signature(design)
    doc.Strings["release"] = f"{audit['project']} / r{audit['revision']:03d}"
    doc.Strings["frame"] = f"{part} local / mm / Z up"

    def add(name, xyz, faces, color, locked):
        layer = r.Layer()
        layer.Name = name
        layer.Color = (*bytes.fromhex(color.lstrip("#")), 255)
        layer.Locked = locked
        layer.Visible = skin is None or name != "STEP · "+part
        attr = r.ObjectAttributes()
        attr.Name, attr.LayerIndex = name, doc.Layers.Add(layer)
        mesh = r.Mesh()
        for x, y, z in xyz:
            mesh.Vertices.Add(float(x), float(y), float(z))
        for a, b, c in faces:
            mesh.Faces.AddFace(int(a), int(b), int(c))
        if not mesh.Normals.ComputeNormals() or not mesh.IsValid:
            raise ValueError(f"3DM 参考网格无效，零件 {name}")
        doc.Objects.AddMesh(mesh, attr)

    if skin is not None:
        add(part, *skin, parts[part]["color"], False)
    for key, (vertices, faces) in meshes.items():
        add("STEP · "+key, vertices, faces, parts[key]["color"], True)
    with TemporaryDirectory() as temp:
        path = Path(temp)/"context.3dm"
        if not doc.Write(str(path), 8):
            raise ValueError("3DM 回传写入失败")
        raw = content(path, MAX_BYTES)
        readback = r.File3dm.FromByteArray(raw)
        if (not readback or len(readback.Objects) != int(skin is not None)+len(parts)
                or readback.Strings["assembly_sha256"] != step_hash
                or sum(layer.Locked for layer in readback.Layers) != len(parts)):
            raise ValueError("3DM 回传图层校验失败")
        with output.open("xb") as stream:
            stream.write(raw)
    return dict(project=audit["project"], revision=audit["revision"], editable=part if skin is not None else None, locked=list(parts),
                step_sha256=step_hash, file_sha256=sha256(raw).hexdigest(), frame=doc.Strings["frame"],
                scope="仅修改同名外包络。锁定图层为 STEP 细分参考，回导时忽略，工程接口沿用原设计。")


def main():
    parser = argparse.ArgumentParser(description="导入零件局部外包络，保留工程接口，在发布后核实同版证据。")
    commands = parser.add_subparsers(dest="action", required=True)
    new = commands.add_parser("fit", help="生成独立提案，不修改工程")
    new.add_argument("baseline", type=Path, help="含 form: 基线的 design.json")
    new.add_argument("part", help="零件 ID，也是 3DM 对象名")
    new.add_argument("source", type=Path, help="单一闭合、平端外包络 .obj 或 .3dm")
    new.add_argument("destination", type=Path, help="新提案目录")
    new.add_argument("--units", choices=SCALE, required=True)
    new.add_argument("--up", choices=["Y", "Z"], required=True)
    new.add_argument("--tolerance", type=float, required=True, help="抽样最大允许偏差，毫米")
    new.add_argument("--sections", type=int, default=9)
    new.add_argument("--points", type=int, default=40)
    for action, help_text in [("verify", "重算拟合，核实已发布版本与提案一致"),
                              ("reference", "回传可编辑网格和同坐标系下的锁定工程参考层")]:
        audit = commands.add_parser(action, help=help_text)
        audit.add_argument("bundle", type=Path)
        audit.add_argument("project", type=Path)
        if action == "reference":
            audit.add_argument("output", type=Path)
        audit.add_argument("--revision", type=int)
    args = parser.parse_args()
    try:
        if args.action == "fit":
            _, result = prepare(_json(args.baseline), args.part, args.source, args.destination, units=args.units,
                                up=args.up, tolerance=args.tolerance, sections=args.sections, points=args.points)
        elif args.action == "reference":
            result = reference(args.bundle, args.project, args.output, revision=args.revision)
        else:
            result = verify(args.bundle, args.project, revision=args.revision)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
