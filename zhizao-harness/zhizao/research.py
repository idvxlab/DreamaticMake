"""Read-only pre-planning evidence. Discovery returns leads, not inferred specifications."""
import ipaddress
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit, urlunsplit

from . import sourcing
from . import datasheets


URL = re.compile(r"https?://[^\s<>\"'，。；、）]+", re.I)
MODEL = re.compile(r"(?<![a-zA-Z0-9])(?:Adafruit|Pololu)\s*#?\s*\d{3,6}(?!\d)|"
                   r"(?<![a-zA-Z0-9])[a-zA-Z][a-zA-Z0-9]*(?:[.-][a-zA-Z0-9]+)*(?![a-zA-Z0-9])", re.I)
SELECT = re.compile(r"选|使用|采用|换|改用|安装|制作|孔距|尺寸|建模|画|查|资料|规格|设计|型号|适配|"
                    r"\b(?:use|select|choose|mount|design|build|drawing|dimensions?|datasheet)\b", re.I)
# Read the authoritative values from the same records used by procurement.
FAN_FIELDS = {"adafruit-6099": ("风扇本体", "安装孔"), "noctua-nf-a4x10-5v": ("带垫外包络", "孔中心距")}


def _source_link(text):
    """Retain public product identities; never visit supplied links or share their query strings."""
    offer = sourcing.canonical_offer(text)
    if offer.get("url"):
        return offer["url"]
    try:
        u = urlsplit(text)
        host = u.hostname
        if (u.scheme != "https" or not host or u.username or u.password or u.port not in (None, 443)
                or "." not in host or host.endswith((".local", ".internal", ".localhost"))):
            return None
        try:
            ipaddress.ip_address(host)
            return None
        except ValueError:
            pass
        return urlunsplit(("https", host, u.path, "", ""))
    except ValueError:
        return None


def _measure(text, patterns):
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            return float(match["v"]) * (10 if (match.groupdict().get("unit") or "").lower() in ("cm", "厘米") else 1)
    return None


def _fan_candidates(text, by_id):
    if not re.search(r"风扇|风道|\bfan\b", text, re.I):
        return {}
    value = r"(?P<v>\d+(?:\.\d+)?)\s*(?P<unit>mm|cm|毫米|厘米)?"
    pitch = _measure(text, [r"(?:孔中心距|中心孔距|孔距|hole spacing)\s*(?:为|是|取|=)?\s*" + value,
                            value + r"\s*(?:的)?(?:孔距|孔中心距)"])
    # Only dimensions labelled as a frame/fan size constrain its envelope. A 40 mm
    # hole pattern on a 50 mm fan must never select a 40 mm fan.
    frame = _measure(text, [r"(?:外框|边长|风扇尺寸|外形宽度|frame width)\s*(?:为|是|=)?\s*" + value,
                            value + r"\s*(?:的)?(?:外框|方框|边长)",
                            value + r"\s*(?:方形|方框|方|的)?\s*(?:USB\s*)?(?:风扇|fan)(?!尺寸|孔距)",
                            r"(?<!\d)(?P<v>\d+(?:[.]\d+)?)\s*[×x]\s*(?P=v)\s*(?P<unit>mm|cm|毫米|厘米)\s*(?:方形)?风扇"])
    voltage = _voltage(text)
    result = {}
    for key, (frame_field, pitch_field) in FAN_FIELDS.items():
        facts = by_id[key]["facts"]
        size_mm = float(re.search(r"\d+(?:[.]\d+)?", facts[frame_field])[0])
        pitch_mm = float(re.search(r"\d+(?:[.]\d+)?", facts[pitch_field])[0])
        if ((frame is not None and frame != size_mm) or (pitch is not None and pitch != pitch_mm)
                or (voltage is not None and voltage != _voltage(facts["供电"]))
                or re.search(r"\bPWM\b|四针|4针", text, re.I | re.ASCII)):
            continue
        if frame is not None or pitch is not None:
            result[key] = "specified_dimensions"
        elif key == "adafruit-6099" and re.search(r"手持|handheld", text, re.I):
            result[key] = "catalog_candidate"
        elif key == "noctua-nf-a4x10-5v" and re.search(r"风道|导风|fan duct", text, re.I):
            result[key] = "catalog_candidate"
    return result


def _voltage(text):
    return _measure(text, [r"(?P<v>\d+(?:[.]\d+)?)\s*(?:V(?![a-z])|伏)"])


def _discover_model(token):
    family_domains = {r"ESP(?:32|8266)(?:-|$)": "docs.espressif.com", r"Adafruit\b": "adafruit.com",
                      r"Pololu\b": "pololu.com", r"NF-A[0-9]": "noctua.at", r"L12-\d": "actuonix.com"}
    domain = next((host for prefix, host in family_domains.items() if re.match(prefix, token, re.I)), None)
    query = f'"{token}" site:{domain}' if domain else f'"{token}" datasheet dimensions'
    try:
        observation, hit = sourcing.discover(query)
    except (OSError, ValueError):
        return {"model":token, "status":"search_unavailable", "results":[]}, None
    def normalize(s):
        return re.sub(r"[^a-z0-9]", "", s.casefold())
    hits = []
    for result in observation.get("results", []):
        url = _source_link(result["url"])
        if domain and url:
            host = urlsplit(url).hostname
            if host != domain and not host.endswith("." + domain):
                continue
        if url and normalize(token) in normalize(result["title"] + " " + url):
            hits.append({"title":result["title"], "url":url})
        if len(hits) == 3:
            break
    status = "search_leads_only" if hits else observation["status"]
    return {"model":token, "status":"no_model_match" if status=="results_observed" else status,
            "observed_at":observation.get("observed_at"), "results":hits}, hit


def collect(request, live=False):
    """Return reviewed records and separately labelled discovery leads for the planner."""
    start = time.monotonic()
    text = unicodedata.normalize("NFKC", str(request or ""))[:12000]
    urls = [u for m in URL.finditer(text) if (u := _source_link(m[0].rstrip(".,;)")))]
    text = URL.sub(" ", text)
    by_id = {r["id"]:r for r in sourcing.RECORDS}
    exact, remainder = {}, text
    for key, rec in by_id.items():
        # ASCII word boundaries match part numbers adjacent to Chinese nouns.
        flags = re.I | re.ASCII
        matches = [p for p in rec["matches"] if re.search(p, text, flags)]
        if any(re.search(p, text, flags) for p in rec.get("exclude", [])):
            matches = []
        if matches or any(u in (rec["url"], rec.get("vendor_product")) for u in urls):
            exact[key] = "exact_model"
            for pattern in matches:
                remainder = re.sub(pattern, " ", remainder, flags=flags)
    unknown = []
    for m in MODEL.finditer(remainder):
        token = m[0]
        if (len(token) < 4 or len(token) > 64 or not any(c.isdigit() for c in token) or
                re.fullmatch(r"(?:usb|awg|ip|iso|din|m|r)\d+(?:[.]\d+)?(?:x\d+)?", token, re.I)):
            continue
        variant = re.match(r"\s+(\d+(?:[.]\d+)?\s*V(?:\s+PWM)?|PWM)\b", remainder[m.end():], re.I | re.ASCII)
        if variant:
            token += " " + variant[1]
        if not any(token.casefold() == old.casefold() for old in unknown):
            unknown.append(token)
    for u in urls:
        token=datasheets.sku_from_product_url(u)
        if token and not any(u in (by_id[k]["url"],by_id[k].get("vendor_product")) for k in exact):
            if token.lower().replace(" ","").replace("#","") not in {t.lower().replace(" ","").replace("#","") for t in unknown}:
                unknown.append(token)
    selection = bool(SELECT.search(text))
    direct_family = dict(exact)
    if not unknown:
        if not any(k in exact for k in FAN_FIELDS):
            direct_family.update(_fan_candidates(text, by_id))
        if _voltage(text) in (None, 5) and re.search(r"USB.{0,12}(?:线控|线载|电源开关)|线载开关|线控开关", text, re.I):
            direct_family.setdefault("adafruit-1620", "catalog_candidate")
        if _voltage(text) in (None, 6) and re.search(r"电动推杆|线性舵机|直线执行器", text):
            direct_family.setdefault("actuonix-l12-50-50-6-r", "catalog_candidate")
        if re.search(r"Maestro|舵机控制板", text, re.I):
            direct_family.setdefault("pololu-1350", "catalog_candidate")
    records = []
    for key, mode in direct_family.items():
        rec = by_id[key]
        entry = {k: rec[k] for k in ("id","model","url","section","observed","facts","drawing","pending_confirmation")
                 if k in rec}
        entry.update(match=mode, status="reviewed_supplier_specs", variant_check=rec["variant_check"])
        records.append(entry)
    official = {u for r in records for u in (r["url"], by_id[r["id"]].get("vendor_product"))}
    leads = [{"url":u, "status":"user_link_unverified"} for u in dict.fromkeys(urls) if u not in official][:4]
    metrics = {"new_search_fetches":0, "cached_queries":0, "discovery_errors":0, "model_calls":0,
               "new_document_fetches":0,"document_cache_hits":0}
    documents=[]
    if live and selection and unknown:
        with ThreadPoolExecutor(max_workers=2) as pool:
            for observation, hit in pool.map(_discover_model, unknown[:2]):
                counter = "discovery_errors" if hit is None else "cached_queries" if hit else "new_search_fetches"
                metrics[counter] += 1
                leads.append(observation)
                if re.search(r"接口|尺寸|孔距|孔径|孔位|机械图|安装图|图纸|板宽|板长|外形|datasheet|dimensions?|footprint|pitch",text,re.I):
                    try:
                        pages,cost=datasheets.inspect_model(observation["model"],observation,urls)
                    except (OSError,ValueError):
                        pages=[{"model":observation["model"],"status":"document_unavailable","fields":[],
                                "next_check":"核对厂家该型号的尺寸图。"}]
                        cost={}
                    documents.extend(pages)
                    for k,v in cost.items():
                        metrics[k]+=v
                    for doc in pages:
                        if not doc["fields"]:
                            continue
                        facts={f["label"]:" × ".join(format(x,"g") for x in f["values"])+" mm" for f in doc["fields"]}
                        missing=[]
                        for requested,field in ((r"孔距|孔心距|孔中心距","安装孔中心距"),(r"孔径","安装孔直径"),
                                                (r"引脚间距|针距","引脚间距"),(r"厚度","外形厚度")):
                            if re.search(requested,text) and field not in facts:
                                missing.append(field+"未从该文档取得；查同型号机械图或实测。")
                        records.append({"id":"doc-"+doc["sha256"][:12],"model":doc["model"],"url":doc["url"],
                                        "section":doc["fields"][0]["locator"],"observed":doc["observed_at"],
                                        "match":"exact_model","status":"manufacturer_fields_observed","facts":facts,
                                        "product_name":doc.get("product_name",doc["model"]),
                                        "evidence_fields":doc["fields"],"pending_confirmation":missing,
                                        "variant_check":"按文档列出的料号核对收到的板件版本。"})
    metrics["elapsed_s"] = round(time.monotonic()-start, 3)
    acquired={d["model"] for d in documents if d.get("fields")}
    return {"records":records, "leads":leads, "documents":documents,
            "unreviewed_models":[m for m in unknown if m not in acquired][:4], "metrics":metrics}


def answer_spec_question(request, evidence):
    """Exact supplier facts can answer a simple dimension lookup without inference."""
    exact = [r for r in evidence["records"] if r["match"] == "exact_model"]
    clauses = re.split(r"[。！？?；;]", request)
    questions = [c for c in clauses if re.search(r"多少|多大|几毫米|几伏|多长|多宽", c)]
    if len(exact) != 1 or len(questions) != 1 or evidence["unreviewed_models"]:
        return None
    if re.search(r"改[成为]|然后|顺便|并且|相比|为什么|能不能|给我(?:做|画|设计)|帮我(?:做|画|设计)|输出.*(?:模型|STL)", request, re.I):
        return None
    question = questions[0]
    if exact[0].get("status")=="manufacturer_fields_observed":
        roles=((r"孔径","安装孔直径"),(r"孔中心距|孔心距|孔距","安装孔中心距"),
               (r"针距|引脚间距","引脚间距"),(r"多宽|宽度|板宽","外形宽度"),
               (r"多长|长度|板长","外形长度"),(r"厚度|多厚","外形厚度"))
        facts=exact[0]["facts"]
        keys=[label for pattern,label in roles if re.search(pattern,question)]
        if re.search(r"外形尺寸|外形多大|板子多大",question):
            keys.extend(k for k in facts if k.startswith("外形"))
        if not keys or re.search(r"电流|电压|电阻|承重|寿命|温度|噪音|扭矩|价格|库存|强度",question):
            return None
        values=[f"{k}为 {facts[k]}" if k in facts else f"{k}在该文档中未核实，需查机械图或实测"
                for k in dict.fromkeys(keys)]
        return {"action":"answer","note":"。".join(values) + f"。[{exact[0]['model']} 厂家规格]({exact[0]['url']})"}
    terms = ((r"孔径|孔中心距|孔距|孔心距", r"孔"),
             (r"线长|线缆.*长", r"线长|线缆组件总长"),
             (r"行程", r"行程"), (r"电压|电流|几伏", r"供电|额定电压"))
    facts = exact[0]["facts"]
    selections = []
    for trigger, key in terms:
        if re.search(trigger, question):
            matches = [k for k in facts if re.search(key, k)]
            if not matches:
                return None
            selections.extend(matches)
    if not selections or re.search(r"扭矩|寿命|承重|转速|功率|流量|风压|强度|噪音|温度|厚度|重量|价格|库存|外形尺寸", question):
        return None
    values = "。".join(f"{k}为{facts[k]}" for k in dict.fromkeys(selections))
    if "孔径" in question and not re.search(r"直径|孔径|Ø|φ", values, re.I):
        return None
    if "电流" in question and not re.search(r"\d\s*(?:m?A|安)", values, re.I):
        return None
    return {"action": "answer", "note": f"{exact[0]['model']} 的厂家资料中，{values}。[{exact[0]['model']} 厂家规格]({exact[0]['url']})"}
