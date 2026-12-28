"""Source adapters. Titles, search snippets and related items never enter the numeric parser."""
from html.parser import HTMLParser
import json
import re
import shutil
import subprocess
from urllib.parse import urlsplit

from .m2_sources import clean, publisher, resources


class _Text(HTMLParser):
    """Emit visible paragraphs and table rows, retaining source order and cell boundaries."""
    def __init__(self, html):
        super().__init__()
        self.lines, self.line, self.ignore = [], [], []
        self.feed(html)
        self.close()
        self.flush()

    def flush(self):
        line = clean("".join(self.line)).strip("| ")
        if line:
            self.lines.append(line)
        self.line = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("img", "hr", "input", "link", "meta", "source", "wbr"):
            return
        if tag == "br":
            if not self.ignore:
                self.flush()
            return
        if (tag in ("script", "noscript", "style", "template", "nav", "aside", "svg", "sup", "lite-youtube") or
                "hidden" in attrs or attrs.get("aria-hidden") == "true" or
                re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", attrs.get("style") or "", re.I)):
            self.ignore.append(tag)
        elif not self.ignore:
            if tag in ("p", "div", "li", "tr", "h1", "h2", "h3", "h4", "dt", "dd"):
                self.flush()
            elif tag in ("td", "th"):
                self.line.append(" | ")

    def handle_endtag(self, tag):
        if self.ignore:
            if self.ignore[-1] == tag:
                self.ignore.pop()
        elif tag in ("p", "div", "li", "tr", "h1", "h2", "h3", "h4", "dd"):
            self.flush()

    def handle_data(self, data):
        if not self.ignore:
            self.line.append(data)


def _block(pattern, text):
    match = re.search(pattern, text, re.I | re.S)
    return match[1] if match else ""


def _title(text):
    titles = {clean(" ".join(_Text(x).lines)) for x in re.findall(r"<h1\b[^>]*>(.*?)</h1>", text, re.I | re.S)}
    titles.discard("")
    if len(titles) != 1:
        raise ValueError("ambiguous_title")
    return titles.pop()[:180]


# Keep source axes in order. Only coerce unambiguous length units, never ranges,
# comparisons, numeric variant columns or assumed inch / metric equivalents.
_NUMBER = r"\d{1,7}(?:\.\d{1,8})?"
_UNIT = r'(?:mm|cm|inch(?:es)?|in|″|"|µm|mA|mAh|mW|VDC|V|A|W|g|kg|grams?|gr|oz|N|MPa|°C|rpm|MHz|kHz|Hz|ms|s|[µμun]F|°|degrees?)'
_LENGTH = {"mm": 1, "cm": 10, "in": 25.4, '"': 25.4, "″": 25.4, "inch": 25.4, "inches": 25.4, "µm": .001}
_DIM = re.compile(rf"({_NUMBER})\s*({_UNIT})?")
_LABEL = re.compile(r"([A-Za-z][A-Za-z0-9 +/().#°_-]{0,65}?)\s*[:|]\s*(.+)")
_SUFFIX = re.compile(rf"(?<![\w.+/±-])({_NUMBER})\s*(mm|cm|in|″)\s*(outer diameter|inner diameter|"
                     r"diameter|wide|thick|width|thickness|height|length|long|shaft diameter|bore diameter)(?!\w)", re.I)
_SUFFIX_LABELS = {"wide": "Width", "long": "Length", "thick": "Thickness"}

# These statements are categorical, never numbers available to a generic
# dimension comparator. Only a whole, named technical row can establish one.
_SUPPORT = {
    "micropython": ("MicroPython", "MicroPython support", "Supports MicroPython"),
    "button_input": ("External button input", "External pushbutton input", "External button interface"),
    "onboard_button": ("User-programmable onboard button", "Programmable onboard button"),
    "servo_signal": ("Servo signal output", "Servo control output", "Servo PWM output", "PWM servo control"),
    "position_control": ("Position control", "Closed-loop position control", "Positional control"),
    "usb_program": ("USB programming", "Programming via USB", "Firmware upload via USB"),
    "programmable": ("Programmable", "User programmable"),
    "solderless": ("Solderless connection", "Solderless"),
    "pre_soldered_headers": ("Pre-soldered headers", "Pre-soldered pin headers", "Headers pre-soldered"),
    "dry_contact": ("Dry contact", "Potential-free contact", "Volt-free contact"),
    "normally_open": ("Normally open contact",),
    "prewired": ("Prewired", "Pre-wired", "Pre-attached leads"),
    "stripped_leads": ("Pre-stripped leads", "Pre-stripped wire ends"),
    "usb_a_plug": ("USB-A male plug", "USB Type-A plug"),
    "common_bus": ("All ports electrically common", "All wire ports connected internally"),
    "female_connector": ("Female connector",),
    "male_servo_connector": ("Male servo connector",),
    "pwm_input": ("PWM input", "PWM control input", "PWM signal input"),
    "overcurrent_protection": ("Overcurrent protection", "Over-current protection"),
    "data": ("Data transfer", "USB data transfer", "Data transmission"),
    "power_path": ("USB power path to load", "Load power path", "USB load power output"),
    "switch_contact": ("Normally open momentary contact", "Momentary normally open contact"),
    "polarized_connector": ("Polarized connector", "Keyed connector", "Mechanically keyed", "Mating polarization",
                            "Connector polarization", "Mechanical polarization", "Keyed mating"),
    "usb_output": ("USB power output", "USB output connector", "USB output port"),
    "self_tapping": ("Self-tapping", "Self tapping", "Self-tapping thread"),
}
_SUPPORT_KEYS = {name.casefold(): key for key, names in _SUPPORT.items() for name in names}
_YES_NO = {**dict.fromkeys(("yes","y","true","supported"), True),
           **dict.fromkeys(("no","n","false","unsupported","not supported"), False)}
_OPERATING = {"operating voltage":"voltage", "working voltage":"voltage",
              "supply voltage":"voltage", "operating supply voltage":"voltage",
              "input voltage":"input_voltage"}
_INTERVAL = re.compile(rf"({_NUMBER})\s*(V(?:DC)?)?\s*(?:-|–|—|~|～|to)\s*({_NUMBER})\s*V(?:DC)?",re.I)


def _rating(line):
    """No prose, neighbouring cells, options, absolute maxima or implied capabilities."""
    from . import m2_plug_fields, m2_control_fit
    if section:=m2_plug_fields.from_line(line):
        return section
    if terminal:=m2_control_fit.input_rating(line):
        return terminal
    match = _LABEL.fullmatch(line.replace(": | ", ": "))
    if not match:
        return None
    label, value = (part.strip().casefold() for part in match.groups())
    key = _SUPPORT_KEYS.get(label.removesuffix(" support"))
    if key and value in _YES_NO:
        return dict(kind="capability", key=key, value=_YES_NO[value], unit="")
    from . import m2_usb
    if connector:=m2_usb.rating(label,value):
        return connector
    if label in ("number of contacts","contact count","number of poles","pole count","pin count","number of pins"):
        if re.fullmatch(r"[1-9]\d{0,2}(?: (?:contacts?|pins?|poles?))?",value):
            return dict(kind="contact_count",key="contact_count",value=int(value.split()[0]),unit="芯")
    if label in ("number of conductors","conductor count","wire count") and re.fullmatch(r"[1-9]\d{0,2}",value):
        return dict(kind="conductor_count",key="conductor_count",value=int(value),unit="芯")
    if label in ("number of wire ports","wire port count","number of clamping points") and re.fullmatch(r"[1-9]\d{0,2}",value):
        return dict(kind="port_count",key="port_count",value=int(value),unit="孔")
    if label in ("connector","connector type","input connector","plug type") and re.fullmatch(
            r"usb[ -]?(?:type[ -]?)?a (?:male|male plug|plug)",value):
        return dict(kind="capability",key="usb_a_plug",value=True,unit="")
    if label=="servo connector" and value in ("male","female"):
        return dict(kind="capability",key="male_servo_connector",value=value=="male",unit="")
    if label in ("connector gender","connector sex") and value in ("male","female"):
        return dict(kind="capability",key="female_connector",value=value=="female",unit="")
    if label in ("contact configuration","contact type") and value in ("normally open","normally closed"):
        return dict(kind="capability",key="normally_open",value=value=="normally open",unit="")
    if label in ("filament material","filament type"):
        from .m2_requirements import material_key
        if material_key(value):
            return dict(kind="property",key="filament_material",value=value.upper(),unit="")
    if label in ("filament color","filament colour","color","colour"):
        from .m2_requirements import color_name
        if color:=color_name(value):
            return dict(kind="property",key="filament_color",value=color,unit="")
    if re.fullmatch(r"stranded copper (?:wire|conductor) cross[- ]section(?: range)?",label):
        match=re.fullmatch(rf"({_NUMBER})\s*(?:mm[²2])?\s*(?:-|–|—|~|to)\s*({_NUMBER})\s*mm[²2]",value)
        if match and 0<float(match[1])<float(match[2]):
            return dict(kind="wire_area_range",key="stranded_copper_area",
                        value=[float(match[1]),float(match[2])],unit="mm²")
    if label in ("output connector","output port","power output connector","power output port","output interface",
                 "usb output connector","usb output port"):
        if re.fullmatch(r"usb(?:[ -]?(?:type[ -]?)?[abc])?(?: (?:receptacle|female|port))?",value):
            return dict(kind="capability",key="usb_output",value=True,unit="")
    if label in ("thread type","screw type","thread form"):
        if re.fullmatch(r"self[ -]tapping(?: screw| thread)?",value):
            return dict(kind="capability",key="self_tapping",value=True,unit="")
        if value in ("machine","machine screw","machine thread","metric machine thread","not self-tapping"):
            return dict(kind="capability",key="self_tapping",value=False,unit="")
    if label in ("compatible materials","compatible substrates","suitable materials","suitable substrates",
                 "incompatible materials","incompatible substrates","unsuitable materials","unsuitable substrates"):
        from .m2_requirements import material_key
        keys=[material_key(v) for v in re.split(r"[,;/]",value)]
        if 1<=len(keys)<=16 and all(keys):
            return dict(kind="material_compatibility",keys=list(dict.fromkeys(keys)),
                        value=label.startswith(("compatible ","suitable ")),unit="")
    if label in ("programming language", "programming languages", "supported languages", "supported programming languages"):
        languages = {token.strip() for token in re.split(r"[,;]",value)}
        if "micropython" in languages and languages <= {"micropython","c","c++","c/c++","arduino","circuitpython","python","rust"}:
            return dict(kind="capability", key="micropython", value=True, unit="")
    if label == "control mode" and value in ("position","position control","closed-loop position control"):
        return dict(kind="capability", key="position_control", value=True, unit="")
    if label in ("contact type","switch type") and value in ("momentary normally open","normally open momentary"):
        return dict(kind="capability", key="switch_contact", value=True, unit="")
    key = _OPERATING.get(label.removesuffix(" range"))
    if key and (bounds := _INTERVAL.fullmatch(value)):
        low, high = float(bounds[1]), float(bounds[3])
        if 0 < low < high:
            return dict(kind="operating_range", key=key, value=[low,high], unit="V")
    return None


def manufacturer_ratings(doc):
    """Typed evidence for an already verified manufacturer's snapshot only."""
    if doc.get("scope") != "manufacturer_specification":
        return []
    rows = list(doc.get("ratings", []))
    # Older snapshots may have retained a complete table as snippets. Never
    # search titles, description text, PDFs or a truncated list of snippets.
    if "ratings" not in doc and not doc.get("limited"):
        for item in doc.get("snippets", []):
            if (item["locator"].startswith("specifications ") and
                    (rating := _rating(item["excerpt"]))):
                rows.append({**rating, "locator":item["locator"], "excerpt":item["excerpt"]})
    # Adjacent named endpoints from the *same* section and same voltage
    # domain make one interval. A single minimum or maximum proves nothing.
    endpoints = {}
    for field in doc["fields"]:
        match = re.fullmatch(r"(minimum|maximum) (.+)", field["label"].strip().casefold())
        if not match or match[2] not in _OPERATING:
            continue
        endpoints.setdefault(match[2], []).append((match[1],field))
    for label, entries in endpoints.items():
        if len(entries)!=2 or len(dict(entries))!=2:
            continue
        lo,hi = (dict(entries)[bound] for bound in ("minimum","maximum"))
        if any(f.get("conflict") or f.get("unit") not in ("V","VDC") or len(f.get("values",[]))!=1
               or not f.get("excerpt") or not f.get("id") for f in (lo,hi)):
            continue
        a,b = (re.fullmatch(r"(specifications line|YAML line) (\d+)",f["locator"]) for f in (lo,hi))
        if not a or not b or a[1]!=b[1] or abs(int(a[2])-int(b[2]))!=1:
            continue
        if a[1]=="YAML line" and not all(f.get("board_row") for f in (lo,hi)):
            continue
        low,high = lo["values"][0], hi["values"][0]
        if 0 < low < high:
            rows.append(dict(kind="operating_range",key=_OPERATING[label],value=[low,high],unit="V",
                             locator=lo["locator"]+" + "+hi["locator"],excerpt=lo["excerpt"]+" / "+hi["excerpt"],
                             field_ids=[lo["id"],hi["id"]]))
    # One explicitly enumerated list can prove applicability to multiple
    # substrates, all tied to that exact row. Omission is never a negative.
    evidence=[]
    sockets={}
    for row in rows:
        if row["kind"]=="material_compatibility":
            evidence.extend(dict(kind="capability",key=key,value=row["value"],unit="",
                                 locator=row["locator"],excerpt=row["excerpt"]) for key in row["keys"])
        else:
            evidence.append(row)
            # Only the stronger positive establishes the weaker property.
            # A solderless board need not have pre-soldered pin headers.
            implied={"pre_soldered_headers":"solderless","switch_contact":"normally_open"}
            if row["value"] is True and row.get("key") in implied:
                evidence.append({**row,"key":implied[row["key"]]})
            if row.get("key")=="usb_output" and row["value"] is True:
                from . import m2_usb
                excerpt=row.get("excerpt","")
                field=_LABEL.fullmatch(excerpt.replace(": | ",": "))
                if (field and (_rating(excerpt) or {}).get("key")=="usb_output"
                        and (port:=m2_usb._connector(field[2],socket=True)) in ("USB-A","USB-B","USB-C")):
                    sockets[port]=row
    # Several port types do not establish which one the generic rating
    # belongs to. Keep the common USB evidence without assigning a rail.
    if len(sockets)==1:
        port,row=next(iter(sockets.items()))
        for kind in ("a","c"):
            evidence.append({**row,"key":"usb_"+kind+"_output","value":port=="USB-"+kind.upper()})
    return evidence


def _quantities(value):
    # Dual-unit displays are common. Use only the explicitly printed metric
    # sequence when the other part is an imperial display, keeping both in the excerpt.
    if " / " in value:
        halves = value.split(" / ")
        if len(halves) == 2 and re.search(r'\d\s*(?:"|″|inch|in\b|oz)', halves[1]) and re.search(r"\d\s*(?:mm|cm|g)", halves[0]):
            value = halves[0]
    pieces = re.split(r"\s*[x×]\s*", value.strip())
    if len(pieces) > 4:
        return None
    parsed = [_DIM.fullmatch(piece) for piece in pieces]
    if not all(parsed) or not parsed[-1][2]:
        return None
    unit = parsed[-1][2]
    if any(m[2] and m[2] != unit for m in parsed) or len(pieces) > 1 and unit not in _LENGTH:
        return None
    values = [round(float(m[1]) * _LENGTH.get(unit, 1), 8) for m in parsed]
    units = {"µF":"μF","uF":"μF","degree":"°","degrees":"°"}
    return values, ("mm" if unit in _LENGTH else units.get(unit,unit)), unit


def _fields(line, prose=False):
    if not prose:
        match = _LABEL.fullmatch(line.replace(": | ", ": "))
        if not match:
            match = re.fullmatch(r"(Voltage|Current|Height|Length|Width|Diameter|Thickness|Weight|Dimensions) +(.+)", line, re.I)
        if match:
            label, value = match[1].strip(), match[2]
            if quantity := _quantities(value):
                yield label, *quantity
                return
            holes = re.fullmatch(rf"([^,]+),\s*({_NUMBER}\s*mm)\s+diameter", value, re.I)
            if holes and "hole" in label.lower() and (pair := _quantities(holes[1])) and len(pair[0]) == 2:
                yield label, *pair
                yield "Mounting hole diameter" if "mount" in label.lower() else label + " diameter", *_quantities(holes[2])
                return
            nominal = re.fullmatch(rf"({_NUMBER}\s*V) nominal(?: \([^)]+\))?", value)
            if nominal:
                yield label + " (nominal)", *_quantities(nominal[1])
                return
            heat = re.fullmatch(rf"({_NUMBER} °C) for the first layer, ({_NUMBER} °C) for the other layers", value)
            if heat:
                yield label + " (first layer)", *_quantities(heat[1])
                yield label + " (other layers)", *_quantities(heat[2])
                return
    # Only parse descriptive text when the dimensions are explicitly named.
    if re.search(r"\b(?:approx\w*|about|up to|maximum|minimum|compatible|other|also|not|requires?|different|between|or|optional)\b|±|\d\s*[-–]\s*\d", line, re.I):
        return
    matches = list(_SUFFIX.finditer(line))
    if prose and (len(matches) < 2 or any(m[3].lower() == "diameter" for m in matches)):
        return
    if any(m[3].lower() == "inner diameter" for m in matches) and len(matches) == 2 and "/" in line and all(
            m[3].lower() == "inner diameter" for m in matches):
        if all(m[2] == "mm" for m in matches):
            yield "Inner diameters (source order)", [float(m[1]) for m in matches], "mm", "mm"
        return
    for m in matches:
        name = m[3].lower()
        yield _SUFFIX_LABELS.get(name, name.capitalize()), *_quantities(m[1] + m[2])


def _html_rows(site, url, text):
    """Return exact publisher identity, technical sections and optional descriptive text."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    if site in ("Adafruit", "Pololu", "goBILDA"):
        text = re.sub(r"<(script|style|template|noscript)\b[^>]*>.*?</\1>", "", text, flags=re.I | re.S)
    title = _title(re.sub(r'<h1 class="logo">.*?</h1>', "", text, flags=re.S) if site == "Waveshare" else text)
    links, sections, manufacturer = [], [], None
    if site in ("Adafruit", "Pololu"):
        sku = urlsplit(url).path.split("/")[2]
        model = site + " #" + sku
        if site == "Adafruit":
            ids = set(re.findall(r"Product ID:\s*<span[^>]*>(\d+)</span>", text))
            if ids != {sku}:
                raise ValueError("sku_mismatch")
            for section in ("technical-details", "description"):
                candidates = re.findall(rf'(<section\s+id="{section}"[^>]*>)(.*?)</section>', text, re.I | re.S)
                if len(candidates) != 1 or re.search(r'\bhidden\b|display\s*:\s*none', candidates[0][0], re.I):
                    continue
                html = candidates[0][1]
                sections.append((section, html))
                links.extend(resources(html, url))
        else:
            ids = set(re.findall(r"Pololu item #:</span>\s*<span[^>]*>(\d+)</span>", text))
            if ids != {sku}:
                raise ValueError("sku_mismatch")
            brand = _block(r"Brand:</span>\s*<span[^>]*>(.*?)</span>", text)
            manufacturer = " ".join(_Text(brand).lines)[:90] or None
            tab = _block(r'<div class="tab_page">(.*?)(?:<div id="small_related_items"|<!-- CONTENTS_END|$)', text)
            mode = url.split("/")[-1]
            if mode == "specs":
                sections.append(("specifications", tab))
            elif mode != "resources":
                sections.append(("description", re.split("<h2>Comparison", tab, flags=re.I)[0]))
            links.extend(resources(tab, url))
            for page in ("specs", "resources"):
                target = f"https://www.pololu.com/product/{sku}/{page}"
                if target != url:
                    links.append({"title": page, "url": target, "kind": "document"})
    elif site == "goBILDA":
        sku = _block(r'data-product-sku="([\w-]+)"', text)
        if not sku:
            raise ValueError("sku_missing")
        model = site + " " + sku
        sections.append(("specifications", "".join(re.findall(
            r'<tr class="product-specsTable-row">.*?</tr>', text, re.S))))
        links.extend(link for link in resources(text, url) if sku in link["url"])
    elif site == "Waveshare":
        ids = set(re.findall(r'"sku"\s*:\s*"([\w.-]+)"', text))
        if len(ids) != 1 or re.search(r"var waveshare_sku_attributes\s*=\s*[\[{]", text):
            raise ValueError("ambiguous_variant")
        model = site + " #" + ids.pop()
        manufacturer = _block(r'"brand"\s*:\s*\{[^}]*?"name"\s*:\s*"([^"]+)"', text) or None
        tables = re.findall(r">\s*Specifications?\s*</(?:div|h[234])>\s*(<table\b.*?</table>)", text, re.I | re.S)
        if len(tables) != 1:
            raise ValueError("specifications_missing_or_ambiguous")
        sections.append(("specifications", tables[0]))
    elif site == "Prusa Research":
        model = title
        article = _block(r'data-sentry-component="ParsedContent"[^>]*>(.*?)(?:Was this article|data-sentry-component="Comment|</article>)', text)
        sections.append(("article", article))
    else:
        raise ValueError("unsupported_source")
    if not any(html for _, html in sections) and not links:
        raise ValueError("no_recognized_document")
    return model, title, manufacturer, sections, links


def _pdf_rows(data):
    exe = shutil.which("pdftotext")
    if not exe:
        raise ValueError("pdf_text_reader_unavailable")
    try:
        result = subprocess.run([exe, "-f", "1", "-l", "6", "-layout", "-", "-"],
                                input=data, capture_output=True, timeout=6, check=True)
    except (OSError, subprocess.SubprocessError):
        raise ValueError("pdf_text_unavailable") from None
    for p, page in enumerate(result.stdout.decode("utf-8", "replace").split("\f"), 1):
        for line, value in enumerate(page.splitlines(), 1):
            yield f"PDF p.{p} line {line}", clean(value)


def _catalog_designation(text, title, model, rows):
    """Require a single product record. A sitemap slug alone is never a product identity."""
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{1,32}[A-Za-z0-9]", title)
            or not re.search(r"[A-Za-z]",title) or not re.search(r"[0-9]",title)):
        return ""
    for _,line in rows:
        # Single-product JSON may still accompany a family comparison table.
        # Reject conflicting model rows before trimming the public snippets.
        identity=re.match(r"(?:(?:product|board|manufacturer)\s+)?(models?|part number|mpn|sku|variants?)\b"
                          r"\s*(?:[:|]\s*)*(.*)$",line,re.I)
        if identity:
            key,value=identity[1].casefold(),identity[2].strip()
            expected=model.split("#",1)[-1] if key=="sku" else title
            if key in ("models","variant","variants") or value.casefold()!=expected.casefold():
                return ""
    # The page-level heading is already checked for uniqueness by _title.
    # Match the maker and catalog number on the same record, not on two
    # unrelated items in a page containing recommendations or accessories.
    records=0
    text=re.sub(r"<!--.*?-->", "", text, flags=re.S)
    for body in re.findall(r"<script\b[^>]*>(.*?)</script>",text,re.I | re.S):
        if '"sku"' not in body:
            continue
        try:
            raw=json.loads(body)
        except (ValueError,RecursionError):
            continue
        products=raw.get("@graph",[raw]) if isinstance(raw,dict) else raw
        if not isinstance(products,list):
            continue
        for item in products:
            if not isinstance(item,dict) or "sku" not in item:
                continue
            brand=item.get("brand")
            if (item.get("@type","Product")!="Product" or not isinstance(brand,dict)
                    or brand.get("name")!="Waveshare" or "Waveshare #"+str(item["sku"])!=model
                    or any(str(item[k]).casefold()!=title.casefold() for k in ("name","model","mpn") if k in item)
                    or any(k in item for k in ("hasVariant","isVariantOf","productGroupID"))):
                return ""
            records+=1
    return title if records==1 else ""


def parse(url, data):
    site = publisher(url)
    if not site:
        raise ValueError("unapproved_url")
    if site=="Panasonic":
        from . import m2_panasonic
        return m2_panasonic.parse(url,data.decode("utf-8-sig","replace"))
    if site=="DFRobot":
        from . import m2_dfrobot, m2_dfrobot_cn
        if url.startswith(m2_dfrobot_cn.ORIGIN):
            return m2_dfrobot_cn.parse(url,data.decode("utf-8-sig","replace"))
        return m2_dfrobot.parse(url,data.decode("utf-8-sig","replace"))
    links, rows, manufacturer = [], [], None
    catalog_rows=[]
    board_rows=set()
    if url.lower().endswith(".pdf"):
        if not data.startswith(b"%PDF-"):
            raise ValueError("invalid_pdf")
        model, title = "", url.split("/")[-1]
        rows = list(_pdf_rows(data))
        scope = "pdf_text_only"
    elif site == "Arduino":
        text = data.decode("utf-8-sig", "replace")
        title = _block(r"(?m)^ +Name: *([^\n]+)", text)
        model = _block(r"(?m)^ +SKU: *([A-Z0-9]+)", text)
        if not title or not model or text.count("SKU:") != 1 or not text.startswith("Board:"):
            raise ValueError("ambiguous_variant")
        rows = [(f"YAML line {i}", clean(line)) for i, line in enumerate(text.splitlines(), 1)
                if line.strip() and not line.endswith(":") and not line.strip().startswith(("SKU:", "Name:"))]
        # An accessory or a chip can have its own nested specifications.
        # Only direct Board entries carry the board's capability evidence.
        indent = re.match(r"(?m)^Board:\s*\n( +)Name:",text)
        if indent:
            for i,line in enumerate(text.splitlines()[1:],2):
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                if not line.startswith(" "):
                    break
                if len(line)-len(line.lstrip())==len(indent[1]):
                    board_rows.add(f"YAML line {i}")
        manufacturer, scope = "Arduino", "manufacturer_specification"
    else:
        text = data.decode("utf-8-sig", "replace")
        model, title, manufacturer, sections, links = _html_rows(site, url, text)
        scope = "publisher_guidance" if site == "Prusa Research" else "supplier_specification"
        if site in ("goBILDA", "Prusa Research"):
            manufacturer = site
        if manufacturer == site and scope != "publisher_guidance":
            scope = "manufacturer_specification"
        for section, html in sections:
            for i, line in enumerate(_Text(html).lines, 1):
                cells = line.split(" | ")
                if section == "specifications" and site == "Waveshare":
                    if len(cells)==4 and not any(_fields(" | ".join(cells[2:]))):
                        # Adjacent variants must not look like two independent label/value pairs.
                        catalog_rows.append((i,line))
                    if len(cells) in (2,4):
                        rows.extend((f"{section} row {i} pair {n//2+1}", " | ".join(cells[n:n+2]))
                                    for n in range(0,len(cells),2))
                        continue
                rows.append((f"{section} line {i}", line))
    fields, snippets, identities, ratings = [], [], set(), []
    for locator, line in rows:
        if not 3 <= len(line) <= 560:
            continue
        if re.match(r"(?i)^(?:specifications?|technical details|description|notes?|dimensions|general specifications):?$", line):
            continue
        # A PDF with a mechanical drawing or many variants is for review only.
        # Never turn fragments of its text layer into a numbered interface.
        parsed = [] if scope == "pdf_text_only" else list(_fields(line, locator.startswith("description")))
        if (scope == "manufacturer_specification" and (locator.startswith("specifications ") or locator in board_rows)
                and (rating := _rating(line))):
            ratings.append({**rating, "locator":locator, "excerpt":line})
        for label, values, unit, original in parsed:
            if site=="Arduino" and locator not in board_rows and unit in ("μF","nF","°"):
                continue
            key = (label.casefold(), tuple(values), unit)
            if key in identities:
                continue
            identities.add(key)
            fields.append({"label": label, "values": values, "unit": unit, "source_unit": original,
                           "excerpt": line, "locator": locator})
            if locator in board_rows and re.fullmatch(r"(minimum|maximum) (.+)",label,re.I):
                fields[-1]["board_row"]=True
        if not parsed and len(line) <= 320 and (re.search(r"\d|[|:]|material|manufactur|toleranc", line, re.I)
                                               or scope == "publisher_guidance" or "specifications" in locator):
            snippets.append({"locator": locator, "excerpt": line})
    if not (fields or links or snippets):
        raise ValueError("no_usable_text")
    conflicts = {field["label"].casefold() for field in fields
                 if sum(f["label"].casefold() == field["label"].casefold() for f in fields) > 1}
    for field in fields:
        if field["label"].casefold() in conflicts:
            field["conflict"] = True
    alias={}
    if ratings:
        # Never truncate a conflicting negative on a table with many rows.
        alias["ratings"] = ratings if len(ratings)<=32 else []
    if site=="Waveshare" and scope=="manufacturer_specification":
        if designation:=_catalog_designation(text,title,model,rows+catalog_rows):
            alias["catalog_designation"]=designation
    return {**alias,"url": url, "publisher": site, "manufacturer": manufacturer, "title": title,
            "model": model, "variant": title, "scope": scope, "fields": fields[:24],
            "snippets": snippets[:10], "links": links[:12], "conflicts": sorted(conflicts),
            "limited": len(fields) > 24 or len(snippets) > 10 or len(links) > 12}
