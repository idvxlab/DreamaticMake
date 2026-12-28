"""Literal merchant option annotations for reversible trial layout only.

The caller must supply one selected UI option independently reread verbatim,
retain that raw option and its provenance, and keep these rows separate from
detail-page specifications. This parser has no product, title, query or context
input and cannot certify selection, a mounting interface or an electrical fit.
"""
from __future__ import annotations

import re

from .m2_desktop_views import public


# One-to-one folding only, so offsets always point into the original text.
_FOLD=str.maketrans({chr(i):chr(i-0xfee0) for i in range(0xff01,0xff5f)})
_UNCERTAIN=re.compile(
    r"标题|搜索词|检索词|关键词|型号\s*[:=]\s*(?:长度|宽度|厚度|线长|材质|芯数|尺寸)|"
    r"[/|+&±≈<>≤≥?、]|或|任选|随机|混装|混发|混合|多款|多规格|多型号|可选|可调|不同|二选|分别|各款|"
    r"套装|套件|套餐|组合|包装|外箱|赠|配件|附件|另购|选配|搭配|含有|配套|适用|适配|参考|示意|估算|"
    r"不(?!锈钢)|非|无|勿|未|缺|约|大概|大致|左右|误差|公差|上下浮动|至少|以上|以下|以内|最大|最小|可达|"
    r"连续|无限|多圈|每秒|转速|速率|角速度|耐温|温度|摄氏|[℃℉]|"
    r"\d+\s*(?:件|只|个|根|条|套|组|卷|对|pcs\b)|"
    r"\b(?:or|not|without|assorted|random|bundle|approx|optional|kit|pack|set)\b",re.I)
_NUMBER=r"(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,6})?"
_UNIT=r"(?:毫米|厘米|mm|cm|米|m)"
_MEASURE=_NUMBER+r"\s*"+_UNIT
_DIMENSIONS=r"(?:"+_NUMBER+r"\s*(?:"+_UNIT+r")?\s*[×x*]\s*){1,2}"+_MEASURE
_ANGLE=r"(?:0\s*(?:°|度)?\s*[-~–—至]\s*)?"+_NUMBER+r"\s*(?:°|度)"
_MATERIAL=(r"(?:不锈钢(?:304|316L?)?|(?:304|316L?)不锈钢|铝合金|碳钢|黄铜|紫铜|纯铜|"
           r"硅胶|橡胶|尼龙|亚克力|塑料|ABS|PETG|PLA|TPU|POM|PC|PA(?:66|6)?|PVC|PMMA|PTFE)")
_SEPARATOR=r"\s*(?:[:=为]\s*)?"
_EDGE=r"[\s,;()【】\[\]{}·]"
_AXES={
    "长":"长度","宽":"宽度","高":"高度","厚":"厚度",
    "线缆长度":"线长","导线长度":"线长","电缆长度":"线长","引线长度":"线长","引线长":"线长",
}
_LABELS=("外形边长|边长|长度|宽度|高度|厚度|总长|全长|板长|板宽|板高|板厚|长|宽|高|厚|"
         "线长|引线长|引线长度|线缆长度|导线长度|电缆长度|针距|插针间距|排针间距|"
         "孔距|孔间距|安装孔距|安装孔间距|孔中心距|安装孔中心距|间距|外径|内径|直径")
_ROTATION="标称转角|公称转角|旋转角度|转动角度|摆动角度|转角|摆角|旋转|带限位"
# Only labelled dimensions have a known subject. Keep an axis tuple together,
# in the stated order. A pitch alone never implies a connector or a pin count.
_RULES=(
    ("",r"外形尺寸|产品外形尺寸|整体尺寸|产品尺寸|尺寸|板身尺寸|板体尺寸",_DIMENSIONS),
    ("",_LABELS,_MEASURE),
    ("",r"导线芯数|芯数",r"[1-9][0-9]{0,2}(?:\s*芯)?"),
    ("",r"材质|材料|外壳材质|导体材质|线芯材质|线材材质",_MATERIAL),
    ("标称转角",_ROTATION,_ANGLE),
)
_PREFIX=[(field,re.compile(r"(?P<key>"+keys+r")"+_SEPARATOR+r"(?P<raw>"+value+r")",re.I))
         for field,keys,value in _RULES]
_SUFFIX=re.compile(r"(?P<raw>"+_MEASURE+r")\s*(?P<key>线长|针距|孔距|间距|厚度|厚|宽|长)",re.I)
_CORES=re.compile(r"(?P<raw>[1-9][0-9]{0,2}\s*芯)(?!片|体|材)")
_UNBOUND=re.compile(r"[0-9]\s*(?:mm|cm|毫米|厘米|米|m\b|芯|°|度)|[×*~至]|\bx\s*\d|"
                    r"[0-9]\s*[-–—]\s*[0-9]|\b[0-9]+(?:\.[0-9]+)?\s*(?:,|;|$)",re.I)
_MODEL=re.compile(r"(?<![a-z0-9])(?:[a-z]{1,10}[-_]?[0-9]+[a-z0-9]*(?:[-.][a-z0-9]+)*)",re.I)
_RELATED=({"长度","总长","全长"},{"间距","针距","插针间距","排针间距","孔距","孔间距",
        "安装孔距","安装孔间距","孔中心距","安装孔中心距"},{"直径","外径"},
        {"材质","材料"},{"芯数","导线芯数"},{"外形边长","边长"},
        {"外形尺寸","产品外形尺寸","整体尺寸","产品尺寸","尺寸","板身尺寸","板体尺寸"})


def explicit_rows(label):
    """Return new field/value pairs. Every value is one unedited source span."""
    if (type(label) is not str or len(label)>125 or not public(label,125)
            or any(not c.isprintable() and c!="　" for c in label)):
        return []
    text=label.translate(_FOLD)
    if _UNCERTAIN.search(text):
        return []
    found={}
    spans=[]
    pos=0
    while pos<len(text):
        boundary=pos==0 or bool(re.match(_EDGE,text[pos-1])) or bool(spans and spans[-1][1]==pos)
        match=None
        for field,pattern in _PREFIX:
            match=pattern.match(text,pos)
            if match:
                key=match["key"]
                # An embedded generic axis may refer to a subpart ("轴长").
                # Only self-scoped wire length or rotation can follow a name.
                if not boundary and key not in ("线长","引线长度","带限位","旋转"):
                    match=None
                    continue
                field=field or _AXES.get(key,key)
                break
        if not match and boundary:
            match=_SUFFIX.match(text,pos)
            if match:
                field=_AXES.get(match["key"],match["key"])
            else:
                match=_CORES.match(text,pos)
                field="芯数"
        if not match:
            pos+=1
            continue
        end=match.end()
        rest=text[end:]
        if (rest and not re.match(_EDGE,rest) and not any(p.match(rest) for _,p in _PREFIX)
                and not (field=="芯数" and re.fullmatch(r"(?:线|导线|排线|电缆)",rest))
                and not (field=="标称转角" and re.fullmatch(r"[\u4e00-\u9fff]{0,8}(?:直发|发货|现货)",rest))):
            return []
        raw=label[slice(*match.span("raw"))]
        value=match["raw"]
        if field=="标称转角":
            if not 0<float(re.findall(_NUMBER,value)[-1])<360:
                return []
        elif not field.endswith(("材质","材料")):
            if any(float(v)<=0 for v in re.findall(_NUMBER,value)):
                return []
            units=[u.lower() for u in re.findall(_UNIT,value,re.I)]
            if len(set(units))>1 or len(units)>1 and len(units)!=len(re.findall(_NUMBER,value)):
                return []
        if field in found and found[field]!=raw:
            return []
        found[field]=raw
        if len(found)>8:
            return []
        spans.append((pos,end))
        pos=end
    # A second unbound measurement, measurement range or another product
    # identifier makes the attribution uncertain. Never pick its first value.
    remainder=list(text)
    for start,end in spans:
        remainder[start:end]=" "*(end-start)
    rest="".join(remainder)
    if (_UNBOUND.search(rest) or len(set(_MODEL.findall(rest.lower())))>1
            or any(len(keys & found.keys())>1 for keys in _RELATED)):
        return []
    return [dict(field=k,value=v) for k,v in found.items()]
