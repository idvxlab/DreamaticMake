"""Bounded extraction of explicitly labelled mechanical fields on official documents."""
import hashlib
from html.parser import HTMLParser
import re
import shutil
import subprocess
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urljoin
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import sourcing


ARDUINO = "https://raw.githubusercontent.com/arduino/docs-content/main/content"
INDEX = ARDUINO+"/product-index/products.yml"
# Restrict both the host and the artifact path. A GitHub account or arbitrary
# user-content domain on its own is not proof of authorship.
PATHS = {
    "raw.githubusercontent.com":r"/arduino/docs-content/(?:main|[0-9a-f]{40})/content/(?:product-index/products[.]yml|hardware/[a-z0-9-]+/boards/[a-z0-9-]+/tech-specs[.]yml)",
    "www.pololu.com":r"/(?:product/\d+(?:/specs)?|file/[A-Za-z0-9]+/[A-Za-z0-9._-]+[.]pdf)",
    "www.adafruit.com":r"/product/\d+",
    "cdn-shop.adafruit.com":r"/(?:datasheets|product-files)/[A-Za-z0-9_./-]+[.]pdf",
    "docs.espressif.com":r"/projects/esp-dev-kits/[A-Za-z0-9_./-]+[.]html",
    "www.espressif.com":r"/sites/default/files/documentation/[A-Za-z0-9._-]+[.]pdf",
    "www.actuonix.com":r"/(?:[a-z0-9-]+|assets/images/datasheets/[A-Za-z0-9._-]+[.]pdf)",
    "www.noctua.at":r"/en/products/[a-z0-9-]+(?:/specifications)?",
}


def allowed(url):
    try:
        u=urlsplit(url)
        return (u.scheme=="https" and not u.username and not u.password and u.port in (None,443)
                and not u.query and ".." not in u.path and not u.fragment
                and bool(re.fullmatch(PATHS.get(u.hostname,r"(?!)"),u.path)))
    except ValueError:
        return False


class _OfficialRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest=urljoin(req.full_url,newurl)
        if not allowed(dest):
            raise ValueError("redirect_outside_approved_documents")
        return super().redirect_request(req,fp,code,msg,headers,dest)


def _read(url):
    if not allowed(url):
        return None,"unapproved_document",url
    try:
        req=Request(url,headers={"User-Agent":"Mozilla/5.0 (compatible; ZhizaoHarness)","Accept-Encoding":"identity"})
        with build_opener(_OfficialRedirect).open(req,timeout=6) as resp:
            data=resp.read(3_000_001)
            if len(data)>3_000_000:
                return None,"document_too_large",url
            return data,"ok",resp.geturl()
    except HTTPError as e:
        return None,f"http_{e.code}",url
    except (OSError,URLError,ValueError):
        return None,"document_unavailable",url


LABELS={"width":"外形宽度","length":"外形长度","height":"外形高度","thickness":"外形厚度",
        "dimensions":"外形尺寸（原文轴序）","size":"外形尺寸（原文轴序）",
        "mounting hole spacing":"安装孔中心距","mounting hole pitch":"安装孔中心距",
        "mounting hole diameter":"安装孔直径","pin pitch":"引脚间距"}
UNIT=r'(?:mm|cm|inches|inch|in\b|″|")'
VALUE=r"(\d+(?:[.]\d+)?)\s*("+UNIT+")?"


def _field(line, locator):
    match=re.fullmatch(r"(?:board |product |overall |pcb )?([a-z ]+)\s*[:|]\s*(.{1,85})",line.strip(),re.I)
    if not match or match[1].strip().lower() not in LABELS:
        return None
    label=LABELS[match[1].strip().lower()]
    # Require the entirety of the value to be numeric with unambiguous units.
    # Model-comparison columns, tolerances and qualitative prose remain for review.
    pieces=re.split(r"\s*[x×]\s*",match[2],flags=re.I)
    parsed=[re.fullmatch(VALUE,s.strip(),re.I) for s in pieces]
    if not all(parsed) or len(parsed)>3:
        return None
    if len(parsed)>1 and label not in ("外形尺寸（原文轴序）","安装孔中心距"):
        return None
    units={m[2].lower() for m in parsed if m[2]}
    if len(units)!=1 or not all(m[2] for m in parsed) and not parsed[-1][2]:
        return None
    u=units.pop()
    factor={"mm":1,"cm":10}.get(u,25.4)
    numbers=[round(float(m[1])*factor,6) for m in parsed]
    if min(numbers)<=0:
        return None
    return {"label":label,"values":numbers,"unit":"mm","source_unit":u,"excerpt":line[:145],"locator":locator}


class _Specs(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.block=None
        self.words=[]
        self.suppressed=[]
        self.lines=[]
        self.headings=[]
        self.identity=[]
        self.section=""

    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag in ("input","meta","link","img","br","hr","source","wbr","area","base","col","embed","param","track"):
            return
        if (tag in ("script","style","template","noscript","nav","aside") or "hidden" in attrs
                or attrs.get("aria-hidden")=="true" or re.search(r"display\s*:\s*none",attrs.get("style",""),re.I)):
            self.suppressed.append(tag)
        if self.suppressed:
            return
        if tag in ("h1","h2","h3","h4","tr","li","p") and self.block is None:
            self.block=tag
            self.words=[]
        if self.block=="tr" and tag in ("td","th") and self.words:
            self.words.append("|")

    def handle_endtag(self,tag):
        if self.suppressed:
            if self.suppressed[-1]==tag:
                self.suppressed.pop()
            return
        if self.block==tag:
            line=" ".join(" ".join(self.words).split())
            if tag=="h1":
                self.headings.append(line)
            if tag in ("h2","h3","h4"):
                self.section=line
            elif tag in ("tr","li","p") and re.fullmatch(
                    r"(?:technical details|specifications|dimensions|mechanical specifications|technical specifications|board dimensions)",self.section,re.I):
                self.lines.append((line,self.section))
            self.block=None

    def handle_data(self,data):
        if self.suppressed:
            return
        if self.block:
            self.words.append(data)
        if len(self.identity)<1000:
            self.identity.append(data.strip())


def _numeric_sku(model):
    return re.fullmatch(r"(Pololu|Adafruit)\s*#?\s*(\d{2,6})",model,re.I)


def sku_from_product_url(url):
    product=re.fullmatch(r"https://www[.](pololu|adafruit)[.]com/product/(\d{2,6})(?:/specs)?",url)
    return product[1].capitalize()+" #"+product[2] if product else None


def _extract(model,url,data):
    result={"model":model,"url":url,"observed_at":sourcing._now(),"sha256":hashlib.sha256(data).hexdigest(),"fields":[]}
    def finish(status):
        if status=="fields_observed":
            # Inconsistent fields must be examined in the original, e.g. a second product.
            fields={}
            for field in result["fields"]:
                key=field["label"]
                if key in fields and fields[key]["values"]!=field["values"]:
                    result["fields"]=[]
                    return dict(result,status="conflicting_rows")
                fields[key]=field
            result["fields"]=list(fields.values())[:7]
            if not result["fields"]:
                status="labelled_dimensions_not_found"
        return dict(result,status=status)

    if url.endswith("/tech-specs.yml"):
        lines=data.decode("utf-8-sig",errors="replace").splitlines()
        skus=[]
        section=""
        for i,line in enumerate(lines,1):
            if line and not line.startswith((" ","#")):
                section=line.strip().rstrip(":")
            if re.match(r"\s+SKU\s*:",line,re.I):
                skus.append(line.split(":",1)[1].strip().casefold() if section=="Board" else "")
            if section=="Board" and re.match(r"\s+Name\s*:",line,re.I):
                result["product_name"]=line.split(":",1)[1].strip()[:100]
            if section=="Dimensions":
                f=_field(line,f"Dimensions / line {i}")
                if f:
                    result["fields"].append(f)
        if skus!=[model.casefold()]:
            result["fields"]=[]
            return finish("family_or_other_model")
        return finish("fields_observed")
    if data.startswith(b"%PDF-"):
        reader=shutil.which("pdftotext")
        if not reader:
            return finish("pdf_text_reader_unavailable")
        try:
            proc=subprocess.run([reader,"-f","1","-l","6","-layout","-","-"],input=data,capture_output=True,timeout=5,check=True)
            pages=proc.stdout.decode("utf-8",errors="replace").split("\f")
        except (OSError,subprocess.SubprocessError):
            return finish("pdf_text_unavailable")
        if not any(page.strip() for page in pages):
            return finish("pdf_no_extractable_text")
        # A first-page part number and repeated page-local identity. Nearby
        # variant tables and unlabeled figures are not engineering dimensions.
        cover=[t.strip() for t in pages[0].splitlines() if t.strip()][:10]
        tag=r"^\s*(?:part number|model|mpn)\s*:\s*([^\r\n]+?)\s*$"
        ids={m[1].casefold() for page in pages for line in page.splitlines() if (m:=re.match(tag,line,re.I))}
        if ids!={model.casefold()} or not any(re.match(tag,t,re.I) for t in cover) or re.search(
                r"family|series|variants|ordering information"," ".join(cover),re.I):
            return finish("family_or_other_model")
        for i,page in enumerate(pages,1):
            if not any(re.match(tag,t,re.I) for t in page.splitlines()):
                continue
            for n,line in enumerate(page.splitlines(),1):
                f=_field(line,f"PDF p.{i}, line {n}")
                if f:
                    result["fields"].append(f)
        return finish("fields_observed")
    parser=_Specs()
    parser.feed(data.decode("utf-8",errors="replace"))
    sku=_numeric_sku(model)
    if sku:
        host="www."+sku[1].lower()+".com"
        if urlsplit(url).hostname!=host or not re.fullmatch("/product/"+sku[2]+"(?:/specs)?",urlsplit(url).path):
            return finish("family_or_other_model")
        ident=re.search(r"(?:Product ID|Pololu item #)\s*[:#]?\s*(\d+)"," ".join(parser.identity),re.I)
        exact=False
        # Adafruit repeats the same product H1 in the purchase panel.
        if ident and ident[1]==sku[2] and len(set(parser.headings))==1:
            exact=True
    else:
        exact=len(parser.headings)==1 and parser.headings[0].strip().casefold()==model.casefold()
    if not exact:
        return finish("family_or_other_model")
    if any(re.search(r"model comparison|different models|multiple variants|other models|available sizes",line,re.I)
           for line,section in parser.lines):
        return finish("family_or_other_model")
    for line,section in parser.lines:
        f=_field(line,section)
        if f:
            result["fields"].append(f)
    return finish("fields_observed")


def _arduino_index():
    data,state,url=_read(INDEX)
    if data is None:
        return {"status":state,"products":{}}
    products={}
    slug=""
    for line in data.decode("utf-8-sig",errors="replace").splitlines():
        top=re.fullmatch(r"([a-z0-9-]+):",line)
        if line and not line[0].isspace():
            slug=top[1] if top else ""
        sku=re.fullmatch(r"\s+SKU:\s*([A-Z]{1,4}\d{4,8})\s*",line)
        if slug and sku:
            products[sku[1]]=slug
    return {"status":"results_observed" if products else "index_unreadable","products":products}


def _candidate_url(url):
    github="https://github.com/arduino/docs-content/blob/"
    if url.startswith(github):
        url="https://raw.githubusercontent.com/arduino/docs-content/"+url[len(github):]
    return url if allowed(url) and url!=INDEX else ""


def inspect_model(model, leads, submitted=()):
    """Inspect at most two exact product documents; search snippets are never parsed for values."""
    counts={"new_document_fetches":0,"document_cache_hits":0}
    def cached(namespace,key,fetch):
        value,hit=sourcing._cached(namespace,key,30*sourcing.DAY,fetch)
        counts["document_cache_hits" if hit else "new_document_fetches"]+=1
        return value
    candidates=[]
    if sku:=_numeric_sku(model):
        base=f"https://www.{sku[1].lower()}.com/product/{sku[2]}"
        candidates.append(base+"/specs" if sku[1].lower()=="pololu" else base)
    if re.fullmatch(r"A(?:BX|B|KX|FX|SX)?\d{5,6}",model,re.I):
        index=cached("arduino-product-index-v1",INDEX,_arduino_index)
        slug=index["products"].get(model.upper())
        if slug:
            family=slug.split("-")[0]
            # Product-index identifiers are official directory names. Verified SKU in
            # the file is still mandatory; a release under another family falls back.
            candidates.append(f"{ARDUINO}/hardware/{family}/boards/{slug}/tech-specs.yml")
    # A user-supplied general-domain URL is never visited. Only the publisher's
    # dedicated per-product spec files are eligible without a search match.
    for u in submitted:
        url=_candidate_url(u)
        if url and (url.endswith("/tech-specs.yml") or re.search(r"/product/\d+(?:/specs)?$",url)):
            candidates.append(url)
    candidates.extend(_candidate_url(lead["url"]) for lead in leads.get("results",[]) if lead.get("url"))
    candidates=list(dict.fromkeys(u for u in candidates if u))[:2]
    docs=[]
    for url in candidates:
        def fetch(u=url):
            data,state,final=_read(u)
            if data is None:
                return {"status":state,"model":model,"url":final,"observed_at":sourcing._now(),"fields":[]}
            return _extract(model,final,data)
        item=cached("mechanical-fields-v1",model+" "+url,fetch)
        docs.append(item)
        if item.get("fields"):
            break
    if not docs:
        docs.append({"model":model,"status":"no_approved_model_document","fields":[]})
    for doc in docs:
        if not doc["fields"]:
            if doc["status"].startswith("pdf_"):
                doc["next_check"]="打开原 PDF，核对图签的完整料号，读取机械图中的所需尺寸和单位。"
            elif doc["status"]=="family_or_other_model":
                doc["next_check"]="先核对完整订货号和后缀，再查该版本的独立机械图。"
            elif doc.get("url"):
                doc["next_check"]="打开该规格资料，对照本料号的机械尺寸图核对外形或安装孔。"
            else:
                doc["next_check"]="提供厂家该型号的尺寸图或单型号规格表链接。"
    return docs,counts
