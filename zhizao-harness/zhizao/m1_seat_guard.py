"""Retain measured head-support defects across retries, independent of mate ordinals.

Inputs are host work state and checker-produced engineering reports. A purchase
requirement can change a digital design, never establish a physical fit.
"""
from copy import deepcopy
import math

from .m1_rules import EPS_MM as EPS, digest

def _bill_hash(items):
    from .m1_integration import _bill_hash as fingerprint
    return fingerprint(items)


_DIMENSIONS=("diameter_mm","length_mm","head_diameter_mm","head_height_mm")
_RISK={("step_plane_ring","overhang"),("step_plane_ring","neighbor"),("bore_profile","undersize")}


def _groups(report):
    return [g for g in ((report.get("systems") or {}).get("fasteners") or {}).get("groups",[])
            if g.get("head") and g.get("other") and g.get("kind") not in (None,"other")]


def _key(g):
    return (g["head"],g["other"],g["axis"])


def _known(group):
    return (group.get("head_processing",{}).get("status")=="fail" or
            group.get("stock_limits",{}).get("status")=="fail" or
            any((s.get("method"),s.get("reason")) in _RISK
                for h in group.get("holes",[]) for s in [h.get("head_seat") or {}]))


def _centers(groups):
    """A duplicate declaration of the same bore cannot cover a missing hole."""
    return sorted({tuple(round(v,5) for v in h["center"])
                   for g in groups for h in g.get("holes",[]) if len(h.get("center",[]))==3})


def _geometry(report,pid):
    # A changed name, colour or spelling of the CAD program is not a geometry
    # change. Preserve measured hole locations while the bore set is unchanged.
    part=report.get("measurements",{}).get("parts",{}).get(pid,{})
    return digest(sorted(digest(c) for c in part.get("cylinders",[])))


def _context(work,report):
    project=report.get("project")
    base=work.get("revision")
    return bool(project and type(base) is int and type(report.get("revision")) is int and
                project==(work.get("project") or project) and
                project==work.get("seat_guard",{}).get("project",project) and
                (report["revision"]==base or
                 report["revision"]==base+1 and report.get("base")==base))


def inherit(work,prior):
    """Copy only a continuing task's host records, never a planner's draft."""
    prior=prior or {}
    old=prior.get("seat_guard") or {}
    if (not old.get("groups") or not old.get("project") or
            old["project"]!=(prior.get("project") or old["project"]) or
            old["project"]!=(work.get("project") or old["project"]) or
            old.get("base")!=prior.get("revision") or old.get("base")!=work.get("revision")):
        return
    target=work.setdefault("seat_guard",dict(project=old["project"],base=old["base"],groups={}))
    if (target["project"],target["base"])==(old["project"],old["base"]):
        for key,row in old["groups"].items():
            # A referenced draft restored just before this call may itself
            # have changed the values from the first unsuccessful attempt.
            target["groups"][key]=deepcopy(row)


def remember(work,report):
    """Capture proven deficits and every mounting group sharing their stock."""
    if not report or not _context(work,report):
        return
    groups=_groups(report)
    risks=[g for g in groups if _known(g)]
    if not risks:
        return
    scope=work.setdefault("seat_guard",dict(project=report["project"],base=work["revision"],groups={}))
    lines={g["line"] for g in risks if g.get("line")}
    targets={_key(g) for g in groups if _known(g) or g.get("line") in lines}
    for key in sorted(targets):
        rows=[g for g in groups if _key(g)==key]
        fields=("kind","name",*_DIMENSIONS)
        record=dict(key=list(key),count=sum(g["count"] for g in rows),
                    centers=[list(c) for c in _centers(rows)],geometry=_geometry(report,key[0]),
                    specs=[{k:g[k] for k in fields if k in g} for g in rows],
                    processed=any(g.get("head_processing") for g in rows),
                    stock_fields=[k for k in ("diameter","height") if any(
                        g.get("stock_limits",{}).get(k) for g in rows)],
                    bound=any(g.get("bom",{}).get("bound") for g in rows))
        # The latest attempt must not replace a baseline with its own relaxed
        # declaration. A later deficit on another part is an additional duty.
        scope["groups"].setdefault(digest(key),record)


def _metric(record,rows):
    holes=[h for g in rows for h in g.get("holes",[])]
    if (len(holes)!=record["count"] or len(_centers(rows))!=len(holes)
            or any(len(g.get("holes",[]))!=g["count"] for g in rows)):
        return
    values=[]
    for h in holes:
        s=h.get("head_seat") or {}
        if s.get("method")!="step_plane_ring":
            return
        if s.get("status")=="pass" and not s.get("reason"):
            values.append(0.)
            continue
        field={"overhang":"edge_margin_mm","neighbor":"neighbor_margin_mm"}.get(s.get("reason"))
        v=s.get(field)
        if not field or type(v) not in (float,int) or not math.isfinite(v) or v>=-EPS:
            return
        values.append(-v)
    if sum(values)>0:
        return dict(key="head_seat/"+digest([record["key"],record["count"]]),
                    value=round(sum(values),6),unit="mm")


def _processed(g,item):
    from .m2_processing import head_diameter
    limits=head_diameter(item)
    if not limits:
        return None
    low,high=limits["min_mm"],limits["max_mm"]
    if (limits["basis"] not in ("design","user") or not 0<low<=high or
            abs(g["head_diameter_mm"]-high)>EPS):
        return False
    for hole in g["holes"]:
        seat=hole["head_seat"]
        if (low<=seat["bore_diameter_mm"]+EPS or abs(seat["head_diameter_mm"]-high)>EPS
                or min(seat["edge_margin_mm"],seat.get("neighbor_margin_mm",math.inf)) < -EPS):
            return False
    return True


def _stock(record,g,items):
    from .m6_fasteners import _bom_dimensions, _head_advice
    from . import m6_stock_limits
    bom=g.get("bom") or {}
    line=g.get("line")
    if not record["bound"] and not items and not line:
        return any(all(g.get(k)==v for k,v in spec.items()) for spec in record["specs"])
    if (not bom.get("bound") or not line or not 1<=line<=len(items)
            or items[line-1].get("name")!=g.get("name") or bom.get("conflict")
            or bom.get("head_conflicts") or bom.get("errors") or bom.get("issues")
            or not bom.get("count") or bom["count"]<bom["needed"]):
        return False
    item=items[line-1]
    errors,issues,nominals=_bom_dimensions(item,g)
    if errors or issues or nominals!=bom.get("nominals") or _head_advice(item,g,nominals):
        return False
    # Exact, explicit requirements are the digital target only. In particular
    # neither model-written trial prose nor a title proves the new head size.
    justified={r["field"] for r in nominals
               if r.get("basis") in ("user","design") and r.get("field") in _DIMENSIONS
               and r["field"] in g and abs(r["mm"]-g[r["field"]])<=EPS}
    direct=m6_stock_limits.check(g,item)
    if direct!=g.get("stock_limits") or direct and direct["status"]!="pass":
        return False
    if direct:
        justified.update("head_"+field+"_mm" for field in ("diameter","height") if direct.get(field))
    processed=_processed(g,item)
    if processed is False:
        return False
    if processed:
        justified.add("head_diameter_mm")
    elif record.get("processed") and "head_diameter_mm" not in justified:
        return False
    if any("head_"+field+"_mm" not in justified for field in record.get("stock_fields",[])):
        return False
    for old in record["specs"]:
        changed={k for k in _DIMENSIONS if k in old and (k not in g or abs(old[k]-g[k])>EPS)}
        if old.get("kind")!=g.get("kind") or (old.get("name")!=g.get("name") and not processed):
            changed.update(_DIMENSIONS)
        if changed<=justified:
            return True
    return False


def _reason(record,rows,report,items):
    if not rows or sum(g["count"] for g in rows)<record["count"]:
        return "原孔组被移除、改作其他用途或减少了孔数"
    centers=_centers(rows)
    if (len(centers)!=sum(g["count"] for g in rows) or
            (_geometry(report,record["key"][0])==record["geometry"] and
             not set(map(tuple,record["centers"]))<=set(centers))):
        return "原配合孔尚未逐一重新核实，重复声明同一孔不能替代遗漏孔"
    for g in rows:
        if errors:=(g.get("head_processing",{}).get("errors") or g.get("stock_limits",{}).get("errors")):
            return errors[0]
    if any(_known(g) for g in rows):
        return "按本版头径复核后承托范围仍不足"
    if any(len(g.get("holes",[]))!=g["count"] or
           any((s:=h.get("head_seat") or {}).get("method")!="step_plane_ring" or
               s.get("status")!="pass" or s.get("reason") or h.get("status")!="pass"
               for h in g.get("holes",[])) for g in rows):
        return "原有承面风险缺少本版逐孔通过证据，垫片厚度或未核实的承面不能消除风险"
    for g in rows:
        if not _stock(record,g,items):
            return "紧固件未对应当前清单或变更规格缺少明确依据"
        unlisted=not record["bound"] and not items and not g.get("line")
        if g.get("status")!="pass" and not (unlisted and not g.get("errors")):
            return "同组紧固件的规格、数量或装配检查仍未通过"
    return ""


def _stamp(scope,report,items):
    return dict(project=report["project"],revision=report["revision"],base=scope["base"],
                bill_hash=_bill_hash(items),scope=digest(scope["groups"]),
                evidence=digest([_groups(report),report.get("motion",{}).get("source_sha256")]))


def pending(work,report,*,items=None):
    """Read-only release gate. Optionally compare the actual outgoing bill too."""
    scope=work.get("seat_guard") or {}
    if not scope.get("groups"):
        if report.get("seat_guard"):
            return [dict(id="head_seat/receipt",parts=[],name="原承面检查记录缺失",
                         summary="候选引用的原孔组复核记录缺失，不可直接试制。",
                         action="恢复原工作记录，按当前装配和清单重新构建。")]
        # A legacy checked candidate may predate the guard.
        local=dict(work)
        local.pop("seat_guard",None)
        remember(local,report)
        scope=local.get("seat_guard") or {}
        if not scope.get("groups"):
            return []
    current=work.get("source_items") or []
    stale=(not _context(work,report) or report.get("revision")!=work["revision"]+1 or
           scope.get("base")!=work["revision"] or report.get("seat_guard")!=_stamp(scope,report,current)
           or items is not None and _bill_hash(items)!=_bill_hash(current))
    groups=_groups(report)
    tasks=[]
    for key,record in scope["groups"].items():
        rows=[g for g in groups if _key(g)==tuple(record["key"])]
        reason=("候选版、承面证据或采购清单已变化，需重新构建" if stale else
                _reason(record,rows,report,current))
        if not reason:
            continue
        head,other,_=record["key"]
        matched=next((g for g in rows if _known(g)),None)
        task=dict(id="head_seat/"+(str(matched["mate"]) if matched else key),
                  parts=sorted([head,other]),name=f"{head} 的螺钉头承面需重新检查",
                  summary=f"{head} 与 {other} 的 {record['count']} 孔连接，{reason}。不可直接试制。",
                  action="复核原孔组和所有共用规格的孔。调整支承或有依据地更换紧固件，"
                         "在对应清单行 specs 中列明变更后的设计尺寸，重新检查承面、咬入和工具通道。")
        if not stale and (metric:=_metric(record,rows)):
            task["metric"]=metric
            task["summary"]+=f" 合计悬出或跨孔 {metric['value']:g} mm。"
        tasks.append(task)
    return tasks


def review(work,report,active=None):
    """Call after the host has measured the candidate and before it is staged."""
    if active and active.get("revision")==work.get("revision"):
        remember(work,active)
    remember(work,report)
    scope=work.get("seat_guard") or {}
    if scope.get("groups"):
        report["seat_guard"]=_stamp(scope,report,work.get("source_items") or [])
    return pending(work,report)
