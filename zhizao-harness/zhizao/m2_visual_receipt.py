"""Project-local, explicitly retained merchant observations from the visual extension.

A selected section has no search receipt, price, stock or equivalent technical
authority. Keep it out of the order ledger, manufacturer library and CAD. Re-read
the binding and assess the public table against the actual line on every view.
"""
from datetime import datetime, timedelta, timezone
import json
import re

from . import m2_fit, m2_interfaces, m2_leads, m2_order, m2_study, m2_visible_section
from .m1_rules import digest
from .m2_visual_alternatives import matches_lock
from .m1_store import _check, _directory, _encode, _write


_MAX_BYTES=480*1024
_SHA=re.compile("[0-9a-f]{64}")
_FOLDER="visual-candidates"
_ERRORS=(ValueError,TypeError,KeyError,IndexError,OSError,OverflowError,AttributeError,RecursionError)


def _now():
    return datetime.now(timezone.utc)


def _receipt(store,index,*,catalog=False,excerpt=False):
    folder=store.meta/_FOLDER
    path=folder/(str(index+1)+(".catalog.json" if catalog else ".excerpt.json" if excerpt else ".json"))
    try:
        _check(folder,directory=True)
        _check(path)
    except FileNotFoundError:
        return None
    with path.open("rb") as stream:
        raw=stream.read(_MAX_BYTES+1)
    if not raw or len(raw)>_MAX_BYTES:
        raise ValueError("视觉候选记录不完整或超限")
    return raw


def _address(store,state,record,sheet,inputs):
    # The generation guards an interactive capture. A read-only redisplay can
    # survive unrelated progress saves, but never a changed bill or assembly.
    from .m2_visual_catalog import allowed
    return dict(project=store.base.name,revision=state["revision"],active=state["active"],
                order=m2_order.identity(record),source_revision=record["source_revision"],
                sheet=sheet["id"],site="JD",pins=digest(m2_interfaces.pins(store)),
                technical_online=allowed(state,record,inputs),interfaces=digest(inputs["interfaces"]),
                design=m2_fit.build_scope(inputs),order_digest=digest(record))


def _target(address,record,sheet,index):
    item=record["items"][index]
    row=sheet["items"][index]
    query=row.get("next_query",row.get("query"))
    if (not query or not any(c.get("platform")=="JD" for c in row["channels"])
            or record.get("offline") or "JD" not in record.get("platforms",[])
            or record["revision"]!=address["revision"] or item["name"]!=row["name"]):
        raise ValueError("采购行已变化")
    return dict(**address,line=index+1,binding=m2_study.binding(item),query_digest=digest(query))


class _Expired(ValueError):
    """An intact but old receipt is a scheduling hint only."""


def _claims(data, *, historical=False, excerpt=False):
    """Validate only the original selected public section, never a cached verdict."""
    if (not isinstance(data,dict) or set(data)-{"excluded"}!={"target","scope","frame_sha256","table","table_digest",
            "heading","observed_at","version"} or
            not all(isinstance(data[k],str) and _SHA.fullmatch(data[k])
                    for k in ("scope","frame_sha256","table_digest","version")) or
            data["version"]!=digest({k:v for k,v in data.items() if k!="version"}) or
            data["table_digest"]!=digest(data["table"])):
        raise ValueError("视觉候选摘要不匹配")
    if (not isinstance(data["table"],dict) or (data["table"].get("single")=="grid")!=excerpt
            or excerpt and (historical or "excluded" in data)):
        raise ValueError("商家摘录与款式回读不可混用")
    observed=datetime.fromisoformat(data["observed_at"])
    expiry=observed+timedelta(seconds=m2_leads.STUDY_TTL if historical else m2_leads.TTL["market_read"])
    now=_now()
    if expiry<=now:
        raise _Expired("视觉回读已过期")
    if now<observed:
        raise ValueError("视觉回读不在有效期内")
    claims=m2_visible_section.extract(data["table"],data["heading"],"JD")
    if not claims:
        raise ValueError("所选款式及对应参数不能独立回读")
    return claims,expiry


class Pending:
    """Single-use sink. Only the extension's final confirmation invokes commit."""
    def __init__(self,store,task):
        self.store=store
        self.task=task
        self.version=None
        self.excerpt=False
        self.following_excerpt=False
        self.first_item=None
        self.used=False
        self.started=_now()
        source=task._source
        if (source.get("simulated") is not False or source.get("environment")!="JD"
                or not getattr(task,"_visual_target",None) or task._visual_store is not store):
            raise ValueError("仅接受本项目的专用京东视觉回读")
        self.target=task._visual_target
        self.index=self.target["line"]-1
        self.previous=_receipt(store,self.index)
        self.previous_excerpt=_receipt(store,self.index,excerpt=True)
        task.check()

    def after_excerpt(self):
        """A fresh sink for the same row, only after the excerpt is on disk."""
        if not self.used or not self.excerpt or not self.version or self.task._specified:
            raise ValueError("缺少本次已保存的商品表格")
        fresh=Pending(self.store,self.task)
        if fresh.previous!=self.previous or not fresh.previous_excerpt:
            raise ValueError("采购记录已变化")
        data=json.loads(fresh.previous_excerpt)
        first,_=_claims(data,excerpt=True)
        if (data["version"]!=self.version or data["target"]!=self.target or data["scope"]!=self.task.scope):
            raise ValueError("原物料的摘录已变化")
        fresh.following_excerpt=True
        fresh.first_item=int(first["item_number"])
        return fresh

    def commit(self,review):
        if self.used:
            return False
        self.used=True
        from .m2_visual_agent import _StaleScope
        try:
            return self._commit(review)
        except _StaleScope:
            return False
        except _ERRORS:
            return False

    def _commit(self,review):
        task=self.task
        out=review.outcome or {}
        if (review.task is not task or review.cancelled.is_set() or out.get("status")!="candidate"
                or not getattr(task,"_section_readback",None) or not review.checked_table
                or not task.trace or task.trace[-1].get("action")!="read_section"
                or task.trace[-1].get("result")!="applied"):
            return False
        frame,table_digest=task._section_readback
        if (frame!=out.get("frame_sha256") or digest(review.checked_table)!=table_digest or
                not self.started<=review.checked_at<=_now()):
            return False
        data=dict(target=self.target,scope=task.scope,frame_sha256=frame,table_digest=table_digest,
                  observed_at=review.checked_at.isoformat(),table=review.checked_table,heading=out["evidence"]["heading"])
        excerpt=review.checked_table.get("single")=="grid"
        if excerpt and (task._specified or self.following_excerpt):
            return False
        if self.following_excerpt and not self._different_item(out["evidence"]):
            return False
        if not excerpt and (excluded:=task.screening.summary(out["evidence"])):
            data["excluded"]=excluded
        data["version"]=digest(data)
        if (_claims(data,excerpt=excerpt)[0]!=out["evidence"] or
                not excerpt and not matches_lock(data["table"],out["evidence"],task._specified)):
            return False
        raw=_encode(data)
        if len(raw)>_MAX_BYTES:
            return False
        with self.store.lock(timeout=.25):
            task.check()
            if (review.cancelled.is_set() or self.previous!=_receipt(self.store,self.index)
                    or (excerpt or self.following_excerpt)
                        and self.previous_excerpt!=_receipt(self.store,self.index,excerpt=True)
                    or self.store.base.name!=self.target["project"]):
                return False
            folder=_directory(self.store.meta/_FOLDER)
            _write(folder/(str(self.index+1)+(".excerpt.json" if excerpt else ".json")),raw)
            self.excerpt=excerpt
            self.version=data["version"]
        return True

    def _different_item(self,evidence):
        """A second receipt requires a return to results and a distinct numeric JD item."""
        step=self.task._grid_step
        match=re.fullmatch(r"https://item\.jd\.com/([1-9][0-9]{0,19})\.html",evidence.get("link",""))
        if not match or int(match[1])==self.first_item or step is None:
            return False
        moves=[s["action"] for s in self.task.trace[step:-1]
               if s.get("result")=="applied" and s["action"] in ("back","click")]
        return bool(moves and moves[-1]=="click" and "back" in moves)


def _notes(data,ctx):
    # These are search process notes only. Never hand them to the planner,
    # technical catalog or fitting checks as claims about any option.
    rows=data.get("excluded")
    if not isinstance(rows,list) or not 1<=len(rows)<=4:
        return []
    labels={r["label"] for r in ctx["requirements"] if r.get("hard") is True}
    for note in rows:
        if (not isinstance(note,dict) or set(note)!={"different_product","conflicts"}
                or type(note["different_product"]) is not bool or not isinstance(note["conflicts"],list)
                or not 1<=len(note["conflicts"])<=8
                or not all(isinstance(s,str) and s in labels for s in note["conflicts"])):
            return []
    return rows


def _project_excerpt(store,index,address,record,sheet,row,expiries):
    """Show the numbered merchant grid without inventing a model or a purchase verdict."""
    if record["items"][index].get("specified"):
        return
    raw=_receipt(store,index,excerpt=True)
    if raw is None:
        return
    data=json.loads(raw)
    if data["target"]!=_target(address,record,sheet,index):
        return
    claims,expiry=_claims(data,excerpt=True)
    row["visual_excerpt"]=dict(status="excerpt",**claims,version=data["version"],
                               observed_at=data["observed_at"],expires_at=expiry.isoformat())
    expiries.append(expiry)


def project(store,state,record,sheet,inputs,expiries,contexts):
    """Add a separate read-only projection *after* computing the purchase ID."""
    if record.get("offline") or "JD" not in record.get("platforms",[]):
        return
    from . import m2_visual_empty
    has_empty=m2_visual_empty.available(store)
    try:
        if not has_empty:
            _check(store.meta/_FOLDER,directory=True)
        address=_address(store,state,record,sheet,inputs)
    except _ERRORS:
        return
    from .m2_visual_assessment import assess
    from . import m2_visual_catalog
    for index,row in enumerate(sheet["items"]):
        # An invalid, expired or missing excerpt cannot hide another
        # independently confirmed observation or affect its refresh time.
        try:
            _project_excerpt(store,index,address,record,sheet,row,expiries)
        except _ERRORS:
            pass
        try:
            raw=_receipt(store,index)
            if not raw and not has_empty:
                continue
            target=_target(address,record,sheet,index)
            if has_empty:
                m2_visual_empty.project(store,target,raw,row,expiries)
            if not raw:
                continue
            data=json.loads(raw)
            if data["target"]!=target:
                continue
            historical=False
            try:
                claims,expiry=_claims(data)
            except _Expired:
                # Preserve the original time. A historical extract is never
                # a current offer, a page grant, or evidence for the planner.
                row["visual_refresh_due"]=datetime.fromisoformat(data["observed_at"]).isoformat()
                historical=True
                claims,expiry=_claims(data,historical=True)
            ctx=contexts[index] or m2_fit.context(record["items"][index],inputs)
            if not matches_lock(data["table"],claims,record["items"][index].get("specified")):
                continue
            # The exact URL and SKU may already have an operator measurement,
            # even when this project has no usable manufacturer publication.
            detail=m2_visual_catalog._detail(data,claims)
            measured=m2_fit._operator(ctx.get("interface") or {},dict(url=claims["link"],detail=detail),claims["variant"])
            observation={}
            review=assess(claims,ctx,facts=measured,observation=observation)
            review,expiry=m2_visual_catalog.enrich(store,index,data,claims,ctx,review,expiry)
            if review["status"] not in ("blocked","mismatch"):
                continue
            if historical:
                failed=[c["label"] for c in review["checks"] if c["hard"] is True and c["status"]=="fail"]
                failed.extend(c["label"] for c in m2_visual_catalog.scoped_checks(review,"fail"))
                row["visual_history"]=dict(status="history", version=data["version"],
                    observed_at=data["observed_at"],expires_at=expiry.isoformat(),
                    **{k:claims[k] for k in ("product","variant","heading","quotes")},
                    conflicts=list(dict.fromkeys(failed))[:8],
                    retry_allowed=not bool(record["items"][index].get("specified")))
                expiries.append(expiry)
                continue
            from . import m2_decision
            review["decision"]=m2_decision.evaluate(ctx,review,variant=claims["variant"],link=claims["link"],
                revision=record["revision"],version=data["version"],observation=observation)
            row["visual_review"]=dict(status="candidate",retained=True,**claims,version=data["version"],
                observed_at=data["observed_at"],expires_at=expiry.isoformat(),review=review)
            if review["status"]=="mismatch":
                row["visual_review"]["retry_allowed"]=not bool(record["items"][index].get("specified"))
            if notes:=_notes(data,ctx):
                row["visual_review"]["excluded"]=notes
            expiries.append(expiry)
        except _ERRORS:
            # Corrupt or old auxiliary data must never disable the real queue.
            continue


def _sheet_signal(review):
    """Expose only project geometry and a conditional yield, never a pack or inventory count."""
    check=review.get("sheet_check") or {}
    if ((review.get("technical") or {}).get("status")=="conflict" or
            review.get("reservation_check")=="source_conflict" or
            check.get("status") not in ("unknown","design_conflict","mismatch","nominal_fit") or
            check.get("design_status") not in ("unknown","matched","declared","design_conflict")):
        return {}
    signal=dict(status=check["status"],design_status=check["design_status"])
    def positive(n):
        return type(n) in (int,float) and 0<n<1e7
    size=check.get("min_size_mm")
    if isinstance(size,(list,tuple)) and len(size)==2 and all(positive(v) for v in size):
        signal["min_size_mm"]=list(size)
    if positive(thickness:=check.get("required_thickness_mm")):
        signal["required_thickness_mm"]=thickness
    count=check.get("sets_per_sheet")
    if (check["status"]=="nominal_fit" and check["design_status"] in ("matched","declared")
            and review.get("status")!="mismatch" and type(count) is int and count>0):
        signal.update(sets_per_sheet=count,zero_kerf=True,rotation_allowed=True)
    return dict(sheet_check=signal)


def guidance(store,state,active,work):
    """Only bounded engineering signals go to planning, not untrusted page text."""
    record=state.get("purchase")
    if (not record or not work.get("order_id") or work["order_id"]!=m2_order.identity(record)
            or work.get("revision")!=record.get("revision") or
            not (store.meta/_FOLDER).is_dir()):
        return []
    from . import m2_purchase, m2_visual_catalog
    sheet=m2_purchase.view(store,state,active)[1]
    if not sheet:
        return []
    items=work.get("source_items",[])
    result=[]
    for index,row in enumerate(sheet["items"]):
        candidate=row.get("visual_review")
        if (not candidate or index>=len(items) or
                m2_study.binding(items[index])!=m2_study.binding(record["items"][index])):
            continue
        # A long projection may cross the earlier of the merchant and
        # publication deadlines before the planner consumes it.
        try:
            if datetime.fromisoformat(candidate["expires_at"])<=_now():
                continue
        except (KeyError,TypeError,ValueError,OverflowError):
            continue
        review=candidate["review"]
        technical=review.get("technical") or {}
        conflicts=[c["label"] for c in review["checks"] if c["hard"] is True and c["status"]=="fail"]
        conflicts.extend(c["label"] for c in m2_visual_catalog.scoped_checks(review,"fail"))
        result.append(dict(line=index+1,part=items[index].get("part"),site="JD",status=review["status"],
            conflicts=list(dict.fromkeys(conflicts))[:8],
            missing=[c["label"] for c in review["checks"] if c["hard"] and c["label"] in review["gaps"]][:8],
            **({"manufacturer_check":technical["status"]} if technical else {}),
            **_sheet_signal(review),
            **({"reservation_check":review["reservation_check"]} if review.get("reservation_check") else {}),
            **({"layout_review":review["layout_review"]} if review.get("layout_review") else {}),
            **({"design_reviews":[dict(area=v["area"],status=v["status"],basis=v.get("basis","merchant"),signals=v["signals"])
                                  for v in review["design_reviews"]]} if review.get("design_reviews") else {}),
            recheck_peak_current=bool(review.get("power_check")),
            version=candidate["version"],expires_at=candidate["expires_at"]))
    return result[:24]
