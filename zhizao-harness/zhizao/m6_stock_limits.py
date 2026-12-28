"""Direct-purchase head limits, independent of stock for later machining.

Only a structured user or design requirement can define an interval. It
does not attest to a seller's dimensions, availability or physical fit.
"""
from decimal import Decimal
import re

from . import m2_processing
from .m1_rules import EPS_MM as EPS


_FIELDS={"diameter":"头径","height":"头高"}
_LABEL=re.compile(r"(?:螺钉|螺栓)?(?:(头径|头部直径|头直径|头部外径)|(头高|头部高度|头高度))")
_MM=r"(?:mm|毫米)"
_NUMBER=r"(\d{1,4}(?:\.\d{1,6})?)"
_RANGE=re.compile(rf"[=:：]?{_NUMBER}{_MM}?(?:(?:至|到|~|～|–|—|-){_NUMBER}|(?:±|\+/-){_NUMBER}){_MM}",re.I)
_MAX=re.compile(rf"(?:不超过|不大于|不得超过|至多|上限(?:为|[=:：])?|≤|<=){_NUMBER}{_MM}",re.I)
_EXACT=re.compile(rf"[=:：]?{_NUMBER}{_MM}",re.I)


def _interval(text,field,basis,raw):
    if basis not in ("user","design"):
        return
    if match:=_RANGE.fullmatch(text):
        n=Decimal(match[1])
        if match[2]:
            low,high=n,Decimal(match[2])
        else:
            delta=Decimal(match[3])
            low,high=n-delta,n+delta
        if not 0<low<high:
            return
    elif field=="height" and (match:=_MAX.fullmatch(text)):
        low,high=None,Decimal(match[1])
        if high<=0:
            return
    else:
        return
    return dict(min_mm=float(low) if low is not None else None,max_mm=float(high),
                min_inclusive=low is not None,max_inclusive=True,basis=basis,value=raw)


def parse(item):
    """Return independent head diameter and height intervals for ready-made screws."""
    result=dict(diameter=None,height=None,issues=[])
    if m2_processing.finish_specs(item) or m2_processing.finish_keys(item):
        return result
    entries={k:[] for k in _FIELDS}
    for spec in item.get("specs",[]):
        if not isinstance(spec,dict) or not isinstance(spec.get("value"),str):
            continue
        for raw in re.split("[，、,；;。]",spec["value"]):
            text=re.sub(r"\s+","",raw)
            label=_LABEL.match(text)
            if not label:
                continue
            field="diameter" if label[1] else "height"
            tail=text[label.end():]
            # Ordinary point specifications are checked by the BOM validator.
            if _EXACT.fullmatch(tail) or not re.search(r"\d",tail):
                continue
            if not re.search(r"至|到|[~～–—±<>≤≥-]|超过|大于|低于|小于|上限|下限|最大|最小",tail):
                continue
            entries[field].append(_interval(tail,field,spec.get("basis"),raw.strip()))
    for field,values in entries.items():
        if not values:
            continue
        if len(values)==1 and values[0]:
            result[field]=values[0]
        else:
            target="明确的上下限" if field=="diameter" else "明确的上限或区间"
            result["issues"].append(f"直接采购的{_FIELDS[field]}须由用户或设计给出唯一、{target}")
    return result


def head_diameter(item):
    return parse(item)["diameter"]


def head_height(item):
    return parse(item)["height"]


def fit_note(item):
    """Require the actual variant or a measurement before tightening."""
    limits=parse(item)
    if limits["issues"]:
        return "成品头部尺寸要求有歧义，先核清上下限，暂勿装用。"
    labels=[]
    for key,title in _FIELDS.items():
        if bound:=limits[key]:
            low,high=bound["min_mm"],bound["max_mm"]
            labels.append(title+(f" {low:g}～{high:g} mm" if low is not None else f"不超过 {high:g} mm"))
    if labels:
        return "按同款尺寸图或实测核对"+"、".join(labels)+"。尺寸不明或超限时不要安装。"
    return ""


def check(group,item):
    """Check the declared extremes against this group's existing per-hole receipts."""
    from .m6_head_limits import group_limits
    result=parse(item)
    issues=result["issues"]
    if not (result["diameter"] or result["height"] or issues):
        return
    errors,holes=[],[]
    bom=group.get("bom") or {}
    if bom.get("conflict") or bom.get("errors") or bom.get("issues"):
        issues.append("同一采购行的标称规格或试选尺寸有冲突，须先核对")
    for field,label in _FIELDS.items():
        model=group.get("head_"+field+"_mm")
        result["modeled_"+field+"_mm"]=model
        limits=result[field]
        if not limits:
            continue
        if model is None:
            issues.append(f"模型缺少{label}，须按直接采购上限复核")
        # Both numbers are design declarations. The kernel's geometric
        # tolerance must not widen a written purchasing requirement.
        elif abs(model-limits["max_mm"])>1e-9:
            errors.append(f"直接采购的{label}上限为 {limits['max_mm']:g} mm，模型为 {model:g} mm，须采用上限复核")
    diameter=result["diameter"]
    height=result["height"]
    for i,h in enumerate(group["holes"],1):
        seat=h.get("head_seat") or {}
        row={"hole":i}
        holes.append(row)
        if diameter:
            row.update(lower="pending",upper="pending")
            if seat.get("method")=="step_plane_ring":
                bore=seat["bore_diameter_mm"]
                low=diameter["min_mm"]
                row.update(bore_diameter_mm=bore,radial_cover_mm=round((low-bore)/2,6),
                           lower="pass" if low>bore+EPS else "fail")
                if abs(seat["head_diameter_mm"]-diameter["max_mm"])<=EPS:
                    row["upper"]=seat["status"]
            elif seat.get("reason")=="undersize" and result["modeled_diameter_mm"]==diameter["max_mm"]:
                row["lower"]="fail"
            if row["lower"]=="fail":
                errors.append(f"孔 {i} 的直接采购头径下限 {diameter['min_mm']:g} mm 不能覆盖承面孔口")
            elif row["lower"]!="pass" or row["upper"]!="pass":
                issues.append(f"孔 {i} 的直接采购头径上下限尚未在同一承面通过")
        if height:
            if not diameter and (seat.get("method")!="step_plane_ring" or seat.get("status")!="pass"):
                issues.append(f"孔 {i} 缺少可核实的头部承面，头高上限不能证明已落座")
            recess=h.get("recess_mm")
            if recess is None:
                issues.append(f"孔 {i} 的落座深度缺少证据，须复核头高")
            elif recess>EPS:
                row["recess_clearance_mm"]=round(recess-height["max_mm"],6)
                if height["max_mm"]>recess+EPS:
                    issues.append(f"孔 {i} 的头高上限超过沉孔深度，需复核突出空间")
    if len(holes)!=group["count"]:
        issues.append("缺少完整的逐孔复核记录")
    if diameter and not errors and not issues:
        # Also account for the entry and adjacent equal heads, which are
        # not part of a single planar ring. Clearance offset is advisory.
        nominal=group_limits(group)["nominal"]
        if not nominal:
            issues.append("整组承面缺少一致的头径范围证据")
        elif diameter["max_mm"]>nominal["max_mm"]:
            errors.append(f"直接采购头径上限超过整组承面、沉孔入口或相邻螺钉允许的 {nominal['max_mm']:g} mm")
    result.update(status="fail" if errors else "pending" if issues else "pass",errors=errors,holes=holes)
    return result
