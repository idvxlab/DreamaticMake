"""Anonymous product discovery and public technical documents, with per-site paths.

No browser profile, arbitrary search endpoint, account, catalog result, or
model-supplied URL parameter is forwarded to a publisher. Only the short
public discovery phrase goes into a search request.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from html import unescape
from html.parser import HTMLParser
from http.client import HTTPException
import re
import time
from urllib.error import HTTPError
from urllib.parse import quote_plus, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener, getproxies

from .datasheets import ARDUINO, INDEX
from . import m2_panasonic, m2_raspberrypi


_SLOW_RETRY=ContextVar("publisher_slow_retry",default=False)


@contextmanager
def slow_retry():
    """A single second attempt with a longer read timeout, scoped to this lookup."""
    token=_SLOW_RETRY.set(True)
    try:
        yield
    finally:
        _SLOW_RETRY.reset(token)


_ADA = "https://www.adafruit.com"
_POL = "https://www.pololu.com"
_GO = "https://www.gobilda.com"
_WAVE = "https://www.waveshare.com"
_PRUSA = "https://help.prusa3d.com"
SITES = {
    "www.dfrobot.com.cn": ("DFRobot", r"(?-i:/goods-[1-9][0-9]{0,6}\.html)"),
    "www.raspberrypi.com": (m2_raspberrypi.SITE, r"(?-i:/documentation/microcontrollers/pico-series\.html)"),
    "industrial.panasonic.com": ("Panasonic", r"(?-i:" + m2_panasonic.PATH + m2_panasonic.MODEL + ")"),
    "www.dfrobot.com": ("DFRobot", r"/product-[1-9][0-9]{0,6}\.html"),
    "www.adafruit.com": ("Adafruit", r"/product/\d{1,7}"),
    "cdn-shop.adafruit.com": ("Adafruit", r"/(?:datasheets|product-files)/[\w./+-]+\.(?:pdf|step|stp)"),
    "www.pololu.com": ("Pololu", r"/(?:product/\d{1,7}(?:/specs|/resources)?|file/[A-Za-z0-9]+/[\w.+-]+\.(?:pdf|step|stp))"),
    "www.gobilda.com": ("goBILDA", r"/(?:[a-z0-9]+(?:-[a-z0-9]+){2,}/|content/(?:step_files/[\w.-]+\.zip|spec_sheets/[\w.-]+\.pdf))"),
    "www.waveshare.com": ("Waveshare", r"/[a-z0-9._-]+\.htm"),
    "help.prusa3d.com": ("Prusa Research", r"/article/[a-z0-9_-]+_\d+"),
    "raw.githubusercontent.com": ("Arduino", r"/arduino/docs-content/(?:main|[0-9a-f]{40})/content/hardware/[\w-]+/boards/[\w-]+/tech-specs\.yml"),
    "revrobotics.com": ("REV Robotics", r"/content/cad/[\w.-]+\.(?:step|stp)"),
    "www.revrobotics.com": ("REV Robotics", r"/content/cad/[\w.-]+\.(?:step|stp)"),
}
ASSET = (".step", ".stp", ".zip")
INDICES = {m2_raspberrypi.SITE:m2_raspberrypi.INDEX,"Arduino": INDEX, "Waveshare": _WAVE + "/sitemap.xml",
           "Prusa Research": _PRUSA + "/filament-material-guide"}
SEARCH = {"Panasonic": m2_panasonic.PREFIX, "Adafruit": _ADA + "/search?q=", "Pololu": _POL + "/search?query=",
          "goBILDA": _GO + "/search.php?search_query=", "DFRobot":"https://www.dfrobot.com/search-"}


def publisher(url):
    """Allow only a canonical public resource URL, also for links from a page."""
    if m2_raspberrypi.variant(url) or m2_raspberrypi.is_family_asset(url):
        return m2_raspberrypi.SITE
    if not isinstance(url, str) or len(url) > 380 or not re.fullmatch(r"https://[a-z0-9.-]+/[a-zA-Z0-9._/+-]+", url):
        return None
    u = urlsplit(url)
    if ".." in u.path or "//" in u.path or u.netloc not in SITES:
        return None
    site, pattern = SITES[u.netloc]
    if re.fullmatch(pattern, u.path, re.I | re.ASCII):
        return site
    return None


def shared_model(url):
    """Archives published for a family, with no version-specific applicability."""
    return m2_raspberrypi.is_family_asset(url)


def phrase(query):
    q = " ".join(query.split()) if isinstance(query, str) else ""
    if (not re.fullmatch(r"[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9 .+()/#\u4e00-\u9fff-]{0,69}", q)
            or re.search(r"\d{10}|[a-zA-Z0-9]{28}|[/\\]{2}|(?:api[ -]?key|secret|password|bearer|token|cookie|密码|账号)", q, re.I)):
        raise ValueError("请只提供简短的公开品类词或型号，不带个人信息、链接或凭据")
    return q


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("redirect_blocked")


def _anonymous(handler):
    proxy = getproxies().get("https", "")
    if "@" in proxy:
        raise ValueError("authenticated_proxy_not_supported")
    return build_opener(ProxyHandler({"https": proxy} if proxy else {}), handler)


def raspberrypi_location(source, family):
    """Inspect a single official PIP pointer. Never follow a redirect here."""
    if not m2_raspberrypi.is_pointer(source):
        raise ValueError("unapproved_url")
    class LocationOnly(HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None
    request = Request(source,headers={"User-Agent":"Mozilla/5.0 (compatible; ZhizaoHarness/2.0)",
                                      "Accept-Encoding":"identity"})
    try:
        with _anonymous(LocationOnly()).open(request,timeout=8):
            raise ValueError("expected_publisher_pointer")
    except HTTPError as exc:
        with exc:
            values=exc.headers.get_all("Location",[])
            if (exc.code in (301,302,307,308) and len(values)==1 and
                    m2_raspberrypi.linked_archive(source,values[0],family)):
                return values[0]
        raise ValueError("unapproved_publisher_pointer") from None
    except (OSError,HTTPException):
        raise ValueError("network_unavailable") from None


def fetch(url, max_bytes=3_000_000):
    """The fixed discovery endpoints are internal. Never follow off-resource redirects."""
    from . import m2_dfrobot_cn as cn
    internal = url in INDICES.values() or any(
        url.startswith(prefix) and re.fullmatch(r"[a-zA-Z0-9%+_.-]{1,630}", url[len(prefix):])
        for site,prefix in SEARCH.items() if site not in ("DFRobot", "Panasonic"))
    if url.startswith(SEARCH["DFRobot"]):
        from .m2_dfrobot_search import is_search_url
        internal=is_search_url(url)
    if not (internal or publisher(url) or cn.allowed(url)):
        raise ValueError("unapproved_url")
    # Keep the host's configured network route, without URL-embedded credentials.
    opener = _anonymous(_NoRedirect())
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; ZhizaoHarness/2.0)",
                                    "Accept-Encoding": "identity"})
    if url.startswith(m2_panasonic.PREFIX):
        request.add_header("Accept", "text/html,application/xhtml+xml")
        request.add_header("Accept-Language", "en-US,en;q=0.9")
    started = time.monotonic()
    retry=_SLOW_RETRY.get()
    for attempt in range(1 if retry else 2):
        try:
            with opener.open(request, timeout=18 if retry else 8) as response:
                if response.geturl() != url or response.status != 200:
                    raise ValueError("unexpected_response")
                size = response.headers.get("Content-Length")
                if size and int(size) > max_bytes:
                    raise ValueError("source_too_large")
                data = bytearray()
                while len(data) <= max_bytes:
                    if time.monotonic() - started > (25 if retry else 15):
                        raise ValueError("source_timeout")
                    chunk = response.read1(min(131072, max_bytes + 1 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                if len(data) > max_bytes:
                    raise ValueError("source_too_large")
                if not data or size and int(size) != len(data):
                    raise OSError("incomplete_response")
                return bytes(data)
        except HTTPError as exc:
            exc.close()
            raise ValueError(f"http_{exc.code}") from None
        except (OSError, HTTPException):
            if retry or attempt or time.monotonic() - started > 5:
                raise ValueError("network_unavailable") from None
    raise ValueError("network_unavailable")


def clean(value):
    return " ".join(value.split())


class Links(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.links = []
        self.attrs = None
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.attrs, self.words = dict(attrs), []

    def handle_data(self, text):
        if self.attrs is not None:
            self.words.append(text)

    def handle_endtag(self, tag):
        if tag == "a" and self.attrs is not None:
            href = self.attrs.get("href") or ""
            self.links.append((href, clean("".join(self.words)), self.attrs))
            self.attrs = None


def resources(text, url):
    seen = set()
    for href, title, attrs in Links(text).links:
        if not href.lower().endswith((*ASSET, ".pdf")):
            continue
        target = urljoin(url, href)
        if publisher(target) and target not in seen:
            seen.add(target)
            kind = "pdf" if target.lower().endswith(".pdf") else "step"
            yield {"url": target, "kind": kind, "title": clean(attrs.get("title") or title)[:110] or kind}


def _index_rows(site, text):
    if site == "Arduino":
        for slug, title, sku in re.findall(r"^([a-z0-9-]+):\s*\n +Name:\s*([^\n]+)\n +SKU: *([A-Z0-9]+)\s*$", text, re.M):
            family = slug.split("-")[0]
            yield f"{ARDUINO}/hardware/{family}/boards/{slug}/tech-specs.yml", f"{title} {sku}"
    elif site == "Prusa Research":
        for href in re.findall(r"""(?:href=["']|https://help\.prusa3d\.com)(/article/[\w-]+_\d+)""", text):
            yield _PRUSA + href, href.split("/")[-1].rsplit("_", 1)[0].replace("-", " ")
    else:
        for url in re.findall(r"<loc>([^<>]+)</loc>", text):
            title = url.rstrip("/").split("/")[-1].removesuffix(".htm").replace("-", " ")
            yield url, title


def _products(site, text):
    for href, title, attrs in Links(text).links:
        if site == "goBILDA" and href.startswith(_GO + "/") and re.match(r"\d", attrs.get("data-sku") or ""):
            yield href.split("?", 1)[0], (attrs.get("title") or title) + " " + attrs["data-sku"]
            continue
        if not re.fullmatch(r"/product/\d+", href):
            continue
        if site == "Adafruit" and attrs.get("data-name"):
            yield _ADA + href, attrs["data-name"]
        elif site == "Pololu" and title.startswith("Pololu item "):
            yield _POL + href + "/specs", title


def words(text):
    return re.findall(r"[a-z]+|\d+(?:\.\d+)?|[\u4e00-\u9fff]+", text.lower())


def rank(query, title):
    terms = set(words(query))
    present = set(words(title))
    if not terms or not present:
        return 0
    hits = {w for w in terms if w in present or w + "s" in present or
            w.endswith("s") and w[:-1] in present}
    if not hits or all(w.isdigit() for w in hits) and any(not w.isdigit() for w in terms):
        return 0
    return 100 * len(hits) / len(terms) + (12 if query.lower() in title.lower() else 0) - min(len(present), 30) / 2


def controller_category(query):
    """A category, not a lexical requirement that every product name repeat it."""
    return bool(re.fullmatch(r"(?:(?:microcontroller|mcu)(?: development)?(?: boards?)?|(?:development|dev) boards?|"
                             r"单片机(?:\s*开发板)?|微控制器(?:\s*开发板)?|开发板)",query.strip(),re.I))


def _board_leads(rows):
    """Find root boards and variants in multi-product Arduino index families.

    The public index also contains shields, sets and carriers. Even an eligible
    name is only a lead until the corresponding SKU is read from a board sheet.
    """
    groups={}
    for url,title in rows:
        if publisher(url)!="Arduino" or re.search(
                r"\b(?:kit|bundle|pack|shield|adapter|carrier|cable|expansion|connector|module|breakout|set)\b",title,re.I):
            continue
        sku=title.rsplit(" ",1)[-1]
        if not re.fullmatch("[A-Z]{1,4}[0-9]{4,8}",sku):
            continue
        family,slug=url.split("/hardware/")[-1].split("/boards/")
        slug=slug.split("/")[0]
        groups.setdefault(family,[]).append((len(slug),dict(url=url,title=title[:160],publisher="Arduino",
                                                kind="lead",catalog_model=sku)))
    # A short root slug with several sibling configurations is a useful
    # starting point. Alternate families before expanding a second variant.
    ordered=[sorted(items,key=lambda r:r[0]) for items in groups.values() if len(items)>1]
    ordered.sort(key=lambda g:(g[0][0],-len(g)))
    return [(106-min(length,25)*.25,lead) for turn in range(3) for group in ordered
            for length,lead in group[turn:turn+1]][:12]


def discover(site, query, cached_index):
    generic=controller_category(query)
    if site==m2_raspberrypi.SITE:
        if not generic and not m2_raspberrypi.relevant(query):
            return []
        rows=cached_index(site,lambda:m2_raspberrypi.index(fetch(INDICES[site]).decode("utf-8-sig")))
        found=[]
        for url,model,chip in rows:
            if m2_raspberrypi.variant(url)!=model or not (generic or m2_raspberrypi.compatible(query,model,chip)):
                continue
            title=model+" · "+chip
            found.append((102 if generic else rank(query,title),
                          dict(url=url,title=title,publisher=site,kind="lead",catalog_model=model)))
        return sorted(found,key=lambda pair:-pair[0])
    if site=="Panasonic":
        url = m2_panasonic.lookup(query)
        if not url:
            return []
        code = url.rsplit("/", 1)[1]
        title = "Panasonic " + code
        return [(rank(query, title), dict(url=url, title=title, publisher=site, kind="lead", catalog_model=code))]
    elif site=="DFRobot":
        from .m2_dfrobot_search import search
        rows=search(query,fetch)
    elif site in INDICES:
        rows = cached_index(site, lambda: [(url, title) for url, title in
                            _index_rows(site, fetch(INDICES[site]).decode("utf-8-sig", "replace")) if publisher(url)])
        if site=="Arduino" and generic:
            return _board_leads(rows)
    else:
        text = fetch(SEARCH[site] + quote_plus(query)).decode("utf-8", "replace")
        rows = _products(site, text)
    found = {}
    for url, title in rows:
        title = clean(unescape(title))
        identity = title
        if site == "Adafruit":
            identity += " Adafruit #" + url.rsplit("/", 1)[1]
        if url not in found and publisher(url)==site and (score := rank(query, identity)) > 0:
            lead={"url":url,"title":title[:160],"publisher":site,"kind":"lead"}
            if site=="DFRobot" and (sku:=re.match(r"([A-Z]{2,8}[0-9]{3,8}(?:[-_][A-Z0-9]{1,8})?) · ",title)):
                lead["catalog_model"]=sku[1]
            found[url]=(score,lead)
    return sorted(found.values(), key=lambda pair: -pair[0])[:12]


def search_all(query, cached_index, *, only=None):
    from . import m2_dfrobot_cn as cn
    if only==cn.SITE:
        # Explicit regional lookup. Do not expand a generic search to another site.
        try:
            rows=cn.search(query,fetch)
            return [dict(url=url,title=title,publisher="DFRobot",kind="lead") for url,title in rows], []
        except (ValueError,OSError,HTTPException) as exc:
            return [],[dict(publisher=cn.SITE,reason=str(exc) if isinstance(exc,ValueError) else "unavailable")]
    sites=(*SEARCH,*INDICES)
    if only is not None:
        if only not in sites:
            raise ValueError("未知厂商目录")
        sites=(only,)
    elif not m2_panasonic.lookup(query):
        sites=tuple(site for site in sites if site!="Panasonic")
    def run(site):
        try:
            return discover(site, query, cached_index), None
        except (OSError, ValueError, HTTPException) as exc:
            return [], {"publisher": site, "reason": str(exc) if isinstance(exc, ValueError) else "unavailable"}
    ranked, errors = [], []
    if only:
        # Keep the caller's timeout policy for a single named publisher.
        batches=[run(only)]
    else:
        with ThreadPoolExecutor(max_workers=5) as pool:
            batches=list(pool.map(run, sites))
    for leads, error in batches:
        if error:
            errors.append(error)
        for index, (score, lead) in enumerate(leads):
            ranked.append((score - index * 3, lead))
    ranked.sort(key=lambda pair: -pair[0])
    return [lead for _, lead in ranked], errors
