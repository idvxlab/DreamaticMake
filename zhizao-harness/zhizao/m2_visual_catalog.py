"""Check one confirmed visual section against current manufacturer publications.

This is a separate read-only operation, after the browser has been released.
Only operation pointers are retained. All conclusions are rebuilt from the
bound section and the original manufacturer's snapshot, never from UI text.
"""
from datetime import datetime,timedelta,timezone
import json
import re
import sqlite3
import time

from . import m2_catalog_options as catalog, m2_fit as fit, m2_loop
from . import m2_dfrobot_cn as cn
from . import m2_research, m2_resources as resources, m2_sources, m2_study_sources as sources
from . import m2_visual_assessment as assessment, m2_visual_receipt as receipt, m2_visual_layout
from .m1_rules import digest
from .m1_store import _encode,_write

_ERRORS=(*receipt._ERRORS,sqlite3.Error,RuntimeError)
_BUDGET=6
_TRANSIENT={"source_timeout","network_unavailable"}


def allowed(state,record,inputs):
    """A shopping channel or generated resumption request is not a grant to use external catalogs."""
    entries=state.get("entries",[])
    ids=record.get("source_entries") or []
    if not ids and type(record.get("entry")) is int and record["entry"]>0:
        ids=[record["entry"]-1]
    if (not ids or any(type(i) is not int or not 0<=i<len(entries)
            or entries[i].get("role")!="user" or not entries[i].get("text","").strip() for i in ids)):
        return False
    requests=[entries[i]["text"] for i in ids]+list(inputs.get("requests") or [])
    if record.get("offline_origin") or record.get("offline") or record.get("marketplace_only"):
        return False
    for key in ("work","purchase_job"):
        job=state.get(key) or {}
        if job.get("marketplace_only") or job.get("offline"):
            return False
    return not any(m2_loop.offline(t) or sources._ONLY.search(t) for t in requests)


def _collision_code(value,quote):
    """Compare aliases only to veto shared identifiers, never to establish a match."""
    code=(sources._token(value) or sources._field_code(dict(value=value,quote=quote,source="参数表"))).casefold()
    maker,space,number=code.partition(" ")
    if space and maker in {v[0].casefold() for v in m2_sources.SITES.values()}:
        return number.removeprefix("#")
    return code


def _detail(data,claims):
    """The section already passed a complete one-group readback. Never mine the title for a part number."""
    options=data["table"]["options"]
    selected=claims["variant"]
    fields=[]
    for i,line in enumerate(claims["quotes"],1):
        key,value=(s.strip() for s in re.split("[:：=]",line,maxsplit=1))
        if sources._MODEL_FIELD.fullmatch(key) or sources._COMPONENT.search(key):
            fields.append(dict(name=key,value=value,quote=line,variant=selected,unit="",source=f"参数表第{i}行"))
    # A code explicitly repeated under another option cannot establish
    # the selected SKU, even if the option labels themselves omit the code.
    siblings={_collision_code(value,line) for s in data["table"]["sections"] if s["heading"]!=claims["heading"]
              for line in s["lines"] for name,value in [re.split("[:：=]",line,maxsplit=1)]
              if sources._MODEL_FIELD.fullmatch(name.strip())}
    codes={_collision_code(selected,selected),*(_collision_code(f["value"],f["quote"]) for f in fields)}
    unknown=["同款型号冲突"] if (siblings & codes)-{""} else []
    return dict(options=options,selected=selected,version=data["version"],parameters=claims["quotes"],fields=fields,unknown=unknown,
                selection=dict(requested=selected),sku_review=dict(status="confirmed",
                groups=[dict(name="规格",options=options,selected=selected)]),
                section=dict(title=claims["product"],heading=claims["heading"],variant=selected,
                             rows=len(claims["quotes"]),table_digest=data["table_digest"]))


def _transient(name,args,doc):
    if name=="read":
        return doc.get("status") in ("stale","unavailable") and doc.get("reason") in _TRANSIENT
    if name=="search" and args.get("publisher") and doc.get("status")=="incomplete" and not doc.get("results"):
        errors=doc.get("errors",[])
        return len(errors)==1 and errors[0].get("publisher")==args["publisher"] and errors[0].get("reason") in _TRANSIENT
    return False


def _collect(store,work,detail,ctx,guard,progress):
    """Use the same bounded lookup as procurement, without making any market receipt."""
    code,matched,_=sources._identify(detail)
    pointers=[]
    if not code:
        return pointers
    online=not work["offline"]
    retried=False
    local=[]
    def call(name,args,step):
        nonlocal retried
        if (len(work["tool_history"])>=_BUDGET or not resources.tools_left(work)
                or name not in ("knowledge","document","search","read")
                or not online and name in ("search","read")):
            return {},{}
        guard()
        doc=resources.invoke(store,work,name,args,origin="batch")
        if name=="knowledge" and args.get("query")==code:
            local.extend(doc.get("knowledge",[]))
        # One retry for this entire line, using the same approved public
        # request. A denial, rate-limit, empty result or changed scope ends it.
        if (online and not retried and len(work["tool_history"])<_BUDGET and resources.tools_left(work)
                and _transient(name,args,doc)):
            retried=True
            progress(catalog="retry")
            time.sleep(1.5)
            guard()
            with m2_sources.slow_retry():
                doc=resources.invoke(store,work,name,args,origin="batch")
        trace=work["tool_history"][-1]
        if name in ("read","document") and trace["status"]=="ok" and trace.get("version"):
            pointers.append(sources._pointer(trace))
        return doc,trace

    def related(doc,key,d):
        site=catalog.publisher(d)
        if (not site or doc.get("publisher")!=site or not sources._section_hint(d)
                or not (term:=catalog.category(doc,key)) or len(work["tool_history"])>_BUDGET-2):
            return
        # The regional catalogue can disambiguate a selected option by its
        # complete name. Send only the already approved family code. Keep two
        # operations for the general fallback if the index has no matching card.
        if site=="DFRobot" and not matched and len(work["tool_history"])<=_BUDGET-3:
            rows=local
            if online:
                index,_=call("search",dict(query=key,publisher=cn.SITE),"")
                rows=index.get("results",[])
            candidates=[r for r in rows if r.get("publisher")==site and r.get("url","").startswith(cn.ORIGIN)
                        and m2_sources.publisher(r["url"])==site and not r.get("stale") and not r.get("superseded")
                        and cn.same_title(r.get("title",""),d["selected"])]
            if len(candidates)==1:
                hit=candidates[0]
                other,ref=(call("read",dict(url=hit["url"]),"") if online
                           else call("document",dict(version=hit["version"]),""))
                if ref.get("status")=="ok" and other.get("url")==hit["url"] and _regional_match(other,d):
                    return
            if len(work["tool_history"])>_BUDGET-2:
                return
        if online:
            index,_=call("search",dict(query=term,publisher=site),"")
            rows=index.get("results",[])
        else:
            index,_=call("knowledge",dict(query=term),"")
            rows=[r for r in index.get("knowledge",[]) if not r.get("stale") and not r.get("superseded")]
        for row in catalog.leads(rows,site,term,d["section"]["heading"]):
            other,ref=(call("read",dict(url=row["url"]),"") if online
                       else call("document",dict(version=row["version"]),""))
            if (ref.get("status")=="ok" and other.get("url")==row["url"]
                    and not sources._other_variant(other,d) and catalog.agreement(d,other)):
                break

    sources._find_technical(code,detail,matched,ctx,call=call,online=online,actions=[],
                            alternatives=related,local_family=True)
    return pointers


def investigate(pending,*,cancelled=lambda:False,progress=lambda **_:None):
    """Run after /confirm, never inside a capture request, state save or projection."""
    from . import m1,m2_purchase
    from .m2_visual_agent import _StaleScope
    if not pending.version or getattr(pending,"excerpt",False) or getattr(pending,"_researched",False):
        return
    pending._researched=True
    store,index=pending.store,pending.index
    try:
        initial=receipt._receipt(store,index)
        data=json.loads(initial)
        if data["version"]!=pending.version or data["target"]!=pending.target or data["scope"]!=pending.task.scope:
            return
        claims,expires=receipt._claims(data)
        previous=receipt._receipt(store,index,catalog=True)

        def guard():
            pending.task.check()
            if (cancelled() or receipt._now()>=expires or receipt._receipt(store,index)!=initial
                    or receipt._receipt(store,index,catalog=True)!=previous):
                raise _StaleScope

        guard()
        state=store.read()
        record=state["purchase"]
        active=m1.current(store,state)
        sheet=m2_purchase.view(store,state,active)[1]
        inputs=fit.project_inputs(store,state,active,record)
        address=receipt._address(store,state,record,sheet,inputs)
        if pending.target!=receipt._target(address,record,sheet,index):
            return
        ctx=fit.context(record["items"][index],inputs)
        online=address["technical_online"]
        work=dict(revision=address["revision"],tool_history=[],offline=not online,readonly=True)
        progress(catalog="online" if online else "local")
        refs=_collect(store,work,_detail(data,claims),ctx,guard,progress)
        history=work["tool_history"]
        saved=dict(version=data["version"],documents=refs,
                   operations=[dict(id=t["id"],name=t["name"],status=t["status"]) for t in history])
        saved["checksum"]=digest(saved)
        raw=_encode(saved)
        with store.lock(timeout=.25):
            guard()
            _write(store.meta/receipt._FOLDER/f"{index+1}.catalog.json",raw)
        progress(catalog="complete",tools=len(history))
        return history
    except (_StaleScope,*_ERRORS):
        # A publication outage, cancellation or superseded task cannot roll
        # back merchant evidence, disable the queue or advance the order.
        progress(catalog="unavailable")
        return


def _regional_match(doc,detail):
    heading=(detail.get("section") or {}).get("heading","")
    return (doc.get("scope")=="manufacturer_catalog" and doc.get("manufacturer")==doc.get("publisher")=="DFRobot"
            and doc.get("url","").startswith(cn.ORIGIN) and m2_sources.publisher(doc["url"])=="DFRobot"
            and sources._section_hint(detail) and cn.same_title(doc["title"],detail["selected"])
            and catalog.marker(heading) and doc.get("variant")==heading and not sources._other_variant(doc,detail))


def _verified(store,pointer,detail,claims,ctx):
    """Replay both identities. A discarded variant is never evidence against the selected one."""
    doc=sources._operation(store,pointer,("read","document"))
    code,matched,_=sources._identify(detail)
    site=catalog.publisher(detail)
    if not code or not doc or site and doc.get("publisher")!=site:
        return
    exact=sources._model_matches(doc,code)
    if not exact and (matched or not site or not sources._section_hint(detail)):
        return
    out=dict(publisher=doc["publisher"],model=doc["model"],url=doc["url"],checks=[])
    if doc.get("scope")=="manufacturer_catalog":
        if matched or not _regional_match(doc,detail):
            return
        root=resources.library()
        m2_research.verify_snapshot(doc,pointer["version"])
        head=m2_research._head(root,doc["url"])
        if (not head or head[0]!=doc["version"] or m2_research.freshness(root,doc["url"])!="fresh"
                or m2_research.load(root,doc["version"])["url"]!=doc["url"]):
            return
        out.update(status="lead",summary="厂家中文目录的完整品名与选项一致。需核对到货货号和图纸适用版本，未采用共享附件。")
        return out,datetime.fromtimestamp(head[1],timezone.utc)+timedelta(seconds=m2_research.SPEC_TTL)
    authority=sources._evidence(doc,code if exact else doc["model"])
    if not authority:
        return
    conflict=sources._other_variant(doc,detail)
    if conflict:
        if not exact and not catalog.category(doc,code):
            return
        out.update(status="conflict",summary=conflict)
    elif not exact:
        if not catalog.agreement(detail,doc):
            return
        out.update(status="lead",summary="外形三维尺寸和工作电压范围都与所选款式一致。还缺能证明同款的厂家货号。")
    elif not matched:
        out.update(status="lead",summary="同一编号对应多个选项，不能确认这一款使用该规格。")
    else:
        # A conflict can mean either a different option or an actual failed
        # requirement. Only this branch has established the selected identity.
        out["same_variant"]=True
        choice=dict(url=claims["link"],detail=detail)
        authority.update(matched=True,choice_url=choice["url"],choice_version=detail["version"],selected=detail["selected"])
        sizes=[]
        facts,_=fit._facts(choice,dict(ctx,interface={}),[authority],published_boxes=sizes)
        facts=[f for f in facts if f.get("version")==doc["version"] and f["authoritative"]]
        rules=[r for r in ctx["requirements"] if r["hard"] and r["kind"]!="context"]
        pairs=set(assessment._intervals(rules))
        rules=[dict(r,required_interval=True) if r["key"] in pairs and r["op"] in (">=","<=") else r for r in rules]
        measured=fit._operator(ctx.get("interface") or {},choice,detail["selected"])
        checks=[fit._check(r,facts) for r in rules]
        inconsistent=False
        for i,(rule,check) in enumerate(zip(rules,checks)):
            if measured and {check["status"],fit._check(rule,measured)["status"]}=={"pass","fail"}:
                # A disagreement in either direction needs a version check.
                # Neither side may silently overturn the other.
                checks[i]=fit._check(rule,[*facts,*measured])
                inconsistent=True
        out["checks"]=sorted(checks,key=lambda c: {"fail":0,"pass":1,"unknown":2}[c["status"]])[:24]
        stale_source=terminal_conflict=False
        # A positively different operating interval on the very same SKU
        # cannot silently displace the selected option's electrical rating.
        merchant,_,_,space_conflict=assessment._section(claims,ctx,facts=[*facts,*measured],published=sizes)
        from . import m2_cap_fit
        body=m2_cap_fit.published(facts,ctx)
        body_conflict,electrical_conflict=m2_cap_fit.conflicts(claims,ctx,merchant,facts,body)
        from . import m2_plug_fit
        plug=m2_plug_fit.review(claims,ctx,[*facts,*measured])
        axis_sizes=fit._sizes(facts)
        if len(axis_sizes)==3:
            sizes.append([axis_sizes[k]["mm"] for k in ("length","width","height")])
        if space_conflict or body_conflict:
            out["reservation_check"]="source_conflict"
            if space_conflict:
                out["_layout"]=dict(basis="manufacturer",status="source_conflict")
        elif sizes and not assessment._screw_context(ctx) and (placement:=assessment.reservation(sizes[0],ctx)):
            out["reservation_check"]=placement
            if suggestion:=m2_visual_layout.compare(ctx,axis_sizes,sizes):
                out["_layout"]=suggestion
        for f in facts:
            if f.get("kind")=="operating_range":
                for _,_,record in merchant.get(f["key"],[]):
                    if f["key"]=="terminal_voltage" and record and (
                            record.get("kind")=="terminal_denied" or
                            record.get("kind")=="operating_range" and record["value"]!=f["value"]):
                        terminal_conflict=True
                    if record and record.get("kind")=="operating_range" and record["value"]!=f["value"]:
                        stale_source=True
        failed=[c["label"] for c in checks if c["status"]=="fail"]
        if failed:
            out.update(status="conflict",summary="对应型号的厂家规格不满足"+fit._short(failed)+"。请换款后重新复核。")
        elif inconsistent:
            out.update(status="conflict",summary="对应款式的实测与厂家规格判定不同，保留原实测并复核版本。")
        elif plug and plug["basis"]=="conflict":
            out.update(status="conflict",summary=plug["summary"])
        elif space_conflict or body_conflict:
            out.update(status="conflict",summary="外形尺寸资料不一致，需要核对同款尺寸图和测量范围，再决定是否调整布局。")
        elif electrical_conflict:
            out.update(status="conflict",summary="同款电容量或额定电压的标注与厂家规格不同，先核实完整料号、版本与单位。")
        elif terminal_conflict:
            out.update(status="conflict",summary="同款的电源输入端子或允许电压范围与厂家资料不一致，请核对版本和引脚定义。")
        elif stale_source:
            out.update(status="conflict",summary="厂家与商家标注的工作电压范围不同，需核对版本和工况。")
        else:
            passed=sum(c["status"]=="pass" for c in out["checks"])
            out.update(status="matched",summary=f"已核对所选型号，{passed} 项硬性条件有厂家依据。仍需确认实物版本和安装接口。")
            if body:
                out["body_review"]=body
            if plug and plug["basis"] in ("manufacturer","measurement"):
                out["plug_review"]=plug
            if out.get("reservation_check")=="oversize":
                out["summary"]+="按厂家外形尺寸，轴对齐换向后仍超出预留，需比较换件和重新布局。"
    head=m2_research._head(resources.library(),doc["url"])
    if not head or head[0]!=doc["version"]:
        return
    return out,datetime.fromtimestamp(head[1],timezone.utc)+timedelta(seconds=m2_research.SPEC_TTL)


def _report(store,data,claims,ctx,saved,expiry):
    detail=_detail(data,claims)
    code,matched,why=sources._identify(detail)
    online=data["target"]["technical_online"]
    docs=[]
    unavailable=False
    for p in saved["documents"]:
        if p["revision"]!=data["target"]["revision"]:
            continue
        try:
            result=_verified(store,p,detail,claims,ctx)
        except _ERRORS:
            result=None
        if result and result[1]>receipt._now():
            doc,due=result
            if doc not in docs:
                docs.append(doc)
                expiry=min(expiry,due)
        else:
            unavailable=True
    # Keep the bound document(s) even when several rejected leads were
    # consulted first. A second applicable publication needs version review.
    docs.sort(key=lambda d:d.get("same_variant") is not True)
    docs=docs[:3]
    exact=next((d for d in docs if d["status"]=="matched"),None)
    lead=next((d for d in docs if d["status"]=="lead"),None)
    refused=next((d for d in docs if d["status"]=="conflict"),None)
    prefix="" if online else "按检索范围仅查本地资料。"
    if sum(d.get("same_variant") is True for d in docs)>1:
        status,summary="conflict","同款对应多份厂家资料，需先确认适用版本，暂不采用其中的规格。"
    elif exact:
        status,summary="matched",exact["summary"]
    elif lead:
        status="lead"
        summary=(f"已排除 {refused['model']}。" if refused else "")+f"京东所选款式能否对应厂家货号 {lead['model']} 仍待确认。"
    elif refused and matched:
        status,summary="conflict",refused["summary"]
    elif refused and any(t["status"] in ("incomplete","unavailable","stale","error") for t in saved["operations"]):
        status,summary="unavailable","已排除不符的款式。另一份厂家资料暂时无法读取，当前款式仍待确认。"
    elif refused:
        status,summary="unresolved","已排除不符的厂家款式，未找到当前款式的独立资料。"
    elif not code:
        status,summary="unresolved",why
    elif unavailable or any(t["status"] not in ("ok","no_match") for t in saved["operations"]):
        status,summary="unavailable","厂家资料已失效、暂不可用或不能与当前款式对应。"
    else:
        status="unresolved" if online else "restricted"
        summary="没有可确认同款的有效厂家资料，保留待核项。"
    return dict(status=status,summary=(prefix+summary)[:400],documents=docs,expires_at=expiry.isoformat()),expiry


def _bound_document(report):
    """Only current projections rebuilt by _verified can supply engineering evidence."""
    try:
        if datetime.fromisoformat(report["expires_at"])<=receipt._now():
            return {}
    except (KeyError,TypeError,ValueError,OverflowError):
        return {}
    docs=[d for d in report.get("documents",[]) if d.get("same_variant") is True]
    if len(docs)==1 and docs[0].get("status")==report.get("status") in ("matched","conflict"):
        return docs[0]
    return {}


def scoped_checks(review,status):
    """Hard findings about this option and this line, excluding rejected catalog leads."""
    report=review.get("technical") or {}
    if (status not in ("pass","fail") or report.get("status")!=("matched" if status=="pass" else "conflict")
            or status=="pass" and review.get("status")=="mismatch"):
        return []
    hard={(c["key"],c["label"]) for c in review.get("checks",[]) if c.get("hard") is True}
    return [c for c in _bound_document(report).get("checks",[]) if c.get("hard") is True
            and c.get("status")==status and (c.get("key"),c.get("label")) in hard]


def enrich(store,index,data,claims,ctx,review,expiry):
    """Display must not do I/O outside the project and local publication library."""
    try:
        raw=receipt._receipt(store,index,catalog=True)
        if not raw:
            return review,expiry
        saved=json.loads(raw)
        if (not isinstance(saved,dict) or set(saved)!={"checksum","version","operations","documents"}
                or saved["version"]!=data["version"] or saved["checksum"]!=digest({k:v for k,v in saved.items() if k!="checksum"})
                or not isinstance(saved["documents"],list) or len(saved["documents"])>_BUDGET
                or not isinstance(saved["operations"],list) or len(saved["operations"])>_BUDGET):
            return review,expiry
        report,due=_report(store,data,claims,ctx,saved,expiry)
        updated=dict(review,technical=report)
        doc=_bound_document(report)
        # Never expose directions from unbound documents or an excluded variant.
        for candidate in report["documents"]:
            suggestion=candidate.pop("_layout",None)
            if (candidate is doc and suggestion and (suggestion["status"]=="source_conflict" or
                    doc["status"]=="matched" and review["status"]!="mismatch")):
                updated["layout_review"]=suggestion
                from . import m2_visual_layout
                if note:=m2_visual_layout.explain(suggestion):
                    updated["layout_note"]=note
        if doc.get("reservation_check")=="source_conflict":
            updated["reservation_check"]="source_conflict"
            if updated["status"]=="blocked":
                updated["summary"]="同款外形尺寸不一致，需先核对版本与测量范围。"
        elif doc.get("status")=="matched":
            if doc.get("reservation_check"):
                updated["reservation_check"]=doc["reservation_check"]
            if doc.get("body_review"):
                other=[d for d in updated.get("design_reviews",[]) if d["area"]!="body"]
                updated["design_reviews"]=[*other,dict(area="body",basis="manufacturer",**doc["body_review"])]
            if doc.get("plug_review"):
                other=[d for d in updated.get("design_reviews",[]) if d["area"]!="plug"]
                updated["design_reviews"]=[*other,doc["plug_review"]]
        if (report["status"]=="conflict" or updated.get("reservation_check")=="source_conflict") and updated.get("sheet_check"):
            withdrawn=updated.pop("sheet_check")
            updated["notes"]=[n for n in updated.get("notes",[]) if n!=withdrawn.get("summary")]
        if report["status"]=="conflict" and updated.get("design_reviews"):
            # Never ask the planner to revise a design against conflicting
            # drawings. Keep the merchant section visible for manual comparison.
            updated.pop("design_reviews")
        if passed:={c["label"] for c in scoped_checks(updated,"pass")}:
            updated["gaps"]=[label for label in review["gaps"] if label not in passed]
        if scoped_checks(updated,"fail"):
            updated["status"]="mismatch"
        return updated,due
    except _ERRORS:
        return review,expiry
