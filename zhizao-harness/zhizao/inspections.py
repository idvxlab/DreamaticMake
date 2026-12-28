"""Reusable slicer reports keyed by the actual printable file and assumed material."""
from pathlib import Path
import math
import re
from time import monotonic
from . import printability
from .reuse import digest, file_hash


def saved_slices(project, record, manifest, material=None):
    from .project import read_json
    reports = {}
    assets = manifest.get("artifacts", {}).get("parts", {})
    root = (project / ".zhizao/slices").resolve()
    delivery = (project / record["delivery"]).resolve() if record.get("delivery") else None
    verified = {}
    for receipt in record.get("print_inspections", {}).values():
        part = receipt["part"]
        rel = assets.get(part, {}).get("stl")
        expected = manifest.get("hashes", {}).get(rel)
        if not expected or receipt["source_sha256"] != expected or material and receipt["material"] != material:
            continue
        if part not in verified and delivery is not None:
            stl = (delivery / rel).resolve()
            verified[part] = stl.is_relative_to(delivery) and stl.is_file() and file_hash(stl) == expected
        if not verified.get(part):
            continue
        path = (project / receipt["report"]).resolve()
        if not path.is_relative_to(root) or not path.is_file() or file_hash(path) != receipt.get("report_sha256"):
            continue
        data = read_json(path)
        if data.get("stl_sha256") == expected and data.get("settings", {}).get("filament_type") == receipt["material"]:
            reports[part, receipt["material"]] = (data, path)
    return reports


def estimate_print(project, record, manifest, part=None, material=None, copies=1, available_g=None):
    if type(copies) is not int or copies <= 0 or (available_g is not None and
            (not math.isfinite(available_g) or available_g < 0)):
        raise ValueError("打印件数须为正整数，手中余料须为非负克数。")
    parts = manifest.get("artifacts", {}).get("parts", {})
    if part is None and len(parts) == 1:
        part = next(iter(parts))
    if part not in parts:
        return {"status":"clarify", "message":"请指定要估算的打印件。", "parts":list(parts)}
    reports = {m: info for (p,m),info in saved_slices(project,record,manifest,material).items() if p == part}
    if not reports:
        return {"status":"estimate_unavailable","revision":record["revision"],"part":part,
                "message":"当前 STL 与所选材料还没有可核对的切片估算。","next":["slice",part,"--material",material or "PETG"]}
    if len(reports) > 1:
        return {"status":"clarify","message":"这个打印件有多种材料的估算，请指定材料。","materials":list(reports)}
    material, (data, path) = next(iter(reports.items()))
    estimates = data["slicing"]["estimates"]
    grams = estimates.get("filament_g")
    total = round(grams * copies, 3) if grams is not None else None
    lines = [f"{part} 使用 {material}，按同一设置逐件打印 {copies} 件。"]
    if total is not None:
        lines.append(f"估算每件 {grams:g} 克，共 {total:g} 克。")
    if estimates.get("duration"):
        lines.append("单件预计用时 " + estimates["duration"] + "。")
    margin = round(available_g - total, 3) if available_g is not None and total is not None else None
    if margin is not None:
        lines.append(f"按手中 {available_g:g} 克计算，" + (f"估算余 {margin:g} 克。" if margin >= 0 else f"还差 {-margin:g} 克。"))
    lines.append("实际装料、换料和试打损耗另计。")
    return {"status":"print_estimate","revision":record["revision"],"part":part,"material":material,
            "copies":copies,"filament_g":total,"duration_each":estimates.get("duration"),"margin_g":margin,
            "report":str(path),"message":"".join(lines)}


def estimate_intent(text, manifest):
    """Recognise a read-back of an earlier slice. Design and mixed operations use the planner."""
    if not text or not re.search(r"(?:上次|上回|之前|已经|已有|刚才|原来).{0,8}切片|切片(?:预检)?(?:报告|估算|结果)",text):
        return None
    if not re.search(r"够打|够不够|够用|耗料|多少克|多久|耗时|多长时间",text):
        return None
    if re.search(r"改成|改为|修改|改一下|换成|加宽|加厚|重新设计|重新生成|同时|另外|为什么|原因",text):
        return None
    labels = re.findall(r"PETG|PLA\+?|ABS|ASA|TPU|PA12",text.upper())
    if len(set(labels)) > 1:
        return None
    available = re.search(r"(?:还剩|剩余|只剩|手上有|还剩下|还有|剩)\s*(\d+(?:\.\d+)?)\s*(克|千克|公斤|kg|g)",text,re.I)
    if available is None and "够" in text:
        weights = list(re.finditer(r"(?<![\d.-])(\d+(?:\.\d+)?)\s*(千克|公斤|克|kg|g)",text,re.I))
        if len(weights) == 1:
            available = weights[0]
    quantities = re.findall(r"([零一二两三四五六七八九十百半\d.]+)\s*[个件只份]",text)
    if len(quantities)>1 or quantities and not re.fullmatch(r"[一二两三四五六七八九十]|[1-9]\d*",quantities[0]):
        return None
    copies = 1
    if quantities:
        qty = quantities[0]
        copies = int(qty) if qty.isdigit() else {"两":2, **dict(zip("一二三四五六七八九十",range(1,11)))}[qty]
    names = [p for p in manifest.get("artifacts", {}).get("parts", {}) if re.search(
        r"(?<![a-z0-9_])" + re.escape(p) + r"(?![a-z0-9_])",text,re.I)]
    if len(names)>1 or re.search(r"多少[钱元]|成本|价格|总时长|一共多久",text):
        return None
    return {"action":"estimate","options":{"copies":copies,"material":labels[0] if labels else None,
            "available_g":float(available[1]) * (1000 if available[2].lower() in ("千克","公斤","kg") else 1) if available else None,
            "part":names[0] if names else None}}


def requested_slice(message):
    if not message or re.search(r"不用切片|不需要切片|先别切片", message):
        return None
    if not re.search(r"切片预检|实际切片|帮我切片|跑(?:一下|一次)?切片|做(?:一次)?切片|切片检查|slice.{0,12}(?:PLA|PETG|ABS)", message, re.I):
        return None
    selected = list(dict.fromkeys(re.findall(r"PETG|PLA\+?|ABS|TPU|ASA|PA12", message.upper())))
    return selected or ["PETG"]


def only_slice(message, part_ids):
    text = message.strip(" \t。!?！？").lower()
    for part in sorted(part_ids, key=len, reverse=True):
        text = re.sub(r"(?<![a-z0-9_])" + re.escape(part) + r"(?:\.stl)?(?![a-z0-9_])", "零件", text)
    return bool(re.fullmatch(r"(?:请|帮我|把|对|用|按|将|给|当前|这个|这件|它|零件|文件|跑|做|一次|一下|实际|petg|pla|abs|\s)*"
                             r"切片(?:预检|检查)?(?:一下|一次)?", text))


def inspect_request(project, record, manifest, request, materials):
    if len(materials) != 1 or materials[0] not in printability.MATERIALS:
        return {"status": "clarify", "message": "请选择当前预检配置支持的一种材料：PLA、PETG 或 ABS。"}
    items = manifest.get("artifacts", {}).get("parts", {})
    selected = [p for p in items if re.search(r"(?<![a-z0-9_])" + re.escape(p) + r"(?![a-z0-9_])", request, re.I)]
    if len(items) != 1 and len(selected) != 1:
        return {"status": "clarify", "message": "要先预检哪个打印件？", "parts": list(items)}
    return inspect_print(project, record, manifest, selected[0] if selected else "auto", materials[0])


def inspect_print(project, record, manifest, part, material):
    from .project import read_json, write_json
    started = monotonic()
    parts = manifest.get("artifacts", {}).get("parts", {})
    if part == "auto" and len(parts) == 1:
        part = next(iter(parts))
    if part not in parts or not parts[part].get("stl"):
        raise ValueError("请选择一个打印件 ID：" + "、".join(parts))
    if material not in printability.MATERIALS:
        raise ValueError("本切片配置可用 " + "、".join(printability.MATERIALS))
    folder = (project / record["delivery"]).resolve()
    rel = parts[part]["stl"]
    stl = (folder / rel).resolve()
    if not stl.is_relative_to(folder) or file_hash(stl) != manifest["hashes"].get(rel):
        raise ValueError("STL 与选定交付版本不一致，请先运行 verify。")
    source_hash = manifest["hashes"][rel]
    key = digest([source_hash, material, file_hash(Path(printability.__file__)), printability.VERSION])
    dst = project / ".zhizao" / "slices" / key
    path = dst / "print-preflight.json"
    receipts = record.setdefault("print_inspections", {})
    previous = receipts.get(key, {})
    reuse = path.is_file() and previous.get("report_sha256") == file_hash(path)
    info = read_json(path) if reuse else printability.preflight_stl(stl, dst, material=material)
    receipts[key] = {"part": part, "revision": record["revision"], "material": material, "source_sha256": source_hash,
                     "report": path.relative_to(project).as_posix(), "report_sha256": file_hash(path)}
    write_json(project / ".zhizao/state.json", record)
    return {"status": "print_inspected", "revision": record["revision"], "part": part, "material": material,
            "report": str(path), "reused": reuse, "elapsed_s": round(monotonic()-started, 3),
            "layers": info["slicing"]["layer_count"], "support_layers": info["slicing"]["support_layers"],
            "estimates": info["slicing"]["estimates"], "assumption": info["material_basis"],
            "support_interpretation": info["support_interpretation"], "pending": info["pending"]}
