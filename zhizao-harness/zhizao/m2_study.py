"""Read-only sourcing decisions. A signed-in tab and its images never enter project state."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import re
from uuid import uuid4

from . import m2_browser, m2_discovery, m2_requirements
from .m1_rules import digest

_COMPLETE = ("read","no_match")
_PUBLIC = ("name","part","query","specs","specified","detail","quantity")


def wants(work):
    if "study_mode" in work:
        return work["study_mode"]
    text = work.get("requests",[""])[-1]
    if re.search(r"(?:不用|不要|先不|无需|别|暂不)(?:打开|点开|点进|进入|进行|做|看|查)?(?:选型|筛选|(?:商品)?详情|商品页|比选)|"
                 r"(?:只|仅)(?:需要|要|用)?(?:在(?:淘宝|京东|天猫)(?:上)?)?(?:搜(?:索)?|检索|查一下|给.{0,5}链接)(?!.*(?:筛选|选型|参数|详情))",text):
        return False
    return bool((work.get("layout") and not work.get("readonly")) or re.search(r"选型|比选|筛选|挑选|选[一两几]款|核对.{0,10}(?:参数|规格|款式)|"
                          r"查.{0,6}(?:详情|参数)|推荐.{0,10}(?:商品|型号|款式|配件)",text) or
                not work.get("readonly",False) and re.search(r"设计|制作|建模|做一|搭建|开发",text))


def binding(item):
    return digest({k:item.get(k) for k in _PUBLIC})


def _aged(receipt,tool,*,reference=False):
    """Also recheck age at dequeue, after another line may have awaited a login."""
    from . import m2_leads
    try:
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(receipt["observed_at"])).total_seconds()
    except (KeyError,TypeError,ValueError):
        return True
    return not 0<=age<(m2_leads.STUDY_TTL if reference else m2_leads.TTL[tool])


def screen_expired(study):
    complete=(study.get("stage") in _COMPLETE and study.get("version")
              and all(c.get("detail") for c in study.get("choices",[])))
    return bool(study.get("screen_stale") or _aged(study,"market_search",reference=complete))


def detail_expired(detail,*,reference=False):
    return bool(detail and (detail.get("stale") or detail.get("search_expired")
                            or _aged(detail,"market_read",reference=reference)))


def offer_expired(study,detail):
    """Trading freshness never inherits a completed comparison's longer lifetime."""
    return bool(study.get("offer_stale") or detail.get("offer_stale") or detail_expired(detail)
                or study.get("screen_stale") or "observed_at" in study and _aged(study,"market_search"))


def reference_current(study,detail):
    """Allow older observations only with a complete, attributed and current study."""
    if not detail or detail_expired(detail,reference=True) or study.get("screen_stale"):
        return False
    if not offer_expired(study,detail):
        return True
    return bool(study.get("stage")=="read" and study.get("screen") and study.get("version")
                and study.get("order") and study.get("binding") and not screen_expired(study)
                and (study.get("review") or {}).get("choice_basis"))


def resumable(study):
    """Keep the original shortlist only while its own search is still valid."""
    return bool(study and study.get("stage") in ("screened","read") and not study.get("screen_stale")
                and not study.get("offer_stale") and not _aged(study,"market_search")
                and any(not c.get("detail") or detail_expired(c["detail"]) for c in study.get("choices",[])))


def _text(value,limit=180):
    return (isinstance(value,str) and len(value)<=limit and
            not re.search(r"我的账户|我的账号|收货地址|收件人|我的订单|登录名|个人中心|[\w.-]+@[\w.-]+|"
                          r"1\d{2}(?:\*{4}|\d{4})\d{4}|(?:https?://|cookie=|token=|password=)",value,re.I))


def _list(values,limit):
    return isinstance(values,list) and len(values)<=limit and all(_text(v) for v in values)


_NON_PRODUCT=re.compile(
    r"配送|收货|发货|送至|运至|收件|地址|所在地|所在地区|街道|小区|物流|快递|邮费|运费|包邮|到货|送达|会员|服务|退货|退换|退款|权益|保价|价保|补贴|保障|无理由|保险|"
    r"发票|开票|含票|带票|普票|专票|无票|不出票|含税|不含税|免税|增值税|税点|税率|invoice|delivery|shipping|freight|membership|refund|"
    r"[\u3400-\u9fff]{1,10}(?:省|市|区|县|州|乡|镇|村)(?:$|[\s,，.·>＞→/|-])|"
    r"(?:[\u3400-\u9fff]{1,10}[\s·→＞>]+){2}[\u3400-\u9fff]{1,10}$",re.I)


def product_label(value,limit=75):
    return _text(value,limit) and not _NON_PRODUCT.search(value)


def _group_rows(groups,*,previous=False):
    if not isinstance(groups,list) or len(groups)>(3 if previous else 4):
        return False
    used=set()
    for group in groups:
        if (not isinstance(group,dict) or set(group)!=({"name","selected"} if previous else {"name","selected","options"})
                or not product_label(group["name"],24) or not group["name"] or group["name"] in used or
                not product_label(group["selected"])):
            return False
        used.add(group["name"])
        if previous:
            if not group["selected"]:
                return False
        elif (not _list(group["options"],16) or not group["options"] or
                not all(v and product_label(v) for v in group["options"]) or
                group["selected"] and group["selected"] not in group["options"]):
            return False
    return True


def _sku_readback(event):
    sku=event["sku"]
    if (not isinstance(sku,dict) or set(sku) not in ({"groups","status"},{"groups","status","actions"}) or not _group_rows(sku["groups"])
            or sku["status"] not in ("confirmed","single","unavailable","failed","loading","unconfirmed")):
        return False
    groups=sku["groups"]
    if "actions" in sku and (sku["status"]!="confirmed" or not isinstance(sku["actions"],list) or
            len(sku["actions"])!=len(groups) or not all(a in ("clicked","kept") for a in sku["actions"])):
        return False
    if sku["status"] in ("confirmed","single"):
        if not groups or not all(g["selected"] and len(set(g["options"]))==len(g["options"]) for g in groups):
            return False
        if sku["status"]=="single" and (len(groups)!=1 or len(groups[0]["options"])!=1):
            return False
        label=groups[0]["selected"] if len(groups)==1 else " | ".join(g["name"]+"="+g["selected"] for g in groups)
        return event["selected"]==label and event["options"]==(groups[0]["options"] if len(groups)==1 else [label])
    return event["selected"]==""


def valid_event(event,row,previous):
    """Only public, bounded observations, never a URL or executable action from the model."""
    try:
        if event["event"]!="study" or event["platform"]!=row["platform"]:
            return False
        stage = event["stage"]
        keys = {"event","stage","platform"}
        if stage=="screen":
            if previous or row.get("url") or set(event)!=keys|{"cards","images"}:
                return False
            cards = event["cards"]
            if not isinstance(cards,list) or not 1<=len(cards)<=8:
                return False
            # A script-rendered listing may only expose a public product number.
            # Keep those transient IDs separate from real, already observed links.
            key="card" if isinstance(cards[0],dict) and "card" in cards[0] else "url"
            seen = set()
            for c in cards:
                if (not isinstance(c,dict) or set(c)!={"title",key} or not _text(c["title"])
                        or not c["title"].strip() or not isinstance(c[key],str) or c[key] in seen):
                    return False
                if key=="card":
                    if row["platform"] not in ("JD","Taobao") or not re.fullmatch("[0-9]{1,20}",c[key]):
                        return False
                elif m2_discovery.product_url(c[key])!=(row["platform"],c[key]):
                    return False
                seen.add(c[key])
            limit = len(cards)
            if key=="card" and len(event["images"])!=limit:
                return False
        elif stage in ("sku","variant","detail","supplement"):
            prior=previous[:-1] if stage=="supplement" else previous
            if (any(t not in ("sku","variant") for t in prior) or prior.count("sku")>3 or
                    prior.count("variant")>4 or not row.get("url") or event["url"]!=row["url"] or
                    not _text(event["title"]) or not event["title"]):
                return False
            keys|={"url","title"}
            if stage=="sku":
                if (not row.get("visualSKU") or set(event)!=keys|{"images","indicators","attempt"}
                        or not _list(event["indicators"],4) or not all(product_label(v) for v in event["indicators"])
                        or type(event["attempt"]) is not int
                        or event["attempt"]!=previous.count("sku")+1 or event["attempt"]>3):
                    return False
                limit=len(event["indicators"])
            elif stage=="variant":
                if (not _list(event["options"],16) or not event["options"]
                        or not all(v and product_label(v) for v in event["options"])):
                    return False
                keys.add("options")
                if set(event)==keys:
                    return not previous
                if (not row.get("visualSKU") or set(event)!=keys|{"images","group","previous"} or
                        not product_label(event["group"],24) or not event["group"] or not _group_rows(event["previous"],previous=True)
                        or len(event["previous"])!=prior.count("variant")
                        or len(event["options"])!=len(set(event["options"]))):
                    return False
                limit=len(event["options"])
            else:
                keys|={"parameters","selected","options","images"}
                if stage=="detail" and "sku" in event:
                    keys.add("sku")
                    if not row.get("visualSKU") or not _sku_readback(event):
                        return False
                    if "sections" in event:
                        from .m2_visible_section import public_sections
                        keys.add("sections")
                        if (event["parameters"]!=[] or event["sku"]["status"]!="confirmed"
                                or len(event["sku"]["groups"])!=1 or "actions" not in event["sku"]
                                or prior.count("variant")!=1
                                or not public_sections(event["sections"],len(event["options"]))):
                            return False
                elif stage=="detail" and previous not in ([],["variant"]):
                    return False
                if (set(event)!=keys or not product_label(event["selected"],230) or not _list(event["parameters"],24)
                        or not isinstance(event["options"],list) or len(event["options"])>16 or
                        not all(product_label(v,230) for v in event["options"])):
                    return False
                if stage=="supplement" and (not previous or previous[-1]!="detail" or event["parameters"] or not event["images"]):
                    return False
                limit=4
        else:
            return False
        images=event["images"]
        if not isinstance(images,list) or len(images)>limit:
            return False
        indices=set()
        for image in images:
            if (not isinstance(image,dict) or set(image)!={"index","png","width","height"} or
                    type(image["index"]) is not int or not 0<=image["index"]<limit or image["index"] in indices):
                return False
            frame = {**image,"platform":row["platform"],"event":"vision","stage":"focus"}
            indices.add(frame.pop("index"))
            if not m2_browser._valid_frame(frame,{"platform":row["platform"]}):
                return False
        return True
    except (TypeError,ValueError,AttributeError,KeyError):
        return False


class Capture:
    """One host-initiated read. Retain the decision only after a matching final tool response."""
    def __init__(self,work,item,screen=None,*,context=None,search_query=None):
        self.need={k:deepcopy(item.get(k)) for k in _PUBLIC}
        self.scope={"binding":binding(item),"order":work.get("batch") or work.get("order_id"),
                    "revision":work["revision"],"screen":screen or uuid4().hex}
        if context:
            self.need.update({k:deepcopy(v) for k,v in context.get("public_need",{}).items() if k in _PUBLIC})
            self.need["constraints"]=[{k:r[k] for k in ("label","hard","source")} for r in context["requirements"][:24]]
            self.need["related"]=[i["name"] for i in context.get("related",[])[:12]]
            self.need["envelope"]=context.get("envelope",[])[:6]
            if context.get("mounting"):
                self.need["mounting"]=list(context["mounting"])
            self.need["part_present"]=bool(context.get("part_present"))
        if search_query and search_query!=item.get("query"):
            self.need["query"]=self.scope["search_query"]=search_query
        self.stages=[]
        self.result=None
        self.variant=None
        self.variant_group=None
        self.requests=[]
        self.observations=[]
        self.card_screen=False
        self.pending_card=None
        self.requirements=(context or {}).get("requirements",[])
        self.supplement=None

    def observed_detail(self,state):
        """Keep a short history of observations, never the image or a claim of recovery."""
        labels={"loading":"详情区当时仍在加载","failed":"详情页当时显示加载错误",
                "obscured":"详情页当时有遮挡","unknown":"当时无法判断详情页是否加载完毕",
                "empty":"当时看到商品不可用提示","ready":"当时已看到页面内容"}
        if state not in labels or self.result is not None:
            return
        row=dict(state=state,action="observe",reason=labels[state]+"，随后重新检查原页。")
        if row not in self.observations:
            self.observations.append(row)

    def can_supplement(self,event):
        """Accept one fresh batch for the exact same product and options only."""
        if not self.supplement or any(self.supplement[k]!=event[k] for k in self.supplement):
            return False
        images=event["images"]
        seen={i["digest"] for i in self.result["detail"]["images"]}
        ids={sha256(i["png"].encode("ascii")).hexdigest() for i in images}
        return (len(ids)==len(images) and not seen.intersection(ids) and
                [i["index"] for i in images]==list(range(len(images))))

    def merge_supplement(self,event,decision):
        data=self.result["detail"]
        self.supplement=None
        data["supplemented"]=True
        start=len(data["images"])
        data["images"].extend({"index":start+i["index"],"width":i["width"],"height":i["height"],
            "digest":sha256(i["png"].encode("ascii")).hexdigest()} for i in event["images"])
        conflicts=set()
        lookup={}
        for f in data["fields"]:
            lookup[(f["name"],f["variant"])]=f
        for f in decision["fields"]:
            match=re.fullmatch(r"详情图(\d+)",f["source"])
            if not match or not 1<=int(match[1])<=len(event["images"]):
                continue
            key=f["name"],f["variant"]
            old=lookup.get(key)
            if old and (old["value"],old["unit"])!=(f["value"],f["unit"]):
                conflicts.add(key)
            elif not old:
                lookup[key]=dict(f,source="详情图"+str(start+int(match[1])))
        data["fields"]=[f for key,f in lookup.items() if key not in conflicts][:24]
        warnings=[key[0]+" 的数值有冲突，不采用两组图片中的该项参数。" for key in sorted(conflicts)]
        data["unknown"]=list(dict.fromkeys(warnings+data["unknown"]+decision["unknown"]))[:18]
        data["impact"]=list(dict.fromkeys(data["impact"]+decision["impact"]))[:12]
        if conflicts:
            data.update(verdict="unknown",reason="前后两组详情图标注不一致，已排除冲突值。")
        elif decision["verdict"]=="reject":
            data.update(verdict="reject",reason=decision["reason"])
        elif decision["verdict"]=="candidate" and data["verdict"]=="unknown" and data["fields"]:
            data.update(verdict="candidate",reason=decision["reason"])

    def resolve_card(self,result):
        """Bind exactly one selected image to a real navigation, never synthesize a product URL."""
        if not self.pending_card or len(result["candidates"])!=1:
            return False
        card,reason,rejected,count=self.pending_card
        hit=result["candidates"][0]
        url=hit.get("url")
        platform=result["platform"]
        try:
            if (hit.get("title")!=card["title"] or not isinstance(url,str)
                    or m2_discovery.product_url(url)!=(platform,url)):
                return False
        except (ValueError,TypeError):
            return False
        number=card["card"]
        if not (url.endswith("?id="+number) if platform=="Taobao" else url.endswith("/"+number+".html")):
            return False
        self.result={**self.scope,"stage":"screen","images":count,"opened_from_image":True,
                     "choices":[{"url":url,"reason":reason}],"rejected":rejected}
        self.pending_card=None
        return True

    def accept(self,event,decision):
        stage=event["stage"]
        self.stages.append(stage)
        if stage=="supplement":
            self.merge_supplement(event,decision)
            return -1
        if stage=="sku":
            state=decision["state"]
            self.observations.append(dict(state=state,reason=decision["reason"],
                action={"loading":"wait","failed":"stop","expand":"expand","unclear":"inspect"}[state]))
            return {"loading":0,"failed":1,"expand":2,"unclear":-1}[state]
        if stage=="variant":
            idx=decision.get("index")
            if "group" in event and (self.requests!=event["previous"] or
                                     any(g["name"]==event["group"] for g in self.requests)):
                return -1
            if (type(idx) is int and 0<=idx<len(event["options"]) and
                    not m2_requirements.conflict(event["options"][idx],self.requirements)):
                label=event["options"][idx]
                if "group" in event:
                    self.variant_group=dict(name=event["group"],options=list(event["options"]),selected=label)
                    self.requests.append({"name":event["group"],"selected":label})
                    self.observations.append(dict(state="option",reason=decision["reason"],action="select"))
                    self.need.setdefault("option_clues",[]).append(decision["reason"])
                    if len(self.requests)>1:
                        label=" | ".join(g["name"]+"="+g["selected"] for g in self.requests)
                self.variant={"requested":label,"reason":decision["reason"]}
                return idx
            if "group" in event:
                self.observations.append(dict(state="unconfirmed",reason="当前分组缺少明确可用的款式",action="skip"))
        elif stage=="screen":
            # Reject only an explicit conflict. Unknown dimensions never prove
            # either a fit or a mismatch, and the host never invents a choice.
            conflicts={i:reason for i,c in enumerate(event["cards"])
                       if (reason:=m2_requirements.conflict(c["title"],self.requirements))}
            decision={"choices":[r for r in decision.get("choices",[]) if r["index"] not in conflicts],
                      "rejected":[{"index":i,"reason":v} for i,v in conflicts.items()]+[
                          r for r in decision.get("rejected",[]) if r["index"] not in conflicts]}
            if "card" in event["cards"][0]:
                self.card_screen=True
                choices=decision.get("choices",[])
                if not choices:
                    return -1
                cards=event["cards"]
                i=choices[0]["index"]
                if type(i) is not int or not 0<=i<len(cards) or not _text(choices[0]["reason"],400):
                    return -1
                rejected=[{"title":cards[r["index"]]["title"],"reason":r["reason"]}
                          for r in decision.get("rejected",[])[:8] if type(r["index"]) is int
                          and 0<=r["index"]<len(cards) and r["index"]!=i and _text(r["reason"],400)]
                self.pending_card=(cards[i],choices[0]["reason"],rejected,len(event["images"]))
                return i
            order=set()
            picked={}
            for group,limit in (("choices",3),("rejected",8)):
                entries=[]
                for row in decision.get(group,[])[:limit]:
                    i=row["index"]
                    if type(i) is int and 0<=i<len(event["cards"]) and i not in order and _text(row["reason"],400):
                        order.add(i)
                        entries.append({"url":event["cards"][i]["url"],"reason":row["reason"]})
                picked[group]=entries
            if len(picked["choices"])>2:
                picked["reserve"]=[picked["choices"].pop()]
            self.result={**self.scope,**picked,"stage":stage,"images":len(event["images"])}
        elif stage=="detail":
            data={k:decision[k] for k in ("verdict","reason","fields","impact","unknown")}
            if "sku" in event:
                sku=data["sku_review"]={**event["sku"],"observations":self.observations}
                if sku["status"] not in ("confirmed","single"):
                    reason={"loading":"规格区域仍在加载，本次未核实款式。",
                            "failed":"商品规格区显示异常，未核实款式。",
                            "unavailable":"未找到可识别的在售规格。",
                            "unconfirmed":"选项不完整或未能回读各组选中状态。"}[sku["status"]]
                    data.update(unknown=[reason,*data["unknown"]])
            if self.variant and self.variant["requested"]!=event["selected"]:
                reason="页面未确认切换到目标款式，不能用当前详情推荐该款。"
                data.update(verdict="unknown",reason=reason,unknown=[reason,*data["unknown"]])
            data.update(selected=event["selected"],options=event["options"],parameters=event["parameters"],
                        selection=self.variant,images=[{"index":im["index"],"width":im["width"],"height":im["height"],
                        "digest":sha256(im["png"].encode("ascii")).hexdigest()} for im in event["images"]])
            if "sections" in event:
                from .m2_visible_section import study_section
                section=study_section(event)
                if (section and self.variant and self.variant["requested"]==event["selected"]
                        and event["sku"]["groups"]==[self.variant_group]):
                    data["parameters"]=section["quotes"]
                    data["section"]={"title":section["product"],"heading":section["heading"],
                                     "variant":section["variant"],"rows":len(section["quotes"]),
                                     "table_digest":digest(event["sections"])}
                else:
                    reason="参数分段与所选款式未能一一对应，已排除分段数据。"
                    data.update(fields=[f for f in data["fields"] if f["source"].startswith("详情图")],
                                verdict="unknown",reason=reason,unknown=[reason,*data["unknown"]])
            self.result={**self.scope,"stage":stage,"url":event["url"],"detail":data}
            if (len(event["images"])==4 and data["verdict"]!="reject" and
                    any(r["hard"] for r in self.requirements) and
                    (not data["selected"] or data["verdict"]=="unknown" or data["unknown"])):
                self.supplement={k:event[k] for k in ("url","title","options","selected")}
                return 0
        return -1

    def attach(self,result):
        study=self.result
        if not study or result.get("status")!="ok" or result.get("cached") or result.get("stale"):
            return result
        titles={v["url"]:v["title"] for v in result["results"]}
        if study["stage"]=="screen":
            if result["tool"]!="market_search" or result["query"]!=self.need["query"]:
                return result
            for group in ("choices","rejected","reserve"):
                if group=="rejected" and study.get("opened_from_image"):
                    continue
                if any(r["url"] not in titles for r in study.get(group,[])):
                    return result
                for r in study.get(group,[]):
                    r["title"]=titles[r["url"]]
        elif result["tool"]!="market_read" or study["url"]!=result["url"] or study["url"] not in titles:
            return result
        elif proof:=study["detail"].get("section"):
            hits=[v for v in result["results"] if v["url"]==study["url"]]
            if (len(hits)!=1 or hits[0]["title"]!=proof["title"]
                    or hits[0].get("options")!=study["detail"]["options"]):
                return result
        return {**result,"study":study}


@contextmanager
def capture(work,item,screen=None,*,context=None,search_query=None):
    browser=m2_browser.current()
    if browser is None:
        yield
        return
    previous=getattr(browser,"study",None)
    browser.study=Capture(work,item,screen,context=context,search_query=search_query)
    try:
        yield
    finally:
        browser.study=previous


def summarize(data):
    """Comparison and readiness stay distinct from interface verification."""
    # Verification is re-derived from the current engineering context after
    # projecting the immutable page receipts. A stale review is never reused.
    data.pop("review",None)
    data.pop("verified",None)
    choices=data["choices"]
    read=[c for c in choices if c.get("detail")]
    viable=[c for c in read if c["detail"]["verdict"]=="candidate"]
    excluded=[c for c in read if c["detail"]["verdict"]=="reject"]
    if not choices:
        stage,message="no_match","本轮初筛没有合适的候选，需调整条件或补充来源。"
    elif len(read)<len(choices):
        stage,message="screened",f"已初筛 {len(choices)} 款，已读 {len(read)} 款详情，可继续。"
    else:
        stage,message="read","已查候选详情，商品页信息尚未核实为工程接口。"
    data.update(stage=stage,message=message)
    if (stage=="read" and data.get("observed_at") and
            (_aged(data,"market_search") or any(not c["detail"].get("stale") and
                                               _aged(c["detail"],"market_read") for c in read))):
        data["offer_stale"]=True
        for c in read:
            c["detail"]["offer_stale"]=True
    if viable:
        # The screen order already encodes preference. Prefer fewer open questions.
        best=min(viable,key=lambda c:len(c["detail"]["unknown"]))
        d=best["detail"]
        data["recommendation"]=("优先复核「"+best["title"]+"」"+("（"+d["selected"]+"）" if d["selected"] else "")+
                                "。"+d["reason"])
    elif read:
        data["recommendation"]=("已查看的款式均不符合，建议换候选。" if len(excluded)==len(read)
                                else "现有证据不足以推荐具体款式，需补齐关键规格。")
    else:
        data["recommendation"]=""
    data["impact"]=list(dict.fromkeys(t for c in read for t in c["detail"]["impact"]))[:10]
    return data


def project(observations,item,revision,order,*,refresh_due=()):
    """Project only successful, proof-checked receipts for this exact order, revision and part."""
    data=None
    key=binding(item)
    for obs in observations:
        s=obs.get("study")
        if (data and obs.get("tool")=="market_search" and data["platform"]==obs.get("platform")
                and obs.get("query")==item["query"] and not s):
            urls={v["url"] for v in obs.get("results",[])}
            if (obs.get("status")!="ok" or not data["choices"] or
                    any(c["url"] not in urls for c in data["choices"])):
                data["superseded"]=True
        if (not s or obs.get("status")!="ok" or s["binding"]!=key or s["order"]!=order or
                s["revision"] not in (revision,revision-1)):
            continue
        if s["stage"]=="screen" and obs.get("query")==s.get("search_query",item["query"]):
            data={k:deepcopy(s[k]) for k in ("screen","choices","rejected","images","binding","order")}
            if s.get("search_query"):
                data["search_query"]=s["search_query"]
            if s.get("reserve"):
                data["reserve"]=deepcopy(s["reserve"])
            if s.get("opened_from_image"):
                data["opened_from_image"]=True
            data.update(platform=obs["platform"],observed_at=obs["observed_at"],part=item.get("part",""),
                        revision=s["revision"],version=obs["version"])
            if obs.get("stale"):
                data["offer_stale" if obs.get("study_reference") else "screen_stale"]=True
        elif (data and s["screen"]==data["screen"] and obs["platform"]==data["platform"]
              and s["stage"]=="detail" and obs.get("url")==s["url"]):
            if data.get("reserve") and data["reserve"][0]["url"]==s["url"]:
                data["choices"].extend(data.pop("reserve"))
            for c in data["choices"]:
                if c["url"]==s["url"]:
                    c["detail"]={**s["detail"],"observed_at":obs["observed_at"],"version":obs["version"]}
                    if obs.get("stale"):
                        c["detail"]["offer_stale" if obs.get("study_reference") else "stale"]=True
    if not data:
        return None
    summarize(data)
    if data.get("offer_stale") and data["stage"] not in _COMPLETE:
        # Unfinished comparisons require live destinations. An old list is
        # never handed to the next CUA task as a new click instruction.
        data["screen_stale"]=True
    if data.get("offer_stale") or any((c.get("detail") or {}).get("offer_stale") for c in data["choices"]):
        data["offer_stale"]=True
        for c in data["choices"]:
            if c.get("detail"):
                c["detail"]["offer_stale"]=True
    if (data.get("screen_stale") and data["stage"]=="read" and not _aged(data,"market_search")
            and all(not detail_expired(c["detail"]) for c in data["choices"])):
        # A failed refresh also invalidates the cache head. Keep a complete,
        # still-recent comparison visible, but prohibit positive verification
        # based on the old search. There are no unfinished clicks to resume.
        data.pop("screen_stale")
        for choice in data["choices"]:
            choice["detail"]["search_expired"]=True
    elif data.get("screen_stale"):
        # Preserve the original choices and reading history, not a live
        # instruction to follow these old destinations on the next run.
        data.update(recommendation="",message="原初筛已过期，保留记录供对照。继续选型时会重新搜索。")
    if data.pop("superseded",False) or data["platform"] in refresh_due or data["revision"]!=revision:
        data.update(stage="historical",message="之前的选型来自旧版或已被新检索替代，保留证据供对照。请重新选型。",
                    recommendation="")
    return data


def compact(study):
    """Keep the engineering basis legible in model context without screenshots or raw pages."""
    value=deepcopy(study)
    value.pop("rejected",None)
    value.pop("reserve",None)
    for c in value["choices"]:
        if detail:=c.get("detail"):
            for key in ("parameters","images","options","section"):
                detail.pop(key,None)
    return value


def design_impact(data,design,checks):
    """Read current engineering dependencies, never infer them from a seller's description."""
    part=data.get("part")
    if not part or not design:
        return
    ids={p["id"] for p in design.get("parts",[])}
    if part not in ids:
        data["impact"]=[f"清单零件 {part} 尚未对应到本版几何，请先核对装配位置。",*data["impact"]]
        return
    affected=set()
    for mate in [*design.get("mates",[]),*design.get("rules",[])]:
        pair={mate.get("a"),mate.get("b")}
        if part in pair:
            affected.update(pair & ids)
    rules=[]
    for check in checks:
        if not isinstance(check,dict):
            continue
        parts=check.get("parts",check.get("reads",[]))
        if isinstance(parts,list) and part in parts:
            affected.update(set(parts)&ids)
            if check.get("id"):
                rules.append(check["id"])
    others=sorted(affected-{part})
    data["dependencies"]={"part":part,"related":others,"checks":sorted(set(rules))}
    note=f"若更换 {part}，需重建该件"
    if others:
        note+="，并复查与 "+ "、".join(others)+" 的配合"
    if rules:
        note+=f"，重跑关联的 {len(set(rules))} 项检查"
    data["impact"]=[note+"。",*data["impact"]]


def remaining(sheet):
    return [i for i,item in enumerate(sheet["items"],1)
            if (item.get("study") or {}).get("stage") not in _COMPLETE or
            (item.get("study") or {}).get("review",{}).get("status")=="pending"]


def progress(sheet,job):
    items=[item.get("study") or {} for item in sheet["items"]]
    return {"screened":sum(x.get("stage") in ("read","screened","no_match") for x in items),"read":sum(x.get("stage")=="read" for x in items),
            "verified":sum(bool(x.get("verified")) for x in items),"remaining":len(remaining(sheet)),
            "unresolved":sum((x.get("review") or {}).get("status") in ("blocked","mismatch") for x in items),
            "active":bool(job.get("study_mode") and job.get("status")=="running")}
