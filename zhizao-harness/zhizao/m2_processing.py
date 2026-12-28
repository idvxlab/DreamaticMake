"""Keep work done after purchase separate from public stock requirements."""
from decimal import Decimal
import re


_MM=r"(?:mm|毫米)"
_NUMBER=r"(\d{1,4}(?:\.\d{1,5})?)"
_HEAD=re.compile(rf"(?:加工|定径|车削)后(?:螺钉)?(?:头径|头部直径|头部外径)[=：:]?{_NUMBER}{_MM}?"
                 rf"(?:(?:到|至|~|～|–|-){_NUMBER}|(?:±|\+/-){_NUMBER}){_MM}",re.I)
_NAMES={
    "head_diameter":("头径","头部直径","头直径","头部外径"),
    "head_height":("头高","头部高度","头高度"),
    "diameter":("杆径","螺杆直径","螺纹外径","螺纹直径","公称直径","外径","直径"),
    "length":("头下长度","螺杆长度","杆长","长度"),
}
_KEYS={s:k for k,names in _NAMES.items() for s in names}
_FIELD="|".join(sorted(_KEYS,key=len,reverse=True))
_PROCESS=r"(?:加工|定径|车削|修整|打磨|切削|切割|裁切|截短|改制|铣削|钻孔|攻丝|磨削|压接|热处理)"
_CUT_STAGE=(r"(?:另)?裁(?:切|剪)?(?:出|成|下|取)?(?=(?:[一二两三四五六七八九十\d]+[片块张])?"
            r"(?:\d+(?:\.\d+)?(?:mm|毫米|cm|厘米)?[×xX*]\d|(?:内径|外径|直径|[ØøΦφ])\d+(?:\.\d+)?(?:mm|毫米|cm|厘米)))")
_STAGE=rf"(?:{_PROCESS}(?:完成)?后|{_PROCESS}(?:至|到)|{_CUT_STAGE}|成品(?=(?:的)?(?:螺钉)?(?:{_FIELD}|尺寸|公差|要求|验收|孔|长|宽|高|厚|内径|硬度|材质|表面|精度|质量|重量|[：:])))"
_FINISH=re.compile(_STAGE)
_CUT=re.compile(_CUT_STAGE)
_STOCK=re.compile(rf"毛坯|原坯|原料|{_PROCESS}前")
_FEATURE=re.compile(rf"(?:的)?(?:螺钉)?({_FIELD})")
_NOMINAL=re.compile(rf"{_STAGE}(?:的)?(?:螺钉)?({_FIELD})[=：:]?{_NUMBER}{_MM}",re.I)


def is_finish(value):
    """An operation names a stage. A catalogue category or coincident number cannot."""
    return isinstance(value,str) and bool(_FINISH.search(re.sub(r"\s+","",value)))


def _clauses(text,*,structured=False):
    # Comma-separated continuations inherit their stage. An explicit stock
    # marker restores it. Never split off bare numbers as public keywords.
    finished=False
    for part in re.split(r"([,，、;；。\n])",text):
        if not part:
            continue
        if not structured and part in ("。","；",";","\n"):
            finished=False
        elif is_finish(part):
            finished=True
        elif _STOCK.search(part):
            finished=False
        yield finished,part


def stock_text(text,*,structured=False):
    if not is_finish(text):
        return text
    kept="".join(part for finished,part in _clauses(text,structured=structured) if not finished)
    return re.sub(r"[,，、;；。]+(?=[。;；\n])","",kept).strip(" ,，、;；。\n")


def stock_specs(item):
    """Return a display/search projection only. Keep the original receipt intact."""
    result=[]
    for spec in item.get("specs",[]):
        if isinstance(spec,dict) and isinstance(spec.get("value"),str):
            if raw:=stock_text(spec["value"],structured=True):
                result.append(dict(spec,value=raw))
    return result


def finish_specs(item):
    return [s for s in item.get("specs",[]) if isinstance(s,dict) and is_finish(s.get("value"))]


def _features(text,*,structured=True):
    """Scope only the labelled feature, never a neighbouring diameter or the part name."""
    cutting=False
    for finished,part in _clauses(text,structured=structured):
        if not finished:
            cutting=False
            continue
        compact=re.sub(r"\s+","",part)
        stage=_FINISH.search(compact)
        if stage:
            cutting=bool(_CUT.match(compact,stage.start()))
        if cutting:
            # Sheet cutouts are not turned fastener shanks. Their dimensions
            # stay in the fabrication instructions, including across commas.
            continue
        tail=compact[stage.end():] if stage else compact
        for match in _FEATURE.finditer(tail):
            if structured or re.search(r"\d",tail[match.end():]):
                yield _KEYS[match[1]]
        if stage and (before:=re.search(rf"({_FIELD})$",compact[:stage.start()])):
            yield _KEYS[before[1]]


def finish_keys(item):
    keys={key for s in finish_specs(item) for key in _features(s["value"])}
    return keys.union(_features(item.get("detail") or "",structured=False))


def dimensions(item):
    """Only an independent hard nominal may be compared to a modeled dimension.

    A nominal comparison is not an acceptance interval or a measurement.
    The head diameter has its own two-extreme test.
    """
    result=[]
    for key in sorted(finish_keys(item)-{"head_diameter"}):
        entries=[s for s in finish_specs(item) if key in _features(s["value"])]
        row=dict(key=key,label=_NAMES[key][0],status="pending")
        if len(entries)==1 and entries[0].get("basis") in ("user","design"):
            spec=entries[0]
            match=_NOMINAL.fullmatch(re.sub(r"\s+","",spec["value"]))
            if match and _KEYS[match[1]]==key and float(match[2])>0:
                row.update(nominal_mm=float(match[2]),basis=spec["basis"])
        result.append(row)
    return result


def _diameter(spec):
    if not isinstance(spec,dict) or spec.get("basis") not in ("design","user"):
        return None
    raw=spec.get("value")
    if not isinstance(raw,str) or len(raw)>100:
        return None
    match=_HEAD.fullmatch(re.sub(r"\s+","",raw))
    if not match:
        return None
    nominal=Decimal(match[1])
    if match[2]:
        low,high=nominal,Decimal(match[2])
    else:
        delta=Decimal(match[3])
        low,high=nominal-delta,nominal+delta
    if not 0<low<high:
        return None
    return dict(min_mm=float(low),max_mm=float(high),basis=spec["basis"],value=raw)


def head_diameter(item):
    """Only one unambiguous, structured finish callout can justify a design interval."""
    entries=[s for s in finish_specs(item) if "head_diameter" in _features(s["value"])]
    return _diameter(entries[0]) if len(entries)==1 else None


def note(item):
    from .m2_purchase import plain
    from .m2_requirements import _SENSITIVE
    finish=head_diameter(item)
    fields=finish_keys(item)
    rows=finish_specs(item)
    if not fields and not rows:
        return ""
    notes=["本行先核对毛坯。"]
    if finish:
        notes.append(f"加工后头径须为 {finish['min_mm']:g}～{finish['max_mm']:g} mm。")
    elif "head_diameter" in fields:
        notes.append("加工后头径尚未核清。须单列成品上下限。")
    pending=set()
    for row in dimensions(item):
        label=row["label"]
        if "nominal_mm" in row:
            notes.append(f"加工后{label}标称 {row['nominal_mm']:g} mm，公差和实物待核。")
        else:
            notes.append(f"加工后{label}的数值或依据尚未核清。")
            pending.add(row["key"])
    for spec in rows:
        keys=set(_features(spec["value"]))
        if not keys or keys & pending:
            raw=plain(spec["value"])
            basis={"user":"用户要求","design":"设计要求","assumption":"设计假设"}.get(spec.get("basis"),"依据待核")
            notes.append(f"成品声明（{basis}，待核）{raw}。" if raw and not _SENSITIVE.search(raw) else "其他成品声明待核。")
    notes.append("由加工方确认可行性，逐件实测。商品选型仅核对毛坯。")
    return "".join(notes)
