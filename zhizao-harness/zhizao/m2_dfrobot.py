"""DFRobot's own product specifications. Never derive a rating from a name or a related product."""
from html import unescape
from html.parser import HTMLParser
import json
import re

from .m2_sources import clean
from .m2_sources_fields import _quantities, _rating


_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_INLINE = set("span strong b em i u sub sup small br".split())
_HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\s*;|\s*$)", re.I)
_OUTSIDE = re.compile(r"recommend|related|compare|advert|promotion|review|shipping|packing|packaging|carousel", re.I)
_SKIP = re.compile(r"\b(?:pack(?:age|aging|ing)?|shipping|parcel|boxed|carton|box|gross|freight|"
                   r"recommended|optional|sold separately|accessories|accessory|other products?|"
                   r"list price|retail price|discount|promotion|delivery|see also)\b", re.I)
_ID = re.compile(r"(?:(?:product|manufacturer) )?(?:sku|model|mpn|part number|variants?|versions?|models?)", re.I)


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("ambiguous_metadata")
        out[key] = value
    return out


class _Page(HTMLParser):
    """Read one visible buy panel and one dedicated specifications block, independently of JSON-LD."""
    def __init__(self):
        super().__init__()
        self.stack = []
        self.products, self.canonical, self.titles, self.skus, self.headings, self.lines = [], [], [], [], [], []
        self.blocks = self.panels = self.lists = 0
        self.buffer = []
        self.after_list = False

    def handle_starttag(self, tag, attrs):
        keys = dict(attrs)
        classes = (keys.get("class") or "").split()
        parent = self.stack[-1][1] if self.stack else ""
        scope = parent
        if (parent == "skip" or tag in ("nav", "aside", "footer", "noscript", "template", "style", "svg")
                or "hidden" in keys or keys.get("aria-hidden") == "true" or _HIDDEN.search(keys.get("style") or "")
                or _OUTSIDE.search(" ".join(classes))):
            scope = "skip"
        elif tag == "script":
            scope = "ld" if keys.get("type") == "application/ld+json" else "skip"
        elif tag == "link" and keys.get("rel") == "canonical":
            self.canonical.append(keys.get("href"))
        elif parent in ("title", "sku", "heading", "item"):
            if tag not in _INLINE:
                raise ValueError("ambiguous_specification_row")
            if tag == "br":
                self.buffer.append(" ")
        elif parent == "spec":
            if tag == "h4":
                if self.lines or self.headings:
                    raise ValueError("ambiguous_variant")
                scope = "heading"
            elif tag == "li":
                if self.after_list or not self.headings:
                    raise ValueError("ambiguous_variant")
                scope = "item"
            elif tag in ("ol", "ul"):
                if self.lines:
                    raise ValueError("ambiguous_variant")
                self.lists += 1
            elif tag not in _INLINE and tag not in ("div", "p"):
                raise ValueError("ambiguous_variant")
        elif "product-choose" in classes:
            self.panels += 1
            scope = "panel"
        elif parent == "panel" and tag == "h1" and "product-name" in classes:
            scope = "title"
        elif parent == "panel" and "product-sku" in classes:
            scope = "sku"
        elif "product-introduction-content" in classes:
            scope = "description"
        elif (parent == "description" and tag == "div" and {"content","Specification"} <= set(classes)
              and keys.get("id") in ("Specification","-Specification")):
            self.blocks += 1
            scope = "spec"
        if parent in ("spec","item","heading","title","sku") and scope in ("ld","skip"):
            raise ValueError("ambiguous_specification_row")
        if tag not in _VOID:
            if len(self.stack) >= 160:
                raise ValueError("source_too_complex")
            self.stack.append((tag,scope))

    def handle_data(self, text):
        scope = self.stack[-1][1] if self.stack else ""
        if scope in ("ld","title","sku","heading","item"):
            self.buffer.append(text)
        elif scope == "spec" and text.strip():
            # Prose following a list is never evidence. An intervening title
            # could change which model the following list describes.
            if not self.lines:
                raise ValueError("ambiguous_variant")
            self.after_list = True

    def handle_endtag(self, tag):
        if tag in _VOID:
            return
        i = next((i for i in range(len(self.stack)-1,-1,-1) if self.stack[i][0] == tag),None)
        if i is None:
            return  # Some publisher pages have an extra </p> before the first list item.
        if any(kind in ("title","sku","heading","item","ld","spec") for _,kind in self.stack[i+1:]):
            raise ValueError("malformed_specifications")
        scope = self.stack[i][1]
        del self.stack[i:]
        if self.stack and self.stack[-1][1] == scope:
            return
        if scope not in ("ld","title","sku","heading","item"):
            return
        value = "".join(self.buffer)
        self.buffer.clear()
        if scope == "ld":
            try:
                obj = json.loads(value,object_pairs_hook=_unique)
            except (ValueError,RecursionError):
                raise ValueError("invalid_product_metadata") from None
            if isinstance(obj,dict) and obj.get("@type") == "Product":
                self.products.append(obj)
        else:
            target = {"title":self.titles,"sku":self.skus,"heading":self.headings,"item":self.lines}[scope]
            target.append(clean(value))

    def identity(self,url):
        if (self.canonical != [url] or len(self.products) != 1 or self.panels != 1
                or len(self.titles) != 1 or len(self.skus) != 1):
            raise ValueError("ambiguous_product_identity")
        product = self.products[0]
        brand = product.get("brand")
        if (not isinstance(brand,dict) or brand.get("name") != "DFRobot"
                or any(key in product for key in ("hasVariant","isVariantOf","variesBy"))
                or ("manufacturer" in product and (not isinstance(product["manufacturer"],dict)
                    or product["manufacturer"].get("name") != "DFRobot"))):
            raise ValueError("manufacturer_unconfirmed")
        title,sku,offer = self.titles[0],product.get("sku"),product.get("offers")
        if (not isinstance(offer,dict) or offer.get("@type") != "Offer" or offer.get("url") != url
                or product.get("url",url) != url or not isinstance(sku,str)
                or not re.fullmatch(r"[A-Z]{2,8}[0-9]{3,8}(?:[-_][A-Z0-9]{1,8})?",sku)
                or not re.fullmatch(r"SKU\s*:\s*"+re.escape(sku),self.skus[0])
                or not 1 <= len(title) <= 180 or not isinstance(product.get("name"),str)
                or clean(unescape(product["name"])) != title):
            raise ValueError("ambiguous_variant")
        if (self.blocks != 1 or self.headings != ["Specification"] or self.lists > 1
                or not 1 <= len(self.lines) <= 48 or any(k in ("spec","item","ld","panel") for _,k in self.stack)):
            raise ValueError("specifications_missing_or_ambiguous")
        return sku,title


def parse(url,html):
    """Return the unversioned technical snapshot. Only research.read can version or cache it."""
    if not isinstance(url,str) or not re.fullmatch(r"https://www\.dfrobot\.com/product-[1-9][0-9]{0,6}\.html",url):
        raise ValueError("unapproved_url")
    if not isinstance(html,str) or not 1 <= len(html) <= 3_000_000 or "\ufffd" in html:
        raise ValueError("invalid_source")
    page = _Page()
    page.feed(html)
    page.close()
    sku,title = page.identity(url)
    line_sku = re.compile(r"\b"+re.match("[A-Z]+",sku)[0]+r"\d{3,8}(?:[-_][A-Z0-9]{1,8})?\b",re.I)
    fields,snippets,ratings,seen,conflicts = [],[],[],{},set()
    for i,line in enumerate(page.lines,1):
        if not 1 <= len(line) <= 560 or not line.isprintable():
            raise ValueError("ambiguous_specification_row")
        if _SKIP.search(line):
            continue
        pair = re.fullmatch(r"([^:：]{1,70})\s*[:：]\s*(.+)",line)
        if not pair:
            raise ValueError("ambiguous_specification_row")
        label,value = (s.strip() for s in pair.groups())
        key = label.casefold()
        if ((_ID.fullmatch(label) and value != sku) or (key in ("brand","manufacturer") and value != "DFRobot")
                or any(code.upper()!=sku for code in line_sku.findall(line))
                or re.search(r"\b(?:comparison|variants?|alternatives?|other models?|vs\.?)\b",line,re.I)):
            raise ValueError("ambiguous_variant")
        if key in seen:
            if value == seen[key]:
                continue
            conflicts.add(key)
        seen[key] = value
        source = dict(locator=f"specifications line {i}",excerpt=line)
        if rating := _rating(label+": "+value):
            ratings.append({**rating,**source})
        # An asterisk is a dimension separator only on an explicitly named
        # size. No source unit means no conversion, even on the adjacent SKU.
        if re.search(r"\b(?:dimensions?|size)\b",key):
            value = value.replace("*","×")
        quantity = _quantities(value) if re.fullmatch(r"[A-Za-z][A-Za-z0-9 +/().#°_-]{0,65}",label) else None
        if quantity:
            values,unit,original = quantity
            fields.append(dict(label=label,values=values,unit=unit,source_unit=original,**source))
        else:
            snippets.append(source)
    if not fields and not snippets:
        raise ValueError("no_usable_text")
    for field in fields:
        if field["label"].casefold() in conflicts:
            field["conflict"] = True
    if conflicts:
        ratings = []  # No interval or categorical claim on an ambiguous table.
    return dict(url=url,publisher="DFRobot",manufacturer="DFRobot",title=title,model=sku,variant=title,
                scope="manufacturer_specification",fields=fields,ratings=ratings,snippets=snippets,
                links=[],conflicts=sorted(conflicts),limited=False)
