"""Independent M1 design loop. Model calls propose edits, the host owns publication."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
from time import monotonic
from uuid import uuid4

from . import m1_agent, m1_geometry, m1_servo, m1_trial_log, m2_loop, m2_resources, m2_interfaces, m2_mates, m2_purchase
from . import m2_browser, m2_sourcing, m2_order, m2_study, m1_completion, m1_motion_lock, m1_seat_guard
from . import m5, kinematics, m6_systems, visual_input, m1_integration, m6_workshop, m6_trial, m6_fit_samples, m1_retry
from .m1_rules import digest, evaluate, graph, normalize_rules, physical_context
from .m1_store import Store
from .codex_backend import QuotaUnavailable, quota_floor
from . import m1_radial, m2_purchase_check, m1_weighing
from . import m1_passage, m1_rebuild, m1_choices, m6_rotary_faces, m1_motion_intent
from . import m2_desktop_plan, m2_drawing, m2_supply

READ_ONLY = re.compile(
    r"(?:别|不要|暂不|不用|无需|不必|不需要|先不|禁止)(?:再|去|进行|帮我|实际|做任何|做|直接|真的)?"
    r"(?:修改|改动|改|动|建模|设计|加工|出图|更新|生成|执行|发布|写入|出文件|变更)"
    r"|(?:只想|仅想|只需|只要|只|仅)(?:听|问|查|看|咨询|讨论|解释|告诉|回答|了解|知道|分析|比较|核对)"
    r"|read[ -]?only|don.t (?:change|modify)", re.I)
FIELD = re.compile(r"已(?:经)?(?:打[印好]|装|制作|做好|买|购|实测)|(?:我|现场|实物)(?:刚|刚才)?(?:实测|量了|测得|测出来)|实测(?:值)?[为是了：:\s]*\d|手上有|库存(?:还有|有|剩)\s*\d")
LOCAL_EDIT = re.compile(r"(?:只|仅)(?:把|将|需|想)?[^，。]{0,20}(?:改为|改成|更换|移到|调整|缩短|加长|加厚|减薄|改色|修改|缩小|增大|扩大|加大)")


_EDIT_CLAUSE = re.compile(
    r"^(?:但(?:是)?|其他部分|其余部分)?(?:请(?:你)?|帮我|麻烦(?:你)?|给我|只|仅)"
    r"(?:帮我|给我|重新|直接|离线|本地|只|仅|再|先|继续){0,4}"
    r"(?:改好|改成|改为|改一下|改下|改进|改动|修改|调整|优化|更新|重做|重新生成|生成新版|出新版|"
    r"(?:把|将).{1,36}?(?:改|调|移|缩|加|减|增|换)|改(?=[\u4e00-\u9fff]))")
_LOCAL_HOLD = re.compile(r"^(.*?)(?:都|也|先|暂时|请)*(?:别|不要|暂不|不用|无需|不必|不需要|先不|禁止)"
                         r"(?:再|去|帮我|直接)?(?:修改|改动|改|动|变更|更改)(?:变)?(.*)$")
_WHOLE = re.compile(r"(?:本次|这次|这回|本轮|目前|现在|暂时|你|请|任何|所有|什么|哪里|全部|一切|整体|整个|"
                    r"方案|项目|工程|图纸|模型|设计|代码|文件|程序|原版|原来的|都|也|先|再|东西|内容|它|"
                    r"当前|本版|这版|这个|版本|现有|原有|原始|已有|的|图|原稿|草稿|交付物)+$")


def _scoped_revision(text):
    """Explicit edit plus a separate, limited preservation clause.

    A global stop or a question must still win, even if it quotes an edit.
    """
    if re.search(r"如何|怎么|可不可以|能否|[？?]|(?:只|仅)(?:想|需|要)?(?:问|查|看|咨询|讨论|分析|了解|知道|解释)",text):
        return False
    requested=limited=False
    for clause in re.split(r"[，,。；;！!\n]+",text):
        clause=clause.strip()
        if not READ_ONLY.search(clause):
            requested|=bool(LOCAL_EDIT.match(clause) or _EDIT_CLAUSE.match(clause))
            continue
        hold=_LOCAL_HOLD.fullmatch(clause)
        if not hold or len(READ_ONLY.findall(clause))!=1:
            return False
        before,after=hold.groups()
        target=(after.strip("了吧啊哦哈 ") or before.strip("了吧啊哦哈 ")).strip()
        if not target or _WHOLE.fullmatch(target) or re.search(r"任何|所有|全部|整个|一切|哪[里儿]|什么|[“”‘’]",target):
            return False
        limited=True
    return requested and limited


def consultation(text):
    # A restriction on sourcing is not a restriction on building. Preserve
    # explicit read-only instructions even when the same sentence mentions CAD.
    if m2_purchase.wanted(text) and re.search(r"(?:^|[，。；,;\s])不(?:修改|改动)(?:当前|原有)?(?:设计|模型|工程)(?:$|[，。；,;！!\s])",text):
        return True
    if re.search(r"设计|建模|生成|制作|装配模型|帮我做|想做|请做|请改|改成|修改",text):
        text = re.sub(r"(?:只|仅)(?:查|看|搜|在|用)(?:一下)?(?:淘宝|天猫|京东|亚马逊|taobao|jd\b|amazon)", "指定渠道",text,flags=re.I)
    # “只查厂家资料” can restrict the research channel within an explicit
    # build. It must not turn a standalone inquiry into permission to edit.
    if (re.search(r"(?:请(?:你)?|帮我|给我|需要你)(?:帮我|重新|直接|继续)?(?:做一个|设计|生成|建模|制作|输出|交付|可打印)"
                  r"|(?:给我|输出|交付).{0,28}(?:装配模型|打印文件|试制包)",text)
            and not re.search(r"怎么|如何|能否|是否|[？?]|(?:先|暂时|这次)(?:只|仅)(?:查|看)",text)):
        text=re.sub(r"(?:只|仅)(?:查阅|查|看|搜)(?:一下)?(?:公开的?)?(?:厂家|厂商|原厂|官方)"
                    r"(?:的)?(?:技术)?(?:资料|文档|图纸|规格书|手册)(?=$|[，,。；;\s])","限定资料来源",text)
    if m2_purchase.wanted(text) and re.fullmatch(
            r"(?:能|可以|请|帮我|给我|我|想|要|看看|看|查查|查|一下|都|还|需要|这版|现在|的)*"
            r"(?:买什么|买哪些|买啥|采购清单|购物清单|物料清单|购买链接)[吗呢啊？?。 ]*",text):
        return True
    return bool(READ_ONLY.search(text)) and not _scoped_revision(text)

def remember(state, text):
    # Keep operator decisions verbatim. Later reversals supersede them in time order.
    for tag, pattern in (("否决", r"不喜欢|不同意|否决|放弃这个|不采用|不能接受"),
                         ("确认", r"确认采用|同意|保持不变|不要动|不要改|保留原|就按|锁定"),
                         ("偏好", r"希望|尽量|喜欢|最好|倾向|偏好|优先|记住")):
        if re.search(pattern,text):
            state.setdefault("memory",[]).append({"kind":tag,"revision":state["revision"],
                                                 "source":"用户原话","text":text})
            break


MAX_CALLS = 15  # non-build decisions, including review and publication
MAX_BUILDS = 10


def max_builds_setting(explicit):
    if explicit is not None:
        return m1_completion.validate_limit(explicit)
    raw = os.environ.get("ZHIZAO_MAX_BUILDS")
    if raw is None:
        return m1_completion.validate_limit(MAX_BUILDS)
    if not re.fullmatch(r"[0-9]{1,3}",raw):
        raise ValueError("ZHIZAO_MAX_BUILDS 需要 1 至 100 的整数")
    return m1_completion.validate_limit(int(raw))


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write(folder, name, data):
    (folder / name).write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)+"\n",
                               encoding="utf-8")


def current(store, state):
    if not state["revision"]:
        return {}
    verified = store.verify(state)
    if not verified["ok"]:
        raise ValueError("交付摘要不匹配，已停止读取和复用：" + str(verified["changed"][:6]))
    return json.loads((store.folder(state)/"engineering.json").read_bytes())


def checked_candidate(store, state, *, allow_reference=False):
    """Use the same validated staging snapshot for preview, continuation and publication."""
    work = state["work"]
    ready = work.get("ready") or (work.get("reference") if allow_reference else None)
    if not ready:
        raise ValueError("当前没有可复核的已检查草稿")
    if not allow_reference and (reason:=_recheck_reason(state)):
        raise ValueError(reason)
    stage = store._candidate(store.meta/"staging"/ready["id"])
    if footprint(stage)!=ready["digest"]:
        raise ValueError("候选已变化，须重新执行和检查")
    report = json.loads((stage/"engineering.json").read_bytes())
    if work.get("draft") is not None and report["design"]!=work["draft"] and not allow_reference:
        raise ValueError("已检查的设计与当前草稿不一致，请重新构建。")
    m1_passage.verify(report,work,stage)
    m2_interfaces.ensure_current(store,work,report.get("interfaces",{}))
    from . import m2_drawing
    m2_drawing.validate_report(report)
    if report["facts"] != state["facts"]:
        raise ValueError("现场记录已变更，须重新检查候选")
    if (work["revision"]!=state["revision"] or report["base"]!=state["revision"]
            or failures(report) or not report["checks"]):
        raise ValueError("候选未通过当前版本的验收")
    if not allow_reference and (report.get("assembly_tasks") or report.get("integration",{}).get("design_tasks")
                                or m1_seat_guard.pending(work,report)):
        raise ValueError("装配或紧固件仍有设计任务，须按本版采购清单和装配重新检查")
    return stage, report


def _engineering_view(report):
    """Use the same operator wording for a workbench and its offline trial kit."""
    fields={k:report[k] for k in ("appearance","motion","systems","workshop","integration","passage_checks","drawing_checks") if k in report}
    integration=fields.get("integration") or {}
    if integration.get("reserve_checks"):
        from . import m6_reserve_guidance
        fields["integration"]={k:v for k,v in integration.items() if k not in ("reserve_assembly_sha256","reserve_key")}
        fields["integration"]["reserve_checks"]=m6_reserve_guidance.records(report)
    if integration.get("slots") and report.get("measurements"):
        # Re-project immutable older releases for the measurement form without
        # editing the stored report or authorizing any new measurements.
        from . import m1_located
        fields["integration"]={**fields["integration"],"slots":[
            dict(s,fit_references=m1_located.references(s["part"],report)) if
            s.get("part") and (not s.get("fit_references") or any("locatable" not in r for r in s["fit_references"]))
            else s for s in integration["slots"]]}
    return fields


def candidate_view(store, state, purchase=None):
    work = state["work"]
    if work["status"] not in ("waiting","paused","blocked"):
        return None
    try:
        stage, report = checked_candidate(store,state,allow_reference=True)
        design = report["design"]
        measurements = report["measurements"]["parts"]
        trial=report.get("trial",{})
        previous=not work.get("ready") or bool(_recheck_reason(state))
        if trial.get("available"):
            # Standalone sourcing can advance independently after a checked
            # draft. Never offer that older draft as the new procurement state.
            newer=state.get("purchase_job") or {}
            if (previous or m1_integration.outstanding(work) or
                    report.get("integration",{}).get("input_digest")!=m1_integration.snapshot(work) or
                    newer.get("status")=="running"):
                trial={"available":False,"summary":"草稿待复核，复查后才能导出。" if previous else
                       "采购仍在进行，待选型结束并核对本版后再导出。"}
        return {"id":stage.name, "previous":previous,"revision":report["revision"],"project":report["project"],
                "trial":trial,
                **_engineering_view(report),
                "preview_sha256":sha256((stage/"preview.html").read_bytes()).hexdigest(),
                "title":design["title"],"checks":report["checks"],"assumptions":m6_workshop.installation_notes(report),
                "pending":design["pending"],"parts":[{"id":p["id"],"name":p["name"],
                "size":measurements[p["id"]]["size"]} for p in design["parts"]]}
    except (ValueError,KeyError,TypeError,OSError):
        # A changed interface or missing draft must not hide the published revision.
        return None


def inherit_candidate(store, state, work):
    """A follow-up may read and edit a checked draft, but must recheck before release."""
    prior = state["work"]
    reference = prior.get("ready") or prior.get("reference")
    if not reference:
        return
    try:
        _, previous = checked_candidate(store,state,allow_reference=True)
    except (ValueError,KeyError,TypeError,OSError):
        work["observations"].append({"notice":"先前候选已失效，须按当前依据重新构建。"})
        return
    work["reference"] = reference
    if not work.get("readonly"):
        from . import m1_head_options
        m1_seat_guard.remember(work,previous)
        m1_head_options.observe(work,previous)
    work["built_pins"] = prior["built_pins"]
    work["draft"] = previous["design"]
    work["observations"].append({"notice":"上轮已检查草稿，按最新要求重新构建并检查后才能发布。",
                                 "previous_checks":previous["checks"],
                                 "previous_measurements":m2_resources.compact(previous["measurements"])})


def _bill_version(state):
    order=state.get("purchase") or {}
    # A checkpoint can move new receipts into history. They still determine
    # which evidence may be used for each row, site and product variant.
    return digest({k:order.get(k) for k in ("batch","revision","source_revision","platforms","receipts",
                   "history","study_sources","refresh_due","items")})


def _recheck_reason(state):
    """Read-only projection, including updates made by an independent buyer."""
    work=state.get("work") or {}
    if work.get("ready") and (work.get("passage_unresolved") or
            work.get("passages",[])!=(work.get("draft") or {}).get("passages",[])):
        return "直插通道条件有变化，须按新版重新检查。"
    if not (work.get("ready") and not work.get("readonly") and work.get("manual") is None):
        return ""
    if not work.get("layout"):
        if (work.get("seat_guard") or ((work.get("draft") or {}).get("systems") or {}).get("fasteners")):
            if work.get("checker_revision")!=_CHECKER_REVISION:
                return "紧固件检查规则已更新，须重新核对原有孔组。"
            if work.get("built_order")!=_bill_version(state):
                return "采购记录更新后尚未复核紧固件承面。"
        return ""
    if work.get("checker_revision")!=_CHECKER_REVISION:
        return "工程检查规则已更新，须按新规则复核草稿。"
    if work.get("built_order")!=_bill_version(state):
        return "采购记录更新后尚未复核当前候选，须保留旧稿并重新检查。"
    if work.get("integration",{}).get("input_digest")!=m1_integration.snapshot(work):
        return "布局或选型依据已变化，须重新核对装配。"
    if not m1_integration.reserve_current(work,work["integration"]):
        return "当前设计、外观约束或接口已变更，须重新检查预留空间。"
    return ""


def _invalidate_draft(state):
    work=state["work"]
    if reason:=_recheck_reason(state):
        work.update(reference=work["ready"],ready=None,recheck_reason=reason)
        work["observations"].append({"notice":reason})
    if not work.get("ready") and work.get("recheck_reason"):
        # Revisit the plan when a new dimension or mount affects placement.
        # Re-evaluate this decision even if an earlier resume ran out of slots.
        work["recheck_saved_draft"]=not (work.get("integration",{}).get("gaps") or
                                         m1_integration.recheck(work))


def _preserve_order(work):
    """Keep the original bill until a redesign is actually released."""
    return (work.get("regenerate") or work.get("rebuild_origin") or work.get("desktop_plan")
            or work.get("local_draft_order") or
            (work.get("recheck_reason") and work["attempt"]>=work["max_builds"]))


def _continue_locally(text):
    """A new offline design instruction must explicitly refer to the existing draft."""
    carry=re.search(r"(?:沿用|接着|接续|继续|基于|保留|按|使用|用)"
                    r"(?:当前|已有|现有|这版|之前|原来|上次|上轮|刚才|原|该|这个|的|\s){0,4}"
                    r"(?:草稿|草案|试排稿|试排草稿|装配草稿|未发布稿|原稿)",text)
    if (not carry or re.search(r"(?:别|不要|不必|无需|不|禁止)(?:再|继续|\s)*$",text[:carry.start()])
            or re.search(r"另起|新建项目|(?:放弃|丢弃)(?:当前|原|旧|这个)?草稿",text)):
        return False
    defer=re.search(r"(?:暂缓|绕开|暂停|跳过|搁置)(?:自动|自主|整单|电商|联网){0,3}(?:采购|选型)"
                    r"|(?:采购|选型)(?:先|暂时)?(?:放一放|放一边|暂缓|暂停|稍后再)",text)
    return bool(defer or m2_loop.offline(text))


def _local_draft(store,state,active):
    """Only a verified candidate and its own complete bill can seed a local design turn."""
    order=state.get("purchase") or {}
    prior=state["work"]
    if (not prior or prior.get("project")!=store.base.name or prior.get("revision")!=state["revision"]
            or prior.get("status") not in ("waiting","blocked","paused")
            or (state.get("purchase_job") or {}).get("status")=="running"):
        raise ValueError("请先停止采购，在原项目的当前版本继续设计。")
    if prior.get("local_draft_order"):
        if prior["local_draft_order"]!=_bill_version(state):
            raise ValueError("原项目或采购清单已变化，请返回原项目复核。")
        return prior["local_draft_order"]
    report=m2_desktop_plan._baseline(store,state,active,order) if order.get("items") else None
    if not report or report["integration"].get("bill_hash")!=m1_integration._bill_hash(order["items"]):
        raise ValueError("找不到与本项目、版本和原清单对应的已检查草稿，已保留原进度。")
    return _bill_version(state)


def _can_continue_offline(store,state,active):
    if (state.get("work") or {}).get("offline"):
        return False
    try:
        return bool(_local_draft(store,state,active))
    except (KeyError,ValueError,TypeError,OSError):
        return False


def _same_local_study(work,order,active):
    """Reuse a network study locally only for its exact original release and bill."""
    return (m2_order.from_offline(order,active) and work.get("order_id")==m2_order.identity(order)
            and m1_integration._bill_hash(work.get("source_items",[]))==active["integration"]["bill_hash"]
            and m2_sourcing.channels(work)==order["platforms"])


def _same_offline_draft(work,order):
    """Carry the original draft bill, never import an unrelated online study."""
    return bool(order and order.get("offline") and work.get("offline")
                and work.get("order_id")==order.get("batch") and order.get("batch")
                and work.get("revision")==order.get("revision")
                and not any(order.get(k) for k in ("receipts","history","study_sources","offline_origin"))
                and m2_sourcing.channels(work)==order.get("platforms")
                and m1_integration._bill_hash(work.get("source_items",[]))==m1_integration._bill_hash(order["items"]))


def view(store, state, status=None, message=None):
    work = state["work"]
    active = current(store,state)
    design = active.get("design",{})
    measurements = active.get("measurements",{})
    folder = store.folder(state)
    entries,purchase = m2_purchase.view(store,state,active)
    procurement = m2_order.progress(state,purchase)
    if (procurement and procurement["status"]=="running"
            and _dead_job(state.get("purchase_job"))):
        procurement.update(status="paused",step="上次检索进程已中断，已保留完成的项目。")
        procurement.pop("run_id",None)
        procurement["study"]["active"]=False
    if not status and procurement and procurement["status"]=="running":
        status = "running"
    reply = message if message is not None else state.get("message","")
    if entries and entries[-1].get("procurement") and reply==state["entries"][-1]["text"]:
        reply = entries[-1]["text"]
    parts = [{k:p[k] for k in ("id","name","offset","color")} |
             {"size":measurements["parts"][p["id"]]["size"]} for p in design.get("parts",[])]
    reviews=physical_context(state,active)
    servo_blocked=m1_servo.unresolved_failure(state,active,reviews)
    check_work=work
    if reason:=_recheck_reason(state):
        check_work=dict(work,ready=None,recheck_reason=reason)
    completion=(m1_completion.completion(check_work) if work and "max_builds" in work
                else state.get("last_run",{}).get("completion"))
    preview = candidate_view(store,state,purchase) if work else None
    return {"status":status or (work or {}).get("status") or state.get("last_status","idle"),
            "project":store.base.name, "title":design.get("title",""), "codex_quota_floor":quota_floor(),
            "revision":state["revision"], "active":state["active"],
            "entry":str(folder/"preview.html") if folder else None,
            "message":reply,"purchase":purchase,"procurement":procurement,
            "purchase_check":m2_purchase_check.project(store,state,active,purchase,preview),
            "study_channels":m2_order.study_channels(state,active,purchase),
            "switch_channels":m2_order.switch_channels(state,purchase),
            "history":state["history"],"entries":entries,
            "parts":parts,"rules":design.get("rules",[]),"checks":active.get("checks",[]),
            **({"layout_comparison":choice} if (choice:=m1_choices.published(folder,active)) else {}),
            "visual":(work or {}).get("visual",design.get("visual",{})),
            **_engineering_view(active),
            **({"trial":active["trial"]} if "trial" in active else {}),
            **m2_loop.project_state(store,state,active),
            "impact":active.get("impact",{}),"facts":state["facts"],
            "trial_results":m1_trial_log.summary(state),
            **m1_weighing.projection(state,active),
            "servo_channels":m1_servo.channels(active),
            "fit_preview":m1_radial.offer(store,state,active),
            "servo_failure":servo_blocked,
            "servo_rebuild":bool(not servo_blocked and m2_order.can_reissue(state.get("purchase"),active) and active.get("trial",{}).get("available")
                                 and active.get("integration",{}).get("bill_hash")),
            "physical_review":reviews,
            "memory":state.get("memory",[]),
            "assumptions":m6_workshop.installation_notes(active),"requirements":active.get("requirements",[]),
            "files":sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()) if folder else [],
            "plan":(work or state.get("last_run",{})).get("plan",[]),
            "completion":completion,
            "work":{**{k:work.get(k) for k in ("status","step","requests","attempt","revision")},
                    "can_continue_offline":bool(preview) and _can_continue_offline(store,state,active),
                    "parallel_available":_parallel_available(state) and (completion or {}).get("state")!="limit",
                    **({"step":completion["reason"]} if check_work.get("recheck_reason") and work["status"]!="running" else {}),
                    "parallel_draft":bool(work.get("parallel_draft") and work["status"]=="running"),
                    "run_id":work.get("run_id") if work.get("parallel_draft") and work["status"]=="running" else None,
                    "candidate":preview,
                    "fit_preview":bool(work.get("fit_preview")),
                    "fit_changes":work.get("fit_changes",[]),
                    "observations":m2_resources.compact(work["observations"])} if work else None,
            "metrics":(state if status in ("answer","recorded") else work or state).get("metrics",{}),
            "events":state["events"][-12:]}


def log(state, name, **fields):
    state["events"].append({"at":now(), "name":name,"revision":state["revision"], **fields})


def entry(state, role, text):
    state.setdefault("entries",[]).append({"role":role,"text":text,"at":now(),"revision":state["revision"]})


def text_list(value):
    if not isinstance(value, list) or len(value)>64 or any(not isinstance(s,str) or len(s)>1200 for s in value):
        raise ValueError("假设或待验证项数量、格式错误")
    return [s for s in value if s.strip()]


def extension(value,prior,key):
    if value in (None,""):
        return prior.get(key,{})
    try:
        if isinstance(value,str):
            if len(value)>24000:
                raise ValueError
            value=json.loads(value)
        if not isinstance(value,dict) or len(json.dumps(value,allow_nan=False))>96000:
            raise ValueError
    except (RecursionError,ValueError):
        raise ValueError(f"{key} 需要长度受限的 JSON 对象，数值必须有限") from None
    return value


def proposal(work, active, decision, manual):
    original = active.get("design",{})
    prior = work.get("draft") or original
    table = {p["id"]:p for p in prior.get("parts",[])}
    parts = []
    for item in decision["parts"]:
        p = {k:item[k] for k in ("id","name","color","offset","code")}
        if not isinstance(p["id"],str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}",p["id"]):
            raise ValueError("零件 ID 必须是简短 ASCII 标识符")
        if not p["code"] and p["id"] in table:
            p["code"] = table[p["id"]]["code"]
        rotation = item.get("rotation",table.get(p["id"],{}).get("rotation",[0,0,0]))
        if rotation != [0,0,0]:
            p["rotation"] = rotation
        if not isinstance(p["name"],str) or len(p["name"])>128:
            raise ValueError("零件名称无效")
        parts.append(p)
    title = decision["title"] or prior.get("title","机械设计")
    if not isinstance(title,str) or len(title)>160:
        raise ValueError("无效标题")
    inherited = work["draft"]["rules"] if work.get("draft") else work.get("inherited_rules",original.get("rules",[]))
    rules = normalize_rules(parts,inherited,decision.get("rules",[]),
                            "\n".join(work["requests"]),work["revision"]+1,explicit=manual)
    baseline=original
    if decision.get("mates") and original.get("mates") and not manual:
        references=m1_integration.sizing(work)
        if any(r.get("features") or r.get("locations") for r in references.values()):
            from .m1_mounting import revised_baseline
            baseline=revised_baseline(original,decision["mates"],references,work.get("layout"),
                                      report=m1_integration.mounting_baseline(work,active))
        baseline=m2_drawing.revised_baseline(baseline,decision["mates"],work)
    mates = m2_mates.inherit(parts,baseline,prior,decision.get("mates"),"\n".join(work["requests"]),
                             decision.get("mate_change",""),manual)
    visual=work.get("visual",original.get("visual",{}))
    appearance=m5.normalize(decision.get("appearance"),parts,prior.get("appearance"))
    if visual and not appearance:
        appearance={"intent":"按用户参考、锁定和反馈对照总装"}
    extras={"visual":visual,"appearance":appearance,
            "motion":kinematics.normalize(extension(decision.get("motion"),prior,"motion"),parts),
            "systems":extension(decision.get("systems"),prior,"systems")}
    return {"title":title,"parts":parts,"rules":rules,"mates":mates,"assumptions":text_list(decision.get("assumptions",[])),
            **{k:v for k,v in extras.items() if v},
            "pending":text_list(decision.get("pending",[]))}


def footprint(folder):
    from .m1_store import _hashes
    hashes = _hashes(folder)
    hashes.pop("run.json",None)  # host run log can be replaced on a publication retry
    return digest(hashes)


_CHECKER_REVISION = "maintenance-41"


def simulate(store, state, active, candidate, stage, *, milestone=None):
    """One trial has no authority to publish or change project memory."""
    if isinstance(candidate.get("systems"),dict):
        m6_systems.connection_note(candidate["systems"])
    m1_passage.recover(store,state,active)
    m1_passage.configure(active,state["work"],candidate)
    write(stage,"design.json",candidate)
    previous = store.folder(state)
    work = state["work"]
    interfaces = m2_interfaces.stage(store,work,active,candidate,stage,previous)
    prior = active.get("design",{})
    same_geometry = (previous is not None and candidate["parts"] == prior.get("parts")
                     and candidate.get("motion")==prior.get("motion")
                     and (not any(m["kind"].startswith("side_") for m in candidate.get("mates",[]))
                          or all(p.get("side_profile_version")==1 for p in active["measurements"]["parts"].values()))
                     and candidate["title"] == prior.get("title")
                     and all("cylinders" in m and "local_size" in m and m.get("cylinder_profile_version")==2
                             for m in active["measurements"]["parts"].values()))
    if same_geometry:
        # Only thresholds or instructions changed. Reuse verified, immutable files,
        # never a guessed number from the planner. Always reevaluate predicates below.
        source = json.loads((previous/"manifest.json").read_bytes())["hashes"]
        for name in source:
            if name=="preview.html" or ("/" not in name and name.endswith((".step",".stl"))) or name.startswith("models/"):
                (stage/name).parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(previous/name,stage/name)
        measured = json.loads(json.dumps(active["measurements"]))
        for part in measured["parts"].values():
            part["reused"] = True
        measured["readback_from_revision"] = active["revision"]
    else:
        measured = m1_geometry.build(stage,candidate,previous)
    if (milestone is not None and not same_geometry and measured.get("parts")
            and set(measured["parts"])=={part["id"] for part in candidate["parts"]}):
        # This is evidence the geometry worker returned a complete STEP
        # readback, even if a later electrical or assembly check raises.
        # Never make a partially checked report available for release.
        milestone.update(attempt=work["attempt"],parts=sorted(measured["parts"]),design=digest(candidate))
    if work.get("repair_scope"):
        m1_integration.validate_resize(work, candidate, measured)
    checks = evaluate(candidate,measured)
    prior_interfaces = active.get("interfaces",{})
    changed = {k for k in prior_interfaces.keys() | interfaces.keys() if prior_interfaces.get(k)!=interfaces.get(k)}
    work = state["work"]
    revision = state["revision"]+1
    report = {"revision":revision,"base":state["revision"],"project":store.base.name,
              "requirements":active.get("requirements",[]) +
                  [{"revision":revision,"text":s} for s in work["requests"]],
              "design":candidate,"measurements":measured,"checks":checks,
              "facts":state["facts"],"memory":state.get("memory",[]),"scope":"静态候选装配与声明的测量条件。未验证强度、可制造性、装入路径及实物性能。"}
    report["interfaces"] = interfaces
    from . import m2_drawing
    m2_drawing.review(report)
    if work.get("rebuild_origin"):
        report["rebuild_origin"]=deepcopy(work["rebuild_origin"])
    visual_input.inspect(store,state,stage,report,previous)
    if work.get("repair_scope"):
        moved=m1_completion.protect_paths(work["repair_scope"],candidate,report=report,stage=stage)
        if moved:
            report["bench_transfers"]=moved
    m1_motion_lock.review(work,report,stage)
    m6_systems.apply(stage,report,work)
    report["checks"].extend(m6_rotary_faces.review(report))
    m1_servo.retain(active,report,work.get("servo_fact"))
    if any(k in report for k in ("appearance","motion","systems")):
        report["scope"]="STEP 读回及各分项列明的几何、采样或计算检查。缺少依据的项目待验证，未经实物试装、通电或负载试验。"
    fit_rechecks=m2_loop.recheck_build(store,state,report)
    integration=m1_integration.review(work,report,stage=stage,active=active)
    m2_desktop_plan.review(store,work,active,report,integration)
    m1_passage.review(store,work,stage,previous,report,active=active)
    from . import m6_filament
    m6_fit_samples.apply(stage,report)
    m6_filament.apply(report,work)
    procurement=m1_integration.release_recheck(work,active,report,changed)
    impact=report["impact"]=graph(candidate,measured,checks,prior,state["facts"],changed,
                                  previous_review=active.get("impact",{}).get("physical_review",[]),
                                  history=state["history"],procurement_recheck=procurement)
    report["resources"] = m2_loop.record(work,report)
    if fit_rechecks:
        report["resources"]["fit_rechecks"]=fit_rechecks
    impact["interfaces"] = {pid:{"version":v["version"],"document":v.get("document"),
        "replaces":active.get("interfaces",{}).get(pid,{}).get("version")} for pid,v in interfaces.items()}
    if integration:
        integration["recheck"]=procurement
        write(stage,"integration.json",integration)
    m6_workshop.apply(stage,report,work)
    if scope:=m6_trial.mechanical_scope(report,work):
        report["mechanical_trial"]=scope
    if "integration" in report or "mechanical_trial" in report or work.get("seat_guard") or (candidate.get("systems") or {}).get("fasteners"):
        work["built_order"]=_bill_version(state)
    if "integration" in report:
        m6_trial.apply(stage,report,work,eligible=not report["integration"]["gaps"] and not failures(report))
    elif "mechanical_trial" in report:
        m6_trial.apply(stage,report,work,eligible=not failures(report))
    write(stage,"resources.json",report["resources"])
    write(stage,"engineering.json",report)
    write(stage,"dependencies.json",impact)
    from . import m1_head_options
    m1_head_options.observe(work,report)
    return report


def failures(observation):
    return [c["name"]+"，"+c["detail"] for c in observation.get("checks",[]) if c["status"]=="fail"]


def update_metrics(work, data):
    metrics = work["metrics"]
    for k in ("model","backend","effort","quota_before"):
        if k in data:
            metrics[k] = data[k]
    for key,value in data.get("usage",{}).items():
        if isinstance(value,(int,float)):
            metrics["tokens"][key] = metrics["tokens"].get(key,0)+value


def record_fact(state, text, ids):
    fact = {"revision":state["revision"],"at":now(),"parts":ids,"text":text,"source":"操作者原话"}
    if state["revision"]:
        fact["release"] = state["history"][-1]["sha256"]
    for old in state["facts"]:
        if not old.get("test_id") and old["revision"]==fact["revision"] and old["text"]==text:
            if ids:
                old["parts"] = sorted(set(ids + old["parts"]))
            return
    state["facts"].append(fact)


class Interrupted(Exception):
    pass


class Session:
    draft_only = False
    def __init__(self, store, token, planner):
        self.store, self.token, self.planner = store, token, planner
        self.since = monotonic()

    def check(self):
        state = self.store.read()
        work = state.get("work")
        if not work or work.get("token") != self.token or work["status"] != "running":
            raise Interrupted
        if work["revision"] != state["revision"]:
            raise ValueError("任务所依据的版本已经改变")
        return state

    def save(self,state):
        self.check()
        work=state["work"]
        if not _preserve_order(work):
            m2_order.checkpoint(state,work)
        state["work"]["metrics"]["elapsed_s"] = round(monotonic()-self.since,3)
        self.store.save(state)

    def finish(self,status,message,*,release=False,ids=None):
        with self.store.lock():
            state = self.check()
            work = state["work"]
            if release and work.get("fit_preview"):
                raise ValueError("局部改图只生成预览，不能直接发布。")
            metrics = work["metrics"]
            metrics["elapsed_s"] = round(monotonic()-self.since,3)
            if ids is not None:
                allowed = {p["id"] for p in current(self.store,state).get("design",{}).get("parts",[])}
                record_fact(state, work["requests"][-1], [x for x in ids if x in allowed])
            target = state["revision"]+int(release)
            request = work["requests"][-1]
            shopping = None
            if ("purchase_items" in work or work.get("source_items")) and (release or not _preserve_order(work)):
                items=work.get("purchase_items") or work.get("source_items",[])
                tools=work.get("tool_history",[])[work.get("tool_start",0):]
                if work.get("local_draft_order"):
                    # A planner-written URL or even a denied network call must
                    # never become evidence in a local-only design revision.
                    items,tools=m1_integration.material_inputs(items),[]
                shopping = m2_purchase.prepare(request,message,items,tools,target,state["revision"],
                    allowed=work.get("desktop_channels") or m2_purchase.scope(work["requests"],work.get("prior_platforms")))
                if shopping or m2_purchase.wanted(request):
                    message = m2_purchase.plain(message)
            completion = m1_completion.completion(work)
            if release:
                if work.get("local_draft_order") and (not work.get("offline") or
                        work["local_draft_order"]!=_bill_version(state)):
                    raise ValueError("原采购清单已变化，请基于最新清单重新复核草稿。")
                stage, report = checked_candidate(self.store,state)
                if work.get("local_draft_order"):
                    materials=(shopping or {}).get("items") or report["integration"].get("local_materials")
                    if not materials or m1_integration._bill_hash(materials)!=report["integration"]["bill_hash"]:
                        raise ValueError("离线备料与本次装配检查不一致，请核对清单后重新生成。")
                if "mechanical_trial" in report and (work.get("built_order")!=_bill_version(state)
                        or m6_trial.mechanical_scope(report,work)!=report["mechanical_trial"]):
                    raise ValueError("机械装配、厂商模型或备料条件有变，须重新生成并复核试制包。")
                if work.get("rebuild_origin"):
                    m1_rebuild.validate(work,report,shopping)
                if summary:=m1_choices.context(work):
                    if summary["selected_assembly"]!=report["passage_checks"][0]["assembly_sha256"]:
                        raise ValueError("比较结果已失效，请按当前装配重新检查。")
                    completion["layout_comparison"]=summary
                if m1_seat_guard.pending(work,report,items=(shopping or {}).get("items",[])):
                    raise ValueError("最终清单与逐孔承面复核不一致，须以当前整单重新检查。")
                if work.get("regenerate") or work.get("servo_fact"):
                    prior=current(self.store,state)
                    expected_design=(m1_servo.check_build(state,prior,report,work["servo_fact"])
                                     if work.get("servo_fact") else prior["design"])
                    if work.get("local_recheck"):
                        if (shopping or state.get("purchase") or not work.get("offline")
                                or m2_sourcing.channels(work) or work.get("servo_fact")):
                            raise ValueError("仅复核原版备料时不能改变采购范围或校准。")
                        checked_items=m1_integration.local_materials(report)
                    else:
                        checked_items=(shopping or {}).get("items")
                    if (report["design"]!=expected_design or report["interfaces"]!=prior["interfaces"]
                            or report["integration"]["bill_hash"]!=prior["integration"]["bill_hash"]
                            or not checked_items or m1_integration._bill_hash(checked_items)!=prior["integration"]["bill_hash"]):
                        raise ValueError("原设计、接口或清单发生变化，不能直接重发试制资料。")
                if m1_integration.needed(work) and (m1_integration.outstanding(work) or
                        report.get("integration",{}).get("input_digest")!=m1_integration.snapshot(work)):
                    raise ValueError("布局、选型或整机检查未与本版对齐，须重新构建。")
                if completion["unfinished"]:
                    raise ValueError("工程计划尚未完成，不能发布")
                if work.get("desktop_plan") and (work.get("desktop_order")!=_bill_version(state)
                        or shopping and m1_integration._bill_hash(shopping["items"])!=report["integration"]["bill_hash"]):
                    raise ValueError("复核期间采购清单发生变化，请按当前物料重新检查。")
                m2_desktop_plan.validate(self.store,work,report)
                completion.update(state="published",published=True,reason="已提交本版数字交付，待验项仍须单独核实。")
                if not self.store.verify(state)["ok"]:
                    raise ValueError("当前交付已变化，拒绝发布")
                summary = f"r{target:03d} 已发布。"
                if notice:=report.get("workshop",{}).get("supply",{}).get("summary"):
                    summary+=notice
                if report["impact"]["physical_review"]:
                    summary += "此前已制作或实测的部件需要重新核对。"
                # Preserve the model's raw wording in run steps. Volume readback always uses cubic mm.
                message = summary + re.sub(r"((?:相交|重叠)体积(?:为|是|约为)?\s*0(?:\.0+)?\s*)mm(?![a-zA-Z³²^0-9])",
                                           r"\1mm³",message)
                write(stage,"run.json",{"requests":work["requests"],"metrics":metrics,"plan":work.get("plan",[]),
                                        "completion":completion,
                                        "steps":work["trace"],"message":message})
            state["last_run"] = m2_loop.record(work,report) if release else m2_loop.run_evidence(self.store,state)
            state["last_run"]["completion"] = completion
            state["last_run"]["actions"]=[step["action"] for step in work["trace"] if "action" in step]
            state["last_run"]["plan"] = work.get("plan",[])
            if status=="blocked" and work.get("desktop_options") and work.get("integration",{}).get("option_hold"):
                # An inconclusive option trial must not strand the original
                # editable draft or replace it with an unrelated new model.
                state["work"] = work.get("prior_work")
            elif status in ("waiting","blocked","paused"):
                work.update(status=status,step=message,token=None)
            else:
                state["work"] = work.get("prior_work") if status in ("answer","recorded") else None
                if state["work"] and ids is not None:
                    state["work"]["ready"] = None
                    state["work"]["observations"].append({"error":"新增现场记录，须重新构建并复核。"})
            state.update(message=message,last_status=status,metrics=metrics)
            entry(state,"assistant",message)
            state["entries"][-1]["revision"] = target
            if shopping:
                # Repackaging a receipt may change its representation. Never
                # bless an older draft after an interrupted search added data.
                matched=work.get("built_order")==_bill_version(state)
                m2_order.save_record(state,work,shopping,len(state["entries"])-1)
                if matched and work.get("ready") and not m1_integration.outstanding(work):
                    work["built_order"]=_bill_version(state)
                state["entries"][-1]["procurement"] = True
            elif release:
                state.pop("purchase",None)
            log(state,status,target=target,metrics=metrics)
            if work.get("key"):
                state["receipts"][work["key"]].update(status=status,message=message,revision=target)
            if release:
                self.store.publish(state,stage,state["revision"])
            else:
                self.store.save(state)
            return view(self.store,state,status,message)

    def run(self):
        try:
            try:
                with m2_browser.session(check=self.check,on_gate=self.market_gate,on_vision=self.market_vision):
                    return self.loop()
            except QuotaUnavailable as exc:
                return self.finish("paused","任务已保留，未发布新版本。"+str(exc)[:650])
            except (ValueError,KeyError,TypeError,RuntimeError,OSError,TimeoutError,IndexError) as exc:
                msg = str(exc)[:650] or type(exc).__name__
                return self.finish("paused" if "用量" in msg or "30%" in msg else "blocked",
                                   "任务已保留，未发布新版本。"+msg)
        except Interrupted:
            return view(self.store,self.store.read())

    def market_vision(self,row,stage,metrics):
        state = self.running_state
        work = state["work"]
        site = {"JD":"京东","Taobao":"淘宝"}[row["platform"]]
        label = {"focus":"定位搜索框","submit":"确认搜索按钮","product":"定位候选商品",
                 "screen":"初筛商品卡片","variant":"核对可选款式","detail":"阅读参数表和详情图",
                 "supplement":"补查后续尺寸图和接口说明","sku":"观察款式区和页面状态",
                 "home_wait":"判断首页搜索控件状态","list_wait":"判断搜索页加载状态","detail_wait":"判断商品页加载状态"}.get(stage,"观察商品页")
        study=getattr(m2_browser.current(),"study",None)
        query=study.need["query"] if study else row["query"]
        if metrics is None:
            work["step"] = f"{site} · CUA {label} · {query}"
        elif metrics.get("status")=="empty_control_crop":
            work["step"]=f"{site} · 未截到可见的搜索控件，正在重新定位。"
            work["trace"].append({"action":"cua","platform":row["platform"],"stage":stage,"at":now(),
                                  "status":"empty_control_crop"})
        else:
            totals = work["metrics"]
            totals["cua_calls"] = totals.get("cua_calls",0)+1
            totals["cua_s"] = round(totals.get("cua_s",0)+metrics.get("seconds",0),3)
            update_metrics(work,metrics)
            outcome=metrics.get("status") or metrics.get("observation") or (
                     "reviewed" if stage in ("screen","variant","detail","supplement","sku") else "located")
            work["trace"].append({"action":"cua","platform":row["platform"],"stage":stage,"at":now(),"status":outcome})
            work["step"] = f"{site} · CUA 暂未完成{label}" if metrics.get("status") else f"{site} · 核对页面 · {query}"
            if stage in ("home_wait","list_wait","detail_wait"):
                note={"loading":"页面仍在加载，继续等待","empty":"页面显示没有结果","failed":"页面报告加载失败",
                      "obscured":"页面有遮挡，正在核对","ready":"页面内容已出现，正在读取","unknown":"页面状态尚不明确，继续观察"}
                work["step"]=f"{site} · {note.get(outcome,label)} · {query}"
        self.save(state)

    def market_gate(self,row,reason):
        state = self.running_state
        work = state["work"]
        site = {"JD":"京东","Taobao":"淘宝"}[row["platform"]]
        if reason in ("waiting_home","waiting_listings","listing_timeout","waiting_product","refresh_detail"):
            text={"waiting_home":"正在等首页搜索框可用，恢复后会自动继续，无需输入。",
                  "waiting_listings":"关键词已提交，正在等商品卡片加载。系统会自动继续，无需手动搜索。",
                  "waiting_product":"正在等待商品详情加载，读到后会自动继续，无需手动搜索。",
                  "refresh_detail":"同款详情在更新，已丢弃旧参数，正在原页重新读取。",
                  "listing_timeout":"仍未读到商品卡片。已保留当前页，读到后会自动继续。关闭这个标签页可结束等待。"}[reason]
            study=getattr(m2_browser.current(),"study",None)
            work["step"]=f"{site} · {study.need['name'] if study else row['query']} · {text}"
            work["trace"].append({"action":"cua","platform":row["platform"],"stage":reason,
                                  "status":"waiting","at":now()})
            self.save(state)
            return
        if reason in ("cua_focus_help","cua_visual_help"):
            if reason=="cua_focus_help":
                text="未能确认搜索框，尚未输入或提交。请在专用窗口选「我来点搜索框」，然后点一下原页搜索框，系统会接着输入和搜索。"
            elif row.get("url"):
                text="未能确认商品卡片。请在专用窗口核对名称，点「打开这件商品并继续」，无需输入网址。"
            else:
                text="未能确认搜索按钮，尚未提交。请在专用窗口选择手动操作，提交原关键词。"
            study=getattr(m2_browser.current(),"study",None)
            work["step"]=f"{site} · {study.need['name'] if study else row['query']} · {text}也可选「稍后再查」。"
            work["trace"].append({"action":"cua","platform":row["platform"],"stage":reason,
                                  "status":"handoff","at":now()})
            self.save(state)
            return
        if reason in ("cua_retry_1","cua_retry_2","cua_retry_3","cua_handoff"):
            handoff = reason=="cua_handoff"
            action = "点击「打开这件商品并继续」，无需输入网址" if row.get("url") else "提交上方完整搜索词"
            text = (f"已重试 3 次。请在专用窗口{action}。系统会自动继续，也可选「稍后再查」。" if handoff else
                    f"页面有变化，重新识别目标（重试 {reason[-1]}/3）")
            study=getattr(m2_browser.current(),"study",None)
            work["step"] = f"{site} · {study.need['name'] if study else row['query']} · {text}"
            work["trace"].append({"action":"cua","platform":row["platform"],"stage":reason,
                                  "status":"handoff" if handoff else "retry","at":now()})
            self.save(state)
            return
        if reason=="project_profile_in_use":
            work["step"] = "采购专用浏览器正在使用。请只关闭旧采购窗口，1 分钟内会自动接着查。"
            self.save(state)
            return
        limit = "。关闭该标签可结束等待" if m2_browser.wait_for_user(row["platform"]) else "，最多等待 2 分钟"
        if reason in m2_browser.PLATFORM_STOPS:
            from .m2_desktop_guard import MESSAGES
            work["step"] = f"{site} · {MESSAGES[reason]}"
            self.save(state)
            return
        if reason=="site_page_error":
            work["step"]=(f"{site} · {row['query']} · 平台提示“当前页面异常，请刷新或切换账户试试”。"
                          "已保留专用窗口，不会自动刷新或切换账户。页面恢复后继续，也可暂停"+limit)
            self.save(state)
            return
        if reason=="site_throttled":
            work["step"]=f"{site} · {row['query']} · 平台限制了访问频率。请勿重复刷新或搜索。原页恢复后自动继续"+limit
            self.save(state)
            return
        if reason=="page_interrupted":
            prev=next((t for t in reversed(work["trace"]) if t["action"] in ("cua","tool")),{})
            status=prev.get("status") if prev.get("stage") in ("home_wait","list_wait","detail_wait") else None
            waiting=prev.get("stage") in ("waiting_home","waiting_listings","waiting_product")
            cause={"failed":"页面报告加载失败","obscured":"页面有遮挡","loading":"页面长时间仍在加载",
                   "ready":"页面可见但尚未读到目标内容"}.get(status,
                       "仍在等页面响应，请勿重复搜索" if waiting else "页面异常或未读到结果")
            work["step"] = f"{site} · {row['query']} · {cause}。请查看专用窗口并按站点提示操作，恢复原页面后自动继续"+limit
            self.save(state)
            return
        action = "登录（可按站点提示扫码）" if reason=="sign_in_requested" else "安全验证"
        work["step"] = f"{site} · {row['query']} · 请在专用浏览器完成{action}，恢复原页面后自动继续"+limit
        self.save(state)

    def defer_stop(self, state, reason):
        """Ask for a different decision once, then checkpoint a stalled plan."""
        work = state["work"]
        if work.get("replanning"):
            work["observations"].append({"notice":reason})
            log(state,"replan_stopped",reason=reason)
            self.save(state)
            return self.finish("blocked","计划未能继续，已保存进度。" + reason)
        work["replanning"] = True
        work["observations"].append({"notice":reason})
        log(state,"replan",reason=reason)
        self.save(state)
        return None

    def stop_builds(self,state,review):
        work = state["work"]
        if work.get("source_items"):
            work.setdefault("purchase_items",work["source_items"])
        log(state,"build_stop",reason=review["state"],attempt=work["attempt"])
        self.save(state)
        return self.finish("blocked",m1_completion.stop_message(review))

    def loop(self):
        state = self.check()
        self.running_state = state
        self._event_start=len(state["events"])
        active = current(self.store,state)
        work = state["work"]
        work["technical_models"] = sorted(set(m2_purchase.catalogue(active).values()))
        prior_items = m2_sourcing.previous(state,active)
        if work.get("pending_team"):
            tasks = work["pending_team"]["tasks"]
            m2_loop.consult(self,state,active,tasks,update_metrics)
        while work["remaining"] > 0:
            if work.get("ready"):
                _invalidate_draft(state)
            if (self.draft_only and work.get("ready") and not work.get("recheck_saved_draft")
                    and not m1_integration.outstanding(work)):
                return self.finish("waiting","按当前清单完成了装配和试制检查。采购仍单独核对，选型变化后需再检查，未发布。")
            review = m1_completion.completion(work)
            if review["state"] in ("stalled","limit"):
                return self.stop_builds(state,review)
            repairing = review["state"] in ("repair","change")
            work["step"] = ("审阅 STEP 读回结果" if work.get("ready") else
                            review["reason"] if repairing else "分析目标与设计约束")
            work["remaining"] -= 1
            self.save(state)
            manual = work.get("manual")
            recheck=work.pop("recheck_saved_draft",False) and bool(work.get("draft"))
            if work.get("regenerate") and not recheck:
                return self.finish("blocked","原设计复核中断，未运行新的规划或采购。")
            if manual is not None:
                decision = {**manual,"action":"build","message":"复建指定设计"}
            elif recheck:
                # Rerun the exact saved model after an interrupted check or a
                # checker upgrade. Keep the usual budget, gates and review.
                m2_loop.snapshot(self.store,work,active)
                decision={**work["draft"],"action":"build","message":work["requests"][-1] if work.get("fit_preview")
                          else "按当前检查规则复核原装配，保留零件和约束。"}
            else:
                interfaces = m2_loop.snapshot(self.store,work,active)
                if (work.get("ready") or work.get("reference")) and work.get("built_pins")!=work["decision_pins"]:
                    work["ready"] = None
                    work.pop("reference",None)
                    work["observations"].append({"error":"操作者更换了接口，须重新执行装配。"})
                payload = m2_resources.compact(m1_agent.context(state,work,active))
                sourcing_policy=m2_supply.policy(work)
                payload.update(m2_resources.prompt(work),interfaces=interfaces,pins=work["decision_pins"],
                               shopping_platforms=sourcing_policy["allowed"],sourcing_policy=sourcing_policy,
                               current_purchase=m2_sourcing.current_purchase(work,prior_items),
                               repeat_order=m2_sourcing.repeat_order(work,prior_items),
                               sourcing=m2_sourcing.current_rows(work),
                               remaining_builds=review["remaining_builds"],engineering_review=review,
                               remaining_tools=m2_resources.tools_left(work),
                               team=m2_loop.team_context(work,interfaces),offline=work.get("offline",False))
                from . import m2_visual_receipt
                if claims:=m2_visual_receipt.guidance(self.store,state,active,work):
                    payload["visual_candidates"]=claims
                if not review["remaining_builds"]:
                    payload["operations"] = [op for op in payload["operations"] if op!="build"]
                if self.draft_only:
                    payload["operations"]=[op for op in payload["operations"] if op in ("inspect","build","clarify")]
                    payload["remaining_tools"]=0
                    payload["parallel_design"]={"bill":work["source_items"],"rule":
                        "采购正在另一个进程核对。保持本清单、订单和外部条件不变，只推进独立的试制装配。"
                        "根据当前清单处理配套附件，未证实处保留假设。保持版次和原有数字检查。"
                        "本轮只可 build、inspect 或确实无法独立工作时 clarify。不要检索、发布或要求用户手动搜索。"}
                visual_input.attach(self.store,work.get("visual"),payload,work=work)
                feedback=payload.get("cad_feedback") or {}
                view=({k:feedback.get(k) for k in ("origin","revision","attempt","source_sha256","checked")}
                      if feedback.get("status")=="available" and payload.get("_image_png") else None)
                decision,stats = self.planner(payload)
                self.check()
                work["metrics"]["calls"] += 1
                if view:
                    # Record what the planner received, not a claim of visual approval.
                    view["call"]=work["metrics"]["calls"]
                    view["action"]=decision["action"]
                    work["metrics"].setdefault("cad_views",[]).append(view)
                update_metrics(work,stats)
            action = decision["action"]
            if self.draft_only and action not in ("build","inspect","clarify"):
                stop=self.defer_stop(state,"当前采购单冻结，本轮只能独立建模与复查。使用 build 推进当前装配。")
                if stop:
                    return stop
                continue
            message = decision["message"][:2600]
            if (action=="publish" and work.get("ready") and not work.get("readonly")
                    and ((work.get("draft") or {}).get("systems") or {}).get("control")
                    and m1_motion_intent.alternative_program(message)):
                stop=self.defer_stop(state,"发布说明包含另一份控制程序。请核对本版 main.py、校准步骤和实际信号；"
                                     "动作不符时修改设计并重建，无法满足时说明限制。不要让用户另换未经验证的程序。")
                if stop:
                    return stop
                continue
            plan = decision.get("plan") or work.get("plan",[])
            work["trace"].append({"action":action,"text":message,"at":now(),"plan":plan})
            log(state,"operation",action=action,attempt=work["attempt"])
            if manual is None and work.get("decision_pins")!=m2_interfaces.pins(self.store):
                work["ready"] = None
                work.pop("reference",None)
                work["observations"].append({"notice":"任务期间接口已更换，已丢弃旧建议。重新核对最新接口。"})
                self.save(state)
                continue
            try:
                available = m1_agent.check_plan(plan)
                if work.get("plan_started"):
                    m1_completion.check_plan_update(work["plan"],plan)
            except ValueError as exc:
                stop = self.defer_stop(state,"请更新计划后再执行。" + str(exc))
                if stop:
                    return stop
                continue
            work["plan"] = plan
            work["plan_started"] = True
            # Validate against the snapshot shown to the planner. Applying this
            # same decision's new layout first would invalidate its own retry.
            # Only proposal fields are inherited. Every check runs again.
            if action=="build" and manual is None and not recheck and decision.get("retry_of"):
                try:
                    decision=m1_retry.merge(state,work,decision)
                except ValueError as error:
                    stop=self.defer_stop(state,str(error))
                    if stop:
                        return stop
                    continue
                work["trace"][-1]["retry_of"]=decision["retry_of"]
            items = decision.get("purchases",[])
            terminal = action in ("answer","publish","clarify")
            if terminal and work.get("layout") and work.get("source_items"):
                # Closing prose cannot replace a checked bill or repeat CUA.
                # A real change goes through source, followed by review.
                items=[]
            if action in ("source","build") and decision.get("layout"):
                try:
                    m1_integration.update(work,decision["layout"])
                except (ValueError,TypeError,KeyError,RecursionError) as error:
                    stop=self.defer_stop(state,"请校正占位布局，保留既有零件。"+str(error)[:240])
                    if stop:
                        return stop
                    continue
            if not self.draft_only and (action=="source" or (terminal and any("specs" in item for item in items))):
                if m1_integration.needed(work) and not work.get("layout") and not work.get("source_items"):
                    stop=self.defer_stop(state,"在 source 的 layout 中给出暂定的机内器件包络与安装方案，或先 build 试排。无需用户提供内部尺寸。")
                    if stop:
                        return stop
                    continue
                try:
                    items = m2_sourcing.prepare(items,work,prior_items,terminal,mode=decision.get("purchase_mode"))
                except (ValueError,KeyError,TypeError,AttributeError) as error:
                    stop = self.defer_stop(state,"请改正整单检索需求。"+str(error)[:240])
                    if stop:
                        return stop
                    continue
                work.pop("replanning",None)
                m2_order.bind(work,state.get("purchase"),repeat=m2_sourcing.repeat_order(work,prior_items))
                work["source_items"] = items
                self.save(state)
                from .m1_gate_draft import source
                searched=source(self,state,items,terminal=terminal)
                if action=="source" or (searched and work["remaining"]):
                    notice=("本轮离线，仅更新备料清单，未访问商城。按当前清单重新构建并检查，商品接口保留待核。"
                            if work.get("offline") else "整单检索已返回，按 sourcing 中逐项实际结果核对。"
                            "仅从对应候选选 urls，未核实接口不能替换当前设计。不必再次提交相同 source。")
                    work["observations"].append({"notice":notice})
                    self.save(state)
                    continue
            if action in ("answer","publish","clarify") and manual is None:
                work["purchase_items"] = items or work.get("source_items",[])
                if (action=="answer" and "purchases" in decision and not work.get("purchase_retry")
                        and not work["purchase_items"] and work["remaining"]>0
                        and m2_purchase.wanted(work["requests"][-1])
                        and any(p in ("JD","Taobao") for p in payload["shopping_platforms"])):
                    work["purchase_retry"] = True
                    work["observations"].append({"notice":"采购答复缺少逐项清单。请把实际需要的物料、数量、"
                        "公开搜索词和核对条件填入 purchases。未取得商品时 urls=[]。无外购件或无法确定时说明原因。"})
                    self.save(state)
                    continue
            else:
                work.pop("purchase_items",None)
            self.save(state)
            if not work["readonly"] and action in ("answer","clarify","publish"):
                waiting = [p for p in plan if p["status"]=="user"]
                gaps=m1_integration.outstanding(work)
                if gaps and review["remaining_builds"] and not waiting:
                    reason="仍可独立推进整机草稿。"+" ".join(gaps[:6])
                    if work.get("source_items"):
                        reason+=" 无须重复检索整单，先做带假设的可核查装配。"
                    stop=self.defer_stop(state,reason)
                    if stop:
                        return stop
                    continue
                if gaps and action=="publish":
                    return self.finish("blocked","整机要求尚未核对完毕。"+" ".join(gaps[:4]))
                # A blocked upstream search does not invalidate local CAD evidence.
                # A planner must explicitly identify a necessary user decision.
                if repairing and not waiting and ("plan" in decision or action!="clarify"):
                    stop = self.defer_stop(state,review["reason"]+"请查看 engineering_review，先处理仍可独立修正的失败项。")
                    if stop:
                        return stop
                    continue
                if available:
                    stop = self.defer_stop(state,"还有可执行事项："+"、".join(available)
                                           +"。已完成的按读回更新计划，其余先推进。遇到实际限制时记录依赖或受阻原因。")
                    if stop:
                        return stop
                    continue
                blocked = [p for p in plan if p["status"]=="blocked"]
                if blocked or waiting:
                    if action=="publish":
                        message = "已保留工作进度。" + "；".join(p["detail"] for p in waiting+blocked)
                    return self.finish("waiting" if waiting else "blocked",message)
                if action=="clarify" and "plan" in decision:
                    stop = self.defer_stop(state,"请标明确实需要用户决定或缺少证据的任务，能独立推进的工作请继续执行。")
                    if stop:
                        return stop
                    continue
                if action=="answer" and work.get("ready"):
                    stop = self.defer_stop(state,"已有本轮候选，请审阅后发布或说明仍受阻的要求。")
                    if stop:
                        return stop
                    continue
            if action=="build" and not review["remaining_builds"]:
                stop = self.defer_stop(state,"已经达到构建上限，请审阅最后的候选，仍受阻时请说明未完成的要求。")
                if stop:
                    return stop
                continue
            work.pop("replanning",None)
            if action=="tools":
                m2_loop.tools(self,state,decision)
                continue
            if action=="team":
                try:
                    m2_loop.consult(self,state,active,decision.get("tasks",[]),update_metrics)
                except (ValueError,KeyError,TypeError) as exc:
                    work["observations"].append({"error":"专业分工有误，重新派发："+str(exc)[:400]})
                continue
            if work["readonly"] and action not in ("answer","clarify","inspect"):
                return self.finish("answer","本轮只咨询，未执行设计修改。请说明要核对的零件或尺寸。")
            if action == "inspect":
                work["inspect"] = decision["target_ids"] or [p["id"] for p in active.get("design",{}).get("parts",[])]
                continue
            if action=="choose":
                try:
                    m1_choices.choose(self.store,state,decision.get("target_ids"),message)
                except (ValueError,KeyError,TypeError,IndexError,OSError,RuntimeError) as exc:
                    work["observations"].append({"notice":"没有切换备选稿。"+str(exc)[:280]})
                self.save(state)
                continue
            if action == "publish":
                if work.get("ready"):
                    return self.finish("published",message,release=True)
                work["observations"].append({"notice":"没有通过验收的候选，先用 build。"})
                continue
            if action=="answer" and work.get("team"):
                status = m2_loop.team_context(work,m2_interfaces.resolve(self.store,work,active)).get("status")
                if status!="complete":
                    return self.finish("waiting","专业复核尚未一致，未采纳相关结论。请核对最新接口或补充冲突条件。")
            if action in ("answer","clarify","record"):
                rejected = next((v for v in reversed(work["observations"]) if "checks" in v or "error" in v),{})
                errors = failures(rejected) or ([rejected["error"]] if rejected.get("error") else [])
                if errors:
                    message = "未发布修改。" + "；".join(errors[:3]) + "。\n" + message
                if action=="record":
                    if not FIELD.search(work["requests"][-1]) and not re.search("记录|登记|测量结果|测得|买了|做好了|打印完|装好了",work["requests"][-1]):
                        return self.finish("answer","没有确认的现场记录，未改变进度。")
                    return self.finish("recorded",message,ids=decision.get("target_ids",[]))
                if (action=="clarify" and not work["readonly"]) or errors:
                    return self.finish("waiting",message)
                return self.finish("answer",message)
            if action != "build":
                raise ValueError("不支持的操作")
            if manual is None and not self.draft_only and (missing:=m2_sourcing.before_build(work,decision,active)):
                work["observations"].append({"notice":"新引用的厂商资产尚未按需求查找采购候选。请先 source，"
                    "part 分别用 "+", ".join(missing)+"，受阻可继续做标明适用范围的参考设计。"})
                self.save(state)
                continue
            work.pop("rejected_input",None)
            work.pop("recheck_reason",None)
            work["attempt"] += 1
            # A build uses its own slot. Do not consume the final review decision.
            if manual is None:
                work["remaining"] += 1
            work["step"] = ("按实测尺寸调整单组轴孔，复核装配和增减料范围" if work.get("fit_preview")
                          else f"第 {work['attempt']} 次构建与独立几何检查")
            # Retain the last checked preview while attempting a new draft.
            # Only a freshly checked ready record is eligible for publication.
            if work.get("ready"):
                work["reference"]=work["ready"]
            work.pop("layout_comparison",None)
            work["ready"] = None
            self.save(state)
            stage = self.store.stage()
            t0 = monotonic()
            unvalidated=decision if manual is None and not recheck else None
            milestone={}
            try:
                if manual is None:
                    decision=m2_loop.resolve_team_parts(self.store,work,active,decision)
                if work.get("fit_preview"):
                    design=m1_radial.revise(self.store,state,active)
                else:
                    design = deepcopy(work["draft"]) if recheck else proposal(work,active,decision,manual is not None)
                design = m2_drawing.canonical(design,work)
                if work.get("repair_scope"):
                    # Fixture and tool scope is checked against the actual STEP
                    # sequence inside simulate, before producing any release files.
                    m1_completion.protect_repair(m2_drawing.repair_baseline(work,active,design),design,
                        resize=m1_integration.resize_targets(work),defer_paths=True)
                work["checker_revision"]=_CHECKER_REVISION
                # A process interruption before observe() must not leave a
                # previous reserve receipt current, even for identical shapes.
                if work.get("integration",{}).get("reserve_checks"):
                    work["integration"].pop("input_digest",None)
                work["draft"] = design
                unvalidated=None
                self.save(state)
                report = simulate(self.store,state,active,design,stage,milestone=milestone)
                if work.get("fit_preview"):
                    work["fit_changes"]=m1_radial.verify(self.store,state,active,report,stage)
                    work["trace"].append(dict(action="fit_delta",basis=work["fit_preview"],changes=work["fit_changes"]))
                observation = {k:report[k] for k in ("measurements","checks","impact")}
                if report.get("passage_checks"):
                    observation["passage_checks"]=report["passage_checks"]
                if "filament" in report:
                    observation["filament"]=report["filament"]
                if "trial" in report:
                    observation["trial"]={k:report["trial"][k] for k in ("available","revision","files","summary")
                                          if k in report["trial"]}
                    observation["workshop_counts"]=report.get("workshop",{}).get("counts",{})
                if "distinct_poses" in report.get("motion",{}):
                    observation["distinct_poses"]=report["motion"]["distinct_poses"]
                if "integration" in report:
                    observation["integration"]={k:v for k,v in report["integration"].items() if k not in ("decisions","lessons")}
                if report.get("assembly_tasks"):
                    observation["assembly_tasks"]=report["assembly_tasks"]
                for key in ("appearance","motion","systems"):
                    if key in report:
                        observation[key]={k:v for k,v in report[key].items() if k in (
                            "summary","intent","references","unseen","scope","status","artifacts","worst","locks","drive_load")}
                bad = failures(observation)
                if not bad:
                    checked={"id":stage.name,"digest":footprint(stage)}
                    if observation.get("integration",{}).get("design_tasks") or observation.get("assembly_tasks"):
                        work["reference"]=checked
                    else:
                        work["ready"] = checked
                        work.pop("reference",None)
            except (ValueError,TypeError,KeyError,RuntimeError,OSError,TimeoutError,IndexError) as exc:
                if unvalidated is not None:
                    m1_retry.remember(state,work,unvalidated,exc)
                observation = {"error":str(exc)[:800]}
                if milestone:
                    observation["step_readback"]=milestone
                bad = [observation["error"]]
            work["metrics"]["builds"] += 1
            work["metrics"]["cad_s"] = round(work["metrics"]["cad_s"]+monotonic()-t0,3)
            m1_integration.observe(work,observation)
            progress = m1_completion.assess(work,observation)
            if (progress["failed"] or progress.get("design_tasks")) and manual is None and not work.get("fit_preview"):
                work["repair_scope"] = design
            if bad:
                write(stage,"failure.json",observation)
                observation["archive"] = self.store.archive(stage).relative_to(self.store.base).as_posix()
            work["observations"].append(observation)
            work["trace"].append({"action":"inspect_step","errors":bad,"stage":stage.name,"review":progress,
                                  "design":digest(work.get("draft",{}))})
            log(state,"validated" if not bad else "rejected",stage=stage.name,errors=bad)
            if not bad and work.get("ready") and not self.draft_only and work.get("passages"):
                m1_choices.observe(self.store,state,report)
            self.save(state)
            if not bad and (hold:=observation.get("integration",{}).get("option_hold")):
                return self.finish("blocked",hold)
            if work.get("regenerate"):
                issues=bad or m1_integration.outstanding(work)
                if work.get("fit_preview"):
                    if issues or not work.get("ready"):
                        return self.finish("blocked","改图预览未通过，已保留原版。"+"；".join(issues[:4] or ["还有装配问题待处理。"]))
                    return self.finish("waiting",work["requests"][-1]+" 已核对两件的实际增减料范围，待复核。原版和采购清单未更改，仍需试装。")
                if not issues and not report.get("trial",{}).get("available"):
                    issues=[report.get("trial",{}).get("summary") or "新版试制包尚未生成。"]
                if issues:
                    return self.finish("blocked","原设计复核未通过，保留上一版。"+"；".join(issues[:4]))
                if work.get("servo_fact"):
                    return self.finish("published",work["requests"][-1]+" 已重新生成并编译，未写入设备。"
                                       "请按新版手册先单独测控制信号，再断电接空载舵机复测。",release=True)
                return self.finish("published",
                    f"按 r{work['revision']:03d} 原设计重新检查并生成试制包。几何和备料规格保持不变，接线、校准和试装请以新版手册为准。尚未实物验收。",
                    release=True)
            if manual is not None:
                if issues:=bad or m1_integration.outstanding(work):
                    return self.finish("blocked","复建未发布。" + "；".join(issues[:3]))
                return self.finish("published","指定程序已复建并通过声明的几何检查。",release=True)
        last = work["observations"][-1] if work["observations"] else {}
        reason = "；".join(failures(last) or [last.get("error","请检查任务并继续。")])
        return self.finish("blocked","达到本轮执行上限，当前交付未改变。" + reason)


class DraftSession(Session):
    """A concurrent design may stage files but never commit or touch a live order."""
    draft_only=True

    def save(self,state):
        # Update only the design checkpoint. Always read the newest order
        # under lock: CUA may just have recorded a receipt, cancellation or gate.
        with self.store.lock():
            latest=self.check()
            work=state["work"]
            if (latest["facts"]!=state["facts"] or latest["history"]!=state["history"]
                    or not m2_order.link(dict(work),latest.get("purchase"))):
                raise ValueError("设计依据已变，停止本轮独立试排。")
            work["metrics"]["elapsed_s"]=round(monotonic()-self.since,3)
            latest["work"]=work
            latest["events"].extend(state["events"][self._event_start:])
            self._event_start=len(state["events"])
            self.store.save(latest)

    def finish(self,status,message,*,release=False,ids=None):
        if release or ids is not None or status not in ("waiting","blocked","paused"):
            raise ValueError("独立试排不能发布、记录实测或更改采购单")
        with self.store.lock():
            state=self.check()
            work=state["work"]
            if status=="waiting" and work.get("ready") and work.get("built_order")!=_bill_version(state):
                message="试排期间采购依据发生变化。保留装配草稿，继续设计后按新依据复核，未发布。"
            work.update(status=status,step=message,token=None)
            work.pop("parallel_draft",None)
            work.pop("run_id",None)
            work["metrics"]["elapsed_s"]=round(monotonic()-self.since,3)
            if work.get("key"):
                state["receipts"][work["key"]].update(status=status,message=message,revision=state["revision"])
            state.update(message=message,last_status=status)
            entry(state,"assistant",message)
            log(state,"parallel_draft_end",status=status,attempt=work["attempt"])
            self.store.save(state)
        return view(self.store,state,status,message)


def _parallel_available(state):
    prior=state.get("work")
    job=state.get("purchase_job")
    return bool(job and job["status"]=="running" and not _dead_job(job)
                and prior and prior.get("status") in ("waiting","paused","blocked") and prior.get("layout")
                and not prior.get("readonly") and not prior.get("pending_team") and prior.get("manual") is None
                and prior.get("source_items") and m2_order.link(dict(prior),state.get("purchase"))
                and prior.get("order_id")==job["batch"] and state["revision"]==job["revision"]
                and not (prior.get("ready") and not _recheck_reason(state) and not m1_integration.outstanding(prior)))


def _dead_job(job):
    return bool(job and job.get("status")=="running" and job.get("pid")!=os.getpid()
                and not _alive(job["pid"]))


def _end_order(store,state,status,message):
    job = state["purchase_job"]
    job.update(status=status,step=message,token=None)
    if job.get("progress"):
        job["progress"].update(status=status,step=message)
        job["progress"].pop("run_id",None)
        if job["progress"].get("study"):
            job["progress"]["study"]["active"]=False
    if job.get("key"):
        state["receipts"][job["key"]].update(status=status,message=message)
    log(state,"purchase_"+status,metrics=job["metrics"],batch=job["batch"])
    store.save(state)
    return view(store,state,"answer" if status=="complete" else status,message)


class ProcurementSession(Session):
    """Run the existing read-only queue without temporarily replacing the design draft."""
    def check(self):
        state = self.store.read()
        job = state.get("purchase_job") or {}
        if job.get("token")!=self.token or job.get("status")!="running":
            raise Interrupted
        if job["revision"]!=state["revision"] or job["batch"]!=m2_order.identity(state["purchase"]):
            raise Interrupted
        return state

    def save(self,local):
        with self.store.lock():
            state = self.check()
            job = local["work"]
            state["purchase_job"] = job
            job["metrics"]["elapsed_s"] = round(monotonic()-self.since,3)
            if m2_order.checkpoint_job(state,job):
                sheet = m2_purchase.view(self.store,state,current(self.store,state))[1]
                job["progress"] = m2_order.progress(state,sheet)
            job["progress"]["step"] = job["step"]
            self.store.save(state)

    def run_order(self,queue):
        try:
            job = self.check()["purchase_job"]
            self.running_state = {"work":job,"revision":job["revision"]}
            failure = None
            try:
                with m2_browser.session(check=self.check,on_gate=self.market_gate,on_vision=self.market_vision):
                    m2_sourcing.run(self,self.running_state,job["source_items"],queue=queue)
            except (ValueError,KeyError,TypeError,RuntimeError,OSError,TimeoutError,IndexError) as exc:
                failure = "paused" if "用量" in str(exc) or "30%" in str(exc) else "blocked"
            with self.store.lock():
                state = self.check()
                job = state["purchase_job"]
                job["metrics"]["elapsed_s"] = round(monotonic()-self.since,3)
                sheet = m2_purchase.view(self.store,state,current(self.store,state))[1]
                left = m2_order.pending(sheet)
                if job.get("study_mode"):
                    left=set(m2_study.remaining(sheet)).intersection(queue)
                    for i in queue:
                        observed=sheet["items"][i-1].get("study") or {}
                        if observed.get("screen") in job["previous_screens"]:
                            left.add(i)
                    if not left and not failure and not job.get("study_incomplete"):
                        status,message="complete",m2_order.study_outcome(sheet,job["study_lines"])
                    else:
                        status=failure or ("paused" if not m2_resources.tools_left(job) else "blocked")
                        message=m2_order.search_interruption(job) or job.get("study_incomplete") or ("用量或工具次数不足，已保留选型进度。" if status=="paused"
                            else "部分选型未完成，已保留检索和详情，可继续选型。")
                elif not left:
                    status,message = "complete","采购检索已完成。候选商品仍需核实款式、价格和接口。"
                else:
                    status = failure or ("paused" if not m2_resources.tools_left(job) else "blocked")
                    reason = "本轮用量或工具次数不足。" if status=="paused" else "检索未完成。"
                    message = f"{reason}已保留原有结果，还剩 {len(left)} 项，可从第 {min(left)} 项继续。"
                return _end_order(self.store,state,status,message+" 采购任务未更改机械设计或消耗构建次数。")
        except Interrupted:
            return view(self.store,self.store.read())


def _start_order(store,sheet_id,expected,request_id,signature,*,study=False,switch=False,visual=False,desktop=False):
    line=None
    platform=None
    if desktop:
        match=isinstance(sheet_id,str) and re.fullmatch(r"([0-9a-f]{32}):(JD|Taobao)",sheet_id)
        if not match or type(expected) is not int or expected<1 or not request_id:
            return {"status":"stale_order","message":"请从当前离线采购清单选择允许的桌面选型平台。"}
        sheet_id,platform=match.groups()
    elif visual:
        if (not isinstance(sheet_id,str) or not re.fullmatch(r"[0-9a-f]{32}",sheet_id)
                or type(expected) is not int or not request_id):
            return {"status":"stale_order","message":"请从当前离线采购清单发起京东视觉选型。"}
        platform="JD"
    elif study:
        pattern=(r"([0-9a-f]{32})(?:@(0|[1-9][0-9]?))?:(Taobao|JD)" if switch else
                 r"([0-9a-f]{32})(?:@(0|[1-9][0-9]?)|:(Taobao|JD))?")
        match=re.fullmatch(pattern,sheet_id)
        if not match or type(expected) is not int:
            return {"status":"stale_order","message":"请从当前版本采购清单发起选型。"}
        sheet_id=match[1]
        platform=match[3]
        if match[2] is not None:
            line=int(match[2])+1
    with store.lock():
        state = store.read()
        if request_id and request_id in state["receipts"]:
            receipt = state["receipts"][request_id]
            if receipt["signature"]!=signature:
                raise ValueError("重复操作编号的请求内容不同")
            return {**view(store,state),"replayed":True,"receipt":receipt}
        old = state.get("purchase_job")
        design = state.get("work") or {}
        if ((old and old["status"]=="running" and not _dead_job(old)) or design.get("status")=="running"):
            return {"status":"busy","message":"项目正在执行，请稍后再试。"}
        active = current(store,state)
        sheet = m2_purchase.view(store,state,active)[1]
        if switch:
            if (not request_id or expected!=state["revision"] or not sheet or sheet["id"]!=sheet_id
                    or platform not in m2_order.switch_channels(state,sheet)
                    or line and line>len(sheet["items"])):
                return {"status":"stale_order","message":"请从当前在线清单明确选择另一平台和有效物料。"}
            instruction="采购平台改为仅在"+m2_sourcing._LABEL[platform]+"检索，保留当前物料要求"
            entry(state,"user",instruction)
            m2_order.switch_market(state,sheet,platform,instruction)
            entry(state,"assistant","采购已切换到"+m2_sourcing._LABEL[platform]+"。原平台的查询记录已存档，新平台将独立核实款式和参数。")
            state["purchase"]["entry"]=len(state["entries"])-1
            log(state,"purchase_switch",source=sheet_id,platform=platform,line=line)
            sheet=m2_purchase.view(store,state,active)[1]
            sheet_id=sheet["id"]
        elif platform:
            if (not request_id or expected!=state["revision"] or not sheet or sheet["id"]!=sheet_id
                    or platform not in m2_order.study_channels(state,active,sheet)
                    or (visual or desktop) and active.get("project")!=store.base.name):
                return {"status":"stale_order","message":"离线清单或可用平台已变化，请刷新后再试。"}
            source=state["purchase"]
            m2_order.start_online_study(state,active,sheet,platform)
            if visual or desktop:
                # The workbench starts a separately authorized visual batch only after
                # this transaction commits. No browser, queue, search or model here.
                state.setdefault("purchase_archive",[]).append(source)
                origin=state["purchase"]["offline_origin"]
                origin["mode"]="desktop" if desktop else "visual"
                log(state,"purchase_desktop_online" if desktop else "purchase_visual_online",request_id=request_id,**origin)
                label=m2_sourcing._LABEL[platform]
                result=view(store,state,"prepared",f"已建立本版{label}工作清单，尚未开始检索。原试制包保持不变。")
                new_sheet=result["purchase"]
                if (not new_sheet or new_sheet["id"]==sheet_id or not result["procurement"]
                        or not m2_order.from_offline(state["purchase"],active)):
                    raise ValueError(f"无法绑定原设计与{label}工作清单。")
                state["receipts"][request_id]={"signature":signature,"status":"prepared",
                                               "revision":expected,"purchase_id":new_sheet["id"]}
                store.save(state)
                return result
            sheet=m2_purchase.view(store,state,active)[1]
            sheet_id=sheet["id"]
        progress = m2_order.progress(state,sheet)
        if (expected is not None and expected!=state["revision"] or not progress or not study and not progress["pending"]
                or sheet["id"]!=sheet_id):
            return {"status":"stale_order","message":"清单已变化或已无待查项，请刷新后查看。"}
        queue = m2_order.pending(sheet)
        if study:
            lines=[line] if line else m2_study.remaining(sheet)
            if not lines or max(lines)>len(sheet["items"]):
                return {"status":"stale_order","message":"物料不存在或本单已查阅完毕，可逐项重新选型。"}
            queue={i:[c["platform"] for c in sheet["items"][i-1]["channels"]] for i in lines}
        job = m2_order.new_job(state,sheet,request_id)
        if platform and not switch:
            log(state,"offline_study",**state["purchase"]["offline_origin"])
        if study:
            prior={str(i):row["study"] for i,row in enumerate(sheet["items"],1)
                   if i in queue and m2_study.resumable(row.get("study"))}
            job.update(study_mode=True,study_lines=sorted(queue),step="开始核对商品款式及工程参数",
                       previous_screens=[row["study"]["screen"] for i,row in enumerate(sheet["items"],1)
                                         if str(i) not in prior and (row.get("study") or {}).get("stage") in ("read","no_match")],
                       study_prior=prior)
            job["metrics"]["resource_limit"]=m2_resources.tool_limit(job)
            job["progress"]=m2_order.progress(state,sheet)
        job.update(pid=os.getpid(),technical_models=sorted(set(m2_purchase.catalogue(active).values())))
        if request_id:
            state["receipts"][request_id] = {"signature":signature,"status":"running","revision":state["revision"]}
        log(state,"purchase_study" if study else "purchase_resume",request_id=request_id,batch=job["batch"],lines=sorted(queue))
        store.save(state)
    return ProcurementSession(store,job["token"],None).run_order(queue)


def execute(base, operation, text="", expected=None, request_id=None, *, planner=None, max_builds=None):
    if max_builds is not None:
        if operation not in ("ask","resume"):
            raise ValueError("max_builds 仅用于 ask 和 resume")
        m1_completion.validate_limit(max_builds)
    store = Store(base)
    if operation not in ("purchase_visual_online","purchase_desktop_online"):
        text = text.strip()
    if operation == "status":
        return view(store,store.read())
    if operation == "verify":
        state = store.read()
        if not state["revision"]:
            return view(store,state,"idle","尚无交付可校验。")
        result = store.verify(state,expected)
        if not result["ok"]:
            return {"status":"changed","revision":state["revision"],**result,
                    "message":"交付文件变化：" + ", ".join(result["changed"][:8])}
        if expected and expected != state["revision"]:
            return {"status":"verified","revision":expected,"active":state["history"][expected-1]["path"],
                    "message":f"历史交付 r{expected:03d} 文件摘要符合记录。",**result}
        return {**view(store,state,"verified","文件摘要符合记录，工程检查范围请另见报告。"),**result}
    if operation not in ("ask","rebuild","recheck","calibrate","fit_preview","observe","trial_record","resume","pause","cancel","purchase_resume","purchase_study","purchase_switch","purchase_visual_online","purchase_desktop_online","purchase_pause","purchase_cancel"):
        raise ValueError("未知 M1 操作")
    if operation in ("ask","observe","trial_record","rebuild") and not 0<len(text)<=6000:
        raise ValueError("请输入 1 至 6000 字的需求或文件路径")
    if request_id and (len(request_id)>120 or request_id.strip()!=request_id):
        raise ValueError("操作编号不正确")
    if operation in ("purchase_resume","purchase_study","purchase_switch","purchase_visual_online","purchase_desktop_online"):
        return _start_order(store,text,expected,request_id,digest([operation,text,expected]),
                            study=operation!="purchase_resume",switch=operation=="purchase_switch",
                            visual=operation=="purchase_visual_online",desktop=operation=="purchase_desktop_online")
    with store.lock():
        state = store.read()
        prior = state["work"]
        visual_delta=visual_input.inbox(store,request_id) if operation=="ask" else None
        signature = digest([operation,text,expected]+([visual_delta] if visual_delta is not None else [])+
                           ([{"max_builds":max_builds}] if max_builds is not None else []))
        if request_id and request_id in state["receipts"]:
            receipt = state["receipts"][request_id]
            if receipt["signature"]!=signature:
                raise ValueError("重复操作编号的请求内容不同")
            return {**view(store,state),"replayed":True,"receipt":receipt}
        if expected is not None and expected!=state["revision"]:
            raise ValueError(f"当前为 r{state['revision']:03d}，请刷新后重试")
        job = state.get("purchase_job")
        parallel=False
        purchase_control=operation in ("purchase_pause","purchase_cancel")
        if purchase_control:
            if not job or job["status"]!="running" or (text and text!=job["run_id"]):
                return view(store,state,message="原采购任务已结束，当前进度未改变。")
            operation = operation.removeprefix("purchase_")
        if operation=="resume" and _parallel_available(state):
            parallel=True
        design_control=(not purchase_control and operation in ("pause","cancel")
                        and prior and prior.get("status")=="running" and prior.get("parallel_draft"))
        if not purchase_control and text and operation in ("resume","pause","cancel"):
            if operation=="resume":
                valid=parallel and job["run_id"]==text
            else:
                valid=design_control and prior.get("run_id")==text
            if not valid:
                return view(store,state,"stale_order","原任务已结束或发生改变，未启动其他操作。")
        if job and job["status"]=="running" and not parallel and not design_control:
            if operation in ("pause","cancel"):
                action = "暂停" if operation=="pause" else "停止"
                return _end_order(store,state,"paused",f"已{action}采购，已查结果保留。机械设计进度未改变。")
            if not _dead_job(job):
                raise ValueError("采购正在运行，请暂停采购后再修改工程。")
            job.update(status="paused",token=None,step="上次检索已中断，已保留完成的项目。")
        if operation in ("pause","cancel"):
            if not prior:
                return view(store,state,"idle","没有待处理任务。")
            status = "paused" if operation=="pause" else "cancelled"
            msg = "已暂停。可恢复执行。" if status=="paused" else "已取消，本次改动未发布。"
            if status=="paused" and prior.get("fit_preview"):
                msg = "已停止局部改图。请取消本次预览后重新试排，或发消息复核设计。"
            prior.update(status=status,token=None,step=msg)
            prior.pop("parallel_draft",None)
            prior.pop("run_id",None)
            if prior.get("key"):
                state["receipts"][prior["key"]].update(status=status)
            state.update(work=prior if status=="paused" else None,message=msg,last_status=status)
            entry(state,"assistant",msg)
            log(state,status)
            store.save(state)
            return view(store,state)
        active = current(store,state)
        if operation in ("ask","observe") and not state.get("purchase") and state.get("last_run"):
            # Keep old receipts available when a later consultation replaces last_run.
            previous = m2_purchase.legacy(state,active)
            if previous:
                state["purchase"] = previous
        if operation in ("observe","trial_record"):
            if not state["revision"]:
                raise ValueError("没有可关联的版本")
            if prior and prior["status"]=="running":
                raise ValueError("请在当前运行结束后登记实物")
            if operation=="trial_record":
                if expected is None or not request_id:
                    raise ValueError("登记试验需要当前工程版本和操作编号。")
                fact=m1_trial_log.add(store,state,text,now())
                text=f"r{fact['revision']:03d} 试验 · {fact['test_id']} · "+fact["text"]
                msg=f"已登记 r{fact['revision']:03d} 的一次实物观察。仅对应所选试验，未改变设计或整机验收状态。"
            else:
                record_fact(state,text,[])
                msg="已按当前版本记录原话，未修改设计。"
            if prior:
                prior["ready"] = None
                prior.pop("reference",None)
                prior["observations"].append({"error":"新增实测记录，重新构建候选再复核。"})
            entry(state,"user",text)
            entry(state,"assistant",msg)
            log(state,"observed")
            if request_id:
                state["receipts"][request_id] = {"signature":signature,"revision":state["revision"],"status":"recorded"}
            store.save(state)
            return view(store,state,"recorded",msg)
        resume_servo=operation=="resume" and prior and prior.get("servo_fact")
        if resume_servo:
            if prior["status"]=="running" and prior.get("pid") and _alive(prior["pid"]):
                return view(store,state,"running","此任务仍在执行。")
            if parallel or prior["revision"]!=state["revision"] or not prior.get("offline"):
                raise ValueError("标定的工程版本或采购状态已变化，请重新核对。")
            ceiling=prior["max_builds"] if max_builds is None else max_builds_setting(max_builds)
            if prior["attempt"]>=ceiling:
                raise ValueError("本次标定已用完构建次数。可以取消未发布的改动，再从本版空载记录发起标定。")
            # Never send a paused calibration into the general design planner.
            # Reconstruct its one permitted change from the same measurement.
            text=resume_servo
        if operation=="resume" and prior and prior.get("fit_preview"):
            raise ValueError("改图预览仅执行一次。请发新消息复核设计，或取消后重新生成预览。")
        if operation in ("recheck","calibrate","fit_preview") or resume_servo:
            # Rechecks may reissue an unchanged design. A measured fit is
            # permitted to produce one draft only, never a release.
            calibrate=operation=="calibrate" or bool(resume_servo)
            fit=m1_radial.require(store,state,active,text) if operation=="fit_preview" else None
            valid_input=bool(re.fullmatch("[a-f0-9]{32}",text)) if calibrate else bool(fit) or not text
            if (not valid_input
                    or not state["revision"] or (not resume_servo and (prior or expected is None or not request_id))):
                raise ValueError("复核原设计须指定当前发布版和操作编号，且没有其他设计任务。")
            integration=active.get("integration") or {}
            order=state.get("purchase") or {}
            local_items=[]
            if operation=="recheck" and not order and active.get("revision")==state["revision"]:
                path=store.folder(state)/"workshop.json"
                local_items=m1_integration.local_materials(active,json.loads(path.read_bytes()) if path.is_file() else None)
            if (not integration.get("layout") or not integration.get("bill_hash")
                    or not (local_items or m2_order.can_reissue(order,active) and order.get("revision")==state["revision"])
                    or not active.get("trial",{}).get("available")
                    or (not calibrate and active.get("facts")!=state["facts"]) or active.get("project")!=store.base.name):
                raise ValueError("须有同版完整的离线试制设计和清单，改动实测或选型后请通过设计任务复查。")
            pins=m2_interfaces.pins(store)
            resolved=m2_interfaces.resolve(store,{},active,live=pins)
            if not fit and resolved!=active.get("interfaces",{}):
                raise ValueError("工作接口已变更，请通过设计任务重新核实。")
            m2_interfaces.ensure_current(store,{"built_pins":pins},resolved)
            work=dict(revision=state["revision"],attempt=0,max_builds=1,regenerate=True,offline=True,
                      requests=[f"离线复核 r{state['revision']:03d} 原设计并更新试制资料，保留原有清单。"],
                      trace=[],observations=[],readonly=False,manual=None,draft=deepcopy(active["design"]),
                      visual=deepcopy(active["design"].get("visual",{})),recheck_saved_draft=True,
                      metrics={"calls":0,"tokens":{},"cad_s":0,"builds":0})
            if fit:
                work.update(fit_preview=fit,repair_scope=deepcopy(active["design"]))
                work["requests"]=[f"预览 r{state['revision']:03d} 的局部改图。按 {fit['part']} 的读数将配合直径从 "
                                  f"{fit['previous_mm']:g} 调到 {fit['measured_mm']:g} mm，按原直径差将 "
                                  f"{fit['peer']} 对应直径调到 {fit['printed_target_mm']:g} mm。"]
            if calibrate:
                work["draft"],values=m1_servo.revision(state,active,text)
                work["servo_fact"]=text
                if resume_servo:
                    work.update(attempt=prior["attempt"],max_builds=ceiling,metrics=prior["metrics"],
                                trace=prior["trace"],observations=prior["observations"])
                x,y=values["range_deg"]
                work["requests"]=[f"依据 r{state['revision']:03d} 空载实测，仅修订 {values['part']} 的 GPIO{values['pin']}，"
                                  f"关节 {x:g}° 对应 {values['first_us']} μs，{y:g}° 对应 {values['second_us']} μs。"]
                work["trace"].append({"action":"servo_map","fact_id":text,"pin":values["pin"],"part":values["part"]})
            visual_input.inherit_preservation(work,active)
            m1_motion_lock.inherit(work,active,store,state)
            m1_integration.inherit(work,active,order)
            if local_items:
                work.update(source_items=local_items,local_recheck=True,prior_platforms=[])
            else:
                m2_desktop_plan.attach(store,work,active)
                work["order_id"]=m2_order.identity(order)
            if not work.get("source_items"):
                raise ValueError("当前清单与发布时核对的清单不匹配。")
        elif operation=="resume":
            if not prior:
                return view(store,state,"idle","没有可恢复的任务。")
            if prior.get("local_draft_order") and (prior.get("project")!=store.base.name
                    or prior["local_draft_order"]!=_bill_version(state)):
                return view(store,state,"stale_order","离线试排期间原项目或采购清单已变化，未启动恢复。")
            work = prior
            if not work.get("manual") and not work.get("readonly") and not work.get("appearance_preservation"):
                visual_input.inherit_preservation(work,active)
            if work.get("manual") is None and not work.get("readonly"):
                m1_motion_lock.inherit(work,active,store,state)
            work.pop("regenerate",None)
            if work.pop("gate_draft_reserved",None):
                work["observations"].append({"notice":"上次等待期间的试排被中断。保留已分配的构建次数，未采用中断结果。"})
            if work["revision"]!=state["revision"]:
                raise ValueError("恢复点已过期")
            if work["status"]=="running" and work.get("pid") and _alive(work["pid"]):
                return view(store,state,"running","此任务仍在执行。")
            # A resume continues the same task. Only an explicit override can
            # increase the ceiling, and already spent attempts still count.
            if max_builds is not None or "max_builds" not in work:
                work["max_builds"] = max_builds_setting(max_builds)
            work.pop("repair_grants",None)
            m1_completion.resume(work)
            work.pop("replanning",None)
            work["tool_start"] = len(work.get("tool_history",[]))
            work["refresh_active"] = False
            if not parallel:
                m2_order.activate(state,work)
            # The paused design can contain compact judgments from a former
            # order. Do not let its next checkpoint overwrite a replacement.
            if (work.get("offline") and active.get("integration",{}).get("offline")
                    and any(row.get("study") for row in m2_sourcing.current_rows(work).values())
                    and not _same_local_study(work,state.get("purchase"),active)):
                return view(store,store.read(),"stale_order","暂停期间选型清单已变化。请按当前清单发起设计，旧稿仍保留。")
            work.pop("parallel_draft",None)
            work.pop("run_id",None)
            if parallel:
                work["parallel_draft"]=True
                work["run_id"]=uuid4().hex
            m2_order.restore(work,state.get("purchase"),m2_purchase.view(store,state,active)[1])
            if (work.get("layout") and not work.get("readonly") and work.get("manual") is None
                    and work.get("draft")):
                latest=(work.get("trace") or [{}])[-1].get("action")
                _invalidate_draft(state)
                if (not work.get("ready") and not work.get("recheck_reason")
                        and (work.get("checker_revision")!=_CHECKER_REVISION or latest=="build")):
                    work["recheck_saved_draft"]=True
            work["clarification"] = work["step"]
            if work["metrics"].get("specialist_calls",0)>=12 or work["metrics"].get("specialist_tokens",0)>=100000:
                work.setdefault("prior_metrics",[]).append(work["metrics"])
                work["metrics"] = {"calls":0,"tokens":{},"cad_s":0,"builds":0}
        else:
            if prior and prior["status"]=="running":
                raise ValueError("已有任务在执行，若上次进程中断，可选择恢复或取消")
            readonly = operation=="ask" and consultation(text)
            desktop_plan=None
            if operation=="ask" and (review_id:=re.fullmatch(r"desktop-([0-9a-f]{64})(?:-([0-9a-f]{32}))?",request_id or "")):
                desktop_plan=m2_desktop_plan.prepare(store,state,active,expected,batch_id=review_id[2])
                if (readonly or desktop_plan["status"]!="ready"
                        or review_id[1]!=desktop_plan["plan_id"]):
                    raise ValueError("本版选型、清单或设计条件已变化，请重新发起复核。")
            manual = None
            if operation=="rebuild":
                path = Path(text)
                if path.stat().st_size > 500000:
                    raise ValueError("项目规格过大")
                manual = json.loads(path.read_text(encoding="utf-8-sig"))
                if not isinstance(manual,dict):
                    raise ValueError("需要设计对象")
                text = "复建 " + path.name
            entry(state,"user",text)
            if operation=="ask" and not readonly:
                remember(state,text)
            # The UI offers a new instruction when a paused, outdated draft
            # cannot run any more checks under the original developer ceiling.
            paused_review=(prior and prior["status"]=="paused" and prior.get("draft")
                           and prior.get("attempt",0)>=prior.get("max_builds",float("inf"))
                           and (prior.get("recheck_reason") or _recheck_reason(state)))
            local_request=operation=="ask" and not readonly and not desktop_plan and _continue_locally(text)
            local_draft=(local_request and prior and (prior.get("order_id") or prior.get("local_draft_order"))
                         and _local_draft(store,state,active))
            joined = (operation=="ask" and prior and (prior["status"] in ("waiting","blocked") or paused_review or desktop_plan or local_draft)
                      and not prior.get("manual") and not prior.get("readonly") and not readonly)
            # A clarification continues the goal. The rejected geometry is evidence, not the base.
            work = {"revision":state["revision"],"attempt":0,
                    "max_builds":1 if manual is not None else max_builds_setting(max_builds),
                    "requests":(prior["requests"] if joined else [])+[text],
                    "trace":[],"observations":[],"readonly":readonly,"manual":manual,
                    "metrics":{"calls":0,"tokens":{},"cad_s":0,"builds":0}}
            work["offline"] = local_request or m2_loop.offline(text) or bool(joined and prior.get("offline"))
            baseline=active.get("design",{}).get("visual",{})
            if joined:
                baseline=prior.get("visual",baseline)
            work["visual"]=visual_input.merge(baseline,visual_delta,state["revision"])
            if not readonly and operation=="ask":
                visual_input.inherit_preservation(work,active)
                m1_motion_lock.inherit(work,active,store,state)
            if manual is not None and manual.get("visual") and manual["visual"]!=baseline:
                raise ValueError("复建不能替换用户锁定及参考图，请先在工作台确认外观约束")
            if manual is not None:
                work["manual_root"] = str(path.resolve().parent)
                if path.name=="design.json" and not (prior or state["revision"] or state.get("purchase") or state.get("facts")):
                    m1_rebuild.seed(work,store)
            if prior:
                work["prior_work"] = deepcopy({k:v for k,v in prior.items() if k!="prior_work"})
            if joined:
                work["clarification"] = prior["step"]
                if prior.get("assembly_tasks"):
                    work["assembly_tasks"]=deepcopy(prior["assembly_tasks"])
                if "prior_platforms" in prior:
                    work["prior_platforms"]=prior["prior_platforms"]
                m2_order.activate(state,prior)
                order=state.get("purchase")
                fields=("prior_trials","passages","passage_unresolved","selected","layout","layout_history",
                        "checked_shapes","prior_cycles","prior_mates","prior_motion","prior_control","lessons","reserve_scope")
                if local_draft or prior.get("local_draft_order"):
                    # Isolate the engineering inputs. On failure the original live
                    # order stays intact, and a new release gets a fresh offline bill.
                    work["local_draft_order"]=local_draft or _local_draft(store,state,active)
                    work["source_items"]=m1_integration.material_inputs(prior["source_items"])
                    work["order_id"]=uuid4().hex
                    work["integration"]={"slots":deepcopy(prior["integration"].get("slots",[]))}
                    fields+=("fixed_slots","protected_interfaces","prior_two_sided_return","make_instead")
                    if local_draft:
                        # Keep the user's requirements. The previous plan is
                        # reference only, never declared completed by this switch.
                        work["observations"].append({"notice":"按最新要求暂缓采购，保留原功能和工程限制。"
                            "沿用草稿和备料需求，重新制定离线设计计划，重新构建并检查。"
                            "不联网、不沿用商品判定，未证实的款式和接口仅作假设，留待后续选型。",
                            "previous_plan":prior.get("plan",[])})
                    else:
                        fields+=("plan",)
                else:
                    # Re-project the original receipts instead of copying
                    # previous SKU verdicts into an ordinary clarification.
                    if (m2_order.link(prior,order) and (not work.get("offline") or _same_local_study(prior,order,active)
                            or _same_offline_draft(prior,order)) and
                            m2_sourcing.channels(work)==m2_sourcing.channels(prior)):
                        work["order_id"] = prior["order_id"]
                        work["source_items"] = deepcopy(prior.get("source_items",[]))
                        m2_order.restore(work,order,m2_purchase.view(store,state,active)[1])
                    fields+=("desktop_sources","desktop_options","desktop_plan","desktop_requested","desktop_channels",
                             "desktop_layout","tool_results","groups","methods","plan","tool_history","market_context_start","integration")
                for field in fields:
                    if field in prior:
                        work[field] = prior[field]
                if prior.get("desktop_plan") and not desktop_plan and not work.get("local_draft_order"):
                    # A local redesign can pause before a build. Carry its own
                    # revised needs across clarification without restoring market
                    # actions or borrowing a later consultation's shopping list.
                    if (not m2_order.link(dict(prior),order)
                            or prior.get("desktop_order")!=_bill_version(state)):
                        raise ValueError("原选型清单已经变化，请按当前清单重新发起设计复核。")
                    work["desktop_order"]=prior["desktop_order"]
                    work["order_id"]=prior["order_id"]
                    work["source_items"]=deepcopy(prior["source_items"])
                work["tool_start"] = len(work.get("tool_history",[]))
                work["inherited_rules"] = (prior.get("draft") or {}).get("rules",
                    prior.get("inherited_rules",active.get("design",{}).get("rules",[])))
            if not joined and not readonly and operation=="ask" and active.get("integration",{}).get("layout"):
                workshop=None
                if "bill_hash" not in active["integration"]:
                    # current() checked the manifest and release identity above.
                    path=store.folder(state)/"workshop.json"
                    if path.is_file():
                        workshop=json.loads(path.read_bytes())
                m1_integration.inherit(work,active,state.get("purchase"),workshop=workshop)
                m2_desktop_plan.attach(store,work,active,desktop_plan)
                order=state.get("purchase")
                if (order and work.get("source_items") and active["integration"].get("bill_hash")
                        and (m2_order.from_offline(order,active) or not work.get("offline") and not order.get("offline"))
                        and m2_sourcing.channels(work)==order.get("platforms")):
                    work["order_id"]=m2_order.identity(order)
                    m2_order.restore(work,order,m2_purchase.view(store,state,active)[1])
            if not readonly and operation=="ask" and FIELD.search(text):
                if state["revision"]:
                    names = active["design"]["parts"]
                    linked = [p["id"] for p in names if p["id"] in text or (p["name"] and p["name"] in text)]
                    record_fact(state,text,linked)
            if prior and (joined or readonly):
                inherit_candidate(store,state,work)
                if local_draft and (not work.get("reference") or work.get("draft")!=prior.get("draft")):
                    raise ValueError("草稿已变化，请先重新复核装配，原进度未修改。")
                if desktop_plan:
                    # Reopen the checked candidate only as editable input. No
                    # old ready flag, geometry approval or SKU decision carries
                    # over to the new turn. A successful release binds a new bill.
                    if not work.get("reference") or work.get("draft") != prior.get("draft"):
                        raise ValueError("原草稿已经变化，请先重新检查装配。")
                    order=state["purchase"]
                    work["source_items"]=m1_integration.material_inputs(order["items"])
                    work["desktop_layout"]=deepcopy(prior["layout"])
                    work["integration"]=deepcopy(prior["integration"])
                    work["integration"].pop("input_digest",None)
                    work.pop("desktop_sources",None)
                    m2_desktop_plan.attach(store,work,active,desktop_plan)
                    work["observations"].append({"notice":"仅使用本轮准许的资料，选项原文只供试排，勿重复联网。"
                        "上次草稿仅作参考，按新依据调整后重新生成和检查，再决定能否发布。"})
                if joined and not visual_delta and not work.get("draft") and work.get("appearance_preservation",{}).get("aperture"):
                    from . import m1_revisit
                    m1_revisit.inherit(store,state,active,work,bill_version=_bill_version(state),
                                       offline_order=_same_offline_draft(prior,state.get("purchase")))
            if desktop_plan:
                work["order_id"]=m2_order.identity(state["purchase"])
                work["desktop_order"]=_bill_version(state)
            if work.get("desktop_channels"):
                # The worker's design-only turn is local. A subsequent user
                # restriction still narrows (or closes) the next live search.
                work["desktop_channels"]=m2_purchase.scope([text],work["desktop_channels"])
                work["prior_platforms"]=list(work["desktop_channels"])
                if m2_loop.offline(text):
                    work.pop("desktop_channels")
        if operation=="ask":
            m1_passage.prepare(store,state,active,work)
        if active.get("design",{}).get("passages") and "passages" not in work:
            work["passages"]=deepcopy(active["design"]["passages"])
        if not work.get("readonly") and prior and work is not prior:
            m1_seat_guard.inherit(work,prior)
        token = uuid4().hex
        work.update(token=token,key=request_id,status="running",pid=os.getpid(),project=store.base.name,
                    step="准备工程上下文",remaining=MAX_CALLS)
        state["work"] = work
        if request_id:
            state["receipts"][request_id] = {"signature":signature,"status":"running","revision":state["revision"]}
        log(state,operation,request_id=request_id)
        store.save(state)
    session=DraftSession if parallel else Session
    return session(store,token,planner or m1_agent.codex).run()


def _alive(pid):
    if pid == os.getpid():
        return False  # a persistent worker is serial and may have returned after interruption
    if os.name=="nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32",use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        handle = kernel.OpenProcess(0x1000,False,int(pid))
        if handle:
            kernel.CloseHandle(wintypes.HANDLE(handle))
            return True
        return ctypes.get_last_error()==5
    try:
        os.kill(pid,0)
        return True
    except ProcessLookupError:
        return False
