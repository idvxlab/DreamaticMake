"""Unverified public leads. Keep the planner and engineering evidence store separate."""
from html import unescape
from html.parser import HTMLParser
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import unicodedata
from urllib.parse import parse_qs, quote_plus, urlsplit
from urllib.request import ProxyHandler, Request, build_opener, getproxies
from xml.etree import ElementTree

from . import m2_browser
from .m2_sources import _NoRedirect, clean

ENGINES = {"so": "https://www.so.com/s?q=", "bing": "https://www.bing.com/search?format=rss&q="}
PLATFORMS = ("JD", "Taobao", "Amazon")
GATES = {*m2_browser.PLATFORM_STOPS, "site_challenge", "sign_in_requested", "site_throttled", "site_page_error",
         "page_interrupted", "listing_timeout", "project_profile_in_use",
         "cua_unavailable", "cua_target_changed", "cua_stopped",
         "project_profile_not_configured", "project_profile_unavailable", "browser_unavailable"}


def keywords(value):
    """Only send bounded product terms, never a whole request or a URL."""
    q = clean(unicodedata.normalize("NFKC", value))
    if (not re.fullmatch(r"""[\w .+#/()\-×°±ØøΦφΩμ"':]{1,96}""", q)
            or not any(c.isalnum() for c in q)
            or re.search(r"(?i)https?:|//|\d{11}|[a-z0-9]{28}|api[ _-]?key|secret|password|bearer|token|cookie|密码|账号|身份证|手机号|收货地址", q)):
        raise ValueError("只传简短公开的品类词、型号或规格，勿含链接、联系方式、凭据和私人需求")
    return q


class _SearchHeadings(HTMLParser):
    """Organic result headings with an explicit destination. Never visit tracking links."""
    def __init__(self):
        super().__init__()
        self.rows = []
        self.heading = False
        self.url = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "h3":
            self.heading = "res-title" in (attrs.get("class") or "").split()
        if self.heading and tag == "a":
            self.url, self.title = attrs.get("data-mdurl"), []

    def handle_data(self, text):
        if self.url:
            self.title.append(text)

    def handle_endtag(self, tag):
        if tag == "a" and self.url:
            self.rows.append((self.url, "".join(self.title)))
            self.url = None
        if tag == "h3":
            self.heading, self.url = False, None


def _search_bytes(engine, query):
    # Fixed anonymous GET endpoints. Redirects, scripts and ad links are never followed.
    url = ENGINES[engine] + quote_plus(query)
    proxy = getproxies().get("https", "")
    if "@" in proxy:
        raise ValueError("authenticated_proxy_not_supported")
    opener = build_opener(ProxyHandler({"https": proxy} if proxy else {}), _NoRedirect())
    request = Request(url, headers={"User-Agent": "ZhizaoHarness/1.0 (public engineering research)",
                                    "Accept-Encoding": "identity"})
    started = time.monotonic()
    with opener.open(request, timeout=8) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("unexpected_response")
        body = bytearray()
        while block := response.read(65536):
            body.extend(block)
            if len(body) > 3200000 or time.monotonic()-started > 12:
                raise ValueError("search_response_limit")
        return bytes(body)


def _headings(engine, body):
    if engine == "so":
        parser = _SearchHeadings()
        parser.feed(body.decode("utf-8", "replace"))
        parser.close()
        return parser.rows
    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)", body, re.I) or b"\x00" in body:
        raise ValueError("unexpected_xml")
    feed = ElementTree.fromstring(body.decode("utf-8-sig"))
    return [(row.findtext("link"), row.findtext("title")) for row in feed.findall("./channel/item")]


def web_search(query, engine="auto"):
    from .m2_public import public_url
    engines = list(ENGINES) if engine == "auto" else [engine]
    if any(key not in ENGINES for key in engines):
        raise ValueError("engine 仅支持 auto、so、bing")
    attempts = []
    for provider in engines:
        try:
            rows = _headings(provider, _search_bytes(provider, query))
        except (OSError, HTTPException, ValueError, ElementTree.ParseError, AssertionError):
            attempts.append({"engine":provider,"reason":"provider_unavailable"})
            continue
        leads = {}
        for url, title in rows:
            if not url or not title:
                continue
            try:
                url = public_url(url)
            except ValueError:
                continue
            title = clean(unescape(title))[:180]
            if title and len(url) <= 800:
                leads.setdefault(url, {"title":title,"url":url,"kind":"lead"})
            if len(leads) == 8:
                break
        if leads:
            return {"status":"ok","engine":provider,"results":list(leads.values()),"attempts":attempts}
        attempts.append({"engine":provider,"reason":"no_readable_results"})
    return {"status":"unavailable","results":[],"attempts":attempts,"reason":attempts[-1]["reason"]}


def product_url(url):
    """Strip tracking and identify the exact public item path before calling the browser."""
    u = urlsplit(url)
    if u.scheme != "https" or u.netloc != u.hostname or len(url) > 1999:
        raise ValueError("仅接受平台的 HTTPS 商品详情链接")
    if u.hostname == "item.jd.com" and re.fullmatch(r"/(?:\d{1,20}|product/[A-Za-z0-9_-]{22})\.html", u.path):
        return "JD", "https://item.jd.com" + u.path
    if u.hostname in ("item.taobao.com", "detail.tmall.com") and u.path == "/item.htm":
        ids = parse_qs(u.query).get("id", [])
        if len(ids)==1 and re.fullmatch(r"[0-9]{1,20}", ids[0]):
            return "Taobao", f"https://{u.hostname}/item.htm?id={ids[0]}"
    if u.hostname == "www.amazon.com" and (m := re.search(r"/dp/([A-Z0-9]{10})(?:/|$)", u.path)):
        return "Amazon", "https://www.amazon.com/dp/" + m[1]
    raise ValueError("须传京东、淘宝/天猫或美国亚马逊商品详情链接。查商品用 market_search")


def _probe(row):
    browser = m2_browser.current()
    if row["platform"] in ("JD", "Taobao"):
        if browser is not None:
            return browser.probe(row)
        # Standalone and workbench requests use the same visible domestic driver.
        with m2_browser.session(check=lambda:None,on_gate=lambda *_:None) as browser:
            return browser.probe(row)
    node = shutil.which("node")
    if not node:
        return {"status":"browser_unavailable"}
    entry = Path(__file__).resolve().parents[1]/"tools"/"market-check.cjs"
    try:
        run = subprocess.run([node, str(entry)], input=json.dumps([row]).encode(), timeout=45,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = json.loads(run.stdout)
    except subprocess.TimeoutExpired:
        return {"status":"timeout"}
    except (OSError, subprocess.CalledProcessError, ValueError):
        return {"status":"browser_unavailable"}
    if not isinstance(out, list) or len(out)!=1 or not isinstance(out[0],dict) or out[0].get("platform")!=row["platform"]:
        return {"status":"unexpected_response"}
    return out[0]


def market(platform, query="商品详情", url=None):
    row = {"platform":platform,"query":query,"discovery":True}
    if url:
        row["url"] = url
    result = _probe(row)
    leads = {}
    if result.get("status")=="results_observed":
        for item in result.get("candidates",[]):
            try:
                site, target = product_url(item["url"])
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
            if site!=platform or (url and target!=url) or not isinstance(item.get("title"),str):
                continue
            title = clean(item["title"])[:180]
            if not title:
                continue
            lead = {"url":target,"title":title,"kind":"lead","selectedSkuVerified":False}
            if url and isinstance(item.get("options"), list):
                lead["options"] = [clean(o)[:75] for o in item["options"][:16] if isinstance(o,str)]
            leads.setdefault(target,lead)
            if len(leads)==8:
                break
    if leads:
        return {"status":"ok","results":list(leads.values())}
    reason = result.get("status") or "unexpected_response"
    if reason == "results_observed":
        reason = "no_extractable_listing"
    status = "blocked" if reason in GATES else "no_match" if reason=="no_results" else "unavailable"
    return {"status":status,"reason":reason,"results":[]}
