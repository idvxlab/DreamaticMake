"""Check a capacitor's cylindrical body without assuming a lead or vent envelope."""
from __future__ import annotations

import math
import re

from . import m2_requirements as req


_BODY={
    "diameter":("外径","本体直径","本体外径","壳体直径","壳体外径","电容外径","电容直径","body diameter","case diameter"),
    "length":("本体高","本体高度","本体长","本体长度","壳体高度","壳体长度","body height","body length","case length"),
}
_AMBIGUOUS=re.compile(r"混装|混发|随机|可选|多型号|多种|不同(?:款式|型号|规格)|全系列|示意|仅供参考|包装尺寸|"
                      r"含(?:引脚|引线)|含脚|套装|示例|[0-9]+\s*(?:μF|uF|V)\s*[/、或]\s*[0-9]+",re.I)


def applies(ctx):
    part=ctx.get("part")
    info=ctx.get("installation") or {}
    if not part or (info.get("slot") or {}).get("part")!=part:
        return False
    systems=(info.get("design") or {}).get("systems") or {}
    matches=[c for c in systems.get("components",[]) if c.get("part")==part]
    return len(matches)==1 and matches[0].get("role")=="polarized_capacitor"


def _positive(n):
    return type(n) in (float,int) and math.isfinite(n) and 0<n<=1e5


def measured_fields(evidence,ctx):
    if not applies(ctx) or _AMBIGUOUS.search(evidence.get("variant","")):
        return
    values={}
    for quote in evidence["quotes"]:
        text=req._clean(quote)
        if _AMBIGUOUS.search(text):
            return
        pair=re.split("[:=]",text,maxsplit=1)
        if len(pair)!=2:
            return
        label,value=[s.strip().casefold() for s in pair]
        header=re.fullmatch(r"(.+?)\s*\((mm|cm|毫米|厘米)\)",label)
        if header:
            label=header[1]
        key=next((k for k,names in _BODY.items() if label in names),None)
        if not key:
            continue
        match=re.fullmatch(r"(?:[φø]\s*)?("+req._VALUE+r")\s*(mm|cm|毫米|厘米)?",value)
        if (not match or key in values or key=="length" and value.startswith(("φ","ø"))
                or not (match[2] or header)):
            return
        unit=match[2] or header[2]
        if header and req._SCALE[unit]!=req._SCALE[header[2]]:
            return
        mm=round(float(match[1])*req._SCALE[unit][1],8)
        if not _positive(mm):
            return
        values[key]=mm
    return values


def dimensions(evidence,ctx):
    values=measured_fields(evidence,ctx)
    if values and len(values)==2:
        return values["diameter"],values["length"]


def body(ctx,dimensions,*,maker=False):
    if not dimensions or not applies(ctx):
        return
    diameter,length=dimensions
    size=ctx["installation"]["slot"].get("size")
    if (not isinstance(size,(list,tuple)) or len(size)!=3 or not all(_positive(n) for n in size)
            or not _positive(diameter) or not _positive(length)):
        return
    # Every axis-aligned orientation has the length on one axis and
    # the diameter on the other two. Do not assume that routing permits it.
    possible=all(a<=b for a,b in zip(sorted([diameter,diameter,length]),sorted(size)))
    status="check" if possible else "resize"
    room=" × ".join(f"{x:g}" for x in size)
    summary=(("厂家规格" if maker else "商家标注")+f"的电容本体直径 {diameter:g} mm、长 {length:g} mm，"
             f"本版预留 {room} mm。"+
             ("仅看本体，至少有一种轴向可容纳。" if possible else "本体沿三个轴换向都超出预留，先比较更小的款式和调整布局。")+
             "引脚、绝缘与泄压空间另核。")
    return dict(status=status,summary=summary,signals=[dict(kind="capacitor_body",status=status,
        diameter_mm=diameter,length_mm=length,slot_x_mm=size[0],slot_y_mm=size[1],slot_z_mm=size[2])])


def review(evidence,ctx):
    return body(ctx,dimensions(evidence,ctx))


def published(facts,ctx):
    """Both dimensions must come from the same, unambiguous manufacturer revision."""
    rows=[f for f in facts if f.get("key") in ("case_diameter","case_length") and f.get("unit")=="mm"
          and f.get("authoritative") and f.get("version")]
    if len(rows)!=2 or len({f["version"] for f in rows})!=1:
        return
    fields={f["key"]:f["value"] for f in rows}
    if len(fields)!=2:
        return
    return body(ctx,(fields["case_diameter"],fields["case_length"]),maker=True)


def conflicts(evidence,ctx,merchant,facts,body):
    """One contradictory value is sufficient, even if the other dimension is missing."""
    if not body:
        return False,False
    from . import m2_fit
    signal=body["signals"][0]
    # Unreadable or duplicate rows prevent reconstructing a complete body,
    # but cannot cancel a direct contradiction on another row.
    different=any(value!=signal[key+"_mm"] for quote in evidence["quotes"]
                  for key,value in (measured_fields(dict(evidence,quotes=[quote]),ctx) or {}).items())
    voltage_or_capacity=any(
        m2_fit._number(value["value"],value["unit"])!=m2_fit._number(f["value"],f["unit"])
        for f in facts if f["key"] in ("capacitance","withstand_voltage") and f.get("authoritative")
        for _,_,value in merchant.get(f["key"],[]) if value)
    return different,voltage_or_capacity
