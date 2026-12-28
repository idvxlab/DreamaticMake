"""Local purchasing view. Only the host can turn tool observations into item links."""
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import re

from . import m2_discovery, m2_leads, m2_study
from .m1_rules import digest
from .m1_store import _check
from .m2_purchase_notes import selection_note


def self_supplied(item):
    """Only explicit non-purchase instructions. Leave conditional needs on the bill."""
    import unicodedata
    qty,detail=(re.sub(r"\s","",unicodedata.normalize("NFKC",str(item.get(k) or "")))
                for k in ("quantity","detail"))
    if (item.get("purchase_needed") is True or
            re.search(r"缺少|若缺|缺件|不足|不够|按需|或(?:另)?(?:购|买)|则(?:另)?(?:购|买)|如(?:无|没有)|优先自备|可自备|(?:无法|不能)自备",qty+detail)):
        return False
    # Ownership of one item says nothing about multi-unit stock, spares or other parts.
    if re.match(r"^(?:用户|本人)已有(?=$|[。，,;])",detail):
        needs=re.sub(r"(?:无须|无需|不必|不用|不需|不)(?:再)?(?:另购|购买|采购|买)", "", detail)
        if re.search(r"补购|补买|再买|追加|另买|换购|另购|需(?:要)?(?:购|买)|数量待核|不确定|损坏|备份|备用|替换",needs):
            return False
        if re.fullmatch(r"(?:1|一)[个件只台块枚支颗套片根条张对组包盒]?",qty):
            return True
    return bool(item.get("self_supplied") is True or item.get("purchase_needed") is False or
                re.search(r"^(?:(?:由)?(?:用户|本人))?自备(?:$|[\d一二三四五六七八九十两(])|\((?:用户)?自备\)$",qty) or
                re.search(r"(?:^|[。，、,;:(])(?:本项|该件|本件|由用户|用户|本人)?(?:自备|无须另购|无需(?:另购|购买|采购)|不(?:需|用)(?:再)?(?:另购|买|购买|采购)|不另购|库存(?:已)?(?:足够|充足|够用)|已有足够库存)(?=$|[。，、,;:)])",detail))


_MARKETS = {"JD":r"京东|(?<![a-z0-9])jd(?![a-z0-9])", "Taobao":r"淘宝|天猫|taobao|tmall", "Amazon":r"亚马逊|(?<![a-z0-9])amazon(?![a-z0-9])"}
_SITE = re.compile("|".join(f"(?P<{name}>{term})" for name,term in _MARKETS.items()),re.I)
_JOIN = re.compile(r"(?:和|与|或|或者|以及|及|跟|、|/|／|&|和/或|and|or|＋|\+)",re.I)
_BAN = r"(?:不准|不许|不允许|不可以|禁止|禁用|别|不必|不想|不要|不用|无需|不需要|不能|不可|排除|跳过|避开|屏蔽|不)"
_ACCESS = r"(?:通过|使用|搜索|检索|查询|访问|打开|考虑|显示|采购|购买|选择|选用|包括|用|到|去|在|看|查|搜|上|从|走|含|买|选)"
_BEFORE = re.compile(_BAN+r"(?:再|继续|重新|给我|改用|改为|改成|换成|切换到|换到|换用|改查|转到|找|"+_ACCESS+r"){0,6}$")
_AFTER = re.compile(r"^(?:上|平台|这两个平台|这边|都|也|均|一律|暂时|先|就|请|暂|全部){0,5}"+_BAN+
                    r"(?:再|继续|重新|给我){0,3}(?:"+_ACCESS+r"|$)")
_NO_SHOP = re.compile(_BAN+r"(?:再|继续|重新|给我|"+_ACCESS+r"|\s){0,5}"
                      r"(?:(?:任何|所有)?(?:电商|购物平台|采购|找货|网购|商品链接)|任何平台)|"
                      r"只(?:查|看)(?:厂商|厂家|技术资料)")
_DOMESTIC = ("JD","Taobao")
_MAINLAND = r"(?:(?:中国)?大陆|国内|中国境内)"
_LOCAL_ONLY = re.compile(r"(?:只|仅|限于|必须|限定)(?:限|要|在|从|去|查|上|选|用|找|搜|看|买|考虑|支持|允许|采购|购买|能|面向){0,5}"+_MAINLAND+
                         r"|"+_BAN+r"(?:走|用|去|查|买|访问|考虑|采购|从|上|搜){0,4}(?:海外|境外|国外|海淘|跨境)")
_NO_LOCAL = re.compile(_BAN+r"(?:再|从|去|查|上|选|用|找|搜|买|考虑|在){0,4}"+_MAINLAND+r"(?:采购|买|购买|查|搜|找|平台|渠道|商品)")
_LOCAL_BUY = re.compile(_MAINLAND+r"(?:渠道|市场|平台|电商|现货|替代|采购|购买|选购|找|能买|买到|搜|发货)")
_REFERENCE_BEFORE = re.compile(r"(?:参考|样例|类似|例如|比如|示例|仿照|像|来自|提到|对标|之前|原先|以前|上次|曾经|原来)(?:的|是|在|和|从|去|用|给的|查过|查的|看到的|有个|美国){0,4}$",re.I)
_REFERENCE_AFTER = re.compile(r"^(?:上|里|的|曾经|之前|以前|仅|只|都|是|用作|作为|供|作|做){0,6}"
                              r"(?:参考|示例|例子|类似|样例|资料来源|有卖|(?:买|看|搜|查|找)(?:到|过|了|的))")
# A foreign catalogue reference or product URL alone never expands the user's search scope.
_FOREIGN_BEFORE = re.compile(r"(?:改|换|切换|只|仅|限于|仅限|首选|优先|允许|指定|包括|查找|选购|对比|找|逛|试试|搜索|检索|"
                             r"查询|访问|打开|采购|购买|看看|查|搜|买|去|^(?:用|上))(?:一下|一遍|看|美国|美区|美国站|海外|用|在|到|去|从|为|成|要){0,4}$"
                             r"|(?:search|browse|check|look(?:for|up)?|only)(?:on|in)?$",re.I)
_FOREIGN_EXCLUDE = re.compile(r"(?:don['’]t|donot|never|skip|exclude|avoid|no)(?:search|browse|check|use|visit|on|in)*$",re.I)
_FOREIGN_AFTER = re.compile(r"^(?:上|平台|美国站|美区|这边|都|也|一起|可以|能|帮我|请|再|先|来|给我|站内|里){0,6}(?:找|搜|查|采购|选购|购买|买|比价|看看|选型|也行|也可以|都行|都可以|优先)")
_DEFERRED_SITE = re.compile(r"如果|若|假如|否则|实在|不行|没有|没货|无货|找不到|买不到|再考虑|备用|备选|必要时|到时|以后|后续|有需要")
_SHOP = re.compile(r"采购|购入|购物|购置|购买|要买|得买|买什么|买啥|买哪些|买哪[个款家]|怎么买|哪里买|在哪买|"
                   r"链接.{0,6}(?:买|下单)|商品链接|下单|外购清单|物料清单|电商|京东|淘宝|天猫|taobao|\bjd\b",re.I)
_LINK = re.compile(r"\[([^\]\n]{1,240})\]\(https?://[^)\s]+\)",re.I)
_URL = re.compile(r"(?:https?://|www\.)[^\s<>，。；、）)\]】]+",re.I)
_OPERATIONS = ("market_search","market_read")


def _platforms(text,previous):
    """A negative-only instruction subtracts from the inherited scope."""
    text=_URL.sub(" ",text)
    if _NO_SHOP.search(text):
        return []
    mainland=bool(re.search(_MAINLAND,text))
    domestic=[name for name in previous if name in _DOMESTIC]
    positive,denied=set(),set()
    if _LOCAL_ONLY.search(text):
        denied.add("Amazon")
    if _NO_LOCAL.search(text):
        denied.update(_DOMESTIC)
    clauses=re.split(r"[，。;；,！!？?\n]",text)
    for pos,clause in enumerate(clauses):
        # Treat a coordinated list as one object of the verb, e.g. 禁止访问 A 和 B
        # or A、B 都不要搜. A new verb starts a separate instruction.
        groups=[]
        for mention in _SITE.finditer(clause):
            join=clause[groups[-1][-1].end():mention.start()].strip() if groups else ""
            if groups and (not join or _JOIN.fullmatch(join)):
                groups[-1].append(mention)
            else:
                groups.append([mention])
        start=0
        for i,group in enumerate(groups):
            prefix=re.sub(r"\s+","",clause[start:group[0].start()])
            start=group[-1].end()
            end=groups[i+1][0].start() if i+1<len(groups) else len(clause)
            suffix=re.sub(r"\s+","",clause[start:end])
            # In “不要去 A 以外的平台” the negation applies to the other
            # platforms. “A 除外” excludes A itself.
            except_others=suffix.startswith(("以外","之外"))
            names={m.lastgroup for m in group}
            if ((_BEFORE.search(prefix) and not except_others and not re.search(r"能不能(?:在|去|用|搜|查){0,3}$",prefix))
                    or (i==len(groups)-1 and _AFTER.match(suffix)) or suffix.startswith("除外")):
                denied.update(names)
                continue
            if not except_others and (_REFERENCE_BEFORE.search(prefix) or _REFERENCE_AFTER.match(suffix)):
                continue
            if "Amazon" in names:
                deferred=_DEFERRED_SITE.search(prefix) or (
                    pos and re.match("再|才|那就|就",prefix) and _DEFERRED_SITE.search(clauses[pos-1]))
                explicit=except_others or _FOREIGN_BEFORE.search(prefix) or _FOREIGN_AFTER.match(suffix)
                if _FOREIGN_EXCLUDE.search(prefix):
                    denied.add("Amazon")
                if ("Amazon" in denied or deferred or not explicit
                        or re.match(r"^(?:上|的|上的)?同款",suffix)):
                    names.discard("Amazon")
            positive.update(names)
    # Preserve a narrower local order. An explicit mainland request can switch
    # a previous overseas order back, but cannot reopen a closed market scope.
    fallback=(domestic or list(_DOMESTIC)) if mainland and previous else list(previous)
    allowed=[name for name in _MARKETS if name in positive] if positive else fallback
    if positive=={"Amazon"} and _LOCAL_BUY.search(text):
        allowed=[*(domestic or _DOMESTIC),"Amazon"]
    if positive and re.search("优先|首选",text) and not re.search("只|仅|限于",text):
        allowed.extend(domestic or _DOMESTIC)
        if mainland and "Amazon" in allowed:
            allowed=[p for p in allowed if p!="Amazon"]+["Amazon"]
    return list(dict.fromkeys(name for name in allowed if name not in denied))


def platforms(text):
    """The user's restrictions narrow both the agent and the manual buttons."""
    return _platforms(text,_DOMESTIC)


def scope(requests,default=None):
    """Only an explicit change of shopping channels can replace an earlier limit."""
    sites=list(_DOMESTIC if default is None else default)
    for text in requests:
        sites=_platforms(text,sites)
    return sites


def wanted(text):
    return bool(_SHOP.search(text)) and not re.search(
        r"(?:不要|不用|不需要|无需|别|禁止)(?:再|给我|提供|查|打开|看|显示)?(?:采购|购物|购买|商品链接|电商)|"
        r"只(?:问|查|看)(?:规格|原理|资料)",text)


def plain(text):
    """Keep the label, but no model-supplied destination in a shopping answer."""
    clean = _URL.sub("",_LINK.sub(r"\1",text))
    return re.sub(r"(?:上面|上述|以上|前面)(?:的)?[一二三四五六七八九十两\d]*个?链接(?:均|都)?是厂[家商]规格页",
                  "厂商规格可在「资料」中查看",clean)


def _field(value, size):
    if not isinstance(value,str):
        return ""
    return " ".join(plain(value).replace("**","").split())[:size]


def _query(text):
    if not isinstance(text,str):
        return ""
    try:
        return m2_discovery.keywords(text)
    except (TypeError,ValueError):
        return ""


def catalogue(active,work=None):
    """Read the identities from technical receipts, independently of purchase intent."""
    traces = active.get("resources",{}).get("tools",[]) + (work or {}).get("tool_history",[])
    return {t["url"]:t["model"] for t in traces if t.get("model") and t.get("url")
            and t["name"] in ("document","read")}


def identity_terms(models):
    # Adapted catalogues record a manufacturer and its own item ID, e.g. "Maker #123".
    for model in models:
        brand,sep,code = model.partition("#")
        for term in ([brand,code] if sep else [model]):
            if term.strip():
                yield re.compile(r"(?<![a-z0-9])"+re.escape(term.strip())+r"(?![a-z0-9])",re.I)


def separate(item,interfaces,models):
    """Project old lists without promoting their reference part numbers to a new search."""
    ref = models.get(interfaces.get(item.get("part"),{}).get("url"))
    if not ref:
        return item
    if "specs" in item:
        return {**item,"reference":ref}
    def generic(value):
        for term in identity_terms([ref]):
            value = term.sub(" ",value)
        return " ".join(value.replace("#"," ").split())
    name = generic(item["name"])
    if not name:
        name = generic(interfaces[item["part"]].get("name",""))
    query = _query(name) or _query(generic(item["query"]))
    if not query:
        return {**item,"name":"待补充通用品类","reference":ref,"query":"","urls":[]}
    return {**item,"name":name or query,"reference":ref,"query":query,
            "urls":item["urls"] if item["query"]==query else []}


def _legacy_rows(text,tools,interfaces):
    """Read older Markdown lists without changing the conversation or the published CAD."""
    columns = None
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = [s.strip() for s in line.strip().strip("|").split("|")]
        if columns is None:
            qty = next((i for i,c in enumerate(cells) if "数量" in c or "用量" in c),None)
            label = next((i for i,c in enumerate(cells) if re.search("名称|物品|买什么|采购|购买|配件|零件|物料|品名",c)),None)
            if qty is not None and label is not None and qty!=label:
                columns = label,qty
            continue
        label,qty = columns
        if len(cells)<=max(columns) or re.fullmatch(r"[-: ]+",cells[label]):
            continue
        name = _field(cells[label],100)
        detail = _field(" ".join(c for i,c in enumerate(cells) if i not in columns),360)
        if not name or re.search(r"无需购买|不用买|不需另购|自行打印|3D\s*打印件",name+" "+detail,re.I):
            continue
        url = _URL.search(cells[label])
        part = next((k for k,v in interfaces.items() if url and url[0] in (v.get("url"),v.get("source"))),"")
        # Reuse an actual public query only when its product number or name matches.
        compact = lambda s: re.sub(r"[\W_]+","",s).lower()
        words = set(re.findall(r"[a-z]*\d{3,}[a-z]*",name.lower()))
        queries = [t.get("query","") for t in tools if t.get("name")=="market_search" and t.get("query")]
        matches = {q for q in queries if compact(name) in compact(q) or compact(q) in compact(name+detail)
                   or words.intersection(re.findall(r"[a-z]*\d{3,}[a-z]*",q.lower()))}
        if not matches:
            # Word order and separators can differ between a listing and its search.
            matches = {q for q in queries if all(compact(w) in compact(name+detail) for w in q.split())}
        query = next(iter(matches)) if len(matches)==1 else name
        yield dict(name=name,quantity=cells[qty],query=query,detail=detail,part=part)


def _items(proposed,text,tools,interfaces):
    if not proposed:
        proposed = list(_legacy_rows(text,tools,interfaces))
    items = []
    for item in proposed[:48] if isinstance(proposed,list) else []:
        if not isinstance(item,dict):
            continue
        name = _field(item.get("name"),100)
        query = _query(item.get("query")) or _query(name)
        if not name or not query:
            continue
        urls = item.get("urls",[])
        selected = []
        for url in urls[:12] if isinstance(urls,list) else []:
            if isinstance(url,str):
                try:
                    selected.append(m2_discovery.product_url(url)[1])
                except ValueError:
                    pass
        fields = {k:item[k] for k in ("specs","specified") if k in item}
        items.append(dict(name=name,quantity=_field(item.get("quantity"),32) or "待核对",
                          query=query,part=_field(item.get("part"),48),detail=_field(item.get("detail"),360),
                          urls=selected,**fields))
    if not items:
        for t in tools:
            q = _query(t.get("query")) if t.get("name")=="market_search" else ""
            if q and not any(item["query"]==q for item in items):
                items.append(dict(name=q,quantity="待核对",query=q,part="",detail="按检索词恢复的候选，需核对用途与数量",urls=[]))
    return items


def prepare(request,text,proposed,tools,revision,source_revision,interfaces=None,*,allowed=None):
    """Keep structured item requests and receipt references, never arbitrary shopping URLs."""
    channels = [p for p in (platforms(request) if allowed is None else allowed) if p in _DOMESTIC]
    market = [t for t in tools if t.get("name") in _OPERATIONS and t.get("platform") in channels
              and t.get("revision")==source_revision]
    if not channels or not (wanted(request) or proposed or market):
        return None
    items = _items(proposed,text,market,interfaces or {})
    if not items:
        return None
    notes = [_field(line,450) for line in text.splitlines() if re.match(r"^\**(?:辅料|耗材|另备|下单前|注意事项)",line)]
    return {"revision":revision,"source_revision":source_revision,"platforms":channels,"items":items,
            "receipts":[[t["id"],t["result_sha256"]] for t in market if "id" in t and "result_sha256" in t],
            "notes":notes[:4]}


def _binding(item):
    """A query can be shared by several parts. Never transfer their choices by query alone."""
    return digest({k:item.get(k) for k in ("part","name","query","quantity","specs","specified")})


def _source_ok(source,revision):
    return type(source) is int and 0 <= source <= revision <= source+1


def inherit(record,previous):
    """Carry observations for unchanged lines of the same order across a resume or one release.

    Called by the host only after identifying the order. No URL is authorized here.
    Every link still has to pass _proof and the item/platform checks at display time.
    """
    if not record or not previous:
        return record
    revision = record["revision"]
    if (previous.get("batch") and previous["batch"]!=record.get("batch")
            or not _source_ok(previous.get("revision"),revision)
            or not _source_ok(record.get("source_revision"),revision)):
        return record
    old = {_binding(row):row for row in previous["items"]}
    counts = Counter(_binding(row) for row in previous["items"])
    current = Counter(_binding(row) for row in record["items"])
    shared = {key for key in old if counts[key]==1 and current[key]==1}
    sites = [p for p in record["platforms"] if p in previous["platforms"] and p in _DOMESTIC]
    if not sites or not shared:
        return record
    result = deepcopy(record)
    history = []
    for source in [*previous.get("history",[]),previous]:
        if not isinstance(source,dict) or source.get("batch",record.get("batch"))!=record.get("batch"):
            continue
        rev = source.get("source_revision")
        if not _source_ok(rev,revision) or rev>record["source_revision"] or not source.get("receipts"):
            continue
        keys = shared if source is previous else shared.intersection(source.get("rows",[]))
        platforms = [p for p in sites if p in source.get("platforms",[])]
        if keys and platforms:
            choices = ({key:old[key].get("urls",[]) for key in keys} if source is previous
                       else source.get("choices",{}))
            history.append(dict(source_revision=rev,receipts=deepcopy(source["receipts"]),
                                rows=sorted(keys),platforms=platforms,batch=record.get("batch"),
                                choices={key:list(choices[key]) for key in keys if choices.get(key)}))
    if history:
        result["history"] = history
        for row in result["items"]:
            key = _binding(row)
            if key not in shared or row.get("urls"):
                continue
            for url in old[key].get("urls",[]):
                try:
                    platform,canonical = m2_discovery.product_url(url)
                except (TypeError,ValueError,AttributeError):
                    continue
                if platform in sites and canonical==url:
                    row.setdefault("urls",[]).append(url)
    return result


def _proof(store,ident,expected,revision):
    """Check receipt integrity before classifying freshness. Expiry never authorizes a link."""
    try:
        if not re.fullmatch("[0-9a-f]{32}",ident):
            return None
        path = store.meta/"operations"/(ident+".json")
        _check(path.parent,directory=True)
        _check(path)
        record = json.loads(path.read_bytes())
        t, data = record["trace"],record["result"]
        if (t["id"]!=ident or t["project"]!=store.base.name or type(t["revision"]) is not int or t["revision"]!=revision
                or t["name"] not in _OPERATIONS or t["result_sha256"]!=expected or digest(data)!=expected
                or t["status"]!=data["status"] or t["platform"]!=data["platform"]):
            return None
        if data["status"]=="ok":
            if (data.get("tool")!=t["name"] or data.get("scope")!="unverified_leads"
                    or data.get("stale") or not data.get("version")):
                return None
            age = (datetime.now(timezone.utc)-datetime.fromisoformat(data["observed_at"])).total_seconds()
            if age<0:
                return None
            cached = m2_leads.lookup(store,version=data["version"],proof=data)
            field = "query" if t["name"]=="market_search" else "url"
            if (cached["results"]!=data["results"] or cached["request"]!=data["request"]
                    or data["request"]!={"platform":data["platform"],field:data[field]}
                    or t[field]!=data[field] or cached["tool"]!=t["name"]
                    or cached["platform"]!=data["platform"] or cached[field]!=data[field]):
                return None
            # The result remains stale for trading and navigation. Only the
            # exact, still-current generation can be replayed for engineering.
            stale=bool(cached["stale"] or age>=m2_leads.TTL[t["name"]] or cached.get("study_current") is False)
            value=dict(data,stale=stale,_receipt=[ident,expected])
            if (stale and age<m2_leads.STUDY_TTL and cached["current_head"] and cached.get("study_current")
                    and not data.get("cached")):
                value["study_reference"]=True
            return value
        return data
    except (KeyError,TypeError,ValueError,OSError,AttributeError):
        return None


def _observations(store,record):
    """Keep old observations local to their original unchanged rows and platforms."""
    source,revision = record["source_revision"],record["revision"]
    current,prior = [],defaultdict(list)
    if not _source_ok(source,revision):
        return current,prior
    memo = {}
    rows = {_binding(item) for item in record["items"]}
    for group in [*record.get("history",[]),record]:
        if not isinstance(group,dict) or group.get("batch")!=record.get("batch"):
            continue
        rev = group.get("source_revision")
        if not _source_ok(rev,revision) or rev>source:
            continue
        sites = group.get("platforms",[])
        if not isinstance(sites,list) or not isinstance(group.get("receipts"),list):
            continue
        bindings = group.get("rows",[])
        if group is not record and (not isinstance(bindings,list) or not bindings):
            continue
        keys = rows.intersection(k for k in bindings if isinstance(k,str))
        for pair in group["receipts"]:
            if not isinstance(pair,(list,tuple)) or len(pair)!=2 or not all(isinstance(v,str) for v in pair):
                continue
            key = rev,*pair
            if key not in memo:
                memo[key] = _proof(store,*pair,rev)
            data = memo[key]
            if not data or data.get("platform") not in sites:
                continue
            if group is record:
                current.append(data)
            else:
                for binding in keys:
                    choices = group.get("choices",{})
                    selected = choices.get(binding) if isinstance(choices,dict) else None
                    prior[binding].append(dict(data,_selected=selected) if isinstance(selected,list) else data)
    return current,prior


def _channel(platform,item,observations,expiries=None,*,refresh_due=False):
    status, candidates, listings = "not_searched", {}, {}
    valid_until,former = {},{}
    gated = selection_listed = False
    for data in observations:
        if not data or data.get("platform")!=platform:
            continue
        if data.get("reason") in m2_discovery.GATES:
            gated = True
        if "specs" in item and data.get("query")!=item["query"]:
            continue
        if (data.get("query")!=item["query"] and data.get("url") not in item["urls"]
                and data.get("url") not in data.get("_selected",[])):
            continue
        if data["status"]=="ok":
            # One market search returns up to eight leads. Keep the most recent
            # list rather than mixing arbitrary pages from the order's history.
            if data.get("tool")=="market_search":
                listings = {}
                selection_listed = False
            for hit in data["results"]:
                url = hit.get("url")
                if not isinstance(url,str):
                    continue
                try:
                    if m2_discovery.product_url(url)!=(platform,url):
                        continue
                except ValueError:
                    continue
                value = {"title":_field(hit.get("title"),180),"url":url}
                if refresh_due or data.get("stale"):
                    value.update(stale=True,observed_at=data["observed_at"])
                else:
                    valid_until[url] = (datetime.fromisoformat(data["observed_at"]) +
                                        timedelta(seconds=m2_leads.TTL[data["tool"]]))
                if url in item["urls"]:
                    candidates[url] = value
                    if data.get("tool")=="market_search":
                        selection_listed = True
                elif url in data.get("_selected",[]):
                    # Keep a superseded choice in its original receipt context.
                    # A newly chosen product must not silently delete this one.
                    former[url] = dict(value,stale=True,observed_at=data["observed_at"])
                elif "specs" in item and data.get("tool")=="market_search":
                    listings[url] = {**value,"unfiltered":True}
            status = "ok"
        elif data.get("reason") in ("account_abnormal","restricted","site_challenge","sign_in_requested","site_throttled","site_page_error","page_interrupted","project_profile_in_use",
                                    "cua_unavailable","cua_stopped","cua_target_changed","listing_timeout","no_extractable_listing"):
            status = data["reason"] if data.get("observed_at") else "deferred"
        else:
            status = "no_match" if data["status"]=="no_match" else "unavailable"
    # The user requested a fresh pass. Older hits and earlier zero-result
    # searches are evidence of past work, not completion of this pass.
    if refresh_due and status in ("ok","no_match","not_searched"):
        status = "deferred"
    if candidates or listings or former:
        # If a former selection disappeared, show its historical record alongside
        # the new search results, without presenting either as a verified SKU.
        if not selection_listed:
            candidates.update(listings)
        for url,hit in former.items():
            candidates.setdefault(url,hit)
        if expiries is not None:
            expiries.extend(valid_until[url] for url,hit in candidates.items() if not hit.get("stale"))
        channel = {"platform":platform,"status":"candidates","candidates":list(candidates.values())}
        if all(hit.get("stale") for hit in candidates.values()):
            channel["stale"] = True
        if status!="ok":
            channel["last_status"] = status
        return channel
    if gated and status=="not_searched" and "specs" in item:
        status = "deferred"
    return {"platform":platform,"status":"no_match" if status=="ok" else status,"candidates":[]}


def legacy(state,active):
    entries = state.get("entries",[])
    for i in range(len(entries)-1,0,-1):
        reply,question = entries[i],entries[i-1]
        if reply.get("revision")!=state["revision"] or reply["role"]!="assistant" or question["role"]!="user":
            continue
        if not wanted(question["text"]):
            continue
        tools = state.get("last_run",{}).get("tools",[]) if i==len(entries)-1 else []
        record = prepare(question["text"],reply["text"],[],tools,state["revision"],state["revision"],
                         active.get("interfaces",{}))
        if record:
            return {**record,"entry":i}
    return None


def _fit_limits(rechecks,scope,revision,study,ctx,proof,observations):
    """A matching build may withhold approval. It can never supply positive evidence."""
    from . import m2_fit
    if not rechecks or study.get("stage")!="read" or study.get("revision")!=revision-1:
        return
    basis=m2_fit.build_basis(scope,study,ctx["interface"],proof,observations)
    matched=[r for r in rechecks.values() if r.get("part")==ctx.get("part") and r.get("basis")==basis
             and r.get("revision")==revision and r.get("base_revision")==study["revision"]]
    if len(matched)!=1:
        return
    prior=matched[0]
    if len(prior.get("choices",[]))!=len(study["choices"]):
        return
    limits={}
    for choice,result in zip(study["choices"],prior["choices"]):
        detail=choice.get("detail") or {}
        if result.get("selected")!=detail.get("selected") or result.get("version")!=detail.get("version"):
            return
        if result.get("status")!="verified":
            limits[choice["url"]]=result.get("gaps") or prior.get("gaps") or ["本版装配复核未通过"]
    ctx["build_choice_gaps"]=limits


def view(store,state,active):
    """Current-revision projection only. Never mutate archived messages or release hashes."""
    entries = state.get("entries",[])
    record = state.get("purchase") or legacy(state,active)
    sheet = None
    if record and record["revision"]==state["revision"]:
        current,prior = _observations(store,record)
        ids = {p["id"] for p in active.get("design",{}).get("parts",[])}
        models = catalogue(active)
        items,expiries,contexts = [],[],[]
        due = record.get("refresh_due",{})
        from . import m2_order, m2_fit, m2_sourcing
        order=m2_order.identity(record)
        inputs=m2_fit.project_inputs(store,state,active,record)
        design,checks=active.get("design",{}),active.get("checks",[])
        work=state.get("work") or {}
        revision=state["revision"]
        rechecks={}
        circuit={}
        head_notes={}
        same_source=active.get("base")==record["source_revision"]
        origin=record.get("offline_origin")
        if (active.get("revision")==revision and active.get("project")==store.base.name
                and (same_source or isinstance(origin,dict) and m2_order.from_offline(record,active))):
            # An online copy of the same release still needs the actual screw
            # seats and wiring constraints. Reuse no prior product decisions.
            if same_source:
                rechecks=active.get("resources",{}).get("fit_rechecks",{})
            from . import m1_integration
            systems=active.get("systems") or {}
            if (systems.get("project")==store.base.name and systems.get("revision")==revision and
                    (active.get("integration") or {}).get("bill_hash")==m1_integration._bill_hash(record["items"])):
                circuit=systems.get("circuit") or {}
                from . import m1_head_options
                head_notes=m1_head_options.notes(active)
        plan=active.get("filament") or {}
        if plan:
            from . import m1_integration
            if (plan.get("revision")!=record["revision"] or plan.get("project")!=store.base.name or
                    (active.get("integration") or {}).get("bill_hash")!=m1_integration._bill_hash(record["items"])):
                plan={}
        if work.get("draft") and m2_order.link(dict(work),record):
            plan={}
            circuit={}
            head_notes={}
            revision+=1
            rechecks=work.get("fit_rechecks",{}) if work.get("ready") else {}
            design=work["draft"]
            checks=next((o["checks"] for o in reversed(work.get("observations",[])) if o.get("checks")),[])
        build_scope=m2_fit.build_scope(inputs) if rechecks else None
        for item in record["items"]:
            key = _binding(item)
            binding=m2_study.binding(item)
            observations=[]
            for obs in [*prior.get(key,[]),*current]:
                scope=obs.get("study") or obs.get("line_scope")
                if scope and (scope.get("binding")!=binding or scope.get("order")!=order):
                    continue
                if obs.get("line_scope"):
                    if scope.get("revision")!=record["source_revision"] or scope.get("query")!=obs.get("query"):
                        continue
                    obs=dict(obs,query=item["query"])
                observations.append(obs)
            pending = due.get(key,[]) if isinstance(due,dict) else []
            study=m2_study.project(observations,item,record["source_revision"],order,refresh_due=pending)
            item = separate(item,active.get("interfaces",{}),models)
            row = {k:item[k] for k in ("name","quantity","query","detail")}
            if len(items)+1 in head_notes:
                row["seat_note"]=head_notes[len(items)+1]
            from . import m2_processing
            if processing:=m2_processing.note(item):
                row["processing_note"]=processing
            notes=[g["text"] for g in plan.get("groups",[]) if g.get("line")==len(items)+1]
            if notes:
                row["filament_notes"]=notes
            ctx=None
            if "specs" not in item:
                # Keep the receipt's original immutable query for display, but
                # never replay an opaque seller title as the next lookup.
                from . import m2_market_terms
                try:
                    category=m2_market_terms.safe_category(item["name"],models.values())
                    if item.get("specified"):
                        query=m2_sourcing.need(dict(item,name=category,specs=[]),
                                               {"requests":inputs.get("requests") or [""]})["query"]
                    else:
                        query=m2_market_terms.discovery_queries(dict(item,name=category),category)[0]
                except ValueError:
                    query=""
                if query!=item["query"]:
                    row["next_query"]=query
            if "specs" in item:
                try:
                    if not isinstance(inputs["interfaces"].get(item.get("part"),{}),dict):
                        raise ValueError("接口记录已更新，先重新读取当前工程。")
                    query,ctx=m2_sourcing.search_plan(item,inputs,{"technical_models":list(models.values())})
                except ValueError:
                    # Preserve historical evidence without offering an invalid
                    # brand, part number or unscoped query for one-click search.
                    row["next_query"]=""
                else:
                    if query!=item["query"]:
                        row["next_query"]=query
                    row["criteria"]=[r["label"] for r in ctx["requirements"] if r["hard"]]
                    if ctx.get("drive_target"):
                        row["drive_target"]=ctx["drive_target"]
                    if note:=m2_fit.mounting_note(ctx):
                        row["mounting_note"]=note
                    if ctx.get("installation"):
                        from . import m2_panel_fit
                        panel=m2_panel_fit.reference(ctx) or {}
                        if panel.get("cutout"):
                            row["panel_cutout_mm"]=panel["cutout"]
                            if panel.get("barrel"):
                                row["panel_barrel_mm"]=panel["barrel"]
                        row["fit_note"]="按具体款式复核含接口的长宽高及安装位置"
                        slot=ctx["installation"].get("slot") or {}
                        if (item.get("part") and slot.get("part")==item["part"]
                                and m2_fit._xyz(slot.get("size")) and not ctx.get("sheet_stock")):
                            row["reservation_mm"]=list(slot["size"])
            row["detail"]=plain(selection_note(row["detail"],row.get("criteria"),circuit=circuit,
                                               line=len(items)+1,name=row["name"]))
            if item.get("reference"):
                row["reference"] = item["reference"]
            row["part"] = item["part"] if item["part"] in ids else ""
            if study:
                m2_study.design_impact(study,design,checks)
                proof=record.get("study_sources",{}).get(m2_fit.proof_key(study))
                evidence={}
                if proof and study.get("stage")!="historical":
                    from . import m2_study_sources
                    evidence=m2_study_sources.resolve(store,proof,study=study)
                ctx=ctx or m2_fit.context(item,inputs)
                _fit_limits(rechecks,build_scope,revision,study,ctx,proof,observations)
                m2_fit.review(study,ctx,evidence)
                row["study"]=study
                if (study.get("offer_stale") and study.get("stage")=="read" and not study.get("screen_stale")
                        and study["review"]["status"]!="pending"):
                    due_at=min(datetime.fromisoformat(r["observed_at"]) for r in
                               [study,*(c["detail"] for c in study["choices"])])+timedelta(seconds=m2_leads.STUDY_TTL)
                    if due_at>datetime.now(timezone.utc):
                        expiries.append(due_at)
                if study.get("search_query"):
                    # Group a refined search with this line only after the
                    # signed order, revision, part and screen have matched.
                    observations=[dict(o,query=item["query"]) if o.get("query")==study["search_query"]
                        and (o.get("study") or {}).get("screen")==study["screen"] else o for o in observations]
            row["channels"] = [_channel(name,item,observations,expiries,
                                        refresh_due=isinstance(pending,list) and name in pending)
                               for name in record["platforms"] if name in _DOMESTIC]
            if study:
                previous=study.get("search_query",item["query"])
            else:
                previous=next(((o.get("line_scope") or {}).get("query") or o["query"]
                               for o in reversed(observations) if o.get("query")==item["query"]
                               and o.get("tool")=="market_search" and o.get("observed_at")),None)
            if previous and previous!=row.get("next_query",row["query"]):
                row["previous_query"]=previous
            if (active.get("integration") or {}).get("desktop_review") and not work.get("draft"):
                from . import m2_desktop_plan
                if evidence:=m2_desktop_plan.project(store,active,record["items"],item,ctx or m2_fit.context(item,inputs)):
                    row["desktop_design"]=evidence
                    deadline=datetime.fromisoformat(evidence["observed_at"].replace("Z","+00:00"))+timedelta(days=1)
                    if deadline>datetime.now(timezone.utc):
                        expiries.append(deadline)
            contexts.append(ctx)
            items.append(row)
        sheet = {"revision":state["revision"],"title":active.get("design",{}).get("title") or store.base.name,
                 "items":items,"notes":record["notes"]}
        # Expiry alone must not break an already-open tab. The host still
        # resolves the exact item and candidate by index from a fresh view.
        identity = deepcopy(sheet)
        for row in identity["items"]:
            row.pop("desktop_design",None)
            # Display-only copy from the current installation. The release and
            # live fit context already bind its source; retain existing receipts.
            row.pop("reservation_mm",None)
            row.pop("panel_cutout_mm",None)
            row.pop("panel_barrel_mm",None)
            for channel in row["channels"]:
                channel.pop("stale",None)
                for hit in channel["candidates"]:
                    hit.pop("stale",None)
                    hit.pop("observed_at",None)
        # A single-platform offline bill can look identical before and after handoff.
        # Bind its new live projection to the batch, leaving historic IDs alone.
        if isinstance(origin,dict) and origin.get("mode")=="visual":
            identity["visual_batch"]=order
        if isinstance(origin,dict) and origin.get("mode")=="desktop":
            identity["desktop_batch"]=order
        sheet["id"] = digest([store.base.name,state.get("active"),record["entry"],identity])[:32]
        # Origin labels explain the already-bound criteria. They must not
        # change the identity of a bill or grant permission to change a part.
        from . import m2_requirements
        for row,ctx in zip(items,contexts):
            if ctx and row.get("criteria"):
                rules=[r for r in ctx["requirements"] if r["hard"]]
                if [r["label"] for r in rules]==row["criteria"]:
                    row["criteria_origins"]=[m2_requirements.decision_scope(r)["origin"] for r in rules]
        from . import m2_visual_receipt
        m2_visual_receipt.project(store,state,record,sheet,inputs,expiries,contexts)
        if expiries:
            sheet["next_expiry"] = min(expiries).isoformat()
    visible = []
    for index in range(max(0,len(entries)-60),len(entries)):
        entry = dict(entries[index])
        if entry["role"]=="assistant":
            current = bool(sheet and index==record["entry"])
            if current or entry.get("procurement") or (index and wanted(entries[index-1]["text"])):
                entry["text"] = plain(entry["text"])
                entry["procurement"] = True
            if current:
                entry["purchase_id"] = sheet["id"]
        visible.append(entry)
    return visible,sheet
