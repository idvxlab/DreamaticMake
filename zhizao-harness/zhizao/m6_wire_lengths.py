"""Lower bounds for leads between revision-scoped, world-coordinate part boxes."""
from __future__ import annotations

import math
import re

from .assembly_entry import checked_start
from .m6_isolation import display_lengths, terminal_name
from .m6_wire_plan import branch_links

from .m6_types import check, ident, num, obj, seq


def _box(part):
    bounds = [part.get(k) for k in ("min","max")]
    if (not all(isinstance(v,(tuple,list)) and len(v)==3 and
                all(type(x) in (int,float) and math.isfinite(x) for x in v) for v in bounds)
            or any(a>b for a,b in zip(*bounds))):
        return None
    return bounds


def _gap(a,b,offset=(0,0,0)):
    """Euclidean separation of two boxes with the first translated by offset."""
    return math.hypot(*(max(0,lo+d-end,start-hi-d) for lo,hi,start,end,d in zip(*a,*b,offset)))


def distance(a,b,measured):
    left,right = _box(measured.get(a,{})),_box(measured.get(b,{}))
    return _gap(left,right) if left and right else None


def _moves(receipt):
    """Only use checked placements. Tool paths and uninstalled neighbours are irrelevant."""
    sequence = receipt.get("sequence") or {}
    if sequence.get("status")!="ordered":
        return
    passed = {c["id"] for c in receipt.get("checks",[]) if c["status"]=="pass"}
    if "motion/sequence" not in passed:
        return
    approved = {"insert"+str(i):r for i,r in enumerate(receipt.get("spec",{}).get("insertions",[]))}
    paths = {r["id"]:r for r in sequence.get("paths",[]) if r["id"] in approved
             and "motion/"+r["id"] in passed
             and isinstance(r.get("from"),(list,tuple)) and len(r["from"])==3
             and all(type(d) in (int,float) and math.isfinite(d) for d in r["from"])
             and all(approved[r["id"]].get(k)==r.get(k) for k in ("part","from","against"))}
    groups=sequence.get("subassemblies",[])
    roots={g["root"]:g for g in groups}
    # Local mounting of a child and common placement of its preassembly are
    # separate moves. Never use a global installed list for a local step.
    for group in [sequence,*groups]:
        prior=set()
        for step in group.get("steps",[]):
            keys=step.get("paths",[])
            if step.get("action")!="place":
                continue
            common=roots.get(step["part"]) if group is sequence else None
            installed=set(step.get("installed",[]))
            if installed!=prior:
                break
            prior.update(common["parts"] if common else [step["part"]])
            if not keys or not all(k in paths for k in keys):
                continue
            moving={paths[k]["part"] for k in keys}
            if moving & installed or step["part"] not in moving:
                continue
            if common:
                # Equal offsets alone are not proof that these parts travel as a unit.
                local=[k for k in common["local"] if k.startswith("insert")]
                if (set(keys)!=set(common["paths"]) or moving!=set(common["parts"])
                        or len(keys)!=len(moving) or len({tuple(paths[k]["from"]) for k in keys})!=1
                        or not all(k in paths for k in local)
                        or {paths[k]["part"] for k in local}!=moving-{common["root"]}
                        or len({frozenset(paths[k]["against"]) for k in keys})!=1):
                    continue
            elif len(moving)!=1:
                continue
            if group is not sequence and (not set(keys)<=set(group["local"])
                                          or not (moving|installed)<=set(group["parts"])):
                continue
            start=checked_start(receipt,step,moving,paths[keys[0]]["from"])
            if "entry" in step and start is None:
                continue
            for k in keys:
                path=paths[k]
                # The box gap is convex on each leg. Include the elbow even
                # if it is farther from the connector than either endpoint.
                for offset in ([start,path["from"]] if start else [path["from"]]):
                    yield k,path["part"],offset,moving,installed,keys if common else [k],common


def _prewired(a,b,measured,moves,closed):
    if closed is None:
        return None,None,None
    maximum=path_id=placement=None
    for key,part,offset,moving,installed,keys,common in moves:
        if part not in (a,b):
            continue
        other=b if part==a else a
        if other in moving:
            # Both endpoints move with the same checked rigid subassembly.
            bound=closed
        elif other in installed:
            # Distance to a translated box is convex along a straight path.
            # The maximum is at one of its two ends.
            start=_gap(_box(measured[part]),_box(measured[other]),offset)
            bound=max(closed,start)
        else:
            continue
        if maximum is None or bound>maximum or (bound==maximum and not placement and other in installed):
            maximum,path_id=bound,key
            placement=None if other in moving else {
                "path":key,"path_ids":list(keys),"moving_part":part,"fixed_part":other,
                "group_root":common["root"] if common else None,"moving_parts":sorted(moving),
                "offset_mm":list(offset),"start_lower_bound_mm":start,"lower_bound_mm":bound,
                "condition":"仅当两端预先接好，且沿该路径装入时适用。"}
    return maximum,path_id,placement


def _route(row,modeled,declared):
    start,end=row["from"],row["to"]
    via=[ident(p) for p in seq(row.get("via",[]),8,"配线中继")]
    ids=[start.split(".")[0],*via,end.split(".")[0]]
    if via and (len(set(ids))!=len(ids) or not set(via)<=modeled):
        raise ValueError("配线中继须为已建模的不同零件，不能重复两端或中途节点")
    if via and ("length_mm" in row or declared is not None):
        raise ValueError("有中继时请删除整线长度，按相邻节点填写 segment_lengths_mm")
    if "segment_lengths_mm" in row:
        if not via:
            raise ValueError("直连请用 length_mm，分段长度须对应 via 中继")
        lengths=seq(row["segment_lengths_mm"],len(via)+1,"配线各段长度",len(via)+1)
    elif via:
        lengths=[None]*(len(via)+1)
    else:
        if "length_mm" in row and declared is not None:
            raise ValueError("同一条线只在 wires 或 wire_routes 中填写一次长度")
        lengths=[row.get("length_mm",declared)]
    nodes=[start,*via,end]
    for source,target,length in zip(nodes,nodes[1:],lengths):
        if length is not None:
            num(length,"导线长度 mm",0.01,100000)
        yield source,target,length


def _route_error(number,pair,pairs,override):
    """Show legal network IDs, without guessing a replacement or copying arbitrary route text."""
    prefix=f"wire_routes 第 {number} 项"
    if not all(isinstance(v,str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}\.[A-Za-z][A-Za-z0-9_]{0,47}",v)
               for v in pair):
        return prefix+"的 from 和 to 均须填写接线表中的 零件ID.端口ID。"
    start,end=pair
    prefix+=f"（{start} → {end}）"
    if pair in override:
        return prefix+"重复引用同一条线。每条配线只声明一次。"
    if (end,start) in pairs:
        return prefix+f"与接线表方向相反。接线表记录为 {end} → {start}。"
    targets=sorted(b for a,b in pairs if a==start)
    sources=sorted(a for a,b in pairs if b==end)
    options=[]
    for label,values in (("同一起点可接的终点",targets),("同一终点可接的起点",sources)):
        if values:
            options.append(label+"有 "+"、".join(values[:3])+(" 等" if len(values)>3 else "")+"。")
    return (prefix+"未匹配已有导线或控制信号。"+"".join(options)+
            "请按接线表方向填写内部端口 ID，板上丝印须另行核对。")


def evaluate(report,circuit,signals,routes,checks):
    """Expand declared routes only. A logical edge is no proof of a particular splice."""
    measured=report["measurements"]["parts"]
    modeled={p["id"] for p in report["design"]["parts"]}
    moves=list(_moves(report.get("motion") or {}))
    links=[("power",i,w["from"],w["to"],w.get("length_mm")) for i,w in enumerate(circuit["wires"])]
    links.extend(("signal",i,a,b,None) for i,(a,b) in enumerate(signals))
    pairs={(a,b) for _,_,a,b,_ in links}
    override={}
    for number,r in enumerate(seq(routes,112,"wire_routes 配线"),1):
        obj(r,"from to via length_mm segment_lengths_mm","配线")
        pair=(r.get("from"),r.get("to"))
        if not all(isinstance(v,str) for v in pair) or pair not in pairs or pair in override:
            raise ValueError(_route_error(number,pair,pairs,override))
        override[pair]=r
    taps=branch_links(circuit)
    rows=[]
    for kind,index,start,end,declared in links:
        route=override.get((start,end),{"from":start,"to":end})
        segments=list(_route(route,modeled,declared))
        branch=taps.get((start,end)) if kind=="power" else None
        if branch:
            # The netlist points at a load port. Its box cannot locate the
            # tap on the harness. Explicit intermediary boxes remain useful.
            circuit["wires"][index]["distance_lower_bound_mm"]=None
        for segment,(source,target,length) in enumerate(segments):
            if branch and any(x.split(".")[0]==branch["target"] for x in (source,target)):
                # With relays only the leg ending at the unspecified tap is
                # unlocatable. The capacitor-to-relay span is still measurable.
                rows.append({"kind":kind,"index":index,"segment":segment,"segments":len(segments),
                             "from":source,"to":target,"length_mm":length,"closed_lower_bound_mm":None,
                             "prewired_lower_bound_mm":None,"path":None,"status":"branch_unlocated",
                             "branch":branch})
                continue
            a,b=source.split(".")[0],target.split(".")[0]
            closed=distance(a,b,measured)
            prewired,path,placement=_prewired(a,b,measured,moves,closed)
            if closed is None:
                status="missing_geometry"
            elif length is None:
                status="needs_length"
            elif length+1e-6<closed:
                status="too_short"
            elif prewired is not None and length+1e-6<prewired:
                status="prewire_short"
            else:
                status="unverified"
            rows.append({"kind":kind,"index":index,"segment":segment,"segments":len(segments),
                         "from":source,"to":target,"length_mm":length,"closed_lower_bound_mm":closed,
                         "prewired_lower_bound_mm":prewired,"path":path,"status":status})
            if placement:
                rows[-1]["placement"]=placement
            if length is None and not _increases(rows[-1]):
                continue
            key=("wire/" if kind=="power" else "signal_wire/")+str(index)
            if len(segments)>1:
                key+=f"/{segment}"
            detail=(f"未给线长。若预先接好沿 {path} 装入，包络净距下限 {_mm(prewired)} mm，"
                    "另留端接、弯折和拆装余量。" if length is None else
                    f"已给长度 {length:g} mm，低于合盖包络净距 {closed:g} mm。" if status=="too_short" else
                    f"若预先接好沿 {path} 装入，已给 {length:g} mm 短于所需下限 {prewired:g} mm。"
                    "调整线长或明确中途插接步骤。" if status=="prewire_short" else
                    "缺少两端同版包络，无法核算长度。" if status=="missing_geometry" else
                    "只核对包络净距，实际端子、走线、弯折、剥线和插拔余量需另核。")
            label=f"{terminal_name(circuit,source)} 至 {terminal_name(circuit,target)} 走线"
            check(checks,key,label,False if status=="too_short" else None,
                  detail,[a,b],prewired if status in ("prewire_short","needs_length") else closed,"mm")
    return rows


def _mm(value):
    return "未核" if value is None else f"{math.ceil(value*10-1e-8)/10:g}"


def _increases(row):
    return bool(row.get("placement") and
                row["prewired_lower_bound_mm"]>row["closed_lower_bound_mm"]+1e-6)


def _notes(rows,path_ids=None,*,purchase=False):
    if isinstance(path_ids,str):
        path_ids=[path_ids]
    selected=set(path_ids) if path_ids is not None else None
    groups={}
    for row in rows:
        if not _increases(row):
            continue
        p=row["placement"]
        if selected is not None and selected.isdisjoint(p["path_ids"]):
            continue
        qty=_mm(p["lower_bound_mm"])
        key=(p["path"],p["moving_part"],p["group_root"],qty,row["status"])
        label=f"{row['from']} → {row['to']}"
        labels,_=groups.setdefault(key,([],p))
        if label not in labels:
            labels.append(label)
    notes=[]
    for (path,moving,root,qty,status),(labels,p) in groups.items():
        target=f"{moving} 随 {root} 组合件" if root and root!=moving else (
            f"{moving} 组合件" if root else moving)
        origin=""
        if not purchase:
            delta="、".join(f"{axis} {d:+g} mm" for axis,d in zip("XYZ",p["offset_mm"]) if d)
            origin=f"（{path}，核算位置相对终位 {delta}）"
        unit="每根线的" if len(labels)>1 else ""
        caution={"prewire_short":"给定长度不够预接装入，先改线长或核实分步插接。",
                 "too_short":"给定长度连合盖净距也不够，须修改。"}.get(status,"")
        notes.append(f"若两端已预接，{target} 装入时{origin}，{'、'.join(labels)}，{unit}包络净距下限为 {qty} mm。"
                     +caution+("另留端接、弯折和拆装余量。" if not purchase else ""))
    return notes


def placement_notes(circuit,path_ids=None):
    """A group can be requested by its root path or any of its member paths."""
    return _notes(display_lengths(circuit,str),path_ids)


def annotate_purchase(circuit,buy):
    """Attach circuit-span reminders only to explicitly associated leads, never as SKU criteria."""
    from .m2_requirements import normalize_name
    leads={}
    for row in buy:
        row.pop("wire_notes",None)
        labels=[*row.get("criteria",[]),*(s["value"] for s in row.get("requirements",[]))]
        if row.get("part") and any(normalize_name(t)=="prewired" for t in labels):
            leads.setdefault(row["part"],[]).append(row["line"])
    pins={}
    names={row["line"]:row["name"] for row in buy}
    for point in circuit.get("isolation",{}).get("points",[]):
        if point.get("bound") and names.get(point["line"])==point.get("name"):
            for pin in point["pins"]:
                pins[f"{point['part']}.{pin}"]=point["line"]
    by_line={}
    for row in circuit.get("wire_lengths",[]):
        if not _increases(row):
            continue
        lines=set()
        for endpoint in (row["from"],row["to"]):
            if endpoint in pins:
                lines.add(pins[endpoint])
            owners=leads.get(endpoint.split(".")[0],[])
            if len(owners)==1:
                lines.add(owners[0])
        if lines:
            shown={**row,**{k:terminal_name(circuit,row[k]) for k in ("from","to")}}
            for line in lines:
                by_line.setdefault(line,[]).append(shown)
    for row in buy:
        if rows:=by_line.get(row["line"]):
            row["wire_notes"]=[*_notes(rows,purchase=True),
                "以上按两端包络计算，不代表单件引线长度。按实物线束另留端接、弯折和拆装余量。"]


def guide(rows):
    if not rows:
        return []
    verdict={"missing_geometry":"缺少端点模型","needs_length":"补线长","too_short":"合盖仍过短，须修改",
             "branch_unlocated":"仅为逻辑并联，须实测分支位置和线长",
             "prewire_short":"预接可能过短，核对插接步骤","unverified":"核对走线余量"}
    out=["", "### 线长下限（mm）","",
         "按本版装配包络计算净距，下限向上取整到 0.1 mm。装入值仅适用于已预接并按对应路径移动的情况。"
         "未声明中继时只能看逻辑两端，不能按此截取支线。另留端子、剥线、弯曲、活动和拆装余量。",
         "", "|两端|给定线长|合盖下限|预接装入下限|装入路径|核对项|","|---|---|---|---|---|---|"]
    for row in rows:
        length=row["length_mm"]
        out.append(f"|{row['from']} → {row['to']}|{length if length is not None else '未给'}|"
                   f"{_mm(row['closed_lower_bound_mm'])}|{_mm(row['prewired_lower_bound_mm'])}|"
                   f"{row['path'] or '—'}|{verdict[row['status']]}|")
    if notes:=_notes(rows):
        out.extend(["","仅在两端先接好再装入时核对以下跨度。若到位后再接，先确认能触及端子。",""])
        out.extend("- "+note for note in notes)
    return out
