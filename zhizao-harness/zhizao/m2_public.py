"""Anonymous public document reader. Returned text is untrusted, never an interface fact."""
from concurrent.futures import Future
from hashlib import sha256
from html.parser import HTMLParser
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from importlib.util import find_spec
from ipaddress import ip_address, ip_network
import json
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys
from threading import Thread
from time import monotonic
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit
from urllib.request import getproxies


_MARKETS = re.compile(r"(?:^|\.)(?:jd\.com|jd\.hk|jd\.cn|3\.cn|jingdong\.com|jd\.com\.cn|"
                      r"taobao\.com|tmall\.com|tmall\.hk|taobao\.world|tb\.cn|amzn\.to|amzn\.com|"
                      r"a\.co|amazon\.(?:[a-z]{2,3}\.)?[a-z]{2,6})$")
_SENSITIVE = re.compile(r"(?i)(?:^|[/?&;=._-])(?:api[-_]?key|access[-_]?key|secret|auth(?:orization)?|"
                        r"(?:access[-_]?|id[-_]?|refresh[-_]?)?token|session(?:id)?|password|passwd|"
                        r"bearer|cookie|credential|signature|sig|private[-_]?key|email|phone|密码|账号)(?:$|[=:/&;._-])")
_FAKE = ip_network("198.18.0.0/15")
_LIMIT = 8 * 1024 * 1024
_CHARS = 4400


def public_url(url):
    """Syntactic filter for a public link. IP validation always happens at connection time."""
    if not isinstance(url, str) or len(url) > 1800 or re.search(r"[\x00-\x20\\\x7f]", url):
        raise ValueError("invalid_public_url")
    try:
        u = urlsplit(url)
        host = (u.hostname or "").encode("idna").decode("ascii").lower()
        port = u.port
    except (ValueError, UnicodeError):
        raise ValueError("invalid_public_url") from None
    if (u.scheme != "https" or u.username is not None or port not in (None, 443) or not host
            or len(host) > 253 or "." not in host or not re.fullmatch(r"[a-z][a-z0-9-]+", host.rsplit(".", 1)[1])
            or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x) for x in host.split("."))
            or host.endswith((".localhost", ".local", ".localdomain", ".internal", ".home.arpa", ".lan", ".onion", ".invalid"))
            or re.fullmatch(r"(?:0x[\da-f]+|\d+)(?:\.(?:0x[\da-f]+|\d+))*", host)):
        raise ValueError("invalid_public_url")
    if _MARKETS.search(host):
        raise ValueError("use_marketplace_browser")
    plain = unquote(unquote(url))
    if (_SENSITIVE.search(plain) or re.search(r"[\x00-\x1f\\\x7f@]|[A-Za-z0-9]{60,}", plain)
            or re.search(r"(?i)[?&](?:key|code|sid|pwd|jwt|ticket|user|login|password)=", plain)):
        raise ValueError("sensitive_url")
    path = quote(u.path or "/", safe="/%:,+;=-_~!$'()*&")
    query = quote(u.query, safe="/%:,+;=-_~!$'()*&?")
    clean = urlunsplit(("https", host, path, query, ""))
    if len(clean) > 1800:
        raise ValueError("invalid_public_url")
    return clean


def _left(deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def _vpn_addresses(host, proxy, deadline):
    # A VPN may replace all DNS answers with synthetic benchmark addresses.
    # Resolve the hostname over verified HTTPS, never connect to synthetic IPs.
    c = HTTPSConnection(proxy.hostname, proxy.port or 80, timeout=_left(deadline))
    try:
        c.set_tunnel("dns.google", 443)
        c.request("GET", "/resolve?type=A&name=" + host, headers={"Accept": "application/dns-json"})
        r = c.getresponse()
        if r.status != 200:
            raise ValueError("public_dns_unavailable")
        body = json.loads(r.read(65537))
        return [ip_address(a["data"]) for a in body.get("Answer", []) if a.get("type") == 1]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("public_dns_unavailable") from None
    finally:
        c.close()


def _resolve(host, proxy, deadline):
    addresses = [ip_address(row[4][0]) for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]
    if proxy and addresses and all(a in _FAKE for a in addresses):
        addresses = _vpn_addresses(host, proxy, deadline)
    if not addresses:
        raise ValueError("public_dns_unavailable")
    for a in addresses:
        if (not a.is_global or a.is_multicast or a.is_reserved
                or a.version == 6 and (a.is_site_local or a.ipv4_mapped or a.sixtofour or a.teredo)):
            raise ValueError("non_public_address")
    return str(min(addresses, key=lambda a: a.version))


def _request(u, ip, proxy, limit, deadline):
    # CONNECT and direct TCP use the checked numeric address. TLS and Host use
    # the original DNS name. No second name lookup, cookies, or credentials.
    c = HTTPConnection(proxy.hostname if proxy else ip, (proxy.port or 80) if proxy else 443,
                       timeout=_left(deadline))
    try:
        if proxy:
            c.set_tunnel(ip, 443)
        c.connect()
        c.sock.settimeout(_left(deadline))
        c.sock = ssl.create_default_context().wrap_socket(c.sock, server_hostname=u.hostname)
        c.request("GET", u.path + ("?" + u.query if u.query else ""), headers={
            "Host": u.hostname, "User-Agent": "Mozilla/5.0 (compatible; ZhizaoHarness/2.0)",
            "Accept-Encoding": "identity", "Connection": "close"})
        sock = c.sock
        sock.settimeout(_left(deadline))
        with c.getresponse() as r:
            if r.status in (301, 302, 303, 307, 308) and r.getheader("Location"):
                return r.getheader("Location"), "", b""
            if r.status != 200:
                raise ValueError(f"http_{r.status}")
            if r.getheader("Content-Encoding", "identity").lower() != "identity":
                raise ValueError("unsupported_encoding")
            size = r.getheader("Content-Length")
            if size and (not re.fullmatch(r"[0-9]{1,15}", size) or int(size) > limit):
                raise ValueError("source_too_large")
            data = bytearray()
            while len(data) <= limit:
                remaining = _left(deadline)
                if sock.fileno() != -1:
                    sock.settimeout(remaining)
                chunk = r.read1(min(65536, limit + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
            if len(data) > limit:
                raise ValueError("source_too_large")
            if not data or size and int(size) != len(data):
                raise ValueError("incomplete_response")
            return None, r.getheader("Content-Type", "").lower()[:180], bytes(data)
    finally:
        c.close()


def fetch(url, *, limit=_LIMIT, timeout=14):
    """Return final URL, content type and body. Recheck redirects at every hop."""
    url = public_url(url)
    if not 0 < limit <= _LIMIT or not 0 < timeout <= 30:
        raise ValueError("invalid_fetch_limits")
    deadline = monotonic() + timeout
    # A socket timeout alone does not cover OS DNS, or a header sent one
    # byte at a time. Do not make the caller wait beyond the overall budget.
    result = Future()

    def run():
        try:
            result.set_result(_fetch(url, limit, deadline))
        except Exception as exc:
            result.set_exception(exc)

    Thread(target=run, daemon=True).start()
    return result.result(timeout=timeout)


def _fetch(url, limit, deadline):
    proxy = urlsplit(getproxies().get("https") or "")
    if proxy.geturl() and (proxy.scheme != "http" or not proxy.hostname or proxy.username is not None):
        raise ValueError("unsupported_proxy")
    proxy = proxy if proxy.hostname else None
    seen = set()
    for _ in range(4):
        _left(deadline)
        if url in seen:
            break
        seen.add(url)
        u = urlsplit(url)
        ip = _resolve(u.hostname, proxy, deadline)
        location, mime, data = _request(u, ip, proxy, limit, deadline)
        if not location:
            return url, mime, data
        url = public_url(urljoin(url, location))
    raise ValueError("redirect_limit")


def _clean(text):
    return " ".join(text.split())


class _Reader(HTMLParser):
    """Extract text and link labels only. Never load scripts, embeds or images."""
    _SKIP = {"script", "style", "noscript", "svg", "template", "iframe", "form", "nav", "footer"}
    _VOID = {"meta", "link", "input", "img", "br", "hr", "area", "base", "source", "wbr", "col", "embed", "track"}
    _BLOCKS = {"h1", "h2", "h3", "h4", "h5", "p", "div", "li", "dt", "dd", "tr", "br", "section", "article"}

    def __init__(self, url):
        super().__init__()
        self.url, self.links, self.parts = url, {}, []
        self.hidden, self.anchor, self.title, self.in_title = [], None, "", False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.append(tag)
            return
        if (tag in self._SKIP or "hidden" in attrs or attrs.get("aria-hidden") == "true"
                or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", attrs.get("style") or "", re.I)):
            if tag not in self._VOID:
                self.hidden.append(tag)
            return
        if tag == "title":
            self.in_title = True
        if tag in self._BLOCKS:
            self.parts.append("\n")
        if tag in ("td", "th"):
            self.parts.append("  ")
        if tag == "a" and len(self.links) < 200:
            href = (attrs.get("href") or "").strip()
            if not href or href.startswith("#"):
                return
            try:
                link = public_url(urljoin(self.url, href))
            except ValueError:
                return
            if link != self.url and len(link) <= 550:
                self.anchor = (link, attrs.get("title") or "", [])

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        if tag == "title":
            self.in_title = False
        if tag in self._BLOCKS:
            self.parts.append("\n")
        if tag == "a" and self.anchor:
            url, label, parts = self.anchor
            self.links.setdefault(url, _clean("".join(parts) or label)[:130])
            self.anchor = None

    def handle_data(self, data):
        if self.hidden:
            return
        if self.in_title:
            self.title += data[:180 - len(self.title)]
            return
        self.parts.append(data)
        if self.anchor:
            self.anchor[2].append(data)

    def extract(self, body):
        self.feed(body)
        self.close()
        text = "\n".join(s for s in map(_clean, "".join(self.parts).splitlines()) if s)
        priority = re.compile(r"\.pdf\b|manual|drawing|datasheet|specification|规格|参数|数据手册|图纸", re.I)
        links = sorted(self.links.items(), key=lambda item: not priority.search(" ".join(item)))
        return _clean(self.title), text, [{"url": u, "title": t} for u, t in links[:12]]


def _decode(data, mime):
    header = mime + " " + data[:1500].decode("ascii", "ignore")
    m = re.search(r"""charset\s*=\s*['"]?([\w-]+)""", header, re.I)
    codecs = {"gb2312": "gb18030", "gbk": "gb18030", "gb18030": "gb18030",
              "big5": "big5", "windows-1252": "cp1252", "shift_jis": "shift_jis"}
    if m and m[1].lower() in codecs:
        return data.decode(codecs[m[1].lower()], "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("gb18030", "replace")


_PDF_WORKER = """
import io, json, sys
sys.path.insert(0, sys.argv[1])
from zhizao.m1_geometry import _limit_resources
_limit_resources()
from pypdf import PdfReader
doc = PdfReader(io.BytesIO(sys.stdin.buffer.read()))
n, page, size = len(doc.pages), int(sys.argv[2]), int(sys.argv[3])
text = doc.pages[page].extract_text() if page < n else ''
print(json.dumps([n, text[:size], len(text) > size]))
"""


def _pdf(data, page):
    if not data.startswith(b"%PDF-"):
        raise ValueError("invalid_pdf")
    # Prefer the current environment. On this desktop the bundled runtime
    # contains pypdf separately from the CAD environment.
    python = Path(sys.executable) if find_spec("pypdf") else (
        Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe")
    if not python.is_file():
        raise ValueError("pdf_text_reader_unavailable")
    try:
        result = subprocess.run([str(python), "-I", "-B", "-X", "utf8", "-c", _PDF_WORKER,
                                 str(Path(__file__).resolve().parents[1]), str(page), str(_CHARS)],
                                input=data, capture_output=True, check=True, timeout=8,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ValueError("pdf_text_unavailable") from None


def read(url, page=0):
    """Read one zero-based text chunk or PDF page without promoting it to evidence."""
    result = {"status": "blocked", "scope": "unverified_public_text", "title": "", "text": "", "links": []}
    if type(page) is not int or not 0 <= page <= 10000:
        return dict(result, reason="invalid_page")
    result["page"] = page
    try:
        result["url"] = public_url(url)
        final, mime, data = fetch(result["url"])
        result.update(url=final, source_sha256=sha256(data).hexdigest())
        kind = mime.partition(";")[0].strip()
        title = unquote(urlsplit(final).path.rsplit("/", 1)[-1])[:180]
        if kind == "application/pdf" or data.startswith(b"%PDF-"):
            pages, text, cut = _pdf(data, page)
            result.update(pages=pages, has_more=page + 1 < pages, truncated=cut, locator=f"PDF p.{page + 1}")
        elif kind in ("text/html", "application/xhtml+xml", "text/plain", "text/markdown", "text/csv"):
            text = _decode(data, mime)
            if kind in ("text/html", "application/xhtml+xml"):
                title, text, result["links"] = _Reader(final).extract(text)
            if re.search(r"captcha|just a moment|verify you are human|安全验证|人机验证", title, re.I):
                return dict(result, status="blocked", links=[], reason="site_challenge")
            start = page * _CHARS
            pages = (len(text) + _CHARS - 1) // _CHARS
            text = text[start:start + _CHARS]
            result.update(pages=pages, has_more=page + 1 < pages,
                          locator=f"extracted text chars {start + 1}-{start + len(text)}")
        else:
            return dict(result, reason="unsupported_content_type")
        if page >= pages or not text.strip():
            reason = "page_out_of_range" if pages and page >= pages else "no_extractable_text"
            return dict(result, status="unavailable", reason=reason)
        return dict(result, status="ok", title=title, text=text)
    except ValueError as exc:
        reason = str(exc)
        blocked = reason in ("invalid_public_url", "sensitive_url", "use_marketplace_browser",
                             "non_public_address", "redirect_limit", "unsupported_proxy")
        if not re.fullmatch(r"[a-z0-9_]{1,64}", reason):
            reason = "unreadable_document"
        return dict(result, status="blocked" if blocked else "unavailable", reason=reason)
    except TimeoutError:
        return dict(result, status="unavailable", reason="source_timeout")
    except AssertionError:  # HTMLParser rejects malformed marked sections.
        return dict(result, status="unavailable", reason="invalid_html")
    except (OSError, HTTPException):
        return dict(result, status="unavailable", reason="network_unavailable")
