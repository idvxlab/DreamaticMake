"""Variant-scoped projections of the Raspberry Pi Pico documentation.

The public page links this AsciiDoc source through Edit on GitHub. Fetch only
that file. A shared resources section cannot establish a STEP model's variant.
"""
import re
from urllib.parse import quote, unquote


SITE = "Raspberry Pi"
PAGE = "https://www.raspberrypi.com/documentation/microcontrollers/pico-series.html"
INDEX = ("https://raw.githubusercontent.com/raspberrypi/documentation/master/"
         "documentation/asciidoc/microcontrollers/pico-series/about_pico.adoc")
_MODEL = re.compile(r"Raspberry Pi Pico(?: (?:W|WH|H)| 2(?: W)?(?: with headers)?)?")
_PIP = re.compile(r"https://pip\.raspberrypi\.com/documents/(RP-[0-9]{6}-(?:DS|CA))")
_ARCHIVE = re.compile(
    r"https://pip-assets\.raspberrypi\.com/categories/[1-9][0-9]{0,5}-(raspberry-pi-pico(?:-2)?(?:-w)?)"
    r"/documents/(RP-[0-9]{6}-(?:DS|CA))-[1-9][0-9]{0,3}-(?:[a-zA-Z0-9_-]|%20){1,100}\.zip")


def is_family_asset(url):
    return (isinstance(url,str) and len(url)<=350 and bool(_ARCHIVE.fullmatch(url))
            and "step" in url.rsplit("/",1)[1].casefold())


def is_pointer(url):
    return isinstance(url,str) and bool(_PIP.fullmatch(url))


def reference(model):
    generation = "2" if "Pico 2" in model else "1"
    return PAGE+"#pico"+generation+"-variants:~:text="+quote(model,safe="")


def variant(url):
    if not isinstance(url,str) or not url.startswith(PAGE+"#") or len(url)>240:
        return None
    model = unquote(url.split(":text=")[-1])
    if _MODEL.fullmatch(model) and url==reference(model):
        return model
    return None


def linked_archive(source, url, family):
    doc = _PIP.fullmatch(source)
    asset = _ARCHIVE.fullmatch(url) if is_family_asset(url) else None
    return bool(doc and asset and asset[2]==doc[1] and asset[1]==family.casefold().replace(" ","-"))


def step_member(archive, files):
    """One root STEP plus at most one small, identified publisher sidecar. No extraction."""
    if not 1<=len(files)<=2 or any(f.flag_bits & 1 or f.filename!=f.orig_filename or
            (f.external_attr>>16)&0o170000 not in (0,0o100000) for f in files):
        raise ValueError("invalid_board_archive")
    models=[f for f in files if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}\.(?:step|stp)",f.filename,re.I)]
    if len(models)!=1:
        raise ValueError("ambiguous_board_archive")
    model=models[0]
    for f in files:
        if f is model:
            continue
        if f.filename=="LICENSE.txt" and 0<f.file_size<=16384:
            continue
        if (f.filename=="__MACOSX/._"+model.filename and 0<f.file_size<=8192
                and archive.read(f).startswith(b"\x00\x05\x16\x07")):
            continue
        raise ValueError("unexpected_board_archive_entry")
    return model


def _table(lines, anchor, header):
    indices = [i for i,line in enumerate(lines) if line==anchor]
    if len(indices)!=1:
        raise ValueError("ambiguous_variant_table")
    start = indices[0]
    try:
        a = lines.index("|===",start,start+5)
        b = lines.index("|===",a+1)
    except ValueError:
        raise ValueError("missing_variant_table") from None
    if a+1>=b or lines[a+1].replace(" ","")!=header:
        raise ValueError("inconsistent_variant_table")
    width = header.count("|")
    cells = [(i+1,lines[i][1:].strip()) for i in range(a+2,b) if lines[i].strip()]
    if (not cells or len(cells)%width or any(not lines[n-1].startswith("|") or not v
            or "|" in v or len(v)>150 for n,v in cells)):
        raise ValueError("incomplete_variant_rows")
    for i in range(0,len(cells),width):
        yield cells[i][0],[v for _,v in cells[i:i+width]]


def _models(lines):
    chips = {}
    for n,(name,chip,memory,storage) in _table(lines, ".Chip, memory, and storage for each Pico-series model",
                                               "|Model|SoC|Memory|Storage"):
        match = re.fullmatch(r"xref:\.\./microcontrollers/microcontroller-chips\.adoc\[(RP[0-9]{4})\]",chip)
        if (not _MODEL.fullmatch(name) or name in chips or not match
                or not re.fullmatch(r"[1-9][0-9]{0,5} kB",memory)
                or not re.fullmatch(r"[1-9][0-9]{0,5} MB",storage)):
            raise ValueError("ambiguous_model_row")
        chips[name] = dict(chip=match[1],memory=memory,storage=storage,line=n)
    models = {}
    for gen in ("1","2"):
        for n,(raw,radio,headers) in _table(lines,"[[pico"+gen+"-variants]]","||Wireless|Headers"):
            name = raw.replace("*","")
            wireless = radio=="Yes (Wi-Fi and Bluetooth)"
            installed = headers=="Yes (presoldered)"
            if (name not in chips or name in models or ("Pico 2" in name)!=(gen=="2")
                    or not wireless and radio!="No" or not installed and headers!="No"
                    or wireless!=bool(re.search(r" W(?:H| |$)",name))
                    or installed!=name.endswith(("H","with headers"))):
                raise ValueError("inconsistent_variant_identity")
            family = name.removesuffix(" with headers").removesuffix("H").rstrip()
            models[name] = dict(**chips[name],family=family,wireless=wireless,headers=installed,
                                generation=gen,variant_line=n,variant_row=" | ".join([name,radio,headers]))
    if models.keys()!=chips.keys():
        raise ValueError("missing_variant_identity")
    return models


def index(text):
    return [[reference(name),name,info["chip"]] for name,info in _models(text.splitlines()).items()]


def relevant(query):
    return bool(re.search(r"(?<![a-z0-9])(?:pico(?=[12wh]|[^a-z0-9]|$)|rp[0-9]{4}(?![a-z0-9]))",query,re.I))


def compatible(query, model, chip=None):
    """Filter identity leads only. Neither the query nor the name supplies a rating."""
    chips = set(re.findall(r"(?<![a-z0-9])rp[0-9]{4}(?![a-z0-9])",query.casefold()))
    if chip and chips and chip.lower() not in chips:
        return False
    q = re.sub(r"[- ]+"," ",query.casefold())
    match = re.search(r"(?<![a-z0-9])pico(?: ?([12]))?(?: ?(wh|w|h))?(?![a-z0-9])",q)
    if not match:
        return bool(chips)
    gen,suffix = match.groups()
    if gen and ("Pico 2" in model)!=(gen=="2"):
        return False
    if suffix and not gen and "Pico 2" in model:
        return False
    if suffix and ("w" in suffix)!=bool(re.search(r" W(?:H| |$)",model)):
        return False
    absent = re.search(r"without headers|no headers|无排针|不带排针|未焊(?:接)?排针",q)
    present = (suffix and "h" in suffix) or re.search(r"with headers|(?<!不)带排针|(?:预|已)焊(?:接)?排针",q)
    return not ((absent and model.endswith(("H","with headers"))) or
                (present and not model.endswith(("H","with headers"))))


def _section(lines, key, title):
    if lines.count(key)!=1:
        return []
    start = lines.index(key)+1
    if start>=len(lines) or lines[start]!=title:
        return []
    result = []
    for i in range(start+1,len(lines)):
        if lines[i].startswith(("[[","=== ","== ")):
            break
        result.append((i+1,lines[i].strip()))
    return result


def parse(url, data):
    lines = data.decode("utf-8-sig","strict").splitlines()
    models = _models(lines)
    doc = dict(url=url,publisher=SITE,manufacturer=SITE,source_url=INDEX,fields=[],snippets=[],
               ratings=[],links=[],conflicts=[],limited=False)
    if url==PAGE:
        doc.update(scope="publisher_guidance",title="Raspberry Pi Pico series",model="",variant="")
        doc["links"] = [dict(kind="document",url=reference(name),title=name) for name in models]
        return doc,None
    name = variant(url)
    if not name or name not in models:
        raise ValueError("unknown_pico_variant")
    info = models[name]
    doc.update(scope="manufacturer_specification",title=name,model=name,variant=name,
               chipset=info["chip"],wireless=info["wireless"],pre_soldered_headers=info["headers"])
    def cite(n,excerpt):
        return dict(locator=f"about_pico.adoc line {n}",excerpt=excerpt)
    row = cite(info["variant_line"],info["variant_row"])
    doc["snippets"].extend([row,cite(info["line"],name+" | "+info["chip"]+" | "+info["memory"]+" | "+info["storage"])])
    doc["ratings"].append(dict(kind="capability",key="pre_soldered_headers",value=info["headers"],unit="",**row))
    def field(label,n,value,unit,excerpt):
        doc["fields"].append(dict(label=label,values=[int(value)],unit=unit,source_unit=unit,**cite(n,excerpt)))
    for offset,key in [(2,"memory"),(3,"storage")]:
        number,unit = info[key].split()
        field(key.title(),info["line"]+offset,number,unit,info[key])
    radio = "wireless" if info["wireless"] else "non-wireless"
    base = "Raspberry Pi Pico"+(" 2" if info["generation"]=="2" else "")
    section = _section(lines,"[["+radio+"_pico"+("2" if info["generation"]=="2" else "")+"]]",
                       "=== "+radio.capitalize()+" "+base+" boards")
    resources = False
    assets = []
    for n,line in section:
        if line.startswith("==== "):
            resources = line.startswith("==== Resources")
        if resources:
            if match:=re.fullmatch(r"\* (https://pip\.raspberrypi\.com/documents/[^ ]+)\[STEP file\]: .+",line):
                if _PIP.fullmatch(match[1]):
                    assets.append((match[1],info["family"],n))
        elif line=="** Drag-and-drop programming using mass storage over USB.":
            doc["ratings"].append(dict(kind="capability",key="usb_program",value=True,unit="",**cite(n,line[3:])))
            doc["snippets"].append(cite(n,line[3:]))
        elif match:=re.fullmatch(r"\*\* ([1-9][0-9]{0,2}) multi-function GPIO pins\.(?: For more information, see <<[\w-]+>>\.)?",line):
            field("GPIO pins",n,match[1],"pins",line[3:])
        elif match:=re.fullmatch(r"\*\* ([1-9][0-9]{0,2}) PWM channels\.?",line):
            field("PWM channels",n,match[1],"channels",line[3:])
    if "[[debug]]" in lines:
        for n,(names,location,connector) in _table(lines,"[[debug]]","||Location|Type"):
            if name.removeprefix("Raspberry Pi ") in re.findall(r"\*([^*]+)\*",names):
                doc["snippets"].append(cite(n," | ".join([names,location,connector])))
    return doc,assets[0] if len(assets)==1 else None
