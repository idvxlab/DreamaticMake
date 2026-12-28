"""Compare checked layouts of one assembly without making their evidence interchangeable."""
from copy import deepcopy
import json
import math

from . import m1_completion, m1_integration as layout, m1_head_options, visual_input
from .m1_rules import digest

EPS=1e-6
_ERRORS=(KeyError,IndexError,TypeError,ValueError,RuntimeError,OSError,ArithmeticError)


def scope(work,state):
    """Changes to requirements or sourcing end a comparison, even on the same revision."""
    from .m1 import _bill_version
    keys=("project","revision","requests","order_id","source_items","built_pins","decision_pins",
          "checker_revision","passages","visual","motion_preservation","appearance_preservation",
          "team_bindings","selected","repair_scope","seat_guard","offline")
    return digest([{k:work.get(k) for k in keys},state.get("facts"),_bill_version(state),
                   layout.snapshot(dict(work,layout=None))])


def _same_plane(a,b):
    return (a.get("status")==b.get("status")=="measured" and a["mount"]==b["mount"]
            and a["part"]==b["part"] and math.dist(a["normal"],b["normal"])<=EPS
            and abs(a["gap_mm"]-b["gap_mm"])<=EPS
            and abs(a["reference_area_mm2"]-b["reference_area_mm2"])<=EPS)


def dimensions(report):
    """Use measured quantities only. No overall score and no credit for unknowns."""
    result=[]
    for row in report["passage_checks"]:
        seat=row.get("reference_seat") or {}
        if (seat.get("status")!="measured" or seat["assembly_sha256"]!=row["assembly_sha256"]
                or seat["part"]!=row["part"] or row["status"]!="pass"):
            return []
        item=dict(part=row["part"],mount=seat["mount"],id=row["id"],section_mm=row["section_mm"],
                  clearance_mm=row["nearest_other_mm"],area_mm2=seat["area_mm2"],gap_mm=seat["gap_mm"],
                  part_clearance_mm=row["candidate_clearance_mm"])
        if not all(type(item[k]) in (int,float) and math.isfinite(item[k]) and item[k]>=0
                   for k in ("clearance_mm","area_mm2","gap_mm","part_clearance_mm")):
            return []
        old=row.get("baseline_seat") or {}
        if old.get("revision")==report["base"] and _same_plane(seat,old):
            item["baseline_area_mm2"]=old["area_mm2"]
        result.append(item)
    return result


def _constraints(report):
    d=report["design"]
    motion=d["motion"]
    slots=report["integration"]["layout"]
    hard={k:d.get(k) for k in ("rules","mates","systems","visual","passages")}
    hard["motion"]={k:motion.get(k) for k in ("samples","period_s","joints")}
    hard["parts"]=sorted((p["id"],p["color"]) for p in d["parts"])
    # A local comparison must not silently choose between different mechanisms.
    local={v for m in dimensions(report) for v in (m["part"],m["mount"])}
    hard["other_parts"]={p["id"]:[p["code"],p["offset"],p.get("rotation",[0,0,0])]
                         for p in d["parts"] if p["id"] not in local}
    hard["fits"]=[{k:v for k,v in s.items() if k!="access"} for key in ("slots","supplies")
                  for s in slots.get(key,[])]
    hard["checks"]=sorted((c["id"],c["status"]) for c in report["checks"])
    hard["locks"]=[(t.get("project"),t.get("revision"),t.get("release"),t.get("color"),t.get("status"))
                   for t in (report["appearance"]["preservation"],report["motion_preservation"])]
    return digest(hard)


def _covers(path,candidate,before,after):
    """Keep each checked volume in place or translate it with its subject."""
    if path["part"]!=candidate["part"] or not set(path["against"])<=set(candidate["against"]):
        return False
    part=path["part"]
    a,b=before[part],after[part]
    if a.get("rotation",[0]*3)!=b.get("rotation",[0]*3):
        return False
    if "from" in path:
        # The swept solid starts at a displacement from its final pose.
        # A longer vector can only cover the original stroke on the same ray.
        u,v=path["from"],candidate["from"]
        scale=math.hypot(*u)/math.hypot(*v) if any(v) else 0
        return 0<scale<=1+1e-12 and math.dist(u,[x*scale for x in v])<=EPS
    if (candidate["radius"]+EPS<path["radius"] or candidate["length"]+EPS<path["length"]
            or candidate.get("inner_radius",0)>path.get("inner_radius",0)+EPS
            or math.dist(path["axis"],candidate["axis"])*path["length"]>EPS):
        return False
    moved=[x+y-z for x,y,z in zip(path["at"],b["offset"],a["offset"])]
    return min(math.dist(candidate["at"],p) for p in (path["at"],moved))<=EPS


def _paths_covered(old,new,before,after):
    # A wide tool may cover several narrower ones, but only one visit each.
    # Reassign ambiguous matches instead of relying on declaration order.
    edges=[[i for i,c in enumerate(new) if _covers(path,c,before,after)] for path in old]
    used={}
    def assign(row,seen):
        for i in edges[row]:
            if i in seen:
                continue
            seen.add(i)
            if i not in used or assign(used[i],seen):
                used[i]=row
                return True
        return False
    return all(assign(row,set()) for row in range(len(old)))


def _allowed(old,new):
    """Never prefer a design that loses a required assembly operation."""
    try:
        m1_completion.protect_repair(old["design"],new["design"])
    except ValueError:
        return False
    a,b=old["design"],new["design"]
    before,after=({p["id"]:p for p in design["parts"]} for design in (a,b))
    return all(_paths_covered(a["motion"][k],b["motion"][k],before,after)
               for k in ("insertions","tools"))


def compare(first,second):
    """Compare two verified candidates. Absolute support gap is a condition, not an objective."""
    left,right=dimensions(first),dimensions(second)
    if (not left or not right or len(left)!=len(right) or _constraints(first)!=_constraints(second)
            or not all(a["id"]==b["id"] and _same_plane(a["reference_seat"],b["reference_seat"])
                       for a,b in zip(first["passage_checks"],second["passage_checks"]))):
        return "incompatible"
    old_ok,new_ok=_allowed(second,first),_allowed(first,second)
    delta=[a[k]-b[k] for a,b in zip(left,right) for k in ("area_mm2","clearance_mm","part_clearance_mm")]
    if min(delta)>=-EPS and max(delta)>EPS and old_ok:
        return "first"
    if max(delta)<=EPS and min(delta)<-EPS and new_ok:
        return "second"
    if not (old_ok and new_ok):
        return "incompatible"
    return "tradeoff" if min(delta)<-EPS and max(delta)>EPS else "tie"


def _eligible(report,work):
    return (report.get("trial",{}).get("available") and report.get("passage_checks")
            and (report.get("motion_preservation") or {}).get("status")=="pass"
            and (report.get("appearance",{}).get("preservation") or {}).get("status")=="pass"
            and report.get("integration",{}).get("bill_hash")==layout._bill_hash(work.get("source_items",[]))
            and report["integration"]["input_digest"]==layout.snapshot(work)
            and report["design"]==work["draft"] and not layout.outstanding(work)
            and dimensions(report))


def _option(work,report,state):
    return dict(attempt=work["attempt"],ready=deepcopy(work["ready"]),scope=scope(work,state),
                design=digest(report["design"]),index=len(work["observations"])-1,
                observation=digest(work["observations"][-1]),review=deepcopy(work["review"]),
                metrics=dimensions(report),assembly_sha256=report["passage_checks"][0]["assembly_sha256"])


def _restore(store,state,option):
    """Reconstruct a tentative work record from a local, digest-bound checked draft."""
    from . import m1
    work=state["work"]
    if option["scope"]!=scope(work,state) or not 1<=option["attempt"]<work["attempt"]:
        raise ValueError("备选稿的依据已变更。")
    observation=work["observations"][option["index"]]
    if digest(observation)!=option["observation"]:
        raise ValueError("备选稿的检查记录已变化。")
    temp=deepcopy(work)
    temp["ready"]=deepcopy(option["ready"])
    # First verify the immutable stage bytes, before using any of its layout data.
    stage=store._candidate(store.meta/"staging"/temp["ready"]["id"])
    if m1.footprint(stage)!=temp["ready"]["digest"]:
        raise ValueError("备选稿的交付文件已变化。")
    report=json.loads((stage/"engineering.json").read_bytes())
    if (report["project"]!=store.base.name or report["revision"]!=state["revision"]+1
            or digest(report["design"])!=option["design"] or report["measurements"]!=observation["measurements"]
            or report["checks"]!=observation["checks"] or report["passage_checks"]!=observation["passage_checks"]):
        raise ValueError("备选稿没有匹配的工程检查。")
    layout.update(temp,report["integration"]["layout"])
    temp.update(draft=report["design"],checked_shapes=layout._shape_keys(report["design"]),
                integration={k:v for k,v in report["integration"].items() if k not in ("decisions","lessons")},
                review=deepcopy(option["review"]))
    if temp.get("repair_scope"):
        m1_completion.protect_repair(temp["repair_scope"],temp["draft"],resize=layout.resize_targets(temp))
    stage,report=m1.checked_candidate(store,dict(state,work=temp))
    if (not _eligible(report,temp) or dimensions(report)!=option["metrics"]
            or report["passage_checks"][0]["assembly_sha256"]!=option["assembly_sha256"]):
        raise ValueError("备选稿与当前工程要求不一致。")
    m1_head_options.observe(temp,report)
    temp.pop("cad_feedback",None)
    visual_input._remember(temp,stage,report)
    if temp.get("cad_feedback"):
        temp["cad_feedback"]["selected_attempt"]=option["attempt"]
    temp["observations"].append(dict(observation,selected_attempt=option["attempt"],
        notice=f"已重新核对并采用第 {option['attempt']} 稿。以下数据、当前设计和审阅图均为该稿。"))
    return temp,report


def _public(option):
    return {k:option[k] for k in ("attempt","assembly_sha256","metrics")}


def _record(work,chosen,alternatives,result,reason):
    work["checked_layout"]=chosen
    work.pop("alternate_layout",None)
    work["layout_rivals"]=([o for o in alternatives if o["attempt"]!=chosen["attempt"]]
                           if result=="tradeoff" else [])
    work["layout_comparison"]=dict(status=result,selected_attempt=chosen["attempt"],
        selected_assembly=chosen["assembly_sha256"],candidates=[_public(t) for t in alternatives],
        reason=reason,scope="只比较相同要求下的参考件试排。支承投影不能证明接触或承载能力，仍须试装。")
    work["trace"].append(dict(action="compare_layouts",comparison=deepcopy(work["layout_comparison"])))


def observe(store,state,report):
    """Called only after normal validation, before the next model sees a render."""
    from . import m1
    work=state["work"]
    if (not work.get("ready") or not work.get("passages") or work.get("regenerate")
            or work.get("manual") or work.get("parallel_draft") or work.get("readonly")):
        return
    if not _eligible(report,work):
        return
    _,current=m1.checked_candidate(store,state)
    if report["design"]!=current["design"] or not _eligible(current,work):
        return
    newer=_option(work,current,state)
    # Keep unresolved tradeoffs across further builds, including failed ones.
    # Previously retained options were mutually incomparable on their metrics.
    older=work.get("checked_layout")
    retained=[]
    winner=restore=runner=None
    tied=False
    for option in ([older] if older else [])+work.get("layout_rivals",[]):
        if option["scope"]!=newer["scope"]:
            continue
        try:
            temp,prior=_restore(store,state,option)
            verdict=compare(prior,current)
        except _ERRORS:
            verdict="stale"
        if verdict in ("first","tradeoff"):
            retained.append(option)
            if verdict=="first" and winner is None:
                winner,restore=option,temp
        elif verdict in ("second","tie"):
            if runner is None or verdict=="tie":
                runner,tied=option,verdict=="tie"
        else:
            work["trace"].append(dict(action="exclude_layout",attempt=option["attempt"],reason=verdict))
    if winner:
        restore["trace"]=work["trace"]
        work.update(restore)
        runner,tied=newer,False
    else:
        winner=newer
        retained.append(newer)
    if len(retained)>1:
        if winner is not newer:
            work["trace"].append(dict(action="exclude_layout",attempt=newer["attempt"],
                                      reason="dominated",preferred=winner["attempt"]))
        _record(work,winner,sorted(retained,key=lambda o:o["attempt"]),"tradeoff",
                "净距与支承各有取舍，结合使用方式选择。")
        return
    if runner:
        _record(work,winner,sorted([winner,runner],key=lambda o:o["attempt"]),"tie" if tied else "preferred",
                "这些指标等效，保留当前稿。" if tied else
                "相同安装间隙下，所选稿的直插净距、参考件净距和支承投影均未减小，至少一项增加。")
        return
    lost=any(m.get("baseline_area_mm2",0)>m["area_mm2"]+EPS for m in newer["metrics"])
    _record(work,newer,[newer],"reduced" if lost else "single",
            "比改版前的支承投影小。可尝试另一种支承布局并保留原稿。" if lost else "已有一份通过检查的草稿。")


def choose(store,state,target,reason):
    """A model may resolve a real tradeoff only after seeing both measurements."""
    from . import m1
    work=state["work"]
    old=next((o for o in work.get("layout_rivals",[]) if target==[f"draft-{o['attempt']}"]),None)
    if (not old or not work.get("ready") or work.get("layout_comparison",{}).get("status")!="tradeoff"
            or not reason.strip()):
        raise ValueError("仅可按当前比较结果指定一份可复核的备选稿，并说明取舍。")
    _,current=m1.checked_candidate(store,state)
    temp,prior=_restore(store,state,old)
    if not _eligible(current,work) or compare(prior,current)!="tradeoff":
        raise ValueError("两稿已不再具备相同的比较条件。")
    compared=[work["checked_layout"],*work["layout_rivals"]]
    work.update(temp)
    _record(work,old,sorted(compared,key=lambda o:o["attempt"]),"selected",reason[:500])


def context(work):
    summary=work.get("layout_comparison")
    best=work.get("checked_layout") or {}
    if not summary or not work.get("ready") or best.get("ready")!=work["ready"]:
        return {}
    out=deepcopy(summary)
    if rivals:=work.get("layout_rivals"):
        out["alternative"]=f"draft-{rivals[0]['attempt']}"
        if len(rivals)>1:
            out["alternatives"]=[f"draft-{o['attempt']}" for o in rivals]
    return out


def published(folder,report):
    """Use the released run, even when a later consultation replaced last_run."""
    if not folder or not report.get("passage_checks"):
        return {}
    from .m1_store import _check
    path=folder/"run.json"
    try:
        _check(path)
        summary=json.loads(path.read_bytes())["completion"]["layout_comparison"]
        selected=summary["selected_attempt"]
        rows=summary["candidates"]
        if (len(rows)<2 or len({item["attempt"] for item in rows})!=len(rows)
                or summary["status"] not in ("selected","preferred","tradeoff","tie")):
            return {}
        winner=next((item for item in rows if item["attempt"]==selected),None)
        if (not winner or not winner["metrics"] or winner["metrics"]!=dimensions(report)
                or winner["assembly_sha256"]!=summary["selected_assembly"]
                or summary["selected_assembly"]!=report["passage_checks"][0]["assembly_sha256"]):
            return {}
        return {k:summary[k] for k in ("selected_attempt","selected_assembly","candidates","status","reason","scope")}
    except _ERRORS:
        return {}
