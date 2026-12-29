"""Read-only screening of one already bound, current merchant section.

Only complete, explicitly labelled rows contribute. A merchant can expose a
contradiction, never establish a verified interface or supply CAD dimensions.
"""
from collections import Counter, defaultdict
import re

from . import m2_fit as fit, m2_requirements as req, m2_sources_fields as fields
from . import m2_dimension_scope as dimension_scope


_DIMENSIONS = {"尺寸", "产品尺寸", "外形尺寸", "产品外形尺寸", "整体尺寸",
               "product size", "dimensions", "overall dimensions"}
_AXES = {"长":"length", "宽":"width", "高":"height", "l":"length", "w":"width", "h":"height"}
_OUTER_AXES = ("length", "width", "height")
_OUTER_LABEL = re.compile(
    r"(?:(?:产品|整体|外形|总|全)?([长宽高])度?|(?:(?:product|overall) )?(length|width|height))"
    r"(\s*(?:\([^()]+\)|\[[^\[\]]+\]))?")
_RANGES = {"工作电压":"voltage", "供电电压":"voltage", "电源电压":"voltage",
           "输入电压":"input_voltage", **fields._OPERATING}
_YES_NO = {"支持":True, "是":True, "有":True, "不支持":False, "否":False, "无":False,
           **fields._YES_NO}

# The assembly uses the screw's nominal thread diameter and length under
# the head. An overall box, a shaft fit or the threaded portion alone is
# not a measurement of either feature.
_SCREW_FIELDS = {label:key for key,labels in {
    "diameter":("杆径","螺杆直径","螺杆外径","螺钉直径","螺纹直径","螺纹外径","螺纹大径",
                "公称直径","螺纹公称直径","直径","外径","diameter","thread diameter","nominal diameter"),
    "length":("头下长度","头下长","螺钉长度","螺杆长度","杆长","公称长度","长度",
              "length","under-head length","length under head"),
    "head_diameter":(*req._ALIASES["head_diameter"],"螺钉头径","螺钉头部外径","head diameter"),
    "head_height":(*req._ALIASES["head_height"],"螺钉头高","螺钉头高度","head height"),
}.items() for label in labels}
_THREAD = {"螺纹类型","螺纹种类","螺纹形式","螺钉类型","螺丝类型","螺钉种类","牙型","牙型类别","螺纹",
           "thread type","screw type","thread form"}
_TAP = {"自攻","是否自攻","是否自攻螺钉","自攻螺纹","自攻牙","自攻螺钉","自攻螺丝","self_tapping","self-tapping"}
_MIXED = re.compile(r"混装|混合装|多种规格|多规格|多型号|随机发|任选|全系列|各规格|示例|估算|假设|仅供参考|"
                    r"预估|暂定|暂按|以实物为准|宣传|样图|包装尺寸|包装参数|\d\s*(?:mm)?\s*[/、或]\s*(?:st|m)?\d")
_IDENTITY = {"型号","产品型号","规格型号","商品型号","螺钉型号","对应型号","适用型号","货号","款式","sku","model","model number"}


def _screw_context(ctx):
    return bool(ctx.get("finish_head") or any(r["hard"] and (
        r["key"] in ("head_diameter","head_height","self_tapping") or r.get("source")=="本版紧固配合")
        for r in ctx["requirements"]))


def _screw_scope(evidence,ctx):
    """A section may still disclaim its figures or name a different model."""
    from .m2_visible_section import _matches
    heading=evidence["heading"]
    variant=evidence.get("variant",heading)
    if not _matches(heading,[variant]):
        return "参数段标题与当前所选款式不一致。"
    def normal(text):
        return re.sub(r"(?<=\d)\s*[x*]\s*(?=\d)","×",req._clean(text).casefold())
    selected=normal(variant)
    if _MIXED.search(selected):
        return "所选款式含多种规格或示例数据，需核对单一款式的参数。"
    def wrong_stage(text):
        if ctx.get("processing") or ctx.get("finish_head"):
            return bool(re.search(r"成品|(?:加工|车削|定径)后",text))
        return bool(re.search(r"毛坯|(?:加工|车削|定径)前",text))
    if wrong_stage(selected):
        return "所选款式与清单的加工阶段不同，须分开核对毛坯和成品。"
    for quote in evidence["quotes"]:
        label,_,value=re.split(r"([:=])",req._clean(quote),maxsplit=1)
        label,value=label.strip().casefold(),normal(value)
        if label in _IDENTITY or label=="规格" and re.search(r"(?:st|m)?\d+(?:\.\d+)?×\d",value):
            if value not in (normal(heading),selected) and not re.search(
                    r"(?<!\S)"+re.escape(value)+r"(?!\S)",selected):
                return "参数行中的型号与所选款式不能唯一对应，请核对同款尺寸图。"
        if label in ("说明","备注","数据来源","尺寸说明","适用范围","规格","参数范围","参数对象","测量对象"):
            if _MIXED.search(value) or re.search(r"包装|整盒|多款|参考值|不同型号|不同规格",value):
                return "参数段注明了包装、示例或多种规格，需核对同款单件尺寸。"
            if wrong_stage(value):
                return "参数段与清单的加工阶段不同，须分开核对毛坯和成品。"


def _screw_field(label,value,blank):
    """Parse only a complete stock field. Never extract numbers from a model code."""
    stock=re.match(r"^(?:采购毛坯|毛坯|加工前|车削前|定径前|原始|原)(?=.)",label)
    if stock:
        if not blank:
            return None,None
        label=label[stock.end():].strip()
    if label in _THREAD or label in _TAP:
        kind=value.casefold()
        answer=_YES_NO.get(kind) if label in _TAP else None
        if re.fullmatch(r"(?:(?:塑料|塑胶)?自攻(?:牙|螺纹|型|螺钉|螺丝)?|self[ -]tapping(?: screw| thread)?)",kind):
            answer=True
        elif re.fullmatch(r"非自攻(?:型|螺纹|牙|螺钉|螺丝)?|(?:公制)?机牙(?:螺纹|螺钉|螺丝)?|机用螺纹|机螺钉|机螺丝|"
                          r"(?:metric )?machine(?: screw| thread)?|not self-tapping",kind):
            answer=False
        return "self_tapping",dict(value=answer,unit="") if answer is not None else None
    header=re.fullmatch(r"(.+?)\s*(\([^()]+\)|\[[^\[\]]+\])",label)
    key=_SCREW_FIELDS.get(header[1] if header else label)
    if not key:
        return None,None
    if key in ("diameter","head_diameter"):
        value=re.sub(r"^[φΦøØ⌀]\s*","",value)
    _,claim=_read(key+(header[2] if header else ""),value)
    return key,claim


def _box(label, value):
    """Keep source order separate from the part's and the assembly's axes."""
    axes = None
    if label not in _DIMENSIONS:
        match = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", label)
        if match and match[1] not in _DIMENSIONS:
            return None
        terms = re.split(r"\s*[x×*]\s*", match[2] if match else label)
        if len(terms) != 3 or set(terms) not in (set("长宽高"), set("lwh")):
            return None
        axes = [_AXES[x] for x in terms]
    triple = req._BOX.fullmatch(value)
    if not triple:
        return None
    units = {req._SCALE[u.lower()] for u in triple.groups()[1::2] if u}
    if len(units) != 1:
        return None
    scale = units.pop()[1]
    dims = [round(float(x)*scale, 8) for x in triple.groups()[::2]]
    return (dims, axes) if fit._xyz(dims) else None


def _read(label, value):
    """Return the named feature even if a conditional or mixed value is unusable."""
    if label in ("控制方式","控制模式","control mode"):
        # PWM/serial describe the command interface. Neither specifies the
        # controlled quantity. Do not infer it from a travel angle either.
        mode=value.casefold()
        if mode in ("位置控制","位置闭环","位置闭环控制","闭环位置控制",
                    "position","position control","closed-loop position control"):
            return "position_control",dict(value=True,unit="")
        if mode in ("仅调速","仅速度控制","仅转速控制","仅支持调速","仅支持速度控制",
                    "仅支持转速控制","不支持位置控制","无位置控制","speed only",
                    "speed control only","no position control"):
            return "position_control",dict(value=False,unit="")
        if re.search("位置|position",mode):
            return "position_control",None
        return None,None
    # Never let normalize_name silently strip a contradictory unit.
    header = re.fullmatch(r"(.+?)\s*(?:\(([^()]+)\)|\[([^\[\]]+)\])", label)
    if header:
        label, unit = header[1], header[2] or header[3]
        if unit not in req._SCALE:
            return None, None
        if re.fullmatch(req._VALUE, value) or (
                unit == "v" and re.fullmatch(rf"{req._VALUE}\s*[-–—~至到]\s*{req._VALUE}", value)):
            value += unit
        elif not (match := req._NUM.fullmatch(value)) or any(
                u and req._SCALE[u.lower()] != req._SCALE[unit] for u in (match[2], match[4])):
            return req.normalize_name(label), None
    base = label.removesuffix("范围").removesuffix(" range")
    if base==label and label in ("触点类型","触点形式","输出触点类型"):
        if value in ("干接点","干触点","无源干接点","无源触点","有源输出","有源触点"):
            return "dry_contact",dict(value=value not in ("有源输出","有源触点"),unit="")
        # NO/NC describes the position independently of the circuit's voltage.
        if value.casefold() in ("常开","常闭","no","nc","normally open","normally closed"):
            return None,None
        return "dry_contact",None
    key = _RANGES.get(base) or req.normalize_name(label)
    if key in req._CAPS:
        answer = _YES_NO.get(value.casefold())
        return key, (dict(value=answer, unit="") if answer is not None else None)
    if base in _RANGES:
        text = re.sub(r"伏特?", "V", value).replace("至", "~").replace("到", "~")
        name = "Input Voltage" if key == "input_voltage" else "Operating Voltage"
        rating = fields._rating(name + ": " + text)
        if rating and rating["kind"] == "operating_range":
            return key, rating
        if base != label:
            return key, None
    if fit._plain(label) in fit._TRAVEL_LABELS:
        key = "servo_travel"
    if key not in req._NAMES:
        return None, None
    if (req._UNITS.get(key) == "V" and
            (mv := re.fullmatch(rf"({req._VALUE})\s*mV", value)) and float(mv[1]) > 0):
        return key, dict(value=round(float(mv[1]) / 1000, 10), unit="V")
    match = req._NUM.fullmatch(value)
    if not match or not match[2] or match[3] or match[2] == "MA":
        return key, None
    unit, scale = req._SCALE[match[2].lower()]
    number = round(float(match[1])*scale, 10)
    if unit != req._UNITS.get(key, "mm") or number <= 0:
        return key, None
    if key == "servo_travel" and not fit._travel_rating(label, number, unit, label + ":" + value):
        return key, None
    return key, dict(value=number, unit=unit)


def reservation(dims,ctx):
    if ctx.get("sheet_stock"):
        return None
    slot = ctx.get("installation", {}).get("slot", {})
    size = slot.get("size")
    if (not isinstance(dims, (tuple, list)) or not 1 <= len(dims) <= 3 or not fit._xyz(size)
            or not ctx.get("part") or slot.get("part") != ctx["part"]
            or not all(type(x) in (int, float) and 0 < x < float("inf") for x in dims)):
        return None
    # Give known dimensions the largest available axes. A partial box can
    # disprove every axis-aligned orientation but cannot establish one.
    if any(a > b for a, b in zip(sorted(dims, reverse=True), sorted(size, reverse=True))):
        return "oversize"
    return "orientation_check" if len(dims) == 3 else None


def _space_note(quote, dims, axes, ctx):
    labels = [quote] if isinstance(quote, str) else quote
    note = "商家标注" + "、".join(f"「{q}」" for q in labels) + ("。" if axes else "，未标明长宽高的顺序。")
    status=reservation(dims,ctx)
    if not status:
        return note + "需对照尺寸图核实安装方向。"
    size=ctx["installation"]["slot"]["size"]
    reserved = " × ".join(f"{x:g}" for x in size)
    return (note + f"按预留 {reserved} mm 做轴对齐换向比较，" +
            ("至少一种方向未超出预留，仍需核对安装方向和干涉。" if status=="orientation_check" else
             "各方向均超出预留，需核对尺寸图和布局。"))


def _shape(axes, boxes, ctx, facts, published):
    """Compare dimensions of the same item. Never construct a box across sources.

    Named axes must agree individually. An unlabelled triple can contradict a
    named dimension, but cannot assign its values to the item's local axes.
    """
    named = defaultdict(set)
    for key, readings in axes.items():
        named[key].update(round(v["value"], 6) for _, v in readings if v)
    # Only one unambiguous, complete merchant reading can inform screen layout.
    dims = None
    if len(boxes) == 1:
        dims = boxes[0][1]
    elif not boxes:
        keys = [k for k in _OUTER_AXES if len(named[k]) == 1 and all(v for _, v in axes[k])]
        known = [next(iter(named[k])) for k in keys]
        if len(known) == 3 or reservation(known, ctx) == "oversize":
            dims = known
    for fact in facts:
        if fact.get("authoritative") and fact.get("key") in _OUTER_AXES:
            value = fit._number(fact.get("value"), fact.get("unit", ""))
            if value and value[1] == "mm" and value[0] > 0:
                named[fact["key"]].add(round(value[0], 6))
    triples = {tuple(sorted(round(x, 6) for x in s)) for s in
               [*(b[1] for b in boxes), *published] if fit._xyz(s)}
    # Multiplicity matters. Two distinct axes of 12 mm need two such edges.
    lengths = Counter(v for group in named.values() for v in group)
    if (any(len(group) > 1 for group in named.values()) or len(triples) > 1
            or any(lengths - Counter(box) for box in triples)):
        return ["同款外形尺寸记录不一致，需先核对版本与测量范围。"], None, True
    if len(boxes) == 1:
        return [_space_note(*boxes[0], ctx)], dims, False
    if boxes:
        return ["同一款式有多组外形尺寸，需核对各自的测量范围。"], None, False
    if dims:
        quotes = [axes[key][0][0] for key in keys]
        note = _space_note(quotes, dims, keys, ctx)
        if len(dims) < 3:
            note += "仅凭已知边长即可排除轴对齐放置，其余尺寸仍待核查。"
        return [note], dims, False
    return [], None, False


def _contact_rows(rows, evidence, hard):
    """Separate contact position, return mechanism, isolation and cap colour."""
    if not hard.intersection(("normally_open","switch_contact","dry_contact")):
        return
    position,reset=[],[]
    def collect(group, i, quote, value):
        group.append((i,quote,dict(value=value,unit="")))
    colors={k:req.color_name(k[5:]) for k in hard if k.startswith("spec:") and req.color_name(k[5:])}
    for i,quote in enumerate(evidence["quotes"],1):
        label,value=(s.strip().casefold() for s in re.split("[:=]",req._clean(quote),maxsplit=1))
        if label in ("按钮颜色","按键颜色","按钮头颜色","按钮帽颜色","button color","button colour"):
            if color:=req.color_name(value):
                for key,want in colors.items():
                    collect(rows[key],i,quote,color==want)
        if label in ("触点类型","触点形式","触点状态","开关触点","触点位置","contact form","contact type"):
            if value in ("常开","常闭","no","nc","normally open","normally closed"):
                collect(position,i,quote,value in ("常开","no","normally open"))
            elif value in ("常开自复位","常闭自复位","常开自锁","常闭自锁"):
                collect(position,i,quote,value.startswith("常开"))
                collect(reset,i,quote,value.endswith("自复位"))
        if label in ("复位方式","开关复位方式","按钮复位方式","开关动作方式","switch action"):
            if value in ("自复位","瞬时","瞬时型","自锁","保持型","momentary","latching"):
                collect(reset,i,quote,value in ("自复位","瞬时","瞬时型","momentary"))
    rows["normally_open"].extend(position)
    # A lone negative rules out this conjunction. A positive requires both
    # claims, and two incompatible readings of one property remain a conflict.
    states=[{r[2]["value"] for r in group} for group in (position,reset)]
    if any(len(s)>1 for s in states):
        rows["switch_contact"].extend(position+reset)
    elif {False} in states:
        rows["switch_contact"].extend(r for r in position+reset if not r[2]["value"])
    elif all(states):
        rows["switch_contact"].extend({r[0]:r for r in position+reset}.values())


def _section(evidence, ctx, *, facts=(), published=()):
    from . import m2_power_output
    from . import m2_cap_fit
    rows, boxes, outer = defaultdict(list), [], defaultdict(list)
    hard_axes={rule["key"] for rule in ctx["requirements"] if rule.get("hard")}
    screw=_screw_context(ctx)
    if screw and (reason:=_screw_scope(evidence,ctx)):
        return rows,[reason],None,False
    profiles=m2_power_output.collect([re.split("[:=]",req._clean(q),maxsplit=1) for q in evidence["quotes"]],ctx)
    for i, quote in enumerate(evidence["quotes"], 1):
        label, value = (s.strip() for s in re.split("[:=]", req._clean(quote), maxsplit=1))
        label = label.casefold()
        if screw:
            key,claim=_screw_field(label,value,bool(ctx.get("processing") or ctx.get("finish_head")))
            if key:
                rows[key].append((i,quote,claim))
            continue
        if "filament_material" in hard_axes and (prop:=req.filament_field(label,value)):
            key,reading=prop
            rows[key].append((i,quote,dict(kind="property",value=reading,unit="") if reading else None))
            continue
        local=dimension_scope.clauses(label,value)
        if local is not None:
            for key,n,unit in local:
                rows[key].append((i,quote,dict(value=n,unit=unit) if n is not None else None))
                if label in ("板长","板宽","板高") and not hard_axes.issuperset(_OUTER_AXES):
                    # An isolated generic width limit has no explicit measurement
                    # subject. Keep the ambiguity visible without assigning an axis.
                    rows[key.removeprefix("board_")].append((i,quote,None))
            continue
        if box := _box(dimension_scope.whole_label(label), value):
            dims, axes = box
            boxes.append((quote, dims, axes))
            for key, n in zip(axes or (), dims):
                claim = dict(value=n, unit="mm")
                rows[key].append((i, quote, claim))
                outer[key].append((quote, claim))
            continue
        if i-1 in profiles:
            for k,rating in profiles[i-1].items():
                rows[k].append((i,quote,rating))
            continue
        if label in ("额定电压","额定电压(v)","rated voltage","rated voltage (v)") and m2_cap_fit.applies(ctx):
            label="耐压(v)" if label.endswith("(v)") else "耐压"
        if axis := _OUTER_LABEL.fullmatch(label):
            key = _AXES[axis[1]] if axis[1] else axis[2]
            _, claim = _read(key + (axis[3] or ""), value)
            outer[key].append((quote, claim))
        else:
            key, claim = _read(label, value)
        if key:
            rows[key].append((i, quote, claim))
    if screw:
        return rows, [], None, False
    _contact_rows(rows,evidence,hard_axes)
    if any(rule.get("magnetic_action") for rule in ctx["requirements"]):
        from . import m2_magnetic_contact
        rows["normally_open"]=m2_magnetic_contact.rows(evidence)
        # A contact-form row describing motion says nothing about isolation.
        action_lines={i for i,_,_ in rows["normally_open"]}
        rows["dry_contact"]=[row for row in rows["dry_contact"] if row[2] is not None or row[0] not in action_lines]
    if "terminal_voltage" in hard_axes:
        from . import m2_control_fit
        rows["terminal_voltage"].extend(m2_control_fit.input_rows(evidence,ctx))
    if any(r["key"].startswith("spec:可夹持") for r in ctx["requirements"]):
        from . import m2_panel_fit
        for key,row in m2_panel_fit.grip_rows(evidence,ctx):
            rows[key].append(row)
    if stock:=ctx.get("sheet_stock"):
        from . import m2_sheet_fit
        disputed=m2_sheet_fit.claims(evidence,stock,rows,facts=facts,published=published)
        return rows, [], None, disputed
    if len(boxes)==1 and not boxes[0][2]:
        quote,dims,_=boxes[0]
        for key,claim in dimension_scope.excluded_axes(quote,dims,ctx["requirements"]):
            if not rows.get(key):
                rows[key].append((evidence["quotes"].index(quote)+1,quote,claim))
    return rows, *_shape(outer, boxes, ctx, facts, published)


def _claims(evidence, ctx):
    return _section(evidence, ctx)[:3]


def _intervals(rules):
    # Follow fit._assess for a specified closed operating interval. A lone
    # inequality is not a rail and cannot be compared to either endpoint.
    for key in ("voltage", "input_voltage"):
        pair = [r for r in rules if r["key"] == key and r["op"] in (">=", "<=")]
        if len(pair) == 2 and {r["op"] for r in pair} == {">=", "<="}:
            bounds = {r["op"]: r["value"] for r in pair}
            if bounds[">="] <= bounds["<="]:
                yield key


def _check(rule, rows, heading):
    empty = fit._check(rule, [])
    if rule.get("magnetic_action"):
        from . import m2_magnetic_contact
        return m2_magnetic_contact.check(rule,rows,heading)
    if not rows:
        return dict(empty, quotes=[])
    quotes = [q for _, q, _ in rows]
    source = f"商家参数 · {heading} · 第" + "、".join(str(i) for i, _, _ in rows) + "行"
    claim = rows[0][2]
    if claim is None or any(c != claim for _, _, c in rows):
        known = [c for _, _, c in rows if c is not None]
        if known and any(c != known[0] for c in known):
            empty["comparison"] = "conflict"
        if rule["key"]=="position_control":
            return dict(empty,source=source,quotes=quotes,evidence="所选款式的控制方式不明确或标注冲突，需核对")
        return dict(empty, source=source, quotes=quotes, evidence="数值、单位或工况不唯一，暂不判定")
    fact = dict(claim, key=rule["key"], source=source, authoritative=False)
    check = fit._check(rule, [fact])
    if not check["source"]:
        check.update(source=source, evidence="商家标注与要求的口径不同，暂不判定")
    elif rule.get("required_interval") and fact.get("kind") == "operating_range" and check["status"] == "fail":
        check["evidence"] += f"，未覆盖所需区间的端点 {rule['value']:g} V"
    if claim.get("at_v") is not None:
        port=f"{claim['at_port']} 口 " if claim.get("at_port") else ""
        check["evidence"]=port+f"{claim['at_v']:g} V 档为 "+check["evidence"]
    return dict(check, quotes=quotes)


def _nominal_rotation(evidence):
    """A generic angular label is neither a controlled travel rating nor a control mode."""
    if re.search(r"连续旋转|连续转动|无限旋转|转速控制|多圈|continuous|360\s*(?:°|度)",
                 " ".join([evidence.get("variant", ""), *evidence["quotes"]]), re.I):
        return
    seen = None
    for i, quote in enumerate(evidence["quotes"], 1):
        label, value = (fit._plain(s) for s in re.split("[:=]", req._clean(quote), maxsplit=1))
        label = re.fullmatch(r"(空载|无载|无负载|no-?load)?(转动角度|旋转角度|转角|摆动角度|摆角|操作角度|工作角度|"
                             r"标称转角|标称角度|rotationangle|operatingangle|angulartravel)", label)
        if not label:
            continue
        reading = re.fullmatch(r"(\d{1,3}(?:\.\d{1,4})?)(?:°|度|deg(?:rees?)?)(?:\((空载|无载|无负载|no-?load)\))?", value)
        if not reading or not 0 < (angle := float(reading[1])) < 360:
            return
        unloaded = bool(label[1] or reading[2])
        load = "no_load" if unloaded else "unspecified"
        if seen and (angle != seen["degrees"] or load != seen["load"]):
            return
        condition = "空载" if unloaded else "负载工况未说明"
        seen = dict(degrees=angle, load=load, basis="merchant", quote=quote,
                    source=f"商家参数 · {evidence['heading']} · 第{i}行",
                    description=f"商家标称转角 {angle:g}°（{condition}）")
    return seen


def _current_warning(evidence,ctx):
    """Keep conditional ratings visible without interpolating a new current."""
    if not (budget:=req.current_budget(ctx)):
        return
    voltage,_,peak=budget
    for quote in evidence["quotes"]:
        label,value=(s.strip() for s in re.split("[:=]",req._clean(quote),maxsplit=1))
        if req.normalize_name(label) not in ("stall_current","starting_current","inrush_current","peak_current"):
            continue
        if re.search(r"\d\s*(?:mA|A|毫安|安培)",value,re.I):
            return (f"本版按 {voltage:g} V、峰值 {peak:g} A 估算。商家标注「{quote}」。"
                    f"请核对同款在 {voltage:g} V 下的启动和堵转电流，不能用其他工况代替。")


def design_reviews(evidence,ctx):
    """Keep design implications separate from the verdict on a hard SKU requirement."""
    from . import m2_cap_fit, m2_control_fit, m2_panel_fit, m2_plug_fit
    if result:=m2_plug_fit.review(evidence,ctx):
        return [result]
    if not ctx.get("installation"):
        return []
    return [dict(area=area,**result) for area,module in
            (("body",m2_cap_fit),("panel",m2_panel_fit),("control",m2_control_fit))
            if (result:=module.review(evidence,ctx))]


_SUPPLY_INPUT = re.compile(
    r"(?:输入电压|供电电压|电源电压|电源输入电压|供电输入电压|外部供电电压|外部输入电压|"
    r"电源输入|输入供电|供电|inputvoltage|supplyvoltage|powersupplyvoltage)(?:范围|range)?")


def _supply_screen(evidence, rules, checks):
    """An unnamed supply interval can guide layout, never prove a specific pin.

    The actual terminal or operating voltage check remains unknown. Do not
    project an MCU working voltage, output rating, discrete options, title or
    neighbouring SKU onto the external input.
    """
    from . import m2_control_fit as control
    # A regulator can make the chip's working voltage different from the
    # supply rail. When a wired external input exists, compare only that rail.
    wired = any(r["key"] == "terminal_voltage" for r in rules)
    targets = [rule for rule, check in zip(rules, checks)
               if rule.get("basis") == "design" and rule.get("op") == "=" and rule.get("unit") == "V"
               and (rule["key"] == "terminal_voltage" or
                    not wired and rule["key"] == "voltage" and rule.get("source") in ("电路设计", "本版直连供电"))
               and check["status"] == "unknown" and not check.get("comparison") and not check.get("quotes")]
    if len(targets) != 1:
        return
    target = targets[0]
    spans = {}
    for i, (label, value) in enumerate(control._rows(evidence)):
        if not _SUPPLY_INPUT.fullmatch(label):
            continue
        bounds = control._input_range(value)
        if not bounds:
            return
        spans[bounds] = evidence["quotes"][i]
    if len(spans) != 1:
        return
    (lo, hi), quote = next(iter(spans.items()))
    if lo <= target["value"] <= hi:
        return dict(basis="merchant", key=target["key"], min_v=lo, max_v=hi,
                    rail_v=target["value"], quote=quote)


def assess(evidence, ctx, *, facts=(), published=(), observation=None):
    """After identity and freshness validation, compare only this variant's public rows."""
    rows, notes, dims, conflict = _section(evidence, ctx, facts=facts, published=published)
    if observation is not None:
        # Preserve an unordered envelope as a screening aid only. It never
        # enters fit._sizes, the CAD parameters or the fact list.
        if not conflict and fit._xyz(dims):
            observation["envelope_mm"] = sorted(dims)
        observation["electrical"] = any(k.endswith(("_voltage", "_current")) or
                                        k in ("voltage", "current", "power") for k in rows)
    from . import m2_power_output
    if pairing:=m2_power_output.reference(ctx):
        compatible=m2_power_output.direct(ctx,[c for _,_,c in rows.get("output_current",[])])
        notes.append(pairing+("当前款尚不能确认直接配套。" if compatible is False else "仍需核实实物接口。"))
    rules = [r for r in ctx["requirements"] if r["hard"] and r["kind"] != "context"]
    paired = set(_intervals(rules))
    checks = [_check(dict(r, required_interval=True) if r["key"] in paired and r["op"] in (">=", "<=") else r,
                     rows.get(r["key"]), evidence["heading"]) for r in rules]
    if observation is not None and not conflict and (screen := _supply_screen(evidence, rules, checks)):
        observation["supply_screen"] = screen
    if (not _screw_context(ctx) and not ctx.get("sheet_stock") and
            (nominal := _nominal_rotation(evidence))):
        if observation is not None:
            observation["nominal_rotation"] = nominal
        for check in checks:
            if (check["key"] in ("servo_travel", "position_control", "angle") and
                    check["status"] == "unknown" and not check["source"]):
                check.update(source=nominal["source"], quotes=[nominal["quote"]],
                             evidence=nominal["description"] + "，不能据此确认可控行程或位置控制。")
    if _screw_context(ctx):
        if finish:=ctx.get("finish_head"):
            notes.append(f"这里只核对采购毛坯。加工后头径要求 {finish['min_mm']:g}～{finish['max_mm']:g} mm，"
                         "仍须逐件实测并复核承面。")
        elif ctx.get("processing"):
            notes.append("这里只核对采购毛坯。成品要求须在加工后另行实测。")
        for rule,check in zip(rules,checks):
            if check["status"]!="fail":
                continue
            if rule["key"]=="self_tapping":
                check["evidence"]="商家标注「"+check["quotes"][0]+"」，与自攻要求不符"
                continue
            actual=rows[rule["key"]][0][2]["value"]
            delta=actual-rule["value"]
            note=(f"偏{'大' if delta>0 else '小'} {abs(delta):g} mm" if delta else "等于严格限值")
            check["evidence"]=f"商家标注 {actual:g} mm，{note}"
    failed = [c for c in checks if c["status"] == "fail"]
    gaps = [c["label"] for c in checks if c["status"] == "unknown"]
    if not rules:
        gaps.append("可核对的硬性规格")
    if ctx.get("travel_pending"):
        gaps.append(fit._TRAVEL_GAP)
    if failed:
        shown=failed[:5] if _screw_context(ctx) else failed[:2]
        summary = "商家标注与要求冲突，" + "、".join(c["label"] + "（" + c["evidence"] + "）" for c in shown)
    elif conflict:
        summary = "同款外形尺寸不一致，需先核对版本与测量范围。"
    elif supported := [c["label"] for c in checks if "仅有商家声明" in c["evidence"]]:
        summary = "商家标注与" + fit._short(supported) + "未见冲突，仍需同款厂家资料或实测。"
    elif rules:
        summary = "仍需同款厂家资料或实测核对" + fit._short(gaps) + "。"
    else:
        summary = "已读到所选款式的参数，缺少可核对的硬性规格。"
    result=dict(status="mismatch" if failed else "blocked", summary=summary,
                checks=checks, gaps=list(dict.fromkeys(gaps)), notes=notes)
    if stock:=ctx.get("sheet_stock"):
        from . import m2_sheet_fit
        sheet=result["sheet_check"]=m2_sheet_fit.review(evidence,stock,conflict=conflict)
        result["notes"].append(sheet["summary"])
        if sheet["status"]=="mismatch" and failed:
            result["summary"]=sheet["summary"]
            for check in failed:
                if check["key"]==stock["rule_key"]:
                    check["evidence"]=sheet["summary"]
    if conflict:
        result["reservation_check"]="source_conflict"
    elif placement:=reservation(dims,ctx):
        result["reservation_check"]=placement
    if warning:=_current_warning(evidence,ctx):
        result["power_check"]=warning
    if not conflict and (reviews:=design_reviews(evidence,ctx)):
        result["design_reviews"]=reviews
    return result
