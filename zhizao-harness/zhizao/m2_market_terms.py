"""Marketplace discovery terms derived from an already screened material need.

The full engineering rules belong to the review context. Do not turn every
limit into a phrase a seller would have to put in the product title.
"""
from __future__ import annotations

import re

from . import m2_discovery

_PREFIX = r"不超过|不得超过|小于|大于|至多|至少|不低于|不高于|最多|最低|上限|下限|[<>≤≥]"
_SUFFIX = r"以内|以[上下]"
_BOUND = re.compile(
    rf"{_PREFIX}|{_SUFFIX}|\d(?:\.\d+)?(?:mm|cm|[mμ]?[vaw])?\s*(?:至|到)\s*\d", re.I)
_SCREEN = re.compile(
    r"控制信号|(?:PWM|逻辑)信号|信号兼容|(?:峰值|空载|堵转|启动|起动|浪涌)电流|"
    r"(?:含|包括).*(?:端子|外形|插头|安装耳)|外包|包络|预留|安装空间|系统电源输入",re.I)
_UNIT = re.compile(r"(?<=\d)\s+(?=(?:[mμ]?[VAFW]|mm|cm|AWG|g|kg|Hz|rpm)(?![A-Za-z]))",re.I)
_TOKEN = re.compile(r"\d+(?:\.\d+)?(?:[mμ]?[VAFW]|mm|cm|AWG|g|kg|Hz|rpm)",re.I)
# Keep short, natural-language searches intact. Never slice a token, unit,
# thread designation or locked identity at this soft target.
_TARGET = 24

# Product codes are open-ended. Match their structure, not a list of catalog
# numbers. Standards, thread designations, units and connector families are
# allowed even when they happen to contain digits.
_CODE = re.compile(r"(?<![a-z0-9])(?:[a-z]+(?:[-_][a-z]+)*[-_]?\d+[a-z0-9]*(?:[-_][a-z0-9]+)*|"
                   r"#\s*\d+)(?![a-z0-9])",re.I)
_STANDARD = re.compile(r"(?:(?:USB|IEEE|IEC|ISO|DIN|GB|AWG|IP|RJ|CAT|RS|PWM|GPIO|AC|DC|M|ST|PH|"
                       r"BT|NEMA|JST|XT|XH|VH|CAN|SUS|ABS|PA|PC|PETG)[-_]?\d+(?:[vaw]|mm|cm|x\d+)?|"
                       r"[AB][0-9]|I2C|3V3|V\d+V)",re.I)
_NUMBER = re.compile(r"(?<![a-z0-9.×])\d{3,}(?![a-z0-9.×]|\s*(?:mm|cm|kg|g|m[A-Za-z]?|k?Hz|rpm|AWG|"
                     r"[AVWFΩ]|°|毫米|厘米|克|米|伏|安|瓦|毫秒|赫兹|转))",re.I)
_LATIN_WORD = re.compile(r"(?<![a-z0-9])(?:[A-Za-z][A-Za-z_-]{2,}|Pi)(?![a-z0-9])",re.I)
_TECHNICAL_WORDS = frozenset(("usb","usb-a","usb-b","usb-c","type-a","type-b","type-c","micro","micro-b",
                             "micro-usb","mini","mini-b","mini-usb","mosfet","mcu","dc","petg",
                             "pla","pwm","micropython","python","linux","android","bluetooth",
                             "ethernet","wifi","wi-fi","zigbee","step","stl","servo","motor"))
_CATEGORY_RATING = re.compile(r"(?<![a-z0-9.])\d+(?:\.\d+)?\s*(?:m?[VAW]|mAh|Ah|Hz|rpm)(?![a-z])",re.I)
_ENVELOPE = re.compile(r"\d\s*(?:×|[x*]\s*\d|±)",re.I)


def model_tokens(text):
    """Identify likely model tokens even for suppliers not yet in the library."""
    for match in _CODE.finditer(text):
        word=match[0]
        if not _STANDARD.fullmatch(word):
            yield word
    for match in _NUMBER.finditer(text):
        yield match[0]
    # A model family may have no digits at all. In a Chinese component label
    # distinguish a proper name from an interface acronym or protocol.
    if re.search(r"[\u4e00-\u9fff]",text) or _LATIN_WORD.fullmatch(text):
        for match in _LATIN_WORD.finditer(text):
            word=match[0]
            if re.match(r"[A-Z][a-z]{2,}",word) and word.lower() not in _TECHNICAL_WORDS:
                yield word


def safe_category(category,models=()):
    """Recover a generic category for legacy bills without using seller prose."""
    from .m2_purchase import identity_terms
    from .m2_sources import SITES
    original=text=m2_discovery.keywords(category)
    for pattern in identity_terms({*(name for name,_ in SITES.values()),*models}):
        text=pattern.sub(" ",text)
    text=_CODE.sub(lambda m:m[0] if _STANDARD.fullmatch(m[0]) else " ",text)
    text=_NUMBER.sub(" ",text)
    text=_CATEGORY_RATING.sub(" ",text)
    # A foreign title embedded in a localized category often stays behind
    # after stripping the code. Keep technical acronyms (MCU, MOSFET, etc.).
    if re.search(r"[\u4e00-\u9fff]",text):
        text=_LATIN_WORD.sub(lambda m:m[0] if m[0].isupper() or m[0].lower() in _TECHNICAL_WORDS
                            else " ",text)
    text=re.sub(r"\(\s*\)|#"," ",text)
    text=" ".join(text.split()).strip(" -_")
    if (not text or not re.search(r"[A-Za-z\u4e00-\u9fff]",text) or text=="待补充通用品类"
            or text!=original and re.fullmatch(r"[a-zA-Z]{2,}",text) and not text.isupper()):
        raise ValueError("请提供用途明确的通用品类，型号请单独填写。")
    return m2_discovery.keywords(text)


# Marketplace vocabulary, never a list of suppliers, model numbers or projects.
# The second term is an alternate way to find the same class, not a substitute
# for checking the task's original interfaces after opening a listing.
_CATEGORIES = (
    (r"(?:微型|小型)?弹簧(?:复位|回位|回弹)?(?:式)?(?:直线)?电磁(?:铁|推杆|推拉杆)", "弹簧电磁推杆", "弹簧复位 推拉式电磁铁"),
    (r"(?:微型|小型)?(?:直线)?电磁(?:铁|推杆|推拉杆)", "电磁推杆", "推拉式电磁铁"),
    (r"(?:微控制器|单片机|MCU)?(?:开发板|核心板|主控开发板|主控板)|(?:微控制器|单片机|MCU)(?:裸板|板)", "单片机 开发板", "微控制器开发板"),
    (r"(?:微型|小型)?(?:位置|位置控制|角度|角度控制)?舵机", "舵机", "角度 舵机"),
    (r"(?:常开)?(?:瞬时|自复位|点动)(?:按钮|按键)(?:开关)?", "自复位 按钮", "点动 开关"),
)

# A stock designation determines the part to order (an M3 screw, for example).
# Machine-specific dimensions and implementation preferences stay in review.
_STOCK=re.compile(r"螺丝|螺钉|螺栓|螺母|垫圈|轴承|联轴器|胶管|软管|插头|插座|接头|连接器|导线|电线|线材|耗材|"
                  r"电阻|电容|热缩管|热缩套管|端子|线缆|数据线|电源线|供电线|引线|排针|铜柱|轴销|销轴|圆柱销")

# A pin assignment, runtime or logic level may constrain the current wiring
# without being a useful product filter. Keep recognisable category names
# such as PWM调速器, GPIO扩展板 and USB-C数据线 intact.
_PROGRAMMABLE=re.compile(r"(?:单片机|微控制器|MCU)?(?:开发板|核心板|主控板|控制板)|单片机|微控制器|(?<![a-z])MCU(?![a-z])",re.I)
_IMPLEMENTATION=re.compile(
    r"(?<![a-z0-9])(?:GPIO|GP|PIN)\s*[-_]?\s*\d{1,3}(?![a-z0-9])|"
    r"(?<![a-z0-9])(?:MicroPython|CircuitPython|VSYS|VCC|VDD)(?![a-z0-9])|"
    r"(?<![a-z0-9])PWM(?=$|\s*(?:引脚|输出|输入|信号|通道|控制信号)|\s+(?:\d|GPIO|开发板|主控板))|"
    r"(?:逻辑|信号|控制)电(?:平|压)(?!\s*(?:转换|检测|测试|适配))(?:\s*\d+(?:\.\d+)?\s*m?V)?|"
    r"(?:程序|固件|编程)(?:语言|框架|引脚)|内部上拉",re.I)


def _board_name(category):
    marker=_PROGRAMMABLE.search(category)
    # "带排针的开发板" is a board. "开发板数据线" is a cable.
    return marker if marker and not _STOCK.search(category,marker.end()) else None


def _programmed(category,ctx):
    """Also recognise a generic module from the engineering context."""
    return bool(_board_name(category) or any(
        r.get("key") in ("micropython","button_input","servo_signal","terminal_voltage")
        for r in (ctx or {}).get("requirements",[])))


def _in_text(term,text):
    # No substring pins or ratings (GPIO1 in GPIO15, 5V in 15V).
    return re.search(r"(?<![a-z0-9.])"+re.escape(term)+r"(?![a-z0-9.])",text,re.I)


def unrequested_implementation(query,request):
    """Raw marketplace calls have no structured sources to justify a pin or runtime."""
    affirmative=[s for s in re.split("[，,。；;\n]",request)
                 if not re.search(r"不(?:用|要|必|限|指定|需要)|别用|去掉|排除|例如|比如|参考|假设|随便",s)]
    return any(not any(_in_text(match[0],s) for s in affirmative)
               for match in _IMPLEMENTATION.finditer(query))


def _implementation_free(category,common,approved,user,ctx):
    """Derive only from approved text, never send unvetted user text to a shop."""
    if approved==category or approved in common:
        return approved
    stem=next((s for s in (category,*common) if approved.startswith(s+" ")),None)
    tail=approved[len(stem):].strip() if stem else approved
    if not _IMPLEMENTATION.search(tail) and not (_programmed(category,ctx) and stem):
        return approved
    if not stem:
        # An opaque historic phrase containing implementation details cannot
        # safely be split into a public category and a technical description.
        return category
    terms=[word for word in tail.split() if any(_in_text(word,v) for v in user)]
    return " ".join([stem,*terms])


def _category_routes(category):
    return next(((a,b) for pattern,a,b in _CATEGORIES if re.fullmatch(pattern,category,re.I)),())


def discovery_queries(item, approved, *, ctx=None):
    """Return bounded, reproducible terms derived only from screened text.

    Never infer new terms from a page, technical reference, free-form note or
    previous order. User conditions stay in the review even on a broader pass.
    Do not derive alternatives for a locked identity or a legacy opaque query.
    """
    approved=m2_discovery.keywords(approved)
    if item.get("specified"):
        return (approved,)
    category=safe_category(item["name"])
    user=[spec["value"] for spec in item.get("specs",[]) if spec.get("basis")=="user"]
    if (marker:=_board_name(category)) and unrequested_implementation(category,"，".join(user)):
        # Older bills may put an implementation choice in the name itself.
        # Preserve that name for the bill, but use only its generic family.
        category=marker[0]
    common=_category_routes(category)
    if any(model_tokens(approved)) or category!=item["name"]:
        approved=category
    approved=_implementation_free(category,common,approved,user,ctx)
    if not (approved==category or approved.startswith(category+" ") or approved in common
            or item.get("query") in common and approved.startswith(item["query"]+" ")):
        return (approved,)
    # Search the actual category first for designer-selected implementation
    # details. Keep a specific user request in the first pass when available.
    if common or not _STOCK.search(category):
        # A full reference drawing is not a search phrase. Keep product
        # geometry for candidate review, including for legacy "user" rows.
        if (user and len(user)<=2 and not any(_ENVELOPE.search(word) for word in user)
                and approved.startswith(category+" ")):
            # Keep only whole *already approved* terms. User text is never
            # appended to the public query, even for a user-supplied spec.
            chosen=[word for word in approved[len(category):].strip().split()
                    if any(_in_text(word,value) for value in user)
                    and not _BOUND.search(word) and not _SCREEN.search(word)]
            first=" ".join([category,*chosen]) if chosen else category
            routes=(first,*common,category,approved)
        else:
            routes=(*common,category,approved)
    else:
        routes=(approved,category)
    return tuple(dict.fromkeys(m2_discovery.keywords(q) for q in routes))


def desktop_queries(item,approved,ctx):
    """Prefer a documented panel thread, never the clearance hole or a guessed model.

    This only changes the order of discovery. Keep the broader routes and
    never change a locked identity or an opaque search phrase.
    """
    routes=discovery_queries(item,approved,ctx=ctx)
    if not item.get("specified") and item.get("specs"):
        # A secondary search can refine a type by a supported electrical
        # constraint. Never reuse a historical query or selected vendor name.
        programmed=_programmed(item["name"],ctx)
        volts={r["value"] for r in ctx.get("requirements",[])
               if r.get("hard") and r.get("key") in ("voltage","output_voltage")
               and not r.get("recheck_after_change")
               and (not programmed or r.get("basis") in ("user","check","interface","measurement")
                    or r.get("source")=="固定供电限制")
               and r.get("op")=="=" and r.get("unit")=="V"
               and type(r.get("value")) in (float,int) and 0<r["value"]<1e6}
        stem=routes[0]
        if len(volts)==1 and not re.search(r"\d",stem) and len(stem)<=40:
            refined=m2_discovery.keywords(f"{stem} {volts.pop():g}V")
            routes=tuple(dict.fromkeys((stem,refined,*routes[1:])))
    if item.get("specified") or len(routes)<2:
        return routes
    interface=ctx.get("interface") or {}
    if interface.get("kind")!="drawing":
        return routes
    stems=set()
    for spec in item.get("specs",[]):
        if spec.get("basis") not in ("design","user"):
            continue
        value=spec.get("value","")
        if match:=re.fullmatch(r"(?:安装)?(?:螺纹)?[Mm]([1-9]\d{0,2}(?:\.\d{1,2})?)(?:[×xX]\d+(?:\.\d+)?)?(?:安装)?(?:螺纹)?",value):
            stems.add(float(match[1]))
    if len(stems)!=1:
        return routes
    from . import m2_panel_fit
    dim=m2_panel_fit.reference(ctx) or {}
    nominal=stems.pop()
    if dim.get("barrel")!=nominal or not dim.get("cutout"):
        return routes
    mount=(ctx.get("installation") or {}).get("slot",{}).get("mount")
    if not mount or not any(f.get("peer")==mount and f.get("shaft_mm")==nominal
                            and f.get("hole_mm")==dim["cutout"] for f in interface.get("fits",[])):
        return routes
    first=routes[0]
    if len(first)>36 or re.search(r"\d",first):
        return routes
    return (m2_discovery.keywords(f"{first} {nominal:g}mm"),*routes)


def primary_query(item,approved,*,new_order,ctx=None):
    """Apply the same category-first plan to fresh and resumed searches.

    The caller stores the plan on a new bill only. Historical bindings use
    the saved query and record any change as a separate scoped observation.
    """
    if item.get("specified"):
        return approved
    if (not item.get("specs") and not any(model_tokens(approved))
            and not _programmed(item["name"],ctx) and not _IMPLEMENTATION.search(approved)):
        return approved
    return discovery_queries(item,approved,ctx=ctx)[0]


def _ratings(ctx):
    """Select unique, purchasable ratings. A threshold still applies locally."""
    rules = [r for r in ctx.get("requirements",[]) if r.get("hard")]
    for key,unit in (("output_voltage","V"),("output_current","A"),("capacitance","μF"),
                     ("withstand_voltage","V"),("current","A")):
        entries = [r for r in rules if r.get("key")==key]
        if len(entries)!=1:
            continue
        r = entries[0]
        accepted = ("=",">=") if key in ("output_current","withstand_voltage","current") else ("=",)
        if (r.get("op") not in accepted or type(r.get("value")) not in (int,float)
                or not 0 < r["value"] <= 1e9 or r.get("unit")!=unit):
            continue
        yield key,f"{r['value']:g}{r['unit']}"


def compact(item, ctx, expanded):
    """Compress the approved search vocabulary only. Never mine notes or old titles."""
    category = m2_discovery.keywords(item["name"])
    lock = item.get("specified","").strip()
    if lock:
        lock = m2_discovery.keywords(lock)
    if len(expanded)<=_TARGET and not _BOUND.search(expanded) and not _SCREEN.search(expanded):
        return expanded
    # When a legacy unstructured row lacks a usable category boundary there
    # is no sound way to separate its identity from its constraints.
    if not expanded.startswith(category+" "):
        return expanded
    text = expanded[len(category):].strip()
    if lock:
        if lock not in text:
            return expanded
        text = text.replace(lock," ",1)
    # Preserve phrase boundaries across whitespace, so e.g. "3.3V PWM信号"
    # or "至少 3 A" never leaves a stray voltage or a hard limit as an exact size.
    text = _UNIT.sub("", text)
    text = re.sub(rf"({_PREFIX})\s+(?=\d)",r"\1",text)
    text = re.sub(rf"\s+(?={_SUFFIX})","",text)
    text = re.sub(r"(?<=\d)\s*(至|到)\s*(?=\d)",r"\1",text)
    text = re.sub(r"(?<=V)\s+(?=(?:PWM|控制|逻辑)信号)","",text,flags=re.I)
    ratings = dict(_ratings(ctx))
    supply = "output_voltage" in ratings
    # Start from the public category. Keep modifiers and stock sizes, never
    # use a current budget or a logic level as the nominal supply voltage.
    terms = []
    seen = {s.casefold() for s in (category+" "+lock).split()}
    def add(word):
        if word and word.casefold() not in seen:
            terms.append(word)
            seen.add(word.casefold())
    for value in ratings.values():
        add(value)
    for term in text.split():
        if _BOUND.search(term) or _SCREEN.search(term) or re.search("逻辑电平|输入电压|电平兼容",term):
            continue
        if term in ("USB供电","供电","支持","兼容","适配","额定","额定电流","单口持续电流","外形","长度","宽度","高度"):
            continue
        if term=="位置控制" and "位置" in category:
            continue
        if supply and re.search(r"\d+(?:\.\d+)?m?[VA](?![A-Za-z])",term,re.I):
            continue
        if re.search(r"耐压|电容量|额定电流",term) and any(k in ratings for k in ("capacitance","withstand_voltage","current")):
            continue
        if re.fullmatch(r"(?:直流|固定|工作电压)?\d+(?:\.\d+)?m?V(?:供电|直流输出|输出)?",term,re.I):
            term = _TOKEN.search(term)[0]
        elif re.fullmatch(r"\d+(?:\.\d+)?g级",term,re.I):
            term = term[:-1]
        elif re.fullmatch(r"USB[- ]?[AC]输出",term,re.I):
            term = term[:-2]
        else:
            term = re.sub(r"^支持(?=[a-zA-Z])","",term)
        if len(term)>14 or re.fullmatch(r"\d+(?:\.\d+)?",term):
            continue
        add(term)
    result = category
    for term in terms:
        candidate = result+" "+term
        if len(candidate)<=_TARGET and len(candidate)+bool(lock)+len(lock)<=96:
            result = candidate
    return m2_discovery.keywords((result+" "+lock).strip())
