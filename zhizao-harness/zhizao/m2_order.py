"""A version-bound sourcing queue. Its cursor is derived from verified row receipts."""
from copy import deepcopy
from uuid import uuid4

from . import m2_purchase as purchase, m2_sourcing as sourcing, m2_study
from .m1_rules import digest


def identity(record):
    # Older projects had no order token. The original entry belongs to one project.
    return record.get("batch") or digest([record["revision"],record["entry"]])[:32]


def same_need(a,b):
    return all(a.get(k)==b.get(k) for k in ("part","name","query","quantity","specs","specified"))


def link(work,record):
    """Join only the original design's own order, never a later unrelated consultation."""
    if not record or record["revision"]!=work["revision"]:
        return False
    if work.get("order_id"):
        return work["order_id"]==identity(record)
    items = work.get("source_items",[])
    prior = {t.get("id") for t in work.get("tool_history",[]) if t.get("name")=="market_search"}
    if (items and len(items)==len(record["items"]) and all(same_need(a,b) for a,b in zip(items,record["items"]))
            and any(ref[0] in prior for group in [record,*record.get("history",[])] for ref in group["receipts"])):
        work["order_id"] = identity(record)
        return True
    return False


def bind(work,record,*,repeat=False):
    if not work.get("order_id"):
        work["order_id"] = identity(record) if repeat and record else uuid4().hex
    work.setdefault("refresh_active",bool(sourcing._REFRESH.search(work["requests"][-1])))


def activate(state,work):
    """An unrelated consultation may have its own bill while the design is paused."""
    saved = state.get("design_purchase")
    if not link(work,state.get("purchase")) and link(work,saved):
        state["purchase"] = state.pop("design_purchase")


def _advance(record,history):
    due = record.get("refresh_due")
    if not due:
        return
    for trace in history:
        if trace["name"]!="market_search" or trace["status"] not in ("ok","no_match"):
            continue
        for item in record["items"]:
            key = purchase._binding(item)
            bound=trace.get("study_binding")
            same=m2_study.binding(item)==bound if bound else item["query"]==trace.get("query")
            if not same or trace.get("platform") not in due.get(key,[]):
                continue
            due[key].remove(trace["platform"])
            if not due[key] or (trace["status"]=="ok" and trace.get("leads")):
                del due[key]
    if not due:
        del record["refresh_due"]


def save_record(state,work,record,entry):
    prior = state.get("purchase")
    bind(work,prior)
    record.update(entry=entry,batch=work["order_id"],offline=bool(work.get("offline")))
    if (work.get("desktop_plan") and work.get("desktop_channels")
            and record["revision"] == work["revision"] + 1 and record["platforms"] == work["desktop_channels"]):
        # Only the CAD revision was offline. Reopen the new bill for the
        # original platforms, without importing stale listings or verdicts.
        record.update(batch=uuid4().hex,offline=False)
    source_entries=[i for i,e in enumerate(state.get("entries",[])) if e.get("role")=="user"
                    and e.get("text") in work.get("requests",[])]
    if prior and identity(prior)==record["batch"]:
        source_entries=prior.get("source_entries",[])+source_entries
    if source_entries:
        record["source_entries"]=list(dict.fromkeys(source_entries))
    if (prior and identity(prior)!=record["batch"] and work.get("readonly")
            and work.get("prior_work") and link(dict(work["prior_work"]),prior)):
        state["design_purchase"] = prior
    if prior and identity(prior)==record["batch"]:
        record = purchase.inherit(record,prior)
        # Checkpoints must not turn a read-only reuse of a live order into
        # an unrelated offline list. A new release gets its own binding.
        if (prior.get("offline_origin") and prior.get("revision")==record["revision"]
                and prior["platforms"]==record["platforms"] and len(prior["items"])==len(record["items"])
                and all(same_need(a,b) for a,b in zip(prior["items"],record["items"]))):
            record.update(offline_origin=deepcopy(prior["offline_origin"]),offline=False)
        if prior.get("study_sources"):
            record["study_sources"]=dict(prior["study_sources"])
        if prior.get("refresh_due"):
            record["refresh_due"] = deepcopy(prior["refresh_due"])
        # The same attempt can appear in a checkpoint and in the final reply.
        seen = {ref[0] for ref in record["receipts"]}
        for group in reversed(record.get("history",[])):
            group["receipts"] = [r for r in group["receipts"] if r[0] not in seen]
            seen.update(r[0] for r in group["receipts"])
        if "history" in record:
            record["history"] = [g for g in record["history"] if g["receipts"]]
    if work.get("study_sources"):
        record.setdefault("study_sources",{}).update(work["study_sources"])
    if work.get("refresh_active"):
        record["refresh_due"] = {purchase._binding(i):list(record["platforms"]) for i in record["items"]}
        state.pop("purchase_job",None)
    _advance(record,work.get("tool_history",[])[work.get("tool_start",0):])
    state["purchase"] = record


def checkpoint(state,work):
    """Save the full queue before browsing and checkpoint each completed operation."""
    items = work.get("source_items")
    if not items or not work.get("order_id"):
        return
    history = work.get("tool_history",[])
    stamp = [len(history),digest(items),len(work.get("study_sources",{}))]
    if work.get("order_stamp")==stamp:
        return
    work["order_stamp"] = stamp
    rev = state["revision"]
    record = purchase.prepare(work["requests"][-1],"",items,history[work.get("tool_start",0):],rev,rev,
                              allowed=sourcing.channels(work))
    if record:
        save_record(state,work,record,len(state["entries"])-1)


def pending(sheet):
    """A previously observed listing is still a completed search after its price expires."""
    queue = {}
    for index,item in enumerate(sheet["items"],1):
        channels = item["channels"]
        if any(c.get("candidates") and not c.get("last_status") for c in channels):
            continue
        sites = [c["platform"] for c in channels if c.get("last_status",c["status"]) not in ("no_match","candidates")]
        if sites:
            queue[index] = sites
    return queue


def search_interruption(job):
    """Describe the last failed search even for jobs recorded before per-stage messages."""
    if not job.get("study_mode"):
        return None
    trace=job.get("trace",[])
    last=trace[-1] if trace else {}
    latest=next((t for t in reversed(trace) if t.get("action")=="cua"),{})
    stage=latest.get("stage")
    if last.get("reason") in ("account_abnormal","restricted"):
        from .m2_desktop_guard import MESSAGES
        return MESSAGES[last["reason"]]
    if last.get("reason")=="site_page_error":
        return "平台提示“当前页面异常，请刷新或切换账户试试”。已保留进度，请在页面恢复后继续选型。"
    if last.get("name")=="market_search" and last.get("reason")=="no_extractable_listing":
        # Earlier builds closed the results tab before screening. Only use
        # events from this search, never a prior item's visual decision.
        if len(trace)<2 or trace[-2] is not latest:
            return None
        site=sourcing._LABEL.get(last.get("platform"),"平台")
        if stage=="waiting_listings" or (stage=="submit" and latest.get("status")=="located"):
            return f"{site} · 未读到可供初筛的商品卡片，尚未打开详情页。已保留原有清单，可点「对比选型」重试。"
        if stage=="screen":
            return f"{site} · 已读取商品卡片，未能选出可查阅详情的候选。已保留原有清单。"
        if stage=="product":
            return f"{site} · 未能确认所点卡片与打开的商品一致，未采用详情。可稍后重试。"
        return None
    if stage not in ("focus","submit","cua_focus_help") or latest.get("status") not in (
            "cua_stopped","cua_unavailable","cua_target_changed","handoff"):
        return None
    site=sourcing._LABEL.get(latest.get("platform"),"平台")
    problem=("未能确认搜索按钮，本轮尚未提交关键词" if stage=="submit" else
             "未能确认搜索框，本轮尚未输入或提交关键词")
    return f"{site} · {problem}。专用窗口已关闭。已保留之前的清单，可点该物料的「对比选型」重试。"


def study_outcome(sheet,lines):
    rows=[sheet["items"][i-1].get("study") or {} for i in lines if 1<=i<=len(sheet["items"])]
    checked=sum(bool(r.get("verified")) for r in rows)
    compared=sum(len([c for c in r.get("choices",[]) if c.get("detail")]) for r in rows)
    if len(rows)==1:
        summary=(rows[0].get("review") or {}).get("summary")
        if summary:
            return summary+"。"
    return f"本次复核 {len(rows)} 项物料，查阅 {compared} 件候选商品，已核实 {checked} 项物料的硬性规格。"


def study_channels(state,active,sheet):
    """Offer a network study only for the current, signed offline design bill."""
    from . import m1_integration
    record=state.get("purchase") or {}
    rev=state.get("revision")
    coordination=active.get("integration") or {}
    items=record.get("items",[])
    if (not rev or not sheet or not items or state.get("work") or not record.get("offline")
            or not coordination.get("offline") or active.get("revision")!=rev
            or sheet.get("revision")!=rev or record.get("revision")!=rev
            or not all(isinstance(r.get("specs"),list) for r in items)
            or coordination.get("bill_hash")!=m1_integration._bill_hash(items)):
        return []
    allowed=purchase.scope([r["text"] for r in active.get("requirements",[]) if r.get("text")])
    return [p for p in ("Taobao","JD") if p in record.get("platforms",[]) and p in allowed]


def switch_channels(state,sheet):
    """An explicit user action on an existing online bill. Never a challenge fallback."""
    record=state.get("purchase") or {}
    sites=record.get("platforms")
    if (not sheet or record.get("offline") or not record.get("items") or
            sheet.get("revision")!=state["revision"] or record.get("revision")!=state["revision"]
            or len(record["items"])!=len(sheet.get("items",[])) or
            not all(isinstance(r.get("specs"),list) for r in record["items"])):
        return []
    return {"Taobao":["JD"],"JD":["Taobao"]}.get(sites[0],[]) if sites and len(sites)==1 else []


def switch_market(state,sheet,platform,instruction):
    """Retain the earlier order locally. Reuse needs, never candidates or SKU evidence."""
    if platform not in switch_channels(state,sheet):
        raise ValueError("请从当前在线清单选择另一平台。")
    source=state["purchase"]
    record={k:deepcopy(source[k]) for k in ("revision","source_revision","entry","items","notes","source_entries") if k in source}
    record.update(batch=uuid4().hex,platforms=[platform],offline=False,receipts=[])
    if origin:=source.get("offline_origin"):
        if origin.get("live_batch")!=identity(source) or source.get("platforms")!=[origin.get("platform")]:
            raise ValueError("在线清单与原始备料版本不符，请重新核实。")
        record["offline_origin"]={**origin,"live_batch":record["batch"],"platform":platform}
    record.setdefault("source_entries",[]).append(len(state["entries"])-1)
    for item in record["items"]:
        item["urls"]=[]
    state.setdefault("purchase_archive",[]).append(source)
    state["purchase"]=record
    state.pop("purchase_job",None)
    work=state.get("work")
    if work and link(work,source):
        work["requests"].append(instruction)
        work["order_id"]=record["batch"]
        for key in ("sourcing","retained_sourcing","study_sources","fit_rechecks","order_stamp"):
            work.pop(key,None)
        for item in work.get("source_items",[])+work.get("purchase_items",[]):
            item["urls"]=[]
        work["tool_start"]=len(work.get("tool_history",[]))
        # Unlike the per-run tool budget, this boundary must survive a resume.
        work["market_context_start"]=work["tool_start"]
        work.setdefault("observations",[]).append({"notice":instruction+"。原站商品及选款仅存档，须在新平台独立核实。"})


def recover_market_context(store,work):
    """Recover the cut for an already switched draft saved before it was recorded."""
    if "market_context_start" in work or not work.get("order_id"):
        return
    ledger=work.get("tool_history",[])
    history=ledger[:work.get("tool_start",0)]
    if not (any(t.get("name") in ("market_search","market_read") for t in history)
            or any(t.get("name")=="research_cache" for t in ledger)):
        return
    state=store.read()
    record=state.get("purchase")
    if not link(work,record):
        return
    archives=[r for r in state.get("purchase_archive",[]) if r.get("revision")==work["revision"]
              and identity(r)!=identity(record) and len(r["items"])==len(record["items"])
              and all(same_need(a,b) for a,b in zip(r["items"],record["items"]))]
    if not archives:
        return
    old={ref[0] for r in archives for group in [r,*r.get("history",[])] for ref in group.get("receipts",[]) if ref}
    # A newer resume can have advanced tool_start. Keep any newer reads in the
    # target marketplace even if the user switched back to an earlier site.
    end=max((i+1 for i,t in enumerate(history) if t.get("id") in old or
             (t.get("name") in ("market_search","market_read") and t.get("platform") not in record["platforms"])),
            default=0)
    # A detail read can have triggered automatic manufacturer lookups.
    while end and end<len(history) and history[end].get("origin")=="batch" and history[end].get("group")=="source":
        if history[end].get("name") in ("market_search","market_read"):
            break
        end+=1
    work["market_context_start"]=end


def start_online_study(state,active,sheet,platform):
    """Create a new working order. Do not edit a release or carry old search evidence."""
    if platform not in study_channels(state,active,sheet):
        raise ValueError("请从当前离线试制清单选择允许的采购平台。")
    source=state["purchase"]
    record={k:deepcopy(source[k]) for k in ("revision","entry","items","notes","source_entries") if k in source}
    for item in record["items"]:
        item["urls"]=[]
    record.update(batch=uuid4().hex,platforms=[platform],offline=False,receipts=[],source_revision=state["revision"],
                  offline_origin=dict(sheet=sheet["id"],batch=identity(source),revision=state["revision"],
                                      platform=platform,bill_hash=active["integration"]["bill_hash"]))
    record["offline_origin"]["live_batch"]=record["batch"]
    state["purchase"]=record
    state.pop("purchase_job",None)


def from_offline(record,active):
    """The exact working copy of this release, not a later consultation."""
    from . import m1_integration
    origin=(record or {}).get("offline_origin") or {}
    version=active.get("revision")
    return bool(origin and version and active.get("integration",{}).get("offline")
                and origin.get("revision")==record.get("revision")==version
                and origin.get("live_batch")==record.get("batch") and record.get("batch")
                and origin.get("platform") in sourcing._LABEL and record.get("platforms")==[origin["platform"]]
                and origin.get("bill_hash")==active["integration"].get("bill_hash")
                ==m1_integration._bill_hash(record.get("items",[])))


def can_reissue(record,active):
    """An empty online attempt has supplied no new evidence for a calibration."""
    return bool(record and (record.get("offline") or
                (from_offline(record,active) and not any(record.get(k) for k in
                 ("receipts","history","study_sources","refresh_due")))))


def progress(state,sheet):
    record = state.get("purchase")
    if not record or not sheet or record.get("offline") or not all("specs" in i for i in record["items"]):
        return None
    total = len(sheet["items"])
    left = pending(sheet)
    job = state.get("purchase_job") or {}
    if job.get("batch")!=identity(record) or job.get("revision")!=state["revision"]:
        job = {}
    status = job.get("status")
    if status=="complete" and job.get("study_mode") and job.get("study_lines"):
        # Re-check the requested lines. A preserved job receipt cannot stand in
        # for a missing detail file or an unrelated later search.
        if set(job["study_lines"]).intersection(m2_study.remaining(sheet)):
            job={"status":"blocked","study_mode":True,"step":"部分选型记录已失效，请从清单继续选型。"}
            status="blocked"
    if status!="running" and not job.get("study_mode"):
        status = ("paused" if status=="paused" else "blocked") if left else "complete"
    step = (job.get("step") if job.get("status")==status else None) or (
        f"还有 {len(left)} 项待查，从第 {min(left)} 项继续。" if left else "检索已完成，款式与接口仍需核实。")
    if status=="blocked":
        step=search_interruption(job) or step
    if status=="complete" and job.get("study_mode") and job.get("study_lines"):
        step=study_outcome(sheet,job["study_lines"])
    return {"status":status,"total":total,"pending":len(left),"completed":total-len(left),"step":step,
            "study":m2_study.progress(sheet,job),
            **({"sheet_id":sheet["id"],"revision":state["revision"]}
               if status=="running" and record.get("offline_origin") else {}),
            **({"run_id":job["run_id"]} if status=="running" else {})}


def restore(work,record,sheet):
    """Feed procurement back only when the user resumes the corresponding design."""
    if not sheet or not link(work,record):
        return
    retained = {}
    for row,visible in zip(record["items"],sheet["items"]):
        if "specs" not in row:
            continue
        item = next((i for i in work.get("source_items",[]) if same_need(i,row)),None)
        if not item:
            continue
        # A later selection belongs to this bill. A design-only follow-up
        # cannot roll it back by returning the draft's old purchase array.
        for saved in [item,*work.get("purchase_items",[])]:
            if same_need(saved,row):
                saved["urls"] = list(row.get("urls",[]))
        key = sourcing.key(item)
        attempts = []
        for channel in visible["channels"]:
            status = channel.get("last_status",channel["status"])
            attempts.append({"platform":channel["platform"],"status":"ok" if status=="candidates" else status,
                             "candidates":channel.get("candidates",[]),"stale":bool(channel.get("stale"))})
        result = {k:item.get(k) for k in ("part","query","name","quantity","specs","specified","line","detail")}
        result["attempts"] = attempts
        if visible.get("study"):
            result["study"]=m2_study.compact(visible["study"])
        work.setdefault("sourcing",{})[key] = result
        retained[key] = deepcopy(result)
        if m2_study.resumable(visible.get("study")):
            # Keep the matching SKU options and alternate only in the host
            # checkpoint. The planner receives the smaller projection above.
            retained[key]["study"]=deepcopy(visible["study"])
    if retained:
        work["retained_sourcing"] = retained
        work["observations"].append({"notice":"已同步独立采购记录。以 sourcing 为准，stale 候选须重新核实。"
            "本轮继续设计，原清单中未查项可单独继续采购，勿要求用户找回已关闭的窗口。"})


def new_job(state,sheet,request_id):
    record = state["purchase"]
    platforms = record["platforms"]
    # The browser receives only saved public queries. Never accept a URL, model or channel from the UI.
    if not platforms or not set(platforms)<=set(sourcing._LABEL):
        raise ValueError("该清单没有可恢复的国内采购渠道")
    items = [dict(item,line=i) for i,item in enumerate(record["items"],1)]
    channels = "、".join(sourcing._LABEL[p] for p in platforms)
    request = "仅在"+channels+"继续采购"
    for item in items:
        if item.get("specified"):
            request += "，指定"+item["specified"]
    job = {"batch":identity(record),"run_id":uuid4().hex,"revision":state["revision"],"input_sheet":sheet["id"],
           "requests":[request],"readonly":True,"observations":[],"source_items":items,
           "tool_history":[],"trace":[],"key":request_id,"status":"running","step":"恢复未完成的采购检索",
           "metrics":{"calls":0,"tokens":{},"cad_s":0,"builds":0},"token":uuid4().hex}
    state["purchase_job"] = job
    if record.get("offline_origin"):
        job["marketplace_only"]=True
    job["progress"] = progress(state,sheet)
    return job


def checkpoint_job(state,job):
    record = state["purchase"]
    if identity(record)!=job["batch"] or record["revision"]!=job["revision"]:
        raise ValueError("清单已变化，停止旧任务。")
    history = job["tool_history"]
    if job.get("study_sources"):
        record.setdefault("study_sources",{}).update(job["study_sources"])
    if not history or len(history)==job.get("recorded",0):
        return False
    fresh = [[t["id"],t["result_sha256"]] for t in history[job.get("recorded",0):]
             if t.get("name") in ("market_search","market_read") and t.get("result_sha256")
             and (not job.get("study_mode") or t.get("status")=="ok")]
    job["recorded"] = len(history)
    if fresh:
        if record["source_revision"]!=job["revision"]:
            record = purchase.inherit({**record,"receipts":[],"source_revision":job["revision"]},record)
            state["purchase"] = record
        record["receipts"].extend(fresh)
        _advance(record,history)
    return True
