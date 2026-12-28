"""Pair a download cable with the controller on this bill. No model-to-port defaults."""
import re
import unicodedata

from .m1_rules import digest


def _clean(text):
    return " ".join(unicodedata.normalize("NFKC",str(text)).casefold().split())


def _key(text):
    return re.sub(r"[\s_]+","",_clean(text))


_DOWNLOAD={"下载口","下载接口","usb下载口","usb下载接口","烧录口","烧录接口","编程口","编程接口",
           "programmingport","usbprogrammingport","programmingconnector","usbprogrammingconnector",
           "firmwareuploadport","downloadport","usbdownloadport"}
_DEVICE={"板端插头","设备端插头","设备端接头","板端接头","控制板端插头","设备端接口",
         "deviceconnector","deviceendconnector","deviceplug","boardendplug","usbdeviceplug"}
_PAIR={"接头","接口","接口类型","接头类型","插头类型","两端接头","连接器类型","connectors",
       "connector","connectortype","cableconnectors","cableends","plugtype"}


def _connector(text,socket=False):
    """Require a named physical type. Bare 'USB', gender and data support are not types."""
    text=_key(text).replace("-","")
    suffix=r"(?:母口|母座|母头|插座|female|receptacle|socket|port)" if socket else r"(?:公头|公插|插头|maleplug|male|plug)"
    text=re.sub(suffix+r"$","",text)
    if match:=re.fullmatch(r"(?:usb(?:type)?|type)([abc])",text):
        return "USB-"+match[1].upper()
    if match:=re.fullmatch(r"(?:usb)?(micro|mini)(?:usb)?b",text):
        return match[1].title()+"-B"
    return ""


def rating(label,value):
    """Only the device plug matters. A host port or charging jack is not a download port."""
    key=_key(label)
    if key in _DOWNLOAD:
        end=_connector(value,socket=True)
        role="usb_download_port"
    elif key in _DEVICE:
        end=_connector(value)
        role="usb_device_plug"
    elif key in _PAIR:
        ends=re.split(r"\s*(?:转|至|→|\bto\b)\s*",_clean(value))
        if len(ends)!=2:
            return None
        host,end=map(_connector,ends)
        if host not in ("USB-A","USB-C") or end not in ("USB-C","USB-B","Mini-B","Micro-B"):
            return None
        role="usb_device_plug"
    else:
        return None
    if end:
        return dict(kind="usb_connector",key=role,value=end,unit="")


def from_field(field,manufacturer=False):
    """Re-read the quoted row, not a model's interpretation of a title or a SKU option."""
    if field.get("unit"):
        return None
    if manufacturer:
        row=re.fullmatch(r"([^:|]+)\s*[:|]\s*(.+)",_clean(field.get("excerpt","")).replace(": | ",": "))
        parsed=rating(row[1],row[2]) if row else None
        if parsed and all(field.get(k)==v for k,v in parsed.items()):
            return parsed
    else:
        label,value=field.get("name",""),field.get("value","")
        if (_key(field.get("quote","")) in {_key(label)+sep+_key(value) for sep in ("",":","|","=")}
                and re.fullmatch(r"参数表(?:第[1-9]\d*行)?|详情图[1-9]\d*",field.get("source",""))):
            return rating(label,value)
    return None


def _cable(item):
    name=_key(item.get("name",""))
    detail=_key(item.get("detail",""))
    return bool(re.search(r"数据线|下载线|烧录线|编程线|usbdatacable",name)
                and re.search(r"usb|type-?c|下载口|写入程序|程序下载|程序烧录",name+detail)
                and not re.search(r"手机|硬盘|相机|打印机|充电宝",name))


def assumed_connector(item,spec):
    """Provisional connector choices belong in the local brief, not initial discovery."""
    value=_clean(spec.get("value",""))
    return (spec.get("basis")=="assumption" and
            bool(re.search(r"(?:micro|mini)[ -]?(?:usb|[ab](?![a-z]))|usb[ -]?(?:micro|mini)|"
                           r"(?:usb[ -]?(?:type[ -]?)?|type[ -]?)[abc](?![a-z])",value)) and
            _cable({**item,"detail":str(item.get("detail",""))+" "+value}))


def discovery_query(item):
    """Older bills without a layout can bypass rebuilding. Drop only assumption-only tokens."""
    query=item["query"]
    specs=item.get("specs") or []
    provisional={t for s in specs if assumed_connector(item,s) for t in _clean(s["value"]).split()}
    if not provisional:
        return query
    keep=set(_clean(item.get("name","")).split()+_clean(item.get("specified","")).split())
    for spec in specs:
        if not assumed_connector(item,spec):
            keep.update(_clean(spec.get("value","")).split())
    return " ".join(t for t in query.split() if _clean(t) not in provisional-keep)


def link(item,items,design):
    """Identify the relationship from the BOM and controller role, never a search phrase."""
    systems=design.get("systems") or {}
    controller=(systems.get("control") or {}).get("controller")
    ids={p.get("part") for p in [*systems.get("components",[]),*(design.get("layout") or {}).get("slots",[])]
         if p.get("role")=="controller" and p.get("part")}
    if controller:
        ids.add(controller)
    if not ids:
        return None
    board=next(iter(ids)) if len(ids)==1 else ""
    if _cable(item):
        return dict(role="cable",board=board)
    if board and item.get("part")==board and any(_cable(i) for i in items):
        return dict(role="board",board=board)
    return None


def declared_port(value):
    text=_clean(value)
    match=(re.fullmatch(r"(?:板载|板端)?(?:usb\s*)?(?:编程|下载|烧录)(?:接口|口)\s*[:=]?\s*(.+)",text)
           or re.fullmatch(r"(.+?)\s*(?:编程|下载|烧录)(?:接口|口)",text))
    return _connector(match[1],socket=True) if match else ""


def _declared(items,board):
    """An explicit design contract can exclude a plug. It cannot prove the purchased board."""
    targets=set()
    for item in items:
        if not board or item.get("part")!=board:
            continue
        for spec in item.get("specs",[]):
            if spec.get("basis") not in ("user","design"):
                continue
            if port:=declared_port(spec.get("value","")):
                targets.add(port)
    return targets


def attach(ctx,values,measured):
    """Share only within a local review pass. Never carry a board across orders or projects."""
    link=ctx["usb_link"]
    ctx["usb_review"]=values.setdefault("_usb_review",{})
    if link["role"]!="cable":
        return
    board=link["board"]
    targets=_declared(values["items"],board)
    interface=values["interfaces"].get(board) if board else None
    # Product-specific measurements must first pass the board's own SKU
    # binding checks. A different selected board cannot inherit them.
    if measured(interface) and not {"variant","product_url","model"}.intersection(interface["facts"]):
        for key,value in interface["facts"].items():
            if _key(key) in _DOWNLOAD and (port:=_connector(value,socket=True)):
                targets.add(port)
                link["measurement"]=digest([board,interface["version"],interface.get("binding"),port])
    link["targets"]=sorted(targets)
    if len(targets)==1:
        rule=next(r for r in ctx["requirements"] if r["key"]=="usb_pair")
        rule["label"]+="（"+next(iter(targets))+"）"


def board_result(ctx,study,verified,facts):
    """A unique selected controller is reusable only on this revision of this order."""
    shared=ctx["usb_review"]
    shared.clear()
    if (len(verified)!=1 or study.get("stage")!="read" or not study.get("order")
            or type(study.get("revision")) is not int or study.get("offer_stale") or study.get("screen_stale")):
        return
    ports=[f for f in facts if f["key"]=="usb_download_port"]
    if len({f["value"] for f in ports})!=1 or not any(f["authoritative"] for f in ports):
        return
    detail=verified[0]["detail"]
    if not detail.get("version"):
        return
    shared.update(board=ctx["usb_link"]["board"],order=study["order"],revision=study["revision"],
                  port=ports[0]["value"],proof=digest([verified[0]["url"],detail["version"],
                                                       detail["selected"],ports]))


def scoped(ctx,study):
    link=ctx.get("usb_link") or {}
    shared=ctx.get("usb_review") or {}
    if (link.get("role")!="cable" or not shared or shared["board"]!=link["board"]
            or any(shared[k]!=study.get(k) for k in ("order","revision"))):
        return ctx
    return {**ctx,"usb_link":{**link,"targets":sorted(set(link["targets"])|{shared["port"]}),
                              "board_proof":shared["proof"]}}


def assess(ctx,rule,facts):
    link=ctx["usb_link"]
    row=dict(key="usb_pair",label=rule["label"],hard=True,status="unknown",source="",
             evidence="缺少主控板下载口的依据",pair_basis=digest(link))
    plugs=[f for f in facts if f["key"]=="usb_device_plug"]
    if not link["targets"]:
        return row
    if len(link["targets"])!=1 or len({f["value"] for f in plugs})>1:
        return {**row,"evidence":"下载口或板端插头的来源有冲突"}
    port,=link["targets"]
    if not plugs:
        return {**row,"evidence":f"主控板需要 {port}，缺少所选线材板端插头的依据"}
    plug=next((f for f in plugs if f["authoritative"]),plugs[0])
    row.update(source=plug["source"],evidence=f"主控板下载口 {port}，板端插头 {plug['value']}")
    if plug["value"]!=port:
        row["status"]="fail"
    elif not (link.get("measurement") or link.get("board_proof")):
        row["evidence"]+="，尚未核实实际主控板"
    elif not plug["authoritative"]:
        row["evidence"]+="，插头仅有商家声明"
    else:
        row["status"]="pass"
    return row
