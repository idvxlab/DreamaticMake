"""Second-pass catalog discovery. A similar part is never an engineering identity."""
import re

from . import m2_sources, m2_sources_fields, m2_visible_section as section


def publisher(detail):
    """The recorded listing brand may narrow a catalog query, never establish the maker."""
    title=(detail.get("section") or {}).get("title","")
    sites=[name for name in (*m2_sources.SEARCH,*m2_sources.INDICES)
           if re.match(re.escape(name)+r"(?:\s|$)",title,re.I)]
    return sites[0] if len(sites)==1 else None


def marker(text):
    return section._MARKER.fullmatch(section._key(text))


def markers(text,unit):
    text=section._key(text)
    text=re.sub(r"(?<=\d)[ -]*degrees?\b","°",text,flags=re.I)
    return {v for m in section._MARKER.finditer(text) for v,u in [section._marker(m)] if u==unit}


def category(doc,code):
    """Use ordinary words from the manufacturer's own public product name only."""
    site=doc.get("publisher")
    if (not site or m2_sources.publisher(doc.get("url"))!=site or doc.get("manufacturer")!=site
            or doc.get("scope")!="manufacturer_specification"):
        return ""
    title=doc.get("title","")
    if not re.search(r"(?<![\w.-])"+re.escape(code)+r"(?![\w.-])",title,re.I):
        return ""
    title=re.sub(r"\([^()]*\)"," ",title)
    title=re.sub(r"(?<![\w.-])(?:"+re.escape(site)+"|"+re.escape(code)+r")(?![\w.-])"," ",title,flags=re.I)
    title=re.sub(r"(?<=\d)[ -]*degrees?\b","°",title,flags=re.I)
    title=section._MARKER.sub(" ",title)
    term=" ".join(title.split()).lower()
    if not re.fullmatch(r"[a-z]{3,18}(?: [a-z]{2,18}){0,3}",term) or len(term)>48:
        return ""
    return term


def leads(rows,site,term,heading):
    """Only inspect the same catalog. A matching title is a reason to read, never a rating."""
    if not term or not (match:=marker(heading)):
        return []
    wanted,unit=section._marker(match)
    found={}
    for row in rows:
        name=row.get("title","")
        url=row.get("url","")
        if (site!=row.get("publisher") or m2_sources.publisher(url)!=site
                or url.lower().endswith((*m2_sources.ASSET,".pdf"))
                or markers(name,unit)!={wanted} or not set(term.split())<=set(m2_sources.words(name))):
            continue
        found[url]=row
    return list(found.values())[:2]


def agreement(detail,doc):
    """Compare complete, unit-bearing values. Never infer axes, fill missing units or alter the CAD."""
    proof=detail.get("section") or {}
    heading=proof.get("heading","")
    if (not (m:=marker(heading)) or proof.get("variant")!=detail.get("selected") or doc.get("conflicts")
            or doc.get("scope")!="manufacturer_specification" or doc.get("limited")
            or not publisher(detail) or doc.get("publisher")!=publisher(detail)
            or doc.get("manufacturer")!=doc.get("publisher")
            or m2_sources.publisher(doc.get("url"))!=doc.get("publisher")):
        return []
    wanted,unit=section._marker(m)
    if markers(doc.get("title",""),unit)!={wanted}:
        return []
    # A listing without a complete typed pair has no useful fingerprint.
    seller={}
    for row in detail.get("parameters",[]):
        pair=re.fullmatch(r"([^:：=]+)[:：=]\s*(.+)",row)
        if not pair:
            return []
        label,value=pair[1].strip().casefold(),pair[2].strip()
        if label in ("产品尺寸","外形尺寸","产品外形尺寸","product size","dimensions","overall dimensions"):
            parsed=m2_sources_fields._quantities(value.replace("*","×"))
            if not parsed or parsed[1]!="mm" or len(parsed[0])!=3 or "size" in seller:
                return []
            seller["size"]=parsed[0]
        if label in ("工作电压","工作电压范围","operating voltage","operating voltage range"):
            parsed=m2_sources_fields._rating("Operating Voltage: "+value)
            if not parsed or parsed.get("kind")!="operating_range" or "voltage" in seller:
                return []
            seller["voltage"]=parsed["value"]
    dims=[f for f in doc.get("fields",[]) if f["label"].casefold() in
          ("product size","dimensions","overall dimensions") and f.get("unit")=="mm" and not f.get("conflict")]
    voltage=[r for r in m2_sources_fields.manufacturer_ratings(doc)
             if r["kind"]=="operating_range" and r["key"]=="voltage" and r["unit"]=="V"]
    if (len(dims)!=1 or len(voltage)!=1 or seller.get("size")!=dims[0]["values"]
            or seller.get("voltage")!=voltage[0]["value"]):
        return []
    return [dims[0]["locator"],voltage[0]["locator"]]
