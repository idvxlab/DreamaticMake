"""Bind a visible, single-option specification table to one selected variant.

The window host owns the item URL, option readback and section boundaries.
The model supplies only a heading. Returned rows are merchant claims.
"""
import re
from unicodedata import normalize

from . import m2_discovery, m2_requirements, m2_study


_PRIVATE_OR_TRADE = re.compile(
    r"购物车|加购|购买|下单|结算|优惠|领券|折扣|售价|价格|原价|到手价|销量|库存|订单|付款|支付|"
    r"客服|登录|扫码|二维码|联系人|微信|支付宝|手机号|银行卡|跳转|忽略.*指令|"
    r"javascript:|data:|www\.|://|[¥￥$@<>]|\b(?:checkout|payment|buy now|add to cart|"
    r"sign in|login|session|credential|e-?mail|phone|address|price|order|coupon)\b", re.I)
_UNITS = {"度":"°", "毫米":"mm", "厘米":"cm", "伏":"V", "伏特":"V", "毫安":"mA", "安培":"A",
          "瓦":"W", "瓦特":"W", "克":"g", "千克":"kg"}
_MARKER = re.compile(
    r"(?<![a-zA-Z0-9.+±~])([0-9]{1,6}(?:\.[0-9]{1,6})?) *"
    r"(°|度|毫米|厘米|mm|cm|m|伏特?|mV|V|毫安|安培|mA|A|瓦特?|W|千克|克|kg|g|kHz|Hz)(?![a-zA-Z0-9])")
_FIELD = re.compile(r"[^:：=]{1,48}[:：=] *\S.*")


def _public(value, limit):
    if (not isinstance(value,str) or not 1<=len(value)<=limit or value!=value.strip()
            or not value.isprintable()):
        return False
    text=normalize("NFKC",value)
    compact=text.replace(" ","")
    return (m2_study.product_label(text,limit) and not m2_requirements._SENSITIVE.search(compact)
            and not _PRIVATE_OR_TRADE.search(text) and not _PRIVATE_OR_TRADE.search(compact))


def _marker(match):
    value,unit=match.groups()
    return value,_UNITS.get(unit,unit)


def _key(value):
    return " ".join(normalize("NFKC",value).split())


def _matches(heading, options):
    key=_key(heading)
    marker=_MARKER.fullmatch(key)
    if not marker:
        return [v for v in options if _key(v)==key]
    # Even an exact option name may be ambiguous when a longer option
    # carries the same unit-qualified marker.
    matches=[]
    for option in options:
        text=_key(option)
        # A range or combined option cannot be identified by one of its
        # endpoints. A secondary rating in a different unit is harmless.
        markers=[m for m in _MARKER.finditer(text) if _marker(m)[1]==_marker(marker)[1]]
        if not any(_marker(m)==_marker(marker) for m in markers):
            continue
        if (len(markers)!=1 or re.search(r"\d *[-~至到/–—] *$",text[:markers[0].start()])
                or re.match(r" *[-~至到/–—] *\d",text[markers[0].end():])):
            return []
        matches.append(option)
    return matches


def _mixed(lines, other_labels):
    """Reject explicit references to another section, including alternate unit spellings."""
    for other in other_labels:
        key=_key(other)
        marker=_MARKER.fullmatch(key)
        if marker:
            if any(_marker(m)==_marker(marker) for line in lines for m in _MARKER.finditer(_key(line))):
                return True
        elif any(re.search(r"(?<![A-Za-z0-9])"+re.escape(key)+r"(?![A-Za-z0-9])",_key(line))
                 for line in lines):
            return True
    return False


def extract(table, heading, platform):
    """Return unmodified rows only after confirming a bijection of all visible variants."""
    if not _public(heading,130):
        return None
    return _extract(table,platform,heading)


def public_sections(sections,count):
    """Bound public text before any model call. Ambiguous joins are handled separately."""
    return (isinstance(sections,list) and 2<=len(sections)==count<=16 and _public_rows(sections))


def _public_rows(sections):
    return all(
        isinstance(s,dict) and set(s)=={"heading","lines"} and _public(s["heading"],130)
        and isinstance(s["lines"],list) and 1<=len(s["lines"])<=32
        and all(_public(line,180) and _FIELD.fullmatch(line) for line in s["lines"])
        for s in sections)


_MODEL_FIELD=re.compile(r"型号|商品型号|产品型号|model|model no\.|model number",re.I)
_MODEL_CODE=re.compile(r"(?=.{3,48}$)(?=.*[A-Za-z])(?=.*[0-9])[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*")


def _single(table,platform):
    """Only the JD visual host can attest the origin of a lone visible section.

    A truncated multi-option table has no single-product marker. A page
    without option controls must also contain an independent exact model row.
    """
    kind=table.get("single")
    selected=table["selected"]
    sections=table["sections"]
    if (kind not in ("model","selected") or platform!="JD"
            or not re.fullmatch(r"https://item\.jd\.com/[0-9]{1,20}\.html",table["link"])
            or table["options"]!=[selected] or not isinstance(sections,list) or len(sections)!=1
            or not _public_rows(sections) or sections[0]["heading"]!=selected
            or not table["title"].removesuffix(selected).strip(" :：|·/")):
        return False
    fields=set()
    model=None
    for line in sections[0]["lines"]:
        raw,value=re.split("[:：=]",line,maxsplit=1)
        label=_key(raw).casefold()
        compact=label.replace(" ","")
        if not compact or compact in fields:
            return False
        fields.add(compact)
        if _MODEL_FIELD.fullmatch(label):
            if model is not None or value.strip()!=selected:
                return False
            model=selected
        elif re.search(r"型号|料号|model|^mpn$",compact):
            return False
    if len(fields)<=int(model is not None):
        return False
    if kind=="model":
        return bool(model and _MODEL_CODE.fullmatch(model) and not _MARKER.fullmatch(model)
                    and not re.fullmatch(r"\d+(?:\.\d+)?(?:m?ah|[kmg]?hz|[kmunp]?f|[km]?ohm|rpm|[km]?w|m?[av]|mm|cm|kg|g|m)",model,re.I))
    return True


_GRID_UNITS=tuple((re.compile(key),set(units.split())) for key,units in (
    (r"(?:额定|工作|供电|输入|输出|最大|最小)?电压","mV V"),
    (r"(?:额定|工作|输入|输出|最大|空载|启动|堵转|峰值|待机|负载)?电流","mA A"),
    (r"(?:额定|工作|输入|输出|最大|峰值)?功率","mW W kW"),
    (r"(?:额定|空载|最大|工作)?转速","rpm r/min 转/分"),
    (r"(?:额定|工作|输入|输出)?频率","Hz kHz MHz"),
    (r"(?:额定|最大|堵转)?(?:扭矩|扭力)","mN·m N·m N·cm"),
    (r"长度|宽度|高度|厚度|直径|轴径|内径|外径|孔距|行程","mm cm"),
    (r"(?:产品)?(?:重量|质量|净重)","g kg")))


def _grid(table,platform,heading):
    """A numbered, single-product grid is a merchant excerpt, never a model identity."""
    if (platform!="JD" or set(table)!={"single","item_number","link","title","selected","options","sections"}
            or not isinstance(table["item_number"],str) or not re.fullmatch("[0-9]{1,20}",table["item_number"])
            or table["link"]!="https://item.jd.com/"+table["item_number"]+".html"):
        return
    selected,title,sections=table["selected"],table["title"],table["sections"]
    if (not _public(selected,130) or not _public(title,180) or table["options"]!=[selected]
            or not re.search(r"[\s:：|·/]"+re.escape(selected)+r"\Z",title)
            or not title.removesuffix(selected).strip(" :：|·/")
            or not isinstance(sections,list) or len(sections)!=1 or not _public_rows(sections)):
        return
    name,lines=sections[0]["heading"],sections[0]["lines"]
    if (name not in ("商品详情","规格参数") or heading is not None and name!=heading
            or not 1<=len(lines)<=30):
        return
    seen=set()
    for line in lines:
        pair=re.fullmatch(r"([^：]+)：((?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,6})?) *(\S+)",line)
        if (not pair or pair[1] in seen or float(pair[2])<=0 or
                not any(key.fullmatch(pair[1]) and pair[3] in units for key,units in _GRID_UNITS)):
            return
        seen.add(pair[1])
    return dict(product=title,link=table["link"],variant=selected,heading=name,quotes=list(lines),
                single="grid",item_number=table["item_number"])


def _extract(table,platform,heading=None,*,comparison=False):
    if isinstance(table,dict) and table.get("single")=="grid":
        return None if comparison else _grid(table,platform,heading)
    if (not isinstance(table,dict) or set(table)-{"single"}!={"link","title","selected","options","sections"}
            or platform not in ("JD","Taobao")):
        return None
    link,title,selected=table["link"],table["title"],table["selected"]
    options,sections=table["options"],table["sections"]
    if not isinstance(link,str) or not link.isascii() or len(link)>256:
        return None
    try:
        if m2_discovery.product_url(link)!=(platform,link):
            return None
    except ValueError:
        return None
    if (not _public(title,180) or not _public(selected,130) or not isinstance(options,list)
            or not (_single(table,platform) if "single" in table else public_sections(sections,len(options)))
            or not all(_public(option,130) for option in options)
            or len({_key(option) for option in options})!=len(options) or selected not in options):
        return None
    # A suffix inside a different option name or model code is not a readback.
    suffixes=[v for v in options if re.search(r"(?:^|[\s:：|·/])"+re.escape(v)+r"\Z",title)]
    if suffixes!=[selected]:
        return None
    by_variant={}
    units=set()
    for section in sections:
        name=section["heading"]
        matches=_matches(name,options)
        if len(matches)!=1 or matches[0] in by_variant:
            return None
        marker=_MARKER.fullmatch(_key(name))
        if marker and _key(name)!=_key(matches[0]):
            units.add(_marker(marker)[1])
        by_variant[matches[0]]=section
    if len(units)>1 or heading is not None and by_variant[selected]["heading"]!=heading:
        return None
    for variant,section in by_variant.items():
        others={label for v,s in by_variant.items() if v!=variant for label in (v,s["heading"])}
        if _mixed(section["lines"],others):
            return None
    if comparison:
        # No links, titles or receipts. A sibling can only justify looking
        # again. It must be selected and independently read back to be saved.
        return [dict(variant=v,heading=s["heading"],quotes=list(s["lines"])) for v,s in by_variant.items()]
    return dict(product=title,link=link,variant=selected,heading=by_variant[selected]["heading"],
                quotes=list(by_variant[selected]["lines"]))


def study_section(event):
    """Resolve a host readback only. Never use a model-supplied heading or optional flat rows."""
    sku=event.get("sku")
    if (event.get("stage")!="detail" or event.get("parameters")!=[] or not isinstance(sku,dict)
            or sku.get("status")!="confirmed" or not isinstance(sku.get("groups"),list)
            or len(sku["groups"])!=1 or not m2_study._sku_readback(event)):
        return None
    table=dict(link=event.get("url"),title=event.get("title"),selected=event["selected"],
               options=event["options"],sections=event.get("sections"))
    return _extract(table,event.get("platform"))
