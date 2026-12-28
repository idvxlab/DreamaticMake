"""Shared resource catalogue and bounded, auditable engineering operations.

The model can request a named operation. It never supplies a host path or a module.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import lru_cache
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from .m1_rules import digest
from .codex_backend import QuotaUnavailable
from .m1_store import _check, _directory, _write, _encode

ROOT = Path(__file__).resolve().parents[1]
CATALOG = json.loads((ROOT/"resources/tools.json").read_bytes())
MAX_TOOLS = 24
_DESIGN_STUDY = ContextVar("design_study_budget",default=None)
ID = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}")
HASH = re.compile("[0-9a-f]{64}")

# Discover operations by engineering intent, without mapping a product name to a design.
_INTENTS = (
    (r"工业设计|外观|造型|外壳|曲面|网格|Blender|Rhino|3DM|OBJ",
     ("parametric",), ("shape_exchange",)),
    (r"会动|能动|运动|转动|旋转|摆动|转一圈|卡住|卡死|碰撞|咬合|啮合|传动|顺畅",
     ("assembly", "verification"), ("check", "measure")),
    (r"尺寸|多大|多宽|多厚|多长|多高|直径|净距|间隙|碰到|放得下|装得下|装得进",
     ("verification",), ("measure", "check")),
    (r"买东西|买到|哪买|采购|下单|电商|网购|商品|购买|找货",
     ("sourcing",), ("market_search", "market_read", "research_cache")),
    (r"查资料|查手册|文档|规格书|说明书|数据表|厂商|厂家",
     ("sourcing",), ("knowledge", "search", "read", "web_search", "web_read")),
    (r"建模|几何|试算|画个|画一个|三维模型|模型库",
     ("parametric",), ("trial", "assets", "asset")),
    (r"试印|切片|薄壁|好不好做|能做出来|能不能做|怎么做|如何制作",
     ("dfm",), ("check", "measure")),
)


def _intent(query):
    method_ids, operation_ids = set(), set()
    for expression, selected, tools in _INTENTS:
        if re.search(expression, query, re.I):
            method_ids.update(selected)
            operation_ids.update(tools)
    return method_ids, operation_ids


def library():
    root = Path(os.environ.get("ZHIZAO_LIBRARY") or ROOT/".runs/resources")
    root.mkdir(parents=True, exist_ok=True)
    _check(root, directory=True)
    return root


def private_library(store):
    return _directory(store.meta/"private-assets")


def asset_folder(store, ident):
    private = private_library(store)
    return private if HASH.fullmatch(ident) and (private/ident).exists() else library()


def brief_measurement(value, page=0):
    """Never put thousands of B-Rep faces into a planning turn."""
    result = dict(value)
    for key, size in (("cylinders",36),("planes",12)):
        if key not in value:
            continue
        rows = value[key]
        if key == "planes":
            rows = sorted(rows, key=lambda v: -v["area"])
        result[key] = rows[page*size:(page+1)*size]
        if len(rows) > size:
            result[key+"_total"] = len(rows)
            result[key+"_page"] = page
    return result


def brief_asset(record, page=0):
    from . import m2_assets
    result = {k:v for k,v in record.items() if k not in ("measurement","program","files")}
    result.update(m2_assets.scope_flags(record))
    result["measurement"] = brief_measurement(record.get("measurement",{}),page)
    return result


def compact(value):
    if isinstance(value, dict):
        if "cylinders" in value or "planes" in value:
            return brief_measurement(value)
        return {k:compact(v) for k,v in value.items()}
    if isinstance(value,list):
        return [compact(v) for v in value]
    return value


@lru_cache(maxsize=1)
def methods():
    records = {}
    for path in sorted((ROOT/"resources/methods").glob("*.json")):
        data = json.loads(path.read_bytes())
        if data["id"] != path.stem or not data["steps"] or not data["criterion"]:
            raise ValueError("专业方法内容不完整")
        re.compile(data["match"])
        records[path.stem] = {**data,"version":digest(data)}
    return records


def discover(query=""):
    q = query.strip().lower()
    terms = set(re.findall(r"[a-z_]+|[\u4e00-\u9fff]+",q))
    phrases = {word[i:i+2] for word in terms if len(word)>2 and not word.isascii()
               for i in range(len(word)-1)} - {"一个","这个","完成","需要","可以","是否","如何","什么","使用"}
    matched_methods, matched_tools = _intent(q)
    def matches(key, spec):
        text = " ".join([key]+[spec.get(k,"") for k in ("purpose","title","scope","group")]).lower()
        return key in matched_methods or key in matched_tools or not q or q in text or any(term in text for term in terms | phrases) or (
            "match" in spec and re.search(spec["match"],q,re.I))
    return {"limits":{"calls_per_request":MAX_TOOLS,"whole_order_max":72,"calls_per_turn":5,"arguments_chars":24000,
                      "result_chars":2000000,"geometry_seconds":90,"step_bytes":32*1024*1024},
            "permissions":{"local":"本地查阅","project":"仅绑定本次草稿","network":"只读公开资料。京东淘宝走专用浏览器，亚马逊匿名。检索线索按项目缓存",
                           "cad":"受控试算或创建项目资产","cache":"保存可回查的原文位置"},
            "receipt":"调用编号可在当前项目 .m1/operations 核对版本、入参和结果。失败含 error 或未取得资料的状态。",
            "tools":[{"name":name,**item} for name,item in CATALOG.items() if matches(name,item)],
            "methods":[{k:spec[k] for k in ("id","title","scope","version")} for name,spec in methods().items()
                       if matches(name,spec)]}


def activate(work, name, reason, source="automatic"):
    data = methods()[name]
    entry = work.setdefault("methods",{}).setdefault(name,{})
    if entry.get("version")!=data["version"]:
        entry.clear()
    entry.setdefault("sources",{})[source] = reason
    if source!="automatic" or entry.get("source") not in ("agent","standalone"):
        entry.update(version=data["version"],reason=reason,source=source)
    return {k:v for k,v in data.items() if k not in ("match","signal")}


def prepare(work, interfaces):
    query = work["requests"][-1]
    # A negated shopping request alone does not imply a component selection task.
    # Keep positive technical requirements in the rest of the message.
    query=re.sub(r"(?:不必|无需|不要|不用|不需要|禁止|跳过|别)(?:再|去|查|打开|提供|显示|考虑|\s){0,4}"
                 r"(?:采购|网购|购物|购买|电商|找货|商品链接|下单)","",query)
    matched, _ = _intent(query)
    for key, spec in methods().items():
        hit = re.search(spec["match"],query,re.I)
        if hit or (interfaces and key=="assembly"):
            activate(work,key,"需求命中「"+hit[0]+"」" if hit else "已指定外部接口")
        elif key in matched:
            activate(work,key,"根据任务描述自动选用")
    groups = {"core","geometry"}
    if "sourcing" in work.get("methods",{}) or "alternatives" in work.get("methods",{}) or interfaces:
        groups.update(("source","asset"))
    if "assembly" in work.get("methods",{}):
        groups.add("asset")
    work["groups"] = sorted(groups | set(work.get("groups",[])))


def _planner_tools(work):
    """Project the current order without deleting old receipts or charging tools twice."""
    history=work.get("tool_history",[])
    results=work.get("tool_results",[])
    if "market_context_start" not in work:
        return history,results
    from . import m2_purchase
    sites=m2_purchase.scope(work.get("requests",[]),work.get("prior_platforms"))
    market=("market_search","market_read")
    start=work["market_context_start"]
    versions={t["version"] for t in history[start:] if t.get("name") in market and t.get("version")
              and not t.get("cached") and t.get("platform") in sites}
    for row in work.get("sourcing",{}).values():
        study=row.get("study") or {}
        if study.get("order")==work.get("order_id") and study.get("platform") in sites:
            versions.add(study.get("version"))
            versions.update((c.get("detail") or {}).get("version") for c in study.get("choices",[]))

    def current(data):
        return (data.get("platform") in sites and bool(data.get("version")) and data["version"] in versions)

    visible=[]
    for index,t in enumerate(history):
        name=t.get("name")
        # The automatic source batch includes technical lookups triggered by
        # a particular variant. Independent CAD and knowledge calls stay visible.
        if index<start and (name in market or t.get("origin")=="batch" and t.get("group")=="source"):
            continue
        if name in market and (t.get("platform") and t["platform"] not in sites or t.get("cached") and not current(t)):
            continue
        if name=="research_cache" and t.get("platform") and not current(t):
            continue
        visible.append(t)
    ids={t["id"] for t in visible if t.get("id")}
    projected=[]
    for result in results:
        if result.get("receipt") not in ids:
            continue
        data=result.get("data") or {}
        if result.get("name")=="research_cache":
            # Project-wide cache searches can mix web references and old goods.
            if data.get("tool") in market and not current(data):
                continue
            if data.get("scope")=="project_leads_only":
                keep=[r for r in data.get("results",[]) if r.get("tool") not in market or current(r)]
                if len(keep)!=len(data.get("results",[])):
                    data=dict(data,results=keep,status="ok" if keep else "no_match")
                    data.pop("results_total",None)
                    result=dict(result,data=data)
        projected.append(result)
    return visible,projected


def prompt(work):
    history,results=_planner_tools(work)
    return {"tools":{k:v for k,v in CATALOG.items() if v["group"] in work.get("groups",())},
            "more_tools":[k for k,v in CATALOG.items() if v["group"] not in work.get("groups",())],
            "methods":{k:methods()[k]["steps"] for k in work.get("methods",{}) if k in methods()},
            "tool_history":[{k:v for k,v in t.items() if k not in ("leads","summary")} for t in history[-16:]],
            "tool_results":results[-6:]}


def _counts(rows):
    passed = sum(row.get("status")=="pass" for row in rows)
    failed = sum(row.get("status")=="fail" for row in rows)
    return passed, failed, len(rows)-passed-failed


def _comparison(rows):
    """Reject empty, stale and non-evaluable comparisons as method evidence."""
    fresh = [r for r in rows if r.get("freshness")=="fresh" and not r.get("superseded")
             and r.get("checks") and all(c.get("status") in ("pass","fail") for c in r["checks"])]
    return len({r["version"] for r in fresh if r.get("version")})


def _check_summary(rows):
    passed, failed, pending = _counts(rows)
    return f"{passed} 项通过，{failed} 项未通过，{pending} 项待核对"


def evaluate_methods(work, report):
    """Report scoped, countable evidence. Loading a method never constitutes acceptance."""
    checks = report.get("checks",[])
    received = work.get("tool_history",[])[work.get("tool_start",0):]
    active_receipts = {r.get("id") for r in received if r.get("status")=="ok" and r.get("name")=="method"}
    comparisons = [e.get("comparison",[]) for e in received if e.get("name")=="compare" and e.get("status")=="ok"]
    compared = max((_comparison(rows) for rows in comparisons), default=0)
    docs = report.get("interfaces",{})
    evidenced = sum(bool(i.get("document")) and any(isinstance(f,dict) and f.get("locator") and f.get("values")
                      for f in i.get("evidence",[])) for i in docs.values())
    requirements, design = report.get("requirements",[]), report.get("design",{})
    rules = [r for r in design.get("rules",[]) if r.get("source") and r.get("metric")]
    measured = report.get("measurements",{}).get("parts",{})
    generated = [p for p in design.get("parts",[]) if p.get("code") and not p["code"].startswith("asset:")]
    models = sum(bool(measured.get(p["id"],{}).get("size")) for p in generated)
    mates = [c for c in checks if c.get("id","").startswith("mate/")]
    manufacturing = [c for c in checks if re.match(
        r"system/(?:bed|mesh|wall|holes|heat|stress|trial|process|slice)/",c.get("id","")) and c.get("parts")]

    def coverage(rows):
        passed, failed, pending = _counts(rows)
        return "failed" if failed else "partial" if pending and passed else "observed" if passed else "missing"

    signals = {
        "requirements":("observed" if requirements and rules else "missing",
                        f"{len(requirements)} 条需求，{len(rules)} 条带出处的数值约束。仍需核对遗漏的要求。"),
        "compare":("observed" if compared>=2 else "partial" if compared else "missing",
                   f"本次请求中，单次最多有 {compared} 个不同版本可据当前资料判定。至少需两个版本才能比较方案。"),
        "evidence":("observed" if evidenced and evidenced==len(docs) else "partial" if evidenced else "missing",
                    f"{len(docs)} 个接口中有 {evidenced} 个绑定了可定位的资料字段。商品款式与实物仍需核对。"),
        "geometry":("observed" if models and models==len(generated) else "partial" if models else "missing",
                    f"{len(generated)} 个自制件中有 {models} 个具备源程序和尺寸读回。未验证改动后的参数联动。"),
        "checks":(coverage(checks),_check_summary(checks)+"。仅覆盖已有判据。"),
        "mates":(coverage(mates),"定位检查中"+_check_summary(mates)+"。还需核对装入路径与运动。"),
        "pending":(coverage(manufacturing),"按零件记录的工艺检查中"+_check_summary(manufacturing)+"。仍需实物试制。")}
    labels = {"observed":"有对应产出，仍需核对","partial":"部分有据","failed":"有未通过项","missing":"证据不足"}
    rows = []
    for key, info in work.get("methods",{}).items():
        if key not in methods():
            continue
        method = methods()[key]
        status, observation = signals.get(method["signal"],("missing","未找到对应的检查记录。"))
        if info.get("version") != method["version"]:
            status, observation = "missing", "方法版本已变化，需按新版本重新评估。"
        if info.get("source")=="agent" and info.get("receipt") not in active_receipts:
            info = {**info,"source":"inherited","reason":"沿用上轮加载的方法"}
        rows.append({**info,"id":key,"title":method["title"],"criterion":method["criterion"],
                     "result":labels[status],"status":status,"observation":observation})
    return rows


def validate(kind, value):
    if kind=="bool":
        return type(value) is bool
    if kind=="integer":
        return type(value) is int and 0<=value<=10000
    if kind in ("hashes","list"):
        return isinstance(value,list) and len(value)<=64 and (kind=="list" or
                (len(value)>0 and all(validate("hash",v) for v in value)))
    if not isinstance(value,str) or not value.strip() or "\0" in value:
        return False
    if kind in ("id","hash"):
        return bool((ID if kind=="id" else HASH).fullmatch(value))
    if kind=="url":
        return value.startswith("https://") and len(value)<2000
    return kind in ("text","program") and len(value)<=(12000 if kind=="program" else 2000)


def checked(spec, args):
    if not isinstance(args,dict) or set(args)-spec.keys():
        raise ValueError("未知入参，要求 "+str(spec))
    if len(json.dumps(args,ensure_ascii=False,allow_nan=False))>24000:
        raise ValueError("工具参数过长")
    for key,kind in spec.items():
        if kind.endswith("?") and (key not in args or (kind=="text?" and args[key]=="")):
            continue
        if not validate(kind.rstrip("?"),args.get(key)):
            raise ValueError(f"{key} 应为 {kind}，请检查工具声明")


def _geometry(store, name, args, expected=None):
    from .m1 import current, checked_candidate
    from .m1_geometry import build
    from .m1_rules import evaluate
    if name=="trial":
        with TemporaryDirectory(dir=store.meta) as temp:
            spec = {"title":"几何试算","parts":[{"id":"trial","name":"试算","offset":[0,0,0],
                                                   "color":"#26867b","code":args["code"]}]}
            return brief_measurement(build(Path(temp),spec,None)["parts"]["trial"])
    state = store.read()
    source = {"revision":state["revision"]}
    if args.get("draft"):
        if not state["work"]:
            raise ValueError("当前没有可复核的已检查草稿")
        stage,active = checked_candidate(store,state,allow_reference=True)
        source.update(draft=stage.name, published=False)
    else:
        active = current(store,state)
        if not active:
            raise ValueError("还没有可复核的已发布几何，查询已检查草稿请指定 draft=true")
    data = active["measurements"]
    if name=="check":
        return {**source,"checks":evaluate(active["design"],data)}
    a,b = args["a"],args.get("b")
    if "candidate" in args:
        from . import m2_candidate_fit, m2_assets
        if expected is not None and state["revision"]!=expected:
            raise ValueError("试排所用工程版本已过期")
        ident=args["candidate"]
        root=asset_folder(store,ident)
        record,files=m2_assets._packet(root,ident)
        folder=stage if args.get("draft") else store.folder(state)
        trial=m2_candidate_fit.compare(folder,active,record,files["model.step"],args)
        latest=store.read()
        if latest["revision"]!=state["revision"]:
            raise ValueError("试排期间工程版本改变，需复核新版")
        if args.get("draft"):
            target,report=checked_candidate(store,latest,allow_reference=True)
        else:
            target,report=store.folder(latest),current(store,latest)
        if target!=folder or report!=active:
            raise ValueError("试排期间装配已变更，请重新核对")
        m2_assets.get_asset(root,ident)
        return {**source,"part":a,"trial":trial}
    if "offset" in args or "rotation" in args or "probe" in args:
        raise ValueError("指定位姿需要同时提供候选模型 candidate")
    if b:
        pair = next((p for p in data["pairs"] if {p["a"],p["b"]}=={a,b}),None)
        if pair is None:
            raise ValueError("需要该装配中两个不同的零件 ID")
        return {**source,"pair":pair,"units":{"clearance":"mm","overlap":"mm³"}}
    return {**source,"part":a,**brief_measurement(data["parts"][a],args.get("page",0))}


def _source(root,name,args):
    from . import m2_research as r
    if name=="knowledge":
        return {"knowledge":r.lookup(root,**args)}
    fn = {"read":r.read, "search":r.search, "document":r.load, "compare":r.compare, "remember":r.save}[name]
    result = fn(root,**args)
    if name=="read" and result.get("reason")=="unsupported_document_url":
        result["notice"] = "该入口只提取已适配厂商的技术字段。查商品用 market_search，商品链接用 market_read，其他公开网页或手册用 web_read。"
    return result


def _asset(store,root,name,args,work):
    from . import m2_assets as a
    if name=="assets":
        shared = a.search_assets(root,args.get("query",""))
        private = a.search_assets(private_library(store),args.get("query",""))
        rows = {r["id"]:{**r,"visibility":scope} for scope,items in (("shared",shared),("project",private)) for r in items}
        return {"assets":compact(list(rows.values()))}
    if name in ("asset","select"):
        record = a.get_asset(asset_folder(store,args["id"]),args["id"])
        if name=="asset":
            return brief_asset(record,args.get("page",0))
        from .m2_interfaces import from_asset
        interface = from_asset(record)
        from .m2_interfaces import ensure_fresh
        ensure_fresh({args["part"]:interface})
        work.setdefault("selected",{})[args["part"]] = interface
        return interface
    from . import m2_research as r
    data = dict(args)
    version = data.pop("document",None)
    doc = r.load(root,version) if version else {}
    if version and (doc.get("status","ok") != "ok" or r.get_latest(root,doc["url"]) != version
                    or r.freshness(root,doc["url"])!="fresh"):
        raise ValueError("资料已更新或不可用，重新读取最新版本")
    if name=="fetch_step":
        url = data.pop("url")
        if doc and url not in [item["url"] for item in doc["links"]]:
            raise ValueError("该 STEP 链接未出现在绑定的资料中")
        evidence = {"kind":"厂商模型链接","document":version,"url":doc.get("url",url),"fields":[]}
        from . import m2_sources
        if m2_sources.shared_model(url) or any(
                item["url"]==url and (item.get("scope")=="family_candidate" or item.get("variant_confirmed") is False)
                for item in doc.get("links",[])):
            evidence.update(scope="family_candidate",variant_confirmed=False)
            data.update(applicability="同系列共用模型，仅供静态试排",
                        simplifications="款式及附件未确认。不能将某款的技术字段套用到此模型。")
        record = a.import_step(root,r.download_step(root,url),source=url,
                               evidence=json.dumps(evidence,ensure_ascii=False),**data)
    else:
        fields = data.pop("fields")
        index = {f["id"]:f for f in doc["fields"]}
        if not fields or not all(isinstance(f,str) and f in index for f in fields):
            raise ValueError("简模须引用已读取资料内的精确字段 id，不能使用标题、搜索词或臆测")
        if any(index[f].get("conflict") for f in fields):
            raise ValueError("关键字段有冲突，不能据此生成简模")
        evidence = {"kind":"资料依据的简模，程序为设计假设","document":version,
                    "url":doc["url"],"fields":fields}
        if not any(index[f].get("unit")=="mm" for f in fields):
            evidence.update(kind="未引用尺寸资料，几何均为设计假设",geometry_assumed=True)
            data["applicability"]="仅按设计假设占位，引用字段不含尺寸"
        record = a.create_asset(private_library(store),source=doc["url"],version=version,
                                evidence=json.dumps(evidence,ensure_ascii=False,separators=(",",":")),**data)
    summary = brief_asset(record)
    if name=="model_asset":
        # L/W/H may use different axes or a different datum. Differences require review,
        # and even exact envelope agreement cannot establish hole positions or fit.
        dimensions = summary["measurement"]["size"]
        cited = [index[f] for f in fields]
        summary["unmatched_envelope_mm"] = sorted({f["values"][0] for f in cited
            if f.get("unit")=="mm" and len(f.get("values",[]))==1
            and re.fullmatch(r"(?:overall )?(?:height|width|length)|(?:总|外形)?(?:长|宽|高)(?:度)?",
                             f.get("label","").strip(),re.I)
            and all(abs(f["values"][0]-v)>1e-4 for v in dimensions)})
        summary["notice"] = ("未引用任何尺寸，全部几何仅为设计假设，不能认作厂商尺寸。"
                             if summary["geometry_assumed"] else
                             "仅本项目可用。外包比对仅作提醒，请核实方向、基准和安装接口。")
    return summary


def _run(store,work,name,spec,args,origin):
    if name=="shape_exchange":
        from . import m5_project
        return m5_project.resource(store,work["revision"],args,readonly=work.get("readonly",False))
    if name=="discover":
        found = discover(**args)
        work["groups"] = sorted(set(work.get("groups",[])) | {r["group"] for r in found["tools"]})
        return found
    if name=="method":
        explicit = "standalone" if origin=="standalone" else "agent"
        return activate(work,args["id"],"独立调用" if explicit=="standalone" else "模型主动加载",explicit)
    if spec["group"]=="geometry":
        return _geometry(store,name,args,work.get("revision"))
    if spec["group"]=="source":
        if name in ("market_search","market_read","web_search","web_read","research_cache"):
            from . import m2_leads
            return m2_leads.run(store,work,name,args)
        return _source(library(),name,args)
    return _asset(store,library(),name,args,work)


@contextmanager
def design_study(work, count):
    """Only the bound source loop may use the extra calls. Never persist a grant."""
    token=_DESIGN_STUDY.set((work,count))
    try:
        work.setdefault("metrics",{})["resource_limit"]=tool_limit(work)
        yield
    finally:
        _DESIGN_STUDY.reset(token)


def design_study_size(work):
    grant=_DESIGN_STUDY.get()
    return grant[1] if grant and grant[0] is work else 0


def tool_limit(work):
    # One screen plus up to three detail receipts per line. Re-entering
    # sourcing still spends the original turn's history, never a fresh pool.
    count=design_study_size(work)
    if work.get("readonly") and work.get("study_mode") and work.get("run_id"):
        count=len(work.get("study_lines") or [])
    if count<=1:
        return MAX_TOOLS
    maximum=min(72,max(MAX_TOOLS,4*count))
    cap=os.environ.get("ZHIZAO_STUDY_TOOL_LIMIT","").strip()
    if cap:
        if not re.fullmatch("[1-9][0-9]?",cap):
            raise ValueError("ZHIZAO_STUDY_TOOL_LIMIT 须为 1 至 72 的整数")
        if int(cap)>72:
            raise ValueError("ZHIZAO_STUDY_TOOL_LIMIT 须为 1 至 72 的整数")
        return min(maximum,int(cap))
    return maximum


def tools_left(work):
    used = len(work.get("tool_history",[])) - work.get("tool_start",0)
    return max(0, tool_limit(work)-used)


_LABELS = {
    "shape_exchange":"外形与装配复核",
    "discover":"查找工具与方法", "method":"加载专业方法", "knowledge":"查共享知识库",
    "research_cache":"查项目检索记录", "web_search":"搜索公开网页", "web_read":"阅读网页或手册",
    "market_search":"搜索商品", "market_read":"查看商品款式", "search":"搜索已接入的厂商目录",
    "read":"提取厂商规格", "document":"回看指定资料版本", "remember":"保存资料依据",
    "compare":"对照规格", "assets":"查找几何模型", "asset":"读取模型尺寸",
    "fetch_step":"导入厂商 STEP", "model_asset":"生成项目简模", "select":"将模型绑定到草稿",
    "measure":"量测零件", "check":"复核设计条件", "trial":"独立试算零件"}


def _problem(status, reason, error):
    """Return fixed user-facing categories. Never copy a rejected argument or host exception."""
    if status in {"no_match","no_results"}:
        return "empty","未找到","没有可用结果。可换关键词或核对来源。"
    if status=="stale":
        return "stale","版本待更新","资料已过期或出现较新版本。请刷新后再核对。"
    if status=="incomplete":
        return "incomplete","部分受阻","部分来源未返回数据，不能据此排除其他候选。"
    if reason=="listing_timeout":
        return "unavailable","列表读取超时","未能及时读到商品卡片。可稍后重试。"
    if reason=="no_extractable_listing":
        return "unavailable","未取得候选","未取得可核实的商品候选。可稍后重试。"
    if reason in ("account_abnormal","restricted"):
        from .m2_desktop_guard import MESSAGES
        return "unavailable",("账号异常" if reason=="account_abnormal" else "平台限制访问"),MESSAGES[reason]
    if reason=="site_throttled":
        return "unavailable","平台限制访问频率","已暂停这个平台的查询，请等待站点恢复，避免重复刷新。"
    if reason=="site_page_error":
        return "unavailable","京东页面异常","京东提示当前页面异常，建议刷新或切换账户。系统不会自动刷新或切换账户。"
    if reason in {"site_challenge","sign_in_requested","project_profile_in_use","page_interrupted"}:
        return "interaction","需人工处理","请在专用浏览器完成登录或站点要求，再继续检索。"
    if reason=="platform_not_allowed":
        return "policy","渠道受限","未访问该渠道。请使用本轮允许的购物平台。"
    if reason=="unsupported_document_url":
        return "unsupported","未适配","该来源未接入规格提取。可查公开文本或补充尺寸资料。"
    if "同系列共用模型仅供" in error:
        return "unsupported","仅可试排","厂商未指明该模型对应哪个款式，不能直接替换原件。"
    if "本轮已禁止联网" in error or "可修改的项目草稿" in error:
        return "policy","权限受限","当前任务不允许此操作。请使用已有资料或查看已发布结果。"
    if "调用上限" in error:
        return "budget","次数已用完","本轮资源调用已达上限，尚未获得本次结果。"
    if status=="blocked":
        return "blocked","访问受限","未取得可用内容。请核对地址、站点要求与允许范围。"
    if status=="unavailable":
        return "unavailable","暂不可用","来源暂时没有可用回复。请检查连接或稍后重试。"
    if re.search("过期|已更新|版本变化|版本不一致",error):
        return "stale","版本待更新","输入依据或模型版本已变化，请刷新后重试。"
    if re.search("尚无|未找到|没有可复核|不存在|缺少",error):
        return "missing","缺少资料","所需的资料、草稿或已发布版本尚不可用。"
    if re.search("超时|超过.*秒|资源限制",error):
        return "limit","资源受限","执行未完成，建议缩小范围或简化几何。"
    if re.search("CAD|实体|几何|程序|零件 ID",error):
        return "geometry","几何未通过","请核对程序、零件和几何约束。未据此认定可制造。"
    return "invalid","未取得结果","请核对输入内容、工具适用范围与所需资料。"


def _summary(name, result, args):
    """Only trusted labels, bounded counts and numeric measurements go to the activity cards."""
    def summary(text, boundary, label="有结果", kind="observed", tone="ok"):
        return {"title":_LABELS.get(name,"资源操作") if isinstance(name,str) else "资源操作",
                "detail":text, "boundary":boundary, "label":label, "kind":kind, "tone":tone}

    def count(n,unit,boundary):
        return (summary(f"找到 {n} {unit}",boundary) if n else
                summary(f"未找到{unit.lstrip('条个份种项')}",boundary,"未找到","empty","wait"))

    def dims(record):
        size = record.get("size",[])
        return " × ".join(f"{v:.5g}" for v in size)+" mm" if len(size)==3 else "缺少尺寸读回"

    status = result.get("status","error" if result.get("error") else "ok")
    if result.get("deferred") is True:
        return summary("该平台之前的请求受阻，本次未访问。","请先处理原访问限制，再检索尚未查到的物料。",
                       "本次未访问","deferred","wait")
    if status!="ok":
        kind, label, text = _problem(status,result.get("reason",""),result.get("error",""))
        return summary(text,"此操作未提供可采用的工程依据。",label,kind,
                       "fail" if status=="error" else "wait")
    rows = result.get("results",[])
    if name=="discover":
        n, m = len(result["tools"]), len(result["methods"])
        return summary(f"匹配 {n} 个工具、{m} 种方法","列出能力，尚未执行。",
                       "已列出" if n+m else "未匹配","observed" if n+m else "empty","ok" if n+m else "wait")
    if name=="method":
        return summary(f"已加载{methods()[args['id']]['title']}，共 {len(result['steps'])} 步",
                       "方法产出见本轮证据，加载本身不代表检查通过。","已加载")
    if name=="knowledge":
        hits = result["knowledge"]
        stale = sum(bool(r.get("stale") or r.get("superseded")) for r in hits)
        return count(len(hits),"份技术资料",f"{stale} 份需更新。采用前核对适用型号和版本。")
    if name=="research_cache":
        if args.get("version"):
            return summary("已读回本项目指定的一次检索","仅保留当时的公开线索，采用前需复核。",
                           "需重查" if result.get("stale") else "已回看",
                           "stale" if result.get("stale") else "observed","wait" if result.get("stale") else "ok")
        stale = sum(bool(r.get("stale")) for r in rows)
        return count(len(rows),"条项目记录",f"其中 {stale} 条需要重查。候选信息未核实。")
    if name=="web_search":
        return count(len(rows),"条公开线索","尚未核对原文和技术规格。")
    if name=="web_read":
        return count(len(result.get("text","")),"个正文字符","公开文本尚未核对，图中尺寸可能没有提取。")
    if name=="market_search":
        return count(len(rows),"条商品候选","标题仅用于初筛，款式、价格和接口待核对。")
    if name=="market_read":
        options = sum(len(r.get("options",[])) for r in rows)
        return summary(f"读到 {len(rows)} 条商品信息、{options} 个可见选项","未核实所选款式、价格、库存与接口。",
                       "待核对","partial","wait")
    if name=="search":
        if result.get("opened"):
            return summary(f"找到 {len(rows)} 款，读取 {result['available']}/{result['opened']} 份资料，"
                           f"{result['with_step']} 款有 STEP 链接","模型链接仍需核对款式、读回尺寸和检查配合。",
                           "已查阅" if result["available"] else "未读到资料",
                           "observed" if result["available"] else "partial","ok" if result["available"] else "wait")
        return count(len(rows),"条厂商候选",f"仅搜索已接入目录。{len(result.get('errors',[]))} 个来源未能完成查询。")
    if name in ("read","document"):
        fields = result.get("fields",[])
        conflicts = sum(bool(f.get("conflict")) for f in fields)
        return summary(f"资料含 {len(fields)} 个规格字段，{conflicts} 个有冲突",
                       "采用前核对型号、原文和版本时效。","待核对" if conflicts or not fields else "已读取",
                       "partial" if conflicts or not fields else "observed","wait" if conflicts or not fields else "ok")
    if name=="remember":
        return summary("已保存 1 处原文位置","关联指定版本，新版资料需重新核对。","已保存")
    if name=="compare":
        rows = result["rows"]
        known = _comparison(rows)
        return summary(f"{len(rows)} 条对照中，{_check_summary(rows)}",
                       f"有 {known} 个不同版本可据当前资料判定。缺失、冲突和单位不一致均保留未知。",
                       "需补证据" if known<2 else "已对照","partial" if known<2 else "observed","wait" if known<2 else "ok")
    if name=="assets":
        hits = result["assets"]
        shared = sum(r.get("visibility")=="shared" for r in hits)
        return count(len(hits),"个模型",f"{shared} 个可跨项目查阅。尚未核对实际配合。")
    if name in ("asset","fetch_step","model_asset"):
        m = result["measurement"]
        detail = f"局部外包尺寸 {dims(m)}，{m.get('solids',0)} 个实体"
        if result.get("reference_only"):
            return summary(detail,"系列共用模型可用于试排，不能据此确认店铺款式或直接替换。",
                           "仅供参考","partial","wait")
        if result.get("geometry_assumed"):
            return summary(detail,"所引资料没有尺寸。这个简模只用于估计空间，不能作为厂商尺寸。","设计假设","partial","wait")
        if name=="model_asset":
            mismatch = result.get("unmatched_envelope_mm",[])
            if mismatch:
                detail += "。资料标注的 "+ "、".join(f"{v:g}" for v in mismatch[:4])+" mm 与三个外包尺寸均不符"
            return summary(detail,"仅本项目可用。引用原文不能证明简模与实物一致。",
                           "尺寸待核对" if mismatch else "简模待核对","partial","wait")
        return summary(detail,"几何读回仅说明模型尺寸，实物公差及安装关系待核对。")
    if name=="select":
        return summary("已将一个模型版本绑定到工作稿","仅作工程参考，未确认大陆可购。装配还需重建并检查。未修改已发布版本。","已绑定")
    if name=="measure":
        if trial:=result.get("trial"):
            first=trial["poses"][0]
            label="首个估计位置" if trial["automatic"] else "指定位置"
            count=sum(row["comparison"]["complete"] for row in trial["poses"])
            detail=f"完成 {count}/{trial['planned']} 个位置的静态试排。{label}，"+first["note"]
            boundary=("系列共用模型，款式待核对。" if trial["reference_only"] else "")+"未改动装配，实际安装仍需复核。"
            return summary(detail,boundary,"试排待核对","partial","wait")
        p = result.get("pair")
        detail = (f"净距 {p['clearance']:.5g} mm，相交体积 {p['overlap']:.5g} mm³"
                  if p else "外包尺寸 "+dims(result))
        target = "已检查草稿" if result.get("draft") else f"已发布第 {result['revision']} 版"
        return summary(target+"。"+detail,"依据当前保存的静态几何，未验证动态间隙。")
    if name=="check":
        rows = result["checks"]
        passed, failed, pending = _counts(rows)
        if failed:
            return summary(_check_summary(rows),"已发现未满足的条件，请查看检查页。","有未通过项","failed","fail")
        if pending or not passed:
            return summary(_check_summary(rows),"请核对未覆盖和待验证项。","待核对","partial","wait")
        return summary(_check_summary(rows),"只复核已声明的几何条件，不代表实物验收。","已复核")
    if name=="shape_exchange":
        if "eligible" in result:
            ok = result["eligible"]
            return summary(f"外形拟合偏差 {result['max_mm']:.4g} mm，{len(result['failures'])} 项未通过",
                           "限数字模型和抽样检查，未发布或试装。","可提案" if ok else "需调整",
                           "observed" if ok else "failed","ok" if ok else "fail")
        if "context" in result:
            return summary(f"导出 {result['reference_count']} 件装配参考和尺寸约束",
                           "可编辑外包络，回传后要重建检查。" if result["editable"] else "只读参考，保留原建模程序。")
        return summary("已核对当前版本的外形和工程约束","仅可调整声明为可编辑的外形，尚未改动交付。")
    if name=="trial":
        return summary("单个试件外包尺寸 "+dims(result),"未加入总装或发布，安装关系和实物待验。","已试算")
    return summary("未记录可展示的结果","请核对原始回执。","待核对","missing","wait")


def invoke(store,work,name,args,*,standalone=False,origin="agent"):
    """Emit one immutable receipt for each attempt, including rejected calls."""
    start = monotonic()
    ident = uuid4().hex
    trace = {"id":ident,"name":str(name)[:80],"project":store.base.name,"revision":work["revision"],
             "origin":"standalone" if standalone else ("batch" if origin=="batch" else "agent"),
             "at":datetime.now(timezone.utc).isoformat(),"status":"error"}
    try:
        spec = CATALOG[name]
        trace["permission"] = spec["permission"]
        trace["group"] = spec["group"]
        checked(spec["input"],args)
        if not tools_left(work):
            raise ValueError("已达本轮资源调用上限")
        if (work.get("readonly") and (name in ("select","model_asset","fetch_step","remember","trial"))) or (
                name=="select" and standalone):
            raise ValueError("该操作需要可修改的项目草稿")
        if work.get("offline") and spec["permission"]=="network":
            raise ValueError("本轮已禁止联网，请改查本地知识和资产")
        result = _run(store,work,name,spec,args,trace["origin"])
        if name=="market_search" and trace["origin"]=="batch":
            from .m2_sourcing import scope_result
            result=scope_result(result,work)
        if not isinstance(result,dict):
            raise ValueError("工具输出必须是对象")
        if spec["output"]!="object":
            key,kind = spec["output"].split(":")
            if not (isinstance(result.get(key),list) if kind=="list" else validate(kind,result.get(key))):
                raise ValueError("工具输出类型不匹配 "+spec["output"])
        raw = json.dumps(result,ensure_ascii=False,allow_nan=False)
        if len(raw)>2000000:
            raise ValueError("工具返回过大，请缩小范围")
        trace.update(status=result.get("status","ok"),result_sha256=digest(result))
        if name=="measure" and trace["status"]=="ok" and args.get("probe") and result.get("trial"):
            trace["probe_trial"]=True
        if name=="method":
            trace["method_id"] = args["id"]
            work["methods"][args["id"]]["receipt"] = ident
        if name in ("model_asset","fetch_step") and result.get("code"):
            trace["asset_code"] = result["code"]
            if result.get("reference_only"):
                trace["reference_only"]=True
            if name=="model_asset":
                trace["geometry_assumed"]=result["geometry_assumed"]
        if name=="search":
            # Do not let a product number leak into a marketplace request even
            # between the catalogue lookup and opening its technical document.
            trace["catalogue_models"] = [r["publisher"]+" #"+found[1] for r in result.get("results",[])
                if r.get("publisher") and (found:=re.search(r"/product/(\d+)(?:/|$)",r.get("url","")))]
            trace["catalogue_models"].extend(r["catalog_model"] for r in result.get("results",[])
                                               if r.get("catalog_model"))
            if "documents" in result:
                trace["catalogue_models"]=list(dict.fromkeys([*trace["catalogue_models"],
                    *(d["model"] for d in result["documents"] if d.get("model"))]))
                trace["documents"]=[d["version"] for d in result["documents"] if d.get("version")]
            term=result.get("query","")
            if (re.fullmatch(r"[A-Za-z]{1,10}[0-9][A-Za-z0-9.-]{1,14}",term)
                    and any(r.get("catalog_model") and term.lower() in r.get("title","").lower()
                            for r in result.get("results",[])) and term not in trace["catalogue_models"]):
                trace["catalogue_models"].append(term)
        for k in ("url","model","version","observed_at","platform","query","reason","engine","driver"):
            if name=="research_cache" and k=="query":
                continue  # A private cache query is not a public search term.
            if isinstance(result.get(k),str):
                trace[k] = result[k][:1200]
        if name in ("market_search","market_read","web_search","web_read","research_cache"):
            screen=result.get("study") or result.get("line_scope") or {}
            if (name=="market_search" and (screen.get("stage")=="screen" or result.get("line_scope")) and
                    screen.get("revision")==work["revision"] and screen.get("order") and
                    screen.get("order")== (work.get("batch") or work.get("order_id"))):
                trace["study_binding"]=screen["binding"]
            rows = result.get("results",[])
            if not rows and result.get("title") and result.get("url"):
                rows = [result]
            trace["leads"] = [{"url":row["url"],"title":row.get("title","")} for row in rows[:8] if row.get("url")]
        if name=="compare":
            trace["comparison"] = [{k:r.get(k) for k in ("version","model","checks","status","freshness","superseded")}
                                   for r in result["rows"]]
        if result.get("cached") is not None:
            trace["cached"] = result["cached"]
        if result.get("deferred") is True:
            trace.update(deferred=True,blocked_by=result.get("blocked_by"))
    except QuotaUnavailable:
        # A stopped model is a session boundary, never an ordinary failed item.
        raise
    except (ValueError,IndexError,KeyError,TypeError,RuntimeError,OSError,TimeoutError,AttributeError,OverflowError) as exc:
        result = {"error":str(exc)[:600] or "操作失败","tool":trace["name"]}
        trace["error"] = result["error"]
    trace["summary"] = _summary(name,result,args)
    if trace.get("error"):
        trace["error"] = trace["summary"]["detail"]
    trace["elapsed_s"] = round(monotonic()-start,3)
    folder = _directory(store.meta/"operations")
    # Discard rejected URLs, identifying query strings and tracking parameters.
    # A private receipt records only what actually went to a discovery provider.
    if name in ("web_search","web_read","market_search","market_read"):
        args = result.get("request",{})
    _write(folder/(ident+".json"),_encode({"trace":trace,"input":args,"result":result}))
    work.setdefault("tool_history",[]).append(trace)
    return result


def standalone(store,name,args,expected):
    state = store.read()
    if expected is not None and state["revision"]!=expected:
        raise ValueError("调用所用工程版本已过期")
    work = {"revision":state["revision"]}
    result = invoke(store,work,name,args,standalone=True)
    return {"status":work["tool_history"][-1]["status"],"tool":name,"result":result,
            "receipt":work["tool_history"][-1],"message":result.get("error","")}
