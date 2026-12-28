"""Nominal rectangular stock and post-cut pieces occupy different spaces.

Only one explicit minimum sheet size and a simple list of rectangular cuts
are supported. Layouts below are constructive lower bounds at zero kerf.
"""
from decimal import Decimal
import math
import re

from . import m2_requirements as req


_N = r"[0-9]{1,5}(?:\.[0-9]{1,5})?"
_UNIT = r"(?:mm|cm|毫米|厘米)"
_PAIR = rf"({_N})({_UNIT})?[×*x]({_N})({_UNIT})"
_SHEET = re.compile(rf"(?:原料片材|原片|整张片材|片材|板材|原板)(?:尺寸|长宽)?(?:至少|不小于|最小|>=|≥){_PAIR}", re.I)
_COUNT = r"([1-9][0-9]{0,2}|[一二两三四五六七八九十])(?:片|张|块)"
_CUT = re.compile(rf"(?:另)?裁(?:切|剪)?(?:出|成|为|下|取|至|后)?(?:{_COUNT})?{_PAIR}(?:[×*x]?{_COUNT})?", re.I)
_BOX = re.compile(rf"({_N})({_UNIT})?[×*x]({_N})({_UNIT})?[×*x]({_N})({_UNIT})", re.I)
_SCALAR = re.compile(rf"({_N})({_UNIT})", re.I)
_SIZES = {"尺寸", "产品尺寸", "单片尺寸", "片材尺寸", "原片尺寸", "整张尺寸", "板材尺寸", "尺寸(长×宽)", "长×宽",
          "尺寸(长×宽×厚)", "产品尺寸(长×宽×厚)", "长×宽×厚", "长宽厚", "产品外形尺寸", "外形尺寸"}
_SINGLE = {s: k for k, labels in {
    "length": ("长度", "长", "片长", "片材长度", "单片长度", "产品长度"),
    "width": ("宽度", "宽", "片宽", "片材宽度", "单片宽度", "产品宽度"),
    "thickness": ("厚度", "厚", "片厚", "片材厚度", "单片厚度", "产品厚度")}.items() for s in labels}


def _text(value):
    return re.sub(r"\s+", "", req._clean(value)).lower()


def _mm(values):
    return tuple(round(float(x)*(10 if (u or values[-1]) in ("cm", "厘米") else 1), 6)
                 for x, u in zip(values[::2], values[1::2]))


def _pair(values):
    return sorted(values, reverse=True)


def _cut_list(text):
    matches = list(_CUT.finditer(text))
    if (not 1 <= len(matches) <= 12 or text.count("裁") != len(matches)
            or re.search(r"不裁|免裁|可选|任选|假如|示例|或裁|备选|拼接成|叠加成|(?:另)?裁[^。，,;；]*[±~]", text)):
        return []
    # Do not report a yield for just the first rectangle of a compound or
    # incompletely parsed cut instruction (e.g. "A 和 B 各两片").
    tail = _CUT.sub("", text)
    if re.search(_PAIR, tail, re.I) or re.search(r"(?:共|各|另需|合计)?"+_COUNT, tail):
        return []
    pieces = []
    for m in matches:
        if m[1] and m[6] or re.match(r"[×*x0-9./±~]|至\d", text[m.end():]):
            return []
        word = m[1] or m[6] or "1"
        count = int(word) if word.isdigit() else "零一二三四五六七八九十".index(word.replace("两", "二"))
        size = _mm(m.groups()[1:5])
        if not all(.01 <= x <= 100000 for x in size):
            return []
        pieces.append(dict(size_mm=list(size), count=count, additional=m[0].startswith("另")))
    return pieces


def _cuts(item):
    text = _text(item.get("detail", ""))
    fields = "。".join(_text(s["value"]) for s in item.get("specs", [])
                      if s.get("basis") in ("design", "user") and "裁" in s.get("value", ""))
    if fields:
        declared = _cut_list(fields)
        if "裁" in text and declared != _cut_list(text):
            return []
        return declared
    return _cut_list(text)


def prepare(item, ctx):
    """Bind to the actual hard requirement label, never a number in a search title."""
    minimum = [(r, m) for r in ctx["requirements"] if r.get("hard") and r.get("kind") == "capability"
               and (m := _SHEET.fullmatch(_text(r["label"])))]
    if len(minimum) != 1:
        return None
    rule, match = minimum[0]
    size = _pair(_mm(match.groups()))
    if min(size) <= 0:
        return None
    th = {r["value"] for r in ctx["requirements"] if r["hard"] and r["key"] == "thickness"
          and r["op"] == "=" and r["unit"] == "mm"}
    thickness = next(iter(th)) if len(th) == 1 else None
    cuts = _cuts(item)
    part = ctx.get("part")
    result = dict(min_size_mm=size, thickness_mm=thickness, rule_key=rule["key"],
                  rule_label=rule["label"], cuts=cuts, design_status="unknown")
    if not part:
        if cuts:
            result["design_status"] = "declared"
        return result
    info = ctx.get("installation") or {}
    local = info.get("measurements", {}).get("parts", {}).get(part, {}).get("local_size")
    if (not cuts or not thickness or not isinstance(local, (tuple, list)) or len(local) != 3
            or any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0 for x in local)):
        return result
    result["local_size_mm"] = list(local)
    # An additional piece can coincidentally have exactly the new STEP size.
    # It cannot replace the primary piece on this line.
    main = [c for c in cuts if not c["additional"]]
    if len(main) != 1:
        return result
    if any(abs(x-y) > .001 for x, y in zip(sorted(local), sorted([*main[0]["size_mm"], thickness]))):
        result["design_status"] = "design_conflict"
    else:
        main[0]["part"] = part
        result["design_status"] = "matched"
    return result


def _layout(sheet, cuts):
    """Try two stock orientations and disjoint horizontal bands per cut type."""
    if not cuts:
        return 0, []
    a, b = map(lambda n: Decimal(str(n)), sheet)
    dims = [(Decimal(str(x)), Decimal(str(y)), c["count"]) for c in cuts for x, y in [c["size_mm"]]]
    limit = min(int(a*b/sum(x*y*n for x, y, n in dims)), 100000)
    best, schedule = 0, []
    for width, height in ((a, b), (b, a)):
        def bands(count):
            used = Decimal(0)
            result = []
            for x, y, n in dims:
                options = []
                for w, h in ((x, y), (y, x)):
                    across = int(width//w)
                    if across:
                        rows = (n*count+across-1)//across
                        options.append((rows*h, w, h, rows, across))
                if not options:
                    return []
                total, w, h, rows, across = min(options)
                if used+total > height:
                    return []
                result.append(dict(width_mm=float(w), height_mm=float(h), columns=min(n*count, across),
                                   rows=rows, count=n*count, start_mm=float(used), sheet_width_mm=float(width)))
                used += total
            return result
        lo, hi = best, limit
        while lo < hi:
            mid = (lo+hi+1)//2
            if plan := bands(mid):
                lo, schedule = mid, plan
            else:
                hi = mid-1
        best = lo
    return best, schedule


def _read(evidence):
    """Only named, single-sheet rows in the current bound parameter section."""
    named = {k: set() for k in ("length", "width", "thickness")}
    sizes, triples, quotes = set(), set(), []
    disputed = False
    for index, quote in enumerate(evidence["quotes"], 1):
        parts = re.split("[:=]", _text(quote), maxsplit=1)
        if len(parts) != 2:
            continue
        label, text = parts
        if label not in _SIZES and label not in _SINGLE:
            continue
        quotes.append((index, quote))
        if label in _SINGLE and (m := _SCALAR.fullmatch(text)):
            named[_SINGLE[label]].add(_mm(m.groups())[0])
        elif label in _SIZES and (m := re.fullmatch(_PAIR, text)):
            sizes.add(tuple(_pair(_mm(m.groups()))))
        elif label in _SIZES and (m := _BOX.fullmatch(text)):
            box = _mm(m.groups())
            if "厚" in label:
                sizes.add(tuple(_pair(box[:2])))
                named["thickness"].add(box[2])
            else:
                triples.add(tuple(sorted(box)))
        else:
            disputed = True
    if any(len(v) > 1 for v in named.values()) or len(triples) > 1:
        disputed = True
    x, y, thickness = [next(iter(vals), None) for vals in named.values()]
    if x and y:
        sizes.add(tuple(_pair((x, y))))
    if triples and thickness:
        triple = list(next(iter(triples)))
        if thickness not in triple:
            disputed = True
        else:
            triple.remove(thickness)
            sizes.add(tuple(_pair(triple)))
    if len(sizes) > 1:
        disputed = True
    size = next(iter(sizes), None)
    if size and (any(z is not None and z not in size for z in (x, y))
                 or triples and not thickness and any(z not in next(iter(triples)) for z in size)):
        disputed = True
    if disputed or size and min(size) <= 0 or thickness is not None and thickness <= 0:
        return None, None, quotes, True
    return list(size) if size else None, thickness, quotes, False


def _conflict(size, thickness, facts, published):
    """A source mismatch needs a scope check, never a silent stock verdict."""
    from . import m2_fit
    if size and thickness and any(m2_fit._xyz(p) and sorted(p) != sorted([*size, thickness]) for p in published):
        return True
    for f in facts:
        if not f.get("authoritative") or f.get("key") not in ("length", "width", "thickness"):
            continue
        value = m2_fit._number(f.get("value"), f.get("unit", ""))
        if not value or value[1] != "mm":
            continue
        allowed = [thickness] if f["key"] == "thickness" and thickness else size if f["key"] != "thickness" else None
        if allowed and not any(math.isclose(value[0], x, abs_tol=1e-7) for x in allowed):
            return True
    return False


def claims(evidence, stock, rows, *, facts=(), published=()):
    size, thickness, quotes, disputed = _read(evidence)
    if disputed or _conflict(size, thickness, facts, published):
        rows.pop("thickness", None)
        return True
    if not quotes:
        return False
    if size:
        enough = all(a >= b for a, b in zip(size, stock["min_size_mm"]))
        rows[stock["rule_key"]] = [(i, q, dict(value=enough, unit="")) for i, q in quotes]
    if thickness and not rows.get("thickness"):
        rows["thickness"] = [(i, q, dict(value=thickness, unit="mm")) for i, q in quotes
                             if "厚" in re.split("[:=]", _text(q), maxsplit=1)[0]]
    return False


def review(evidence, stock, *, conflict=False):
    size, thickness, _, disputed = _read(evidence)
    want = stock["min_size_mm"]
    required = stock["thickness_mm"]
    row = dict(size_mm=size, min_size_mm=want, thickness_mm=thickness, required_thickness_mm=required,
               cuts=stock["cuts"], sets_per_sheet=None, status="unknown", design_status=stock["design_status"])
    if disputed or conflict:
        reason = "单片尺寸或厚度记录冲突，须核对同一款式的原片参数。"
    elif size and any(a < b for a, b in zip(size, want)):
        row["status"] = "mismatch"
        reason = f"单片 {size[0]:g}×{size[1]:g} mm，小于清单最低规格 {want[0]:g}×{want[1]:g} mm。"
    elif thickness and required and abs(thickness-required) > 1e-9:
        row["status"] = "mismatch"
        reason = f"单片厚度 {thickness:g} mm，与要求的 {required:g} mm 不符。"
    elif stock["design_status"] == "design_conflict":
        row["status"] = "design_conflict"
        reason = "清单裁后尺寸与本版 STEP 零件不一致，先核对裁切图与板底。"
    elif not size or not thickness or not required:
        reason = "须核对同一款式的单片长宽和厚度，包装尺寸或未标轴序的三边不能代替。"
    elif stock["design_status"] not in ("matched", "declared"):
        reason = "缺少可核对的逐片裁切数量、尺寸或本版成品读回。"
    else:
        count, plan = _layout(size, stock["cuts"])
        if count:
            row.update(status="nominal_fit", sets_per_sheet=count, bands=plan)
            reason = (f"按标称单片 {size[0]:g}×{size[1]:g}×{thickness:g} mm，每张可排至少 {count} 套所列裁片。"
                      "仅按零切缝、允许转向排样，未计修边、试粘与备件。实物及包装另核。")
        else:
            reason = "按分行排样未找到一整套裁片的位置，需复核其他排法与张数。"
    return dict(row, reason=reason, summary=reason)


def reference(stock):
    x, y = stock["min_size_mm"]
    return [f"原片长宽至少 {x:g} × {y:g} mm。按单片核对，裁后尺寸不用于筛掉较大原片。"]
