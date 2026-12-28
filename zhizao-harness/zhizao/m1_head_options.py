"""Keep measured seat constraints available to the planner across source/build steps.

These are digital what-if screens for a particular assembly. They neither
authorize a substitution nor assert that any seller carries that head size.
"""
from . import m6_head_limits as limits
from .m1_rules import digest


def _brief(bounds):
    if not bounds:
        return None
    return {k:bounds[k] for k in ("status","min_mm","max_mm","min_inclusive","max_inclusive")}


def _outside(bounds,group):
    # A finished head has two independently binding limits, never a stock SKU.
    finish=group.get("head_processing") or (group.get("stock_limits") or {}).get("diameter") or {}
    diameters=([finish.get("min_mm"),finish.get("max_mm")] if finish else [group.get("head_diameter_mm")])
    return any(limits.contains(bounds,d) is False for d in diameters)


def _lines(report):
    groups=((report.get("systems") or {}).get("fasteners") or {}).get("groups",[])
    for line in sorted({g["line"] for g in groups if type(g.get("line")) is int and g["line"]>0}):
        matching=[g for g in groups if g.get("line")==line]
        if any(not (g.get("bom") or {}).get("bound") or g["bom"].get("conflict") for g in matching):
            continue
        if not any(h.get("head_seat") for g in matching for h in g.get("holes",[])):
            continue
        yield line,matching,limits.bill_limits(groups,line)


def notes(report):
    """One concise note on the affected row only, separate from the buying criteria."""
    result={}
    for line,groups,shared in _lines(report):
        screen=shared.get("offset_screen")
        nominal=shared.get("nominal")
        if not nominal or shared["scope"]=="mixed":
            continue
        outside=any(_outside(nominal,g) for g in groups)
        sensitive=any(_outside(screen,g) for g in groups)
        direct=any((g.get("stock_limits") or {}).get("diameter") for g in groups)
        if not (outside or sensitive or shared["scope"]=="finished" or direct):
            continue
        if outside:
            result[line]="当前头径不满足全部孔的同轴承托要求，先调整紧固方案。"
        elif sensitive:
            result[line]="同轴时能承托。若螺杆偏到孔边，可能失去完整承托，试装时检查偏心和压痕。"
        elif direct:
            result[line]="按同款图纸核对头径上下限，实物试拧时确认整圈承压。"
        else:
            result[line]="加工后逐颗查头径和偏心，试拧时确认整圈承压。"
        if not outside and not sensitive and screen:
            maximum=max(g.get("head_diameter_mm",0) or 0 for g in groups)
            if 0<maximum<=screen["max_mm"]:
                margin=(screen["max_mm"]-maximum)/2
                result[line]+=f"按螺杆偏到孔边估算，头部半径距几何上限还剩 {margin:.6g} mm，未计加工误差。"
    return result


def _design_key(design):
    return digest([design.get("parts"),design.get("mates"),(design.get("systems") or {}).get("fasteners")])


def snapshot(report):
    """No page text or proposed dimensions are accepted as measured seat limits."""
    system=report.get("systems") or {}
    motion=report.get("motion") or {}
    key=motion.get("source_sha256")
    if (not key or not report.get("project") or type(report.get("revision")) is not int
            or system.get("revision")!=report["revision"] or system.get("project")!=report["project"]
            or (report.get("appearance") or {}).get("sha256",key)!=key):
        return None
    entries=[]
    for line,groups,shared in _lines(report):
        if not shared.get("nominal"):
            continue
        group_rows=[]
        for g in groups:
            row=limits.group_limits(g)
            group_rows.append(dict(mate=g.get("mate"),head=g.get("head"),other=g.get("other"),
                                   holes=row["holes"],rod_mm=g.get("diameter_mm"),
                                   modeled_head_mm=g.get("head_diameter_mm"),
                                   nominal=_brief(row["nominal"]),offset_screen=_brief(row["offset_screen"])))
        trouble=any(_outside(shared["nominal"],g) for g in groups)
        offset=any(_outside(shared["offset_screen"],g) for g in groups)
        entries.append(dict(line=line,scope=shared["scope"],holes=shared["holes"],groups=group_rows,
                            nominal=_brief(shared["nominal"]),offset_screen=_brief(shared["offset_screen"]),
                            needs_change=trouble,offset_risk=offset,summary=shared["summary"]))
    if not entries:
        return None
    entries.sort(key=lambda entry:(not entry["needs_change"],not entry["offset_risk"],entry["scope"]!="finished",entry["line"]))
    return dict(project=report["project"],revision=report["revision"],base=report.get("base"),
                assembly_sha256=key,design_key=_design_key(report["design"]),
                bill_hash=(report.get("integration") or {}).get("bill_hash"),lines=entries)


def observe(work,report):
    """Retain the latest measured state, including blocked legacy candidates."""
    from .m1_integration import _bill_hash
    work.pop("head_options",None)
    if (type(work.get("revision")) is not int or report.get("revision")!=work["revision"]+1
            or report.get("base")!=work["revision"] or work.get("project",report.get("project"))!=report.get("project")):
        return
    if view:=snapshot(report):
        if not view["bill_hash"]:
            view["bill_hash"]=_bill_hash(work.get("source_items",[]))
        work["head_options"]=view


def context(work,active=None):
    from .m1_integration import _bill_hash
    proj=work.get("project")
    rev=work.get("revision")
    if not proj or type(rev) is not int:
        return {}
    measured=work.get("head_options")
    if measured:
        if (measured["project"]!=proj or measured["revision"]!=rev+1 or measured["base"]!=rev):
            return {}
        origin="candidate"
    elif active and active.get("revision")==rev and active.get("project")==proj:
        measured=snapshot(active)
        origin="published"
    if not measured:
        return {}
    design=work.get("draft") or (active or {}).get("design",{})
    current=(measured["design_key"]==_design_key(design) and
             measured["bill_hash"]==_bill_hash(work.get("source_items",[])))
    # A previous line number is no longer an assignment after editing the bill.
    # Retain the actual mounting IDs to make the required recheck intelligible.
    rows=measured["lines"]
    return dict(head_options=dict(origin=origin,revision=measured["revision"],current=current,
                assembly_sha256=measured["assembly_sha256"],line_count=len(rows),lines=rows[:12],
                guidance=("只按这份 STEP 在当前承面估算可换用的平底成品头径。"
                          "nominal 是同轴条件，offset_screen 假设螺杆平行偏到孔边，未包括公差和强度。"
                          "先比较共用规格与分行选型，偏移筛查不能当商品要求。"
                          "改变杆径、承面、头型或配合须重算。加工件只给成品范围，不能代替毛坯条件。"
                          "未查到现货时明确列为待选，不能据此推断只能委托加工。"
                          +("" if current else "本次设计或清单与测量时不同，行号只作旧版对照，按零件重新核查。"))))
