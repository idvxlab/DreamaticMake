"""Re-run a waiting proposal after narrow user clarification, never its old artifacts."""
from copy import deepcopy
from hashlib import sha256
import re

from . import m1_integration, m2_interfaces, m5_preservation
from .m1_rules import digest


_RECHECK=re.compile(
    r"(?:请)?(?:沿用|继续用|按|用)(?:刚才|刚刚|上次|上一版|上一稿|这版|这一版|这次)(?:的)?"
    r"(?:方案|设计|草稿|模型)(?:再检查(?:一遍|一次)?|重新检查|重检|复检|重新复核|复核|复查)")
_SURFACE=r"(?:外壳|外形|背盖|后盖|顶盖|前盖|右侧盖|开孔|孔位|配色|颜色|外观)"
_KEEP=re.compile(_SURFACE+r"(?:(?:、|和|与|及)"+_SURFACE+r")*(?:保持不变|保持原样|不变|不改动)")
_OFFLINE=re.compile(r"(?:请)?离线(?:(?:生成|更新|准备|出)(?:试制包|试制资料|制作资料))?")


def _authorized(work,prior,active):
    """The appearance permission and the instruction to re-use are independent."""
    text=work["requests"][-1]
    policy=work.get("appearance_preservation") or {}
    grant=policy.get("aperture") or {}
    if (not grant or grant.get("request_sha256")!=sha256(text.encode("utf-8")).hexdigest()
            or grant!=m5_preservation._aperture(text,active["design"]["parts"])
            or policy.get("revision")!=active["revision"] or not policy.get("color")
            or {k:v for k,v in policy.items() if k!="aperture"}!=prior.get("appearance_preservation")):
        return False
    clauses=[c for c in re.split(r"[，,。；;！!\n]",re.sub(r"[ \t]+","",text)) if c]
    reuse=0
    for clause in clauses:
        if _RECHECK.fullmatch(clause):
            reuse+=1
        elif not any(p.fullmatch(clause) for p in (m5_preservation._OPENINGS,_KEEP,_OFFLINE)):
            # Any other instruction, even one unrelated to appearance, needs planning.
            return False
    return reuse==1


def _last_inspection(prior,active,history):
    """Bind the in-memory design to the last full readback, without opening a rejection."""
    last=next((o for o in reversed(prior["observations"]) if "checks" in o or "error" in o),{})
    trace=next((t for t in reversed(prior["trace"]) if t["action"]=="inspect_step"),{})
    draft=prior["draft"]
    if (not last.get("checks") or "error" in last or not trace.get("stage")
            or last.get("archive")!=".m1/rejected/"+trace["stage"]
            or trace.get("design")!=digest(draft) or draft!=prior.get("repair_scope")
            or trace.get("review",{}).get("attempt")!=prior["attempt"]
            or last.get("assembly_tasks") or last.get("appearance",{}).get("status")!="fail"):
        return False
    ids=[p["id"] for p in draft["parts"]]
    if not ids or len(ids)!=len(set(ids)) or set(ids)!=set(last["measurements"]["parts"]):
        return False
    failed=[c for c in last["checks"] if c["status"]=="fail"]
    if not failed or len(failed)!=trace["review"].get("failed"):
        return False
    for check in failed:
        test=check.get("criterion") or {}
        if (not check["id"].startswith("appearance/") or not check["name"].startswith("保留可见外观 · ")
                or test.get("revision")!=active["revision"] or test.get("release")!=history["sha256"]
                or test.get("base_sha256")!=active["appearance"]["sha256"] or not test.get("color")
                or test.get("aperture")):
            return False
    return last.get("integration")==prior.get("integration")


def _inputs(store,state,prior,work,bill_version,offline_order):
    if (prior["built_pins"]!=prior["decision_pins"] or prior["built_pins"]!=m2_interfaces.pins(store)
            or prior.get("visual",{})!=work.get("visual",{}) or prior["draft"].get("visual",{})!=work.get("visual",{})
            or prior.get("layout")!=work.get("layout") or prior.get("source_items")!=work.get("source_items")):
        return False
    if prior.get("source_items"):
        if (not offline_order or prior.get("built_order")!=bill_version or not work.get("order_id")
                or work["order_id"]!=prior.get("order_id") or not prior.get("integration")):
            return False
    elif state.get("purchase") or work.get("order_id"):
        return False
    checked=prior.get("integration")
    if not checked:
        return not prior.get("layout") and not prior.get("source_items")
    return (checked.get("project")==store.base.name and checked.get("revision")==state["revision"]+1
            and checked["layout"]==work["layout"] and checked.get("offline")
            and not checked["gaps"] and not checked["design_tasks"]
            and checked["bill_hash"]==m1_integration._bill_hash(work.get("source_items",[]))
            and checked["input_digest"]==m1_integration.snapshot(prior)==m1_integration.snapshot(work)
            and m1_integration.reserve_current(prior,checked))


def inherit(store,state,active,work,*,bill_version,offline_order):
    """Only called for a joined ask. A missing receipt falls back to ordinary planning."""
    prior=state["work"]
    try:
        if (prior.get("status")!="waiting" or not prior.get("offline") or not work.get("offline")
                or not prior.get("draft") or prior.get("reference") or prior.get("ready")
                or prior.get("readonly") or prior.get("manual") is not None or work.get("readonly")
                or work.get("manual") is not None or work.get("draft") or work.get("reference")
                or prior.get("assembly_tasks") or prior.get("pending_team") or prior.get("fit_preview")
                or (state.get("purchase_job") or {}).get("status")=="running"
                or not prior["requests"] or work["requests"][:-1]!=prior["requests"]
                or not _authorized(work,prior,active)):
            return
        history=state["history"][-1]
        if (not state["revision"] or not state["revision"]==history["revision"]==active["revision"]==
                prior["revision"]==work["revision"] or history["path"]!=state["active"]
                or not store.base.name==active["project"]==prior["project"]
                or state["facts"]!=active["facts"]
                or not _last_inspection(prior,active,history)
                or not _inputs(store,state,prior,work,bill_version,offline_order)):
            return
    except (KeyError,IndexError,AttributeError,TypeError,ValueError,OSError):
        return
    # Joined asks normally carry old readbacks for the planner. Here the first
    # operation is a fresh simulation, so none may portray the rejected input as current.
    work.pop("integration",None)
    work.pop("checked_shapes",None)
    work["draft"]=deepcopy(prior["draft"])
    work["recheck_saved_draft"]=True
    work["observations"].append(dict(notice="按你的确认沿用上次方案，重新构建并核对外观及装配。上次检查未通过，须经本次复核和审阅后才能发布。"))
