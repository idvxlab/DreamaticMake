"""Bounded declarative assemblies. All lengths and relative coordinates are in mm."""
from copy import deepcopy
from itertools import combinations
import json
import math
import re
from urllib.parse import urlsplit
from .electrical import CIRCUIT_SCHEMA, normalize_circuit


def _record(required, **fields):
    return {"type": "object", "properties": fields, "required": required.split(), "additionalProperties": False}


def _list(item, lo, hi):
    return {"type": "array", "items": item, "minItems": lo, "maxItems": hi}


def _number(lo, hi):
    return {"type": "number", "minimum": lo, "maximum": hi}


_coord = _number(-2000, 2000)
_length = _number(0.05, 2000)
_position = _list(_coord, 3, 3)
_size = _list(_length, 3, 3)
_text = {"type": "string", "minLength": 1, "maxLength": 1000}
_label = {**_text, "maxLength": 100}
_id = {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,39}$"}
_shape = {"type": "string", "enum": ["box", "cylinder"]}
_section = _record("profile z center width height",
                   profile={"type":"string","enum":["circle","ellipse","rounded_rect"]},
                   z=_number(0,2000), center=_list(_coord,2,2), width=_length,height=_length,radius=_length)
_flange = _record("width height thickness radius",width=_length,height=_length,thickness=_length,radius=_length)
_url = {"type": "string", "maxLength": 500}
_cut = _record("shape offset size", shape=_shape, offset=_position, size=_size)
_hole = _record("axis at diameter", id=_id, axis={"type": "string", "enum": list("xyz")},
                at=_list(_coord, 2, 2), diameter=_length)
_mount = _record("face gap pairs", face={"type":"string","enum":["top","bottom"]}, gap=_number(0,2000),
                 pairs=_list(_record("parent_hole child_hole", parent_hole=_id, child_hole=_id), 2, 8),
                 pin_diameter=_length)
_part = _record("id name mode shape size spec", id=_id, name=_label,
                mode={"type": "string", "enum": ["print", "buy"]}, shape={"type":"string","enum":["box","cylinder","loft"]},
                size=_size, parent={**_id, "type": ["string", "null"]}, offset=_position, mount=_mount,
                moving={"type": "boolean"}, approach=_position, cuts=_list(_cut, 0, 24),
                install_step={"type":"integer","minimum":1,"maximum":48},
                holes=_list(_hole, 0, 32), spec=_text, source=_url, sections=_list(_section,2,8),
                wall=_length,flange=_flange)
_material = _record("id name qty spec", id=_id, name=_label,
                    qty={"type": "integer", "minimum": 1, "maximum": 999}, spec=_text, source=_url)
_step = _record("title instruction parts", title=_label, instruction=_text, parts=_list(_id, 0, 32))
_joint = _record("type fixed moving origin axis min_deg max_deg",type={"type":"string","enum":["revolute"]},
                 fixed=_id,moving=_id,origin=_position,axis=_position,
                 min_deg=_number(-360,0),max_deg=_number(0,360))
RECIPE_SCHEMA = _record("name parts steps", name=_label, travel=_number(0, 1000), min_wall=_length,
                        parts=_list(_part, 1, 16), materials=_list(_material, 0, 24), steps=_list(_step, 1, 48),
                        circuit=CIRCUIT_SCHEMA,joint=_joint)


def _validate(value, schema, path):
    """Validate the JSON Schema subset used above using only the standard library."""
    kind = {dict: "object", list: "array", str: "string", bool: "boolean", type(None): "null",
            int: "integer", float: "number"}.get(type(value))
    types = schema["type"]
    types = types if isinstance(types, list) else [types]
    if kind not in types and not (kind == "integer" and "number" in types):
        raise ValueError(f"{path} 应为 {' / '.join(types)}")
    if kind == "object":
        unknown = value.keys() - schema["properties"].keys()
        missing = set(schema["required"]) - value.keys()
        if missing or unknown:
            raise ValueError(f"{path} 缺少字段 {sorted(missing)}；无法识别的字段 {sorted(unknown)}")
        for k, item in value.items():
            _validate(item, schema["properties"][k], f"{path}.{k}")
    elif kind == "array":
        if not schema["minItems"] <= len(value) <= schema["maxItems"]:
            raise ValueError(f"{path} 数组长度须在 {schema['minItems']} 至 {schema['maxItems']} 内")
        for i, item in enumerate(value):
            _validate(item, schema["items"], f"{path}[{i}]")
    elif kind in {"integer", "number"}:
        if not schema["minimum"] <= value <= schema["maximum"] or not math.isfinite(value):
            raise ValueError(f"{path} 超出数值范围")
    elif kind == "string":
        if ("enum" in schema and value not in schema["enum"]
                or "pattern" in schema and not re.fullmatch(schema["pattern"], value)
                or not schema.get("minLength", 0) <= len(value.strip()) <= schema.get("maxLength", 1000)
                or len(value) > schema.get("maxLength", 1000)
                or any(ord(c) < 32 for c in value)):
            raise ValueError(f"{path} 文本取值无效")


def _poses(parts):
    by_id = {p["id"]: p for p in parts}
    known = {}

    def visit(key, chain):
        if key in known:
            return known[key]
        if key in chain or key not in by_id:
            raise ValueError("装配 parent 循环或不存在：" + " → ".join((*chain, key)))
        part = by_id[key]
        parent = part.get("parent")
        origin, moving = visit(parent, (*chain, key)) if parent else ((0, 0, 0), False)
        if ("mount" in part) == ("offset" in part):
            raise ValueError(key + " 的装配位置必须给出 offset 或 mount 中的一项")
        if "mount" in part:
            if not parent:
                raise ValueError(key + " 的孔位装配缺少 parent")
            from .mounting import resolve
            offset = resolve(by_id[parent], part)["offset_mm"]
        else:
            offset = part["offset"]
        known[key] = tuple(x + y for x, y in zip(origin, offset)), moving or part.get("moving", False)
        return known[key]

    for key in by_id:
        visit(key, ())
    return known


def _link_named_materials(materials, steps):
    """Recover omitted non-model BOM references only where the step names that item."""
    def compact(value):
        return re.sub(r"\s+", "", value).casefold()
    labels = {m["id"]:compact(m["name"]) for m in materials}
    aliases = {k:{v} for k,v in labels.items()}
    # A generic term can identify the material only if the BOM has one such item.
    for term in ("螺钉", "螺栓", "螺母", "垫圈", "隔套", "扎带", "衬套"):
        matching = [k for k,v in labels.items() if term in v]
        if len(matching) == 1:
            aliases[matching[0]].add(term)
    for key in labels:
        if any(key in s["parts"] for s in steps):
            continue
        for s in steps:
            wording = compact(s["title"] + " " + s["instruction"])
            if any(a in wording for a in aliases[key]) or re.search(
                    r"(?<![a-z0-9_])" + re.escape(key) + r"(?![a-z0-9_])", s["instruction"], re.I):
                s["parts"].append(key)


def normalize_recipe(recipe):
    _validate(recipe, RECIPE_SCHEMA, "recipe")
    spec = deepcopy(recipe)
    spec.setdefault("travel", 0)
    spec.setdefault("materials", [])
    parts = spec["parts"]
    records = parts + spec["materials"]
    ids = {p["id"] for p in records}
    if len(ids) != len(records):
        raise ValueError("零件和物料 ID 必须唯一")
    for p in records:
        if re.fullmatch(r"con|prn|aux|nul|com[1-9]|lpt[1-9]|assembly", p["id"]):
            raise ValueError("保留的零件文件名：" + p["id"])
        if p.get("source"):
            u = urlsplit(p["source"])
            if u.scheme != "https" or not u.hostname or u.username or u.password or u.port not in (None, 443):
                raise ValueError("source 须为 HTTPS 资料链接")
    poses = _poses(parts)
    if "joint" in spec:
        from .motion import moving_group
        if spec["travel"] or any(p.get("moving") for p in parts):
            raise ValueError("一个 recipe 只能使用一个运动自由度；旋转关节不能与 moving 或正行程混用")
        moving_group(spec["joint"],parts)
    if bool(spec["travel"]) != any(moving for _, moving in poses.values()):
        raise ValueError("正行程需要移动零件；移动零件需要正行程 travel")
    if not any(p["mode"] == "print" for p in parts):
        raise ValueError("本装配至少需要一个打印件")
    for p in parts:
        if p["shape"] == "loft":
            from .loft import validate
            validate(p)
        elif {"wall","sections","flange"} & p.keys():
            raise ValueError(p["id"] + " 的 sections、wall、flange 只用于放样")
        for g in [p, *p.get("cuts", [])]:
            if g["shape"] == "cylinder" and g["size"][0] != g["size"][1]:
                raise ValueError(p["id"] + " 的 Z 向圆柱需要相同 X/Y 直径")
        for h in p.get("holes", []):
            indexes = [i for i, a in enumerate("xyz") if a != h["axis"]]
            for axis, center in zip(indexes, h["at"]):
                if center - h["diameter"]/2 < -1e-7 or center + h["diameter"]/2 > p["size"][axis] + 1e-7:
                    raise ValueError(p["id"] + " 的通孔超出外廓；边缘缺口请用 cuts 描述")
    for p in parts:
        mentions = [n for n, step in enumerate(spec["steps"], 1) if p["id"] in step["parts"]]
        install = p.get("install_step")
        if install is not None and install not in mentions:
            raise ValueError(p["id"] + " 的 install_step 必须引用一个实际使用该件的步骤")
        if mentions:
            p.setdefault("install_step", mentions[0])
    # A file explicitly printed in a step is a dependency even when its mesh only
    # joins the animation later. Old recipes keep their original animation timing.
    for step in spec["steps"]:
        for p in parts:
            if p["mode"] == "print" and p["id"] not in step["parts"] and re.search(
                    r"(?<![\w-])" + re.escape(p["id"]) + r"\.stl\b", step["instruction"], re.I | re.ASCII):
                step["parts"].append(p["id"])
    _link_named_materials(spec["materials"], spec["steps"])
    refs = {key for step in spec["steps"] for key in step["parts"]}
    if ids != refs:
        raise ValueError(f"步骤的零件引用有误：未知 {sorted(refs-ids)}；未引用 {sorted(ids-refs)}")
    if "circuit" in spec:
        spec["circuit"] = normalize_circuit(spec["circuit"], [p for p in records if p.get("mode") != "print"])
    return spec


def _primitive(spec, offset):
    from .cad import box, cylinder
    x, y, z = offset
    a, b, h = spec["size"]
    if spec["shape"] == "box":
        return box(x, y, z, a, b, h)
    return cylinder((x+a/2, y+b/2, z), (0, 0, 1), a/2, h)


def _part_solid(part):
    from .cad import cylinder
    loft_gap = None
    if part["shape"] == "loft":
        from .loft import solid
        try:
            shape,loft_gap = solid(part)
        except RuntimeError as error:
            raise ValueError(f"{part['id']} 的放样内核运算失败，请复核截面和偏心尺寸") from error
    else:
        shape = _primitive(part, (0, 0, 0))
    tools = [_primitive(c, c["offset"]) for c in part.get("cuts", [])]
    for h in part.get("holes", []):
        axis = "xyz".index(h["axis"])
        origin = list(h["at"])
        origin.insert(axis, -1)
        direction = [int(k == axis) for k in range(3)]
        tools.append(cylinder(origin, direction, h["diameter"]/2, part["size"][axis] + 2))
    for n, tool in enumerate(tools, 1):
        reduced = shape.cut(tool).clean()
        if shape.Volume() - reduced.Volume() <= 1e-7:
            raise ValueError(f"{part['id']} 第 {n} 个切除特征没有去除材料")
        if len(reduced.Solids()) != 1 or not reduced.isValid() or reduced.Volume() < 1e-6:
            raise ValueError(f"{part['id']} 第 {n} 个切除后须保留一个完整有效的实体")
        shape = reduced
    return shape,loft_gap


def _bounds(shape):
    b = shape.BoundingBox()
    return (b.xmin, b.ymin, b.zmin), (b.xmax, b.ymax, b.zmax)


def _intersection(a, b):
    lo, hi = _bounds(a)
    other_lo, other_hi = _bounds(b)
    if any(min(hi[i], other_hi[i]) - max(lo[i], other_lo[i]) < 1e-7 for i in range(3)):
        return 0.0
    return max(0.0, a.intersect(b).Volume())


def _swept_box(shape, delta):
    from .cad import box
    lo, hi = _bounds(shape)
    return box(*(x + min(d, 0) for x, d in zip(lo, delta)),
               *(y - x + abs(d) for x, y, d in zip(lo, hi, delta)))


def _prismatic_sweep(shape, delta):
    """For a straight constant section, its exact translational sweep is a longer prism."""
    import cadquery as cq
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    v = cq.Vector(delta)
    if v.Length <= 1e-8 or len(shape.Solids()) != 1:
        return None
    axis = v.normalized()
    trailing, leading = [], []
    for face in shape.Faces():
        kind = face.geomType()
        if kind == "PLANE":
            normal = face.normalAt()
            if normal.cross(axis).Length <= 1e-11:
                (leading if normal.dot(axis) > 0 else trailing).append(face)
            elif abs(normal.dot(axis)) > 1e-11:
                return None
        elif kind == "CYLINDER":
            surface_axis = BRepAdaptor_Surface(face.wrapped).Cylinder().Axis().Direction()
            direction = cq.Vector(surface_axis.X(), surface_axis.Y(), surface_axis.Z())
            if direction.cross(axis).Length > 1e-11:
                return None
        else:
            return None
    # Two caps and only axial side surfaces exclude blind bores, shoulders, tapers and fillets.
    if len(trailing) != 1 or len(leading) != 1:
        return None
    start, end = trailing[0], leading[0]
    length = (end.Center()-start.Center()).dot(axis)
    if length <= 1e-8:
        return None
    # The cap can include through-bores. Preserve every inner wire in the swept solid.
    return cq.Solid.extrudeLinear(start.outerWire(), start.innerWires(), axis*(length+v.Length))


def _path(a, b, delta):
    """Return the path verdict and an exact-sweep separation if measured. Contact is allowed."""
    reverse = tuple(-d for d in delta)
    for moving, fixed, vector in ((a, b, delta), (b, a, reverse)):
        if _intersection(_swept_box(moving, vector), fixed) <= 1e-6:
            return "clear", None
    for moving, fixed, vector in ((a, b, delta), (b, a, reverse)):
        swept = _prismatic_sweep(moving, vector)
        if swept is not None:
            if _intersection(swept, fixed) > 1e-6:
                return "collision", None
            return "clear", swept.distance(fixed)
    # Restrict samples to the interval where the two AABBs may share volume.
    alo, ahi = _bounds(a)
    blo, bhi = _bounds(b)
    begin, end = 0., 1.
    for i, d in enumerate(delta):
        if abs(d) > 1e-8:
            enter, leave = sorted(((blo[i]-ahi[i])/d, (bhi[i]-alo[i])/d))
            begin, end = max(begin, enter), min(end, leave)
    if end <= begin:
        return "clear", None
    for i in range(9):
        t = begin + (end - begin)*i/8
        if _intersection(a.translate(tuple(t*d for d in delta)), b) > 1e-6:
            return "collision", None
    return "undetermined", None


def _wall_distances(shape, part):
    """Measure material bounded by overlapping, opposing axis-aligned planar faces."""
    faces = []
    for face in shape.Faces():
        if face.geomType() != "PLANE":
            continue
        normal = face.normalAt().toTuple()
        axis = max(range(3), key=lambda i: abs(normal[i]))
        if abs(normal[axis]) > 0.99999:
            faces.append((face, axis, normal[axis], face.Center().toTuple()[axis]))
    candidates = []
    for low, high in combinations(faces, 2):
        if low[3] > high[3]:
            low, high = high, low
        gap = high[3]-low[3]
        if high[1] != low[1] or low[2] >= 0 or high[2] <= 0 or gap <= 1e-7:
            continue
        move = tuple(gap if i == low[1] else 0 for i in range(3))
        for patch in low[0].translate(move).intersect(high[0]).Faces():
            if patch.Area() <= 1e-7:
                continue
            probe = tuple(c-m/2 for c,m in zip(patch.Center().toTuple(), move))
            if shape.isInside(probe):
                candidates.append(gap)
    # Plain rectangular stock with drilled holes also has curved wall surfaces.
    if part["shape"] == "box" and not part.get("cuts"):
        for h in part.get("holes", []):
            cross = [x for i, x in enumerate(part["size"]) if "xyz"[i] != h["axis"]]
            candidates.extend(min(c, bound-c)-h["diameter"]/2 for c, bound in zip(h["at"], cross))
        for a, b in combinations(part.get("holes", []), 2):
            if a["axis"] == b["axis"]:
                gap = math.dist(a["at"], b["at"]) - (a["diameter"]+b["diameter"])/2
                if gap > 1e-7:
                    candidates.append(gap)
    return candidates


def _assembly_checks(parts, travel):
    from .cad import check, pending
    checks = []
    for a, b in combinations(parts, 2):
        label = a.id + " / " + b.id
        both_printed = a.printable and b.printable
        volume = _intersection(a.shape, b.shape)
        if volume > 1e-6:
            if both_printed:
                checks.append(check("打印实体相交 " + label, False, round(volume, 4), "mm³", "归位处实体交集。"))
            else:
                checks.append(pending("采购包络相交 " + label, f"归位处简模重叠 {volume:.4g} mm³；需实测或以详细外形复核。"))
        shifts = []
        if travel and a.moving != b.moving:
            shifts.append(("工作行程", ((1 if a.moving else -1)*travel, 0, 0)))
        shifts.append(("装入路径", tuple((x if a.stage >= b.stage else 0) - (y if b.stage >= a.stage else 0)
                                       for x, y in zip(a.approach, b.approach))))
        for title, delta in shifts:
            if not any(delta):
                continue
            result, gap = _path(a.shape, b.shape, delta)
            if result == "collision":
                if both_printed:
                    checks.append(check(title + "相交 " + label, False, None, "", "声明的直线路径经过另一打印实体。"))
                else:
                    checks.append(pending(title + "采购包络干涉 " + label, "简模相交，需复核实物、安装顺序及方向。"))
            elif result == "undetermined":
                checks.append(pending(title + "未能证明净空 " + label, "连续扫掠包络存在重叠；9 个截面未发现实体交叠。"))
            elif gap is not None:
                checks.append(check(title + "全程几何间距 " + label, True, round(gap,4), "mm",
                    "识别沿平移方向的恒截面实体，保留端面内孔，挤出覆盖全行程后与另一实体测距。采购件按建模包络；零间距表示接触。"))
    return checks


def _circuit_result(spec, out):
    if "circuit" not in spec:
        return None
    from .electrical import build_circuit
    known = [p for p in spec["parts"] if p["mode"] == "buy"] + spec["materials"]
    net = build_circuit(spec["circuit"], known, out)
    failed = [f"{c['name']}。{c['basis']}" for c in net["checks"] if c["status"] == "fail"]
    if failed:
        raise ValueError("电气连接或额定值冲突：" + "；".join(failed))
    return net


def _recipe_sources(spec, net):
    urls = [p["source"] for p in [*spec["parts"], *spec["materials"]] if p.get("source")]
    return list(dict.fromkeys(urls + (net["sources"] if net else [])))


def _recipe_bom(spec):
    from .cad import row
    bom = []
    for p in spec["parts"]:
        dims = " × ".join(f"{x:g}" for x in p["size"])
        bom.append(row(p["id"],p["name"],1,p["mode"],f"{p['spec']}；包络 {dims} mm",
                       "" if p["mode"] == "print" else p["name"],p.get("source", "")))
    for m in spec["materials"]:
        bom.append(row(m["id"],m["name"],m["qty"],"buy",m["spec"],m["name"],m.get("source", "")))
    return bom


def only_circuit_changed(before, after):
    """BOM rating text and evidence may change with the circuit. All viewer inputs must match."""
    if before.get("circuit") == after.get("circuit"):
        return False
    def geometry(spec):
        inputs = {k: v for k, v in spec.items() if k != "circuit"}
        for group in ("parts", "materials"):
            inputs[group] = [{k: v for k, v in p.items() if k not in ("spec", "source")} for p in spec[group]]
        return inputs
    return geometry(before) == geometry(after)


def rewire_recipe(spec, previous, out, cad_files):
    """Rebuild documents from checked CAD assets without running shape generation or export."""
    from .cad import _guide
    from .reuse import copy_cad_files
    net = _circuit_result(spec, out)
    cad = json.loads((previous / "cad-result.json").read_text(encoding="utf-8"))
    artifacts = cad["artifacts"]
    documents = {"recipe.json", "cad-result.json", artifacts["guide"]}
    if "wiring_list" in artifacts:
        old = json.loads((previous / artifacts["wiring_list"]).read_text(encoding="utf-8"))
        documents.update(old["artifacts"].values())
        for key in old["artifacts"]:
            del artifacts[key]
        cad["checks"] = [c for c in cad["checks"] if c not in old["checks"]]
    copy_cad_files(previous, out, (path for path in cad_files if path not in documents))
    cad.update(params=spec, bom=_recipe_bom(spec), sources=_recipe_sources(spec, net))
    if net:
        # export_assembly appends the solid-validity check after the recipe's checks.
        cad["checks"][-1:-1] = net["checks"]
        artifacts.update(net["artifacts"])
    _guide(out / artifacts["guide"], cad)
    (out / "cad-result.json").write_text(json.dumps(cad, ensure_ascii=False, indent=2), encoding="utf-8")
    return cad


def build_recipe(recipe, out):
    spec = normalize_recipe(recipe)
    net = _circuit_result(spec, out)
    from .cad import Part, check, export_assembly, pending
    poses = _poses(spec["parts"])
    rotating=set()
    if "joint" in spec:
        from .motion import moving_group
        rotating=moving_group(spec["joint"],spec["parts"])
    parts, checks = [], []
    stages = {p["id"]: p.get("install_step") or next(n for n,s in enumerate(spec["steps"],1) if p["id"] in s["parts"])
              for p in spec["parts"]}
    top = max(poses[p["id"]][0][2] + p["size"][2] for p in spec["parts"])
    for p in spec["parts"]:
        key = p["id"]
        origin, moving = poses[key]
        printable = p["mode"] == "print"
        local,loft_gap = _part_solid(p)
        if loft_gap is not None:
            threshold=spec.get("min_wall",0) if printable else 0
            detail=(f"主体内外放样侧面的 BRep 最近距离，截面每侧内缩 {p['wall']:g} mm。"
                    + (f"设计阈值 {threshold:g} mm。" if threshold else ""))
            modified=bool(p.get("flange") or p.get("holes") or p.get("cuts"))
            if modified:
                detail+="该数值测于加法兰、开孔或切口之前。"
            checks.append(check("放样主体侧壁间距 " + key, loft_gap+1e-6>=threshold,round(loft_gap,4),"mm",detail))
            if modified:
                checks.append(pending("连接处局部壁厚 " + key,"法兰根部、孔周及切口到内腔的最薄处需另行检查。"))
        elif printable and p["shape"] == "loft" and "min_wall" in spec:
            checks.append(pending("实芯放样局部厚度 " + key,"当前检查覆盖实体有效性；实芯渐变件的端部、侧孔与切口最薄处需另行测量。"))
        if printable and "min_wall" in spec and p["shape"] != "loft":
            values = _wall_distances(local, p)
            if values:
                thin = min(values)
                checks.append(check("已测局部壁厚 " + key, thin+1e-6 >= spec["min_wall"], round(thin, 3),
                                    "mm", f"相对平面及无开槽方坯的孔边距与同向孔间距；设计阈值 {spec['min_wall']:g} mm。"))
        approach = tuple(p.get("approach", (0, 0, top-origin[2]+12)))
        parts.append(Part(key, p["name"], local.translate(origin), "#147d85" if printable else "#b77d51",
                          stages[key], printable, moving or key in rotating, approach))
    interference = _assembly_checks(parts,spec["travel"])
    if not interference:
        checks.append(check("简模归位、装入及声明行程的相交检查",True,len(parts),"件",
                            "按步骤出现顺序、声明的直线移动及正体积交集检查；共面接触可接受。"))
    checks.extend(interference)
    checks.append(pending("打印与实物试装","复核未测局部壁厚、打印方向、支撑、层间强度、紧固与松紧。"))
    if any(not p.printable for p in parts) or spec["materials"]:
        checks.append(pending("采购接口实测","核对实物版本、连接器、引线、安装空间和供电；未建模物料亦须试装。"))
    notes = ["坐标与尺寸单位为毫米。表中规格按输入记录，制造公差、线缆及未建模物料需另行核对。",
             "动画按步骤中零件第一次出现的顺序装入；工具、手部空间和非直线装配动作由实物验证。"]
    if any(p["shape"]=="loft" for p in spec["parts"]):
        notes.append("放样按平行截面逐段直纹连接，尺寸为外轮廓；流量、压降与打印后强度待试验验证。")
    artifacts = {}
    if any(p.get("mount") for p in spec["parts"]):
        from .mounting import report_mounts
        artifacts["mounts"] = report_mounts(spec["parts"], poses, out, checks)
    if "joint" in spec:
        from .motion import assess
        checks.extend(assess(spec["joint"],parts,out))
        artifacts["joint_motion"]="joint-motion.json"
        j=spec["joint"]
        notes.append(f"旋转关节 {j['moving']} 相对 {j['fixed']}：总装轴上一点 {j['origin']} mm，轴向 {j['axis']}，"
                     f"设计位姿为 0°，右手正向，角度范围 {j['min_deg']:g}° 到 {j['max_deg']:g}°。随动件：{', '.join(sorted(rotating))}。")
    if net:
        checks.extend(net["checks"])
        artifacts.update(net["artifacts"])
    return export_assembly("recipe",spec,out,parts,_recipe_bom(spec),spec["steps"],checks,
                           _recipe_sources(spec, net),notes,extra_artifacts=artifacts)
