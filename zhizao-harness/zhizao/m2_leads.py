"""Project-private discovery snapshots. Never interchangeable with checked technical fields."""
from contextlib import contextmanager
import json
import re
import time

from . import m2_browser, m2_discovery as discovery, m2_public as public
from .m1_rules import digest
from .m1_store import _directory
from .m2_research import _db, _date, _encode


TTL = {"market_search": 900, "market_read": 900, "web_search": 86400, "web_read": 86400}
# An immutable completed comparison can outlive a trading offer. This never
# authorizes navigation, cached search results, pricing, stock or quantities.
STUDY_TTL = 24 * 60 * 60


@contextmanager
def _cache(store):
    # The shared engineering library must never return project search terms,
    # signed-in marketplace observations or unverified page text to another project.
    with _db(_directory(store.meta/"research")) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS observations (
            version TEXT PRIMARY KEY, request TEXT NOT NULL, body TEXT NOT NULL, seen REAL NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS heads (
            request TEXT PRIMARY KEY, version TEXT, issued INTEGER NOT NULL, failed INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS study_heads (
            scope TEXT PRIMARY KEY, issued INTEGER NOT NULL)""")
        yield db


def _decode(row,*,proof=False):
    version, body, seen, current, failed = row
    result = json.loads(body)
    if digest(result) != version:
        raise ValueError("项目检索记录校验失败")
    age=time.time()-seen
    stale = version!=current or bool(failed) or not 0<=age<TTL[result["tool"]]
    value=dict(result,version=version,cached=True,stale=stale,observed_at=_date(seen))
    if proof:
        value.update(current_head=version==current and not failed and 0<=age<STUDY_TTL)
    return value


_OBSERVATIONS = """SELECT o.version, o.body, o.seen, h.version, h.failed
                   FROM observations o JOIN heads h ON o.request=h.request """


def _study_scope(data):
    study=data["study"]
    driver=data.get("driver") if data["tool"]=="market_search" else None
    return digest([data["tool"],data["request"],driver,study["order"],study["revision"],study["binding"]])


def lookup(store, query="", version=None,*,proof=None):
    """Replay exact content offline, or find current observations by terms."""
    if version and query:
        raise ValueError("按检索词或版本二选一")
    if len(query)>180:
        raise ValueError("本地检索词过长")
    with _cache(store) as db:
        if version:
            row = db.execute(_OBSERVATIONS+"WHERE o.version=?", (version,)).fetchone()
            if not row:
                raise ValueError("本项目没有该检索版本")
            value=_decode(row,proof=bool(proof))
            if proof and proof.get("study_ticket") and proof.get("study"):
                head=db.execute("SELECT issued FROM study_heads WHERE scope=?",(_study_scope(proof),)).fetchone()
                value["study_current"]=bool(head and head[0]==proof["study_ticket"])
            return value
        terms = set(re.findall(r"[\w.]+",query.casefold()))
        ranked = []
        for row in db.execute(_OBSERVATIONS+"WHERE o.version=h.version ORDER BY o.seen DESC"):
            result = _decode(row)
            text = " ".join(str(result.get(k,"")) for k in ("query","title","platform","url","text"))
            text += " " + " ".join(item.get("title","") for item in result.get("results",[]))
            score = sum(word in text.casefold() for word in terms)
            if terms and not score:
                continue
            entry = {k:result[k] for k in ("tool","query","platform","driver","title","url","locator","observed_at",
                                          "version","scope","stale","page") if k in result}
            if result.get("results"):
                entry.update(title=result["results"][0]["title"],url=result["results"][0]["url"],
                             count=len(result["results"]))
            ranked.append((score,entry))
        ranked.sort(key=lambda pair:(-pair[0],pair[1]["stale"]))
        return {"status":"ok" if ranked else "no_match","cached":True,"query":query,
                "scope":"project_leads_only","results":[item for _,item in ranked[:8]]}


def _normalize(name,args):
    if name=="web_search":
        engine = args.get("engine","auto").lower()
        if engine not in ("auto", *discovery.ENGINES):
            raise ValueError("engine 仅支持 auto、so、bing")
        return {"query":discovery.keywords(args["query"]),"engine":engine}
    if name=="web_read":
        return {"url":public.public_url(args["url"]),"page":args.get("page",0)}
    if name=="market_read":
        platform, url = discovery.product_url(args["url"])
        return {"platform":platform,"url":url}
    platform = args.get("platform","JD").strip().casefold()
    names = {"京东":"JD","淘宝":"Taobao","天猫":"Taobao","亚马逊":"Amazon",
             **{p.casefold():p for p in discovery.PLATFORMS}}
    if platform not in names:
        raise ValueError("platform 仅支持 JD、Taobao、Amazon")
    return {"platform":names[platform],"query":discovery.keywords(args["query"])}


def run(store,work,name,args):
    if name=="research_cache":
        return lookup(store,**args)
    if name=="market_search" and "platform" not in args and work.get("requests"):
        from .m2_purchase import scope
        channels=scope(work["requests"],work.get("prior_platforms"))
        if channels:
            args={**args,"platform":channels[0]}
    try:
        data = _normalize(name,args)
    except ValueError as exc:
        if name=="web_read":
            return {"status":"blocked","reason":str(exc),"cached":False}
        raise
    if name.startswith("market_") and work.get("requests"):
        from .m2_purchase import scope
        if data["platform"] not in scope(work["requests"],work.get("prior_platforms")):
            return {"status":"blocked","reason":"platform_not_allowed","results":[],"cached":False,
                    "notice":"本轮购买渠道受限，请使用 shopping_platforms 内的平台。"}
        if name=="market_search" and data["platform"] in ("JD","Taobao"):
            from .m2_sourcing import guard
            guard(data["query"],work)
    driver = m2_browser.mode(data["platform"]) if name=="market_search" else None
    # A prior keyword URL must not satisfy a new request for visual search.
    key = digest([name,data,driver] if driver else [name,data])
    with _cache(store) as db:
        if not args.get("refresh"):
            row = db.execute(_OBSERVATIONS+"WHERE o.request=? AND o.version=h.version", (key,)).fetchone()
            if row and not (hit := _decode(row))["stale"]:
                return hit
        if name.startswith("market_"):
            for old in work.get("tool_history",[])[work.get("tool_start",0):]:
                if old.get("platform")==data["platform"] and old.get("reason") in discovery.GATES:
                    return dict(data,status="blocked",reason=old["reason"],results=[],cached=False,
                                deferred=True,blocked_by=old.get("id"),
                                notice="该平台前一次访问受阻，本次未再次打开网页。请保留已有候选和未查项。")
        db.execute("""INSERT INTO heads(request,issued,failed) VALUES(?,1,0)
                   ON CONFLICT(request) DO UPDATE SET issued=issued+1""",(key,))
        ticket = db.execute("SELECT issued FROM heads WHERE request=?",(key,)).fetchone()[0]

    fn = {"web_search":discovery.web_search,"web_read":public.read,
          "market_search":discovery.market,"market_read":discovery.market}[name]
    value = {"tool":name,"scope":"unverified_leads","request":data,**data,**fn(**data)}
    if driver:
        value["driver"] = driver
    seen = time.time()
    version = digest(value)
    with _cache(store) as db:
        if value["status"] != "ok":
            db.execute("UPDATE heads SET failed=1 WHERE request=? AND issued=?", (key,ticket))
            return dict(value,cached=False,observed_at=_date(seen))
        # A slower reply to an earlier request cannot replace a newer observation.
        db.execute("""INSERT INTO observations VALUES(?,?,?,?)
                   ON CONFLICT(version) DO UPDATE SET seen=MAX(seen,excluded.seen)""",
                   (version,key,_encode(value),seen))
        updated = db.execute("UPDATE heads SET version=?,failed=0 WHERE request=? AND issued=?",
                             (version,key,ticket)).rowcount
    result=dict(value,version=version,cached=False,observed_at=_date(seen),stale=not updated)
    # Session-specific assessments are part of the immutable operation receipt,
    # never embedded in a reusable listing cache shared by two parts.
    study=getattr(m2_browser.current(),"study",None)
    if study and name in ("market_search","market_read"):
        result=study.attach(result)
        if result.get("study"):
            # The public listing hash can stay the same when another SKU is
            # selected. Keep its generation private and scoped to one order
            # line, so two rows may use different options of the same item.
            result["study_ticket"]=ticket
            with _cache(store) as db:
                db.execute("""INSERT INTO study_heads VALUES(?,?)
                           ON CONFLICT(scope) DO UPDATE SET issued=MAX(issued,excluded.issued)""",
                           (_study_scope(result),ticket))
    return result
