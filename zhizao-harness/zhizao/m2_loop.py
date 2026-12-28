"""M2 extensions of the project loop. Authority stays with the host and Store."""
import json
import re

from . import m2_browser, m2_interfaces as links, m2_resources as resources, m2_team, m2_team_parts
from .m1_rules import digest


def short_team(team):
    if not team:
        return {}
    summary = {key:team.get(key) for key in ("status","run_id","revision","interfaces","tasks","conflicts","errors",
                                            "pending","metrics","events","archive","reason") if key in team}
    summary["results"] = {k:m2_team_parts.public_result(v) for k,v in team.get("results",{}).items()}
    return summary


def _refresh_reviews(store,work,active,interfaces,*,state=None):
    """Reproject changed interfaces from checked receipts, never compact model context."""
    from . import m2_fit, m2_order, m2_purchase, m2_study
    affected=[]
    for bucket in ("sourcing","retained_sourcing"):
        for key,row in work.get(bucket,{}).items():
            study=row.get("study") or {}
            interface=interfaces.get(row.get("part") or study.get("part"))
            if (study.get("review") or study.get("verified") or
                    any(c.get("review") for c in study.get("choices",[]))) and not m2_fit.current_review(study,interface):
                affected.append((bucket,key,study,interface))
    if not affected:
        return
    state=state if state is not None else store.read()
    order=state.get("purchase")
    projected={}
    if order and m2_order.link(dict(work),order):
        sheet=m2_purchase.view(store,{**state,"work":work},active)[1]
        for item in (sheet or {}).get("items",[]):
            fresh=item.get("study")
            if (fresh and fresh.get("order")==m2_order.identity(order)
                    and fresh.get("revision")==work["revision"]):
                projected[fresh["binding"]]=fresh
    for bucket,key,study,interface in affected:
        fresh=projected.get(study.get("binding"))
        if not (fresh and study.get("order")==fresh["order"] and study.get("revision")==fresh["revision"]
                and m2_fit.current_review(fresh,interface)):
            # Missing or superseded receipts cannot authorize another build.
            # Keep the observations for comparison, with no usable old verdict.
            fresh=m2_study.compact(study)
            fresh.update(stage="historical",recommendation="",message="接口已变更，原选型仅供对照。")
            m2_fit.review(fresh,dict(interface=interface,requirements=[]))
        # Only the private queue retains the full unfinished shortlist so a
        # continued selection can still inspect its next alternative.
        keep=bucket=="retained_sourcing" and m2_study.resumable(fresh)
        row={**work[bucket][key],"study":fresh if keep else m2_study.compact(fresh)}
        work[bucket]={**work[bucket],key:row}


def snapshot(store,work,active):
    from . import m2_order
    m2_order.recover_market_context(store,work)
    work["decision_pins"] = links.pins(store)
    values = links.resolve(store,work,active,live=work["decision_pins"])
    _refresh_reviews(store,work,active,values)
    resources.prepare(work,values)
    return values


def _build_receipts(store,state,work,order,base):
    """Read this order's raw local operations once, including a separate selection turn."""
    from . import m2_order, m2_purchase
    record=next((r for r in (state.get("purchase"),state.get("design_purchase"))
                 if r and r.get("revision")==base and r.get("source_revision")==base
                 and m2_order.identity(r)==order),{})
    if record:
        record=dict(record,history=[g for g in record.get("history",[]) if g.get("source_revision")==base])
    current,prior=m2_purchase._observations(store,record) if record else ([],{})
    known={ref[0] for group in [record,*record.get("history",[])] for ref in group.get("receipts",[]) if ref}
    for t in work.get("tool_history",[])[work.get("market_context_start",0):]:
        if (t.get("name") not in ("market_search","market_read") or t.get("revision")!=base
                or t.get("id") in known):
            continue
        data=m2_purchase._proof(store,t.get("id"),t.get("result_sha256"),base)
        if data:
            current.append(data)
    return record,current,prior


def _replay_build(study,item,ctx,work,record,current,prior):
    """A matching compact verdict is a pointer, never the actual SKU or technical proof."""
    from . import m2_fit, m2_purchase, m2_study
    base=work["revision"]
    order=work.get("batch") or work.get("order_id")
    pid=item["part"]
    interface=ctx["interface"]
    pin=work.get("decision_pins",{}).get(pid)
    if (not order or study.get("order")!=order or study.get("revision")!=base
            or study.get("part")!=pid or study.get("binding")!=m2_study.binding(item)
            or not m2_fit.current_review(study,interface)
            or (pin or interface.get("binding")) and pin!=interface):
        return None,"原选型与本版清单、款式或接口绑定不一致"
    line=m2_purchase._binding(item)
    if record and not any(m2_study.binding(r)==study["binding"] for r in record["items"]):
        return None,"采购清单已更改，原款式需按本版重新核对"
    pending=record.get("refresh_due",{}).get(line,[])
    observations=[obs for obs in [*prior.get(line,[]),*current]
                  if (obs.get("study") or {}).get("revision",base)==base]
    fresh=m2_study.project(observations,item,base,order,refresh_due=pending)
    if (not fresh or fresh["stage"]!="read" or fresh["version"]!=study.get("version")
            or fresh["platform"]!=study.get("platform")
            or not m2_fit.current_review(dict(fresh,review=study["review"]),interface)):
        return None,"缺少同版、同款且未被替换的初筛和详情回执"
    for source in (study,fresh):
        if (m2_study.screen_expired(source) or any(not c.get("detail") or m2_study.detail_expired(c["detail"],reference=True)
                                                  for c in source["choices"])):
            return None,"原始初筛或详情已过期，需重新选型"
    for choice in fresh["choices"]:
        detail=choice["detail"]
        if "sku_review" in detail:
            sku={k:v for k,v in detail["sku_review"].items() if k!="observations"}
            if not m2_study._sku_readback(dict(sku=sku,selected=detail.get("selected"),options=detail.get("options"))):
                return None,"详情与所选款式的回读不一致"
    return fresh,""


def recheck_build(store,state,report):
    """Recheck installed purchases against the candidate before freezing its bill and manual."""
    from . import m2_fit, m2_purchase, m2_sourcing, m2_study, m2_study_sources
    work=state["work"]
    slots={s["part"] for s in (work.get("layout") or {}).get("slots",[])}
    rows=work.get("sourcing",{})
    items=work.get("source_items",[])
    work.pop("fit_rechecks",None)
    tasks=[]
    for item in items:
        if item.get("part") in slots:
            key=m2_sourcing.key(item)
            study=rows.get(key,{}).get("study") or {}
            if study.get("stage")=="read":
                tasks.append((item,key,study))
    if not tasks:
        return {}
    base=work["revision"]
    order=work.get("batch") or work.get("order_id")
    record,current,prior=_build_receipts(store,state,work,order,base)
    saved=[state["entries"][i]["text"] for i in record.get("source_entries",[])
           if type(i) is int and 0<=i<len(state.get("entries",[])) and state["entries"][i].get("role")=="user"]
    values=dict(items=items,design={**report["design"],"layout":work["layout"]},
                checks=report.get("checks",[]),readback=report.get("measurements",{}),
                requests=list(dict.fromkeys([*saved,*work.get("requests",[])])),interfaces=report.get("interfaces",{}))
    results={}
    scope=m2_fit.build_scope(values)
    for item,key,old in tasks:
        ctx=m2_fit.context(item,values)
        basis=None
        if (base!=state.get("revision") or report.get("base")!=base or report.get("revision")!=base+1
                or report.get("project")!=store.base.name):
            fresh,reason=None,"原始选型与本次构建的工程或版本不一致"
        else:
            fresh,reason=_replay_build(old,item,ctx,work,record,current,prior)
        if not fresh:
            fresh=m2_study.compact(old)
            fresh.update(stage="historical",recommendation="",message=reason)
            m2_fit.review(fresh,ctx)
            fresh["review"].update(summary=reason,gaps=[reason])
        else:
            proof=m2_fit.proof_key(fresh)
            pointer=work.get("study_sources",{}).get(proof,record.get("study_sources",{}).get(proof))
            observations=[*prior.get(m2_purchase._binding(item),[]),*current]
            basis=m2_fit.build_basis(scope,fresh,ctx["interface"],pointer,observations)
            if isinstance(pointer,dict) and isinstance(pointer.get("receipts"),list):
                pointer=dict(pointer,receipts=[r for r in pointer["receipts"] if isinstance(r,dict) and
                             all(r.get(k)==fresh[k] for k in ("revision","order","screen","binding"))])
            evidence=m2_study_sources.resolve(store,pointer,study=fresh)
            m2_study.design_impact(fresh,values["design"],values["checks"])
            ctx["build_gaps"]=m2_fit.build_gaps(ctx)
            hard={r["label"] for r in ctx["requirements"] if r["hard"]}
            if any(r["hard"] and r["label"] not in hard for r in old["review"].get("requirements",[])):
                ctx["build_gaps"].append("原有硬性规格未全部纳入本次核对")
            # Do not use the newly built shape to pick one of several indistinguishable
            # variants. Carry only the unique, previously documented design target.
            choices=[c for c in old["choices"] if c.get("review",{}).get("status")=="verified"]
            if not choices:
                choices=[c for c in old["choices"] if c.get("review",{}).get("status")=="blocked"
                         and (c["review"].get("dimensions") or c["review"].get("features") or c["review"].get("locations"))]
            unique=len(choices)==1 and sum(i.get("part")==item["part"] for i in items)==1
            ctx["build_choice_gaps"]={c["url"]:[m2_fit.AMBIGUOUS_TARGET] for c in old["choices"]
                                      if not unique or c is not choices[0]}
            m2_fit.review(fresh,ctx,evidence)
        compact=m2_study.compact(fresh)
        for bucket in ("sourcing","retained_sourcing"):
            row=work.get(bucket,{}).get(key)
            if row and (bucket=="sourcing" or m2_study.compact(row.get("study") or {"choices":[]})==old):
                work[bucket]={**work[bucket],key:{**row,"study":compact}}
        review=fresh["review"]
        results[key]=dict(part=item["part"],base_revision=base,revision=report["revision"],basis=basis,
            before=(old.get("review") or {}).get("status"),status=review["status"],summary=review["summary"],
            gaps=review["gaps"],choices=[dict(selected=c["detail"].get("selected"),version=c["detail"].get("version"),
                status=c["review"]["status"],checks=c["review"]["checks"],gaps=c["review"]["gaps"])
                for c in fresh["choices"] if c.get("detail")])
    work["fit_rechecks"]=results
    return results


def team_context(work,interfaces):
    team = work.get("team")
    if not team:
        return {}
    if (any(team["interfaces"].get(k)!=interfaces.get(k) for t in team["tasks"] for k in t["reads"])
        or team["status"]=="complete" and not m2_team.is_current(team,interfaces,work["revision"])):
        return {"status":"stale","tasks":team["tasks"],"notice":"接口已变更，须按当前接口再次选择 team，旧建议不得沿用。"}
    return short_team(team)


def resolve_team_parts(store, work, active, decision):
    """Substitute only explicit, current part references before the normal proposal path."""
    items = decision.get("parts", [])
    prior = {p["id"]:p["code"] for p in (work.get("draft") or {}).get("parts", [])}
    refs = {}
    for index, item in enumerate(items):
        code = item.get("code")
        key = item.get("id")
        if isinstance(code, str) and code.startswith("team:"):
            refs[index] = code
        elif code == "" and key in prior:
            adopted = work.get("team_bindings", {}).get(key)
            if adopted and adopted["program_digest"] == digest(prior[key]):
                refs[index] = adopted["reference"]
    if not refs:
        return decision
    if work.get("readonly"):
        raise ValueError("只读咨询不能采纳候选零件")
    report = work.get("team")
    interfaces = links.resolve(store, work, active)
    if not report or not m2_team.is_current(report, interfaces, work["revision"]):
        raise ValueError("候选零件缺少当前版本的完整协作结果，或存在冲突，请重新分工")
    saved = m2_team.load_report(store, report["run_id"])
    if digest(saved) != digest(report):
        raise ValueError("协作档案与当前结果不一致，不能采纳候选零件")
    selected = {item["artifact"]["reference"]:(name, item) for name, item in saved["results"].items()
                if item.get("artifact")}
    resolved, bindings = list(items), {}
    for index, ref in refs.items():
        key = items[index]["id"]
        if ref not in selected or selected[ref][1]["part_id"] != key or key in bindings:
            raise ValueError(f"{key} 的协作引用已失效、重复或与零件 ID 不符，请复制当前 artifact.reference")
        task, record = selected[ref]
        links.ensure_fresh({k: interfaces[k] for k in record["basis"]})
        resolved[index] = {**items[index], "code":record["output"]["program"]}
        bindings[key] = {"reference":ref, "task":task, "run_id":report["run_id"],
                         "program_digest":record["artifact"]["program_digest"]}
    work.setdefault("team_bindings", {}).update(bindings)
    work.setdefault("trace", []).append({"action":"resolve_team_parts", "parts":bindings})
    return {**decision, "parts":resolved}


def limited(result,limit=13500):
    """Trim individual lists, preserving object keys and provenance for the model."""
    if len(json.dumps(result,ensure_ascii=False))<=limit:
        return result
    out = {}
    for key,val in result.items():
        if isinstance(val,list):
            size = max(500,limit//2) if key in ("fields","results","assets","rows","documents") else 2000
            if key=="results" and result.get("documents"):
                size = limit//4
            kept = []
            for row in val:
                cost = len(json.dumps(row,ensure_ascii=False))
                if cost>size:
                    break
                size -= cost
                kept.append(row)
            out[key] = kept
            if len(kept)<len(val):
                out[key+"_total"] = len(val)
        else:
            out[key] = val
    return out


def tools(session,state,decision,*,step=None):
    work = state["work"]
    calls = decision.get("calls",[])
    if not 1<=len(calls)<=5:
        raise ValueError("每轮可按顺序请求 1–5 个资源操作")
    for call in calls:
        if not resources.tools_left(work):
            work["observations"].append({"notice":"本轮资源调用次数已用完，请推进其他可做事项或记录受阻原因。"})
            session.save(state)
            break
        name = call["name"]
        try:
            args = json.loads(call["arguments"],parse_constant=lambda s: None)
        except ValueError:
            args = None
        work["step"] = step or resources.CATALOG.get(name,{}).get("purpose","检查请求参数").split("。")[0]
        if not step and name=="market_search" and isinstance(args,dict) and not work.get("offline"):
            from .m2_discovery import keywords
            try:
                work["step"] = "核对检索条件 · "+keywords(args.get("query",""))
            except (ValueError,TypeError):
                pass
        session.save(state)
        result = resources.invoke(session.store,work,name,args,origin="batch" if step else "agent")
        receipt = work["tool_history"][-1]
        work["trace"].append({"action":"tool",**receipt})
        work.setdefault("tool_results",[]).append({"name":name,"receipt":receipt["id"],"data":limited(result)})
        work["tool_results"] = work["tool_results"][-8:]
        metrics = work["metrics"]
        metrics["tool_calls"] = metrics.get("tool_calls",0)+1
        metrics["tool_s"] = round(metrics.get("tool_s",0)+receipt["elapsed_s"],3)
        if name=="select" and not result.get("error"):
            work["ready"] = None
            work.pop("reference",None)
        session.save(state)
        if getattr(m2_browser.current(),"quota_stopped",False):
            raise RuntimeError("视觉定位时用量不足或无法核对，已暂停后续操作。")


def _account(work,report,update_metrics):
    ident = report["run_id"]
    if ident in work.setdefault("counted_runs",[]):
        return
    work["counted_runs"].append(ident)
    stats,metrics = report["metrics"],work["metrics"]
    metrics["specialist_calls"] = metrics.get("specialist_calls",0)+stats["calls"]
    metrics["specialist_tokens"] = metrics.get("specialist_tokens",0)+sum(stats["usage"].get(k,0) for k in ("input_tokens","output_tokens"))
    metrics["specialist_s"] = round(metrics.get("specialist_s",0)+stats["elapsed_s"],3)
    metrics["specialist_cad_calls"] = metrics.get("specialist_cad_calls",0)+stats.get("cad_calls",0)
    metrics["specialist_cad_s"] = round(metrics.get("specialist_cad_s",0)+stats.get("cad_s",0),3)
    update_metrics(work,{"usage":stats["usage"]})
    work["trace"].append({"action":"team","run_id":ident,"status":report["status"],"metrics":stats})


def consult(session,state,active,tasks,update_metrics):
    work = state["work"]
    if work.get("readonly") and any(isinstance(t,dict) and t.get("part_id") for t in tasks):
        raise ValueError("只读咨询仅可复核，part_id 需留空")
    metrics = work["metrics"]
    prior = work.get("team")
    if work.get("pending_team"):
        prior = m2_team.load_report(session.store,work["pending_team"]["run_id"])
        _account(work,prior,update_metrics)
    remaining = 12-metrics.get("specialist_calls",0)
    tokens = 100000-metrics.get("specialist_tokens",0)
    if min(remaining,tokens)<=0:
        raise RuntimeError("本轮协作用量预算已达上限，请缩小复核范围")
    def refresh():
        return links.resolve(session.store,work,active)
    def progress(event):
        if event["event"]=="planned":
            work["pending_team"] = {"tasks":tasks,"run_id":event["run_id"]}
            session.save(state)
        if event["event"] in ("started","interfaces_changed","invalidated","superseded","reused"):
            part = next((t.get("part_id") for t in tasks if t["id"]==event.get("task")), None)
            work["step"] = ("接口变更，正在核对依赖" if event["event"] in ("interfaces_changed","invalidated","superseded")
                            else "设计候选零件 · "+part if part else "专业复核 · "+event.get("task",""))
            session.save(state)
    work["ready"] = None
    work.pop("reference",None)
    report = m2_team.run_team(session.store,work["revision"],tasks,refresh(),refresh=refresh,
        check=session.check,context={"project":session.store.base.name,"revision":work["revision"],
        "requirements_digest":digest(work.get("requests",[])),
        "scope":"按分工复核或提出单件程序，宿主独立执行。接口事实来自绑定记录，实物需另验。"},
        on_event=progress,previous=prior,max_calls=remaining,max_tokens=tokens)
    work.pop("pending_team",None)
    work["team"] = report
    _account(work,report,update_metrics)
    session.save(state)
    if report["status"] in ("paused","blocked"):
        work["pending_team"] = {"tasks":tasks,"run_id":report["run_id"]}
        session.save(state)
    if report["status"]=="blocked":
        raise RuntimeError("专业复核被阻断，可继续并复用已验任务。"+str(report["errors"])[:300])
    if report["status"]=="paused":
        raise RuntimeError("协作用量上限或模型额度不足，已保存专业任务进度。")


def record(work,report,*,scope=None):
    matches = {p["id"]:digest(p["code"]) for p in report.get("design",{}).get("parts",[]) if "code" in p}
    adopted = {k:v for k,v in work.get("team_bindings",{}).items() if matches.get(k)==v["program_digest"]}
    return {"tools":work.get("tool_history",[]),"sourcing":work.get("sourcing",{}),"readonly":bool(work.get("readonly")),
            "evidence_scope":scope or ("published" if report else "none"),
            "evidence_revision":report.get("revision"),"base_revision":work.get("revision"),
            "methods":resources.evaluate_methods(work,report),
            **({"adopted_team_parts":adopted} if adopted else {}),
            "team":short_team(work.get("team"))}


def run_evidence(store,state):
    """Only evaluate a candidate that passes the preview and publication integrity gate."""
    work = state["work"]
    if work.get("ready") or work.get("reference"):
        from .m1 import checked_candidate
        try:
            _, report = checked_candidate(store,state,allow_reference=True)
        except (ValueError,KeyError,TypeError,OSError,RuntimeError):
            return record(work,{},scope="invalidated")
        if work.get("ready"):
            return record(work,report,scope="draft")
        # An inherited draft predates the latest request. Never credit it as this turn's output.
        run = record(work,{},scope="previous_draft")
        run["reference_methods"] = report.get("resources",{}).get("methods",[])
        return run
    return record(work,{})


def project_state(store,state,active):
    work = state.get("work")
    live=links.pins(store)
    values=links.resolve(store,work or {},active,live=live)
    if work and work.get("sourcing"):
        work=dict(work)
        _refresh_reviews(store,work,active,values,state=state)
        state={**state,"work":work}
    run = run_evidence(store,state) if work else state.get("last_run",{})
    if work:
        # A read-only consultation restores its pre-existing design draft.
        # Show its receipts without attaching them to that draft or its release.
        recent = state.get("last_run",{}).get("tools",[])
        by_id = {item["id"]:item for item in run["tools"]}
        for item in recent:
            if item.get("revision")==state["revision"] and item.get("name") in (
                    "market_search","market_read","web_search","web_read","research_cache"):
                by_id.setdefault(item["id"],item)
        run["tools"] = sorted(by_id.values(),key=lambda item:item.get("at",""))
    if work and work.get("team"):
        run["team"] = team_context(work,values)
    return {"bindings":live,"interfaces":active.get("interfaces",{}),
            "research":run,"release_resources":active.get("resources",{})}


def offline(text):
    return bool(re.search(
        r"离线|(?:仅|只)(?:使用|用|查|看)?本地|offline|no\s+network|"
        r"(?:不允许|不需要|不必|不用|不许|不准|不可|不能|不要|无需|别|禁止|不)"
        r"(?:再|继续|重新|去|主动|给我|尝试|自行|\s){0,6}"
        r"(?:联网|上网|上外网|网搜|(?:访问|连接|使用)(?:网络|外网|互联网)|"
        r"(?:在线|网络)(?:搜索|检索|查询|查找))",text,re.I))
