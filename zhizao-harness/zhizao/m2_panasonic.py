"""Panasonic Industry radial electrolytics. A part number is a lookup key only."""
from html.parser import HTMLParser
import re


PATH = "/ww/products/pt/aluminum-cap-lead/models/"
PREFIX = "https://industrial.panasonic.com" + PATH
# Only exact, compact catalog designations. Do not derive a part number from
# a voltage, a capacitance or a series name, or strip a packaging suffix.
MODEL = r"E[CE][A-Z]{1,4}[0-9][A-Z][A-Z]{0,3}[0-9][0-9R][0-9][A-Z0-9]{0,3}"


def model_url(code):
    if isinstance(code, str) and re.fullmatch(MODEL, code, re.ASCII | re.I):
        return PREFIX + code.upper()
    return None


def lookup(query):
    """Local routing only. Existence and identity must be verified by read()."""
    code = re.sub(r"^(?:Panasonic|松下) +", "", query, flags=re.ASCII | re.I)
    return model_url(code)


_PRODUCT = "Aluminum Electrolytic Capacitors (Radial Lead Type)"
_UNITS = {"Rated voltage": "V", "Capacitance": "μF", "Body diameter": "mm", "Body length": "mm"}
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\s*;|\s*$)", re.I)


class _Model(HTMLParser):
    """Bind one product form and its own two-column characteristics table."""
    def __init__(self):
        super().__init__()
        self.stack = []
        self.canonical, self.titles, self.actions, self.numbers, self.rows = [], [], [], [], []
        self.tables = 0

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        parent = self.stack[-1][1] if self.stack else ""
        scope = parent
        hidden = ("hidden" in attr or attr.get("aria-hidden") == "true" or
                  _HIDDEN.search(attr.get("style") or ""))
        if parent == "skip" or hidden or tag in ("script", "style", "template", "noscript", "aside", "nav", "footer"):
            if parent in ("title", "number", "row", "td", "th"):
                raise ValueError("ambiguous_specification_row")
            scope = "skip"
        elif tag == "link" and attr.get("rel") == "canonical":
            self.canonical.append(attr.get("href"))
        elif tag == "h1":
            scope = "title"
            self.text = []
        elif tag == "form" and attr.get("id") == "model-detail-form":
            self.actions.append(attr.get("action"))
            scope = "model"
        elif parent == "model" and tag == "h2" and attr.get("data-drupal-selector") == "edit-product-number":
            self.text = []
            scope = "number"
        elif parent == "model" and tag == "div" and attr.get("id") == "edit-characteristic-values-table--content":
            scope = "spec"
        elif tag == "table" and parent in ("spec", "table", "row", "td", "th"):
            # This spelling is the publisher's actual table ID.
            if parent != "spec" or attr.get("id") != "preformance-characteristics-data":
                raise ValueError("ambiguous_specifications")
            self.tables += 1
            scope = "table"
        elif parent == "table" and tag == "tr":
            self.row = []
            scope = "row"
        elif parent == "row" and tag in ("td", "th"):
            if any(attr.get(key, "1") != "1" for key in ("colspan", "rowspan")):
                raise ValueError("ambiguous_specification_row")
            self.text = []
            scope = tag
        elif parent in ("row", "td", "th") and tag not in ("span", "strong", "b", "sub", "sup", "br"):
            raise ValueError("ambiguous_specification_row")
        if tag not in _VOID:
            if len(self.stack) >= 160:
                raise ValueError("source_too_complex")
            self.stack.append((tag, scope))

    def handle_data(self, text):
        if self.stack and self.stack[-1][1] in ("number", "title", "th", "td"):
            self.text.append(text)

    def handle_endtag(self, tag):
        if tag in _VOID:
            return
        i = next((i for i in range(len(self.stack)-1, -1, -1) if self.stack[i][0] == tag), None)
        if i is None:
            return
        if any(scope in ("td", "th", "row", "table", "number", "title") for _, scope in self.stack[i+1:]):
            raise ValueError("malformed_specifications")
        scope = self.stack[i][1]
        del self.stack[i:]
        if self.stack and self.stack[-1][1] == scope:
            return
        if scope == "row":
            self.rows.append(self.row)
        if scope in ("title", "number", "td", "th"):
            text = " ".join(" ".join(self.text).split())
            if scope == "title":
                self.titles.append(text)
            elif scope == "number":
                self.numbers.append(text)
            else:
                self.row.append((scope, text))


def parse(url, html):
    """Unversioned evidence only. research.read owns hashing, caching and refresh."""
    code = url.rsplit("/", 1)[-1] if isinstance(url, str) else ""
    if not code or model_url(code) != url:
        raise ValueError("unapproved_url")
    if not isinstance(html, str) or not 1 <= len(html) <= 3_000_000 or "\ufffd" in html:
        raise ValueError("invalid_source")
    page = _Model()
    page.feed(html)
    page.close()
    title = code + " : " + _PRODUCT
    if (page.canonical not in ([url], [url.lower()]) or page.titles != [title] or
            page.actions != [PATH + code] or page.numbers != ["Parts no " + code]):
        raise ValueError("ambiguous_product_identity")
    if (page.tables != 1 or not 2 <= len(page.rows) <= 128 or
            page.rows[0] != [("th", "Item"), ("th", "Performance characteristics")] or
            any(scope in ("model", "spec", "table", "row", "td", "th") for _, scope in page.stack)):
        raise ValueError("specifications_missing_or_ambiguous")
    fields, seen = [], set()
    for n, row in enumerate(page.rows[1:], 1):
        if len(row) != 2 or any(tag != "td" for tag, _ in row):
            raise ValueError("ambiguous_specification_row")
        label, value = row[0][1], row[1][1]
        if label == "Body shape":
            if value != "Radial lead type" or label in seen:
                raise ValueError("ambiguous_variant")
            seen.add(label)
            continue
        if re.match(r"(?:part(?:s)? no|sku|model|variant|manufacturer|brand)\b", label, re.I):
            raise ValueError("ambiguous_variant")
        for name, unit in _UNITS.items():
            if not label.casefold().startswith(name.casefold()):
                continue
            match = re.fullmatch(re.escape(name) + r" \((V|mm|[µμ]F)\)", label)
            if (not match or match[1].replace("µ", "μ") != unit or name in seen or
                    not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,8})?", value) or float(value) <= 0):
                raise ValueError("ambiguous_specification_row")
            seen.add(name)
            fields.append(dict(label=name, values=[float(value)], unit=unit, source_unit=match[1],
                               locator=f"specifications row {n}", excerpt=label + " | " + value))
    if seen != {"Body shape", *_UNITS}:
        raise ValueError("specifications_missing_or_ambiguous")
    return dict(url=url, publisher="Panasonic", manufacturer="Panasonic", title=title, model=code, variant=code,
                scope="manufacturer_specification", fields=fields, ratings=[], links=[], snippets=[],
                conflicts=[], limited=False)
