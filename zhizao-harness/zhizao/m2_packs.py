"""Count discrete units per sale package, independently of engineering fit."""
import re
from unicodedata import normalize


_PIECE = "件个只颗枚粒片根条支张套对双台块卷段组"
_PACK = "包袋盒箱瓶"
_COUNT = rf"(?<![\d.+~×*xX–—-])([1-9][0-9]{{0,6}})\s*([{_PIECE}])"
_EXPLICIT = (
    re.compile(rf"(?:每|一|(?<![\d.])1)\s*([{_PACK}])\s*(?:内含|含|装|数量)?\s*[:=]?\s*{_COUNT}"),
    re.compile(rf"{_COUNT}\s*(?:/\s*1?|[一每]|1)\s*([{_PACK}])"),
    re.compile(rf"{_COUNT}\s*装"),
)
_AMBIGUOUS = re.compile(r"混装|混合|随机|任选|可选|套装|组合|赠|送|另配|附带|起[售购订]|起拍|至少|约|各|以上|或|[+~至]|"
                        r"不(?:含|包括|包含|带|提供|配|附|足)|未(?:含|配|附)|另(?:购|买|售)|需自备|仅示意|示例|空盒|空袋|不单卖|非卖品|"
                        r"\d\s*[-–—×xX*/]\s*$|^\s*[×xX*]\s*\d")
_PACK_FIELD = re.compile(rf"(?:(?:每|单)([{_PACK}])(?:装|含|数量|含量|装量)?|包装(?:规格|数量|含量|单位|数))")


def _text(value):
    return normalize("NFKC",str(value or "")).strip()


def _read(value,*,default=None):
    """An explicit sale unit or a dedicated quantity field, never a model number."""
    text=_text(value)
    if _AMBIGUOUS.search(text):
        return None
    for i,pattern in enumerate(_EXPLICIT):
        if not (m:=pattern.search(text)):
            continue
        before,after=text[:m.start()],text[m.end():]
        if (_AMBIGUOUS.search(before) or _AMBIGUOUS.search(after) or
                re.search(rf"\d\s*[{_PIECE}{_PACK}]",before+" "+after) or
                re.search(r"\d\s*[,，]\s*$",before) or re.match(r"\s*(?:起|/|邮)",after)):
            return None
        pack,n,unit=m.groups() if i==0 else (m[3] if i==1 else "包",m[1],m[2])
        return int(n),unit,pack
    if default and (m:=re.fullmatch(_COUNT,text)):
        return int(m[1]),m[2],default
    return None


def estimate(quantity,detail):
    """Use only the exact SKU read back on the page and fields bound to it.

    The compact engineering projection can omit options, but retains the
    selected values of the independently checked SKU groups.
    """
    need=re.fullmatch(_COUNT,_text(quantity))
    selected=detail.get("selected")
    sku=detail.get("sku_review") or {}
    requested=(detail.get("selection") or {}).get("requested")
    if (not need or not selected or not detail.get("version") or detail.get("stale") or detail.get("offer_stale")
            or detail.get("search_expired") or detail.get("verdict")=="reject"
            or requested and requested!=selected or sku and sku.get("status") not in ("confirmed","single")
            or "options" in detail and selected not in detail["options"]):
        return None
    groups=sku.get("groups") or []
    if groups:
        label=groups[0]["selected"] if len(groups)==1 else " | ".join(g["name"]+"="+g["selected"] for g in groups)
        if label!=selected or any(not g.get("selected") or g["selected"] not in g.get("options",[]) for g in groups):
            return None
    elif selected not in detail.get("options",[]):
        return None

    groups=groups or [{"name":"","selected":selected}]
    values={}
    for group in groups:
        text=_text(group["selected"])
        if _AMBIGUOUS.search(text):
            return None
        default="包" if not group["name"] or re.fullmatch(r"包装|包装规格|数量|包装数量",group["name"]) else None
        if spec:=_read(text,default=default):
            values[spec]="页面所选款式"
        elif re.search(rf"\d\s*[{_PIECE}{_PACK}]",text):
            return None
    for f in detail.get("fields",[]):
        name=_text(f.get("name"))
        if f.get("variant")!=selected or not (kind:=_PACK_FIELD.fullmatch(name)):
            continue
        raw=_text(f.get("value"))+_text(f.get("unit"))
        source=f.get("source","")
        quote=re.sub(r"\s+","",_text(f.get("quote")))
        token=re.sub(r"\s+","",raw)
        if (not re.fullmatch(r"(?:参数表第[1-9]\d*行|详情图[1-9]\d*)",source)
                or not re.search(r"(?<![\d.])"+re.escape(token)+r"(?!\d)",quote)
                or any(re.sub(r"\s+","",_text(g["selected"])) not in quote for g in groups)
                or _AMBIGUOUS.search(quote) or not (spec:=_read(raw,default=kind[1] or "包"))
                or kind[1] and spec[2]!=kind[1]):
            return None
        values.setdefault(spec,source)
    if len(values)!=1 or any("冲突" in line and re.search(r"包装|每[包袋盒箱瓶]",line)
                             for line in detail.get("unknown",[])):
        return None
    (count,unit,pack),source=next(iter(values.items()))
    # 颗 and 枚 both count individual small pieces. Keep the SKU's own
    # unit in exports. Do not generalize this to sets, pairs or boxes.
    if unit!=need[2] and {unit,need[2]}!={"颗","枚"}:
        return None
    amount=int(need[1])
    packs=(amount+count-1)//count
    return dict(units_per_pack=count,piece_unit=unit,pack_unit=pack,pack_count=packs,
                surplus_units=packs*count-amount,source=source,evidence_version=detail["version"],variant=selected)
