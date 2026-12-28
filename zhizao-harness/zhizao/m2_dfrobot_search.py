"""Public DFRobot catalog leads. A list card never establishes engineering identity."""
from html.parser import HTMLParser
import re
from urllib.parse import quote, unquote


_ORIGIN = "https://www.dfrobot.com"
PREFIX = _ORIGIN + "/search-"
_PRODUCT = re.compile(r"(?:https://www\.dfrobot\.com)?(/product-[1-9][0-9]{0,6}\.html)")
_SKU = re.compile(r"SKU:\s*([A-Za-z0-9][A-Za-z0-9_.()+-]{1,45})", re.I | re.ASCII)
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())


def search_url(query):
    from .m2_sources import phrase
    term = phrase(query).lower()
    # The publisher uses a path component, not a query string. Only the
    # canonical lowercase spelling works without following a redirect.
    if any(c in term for c in "/#") or ".." in term:
        raise ValueError("invalid_catalog_query")
    return PREFIX + quote(term, safe="") + ".html"


def is_search_url(url):
    if not isinstance(url, str) or not url.startswith(PREFIX) or not url.endswith(".html") or len(url)>680:
        return False
    try:
        return search_url(unquote(url[len(PREFIX):-5], errors="strict")) == url
    except ValueError:
        return False


class _Catalog(HTMLParser):
    """Only consume the visible SKU and named link within a single result card."""
    def __init__(self):
        super().__init__()
        self.stack = []
        self.cards = []
        self.counts = []
        self.lists = 0
        self.card = None

    def handle_starttag(self, tag, attributes):
        if tag in _VOID:
            return
        attrs = dict(attributes)
        classes = (attrs.get("class") or "").split()
        parent = self.stack[-1][1] if self.stack else ""
        role = ""
        if (parent == "skip" or tag in ("script","style","template","noscript","nav","footer","aside")
                or "hidden" in attrs or attrs.get("aria-hidden") == "true"
                or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", attrs.get("style") or "", re.I)):
            role = "skip"
        elif tag == "div" and "search-types" in classes:
            role = "types"
        elif tag == "p" and parent == "types":
            role = "count"
            self.counts.append([])
        elif tag == "div" and "search-result" in classes:
            role = "results"
        elif tag == "ul" and "product-list" in classes and parent == "results":
            role = "list"
            self.lists += 1
        elif "product-item" in classes:
            if self.card is not None:
                self.card["invalid"] = True
                role = "skip"
            elif parent == "list" and tag in ("li","div"):
                role = "card"
                self.card = {"hrefs":set()}
        elif self.card is not None and tag == "a":
            href = attrs.get("href") or ""
            match = _PRODUCT.fullmatch(href)
            if match:
                self.card["hrefs"].add(match[1])
            if "name" in classes:
                if not match or "name" in self.card or sum(k=="href" for k,_ in attributes)!=1:
                    self.card["invalid"] = True
                role = "name"
                self.card[role] = []
        elif self.card is not None and tag == "p" and "sku" in classes:
            role = "sku"
            if role in self.card:
                self.card["invalid"] = True
            self.card[role] = []
        elif parent in ("name","sku","count"):
            role = parent
        self.stack.append((tag,role))

    def handle_data(self, data):
        role = self.stack[-1][1] if self.stack else ""
        if role == "count":
            self.counts[-1].append(data)
        elif role in ("name","sku") and self.card is not None:
            self.card[role].append(data)

    def handle_endtag(self, tag):
        if tag in _VOID or not self.stack:
            return
        if self.stack[-1][0]!=tag:
            if self.card is not None:
                self.card["invalid"] = True
            return
        _,role = self.stack.pop()
        if role == "card":
            self.cards.append(self.card)
            self.card = None


def _label(parts):
    return " ".join("".join(parts).split())


def search(query, fetch):
    """Return (canonical URL, SKU + title) pairs for the shared ranking function."""
    url = search_url(query)
    term = unquote(url[len(PREFIX):-5])
    catalog = _Catalog()
    try:
        html = fetch(url).decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("invalid_catalog_encoding") from None
    catalog.feed(html)
    catalog.close()
    if (catalog.lists!=1 or len(catalog.counts)!=1 or catalog.card is not None
            or any(role in ("types","results","list") for _,role in catalog.stack)):
        raise ValueError("unrecognized_catalog")
    count = re.fullmatch(r'([0-9]{1,7}) item\(s\) found for "' + re.escape(term) + '"',
                         _label(catalog.counts[0]), re.I)
    if not count or int(count[1])<len(catalog.cards):
        raise ValueError("unexpected_catalog_result")
    if not int(count[1]):
        return []
    found = {}
    identities = {}
    for card in catalog.cards:
        sku = _SKU.fullmatch(_label(card.get("sku",[])))
        title = _label(card.get("name",[]))
        if (card.get("invalid") or len(card["hrefs"])!=1 or not sku or not title
                or len(title)>320 or not title.isprintable() or re.search(r"[<>@]|://|\bSKU\s*:", title, re.I)):
            continue
        target = _ORIGIN + next(iter(card["hrefs"]))
        key = sku[1].casefold()
        label = sku[1] + " · " + title
        if (target in found and found[target]!=label) or (key in identities and identities[key]!=target):
            raise ValueError("ambiguous_catalog_identity")
        found[target] = label
        identities[key] = target
    if not found:
        raise ValueError("unrecognized_catalog")
    # A SKU query can return accessories that mention it. Prefer only the
    # exact card in that case. Family names still use the shared lead ranker.
    if term in identities:
        target = identities[term]
        return [(target,found[target])]
    return list(found.items())
