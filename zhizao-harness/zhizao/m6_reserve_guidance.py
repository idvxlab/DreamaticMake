"""Bounded operator guidance for the current assembly's static reserve checks."""
from math import isfinite

from .m2_purchase import plain


def _vector(values):
    return (isinstance(values,list) and len(values)==3
            and all(type(v) in (float,int) and isfinite(v) for v in values))


def _mm(value):
    return "<0.001" if 0<value<.001 else f"{value:.3f}".rstrip("0").rstrip(".")


def _note(row,slot,names):
    def labels(key):
        return "、".join(names[pid] for pid in row.get(key,[]))

    if row.get("shared_with"):
        return (f"与{labels('shared_with')}的预留重叠，同一处空间不能重复计算。"
                "把相关器件和插头一起摆入，量清间距后再定支架。")
    if row["status"]=="obstructed":
        who=f"，涉及{labels('blockers')}" if row["blockers"] else ""
        result="唯一试过的分配有遮挡" if row["tested"]==1 else f"试过的 {row['tested']} 种分配均有遮挡"
        return (f"{result}{who}。"
                "对照实际凸起和凹槽试摆，必要时调整支架后重查。")
    if row["status"]=="oversize":
        actual=slot.get("step_mm")
        excess=[f"{axis} 方向超出 {_mm(a-b)} mm" for axis,a,b in zip("XYZ",actual,row["reserved_mm"])
                if a>b] if _vector(actual) else []
        return "当前模型"+("、".join(excess) or "超出预留")+"。核对实物尺寸，重排安装件和出线后重查。"
    if row["status"]=="unknown":
        missing=[p for p in (row["part"],slot["mount"]) if p not in names]
        if missing:
            return "尚未确认预留空间。先补齐本版模型中的 "+"、".join(missing)+"，再复查布局。"
        return "尚未确认预留空间。先核对本版模型和实物外形，再试摆并量取周围间距。"
    if row.get("rebalanced_with"):
        lead=f"重新分配后，已与{labels('rebalanced_with')}的预留错开。"
    elif row["center_blockers"]:
        lead=f"居中分配会与{labels('center_blockers')}重叠。"
    else:
        lead=""
    best=row["best"]
    sides=[f"{sign}{axis} {_mm(amount)} mm" for i,axis in enumerate("XYZ")
           for sign,key in (("−","extra_min_mm"),("+","extra_max_mm"))
           if (amount:=best[key][i])>1e-6]
    if not sides:
        return lead+"按当前模型外形试排未见重叠，没有额外余量。核对公差后试装。"
    return lead+"一种未见重叠的分配为 "+"、".join(sides)+"。"


def records(report):
    """Keep the operator packet small and leave legacy packets byte-compatible."""
    integration=report.get("integration") or {}
    checks=integration.get("reserve_checks")
    if not checks:
        return []
    project,revision=report["project"],report["revision"]
    if (integration.get("project")!=project or type(integration.get("revision")) is not int
            or integration["revision"]!=revision):
        raise ValueError("预留空间复核与布局报告项目或版号不一致")
    slots={s["part"]:s for s in integration["slots"]}
    names={p["id"]:" ".join(plain(p["name"]).split())+f"（{p['id']}）" for p in report["design"]["parts"]}
    rows=[]
    seen=set()
    for entry in checks:
        pid=entry["part"]
        size=entry.get("reserved_mm")
        if (entry.get("project")!=project or type(entry.get("revision")) is not int
                or entry["revision"]!=revision or pid not in slots or pid in seen
                or not _vector(size) or min(size)<=0 or size!=slots[pid]["size"]):
            raise ValueError("预留空间复核与本版项目、器件或预留尺寸不一致")
        seen.add(pid)
        status=entry["status"]
        if status!="unknown" and (pid not in names or slots[pid]["mount"] not in names):
            raise ValueError("预留空间复核缺少对应的器件或安装件模型")
        tested,planned=entry["tested"],entry["planned"]
        if (status not in ("clear","obstructed","oversize","unknown") or type(tested) is not int or
                type(planned) is not int or not 0<=tested<=planned or
                status in ("clear","obstructed") and not tested or status=="obstructed" and tested!=planned):
            raise ValueError("预留空间复核状态与试排数量不一致")
        row=dict(project=project,revision=revision,part=pid,name=names.get(pid,pid),
                 status=status,reserved_mm=size,tested=tested,planned=planned)
        for key in ("blockers","center_blockers","shared_with","rebalanced_with"):
            ids=entry.get(key,[])
            if (not isinstance(ids,list) or any(q==pid or q not in names for q in ids)
                    or ids and key in ("shared_with","rebalanced_with")
                    and (status!="clear" or any(q not in slots for q in ids))):
                raise ValueError("预留空间复核引用了无效零件")
            if ids or key in ("blockers","center_blockers"):
                row[key]=list(dict.fromkeys(ids))
        if status=="clear":
            best=entry.get("best")
            keys=("min_mm","max_mm","extra_min_mm","extra_max_mm")
            if (not isinstance(best,dict) or not all(_vector(best.get(k)) for k in keys)
                    or min(best["extra_min_mm"]+best["extra_max_mm"])<0
                    or any(abs(hi-lo-w)>1e-5 for lo,hi,w in zip(best["min_mm"],best["max_mm"],size))):
                raise ValueError("预留空间复核缺少有效的余量分配")
            row["best"]={k:best[k] for k in keys}
        row["note"]=_note(row,slots[pid],names)
        rows.append(row)
    return rows
