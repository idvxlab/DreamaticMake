"""Locate parallel plates by corresponding Z-bore centres and a specified face gap."""
import json
import math


def _holes(part):
    holes = {}
    for hole in part.get("holes", []):
        key = hole.get("id")
        if key:
            if key in holes:
                raise ValueError(f"{part['id']} 的孔名 {key} 重复")
            holes[key] = hole
    return holes


def resolve(parent, child):
    mount = child["mount"]
    if parent["shape"] != "box" or child["shape"] != "box":
        raise ValueError("平行安装面当前支持方板及其开孔、切口")
    parent_holes, child_holes = _holes(parent), _holes(child)
    translation = None
    parent_points, child_points, pairs = set(), set(), []
    for pair in mount["pairs"]:
        a = parent_holes.get(pair["parent_hole"])
        b = child_holes.get(pair["child_hole"])
        if not a or not b or a["axis"] != "z" or b["axis"] != "z":
            raise ValueError(f"{parent['id']} 和 {child['id']} 装配需要对应的具名 Z 向通孔：{pair}")
        if tuple(a["at"]) in parent_points or tuple(b["at"]) in child_points:
            raise ValueError("同一孔中心不能重复用于两组定位")
        parent_points.add(tuple(a["at"]))
        child_points.add(tuple(b["at"]))
        delta = [x-y for x,y in zip(a["at"],b["at"])]
        if translation is None:
            translation = delta
        error = math.dist(delta, translation)
        if error > 1e-6:
            raise ValueError(f"{child['id']} 的 {pair['child_hole']} 与 {parent['id']} 的 "
                             f"{pair['parent_hole']} 在既定朝向上错开 {error:g} mm。请核对孔距或板朝向")
        available = min(a["diameter"], b["diameter"])
        if mount.get("pin_diameter", 0) > available:
            raise ValueError(f"定位件直径 {mount['pin_diameter']:g} mm 超过两侧最小孔径 {available:g} mm")
        pairs.append({**pair, "axis_error_mm":error, "diameters_mm":[a["diameter"], b["diameter"]]})
    gap = mount["gap"]
    z = parent["size"][2] + gap if mount["face"] == "top" else -gap - child["size"][2]
    return {"parent":parent["id"], "child":child["id"], "face":mount["face"], "gap_mm":gap,
            "offset_mm":[*translation,z], "pairs":pairs}


def report_mounts(parts, poses, out, checks):
    from .cad import check
    by_id = {p["id"]: p for p in parts}
    rows = []
    for part in parts:
        if "mount" in part:
            row = resolve(by_id[part["parent"]], part)
            row["assembly_origin_mm"] = list(poses[part["id"]][0])
            rows.append(row)
            checks.append(check("安装孔对齐 " + part["id"], True,
                                max(p["axis_error_mm"] for p in row["pairs"]), "mm",
                                f"{row['parent']} 与 {row['child']} 的 {len(row['pairs'])} 对具名孔在既定朝向下同轴。"
                                f"两板名义外表面间距 {row['gap_mm']:g} mm。支撑落点、实物公差和紧固另行复核。"))
    (out / "mounts.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return "mounts.json"
