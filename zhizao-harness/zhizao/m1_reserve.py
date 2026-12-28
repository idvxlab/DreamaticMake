"""Conservative rectangular capacity of a checked assembly, without moving its parts.

The solid worker tests each box against actual components. This layer also
tests the *simultaneous* use of the resulting free space. It never infers a
continuous insertion path, a physical clearance, or containment in a shell.
"""
from collections import defaultdict
from copy import deepcopy
from itertools import combinations
from math import isfinite

from .m1_rules import digest


_EPS=1e-6
_MAX_VISITS=12000
_BOUNDARIES=("min_mm","max_mm","extra_min_mm","extra_max_mm")


def _vec(v):
    return (isinstance(v,(tuple,list)) and len(v)==3 and
            all(type(x) in (float,int) and isfinite(x) for x in v))


def _candidate(box,size,part):
    if not isinstance(box,dict) or not all(_vec(box.get(k)) for k in _BOUNDARIES):
        return None
    if not _vec(part.get("min")) or not _vec(part.get("max")):
        return None
    for i in range(3):
        low,high,left,right=(box[k][i] for k in _BOUNDARIES)
        if (min(left,right)<0 or part["max"][i]<=part["min"][i] or
                abs(high-low-size[i])>_EPS or abs(low+left-part["min"][i])>_EPS or
                abs(high-right-part["max"][i])>_EPS):
            return None
    return {k:list(box[k]) for k in _BOUNDARIES}


def _overlap(a,b):
    # Exact planar contact is not a volume overlap. This is not a tolerance
    # allocation: printer error or engineering margins still need their own check.
    return all(min(x,y)-max(u,v)>_EPS for x,y,u,v in zip(
        a["max_mm"],b["max_mm"],a["min_mm"],b["min_mm"]))


def _pairs(boxes):
    return [(a,b) for a,b in combinations(sorted(boxes),2) if _overlap(boxes[a],boxes[b])]


def _neighbors(pairs):
    adj=defaultdict(set)
    for a,b in pairs:
        adj[a].add(b)
        adj[b].add(a)
    return adj


def _affected(conflicts,sweep):
    # Moving the extra space away from a conflict may create a new one.
    # Expand only along possible overlaps, not to unrelated, faraway parts.
    adj=_neighbors(_pairs(sweep))
    pending=set(_neighbors(conflicts))
    while True:
        more=set().union(*(adj[pid] for pid in pending))-pending
        if not more:
            return sorted(pending)
        pending.update(more)


def _choose(options,required,limit=_MAX_VISITS):
    """Bounded deterministic search. Retain the baseline unless a trial improves it.

    Resolve pairs of promised boxes first, then all other overlaps. Prefer
    changing fewer placements before using the worker's per-part ranking.
    """
    initial={p:v[0] for p,v in options.items()}
    edges=_pairs(initial)
    def cost(pairs,moves,rank):
        return (sum(a in required and b in required for a,b in pairs),len(pairs),moves,rank)
    best,score=initial,cost(edges,0,0)
    order=sorted(options,key=lambda p:(p not in required,len(options[p]),p))
    chosen={}
    visits=0
    def visit(index,penalty):
        nonlocal best,score,visits
        if penalty>=score or visits>=limit:
            return
        if index==len(order):
            best,score=dict(chosen),penalty
            return
        pid=order[index]
        for rank,box in enumerate(options[pid]):
            if visits>=limit:
                return
            visits+=1
            peers=[(pid,q) for q,other in chosen.items() if _overlap(box,other)]
            addition=cost(peers,int(rank!=0),rank)
            next_cost=tuple(x+y for x,y in zip(penalty,addition))
            if next_cost<score:
                chosen[pid]=box
                visit(index+1,next_cost)
                del chosen[pid]
    visit(0,(0,0,0,0))
    return best,visits,visits<limit


def _screen(folder,measured,reservations,*,alternatives=False):
    from . import m1_reserve_solids
    try:
        rows=m1_reserve_solids.screen_many(folder,measured,reservations,alternatives=alternatives)
        return rows if isinstance(rows,dict) else {}
    except (OSError,ValueError,RuntimeError,TimeoutError,TypeError,KeyError,OverflowError):
        # This optional geometric screen must never turn an unexamined box
        # into a positive result, even if a CAD subprocess ran out of time.
        return {}


def inspect(folder,report,slots):
    measured=report["measurements"]
    parts=measured["parts"]
    sizes={s["part"]:s["size"] for s in slots}
    required={s["part"] for s in slots if s.get("require_box")}
    active={s["part"]:s["size"] for s in slots if s["part"] in parts and s["mount"] in parts}
    tests=_screen(folder,measured,active) if active and folder else {}
    rows={}
    options={}
    sweep={}
    for pid,size in sizes.items():
        target=parts.get(pid,{})
        raw=tests.get(pid) or {}
        row=rows[pid]=dict(part=pid,reserved_mm=list(size),status="unknown",tested=0,planned=0,
                           blockers=[],center_blockers=[],best=None,required=pid in required,
                           revision=report["revision"],project=report["project"])
        if (pid not in active or not isinstance(raw,dict) or raw.get("part")!=pid or raw.get("reserved_mm")!=size or
                raw.get("status") not in ("clear","obstructed","oversize","unknown")):
            continue
        tested,planned=raw.get("tested",0),raw.get("planned",0)
        if (type(tested) is not int or type(planned) is not int or not 0<=tested<=planned<=27):
            continue
        row.update(tested=tested,planned=planned)
        if any(not isinstance(raw.get(k,[]),list) or any(not isinstance(p,str) or p not in parts or p==pid
                   for p in raw[k]) for k in ("blockers","center_blockers") if k in raw):
            continue
        for key in ("blockers","center_blockers"):
            row[key]=sorted(set(raw.get(key,[])))
        if raw["status"]=="obstructed" and (not tested or not row["blockers"] or tested!=planned):
            continue
        if raw["status"]=="clear":
            box=_candidate(raw.get("best"),size,target)
            if not tested or not box:
                continue
            options[pid]=[box]
            row["best"]=box
            sweep[pid]=dict(min_mm=[x-d for x,d in zip(target["max"],size)],
                            max_mm=[x+d for x,d in zip(target["min"],size)])
        row["status"]=raw["status"]
    first={pid:v[0] for pid,v in options.items()}
    overlaps=_pairs(first)
    if overlaps:
        affected=_affected(overlaps,sweep)
        extra=_screen(folder,measured,{pid:sizes[pid] for pid in affected},alternatives=True)
        for pid in affected:
            raw=extra.get(pid) or {}
            if (not isinstance(raw,dict) or raw.get("part")!=pid or raw.get("reserved_mm")!=sizes[pid]
                    or raw.get("status")!="clear" or raw.get("complete") is not True
                    or raw.get("tested")!=rows[pid]["planned"] or raw.get("planned")!=rows[pid]["planned"]
                    or not isinstance(raw.get("clear_options"),list)
                    or not 1<=len(raw["clear_options"])<=raw["tested"]):
                continue
            for entry in raw["clear_options"]:
                box=_candidate(entry,sizes[pid],parts[pid])
                if box and box not in options[pid]:
                    options[pid].append(box)
            rows[pid]["tested"]=rows[pid]["planned"]
        # No non-affected box can overlap even the swept union of all the
        # changed options. Bound the search independently for disconnected groups.
        adj=_neighbors(_pairs(sweep))
        pending=set(affected)
        best=dict(first)
        while pending:
            group={min(pending)}
            while more:=(set().union(*(adj[pid] for pid in group)) & pending)-group:
                group.update(more)
            pending.difference_update(group)
            chosen,visits,done=_choose({pid:options[pid] for pid in sorted(group)},required)
            best.update(chosen)
            for pid in group:
                rows[pid].update(options=len(options[pid]),joint_trials=visits,search_capped=not done)
        before,after=_neighbors(overlaps),_neighbors(_pairs(best))
        for pid,box in best.items():
            row=rows[pid]
            row["best"]=box
            if after[pid]:
                row["shared_with"]=sorted(after[pid])
            elif before[pid]:
                row["rebalanced_with"]=sorted(before[pid])
            if box!=first[pid]:
                row["redistributed"]=True
    return list(rows.values())


def tasks(rows):
    """Only an explicit rectangular capacity promise can require redesign."""
    required={r["part"] for r in rows if r.get("required")}
    issues=[]
    for row in rows:
        pid=row["part"]
        if pid not in required:
            continue
        peers=sorted(set(row.get("shared_with",[])) & required)
        if row["status"]=="clear" and not peers:
            continue
        blockers=peers or row["blockers"]
        reason=("与 "+"、".join(peers)+" 重复占用预留空间" if peers else
                "试排的长方体均被 "+"、".join(blockers)+" 挡住" if row["status"]=="obstructed" else
                "当前外形已经超出规定预留" if row["status"]=="oversize" else "尚无完整的同版空间复查")
        issues.append(dict(id="reserve_box/"+pid,parts=[pid,*blockers],name=pid+" 的整块空间待复查",
            summary=pid+" 要求留出完整长方体，"+reason+"。",
            action="保留已承诺的预留和已核实的器件尺寸。先改机内位置、安装朝向或支撑，再复查相邻器件、开口、装入和工具路径。"
                   "不能把有限试排无解当作整机不可行，也不能取消要求来通过检查。"))
    return issues


def key(design,work):
    return digest([design,work.get("visual"),work.get("appearance_preservation"),work.get("decision_pins")])


def compact(rows):
    result=[]
    for r in rows:
        row={k:deepcopy(r[k]) for k in ("part","reserved_mm","status","required","tested","planned","blockers",
               "center_blockers","shared_with","rebalanced_with","redistributed","search_capped") if r.get(k)}
        if r.get("best"):
            row.update({k:[round(x,5) for x in r["best"][k]] for k in ("extra_min_mm","extra_max_mm")})
        result.append(row)
    return result
