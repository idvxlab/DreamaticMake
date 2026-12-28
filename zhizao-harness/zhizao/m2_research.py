"""Shared, public engineering evidence for M2. No project text writes to this library.

search() yields identity leads. read() reads a supported publisher's actual
document. load() pins an immutable technical snapshot, while get_latest()
checks the current local reference without silently changing the pinned one.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile
import time
from zipfile import ZipFile, BadZipFile

from . import m2_sources as sources, m2_raspberrypi
from .m1_store import _check as check_path
from .m2_sources_fields import parse

DAY = 86400
SPEC_TTL = 30 * DAY
SEARCH_TTL = DAY
MAX_STEP = 32 * 1024 * 1024


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _hash(value):
    return sha256(_encode(value).encode()).hexdigest()


def _date(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _db(root):
    path = Path(root) / "evidence.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    check_path(path.parent, directory=True)
    try:
        check_path(path)
    except FileNotFoundError:
        pass
    db = None
    try:
        db = sqlite3.connect(path, timeout=10)
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, seen REAL, data TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS docs (version TEXT PRIMARY KEY, data TEXT, seen REAL, raw TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS latest (url TEXT PRIMARY KEY, version TEXT, seen REAL, raw TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS requests (url TEXT PRIMARY KEY, issued INTEGER, applied INTEGER)")
            db.execute("CREATE TABLE IF NOT EXISTS failures (url TEXT PRIMARY KEY, reason TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS saved (version TEXT, locator TEXT, category TEXT, PRIMARY KEY(version,locator,category))")
            yield db
    except sqlite3.Error as exc:
        raise ValueError("共享证据库不可读写，原资料需核查") from exc
    finally:
        if db is not None:
            db.close()


def _cache(root, key, refresh, fetch):
    with _db(root) as db:
        row = db.execute("SELECT seen,data FROM cache WHERE key=?", (key,)).fetchone()
    if row and not refresh and time.time() - row[0] < SEARCH_TTL:
        return json.loads(row[1]), True, row[0]
    value = fetch()
    seen = time.time()
    if value and (not isinstance(value, dict) or value.get("results")):
        with _db(root) as db:
            db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, seen, _encode(value)))
    return value, False, seen


def search(root, query, refresh=False, *, limit=None, publisher=None, inspect=0):
    """Public English category words or part number. Cache keys omit raw queries."""
    query = sources.phrase(query)
    if type(inspect) is not int or not 0 <= inspect <= 10:
        raise ValueError("每次可展开 0 至 10 个厂商候选")
    if limit is None:
        limit = 16 if inspect else 8
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("候选数应为 1 至 20")
    from . import m2_dfrobot_cn as cn
    if publisher is not None and publisher not in (*sources.SEARCH,*sources.INDICES,cn.SITE):
        raise ValueError("未知厂商目录")
    knowledge = [r for r in lookup(root,query) if publisher is None or r["publisher"]==publisher
                 or publisher==cn.SITE and r["url"].startswith(cn.ORIGIN)][:4]

    def index(site, fetch):
        entries = _cache(root, "index:" + site, refresh, fetch)[0]
        if not entries:
            raise ValueError("empty_public_index")
        return entries

    def discover():
        leads, errors = sources.search_all(query, index,**({"only":publisher} if publisher else {}))
        return {"results": leads[:20], "errors": errors}

    # A newly supported catalog must be reachable even if another vendor's
    # earlier result was cached for the same designation.
    catalogs=[publisher] if publisher else sorted([*sources.SEARCH,*sources.INDICES])
    if sources.controller_category(query):
        catalogs.append("controller-index-v2")
    result, hit, seen = _cache(root, "search:" + _hash([query.casefold(),catalogs]), refresh, discover)
    report = {"status": "ok" if result["results"] else "incomplete" if result["errors"] else "no_match",
            "query": query, "observed_at": _date(seen), "cached": hit, "results": result["results"][:limit],
            "knowledge": knowledge, "errors": result["errors"]}
    if inspect and report["results"]:
        report.update(_inspect(root, report["results"], inspect, refresh))
    return report


def _inspect(root, leads, count, refresh):
    """Read actual publisher documents. Never derive a field from the search title."""
    urls = list(dict.fromkeys(lead["url"] for lead in leads))[:count]
    expected={lead["url"]:lead.get("catalog_model") for lead in leads if lead.get("publisher")=="Arduino"}
    def extract(url):
        try:
            doc = read(root, url, refresh=refresh)
        except (ValueError, OSError):
            return dict(url=url, status="unavailable")
        if doc.get("status") != "ok" or not doc.get("version"):
            return dict(url=url, status=doc.get("status","unavailable"))
        if expected.get(url) and doc.get("model")!=expected[url]:
            return dict(url=url,status="different_variant")
        data = {k:doc.get(k) for k in ("url","version","model","variant","observed_at","cached")}
        fields = [f for f in doc.get("fields",[]) if not f.get("conflict")]
        links = [t for t in doc.get("links",[]) if t.get("kind")=="step"]
        return dict(data, status="ok", fields=[{k:f.get(k) for k in ("id","label","values","unit","locator")}
                    for f in fields[:6]], total_fields=len(fields), conflicts=len(doc.get("conflicts",[])),
                    models=[dict(url=t["url"],title=t.get("title","")[:110],
                                 reference_only=(sources.shared_model(t["url"]) or
                                  t.get("scope")=="family_candidate" or t.get("variant_confirmed") is False))
                            for t in links[:2]])
    with ThreadPoolExecutor(max_workers=3) as pool:
        docs = list(pool.map(extract,urls))
    # Sort for display only. A downloadable model proves neither fit nor compatibility.
    docs.sort(key=lambda d:(bool(d.get("models")),bool(d.get("fields")),d["status"]=="ok"),reverse=True)
    return dict(documents=docs, opened=len(urls), available=sum(d["status"]=="ok" for d in docs),
                with_step=sum(bool(d.get("models")) for d in docs),
                notice="仅 documents 来源于详情，尺寸须核对测量基准，链接须导入并复查。无字段或冲突时用 document 复查原文。")


def _decode(version, row):
    if not row:
        raise ValueError("未找到指定资料版本")
    body, seen, raw = row
    doc = json.loads(body)
    if _hash(doc) != version:
        raise ValueError("资料快照校验失败")
    for field in doc["fields"]:
        field["id"] = _hash([version, field])[:16]
    return dict(doc, status="ok", version=version, observed_at=_date(seen), source_sha256=raw)


def load(root, version):
    """Read a pinned version without a network request or a lookup of today's specs."""
    if not isinstance(version, str) or not re.fullmatch("[0-9a-f]{64}", version):
        raise ValueError("资料版本需要 64 位 SHA-256")
    with _db(root) as db:
        return _decode(version, db.execute("SELECT data,seen,raw FROM docs WHERE version=?", (version,)).fetchone())


def verify_snapshot(doc, expected_version=None):
    """Check a packaged technical snapshot and every version-bound field offline.

    A refresh may observe the same technical content on a different date or in
    a page with an updated site banner. The delivery manifest covers those
    observation details, which are separate from the technical version.
    """
    if (not isinstance(doc, dict) or doc.get("status") != "ok" or
            not isinstance(doc.get("fields"), list) or not sources.publisher(doc.get("url")) or
            not re.fullmatch("[0-9a-f]{64}", str(doc.get("version"))) or
            not re.fullmatch("[0-9a-f]{64}", str(doc.get("source_sha256"))) or
            not isinstance(doc.get("observed_at"), str)):
        raise ValueError("资料快照格式不正确")
    version = doc["version"]
    if expected_version is not None and version != expected_version:
        raise ValueError("资料快照与引用版本不符")
    observation = {"status", "version", "source_sha256", "observed_at", "cached", "changes", "warnings", "previous_version"}
    body = {k: value for k, value in doc.items() if k not in observation}
    body["fields"] = []
    for field in doc["fields"]:
        if not isinstance(field, dict):
            raise ValueError("规格字段格式不正确")
        raw = {k: v for k, v in field.items() if k != "id"}
        if field.get("id") != _hash([version, raw])[:16]:
            raise ValueError("规格字段与原始版本不符")
        body["fields"].append(raw)
    if _hash(body) != version:
        raise ValueError("资料快照校验失败")
    return doc


def _head(root, url):
    with _db(root) as db:
        return db.execute("""SELECT version,seen,raw,reason FROM latest LEFT JOIN failures USING(url)
                          WHERE url=?""", (url,)).fetchone()


def get_latest(root, url):
    row = _head(root, url)
    return row[0] if row else None


def freshness(root, url):
    row = _head(root, url)
    if not row:
        return "missing"
    return "fresh" if not row[3] and 0 <= time.time() - row[1] < SPEC_TTL else "stale"


def _compact(field):
    return {k: field[k] for k in ("id", "label", "values", "unit", "conflict") if k in field}


def _changes(before, after):
    if not before:
        return []
    def groups(doc):
        result = {}
        for field in doc["fields"]:
            result.setdefault(field["label"], []).append({"values": field["values"], "unit": field["unit"]})
        for key in ("model", "variant", "scope", "manufacturer"):
            result[key] = doc[key]
        return result
    a, b = groups(before), groups(after)
    changes = [{"label": label, "before": a.get(label), "after": b.get(label)}
               for label in sorted(set(a) | set(b)) if a.get(label) != b.get(label)]
    if not changes and before["version"] != _hash(after):
        changes.append({"label": "source_context", "before": before["version"], "after": _hash(after)})
    return changes


def _download(url):
    if sources.publisher(url)==m2_raspberrypi.SITE:
        data=sources.fetch(m2_raspberrypi.INDEX)
        doc,asset=m2_raspberrypi.parse(url,data)
        if asset:
            source,family,line=asset
            try:
                target=sources.raspberrypi_location(source,family)
            except (ValueError,OSError):
                # A missing archive must not erase the manufacturer's model row.
                return data,doc,["step_link_unavailable"]
            doc["links"].append(dict(kind="step",url=target,source=source,
                locator=f"about_pico.adoc line {line}",title=family+" 系列共用 STEP，需核对排针和调试接口",
                scope="family_candidate",variant_confirmed=False))
        return data,doc,[]
    # On the same manufacturer's site, the resources tab is indexed separately
    # from the specifications. Its availability must not decide spec validity.
    if not (sources.publisher(url) == "Pololu" and url.endswith("/specs")):
        data = sources.fetch(url)
        return data, parse(url, data), []
    related = url.removesuffix("/specs") + "/resources"
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(sources.fetch, related)
        data = sources.fetch(url)
        doc = parse(url, data)
        try:
            page = parse(related, future.result())
        except (ValueError, OSError):
            return data, doc, ["resources_unavailable"]
        if page["model"] == doc["model"] and page["variant"] == doc["variant"]:
            doc["links"].extend(dict(link, source=related) for link in page["links"] if link["kind"] != "document")
    return data, doc, []


def read(root, url, refresh=False):
    if not sources.publisher(url) or url.lower().endswith(sources.ASSET):
        return {"status": "blocked", "reason": "unsupported_document_url", "cached": False,
                "fields": [], "snippets": [], "links": [], "changes": []}
    prior = _head(root, url)
    before = load(root, prior[0]) if prior else None
    if prior and not refresh and not prior[3] and 0 <= time.time() - prior[1] < SPEC_TTL:
        return dict(before, cached=True, changes=[], observed_at=_date(prior[1]), source_sha256=prior[2])
    # Wall-clock timestamps may tie or move backwards. Issue a per-URL ticket in
    # the shared database and release the write transaction before doing any I/O.
    with _db(root) as db:
        ticket, = db.execute("""INSERT INTO requests VALUES(?,1,0) ON CONFLICT(url) DO UPDATE SET
            issued=issued+1 RETURNING issued""", (url,)).fetchone()
    started = time.time()
    try:
        data, doc, warnings = _download(url)
    except (ValueError, OSError) as exc:
        # Do not return the previous snapshot's fields as today's evidence.
        reason = str(exc) if isinstance(exc, ValueError) else "source_unavailable"
        with _db(root) as db:
            if db.execute("UPDATE requests SET applied=? WHERE url=? AND applied<?", (ticket, url, ticket)).rowcount:
                db.execute("INSERT OR REPLACE INTO failures VALUES(?,?)", (url, reason))
        return {"status": "stale" if prior else "unavailable", "url": url, "cached": False,
                "reason": reason,
                "previous_version": prior[0] if prior else None, "fields": [], "snippets": [], "links": [], "changes": []}
    version = _hash(doc)
    raw = sha256(data).hexdigest()
    with _db(root) as db:
        db.execute("INSERT OR IGNORE INTO docs VALUES(?,?,?,?)", (version, _encode(doc), started, raw))
        # Never allow a slower, earlier request to roll the current pointer back.
        updated = db.execute("UPDATE requests SET applied=? WHERE url=? AND applied<?", (ticket, url, ticket)).rowcount
        if updated:
            # A previous request can commit while this download is in flight.
            prior = db.execute("""SELECT d.version,d.data,d.seen,d.raw FROM latest l
                                  JOIN docs d ON l.version=d.version WHERE l.url=?""", (url,)).fetchone()
            changes = _changes(_decode(prior[0], prior[1:]) if prior else None, doc)
            db.execute("INSERT OR REPLACE INTO latest VALUES(?,?,?,?)", (url, version, started, raw))
            db.execute("DELETE FROM failures WHERE url=?", (url,))
    result = load(root, version)
    if not updated:
        return {"status": "stale", "url": url, "cached": False, "reason": "newer_response_already_observed",
                "previous_version": version, "fields": [], "snippets": [], "links": [], "changes": []}
    return dict(result, cached=False, changes=changes, warnings=warnings, previous_version=prior[0] if prior else None,
                observed_at=_date(started), source_sha256=raw)


def _excerpt(doc, locator):
    for item in (*doc["fields"], *doc["snippets"]):
        if item["locator"] == locator:
            return item["excerpt"]
    raise ValueError("原文位置不属于指定资料，未写入知识库")


def save(root, version, locator, category="component"):
    """Save a pointer to a real source span, not a model's/user's free text."""
    if category not in ("component", "material", "process", "standard", "method", "interface"):
        raise ValueError("不支持的知识类别")
    doc = load(root, version)
    excerpt = _excerpt(doc, locator)
    with _db(root) as db:
        db.execute("INSERT OR IGNORE INTO saved VALUES(?,?,?)", (version, locator, category))
    return {"status": "ok", "version": version, "category": category, "locator": locator,
            "excerpt": excerpt, "url": doc["url"], "scope": doc["scope"]}


def lookup(root, query):
    """Offline summaries. Never apply a saved span to a newer document."""
    if not isinstance(query, str) or len(query) > 180:
        raise ValueError("知识检索词过长")
    rows = []
    with _db(root) as db:
        docs = db.execute("""SELECT d.version,d.data,d.seen,d.raw,l.seen,f.reason FROM docs d
            LEFT JOIN latest l ON d.version=l.version LEFT JOIN failures f ON l.url=f.url WHERE l.version IS NOT NULL
            OR EXISTS(SELECT 1 FROM saved s WHERE s.version=d.version) ORDER BY d.seen DESC""")
        for version, data, seen, raw, last, reason in docs:
            doc = _decode(version, (data, seen, raw))
            if (doc.get("publisher")==m2_raspberrypi.SITE and m2_raspberrypi.relevant(query)
                    and (not doc["model"] or not m2_raspberrypi.compatible(query,doc["model"],doc.get("chipset")))):
                continue
            saved = [{"category": category, "locator": loc, "excerpt": _excerpt(doc, loc)}
                     for loc, category in db.execute("SELECT locator,category FROM saved WHERE version=?", (version,))]
            title = " ".join([doc["publisher"], doc["model"], doc["title"]])
            if doc.get("publisher")==m2_raspberrypi.SITE:
                title+=" "+doc.get("chipset","")
            score = sources.rank(query, title) if query else 1
            if not score:
                score = sources.rank(query, _encode(saved) + " " + " ".join(f["label"] for f in doc["fields"])) / 2
            if not score:
                continue
            summary = {k: doc[k] for k in ("version", "url", "model", "publisher", "title", "scope")}
            rows.append((score, dict(summary, fields=[_compact(f) for f in doc["fields"][:12]], saved=saved[:4],
                                     observed_at=_date(last or seen), superseded=last is None,
                                     stale=last is None or bool(reason) or not 0 <= time.time() - last < SPEC_TTL)))
    rows.sort(key=lambda pair: (pair[1]["superseded"], -pair[0]))
    return [row for _, row in rows[:8]]


def _check(doc, criterion):
    if not isinstance(criterion, dict):
        raise ValueError("比较条件须指定字段、单位、索引、运算符和阈值")
    label, unit, op, value = (criterion.get(k) for k in ("label", "unit", "op", "value"))
    index = criterion.get("index", 0)
    if (not isinstance(label, str) or not label or not isinstance(unit, str) or type(index) is not int
            or index < 0 or op not in ("min", "max", "eq") or type(value) not in (float, int) or not math.isfinite(value)):
        raise ValueError("比较条件格式不正确")
    matches = [f for f in doc["fields"] if f["label"].casefold() == label.casefold()]
    result = {"label": label, "unit": unit, "op": op, "value": value, "index": index, "status": "unknown"}
    if len(matches) != 1 or matches[0].get("conflict"):
        return dict(result, reason="missing_or_conflicting_field")
    field = matches[0]
    if field["unit"] != unit or index >= len(field["values"]):
        return dict(result, reason="unit_or_axis_mismatch")
    actual = field["values"][index]
    ok = {"min": actual >= value, "max": actual <= value, "eq": actual == value}[op]
    return dict(result, id=field["id"], actual=actual, status="pass" if ok else "fail")


def compare(root, versions, criteria=()):
    if (not isinstance(versions, (list, tuple)) or not 1 <= len(versions) <= 12 or
            not isinstance(criteria, (list, tuple)) or len(criteria) > 32):
        raise ValueError("一次对照 1–12 个资料版本，至多 32 项判据")
    rows = []
    for version in versions:
        doc = load(root, version)
        checks = [_check(doc, criterion) for criterion in criteria]
        states = {check["status"] for check in checks}
        status = "fail" if "fail" in states else "pass" if states == {"pass"} else "unknown"
        rows.append({"version": version, "model": doc["model"], "status": status,
                     "superseded": version != get_latest(root, doc["url"]), "checks": checks,
                     "freshness": freshness(root, doc["url"]),
                     "fields": [_compact(field) for field in doc["fields"]]})
    return {"status": "ok", "rows": rows}


def download_step(root, url):
    """Bounded content-addressed STEP download. No extraction paths or external references."""
    if not sources.publisher(url) or not url.lower().endswith(sources.ASSET):
        raise ValueError("只允许厂商公开的 STEP 或单模型压缩包")
    data = sources.fetch(url, MAX_STEP)
    if url.lower().endswith(".zip"):
        try:
            with ZipFile(BytesIO(data)) as archive:
                files = archive.infolist()
                if m2_raspberrypi.is_family_asset(url):
                    files = [m2_raspberrypi.step_member(archive,files)]
                if (len(files) != 1 or not re.fullmatch(r"[\w.-]+\.(?:stp|step)", files[0].filename, re.I)
                        or not 0 < files[0].file_size <= MAX_STEP or files[0].flag_bits & 1):
                    raise ValueError("需为单个 STEP 的未加密压缩包")
                with archive.open(files[0]) as stream:
                    data = stream.read(MAX_STEP + 1)
        except (BadZipFile, OSError, RuntimeError, NotImplementedError) as exc:
            raise ValueError("无法安全读取 STEP 压缩包") from exc
    if (len(data) > MAX_STEP or not data.lstrip().startswith(b"ISO-10303-21;")
            or not data.rstrip().endswith(b"END-ISO-10303-21;") or b"\0" in data
            or re.search(rb"\b(?:REFERENCE\s*;|EXTERNAL_SOURCE\s*\()", data, re.I)):
        raise ValueError("缺少独立 STEP 文件边界或存在外部引用")
    path = Path(root) / "downloads" / (sha256(data).hexdigest() + ".step")
    path.parent.mkdir(exist_ok=True, parents=True)
    check_path(path.parent.parent, directory=True)
    check_path(path.parent, directory=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
        tmp.write(data)
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return path
