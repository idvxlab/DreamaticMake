"""Translate material needs into read-only marketplace observations for one project turn."""
import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy

from . import m2_discovery, m2_fit, m2_loop, m2_purchase as purchase, m2_resources, m2_sources, m2_study

_LABEL = {"JD":"京东", "Taobao":"淘宝"}
_active_search=ContextVar("active_sourcing_row",default=None)


@contextmanager
def _search_scope(work,item,ctx,query,review):
    # A verified earlier user requirement can survive a short "continue"
    # request. Authorize only the exact public query derived for this row.
    token=_active_search.set((item,query,review))
    try:
        if review:
            with m2_study.capture(work,item,context=ctx,search_query=query):
                yield
        else:
            yield
    finally:
        _active_search.reset(token)


def scope_result(result,work):
    """Bind a refined query to the original line without contaminating the public cache."""
    active=_active_search.get()
    if active and not active[2] and active[1]!=active[0]["query"] and active[1]==result.get("query"):
        return {**result,"line_scope":{"binding":m2_study.binding(active[0]),"order":work.get("batch"),
                                       "revision":work["revision"],"query":active[1]}}
    return result

_REFRESH = re.compile(r"重新(?:检索|搜|查)|再搜|刷新|重查|重新找")
_UNSCOPED_NUMBER = re.compile(r"#\s*[a-z0-9]|(?:^|\s)\d{3,}(?:$|\s(?![a-zA-Z°Ωμ]|毫米|厘米|转|伏|安|瓦|克|米|度|毫秒|赫兹))",re.I)


def channels(work):
    return [p for p in purchase.scope(work["requests"],work.get("prior_platforms")) if p in _LABEL]


def known_models(work):
    publishers = {site for site,_ in m2_sources.SITES.values()}
    models = publishers | set(work.get("technical_models",[])) | set(purchase.catalogue({},work).values())
    for trace in work.get("tool_history",[]):
        models.update(trace.get("catalogue_models",[]))
    return models


def explicit(text,term):
    if not term or len(term)>48 or term.casefold() not in text.casefold():
        return False
    # A negative example, pasted history or a request for substitutions is not a lock.
    if re.search(r"不(?:用|限|要|指定|拘)|别用|替代|平替|代替|换掉|不要带|排除|举例|比如|例如|类似|相似|参照|仿照|参考",text):
        return False
    return bool(re.search(r"(?:指定|只(?:要|找|搜|买|查)|就要|原装|同款|必须|认准|按型号|精确|买|找|搜|查)"
                          r"[^，。；\n]{0,18}(?<![a-z0-9])"+re.escape(term)+r"(?![a-z0-9_-])",text,re.I))


def _owned(text,term):
    """An identified part already on the bench may constrain an offline design.

    This never authorizes a branded marketplace query or increments inventory.
    """
    if not term or len(term)>48 or not re.search(r"[A-Za-z0-9]",term):
        return False
    if re.search(r"假设|假如|如果|比如|举例|不用|不要|不指定|别用|替代|平替|代替|换掉|排除|不确定|可能有",text):
        return False
    return bool(re.search(r"(?:我(?:已经|手头|目前|现在)?有|我已买了?|我已购入|我自备|手上有|手头有|现有)"
                          r"[^，,。；;、\n]{0,18}(?<![a-z0-9])"+re.escape(term)+r"(?![a-z0-9_-])",text,re.I))


def guard(query,work):
    """Apply to direct model tool calls too. A catalogue hit is never a user constraint."""
    request = work["requests"][-1]
    from . import m2_market_terms
    active=_active_search.get()
    if (not active or query!=active[1]) and m2_market_terms.unrequested_implementation(query,request):
        raise ValueError("检索词包含未指定的程序、引脚或信号条件。请按通用品类检索，将本版实现细节留在工程复核中。")
    for token in m2_market_terms.model_tokens(query):
        if not explicit(request,token):
            raise ValueError("检索词疑似含未指定型号，请先按通用品类查找，打开候选后再核对型号。")
    for term in purchase.identity_terms(known_models(work)):
        match = term.search(query)
        if match and not explicit(request,match[0]):
            raise ValueError("检索词含未指定的技术参考品牌或货号。请用 source 提交通用品类和必要条件。")


# An assumed device family is useful for the local engineering review. It
# must not lock the initial search to that family. Keep units, thread sizes
# and explicit interface standards such as USB, I2C and power ratings.
_ASSUMED_MODEL=re.compile(r"(?<![A-Za-z0-9])(?!(?:USB|IEEE|IEC|ISO|DIN|GB|AWG|IP|RJ|CAT|RS|PWM|GPIO)[- ]?\d)"
                           r"[a-z]{2,}[-_]?\d{2,}[a-z0-9_-]*(?![A-Za-z0-9])",re.I)


def need(item,work):
    """Build a query from the allowed need fields only. Never concatenate the BOM or a title."""
    if not isinstance(item,dict) or not isinstance(item.get("specs"),list) or len(item["specs"])>8:
        raise ValueError("请按物料提交简短品类和至多 8 个有依据的条件")
    from . import m2_market_terms
    category = m2_discovery.keywords(item["name"])
    identities=list(purchase.identity_terms(known_models(work)))
    if any(pattern.search(category) for pattern in identities):
        raise ValueError("品类混入了技术参考身份。去除品牌货号，用户点名的原款单填 specified。")
    category=m2_market_terms.safe_category(category)
    if len(category)>44 or not re.search(r"[A-Za-z\u4e00-\u9fff]",category):
        raise ValueError("请给出简短的通用品类")
    terms = [category]
    specs = []
    from . import m2_requirements, m2_usb, m2_processing, m6_stock_limits
    if m2_processing.is_finish(category):
        raise ValueError("请将加工后要求单列在 specs，品类只写采购的物料。")
    for index,spec in enumerate(item["specs"],1):
        if not isinstance(spec,dict) or spec.get("basis") not in ("user","design","assumption"):
            raise ValueError("条件需注明来自用户、设计或假设")
        raw=spec["value"]
        if not isinstance(raw,str) or len(raw)>32:
            raise ValueError("每个条件限 32 字")
        stock=m2_processing.stock_text(raw,structured=True)
        if not stock:
            specs.append(spec)
            continue
        original=spec
        spec=m2_requirements.layout_spec(dict(spec,value=stock),item,work.get("layout"))
        specs.append(original if raw!=stock else spec)
        raw=spec["value"]
        if re.search(r"螺钉|螺丝|螺栓",category):
            # Structured head bounds stay local. Only skip an entire spec
            # when every clause is accounted for by the strict parser.
            parsed=m6_stock_limits.parse({"specs":[spec]})
            clauses=[s.strip() for s in re.split("[，、,；;。]",raw)]
            recognized=[parsed[k]["value"] for k in ("diameter","height") if parsed[k]]
            if recognized and sorted(clauses)==sorted(recognized):
                continue
        if (m2_requirements.provisional_current(spec) or
                spec["basis"]=="assumption" and _ASSUMED_MODEL.search(raw) or m2_usb.assumed_connector(item,spec)):
            # Do not publish fragments such as "兼容 … 系列" on their own.
            # The original assumption stays in specs. Numeric constraints
            # from independent hard requirements are merged in search_plan.
            continue
        if m2_requirements.wiring_note(raw):
            raw=" ".join(c for c in re.split("[,，;；。]",raw) if not m2_requirements.wiring_note(c)).strip()
            if not raw:
                continue
        public=re.sub(r">=|≥","至少",re.sub(r"<=|≤","不超过",raw))
        value=m2_discovery.keywords(public.replace("<","小于").replace(">","大于"))
        if len(value)>32:
            raise ValueError("每个条件限 32 字")
        if any(pattern.search(value) for pattern in identities) or any(m2_market_terms.model_tokens(value)):
            continue
        if work.get("layout") and m2_requirements.provisional_size(spec):
            # Keep the drawing assumption in the local review and in the SKU
            # prompt, never narrow discovery to this provisional part envelope.
            continue
        if m2_requirements.assembly_only(raw,item):
            continue
        if _UNSCOPED_NUMBER.search(value) and "layout" in work:
            # Reject this term only. It is still present in the local BOM and
            # the reviewer can see the original requirement and its provenance.
            note=f"{category} 筛选条件第 {index} 项疑似货号或缺单位，未加入公开搜索词。请核对规格。"
            if note not in work.setdefault("omitted_specs",[]):
                work["omitted_specs"].append(note)
                work.setdefault("observations",[]).append({"notice":note})
            continue
        terms.extend(t for t in value.split() if t not in category)
    broad = " ".join(dict.fromkeys(terms))
    if _UNSCOPED_NUMBER.search(broad):
        raise ValueError("不能将货号或无单位的长数字当作需求。标准规格请附单位或标准名称。")
    if any(term.search(broad) for term in identities):
        raise ValueError("品类或条件混入了技术参考身份。去除品牌货号，用户点名的原款单填 specified。")
    specified = item.get("specified","").strip()
    if (specified and not explicit(work["requests"][-1],specified)
            and not (work.get("offline") and _owned(work["requests"][-1],specified))):
        raise ValueError("本轮用户没有明确要求锁定该品牌或型号，请将 specified 留空")
    query = (broad+" "+m2_discovery.keywords(specified)) if specified else broad
    if len(query)>96:
        # Each fragment has already passed the discovery vocabulary and identity checks.
        # A long set of valid checks need not make a short product search impossible.
        from . import m2_market_terms
        query=m2_market_terms.compact(dict(name=category,specified=specified),{},query)
    q = m2_discovery.keywords(query)
    return {**item,"name":category,"query":q,"specified":specified,"specs":specs}


def has_load_budget(item):
    from . import m2_requirements
    return any(m2_requirements.provisional_current(spec) for spec in item.get("specs",[]))


def _review_need(item,public,query,ctx,work):
    """Give the visual reviewer the need, without inheriting a catalogue preference.

    The receipt and the engineering assessment keep the original data. Capture
    overlays these fields on the receipt only when presenting the review task.
    """
    from . import m2_processing, m2_market_terms
    models=known_models(work)
    terms=list(purchase.identity_terms(models))
    def identity(value):
        return any(t.search(value) for t in terms) or any(m2_market_terms.model_tokens(value))
    specs=m2_processing.stock_specs(public)
    need={"query":query,"specs":[s for s in specs if not identity(s["value"])]}
    # The requirements parser retains unrecognised text as a capability.
    # A catalogue token must not become an exact product requirement through
    # that fallback. Keep every parsed dimension and electrical requirement.
    ctx["requirements"]=[r for r in ctx["requirements"]
                         if not (r["key"].startswith("spec:") and identity(r["label"]))]
    if item["name"]!=public["name"]:
        need["name"]=public["name"]
    original=public.get("detail") or ""
    detail=m2_processing.stock_text(original)
    # Keep independent instructions for the review, drop clauses copied from
    # a catalogue or referring to a specific part from the earlier build.
    if identity(detail) or re.search("自备|参考型号|参考品牌|技术参考",detail):
        detail="；".join(s.strip() for s in re.split("[，,。；;\n]",detail)
                        if s.strip() and not identity(s) and not re.search("自备|参考型号|参考品牌|技术参考",s))
    if detail!=original:
        need["detail"]=detail
    for related in ctx.get("related",[]):
        if identity(related["name"]):
            try:
                related["name"]=m2_market_terms.safe_category(related["name"],models)
            except ValueError:
                related["name"]="配套件"
    return need


def search_plan(item,values,work,*,rebuild=True,new_order=False):
    """Derive a fresh search without rebinding a stored order or a historical receipt."""
    from . import m2_processing, m2_market_terms
    public=item
    layout=values["design"].get("layout")
    if rebuild:
        # The saved query remains bound to its original receipt. Recover the
        # component's category independently for both structured and old sheets.
        name=m2_market_terms.safe_category(item["name"],known_models(work))
        public=dict(item,name=name)
        if "specs" not in item:
            public["query"]=name
            if item.get("specified"):
                # An old free-text bill cannot authorize an identity lock.
                # Require the same user evidence as for structured orders.
                public=need(dict(public,specs=[]),{**work,"requests":work.get("requests") or
                                                  values.get("requests") or [""]})
    if "specs" in item and (rebuild or m2_processing.is_finish(item.get("query"))):
        # Older bills can contain a provisional box or a wiring warning in
        # the query. Derive public terms again from the original typed specs.
        public=need(public,{**work,"layout":layout,"requests":work.get("requests") or values.get("requests") or [""]})
    ctx=m2_fit.context(public,values)
    query=m2_market_terms.compact(public,ctx,m2_fit.query(public,ctx))
    if not public.get("specified") and item["name"]!=public["name"]:
        # A legacy name that contained a model is not a trustworthy source of
        # first-pass search filters either. Review all constraints locally.
        query=public["name"]
    query=m2_market_terms.primary_query(dict(public,query=item.get("query","")),query,new_order=new_order,ctx=ctx)
    ctx["public_need"]=_review_need(item,public,query,ctx,work)
    return query,ctx


def previous(state,active):
    record = state.get("purchase")
    if not record or record.get("revision")!=state["revision"]:
        return []
    models = purchase.catalogue(active)
    items = (purchase.separate(i,active.get("interfaces",{}),models) for i in record["items"])
    return [dict({k:v for k,v in i.items() if k in ("name","part","detail","quantity","reference","specs")},
                 line=n) for n,i in enumerate(items,1)]


def current_purchase(work,prior_items):
    """Present current positions, never the internal lookup key or a seller destination."""
    current=work.get("source_items") or prior_items
    def clean(text):
        return purchase.plain(text) if isinstance(text,str) else ""
    rows=[]
    for i,item in enumerate(current,1):
        row={k:clean(item[k]) for k in ("name","part","quantity","detail","reference") if k in item}
        # A manufacturer's reference is context for the same original item
        # only. It is absent from the saved order and never a search pin.
        if item.get("part") and not row.get("reference"):
            linked=[r for r in prior_items if r.get("reference") and all(r.get(k)==item.get(k)
                    for k in ("name","part","quantity","detail","specs"))]
            if len(linked)==1:
                row["reference"]=clean(linked[0]["reference"])
        if "specs" in item:
            row["specs"]=[{"basis":clean(s.get("basis")),"value":clean(s.get("value"))}
                          for s in item["specs"]]
        rows.append(dict(row,line=i))
    return rows


def repeat_order(work,prior):
    text = work["requests"][-1]
    return bool(prior and work.get("readonly") and _REFRESH.search(text)
                and re.search("整张采购清单|整单|所有物料|整份清单",text))


class _Revision(list):
    """A full bill with a transient worklist for this source call only.

    A checkpoint serializes the ordinary rows. No edit marker can enter a
    public query, item binding, receipt, or a subsequent independent search.
    """


def _source_row(item,line):
    """Only editable need fields. References, offers and prior decisions stay host-owned."""
    return dict({k:item[k] for k in ("name","part","quantity","detail","specs","specified") if k in item},
                line=line,urls=[])


def _revise(items,work):
    original=work["source_items"]
    result=_Revision(deepcopy(list(original)))
    result.submitted=set()
    result.prior_specs={}
    used=set()
    # A pre-update full replacement could leave nonordinal internal line
    # keys. A touched row must never steal an untouched row's evidence key.
    reserved={r.get("line") for r in original if r.get("line")}
    for item in items:
        line=item.get("line") if isinstance(item,dict) else None
        if type(line) is not int or not 0<=line<=len(original) or line and line in used:
            raise ValueError("局部修订须用 current_purchase 的原行号，每行只改一次。追加填 0，重写整单用 replace。")
        if any(k not in item for k in ("name","quantity","detail","part","specs")):
            raise ValueError("请写完整的修订行，包括品类、数量、零件 ID、选购条件和设计说明。")
        if line:
            used.add(line)
            old=original[line-1]
            if old.get("part","")!=item["part"]:
                # A generic material may acquire its first CAD identity after
                # the first build. Never move an existing part or its evidence.
                known={s["part"] for s in (work.get("layout") or {}).get("slots",[])}
                known.update(p["id"] for p in (work.get("draft") or {}).get("parts",[]))
                if (old.get("part") or not item["part"] or item["part"] not in known
                        or old.get("name")!=item["name"] or old.get("specified")
                        or any(r.get("part")==item["part"] for r in result)):
                    raise ValueError(f"第{line}行零件 ID 与原行不符。原行为 {old.get('name','')}、"
                        f"part={old.get('part') or '空'}。仅同名未绑定行可首次关联未占用的已建模零件。"
                        "其余情况保留原 ID，新增行用 line=0，重排或换绑用 replace 提交整单。")
            lookup=old.get("line")
        else:
            lookup=None
            line=len(result)+1
            if line>48:
                raise ValueError("追加后清单超过 48 行，请合并重复的物料。")
            if item["part"] and any(r.get("part")==item["part"] for r in result):
                raise ValueError(f"该零件已有采购行，请用原行号修订，勿重复追加。")
            result.append(None)
        # Validate every submitted row against *this* request. Inherited
        # rows retain their exact old query, including any earlier user pin,
        # but are never scheduled by this edit.
        if not lookup:
            lookup=line if line not in reserved else next(k for k in range(1,49) if k not in reserved)
        reserved.add(lookup)
        submitted=_source_row(item,lookup)
        if (line<=len(original) and item["name"]==original[line-1].get("name")
                and isinstance(submitted.get("specs"),list) and all(isinstance(s,dict) for s in submitted["specs"])):
            # Keep explicit operator requirements on a partial edit, including
            # after the transient search context is discarded and the bill reopens.
            pinned=[deepcopy(s) for s in original[line-1].get("specs",[]) if s.get("basis")=="user"]
            if pinned:
                submitted["specs"]=pinned+[s for s in submitted["specs"]
                                          if s.get("value") not in {p["value"] for p in pinned}]
        result[line-1]=need(submitted,work)
        result.submitted.add(line)
        if line<=len(original) and result[line-1]["name"]==original[line-1].get("name"):
            result.prior_specs[line]=deepcopy(original[line-1].get("specs",[]))
    return result


def prepare(items,work,prior,terminal,*,mode=None):
    """Keep a re-search attached to the same bill, even if planning spans several turns."""
    if not 1<=len(items)<=48:
        raise ValueError("请一次提交 1–48 项外购物料")
    if mode not in (None,"update","replace"):
        raise ValueError("清单修订方式须为 update 或 replace。")
    if repeat_order(work,prior):
        group = {i.get("line"):i for i in items if i.get("line")}
        if len(group)!=len(prior) or len(group)!=len(items) or set(group)!=set(range(1,len(prior)+1)):
            raise ValueError("整单重查只允许 current_purchase 中原有各行，line 必须逐一对应。不要增加或遗漏物料。")
        items = [{**group[old["line"]],"part":old["part"],"quantity":old["quantity"]} for old in prior]
        for new,old in zip(items,prior):
            required=[s for s in old.get("specs",[]) if s["basis"] in ("user","design")]
            if required:
                new["specs"]=required+[s for s in new["specs"] if s["value"] not in {r["value"] for r in required}]
    elif work.get("source_items") and not work.get("readonly") and not terminal:
        # Legacy complete lists used no line numbers, or zero on every row.
        # A short unnumbered list is ambiguous: never silently erase the rest.
        legacy=mode is None
        if legacy:
            mode=("replace" if len(items)>=len(work["source_items"]) and
                  all(type(i.get("line",0)) is int and i.get("line",0)==0 for i in items)
                  else "update")
        if mode=="update":
            return _revise(items,work)
        # References in a complete replacement describe the former bill.
        # Reindex the new one so a later edit addresses its displayed row.
        if not legacy:
            items=[_source_row(item,i) for i,item in enumerate(items,1)]
    planned=[]
    invalid=[]
    for line,item in enumerate(items,1):
        try:
            planned.append(need(item,work))
        except ValueError as exc:
            ref=item.get("part","") if isinstance(item,dict) else ""
            pid=ref if isinstance(ref,str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}",ref) else ""
            invalid.append(f"第{line}项 {pid} {exc}")
    if invalid:
        raise ValueError(" ".join(invalid[:4]))
    if terminal:
        # Only a new source action changes an already searched need. Rephrasing
        # the final answer must not detach a result or send a second query.
        locked = {key(i):i for i in work.get("source_items",[])}
        for item in planned:
            original = locked.get(key(item))
            if original:
                item.update({k:original[k] for k in ("name","query","specs","specified")})
                if work.get("sourcing",{}).get(key(item),{}).get("study"):
                    item["detail"]=original.get("detail","")
    return planned


def key(item):
    return ("line:"+str(item["line"]) if item.get("line") else
            "part:"+item["part"] if item.get("part") else "query:"+item["query"])


def current_rows(work):
    """Keep historical attempts in the ledger, outside the active planner's bill."""
    rows=work.get("sourcing",{})
    if not work.get("source_items"):
        return rows
    current={}
    for item in work["source_items"]:
        if not (item.get("part") or item.get("query") or item.get("line")):
            continue
        k=key(item)
        row=rows.get(k)
        if not row or any(row.get(field)!=item.get(field) for field in ("part","query","name","specs","specified")):
            continue
        if study:=row.get("study"):
            if (study.get("order")!=work.get("order_id") or study.get("revision")!=work["revision"]
                    or study.get("binding")!=m2_study.binding(item)):
                continue
        current[k]=row
    return current


def _summary(t):
    return {k:t[k] for k in ("id","status","reason","platform","observed_at","cached","error") if k in t} | {
        "candidates":t.get("leads",[])[:3]}


def new_references(work,decision,active):
    """Only newly obtained manufacturer geometry, never an operator pin or existing part."""
    prior = {p["id"]:p["code"] for p in active.get("design",{}).get("parts",[])}
    assets = {t["asset_code"] for t in work.get("tool_history",[]) if t.get("asset_code")
              and not t.get("reference_only")}
    return [p["id"] for p in decision.get("parts",[]) if p.get("code") in assets
            and prior.get(p["id"])!=p["code"] and p["id"] not in work.get("decision_pins",{})]


def before_build(work,decision,active):
    parts = new_references(work,decision,active)
    if not parts:
        return []
    sourced = {r["part"] for r in current_rows(work).values() if r.get("attempts")}
    missing = [part for part in parts if part not in sourced and not _on_hand(work,decision,part)]
    # A market observation is not dimensional evidence. Keep a usable reference
    # draft even when a platform cannot be read, and explicitly record the gap.
    if (missing and not work.get("offline") and channels(work) and m2_resources.tools_left(work)
            and work.get("remaining")):
        return missing
    pending = decision.setdefault("pending",[])
    note = "、".join(parts)+" 使用外部模型或项目简模。简模中没有尺寸依据的部分仅为设计假设。采购型号及实际接口待核对，替换须复查配合件。"
    if note not in pending:
        pending.append(note)
    return []


def _on_hand(work,decision,part):
    """An owned part does not exempt other components from local discovery."""
    rows=[r for r in work.get("source_items",[]) if r.get("part")==part]
    names={p.get("name","") for p in decision.get("parts",[]) if p["id"]==part}
    names.update(r.get("name","") for r in rows)
    names.update(r.get("specified","") for r in rows)
    names.update(r.get("name","") for r in work.get("sourcing",{}).values() if r.get("part")==part)
    names={n for n in names if n and len(n)>1}
    for text in reversed(work.get("requests",[])):
        if re.search(r"(?:全部|所有)(?:外购件|零件|配件|材料|物料|器材|元件)?(?:均|都)?(?:自备|已有|备齐)|"
                     r"(?:外购件|零件|配件|材料|物料|器材|元件)(?:均|都|全部)(?:自备|已有|备齐)",text):
            return True
        for clause in re.split(r"[，,。；;！!？?\n]|还要|还想|需要|我要|请帮|帮我|请找|想买|但|另外",text):
            if re.search("假设|如果|比如|缺少|可能|不够|没有|不确定|不要|替换|补买|另购|查找|再买",clause):
                continue
            if not re.search("我有|已有|现有实物|已买|已购|自备|手上有|手边有|手头有|自带",clause):
                continue
            if any(name.casefold() in clause.casefold() for name in names):
                return True
    return False


def _read_choices(session,state,item,study,blocked,ctx):
    """Only the receipt of the just-screened item can supply destinations."""
    from . import m2_study_sources
    work=state["work"]
    platform=study["platform"]
    queue=list(study["choices"])
    reserve=m2_study_sources._reserve(work,item)
    later=reserve if m2_resources.design_study_size(work) else 0
    # This is a working copy. Leave prior receipts intact for the user if
    # the replacement read is interrupted or does not yield any evidence.
    for choice in queue:
        if m2_study.detail_expired(choice.get("detail")):
            choice.pop("detail",None)
            choice.pop("review",None)
    for n,choice in enumerate(queue,1):
        if m2_study.screen_expired(study):
            study["screen_stale"]=True
            break
        if choice.get("detail"):
            continue
        # A second candidate, just like supplemental technical documents,
        # must leave room to screen and inspect a first option on later lines.
        if platform in blocked or m2_resources.tools_left(work)<=(later if n>1 else 0):
            break
        args={"url":choice["url"],"refresh":True}
        with m2_study.capture(work,item,study["screen"],context=ctx):
            m2_loop.tools(session,state,{"calls":[{"name":"market_read","arguments":json.dumps(args)}]},
                          step=f"{_LABEL[platform]} · 查阅{item['name']}详情 {n}/{len(queue)}")
        receipt=work["tool_history"][-1]
        if receipt.get("reason") in m2_discovery.GATES:
            blocked[platform]=receipt["reason"]
            if work.get("study_mode"):
                if receipt["reason"] in ("account_abnormal","restricted"):
                    from .m2_desktop_guard import MESSAGES
                    work["study_incomplete"]=f"{item['name']} · {MESSAGES[receipt['reason']]}已保存初筛进度。"
                    break
                reason={"cua_target_changed":"商品页面已变化或已暂缓，未能确认目标商品",
                        "cua_stopped":"无法安全定位目标商品",
                        "project_profile_in_use":"采购专用窗口仍被占用",
                        "site_challenge":"平台验证尚未完成",
                        "site_throttled":"平台限制了访问频率，请等待站点恢复再继续",
                        "site_page_error":"京东提示当前页面异常，页面恢复后再核对商品",
                        "sign_in_requested":"平台登录尚未完成"}.get(receipt["reason"],"商品详情页未能正常读取")
                work["study_incomplete"]=f"{item['name']} · {reason}。已保存初筛结果，可点「继续选型」查阅剩余详情。"
            break
        data=work["tool_results"][-1]["data"]
        evidence=data.get("study") or {}
        if (evidence.get("stage")=="detail" and evidence.get("url")==choice["url"]
                and evidence.get("screen")==study["screen"] and evidence.get("binding")==m2_study.binding(item)):
            choice["detail"]={**evidence["detail"],"observed_at":data["observed_at"],"version":data["version"]}
            if choice not in study["choices"]:
                study["choices"].append(choice)
                study.pop("reserve",None)
            if n==2 and study.get("reserve") and all(c.get("detail") for c in queue):
                if m2_resources.tools_left(work)>reserve and m2_fit.needs_alternative(queue,ctx):
                    queue.extend(study["reserve"][:1])
    m2_study.summarize(study)
    research={}
    if m2_study.screen_expired(study):
        study["screen_stale"]=True
    elif any(c.get("detail") for c in study["choices"]):
        work["step"]=f"{item['name']} · 核对尺寸、配套零件和接口依据"
        session.save(state)
        research=m2_study_sources.research(session,state,item,study,ctx)
        # Only this exact set of detail receipts may use these source versions.
        work.setdefault("study_sources",{})[m2_fit.proof_key(study)]={
            k:v for k,v in research.items() if k in ("revision","actions","receipts","leads")}
    m2_fit.review(study,ctx,research)
    work["trace"].append({"action":"fit_review","part":item.get("part",""),"revision":work["revision"],
                          "screen":study["screen"],"status":study["review"]["status"],
                          "hard":sum(r["hard"] for r in ctx["requirements"]),
                          "gaps":study["review"]["gaps"][:12]})
    return study


def run(session,state,items,*,queue=None,terminal=False):
    """One ordered queue, one receipt per attempt. Skip a closed gate for the rest of this turn."""
    work = state["work"]
    sites = channels(work)
    review = m2_study.wants(work)
    text = work["requests"][-1]
    # A design may propose its own provisional BOM. Only a user's explicit
    # online sourcing request can raise the ceiling for that bound bill.
    if (queue is None and review and not work.get("readonly") and not work.get("offline")
            and work.get("manual") is None and sites and work.get("order_id")
            and work.get("source_items") is items and len(items)>1 and not m2_loop.offline(text)
            and (set(sites).intersection(purchase.scope([text],[]))
                 or (re.search(r"联网|在线|电商",text) and re.search(r"选型|采购|比选|筛选|商品",text)))
            and re.search(r"选型|比选|筛选|挑选|选购|采购|搜|检索|查找|找货|商品链接|核对.{0,8}(?:参数|款式)",text)):
        count=len(items.submitted) if isinstance(items,_Revision) else len({key(item) for item in items})
        if count>1:
            with m2_resources.design_study(work,count):
                return _run(session,state,items,queue,terminal,sites,review)
    return _run(session,state,items,queue,terminal,sites,review)


def _run(session,state,items,queue,terminal,sites,review):
    work = state["work"]
    history = work.setdefault("tool_history",[])
    start = work.get("tool_start",0)
    fresh = queue is not None or work.get("refresh_active",bool(_REFRESH.search(work["requests"][-1])))
    done = {(t.get("platform"),t.get("query")):t for t in history[start:] if t["name"]=="market_search"}
    blocked = {t["platform"]:t["reason"] for t in history[start:] if t.get("reason") in m2_discovery.GATES}
    rows = work.setdefault("sourcing",{})
    count = 0
    from .m1 import current
    origin=session.check() if queue is not None else state
    active=current(session.store,origin)
    values=(m2_fit.project_inputs(session.store,origin,active,origin["purchase"]) if queue is not None else
            m2_fit.inputs(session.store,active,work,items))
    revisions={}
    if (queue is None and not terminal and not work.get("readonly") and
            work.get("source_items") is items and isinstance(items,_Revision)):
        revisions,items.prior_specs=items.prior_specs,{}
    for index,item in enumerate(items,1):
        if queue is None and isinstance(items,_Revision) and index not in items.submitted:
            continue
        if queue is not None and index not in queue:
            continue
        # A revised fastener is being sourced before the updated assembly
        # exists. Do not carry its temporary substitution into a saved bill,
        # an independent replay, a final report or a later call to search_plan.
        inputs=values
        if index in revisions:
            inputs={**values,"hardware_edit":(index,revisions[index])}
        query,ctx=search_plan(item,inputs,work,rebuild=queue is not None or terminal or not work.get("layout"),
                              new_order=queue is None)
        if queue is None:
            # New orders record the public search terms. Existing bills keep
            # their immutable binding; the study receipt records any refinement.
            item["query"]=query
        retained = work.get("retained_sourcing",{}).get(key(item))
        binding=m2_study.binding(item)
        prior=work.get("study_prior",{}).get(str(index))
        if (not fresh and retained and all(retained.get(k)==item.get(k) for k in
                ("query","part","name","quantity","specs","specified")) and
                (not retained.get("study") or retained["study"]["binding"]==binding)):
            saved=retained.get("study") or {}
            if review and not terminal and (saved.get("stage") not in ("read","no_match")
                    or m2_study.screen_expired(saved) or m2_study.resumable(saved)):
                if m2_study.resumable(saved):
                    prior=saved
            else:
                rows[key(item)] = deepcopy(retained)
                if retained.get("study"):
                    rows[key(item)]["study"]=m2_study.compact(retained["study"])
                continue
        previous=rows.get(key(item),{})
        if review and previous.get("review_key")==[binding,start]:
            # Terminal answers and repeated source decisions in this turn
            # do not authorize a second browse of the same requirement.
            continue
        row = {"query":query,"part":item.get("part",""),"name":item["name"],
               "line":item.get("line",0),"specs":item["specs"],"specified":item["specified"],"attempts":[]}
        if review:
            row["review_key"]=[binding,start]
        rows[key(item)] = row
        if work.get("offline") or not sites:
            row["skipped"] = "offline" if work.get("offline") else "platform_not_allowed"
            continue
        # Preserve an old shortlist as history, but only resume clicking its
        # detail cards when its actual search still matches the public plan.
        if (m2_study.resumable(prior) and prior.get("binding")==binding and prior["platform"] in sites
                and prior.get("search_query",item["query"])==query
                and prior.get("order")== (work.get("batch") or work.get("order_id"))
                and prior["revision"]==work["revision"]):
            row["attempts"].append({"platform":prior["platform"],"status":"ok","candidates":[
                {k:c[k] for k in ("title","url")} for c in prior["choices"]]})
            row["study"]=m2_study.compact(_read_choices(session,state,item,deepcopy(prior),blocked,ctx))
            session.save(state)
            continue
        for platform in sites:
            if queue is not None and platform not in queue[index]:
                continue
            receipt = None if review else done.get((platform,query))
            if not receipt:
                if platform in blocked:
                    row["attempts"].append({"platform":platform,"status":"deferred","reason":blocked[platform]})
                    continue
                if not m2_resources.tools_left(work):
                    row["skipped"] = "tool_limit"
                    break
                args = {"platform":platform,"query":query,"refresh":fresh or review}
                label = "选型检索" if review else "继续采购" if queue is not None else "整单检索"
                step = f"{label} {index}/{len(items)} · {_LABEL[platform]} · {query}"
                with _search_scope(work,item,ctx,query,review):
                    m2_loop.tools(session,state,{"calls":[{"name":"market_search","arguments":json.dumps(args)}]},
                                  step=step)
                receipt = history[-1]
                done[platform,query] = receipt
                count += 1
                if receipt.get("reason") in m2_discovery.GATES:
                    blocked[platform] = receipt["reason"]
                    if work.get("study_mode") and receipt["reason"]=="project_profile_in_use":
                        work["study_incomplete"]="采购专用 Chrome 仍在使用。请关闭旧的采购专用窗口后继续选型。"
                if review:
                    data=work["tool_results"][-1]["data"]
                    study=m2_study.project([data],item,work["revision"],work.get("batch") or work.get("order_id"))
                    if study:
                        row["study"]=m2_study.compact(_read_choices(session,state,item,study,blocked,ctx))
                    elif work.get("study_mode") and receipt.get("reason")=="listing_timeout":
                        work["study_incomplete"]=f"{item['name']} · 商品列表读取超时，未进入初筛。已保留原有清单，可稍后重试。"
                    elif work.get("study_mode") and receipt.get("reason")=="no_extractable_listing":
                        work["study_incomplete"]=f"{item['name']} · 未取得可核实的商品候选。已保留原有清单，可稍后重试。"
                    elif work.get("study_mode") and receipt.get("reason")=="cua_target_changed":
                        work["study_incomplete"]=f"{item['name']} · 未能确认商品卡片和详情页对应同一件商品。可稍后重新选型，无需输入网址。"
                    elif work.get("study_mode") and receipt["status"]=="ok":
                        work["study_incomplete"]="已保存搜索链接，未取得可核验的页面初筛结果。请检查视觉模型或专用窗口后继续。"
            row["attempts"].append(_summary(receipt))
            if receipt["status"]=="ok" and receipt.get("leads"):
                break
        session.save(state)
    return count
