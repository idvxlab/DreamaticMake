"""Read-only BOM sourcing: stable engineering evidence and separate, dated offer observations."""
from __future__ import annotations

import base64
import csv
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from .purchase_links import reviewed_products, shopping_lines

ROOT = Path(__file__).resolve().parents[1]
RECORDS = json.loads(Path(__file__).with_name("parts-evidence.json").read_text(encoding="utf-8"))
PLATFORMS = {"Taobao": "https://s.taobao.com/search?q=", "JD": "https://search.jd.com/Search?keyword=",
             "Amazon": "https://www.amazon.com/s?k="}
SKIP_PURCHASE = {"print", "printed", "make", "owned", "reuse", "打印", "自制", "已有"}
BUY = {"buy", "purchase", "stock", "cut", "outsource", "采购", "外购", "下料"}
DAY = 86400


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False, mode="w", encoding="utf-8") as f:
        tmp = Path(f.name)
        json.dump(value, f, ensure_ascii=False, indent=2)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _cache_dir():
    home = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".cache")) / "ZhizaoHarness" / "sourcing"
    return Path(os.environ.get("ZHIZAO_SOURCING_CACHE", home))


def _cache_path(kind, key):
    digest = hashlib.sha256(key.encode()).hexdigest()
    return _cache_dir() / kind / (digest + ".json")


def _cached(kind, key, ttl, fn, *, force=False):
    path = _cache_path(kind, key)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        age = time.time() - data["ts"]
        if not force and 0 <= age < min(ttl, 600 if not data["successful"] else ttl):
            return data["value"], True
    except (OSError, ValueError, KeyError, TypeError):
        pass
    value = fn()
    ok = value["status"] in {"fields_observed", "results_observed", "model_page_observed"}
    _write_json(path, {"ts": time.time(), "successful": ok, "value": value})
    return value, False


class _Page(HTMLParser):
    """Read public page text and Bing result headings. Ignore scripts and hidden templates."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text, self.results = [], []
        self.suppressed = 0
        self.heading, self.anchor = None, None
        self.href = ""

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template", "noscript"):
            self.suppressed += 1
        if self.suppressed:
            return
        if tag == "h2":
            self.heading = []
        if tag == "a" and self.heading is not None:
            self.anchor = []
            self.href = dict(attrs).get("href") or ""

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template", "noscript"):
            self.suppressed = max(0, self.suppressed - 1)
        if tag == "a" and self.anchor is not None:
            title = " ".join(" ".join(self.anchor).split()).strip()
            if title:
                self.results.append((title[:200], self.href))
            self.anchor = None
        if tag == "h2":
            self.heading = self.anchor = None

    def handle_data(self, data):
        if self.suppressed:
            return
        self.text.append(data)
        if self.anchor is not None:
            self.anchor.append(data)


def _get_page(url):
    """All callers provide a known search endpoint or a locally reviewed manufacturer URL."""
    try:
        req = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; ZhizaoHarness/0.1)"})
        with urlopen(req, timeout=7) as response:
            if urlsplit(response.geturl()).scheme != "https":
                return None, "redirect_outside_https"
            raw = response.read(3_000_001)
            if len(raw) > 3_000_000:
                return None, "page_too_large"
            if "html" not in response.headers.get_content_type():
                return None, "unexpected_content_type"
            encoding = response.headers.get_content_charset() or "utf-8"
            host = urlsplit(response.geturl()).hostname
            page = _Page()
            page.feed(raw.decode(encoding, errors="replace"))
            page.close()
            page.final_host = host
            page.content_hash = hashlib.sha256(raw).hexdigest()
            return page, "ok"
    except HTTPError as e:
        return None, f"http_{e.code}"
    except (OSError, URLError, ValueError, LookupError):
        return None, "network_unavailable"


def _manufacturer(record):
    page, state = _get_page(record["url"])
    out = {"url": record["url"], "observed_at": _now(), "status": state}
    if page is None:
        return out
    domain = urlsplit(record["url"]).hostname.removeprefix("www.")
    if page.final_host not in (domain, "www." + domain):
        return dict(out, status="redirect_outside_manufacturer")
    content = " ".join(" ".join(page.text).split())
    validations = [bool(re.search(p, content, re.I)) for p in record["probes"]]
    out.update(status="fields_observed" if all(validations) else "review_fields",
               matched_fields=sum(validations), field_checks=len(validations), response_sha256=page.content_hash)
    return out


def _public_link(href):
    u = urlsplit(urljoin("https://cn.bing.com/", href))
    if u.hostname and u.hostname.endswith(".bing.com") and u.path.startswith("/ck/"):
        encoded = parse_qs(u.query).get("u", [""])[0]
        if encoded.startswith("a1"):
            try:
                u = urlsplit(base64.urlsafe_b64decode(encoded[2:] + "===").decode())
            except (ValueError, UnicodeError):
                return None
    if u.scheme != "https" or not u.hostname or u.username or u.password or u.hostname in {"cn.bing.com", "www.bing.com"}:
        return None
    return urlunsplit((u.scheme, u.netloc, u.path, u.query, ""))


def discover(query, *, force=False):
    """Search the public web on demand. Search hits are leads, never supplier evidence."""
    query = " ".join(query.split())[:210]
    url = "https://cn.bing.com/search?q=" + quote(query)
    def fetch():
        page, state = _get_page(url)
        hits, seen = [], set()
        if page:
            for title, href in page.results:
                link = _public_link(href)
                if link and link not in seen:
                    hits.append({"title": title, "url": link})
                    seen.add(link)
                if len(hits) == 5:
                    break
            state = "results_observed" if hits else "no_extractable_result"
        return {"query": query, "url": url, "observed_at": _now(), "results": hits, "status": state}
    return _cached("discover-v1", query, DAY, fetch, force=force)


def _record(name, model):
    target = model or name
    for rec in RECORDS:
        if (any(re.search(pattern, target, re.I) for pattern in rec["matches"])
                and not any(re.search(p, target, re.I) for p in rec.get("exclude", []))):
            return rec
    return None


def _number(value, field):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{field} 必须是非负有限数值")
    return value


def canonical_offer(raw):
    """Store canonical product identifiers only; referral, account and tracking parameters are discarded."""
    if isinstance(raw,str):
        raw = {"url":raw}
    if not isinstance(raw,dict):
        return {"status":"unsupported_product_url"}
    try:
        u = urlsplit(raw.get("url",""))
        if u.scheme != "https" or u.username or u.password or u.port not in (None,443):
            return {"status":"unsupported_product_url"}
    except (TypeError,ValueError):
        return {"status":"unsupported_product_url"}
    variant = " ".join(str(raw.get("variant") or "").split())[:110]
    host = u.hostname
    jd = re.fullmatch(r"/([0-9]{1,20})[.]html",u.path)
    asin = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})(?:/|$)",u.path)
    if host=="item.jd.com" and jd:
        return {"platform":"JD","url":"https://item.jd.com/"+jd[1]+".html","sku":jd[1],"variant":variant}
    if host=="item.jd.com" and re.fullmatch(r"/product/[a-zA-Z0-9_-]{22}[.]html",u.path):
        # JD publishes indexed product permalinks whose opaque token is not the selected numeric SKU.
        return {"platform":"JD","url":"https://item.jd.com"+u.path,"sku":"","variant":variant}
    if host in ("item.taobao.com","detail.tmall.com") and u.path=="/item.htm":
        q = parse_qs(u.query)
        ident = q.get("id",[""])[0]
        sku = q.get("skuId",[""])[0]
        if re.fullmatch(r"[0-9]{1,24}",ident) and (not sku or re.fullmatch(r"[0-9]{1,24}",sku)):
            return {"platform":"Taobao","url":f"https://{host}/item.htm?id={ident}"+("&skuId="+sku if sku else ""),
                    "sku":sku,"variant":variant}
    if host=="www.amazon.com" and asin:
        return {"platform":"Amazon","url":"https://www.amazon.com/dp/"+asin[1],"sku":asin[1],"variant":variant}
    return {"status":"unsupported_product_url"}


def _row(raw, index):
    if not isinstance(raw, dict):
        raise ValueError("物料行必须是对象")
    name = str(raw.get("name") or raw.get("label") or raw.get("part") or "").strip()
    if not name:
        raise ValueError("物料行缺少名称")
    qty = _number(raw.get("qty", raw.get("quantity")), f"{name} 数量")
    model = str(raw.get("model") or "").strip()
    spec = raw.get("spec") or raw.get("specification") or ""
    spec = json.dumps(spec, ensure_ascii=False) if isinstance(spec, (list, dict)) else str(spec)
    action = str(raw.get("action") or "buy").lower().strip()
    owned = _number(raw.get("owned_qty", 0), f"{name} 已有数量")
    needed = max(0, qty-owned) if action in BUY else 0 if action in SKIP_PURCHASE else None
    rec = _record(name, model)
    # A full assembly instruction is a poor marketplace query. Keep size tokens
    # when a generic name alone would discard the actual dimensions.
    dimensions = re.findall(r"\bM\d+(?:\s*[×x*]\s*\d+)?\b|\d+(?:\.\d+)?\s*(?:mm|V|A)\b", spec, re.I)
    query = str(raw.get("search_query") or (rec["model"] if rec else model or
                " ".join([name, *dict.fromkeys(d for d in dimensions[:4] if d not in name)])))[:210]
    offers = raw.get("offers", [])
    if raw.get("offer_url"):
        offers = [*offers, {"url":raw["offer_url"],"variant":raw.get("variant","")}]
    return {"id": raw.get("id") or f"part-{index}", "name": name, "model": model, "spec": spec,
            "unit": raw.get("unit") or "件", "qty": qty, "action": action, "owned_qty": owned,
            "to_buy": needed, "query": query, "source_id": rec["id"] if rec else None,
            "source_hint": raw.get("source") or None, "evidence_level": "reviewed_manufacturer" if rec else "design_requirement",
            "selection_note": rec["variant_check"] if rec else ("确认商品所选规格和包装数量" if needed else ""),
            "requested_offers":[canonical_offer(o) for o in offers],
            "offer_checks":[], "offer_observations": [], "price": None, "stock": None}


def _market_cache(row):
    path = _cache_path("market-v2", row["query"])
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if 0 <= time.time() - cached["ts"] < cached["ttl"]:
            return cached["value"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _markets(rows, *, force=False):
    """Single browser startup per batch; short-lived unavailable results are cached separately."""
    results, misses = {}, []
    for row in rows:
        cached = None if force else _market_cache(row)
        if cached is not None:
            results[row["query"]] = cached
            continue
        misses.append(row)
    if not misses:
        return results, 0
    observations = _run_probe(misses)
    for row in misses:
        values = [dict(v, observed_at=_now()) for v in observations if v["query"]==row["query"]]
        if not values:
            values=[{"platform":p,"status":"probe_unavailable","candidates":[],"observed_at":_now()} for p in PLATFORMS]
        results[row["query"]] = values
        ok = all(v["status"]=="results_observed" for v in values)
        _write_json(_cache_path("market-v2",row["query"]),{"ts":time.time(),"ttl":14400 if ok else 600,"value":values})
    return results, len(misses)


def _run_probe(misses):
    node = shutil.which("node")
    try:
        if not node:
            raise OSError("node unavailable")
        run = subprocess.run([node,str(ROOT/"tools"/"market-check.cjs")],
            input=json.dumps(misses, ensure_ascii=False), capture_output=True, encoding="utf-8", timeout=85, check=True)
        observations = json.loads(run.stdout)
        if not isinstance(observations,list):
            raise ValueError("bad probe response")
    except (OSError, subprocess.SubprocessError, ValueError):
        observations = []
    return observations


def _specified_offers(items, by_id, live, old_items, *, force=False):
    misses, targets, count = {}, {}, 0
    for item in items:
        rec = by_id.get(item["source_id"]) or {}
        old = old_items.get(item["id"], {})
        same_part = all(old.get(k) == item[k] for k in ("query", "model", "spec", "source_id"))
        prior_checks = {(v.get("url"), v.get("variant")): v for v in old.get("offer_checks", [])
                        if same_part and v.get("observed_at")}
        for offer in item["requested_offers"]:
            if "url" not in offer:
                item["offer_checks"].append(offer)
                continue
            prior = prior_checks.get((offer["url"], offer["variant"]))
            if prior:
                item["offer_checks"].append(prior)
                continue
            terms = rec.get("listing_terms") or [item["model"] or item["name"]]
            guards = {k: rec.get(k, []) for k in ("other_variants", "mixed_selection_groups")}
            key = json.dumps([offer,terms,bool(rec or item["model"]),guards],sort_keys=True,ensure_ascii=False)
            targets.setdefault(key,[]).append(item)
            if len(targets[key])>1:
                continue
            path = _cache_path("direct-v1",key)
            try:
                cached = json.loads(path.read_text(encoding="utf-8"))
                if not force and 0 <= time.time()-cached["ts"] < cached["ttl"]:
                    targets[key][0]["offer_checks"].append(cached["value"])
                    continue
            except (OSError, ValueError, KeyError, TypeError):
                pass
            if not live:
                item["offer_checks"].append(dict(offer,status="submitted_link_unverified"))
                continue
            misses[key]={"query":item["query"],"direct":offer,"listing_terms":terms,
                         "modelSpecified":bool(rec or item["model"]), **guards}
    reqs = list(misses.items())
    for i in range(0,len(reqs),3):
        batch = reqs[i:i+3]
        observed = _run_probe([r for k,r in batch])
        count += len(batch)
        for key,row in batch:
            offer=row["direct"]
            result=next((v for v in observed if v.get("requestedUrl")==offer["url"]
                         and v.get("variant","")==offer["variant"] and v.get("query")==row["query"]),{})
            entry=dict(offer,status="probe_unavailable",observed_at=_now(),selectedSkuVerified=False)
            entry.update({k:result[k] for k in ("title","status","selectedSkuVerified","modelMention") if k in result})
            targets[key][0]["offer_checks"].append(entry)
            ttl=14400 if entry["status"]=="sku_and_model_observed" else 600
            _write_json(_cache_path("direct-v1",key),dict(ts=time.time(),ttl=ttl,value=entry))
    for key,rows in targets.items():
        if len(rows)>1:
            offer=json.loads(key)[0]
            entry=next(x for x in rows[0]["offer_checks"] if x.get("url")==offer["url"] and x.get("variant")==offer["variant"])
            for row in rows[1:]:
                row["offer_checks"].append(entry)
    return count


def _csv_cell(value):
    text = str(value if value is not None else "")
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def package_estimate(item, offer):
    """Quote a single, countable pack on a directly observed listing. Recalculate after inventory edits."""
    statuses = {"model_observed_variant_unconfirmed", "model_observed_sku_unconfirmed",
                "option_label_observed_sku_unconfirmed", "sku_and_model_observed"}
    need, unit = item.get("to_buy"), item.get("unit")
    if type(need) not in (int, float) or not math.isfinite(need) or need <= 0 or int(need) != need or not unit:
        return None
    page = canonical_offer(offer)
    if ("url" not in page or page["url"] != offer.get("url") or not offer.get("observed_at")
            or offer.get("status") not in statuses or offer.get("modelMention") is not True):
        return None
    title = offer.get("title") or ""
    if not title or len(title) >= 160:  # The read-only probe truncates long document titles.
        return None
    text = unicodedata.normalize("NFKC", title)
    if re.search(r"多(?:规格|型号|种|色|款)|可选|任选|自选|随机|混装|组合|套装|套件|拼装|各装|赠|买一送|起售|另有", text):
        return None
    pieces, packs = "只支个件枚颗粒片根条张套对双台", "袋包盒箱瓶板"
    number = r"[1-9][0-9]{0,6}"
    expressions = [rf"(?<![0-9.])({number})\s*([{pieces}])\s*/\s*([{packs}])",
                   rf"每\s*([{packs}])\s*(?:装|含)?\s*({number})\s*([{pieces}])"]
    matches = [(m, n) for n, pattern in enumerate(expressions) for m in re.finditer(pattern, text)]
    if len(matches) != 1:
        return None
    m, form = matches[0]
    count, piece, pack = m.groups() if form == 0 else (m[2], m[3], m[1])
    remainder = text[:m.start()] + " " + text[m.end():]
    if (re.search(r"[0-9]\s*[-–—×x*]\s*$", text[:m.start()], re.I)
            or re.search(rf"[、/|~～+]|(?:至|或)|[0-9]\s*[{pieces}{packs}]", remainder)
            or re.search(r"M\d+(?:\.\d+)?\s*[-–—]\s*M?\d+", remainder, re.I)
            or re.search(r"\d+\s*[,，]\s*\d+", text[:m.start()] + count)
            or re.search(rf"^\s*(?:[×x*]\s*[0-9]|起|起订)", text[m.end():], re.I)):
        return None
    # Distinct dimension or model choices can share the same package declaration.
    for pattern in (r"(?<![A-Za-z])M\d+(?:[.x×*-]\d+)*", r"\d+(?:\.\d+)?\s*(?:mm|毫米|[vV]|[aA])",
                    r"[黑白红蓝黄绿灰紫橙]色", r"(?:[A-Z]|标准|升级|加厚|加强|基础|普通|豪华)[款型]"):
        if len({v.lower() for v in re.findall(pattern, remainder, re.I | re.ASCII)}) > 1:
            return None
    single = {"件", "个", "只", "支", "枚", "颗", "粒"}
    if unit != piece and not {unit, piece} <= single:
        return None
    count, need = int(count), int(need)
    for requested in re.finditer(rf"({number})\s*([{pieces}])\s*/\s*([{packs}])",
                                 unicodedata.normalize("NFKC", page["variant"])):
        if int(requested[1]) != count or requested[3] != pack or not (
                requested[2] == piece or {requested[2], piece} <= single):
            return None
    packages = (need + count - 1) // count
    spare = packages * count - need
    note = f"若所选规格为 {count} {piece}/{pack}，尚缺 {need} {unit}，需 {packages} {pack}，余 {spare} {unit}。"
    return {"url": page["url"], "platform": page["platform"], "variant": page["variant"],
            "observed_at": offer["observed_at"], "source_title": title, "source_text": m[0],
            "selected_sku_verified": bool(offer.get("selectedSkuVerified")), "units_per_pack": count,
            "piece_unit": piece, "pack_unit": pack, "shortage": need, "bom_unit": unit,
            "packs_needed": packages, "surplus_units": spare, "note": note}


def source_bom(bom, out: Path, *, live=False, live_query_limit=2, previous=None, force_refresh=False) -> dict:
    """Resolve every row against the evidence library. Online probes are bounded, independent, cached."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    items = [_row(raw, i+1) for i,raw in enumerate(bom)]
    for item in items:
        item["purchase_products"] = reviewed_products(item)
    source_ids = {i["source_id"] for i in items if i["source_id"]}
    used_records = [r for r in RECORDS if r["id"] in source_ids]
    sources = [{k:v for k,v in rec.items() if k not in {"matches","exclude","probes","discovery_keyword","listing_terms","other_variants","mixed_selection_groups"}} for rec in used_records]
    by_id = {r["id"]:r for r in used_records}
    purchase = [i for i in items if i["to_buy"]]
    if force_refresh and not live:
        raise ValueError("刷新供应商资料时必须选择 live")
    previous = {} if force_refresh else previous or {}
    old_items = {r["id"]:r for r in previous.get("items",[]) if r.get("id")}
    old_sources = {s["id"]:s for s in previous.get("sources",[])}
    carried = set()
    history=previous.get("metrics",{}).get("has_live_history") or previous.get("metrics",{}).get("live")
    for item in purchase:
        old=old_items.get(item["id"],{})
        if history and old.get("to_buy") and all(
            old.get(k)==item[k] for k in ("query","model","spec","source_id","unit")
        ):
            if "web_discovery" in old:
                item["web_discovery"]=old["web_discovery"]
            item["offer_observations"]=old.get("offer_observations",[])
            item["observations_carried_from_previous"]=True
            known_page = any(c.get("status") == "product_page_model_observed"
                             for obs in item["offer_observations"] for c in obs["candidates"])
            if item["purchase_products"] or known_page or not live:
                carried.add(item["id"])
    # Spend the live-query allowance on missing shopping links first.
    candidates = sorted((r for r in purchase if r["id"] not in carried and
                        (live_query_limit is not None or force_refresh or not r["purchase_products"])),
                        key=lambda r: (bool(r["purchase_products"]), not bool(r["model"]), not bool(r["source_id"])))
    distinct = {}
    for row in candidates:
        distinct.setdefault(row["query"], row)
    if live_query_limit is not None and (type(live_query_limit) is not int or live_query_limit < 0):
        raise ValueError("live_query_limit must be a nonnegative integer or None")
    shortlist = list(distinct.values())[:live_query_limit]
    metrics = {"bom_rows": len(items), "purchase_rows":len(purchase), "reviewed_sources":len(sources),
               "live":bool(live), "live_shortlist_queries":[], "new_official_fetches":0, "new_search_fetches":0,
               "new_market_queries":0, "cached_queries":0, "carried_rows":len(carried),
               "has_live_history":bool(live or history), "model_calls":0}
    for source in sources:
        old=old_sources.get(source["id"],{})
        if old.get("url")==source["url"] and old.get("facts")==source["facts"] and old.get("live_check"):
            source["live_check"]=old["live_check"]
            source["live_check_carried_from_previous"]=True
    if not live:
        for query,row in distinct.items():
            observed = _market_cache(row)
            if observed is not None:
                metrics["cached_queries"] += 1
                for item in purchase:
                    if item["query"] == query:
                        item["offer_observations"] = observed
    else:
        metrics["live_shortlist_queries"]=[r["query"] for r in shortlist]
        with ThreadPoolExecutor(max_workers=6) as pool:
            official=[]
            for rec,source in zip(used_records,sources):
                if source.get("live_check_carried_from_previous"):
                    continue
                task=pool.submit(_cached,"manufacturer-v1",rec["url"]+json.dumps(rec["probes"]),30*DAY,
                                 lambda r=rec:_manufacturer(r),force=force_refresh)
                official.append((source,task))
            discovery, market_inputs = {}, []
            for row in shortlist:
                rec = by_id.get(row["source_id"],{})
                keyword = row["query"]+" datasheet"
                if rec:
                    host = urlsplit(rec["url"]).hostname.removeprefix("www.")
                    keyword = f'"{rec["discovery_keyword"]}" site:{host}'
                discovery[row["query"]] = pool.submit(discover,keyword,force=force_refresh)
                market_inputs.append({"query":row["query"],"model":row["model"],
                    "listing_terms":rec.get("listing_terms") or [row["model"] or row["query"]],
                    "other_variants":rec.get("other_variants",[])})
            # ≤3 rows per browser session caps open tabs and isolates failures by batch.
            def probe_markets():
                result, count = {}, 0
                for start in range(0,len(market_inputs),3):
                    batch, fresh = _markets(market_inputs[start:start+3],force=force_refresh)
                    result.update(batch)
                    count += fresh
                return result,count
            market = pool.submit(probe_markets)
            for src,task in official:
                observed,hit=task.result()
                src["live_check"]=observed
                metrics["new_official_fetches"]+=int(not hit)
                metrics["cached_queries"]+=int(hit)
            market_results, fresh_market=market.result()
            metrics["new_market_queries"]=fresh_market
            metrics["cached_queries"]+=len(shortlist)-fresh_market
            for query,task in discovery.items():
                observation,hit=task.result()
                metrics["new_search_fetches"]+=int(not hit)
                metrics["cached_queries"]+=int(hit)
                for item in items:
                    if item["query"]==query and item["to_buy"]:
                        item["web_discovery"]=observation
                        item["offer_observations"]=market_results[query]
    metrics["new_direct_checks"] = _specified_offers(items,by_id,live,old_items,force=force_refresh)
    attention=[]
    for item in items:
        if item["to_buy"] and not item["purchase_products"]:
            observed = [v for v in item["offer_checks"] if v.get("selectedSkuVerified")]
            observed += [v for v in item["offer_checks"] if v.get("modelMention") and v.get("status") in
                         {"model_observed_variant_unconfirmed","model_observed_sku_unconfirmed",
                          "option_label_observed_sku_unconfirmed"}]
            observed += [dict(c, platform=o["platform"], observed_at=o.get("observed_at"))
                         for o in item["offer_observations"] for c in o["candidates"]
                         if c.get("status") == "product_page_model_observed"]
            for candidate in observed:
                product = canonical_offer(candidate)
                if not product.get("url"):
                    continue
                item["purchase_products"] = [{"name": candidate.get("title") or item["name"],
                    "url": product["url"], "seller": product["platform"], "required": item["to_buy"],
                    "per_unit": 1, "reviewed_on": (candidate.get("observed_at") or "")[:10],
                    "note": candidate.get("variant") or "按当前采购行核对所选商品规格与包装。",
                    **({} if candidate.get("selectedSkuVerified") else {"condition": "先核对所选规格"})}]
                break
        if item["to_buy"] and not item["purchase_products"]:
            attention.append({"part": item["id"], "issue": "尚未取得匹配的可订购商品详情页。"})
        estimates = [result for offer in item["offer_checks"] if (result := package_estimate(item, offer))]
        if estimates:
            item["package_estimates"] = estimates
            item["variant_note"] = item["selection_note"]
            item["selection_note"] = " ".join([item["variant_note"], *(p["note"] for p in estimates)]).strip()
        for offer in item["offer_checks"]:
            if not offer.get("selectedSkuVerified"):
                attention.append({"part":item["id"],"issue":"指定商品尚未取得具体 SKU 与所需型号一致的页面证据。","status":offer["status"]})
        if item["to_buy"] is None:
            attention.append({"part":item["id"],"issue":"核对采购或制造方式","action":item["action"]})
        if any(c["status"]=="variant_selection_needed" for o in item["offer_observations"] for c in o["candidates"]):
            attention.append({"part":item["id"],"issue":item["selection_note"]})
    for s in sources:
        if s.get("live_check",{}).get("status")=="review_fields":
            attention.append({"source":s["id"],"issue":"厂家页面本次未匹配全部已记录的规格，使用前应回到指定栏目复核。"})
    lines = shopping_lines(items)
    report={"items":items,"sources":sources,"metrics":metrics,"attention":attention,"shopping_lines":lines,
            "artifacts":["购买明细.csv","采购清单.csv","procurement.json"]}
    _write_json(out/"procurement.json",report)
    with (out/"采购清单.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(["名称","型号","规格","单位","需求","已有","需购","来源类型","厂家依据","选项待核对","具体商品与购买链接","指定商品复核结果","按欠料量估算包装"])
        by_id={s["id"]:s["url"] for s in sources}
        for item in items:
            writer.writerow([_csv_cell(v) for v in (item["name"],item["model"],item["spec"],item["unit"],
                item["qty"],item["owned_qty"],item["to_buy"],item["action"],by_id.get(item["source_id"],""),
                item.get("variant_note", item["selection_note"]),
                "\n".join(p["name"]+" "+p["url"] for p in item["purchase_products"]),
                " | ".join(" ".join(str(v.get(k) or "") for k in ("url", "variant", "status", "observed_at")).strip()
                           for v in item["offer_checks"]),
                " | ".join(p["note"] + " " + p["url"] for p in item.get("package_estimates", [])))])
    with (out/"购买明细.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["商品","商家","实需数量","单位","每包数量","建议购买包数","直接购买链接","用于","购买前核对","详情核对日期","平台商品编号","网页核对依据"])
        for line in lines:
            writer.writerow([_csv_cell(v) for v in (line["name"],line["seller"],line["required"],
                line.get("unit","件"),line.get("pack",""),line.get("packs_needed",""),line["url"],
                "、".join(line["parts"]),line["note"],line["reviewed_on"],line.get("jd_sku",""),line.get("evidence",""))])
        for item in purchase:
            if not item["purchase_products"]:
                writer.writerow([_csv_cell(item["name"]),"",item["to_buy"],_csv_cell(item["unit"]),"","","","",
                                 "缺少已核对的具体商品页","","",""])
    return report


if __name__ == "__main__":
    import argparse
    parser=argparse.ArgumentParser(description="从 BOM 更新采购清单。在线查询默认选取两种优先零件。")
    parser.add_argument("bom",type=Path,help="JSON 物料行列表，或包含 bom 键的工程清单")
    parser.add_argument("out",type=Path)
    parser.add_argument("--live",action="store_true")
    parser.add_argument("--all",action="store_true",help="在线模式下依次检查所有待购项")
    parser.add_argument("--refresh",action="store_true",help="与 --live 合用，重访页面，忽略已有缓存")
    parser.add_argument("--offer",action="append",nargs=2,metavar=("PART_ID","URL"),default=[])
    parser.add_argument("--variant",action="append",nargs=2,metavar=("PART_ID","OPTION"),default=[])
    args=parser.parse_args()
    data=json.loads(args.bom.read_text(encoding="utf-8-sig"))
    rows=data["bom"] if isinstance(data,dict) else data
    variants=dict(args.variant)
    for part,url in args.offer:
        matching=[r for r in rows if r.get("id")==part]
        if len(matching)!=1:
            parser.error(f"物料 ID 未能唯一匹配：{part}")
        matching[0].setdefault("offers",[]).append({"url":url,"variant":variants.get(part,"")})
    result=source_bom(rows,args.out,
                      live=args.live,live_query_limit=None if args.all else 2,force_refresh=args.refresh)
    print(json.dumps(result["metrics"],ensure_ascii=False))
