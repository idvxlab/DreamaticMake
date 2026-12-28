"""Bounded technical lookup for a specific purchase candidate.

Never send a project description, merchant title, link or model response to a
search provider. A product code is a lookup key only. A usable field comes
from an independently identified, current manufacturer's snapshot.
"""
import json
import re
from unicodedata import normalize

from . import m2_loop, m2_purchase, m2_research, m2_resources, m2_sources, m2_sources_fields, m2_study
from . import m2_catalog_options as catalog
from .m1_rules import digest
from .m1_store import _check


_MODEL_FIELD = re.compile(
    r"(?:产品|商品|整件|整机|整板|开发板|电路板|控制板|模块|板卡|原厂|厂家|制造商)?"
    r"(?:型号|料号|产品编号)(?:丝印)?|(?:整板|开发板|板卡)丝印型号|"
    r"(?:(?:product|manufacturer|board|development board) )?(?:model(?: number)?|part number|sku|mpn)",re.I)
_COMPONENT = re.compile(r"芯片|主控(?:模组|型号|模块)|处理器|微控制器型号|配件|附件|赠品|选配|接头|配套件|"
                        r"排针型号|插头型号|线材型号|螺丝型号|电容型号|电阻型号|"
                        r"\b(?:chip|processor|mcu|soc|accessory|connector)\b",re.I)
_OTHER_PRODUCT = re.compile(r"适用于?|适配|兼容|另售|另购|不含|赠送|可选配|配套(?:型号|配件)|"
                            r"\b(?:compatible|optional|accessory)\b",re.I)
_ONLY = re.compile(
    # Keep the verbs bounded to this clause. “优先京东” and “不限于京东” leave technical sources open.
    r"(?<![不非别])(?<!不要)(?<!不必)(?<!不用)(?<!无需)(?:只|仅(?:限[于用定在]?)?|(?<![仅只])限[于用定在制]?)"
    r"(?:能|许|用|可|查|搜|看|走|想|做|买|选|通过|采购|查询|检索|搜索|访问|使用|允许|从|在|于|到|去|\s){0,7}"
    r"(?:淘宝|天猫|京东|亚马逊|电商|该平台|站内|本地|(?:taobao|tmall|amazon|jd)(?![a-z0-9]))|"
    r"(?:不要|别|勿|禁止|不允许|不许|不准|不能|不必|不用|无需|不需要|不)"
    r"(?:再|去|查|搜|看|找|打开|访问|搜索|检索|查询|查找|使用|浏览|参考|通过|上|\s){0,6}"
    r"(?:外网|外站|站外|官网|厂商|厂家|制造商|公开网页|联网|上网|访问网络|"
    r"(?:其他|其它|第三方|外部|别的)(?:网站|站点|平台|网页)|(?:淘宝|天猫|京东|亚马逊|电商|该平台)(?:之外|以外))|"
    r"(?:淘宝|天猫|京东|亚马逊|电商|该平台)(?:之外|以外)(?:都|的|就|先|均|暂时|一律|其他|网站|站点|平台|\s){0,6}(?:不|别|勿|禁)|"
    r"(?<![a-z0-9])(?:taobao|tmall|jd|amazon)\s+only(?![a-z0-9])|"
    r"(?<!not )(?<![a-z0-9])only\s+(?:on\s+)?(?:taobao|tmall|jd|amazon)(?![a-z0-9])", re.I)


def _token(text):
    """Require a single bounded identifier, optionally prefixed by a maker."""
    if not isinstance(text,str):
        return ""
    value=" ".join(normalize("NFKC",text).split())
    if (not re.fullmatch(r"(?:[A-Za-z][A-Za-z0-9-]{1,19} #?)?[A-Za-z0-9][A-Za-z0-9.+-]{1,32}[A-Za-z0-9]",value)
            or not re.search(r"[A-Za-z]",value) or not re.search(r"[0-9]",value)
            or re.fullmatch(r"(?:(?:\d+(?:\.\d+)?x)*\d+(?:\.\d+)?(?:mm|cm|kg|ma|v|a|w|hz|rpm|uf|nf|pf|ohm|kohm|k|pcs)|"
                            r"[mrv]\d+(?:\.\d+)?(?:[-x]\d+(?:\.\d+)?)?(?:mm)?|\d+[vkr]\d+)",value,re.I)
            or " " in value and value.split()[0].casefold() not in {v[0].casefold() for v in m2_sources.SITES.values()}
            or re.search(r"password|passwd|secret|cookie|token|bearer|credential|(?:api|private)[- ]?key",value,re.I)):
        return ""
    try:
        return m2_sources.phrase(value)
    except ValueError:
        return ""


def _same(a,b):
    return bool(a and b and a.casefold()==b.casefold())


def _field_code(field):
    """A short public code in the actual product quotation, not a title or an inferred family."""
    value=" ".join(normalize("NFKC",str(field.get("value",""))).split())
    code=_token(value)
    # Product lines sometimes use a short form-factor suffix. Keep the
    # suffix intact and never turn arbitrary text into a search phrase.
    if not code and (m:=re.fullmatch(r"(\S+) ((?:Super )?(?:Mini|Lite|Plus|Pro|Max|Nano))",value,re.I)):
        if _token(m[1]):
            try:
                code=m2_sources.phrase(value)
            except ValueError:
                return ""
    quote=" ".join(normalize("NFKC",str(field.get("quote",""))).split())
    if (not code or not re.fullmatch(r"参数表(?:第[1-9]\d*行)?|详情图[1-9]\d*",field.get("source",""))
            or _COMPONENT.search(quote) or _OTHER_PRODUCT.search(quote)
            or not re.search(r"(?<![a-z0-9._+-])"+re.escape(code)+
                             r"(?![a-z0-9._+]|-(?!\d+(?:度|°)))",quote,re.I)):
        return ""
    return code


def _shared_code(code,detail):
    """A family name shared by two physical options cannot prove which one was documented."""
    if not code:
        return False
    pattern=re.compile(r"(?<![a-z0-9._+-])"+re.escape(code)+r"(?![a-z0-9._+-])",re.I)
    groups=(detail.get("sku_review") or {}).get("groups",[]) or [detail]
    return any(sum(bool(pattern.search(normalize("NFKC",v))) for v in group.get("options",[]))>1
               for group in groups)


def _section_hint(detail):
    """A short, shared part-series prefix is a *secondary* catalog key only."""
    from . import m2_visible_section as section
    proof=detail.get("section") or {}
    sku=detail.get("sku_review") or {}
    selected=detail.get("selected","")
    options=detail.get("options",[])
    if (not selected or not catalog.publisher(detail)
            or sku.get("status")!="confirmed" or len(sku.get("groups",[]))!=1
            or (detail.get("selection") or {}).get("requested")!=selected
            or proof.get("variant")!=selected or not re.fullmatch("[a-f0-9]{64}",proof.get("table_digest",""))
            or not proof.get("rows") or proof["rows"]!=len(detail.get("parameters",[]))
            or not section._public(proof.get("heading"),130)
            or section._matches(proof["heading"],options)!=[selected]
            or _COMPONENT.search(sku["groups"][0].get("name",""))
            or any(_COMPONENT.search(v) or _OTHER_PRODUCT.search(v) for v in options)):
        return ""
    prefix=normalize("NFKC",selected).split(" ",1)[0]
    if (not re.fullmatch(r"[A-Za-z]{1,10}[0-9][A-Za-z0-9.-]{1,14}",prefix)
            or re.search(r"\d{9}",prefix) or not _shared_code(prefix,detail)):
        return ""
    return _token(prefix)


def _other_variant(doc,detail):
    """A contrary, explicit catalog marker is a veto. Agreement never proves identity."""
    from . import m2_visible_section as section
    proof=detail.get("section") or {}
    angles=catalog.markers(detail.get("selected",""),"°")
    if len(angles)==1:
        # A number in the product name is never positive evidence. A
        # contradictory nominal angle in the specification is a veto even
        # when there is no grouped table or both options share a family.
        for row in (*doc.get("snippets",[]),*doc.get("fields",[])):
            if not row.get("locator","").startswith("specifications "):
                continue
            angle=re.fullmatch(r"(?:operating angle|total angular travel)\s*[:|]\s*"
                               r"(\d{1,4})\s*(?:°|degrees?)(?:\s*±\s*\d+\s*°|\s+continuous rotation)?",
                               row.get("excerpt",""),re.I)
            if angle and angle[1] not in angles:
                return f"厂家规格标注 {angle[1]}°，与页面所选款式的 {next(iter(angles))}° 不同，未采用该页参数。"
    heading=proof.get("heading","")
    if not heading or proof.get("variant")!=detail.get("selected"):
        return ""
    marker=section._MARKER.fullmatch(section._key(heading))
    if not marker:
        return ""
    wanted,unit=section._marker(marker)
    # Do not compare e.g. a connector diameter with the overall length.
    # Only reject an explicit competing option, not an arbitrary number.
    other=set()
    for option in detail.get("options",[]):
        if option==detail.get("selected"):
            continue
        for token in section._MARKER.finditer(section._key(option)):
            value,u=section._marker(token)
            if unit==u and value!=wanted and section._matches(token[0],detail["options"])==[option]:
                other.add(value)
    if not other:
        return ""
    values=catalog.markers(doc.get("title",""),unit)
    if values and len(values)==1 and values<=other:
        return f"厂家目录标注 {next(iter(values))}{unit}，与所选分段 {heading} 不同，未采用该页参数。"
    return ""


def _identify(detail):
    """Return (lookup code, bound to selected SKU, next action if unavailable)."""
    selected=detail.get("selected","")
    requested=(detail.get("selection") or {}).get("requested")
    if (requested and requested!=selected) or (selected and selected not in detail.get("options",[])):
        return "",False,"目标款式与页面回读不一致。重新选款并核对高亮的完整规格。"
    sku=detail.get("sku_review") or {}
    if selected and sku:
        readback={k:sku[k] for k in ("status","groups","actions") if k in sku}
        if not m2_study._sku_readback(dict(sku=readback,selected=selected,options=detail.get("options",[]))):
            return "",False,"页面尚未确认所选款式。等规格区加载完成后重新核对。"
    option=_token(selected)
    if any(_COMPONENT.search(g.get("name","")) for g in sku.get("groups",[])):
        option=""
    codes={}
    bound=set()
    secondary=set()
    for field in detail.get("fields",[]):
        name=field.get("name","").strip()
        quote=field.get("quote","")
        if (_COMPONENT.search(name) or _OTHER_PRODUCT.search(name) or
                _MODEL_FIELD.fullmatch(name) and (_COMPONENT.search(quote) or _OTHER_PRODUCT.search(quote))):
            if component:=_token(field.get("value")):
                secondary.add(component.casefold())
            continue
        if (not _MODEL_FIELD.fullmatch(name) or field.get("variant") not in ("",None,selected)
                or not (code:=_field_code(field))):
            continue
        codes[code.casefold()]=code
        # The vision evidence validator has already checked variant against
        # one quotation for all groups. Never fill in an absent association.
        if selected and field.get("variant")==selected:
            bound.add(code.casefold())
    if option.casefold() in secondary:
        option=""
    if (len(codes)>1 or codes and option and option.casefold() not in codes
            or any("冲突" in text and re.search(r"型号|料号|产品编号",text) for text in detail.get("unknown",[]))):
        return "",False,"详情中有不同的整件型号。请按所选款式核对对应的铭牌或规格表。"
    code=next(iter(codes.values()),option)
    if not code and not secondary and (hint:=_section_hint(detail)):
        return hint,False,"多款共用系列名，需确认所选款式的独立料号。"
    if not code or code.casefold() in secondary:
        return "",False,("只有芯片或配件标识，需核对整件丝印或厂商料号。"
                         if secondary else "未找到唯一整件型号。需查商品铭牌、规格表，或换一个标明型号的候选。")
    if _shared_code(code,detail):
        return code,False,"多个款式共用该编号，需核对所选款式的独立料号。"
    return code,bool(selected and (_same(option,code) or code.casefold() in bound)),""


def model_hint(detail):
    """A lookup key only. Never use it for an interface or a design decision."""
    return _identify(detail)[0]


def identity(detail):
    """Only a model tied to the actual selected variant is an engineering identity."""
    if detail.get("stale") or detail.get("search_expired"):
        return ""
    code,matched,_=_identify(detail)
    return code if matched else ""


def _catalog_slug(url,code):
    """The catalog index renders hyphens as spaces, but the canonical slug keeps them."""
    return (m2_sources.publisher(url)=="Waveshare" and bool(code)
            and url.rsplit("/",1)[-1].casefold()==code.casefold()+".htm")


def _model_matches(doc,code,*,summary=False):
    if doc.get("publisher") in ("DFRobot","Panasonic"):
        return _same(doc.get("model"),code) or _same(doc["publisher"]+" "+str(doc.get("model","")),code)
    if _same(doc.get("model"),code):
        return True
    # The knowledge index has only a title, URL and SKU. These let us
    # retrieve a snapshot, never apply a rating. The verified snapshot
    # must independently identify the same single branded product.
    return bool(doc.get("publisher")=="Waveshare" and _catalog_slug(doc.get("url"),code)
                and _same(doc.get("title"),code) and re.fullmatch(r"Waveshare #[\w.-]+",doc.get("model",""))
                and (summary or (_same(doc.get("catalog_designation"),code)
                                 and _same(doc.get("variant"),code))))


def _lead(row,code):
    """Accept only a catalog result. Follow no merchant-supplied address."""
    url=row.get("url","")
    publisher=m2_sources.publisher(url)
    if not publisher or publisher!=row.get("publisher") or url.lower().endswith(m2_sources.ASSET):
        return False
    if publisher=="DFRobot":
        code=re.sub(r"^DFRobot +","",code,flags=re.I)
    if publisher=="Waveshare" and not code.casefold().startswith("waveshare #"):
        return _catalog_slug(url,code)
    sku=re.search(r"/product/(\d+)(?:/|$)",url)
    if sku:
        return _same(code,publisher+" #"+sku[1])
    return bool(re.search(r"(?<![a-z0-9._-])"+re.escape(code)+r"(?![a-z0-9._-])",row.get("title",""),re.I))


def _evidence(doc,code):
    """The version, publication status and field IDs remain authoritative."""
    if (doc.get("scope")!="manufacturer_specification" or not _model_matches(doc,code)
            or doc.get("manufacturer")!=doc.get("publisher")
            or m2_sources.publisher(doc.get("url"))!=doc.get("manufacturer")):
        return None
    root=m2_resources.library()
    version=doc["version"]
    if (m2_research.get_latest(root,doc["url"])!=version
            or m2_research.freshness(root,doc["url"])!="fresh"):
        return None
    m2_research.verify_snapshot(doc,version)
    # The original operation and the shared immutable snapshot must both
    # still exist. A dangling latest-version pointer is insufficient.
    current=m2_research.load(root,version)
    if current["fields"]!=doc["fields"] or current["url"]!=doc["url"]:
        return None
    fields=[{k:f[k] for k in ("id","label","values","unit","locator","excerpt")}
            for f in doc["fields"] if f.get("locator") and f.get("excerpt") and f.get("values")
            and not f.get("conflict")]
    # Keep booleans and voltage intervals outside the numeric field format.
    # Rebuild only from the verified stored version, never a seller's excerpt.
    for rating in m2_sources_fields.manufacturer_ratings(current):
        fields.append({**rating,"id":digest([version,rating])[:16]})
    if not fields:
        return None
    evidence=dict(version=version,url=doc["url"],model=doc["model"],source=doc["publisher"],
                  scope=doc["scope"],fields=fields)
    if not _same(doc["model"],code):
        designation=(doc["publisher"]+" "+doc["model"] if doc["publisher"] in ("DFRobot","Panasonic") else doc["catalog_designation"])
        evidence.update(model=designation,catalog_model=doc["model"])
    return evidence


def _operation(store,pointer,names):
    ident=pointer["id"]
    if not re.fullmatch("[a-f0-9]{32}",ident):
        return None
    path=store.meta/"operations"/(ident+".json")
    _check(path.parent,directory=True)
    _check(path)
    record=json.loads(path.read_bytes())
    trace=record["trace"]
    data=record["result"]
    if (trace["id"]!=ident or trace["status"]!="ok" or trace["name"] not in names
            or trace["project"]!=store.base.name or pointer["project"]!=store.base.name
            or trace["revision"]!=pointer["revision"] or trace["version"]!=pointer["version"]
            or data["version"]!=pointer["version"] or trace["result_sha256"]!=pointer["result_sha256"]
            or digest(data)!=pointer["result_sha256"]):
        return None
    return data


def _market_data(store,ref,*,reference=False):
    if ref["project"]!=store.base.name:
        return None
    data=m2_purchase._proof(store,ref["id"],ref["result_sha256"],ref["revision"])
    if (not data or data.get("status")!="ok" or data.get("stale") and not (reference and data.get("study_reference"))
            or data.get("tool")!="market_read" or data.get("version")!=ref["version"]):
        return None
    return data


def _read_receipt(store,pointer,projection):
    """Both halves must be independently replayable for the exact selection."""
    evidence=_operation(store,pointer,("read","document"))
    reference=(projection and projection.get("stage")=="read" and projection.get("offer_stale")
               and not projection.get("screen_stale")
               and all(projection.get(k)==pointer[k] for k in ("binding","order","screen","revision"))
               and any(c["url"]==pointer["choice_url"] and d.get("version")==pointer["choice_version"]
                       and d.get("selected")==pointer["selected"] and not d.get("stale") and not d.get("search_expired")
                       for c in projection["choices"] if (d:=c.get("detail"))))
    market=_market_data(store,pointer["market"],reference=reference)
    if not evidence or not market:
        return None
    study=market["study"]
    detail=study["detail"]
    code,matched,_=_identify(detail)
    site=catalog.publisher(detail)
    if (site and evidence.get("publisher")!=site or market["url"]!=study["url"] or market["url"]!=pointer["choice_url"]
            or market["version"]!=pointer["choice_version"] or study["revision"]!=pointer["revision"]
            or study["stage"]!="detail" or study["screen"]!=pointer["screen"]
            or study["binding"]!=pointer["binding"] or study["order"]!=pointer["order"]
            or detail["selected"]!=pointer["selected"] or not _same(code,pointer["model"])):
        return None
    doc=_evidence(evidence,pointer["model"])
    if doc:
        conflict=_other_variant(evidence,detail)
        if conflict:
            return {**doc,"matched":False,"fields":[],"variant_conflict":conflict}
        # Derive this from the original detail at every replay. Neither the
        # saved summary nor a non-empty selection like “标准” proves a match.
        return {**doc,"matched":matched,"fields":doc["fields"] if matched else []}
    return None


def _manual_urls(data,code):
    exact=r"(?<![a-z0-9._-])"+re.escape(code)+r"(?![a-z0-9._-])"
    return [r["url"] for r in data.get("results",[]) if r.get("url")
            and re.search(exact,r.get("title",""),re.I)
            and re.search(r"datasheet|data sheet|manual|手册|规格书|数据表|说明书",r.get("title",""),re.I)][:3]


def _related_catalog(store,lead,revision,projection):
    """Rebuild a non-authoritative suggestion from the two actual observations."""
    if lead["revision"]!=revision or lead["market"]["revision"]!=revision:
        return None
    market=_market_data(store,lead["market"])
    if not market:
        return None
    original=market["study"]
    detail=original["detail"]
    if (original["stage"]!="detail" or original["revision"]!=revision or market["url"]!=original["url"]
            or any(original[k]!=lead[k] for k in ("binding","order","screen"))
            or _identify(detail)[:2]!=(lead["family"],False)
            or detail.get("selected")!=lead["selected"] or detail.get("verdict")=="reject"):
        return None
    if projection is not None and (any(projection.get(k)!=original[k] for k in ("binding","order","screen","revision"))
            or projection.get("stage")=="historical" or projection.get("screen_stale")
            or not any(c.get("url")==market["url"] and d.get("version")==market["version"]
                       and d.get("selected")==detail["selected"] and not d.get("stale")
                       for c in projection["choices"] if (d:=c.get("detail")))):
        return None
    doc=_operation(store,lead,("read","document"))
    if (not doc or not _token(doc.get("model")) or not _evidence(doc,doc["model"]) or _other_variant(doc,detail)
            or not (locators:=catalog.agreement(detail,doc))):
        return None
    return dict(_pointer(lead),kind="catalog_candidate",market=lead["market"],
                binding=original["binding"],order=original["order"],screen=original["screen"],
                family=lead["family"],selected=detail["selected"],choice_url=market["url"],model=doc["model"],url=doc["url"],
                publisher=doc["publisher"],locators=locators,matched=False)


def resolve(store,receipt,*,study=None):
    """Rebuild fields from the original operation, never from a saved UI summary."""
    result={"actions":[],"documents":[],"receipts":[],"leads":[]}
    if not isinstance(receipt,dict) or not isinstance(receipt.get("receipts"),list):
        return result
    if isinstance(receipt.get("actions"),list):
        result["actions"]=[s for s in receipt["actions"] if isinstance(s,str)][:12]
    leads=receipt.get("leads")
    for lead in leads[:2] if isinstance(leads,list) else ():
        try:
            if lead.get("kind")=="catalog_candidate":
                if related:=_related_catalog(store,lead,receipt["revision"],study):
                    result["leads"].append(related)
                continue
            data=_operation(store,lead,("web_search",))
            if data and data["query"]==lead["model"]+" datasheet" and lead["revision"]==receipt["revision"]:
                result["leads"].append(dict(lead,urls=_manual_urls(data,lead["model"])))
        except (OSError,ValueError,KeyError,TypeError,AttributeError,RecursionError):
            continue
    for pointer in receipt["receipts"][:3]:
        try:
            if not isinstance(pointer,dict) or pointer.get("revision")!=receipt["revision"]:
                continue
            doc=_read_receipt(store,pointer,study)
            if not doc:
                continue
            result["documents"].append(dict(doc,choice_url=pointer["choice_url"],
                choice_version=pointer["choice_version"],selected=pointer["selected"]))
            result["receipts"].append(pointer)
        except (OSError,ValueError,KeyError,TypeError,AttributeError,RecursionError):
            continue
    if len(result["documents"])!=len(receipt["receipts"]):
        result["actions"].append("部分技术资料已过期、被替换或无法复查，本轮不采用这些字段。")
    result["revision"]=receipt.get("revision")
    return result


def _reserve(work,item):
    """Leave capacity for at least a search and a detail read on later lines."""
    if work.get("study_lines") and item.get("line"):
        return 2*sum(i>item["line"] for i in work["study_lines"])
    rows=work.get("source_items",[])
    return 2*(len(rows)-rows.index(item)-1) if item in rows else 0


def _pointer(trace):
    return {k:trace[k] for k in ("id","result_sha256","project","revision","version")}


def _market_refs(store,work,choice):
    detail=choice["detail"]
    for t in reversed(work.get("tool_history",[])):
        if (t.get("name")!="market_read" or t.get("status")!="ok" or t.get("url")!=choice.get("url")
                or t.get("version")!=detail.get("version") or t.get("revision")!=work["revision"]):
            continue
        yield _pointer(t)
    # On resume a detail may have been read in an earlier job of the same
    # order. Resolve only saved references, never scan unrelated projects.
    if work.get("study_prior") or work.get("retained_sourcing"):
        order=store.read().get("purchase") or {}
        if order.get("batch")== (work.get("batch") or work.get("order_id")) and order.get("revision")==work["revision"]:
            for ident,sha in reversed(order.get("receipts",[])):
                yield dict(id=ident,result_sha256=sha,revision=work["revision"],
                           project=store.base.name,version=detail["version"])


def _market_receipt(store,work,item,study,choice):
    """Do not associate a technical reading with another run of the same URL."""
    detail=choice["detail"]
    for ref in _market_refs(store,work,choice):
        try:
            data=_market_data(store,ref)
            if not data or data["url"]!=choice.get("url"):
                continue
            source=data["study"]
            if (source["stage"]=="detail" and source["screen"]==study["screen"]
                    and source["order"]==(work.get("batch") or work.get("order_id"))
                    and source["binding"]==m2_study.binding(item)==study["binding"]
                    and source["detail"]["selected"]==detail["selected"]
                    and _identify(source["detail"])[:2]==_identify(detail)[:2]
                    and source["detail"].get("section")==detail.get("section")
                    and ("section" not in detail or all(source["detail"].get(k)==detail.get(k)
                          for k in ("parameters","options","selection","sku_review")))):
                return dict(market=ref,order=source["order"],binding=source["binding"],screen=source["screen"])
        except (OSError,ValueError,KeyError,TypeError,AttributeError,RecursionError):
            continue
    return None


def _find_technical(code,detail,matched,context,*,call,online,actions,manual_leads=None,alternatives=None,
                    local_family=False):
    """Shared catalog search. The caller owns evidence binding, permissions and tool budget."""
    # Never match a fuzzy knowledge hit, a named product family, an
    # individual chip on a board or a supplier's catalogue entry.
    interface=context.get("interface") or {}
    site=catalog.publisher(detail)
    if not site and matched:
        from . import m2_cap_fit, m2_panasonic
        if m2_cap_fit.applies(context) and m2_panasonic.lookup(code):
            site="Panasonic"
    pin=interface.get("document")
    if isinstance(pin,str) and m2_resources.HASH.fullmatch(pin):
        doc,trace=call("document",{"version":pin},f"比对已绑定的厂商资料和 {code}")
        if not trace:
            return None
        if (trace.get("status")=="ok" and _model_matches(doc,code) and (not site or doc.get("publisher")==site)
                and (not interface.get("url") or doc["url"]==interface["url"])):
            # A superseded pin cannot be silently exchanged for a new revision.
            return dict(_pointer(trace),model=code)
    data,trace=call("knowledge",{"query":code},f"查询 {code} 的本地资料")
    if not trace:
        return None
    rows=[r for r in data.get("knowledge",[]) if _model_matches(r,code,summary=True) and (not site or r.get("publisher")==site)
          and r.get("scope")=="manufacturer_specification" and not r.get("superseded")]
    if len(rows)>1:
        actions.append(f"{code} 对应多份资料，尚不能确定适用版本。")
        return None
    if rows and not rows[0].get("stale"):
        doc,trace=call("document",{"version":rows[0]["version"]},f"复核 {code} 的资料版本")
    elif not online and local_family and not matched and _section_hint(detail):
        # A known series can point to a different option. Inspect a single
        # locally cached catalog entry, never turn its family into an identity.
        family={r["version"] for r in data.get("knowledge",[]) if r.get("publisher")==site
                and not r.get("stale") and not r.get("superseded") and _lead(r,code)
                and r.get("scope")=="manufacturer_specification"}
        if len(family)!=1:
            return None
        doc,trace=call("document",{"version":next(iter(family))},f"核对 {code} 的缓存款式")
    elif online:
        if rows:
            url=rows[0]["url"]
        else:
            query={"query":code}
            if site:
                query["publisher"]=site
            data,trace=call("search",query,f"检索 {code} 的厂商技术目录")
            if not trace:
                return None
            urls={r["url"] for r in data.get("results",[]) if _lead(r,code) and (not site or r["publisher"]==site)}
            if len(urls)!=1:
                actions.append(f"已检索 {code} 的厂商目录，未取得唯一对应的技术页。")
                # An inferred family prefix is scoped to the named catalog.
                # Never broaden that hint to a public web query.
                if manual_leads and (not _section_hint(detail) or matched):
                    manual_leads(code)
                return None
            url=urls.pop()
        doc,trace=call("read",{"url":url},f"读取 {code} 的技术规格")
    else:
        actions.append(f"按本次检索范围查过本地资料，缺少 {code} 的有效厂商规格。")
        return None
    if not trace:
        return None
    if trace.get("status")!="ok" or not _model_matches(doc,code):
        conflict=_other_variant(doc,detail) if trace.get("status")=="ok" else ""
        actions.append(conflict or f"未能确认 {code} 的适用技术资料。")
        if conflict and not matched and alternatives:
            alternatives(doc,code,detail)
        return None
    return dict(_pointer(trace),model=code)


def research(session,state,item,study,context):
    """Use the existing tool loop, cancellation, usage accounting and receipts.

    The brief on a separate procurement job may be a generated channel prompt.
    Respect any original restrictions supplied by the caller as well.
    """
    work=state["work"]
    actions,receipts=[],[]
    report=dict(actions=actions,documents=[],receipts=receipts,revision=work["revision"],leads=[])
    if (study.get("stage")=="historical" or study.get("screen_stale")
            or study.get("revision",work["revision"])!=work["revision"]):
        return report
    requests=list(context.get("requests") or [])
    for text in work.get("requests",[]):
        # A host-created continuation prompt records the existing shopping
        # channel. It is not a new instruction to disable technical sources.
        if (not context.get("requests") or not work.get("study_mode")
                or not re.match(r"^仅在(?:京东|淘宝)(?:、(?:京东|淘宝))?继续采购(?:，指定|$)",text)):
            requests.append(text)
    online=not work.get("offline") and not work.get("marketplace_only") and not any(
        m2_loop.offline(t) or _ONLY.search(t) for t in requests)
    reserve=max(0,context.get("reserve_tools",_reserve(work,item)))
    budget=min(6,context.get("source_budget",6),m2_resources.tools_left(work)-reserve)
    cache={}

    def call(name,arguments,step):
        nonlocal budget
        if budget<=0 or m2_resources.tools_left(work)<=reserve:
            actions.append("本轮资料查证额度已用完，未完成的项目保留待查。")
            return {},{}
        budget-=1
        m2_loop.tools(session,state,{"calls":[{"name":name,"arguments":json.dumps(arguments)}]},
                      step="核对技术资料 · "+step)
        trace=work["tool_history"][-1]
        return work["tool_results"][-1]["data"],trace

    def manual_leads(code):
        # Discovery only. No automatic visits to arbitrary pages and no use
        # of titles, search snippets or model-generated text as evidence.
        data,trace=call("web_search",{"query":code+" datasheet"},f"补查 {code} 的公开技术手册")
        if not trace:
            return
        if trace.get("status")!="ok" or data.get("stale"):
            actions.append(f"{code} 的公开手册检索未返回可用线索。")
            return
        links=_manual_urls(data,code)
        report["leads"].append(dict(_pointer(trace),model=code,urls=links))
        actions.append(f"找到 {len(links)} 条 {code} 的手册线索，未用作工程依据。" if links
                       else f"公开检索未找到明确标注 {code} 的手册线索。")

    def alternatives(doc,code,detail,market):
        # One bounded fallback to the publisher's own category. Keep it
        # outside the exact-model document path even if every row agrees.
        site=catalog.publisher(detail)
        if (not online or budget<2 or not site or doc.get("publisher")!=site
                or not (term:=catalog.category(doc,code)) or not _section_hint(detail)):
            return
        heading=detail["section"]["heading"]
        data,trace=call("search",{"query":term,"publisher":site},f"在同一厂商目录按品类复查 {heading} 款")
        if trace.get("status")!="ok" or data.get("stale"):
            actions.append("同类目录复查未取得可用结果，仍缺当前款式的厂家货号。")
            return
        for row in catalog.leads(data.get("results",[]),site,term,heading):
            if budget<=0 or len(report["leads"])>=2:
                break
            other,ref=call("read",{"url":row["url"]},f"比对 {heading} 款的尺寸和工作电压")
            if (ref.get("status")!="ok" or other.get("url")!=row["url"]
                    or row.get("catalog_model") and not _same(row["catalog_model"],other.get("model"))
                    or _other_variant(other,detail) or not catalog.agreement(detail,other)):
                continue
            report["leads"].append(dict(_pointer(ref),kind="catalog_candidate",family=code,
                                        selected=detail["selected"],**market))
            return
        actions.append("同类目录中暂未找到尺寸与工作电压均相符的资料，仍需核实所选款式。")

    # Spend the bounded lookup budget on confirmed variants first.
    choices=study.get("choices",[])[:3]
    for choice in sorted(choices,key=lambda c:not identity(c.get("detail") or {})):
        detail=choice.get("detail")
        if not detail or detail.get("verdict")=="reject" or detail.get("stale") or detail.get("search_expired"):
            continue
        code,matched,next_step=_identify(detail)
        if not code:
            actions.append(next_step)
            continue
        market=_market_receipt(session.store,work,item,study,choice)
        if not market:
            actions.append("缺少这次选型对应的商品详情回执，未采用其他记录。")
            continue
        if not matched:
            actions.append(f"{code} 仅作查找资料的线索。{next_step}" if next_step else
                           f"详情标有 {code}，暂作查资料的线索。需在同一款式的选项或规格表中确认整件型号。")
        key=(code.casefold(),catalog.publisher(detail),detail.get("selected") if _section_hint(detail) else None)
        if key not in cache:
            cache[key]=_find_technical(code,detail,matched,context,call=call,online=online,actions=actions,
                manual_leads=manual_leads,alternatives=lambda doc,c,d:alternatives(doc,c,d,market))
        saved=cache[key]
        if saved:
            receipts.append(dict(saved,**market,choice_url=choice["url"],choice_version=detail.get("version",""),
                                 selected=detail.get("selected","")))
    result=resolve(session.store,report)
    for doc in result["documents"]:
        if doc.get("variant_conflict"):
            result["actions"].append(doc["variant_conflict"])
            continue
        result["actions"].append(f"已查阅 {doc['model']} 的厂商规格，取得 {len(doc['fields'])} 项可定位字段。"
            if doc["matched"] else f"已找到 {doc['model']} 的厂商资料。款式对应关系尚未确认，未采用其规格。")
    result["actions"]=list(dict.fromkeys(result["actions"]))
    return result
