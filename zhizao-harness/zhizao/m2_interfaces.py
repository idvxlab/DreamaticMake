"""Bindings are separate from the publication pointer. Late edits invalidate work."""
from __future__ import annotations

from hashlib import sha256
from datetime import datetime, timezone
import json
import re
from pathlib import Path
from uuid import uuid4

from . import m2_assets as assets
from .m1_rules import digest
from .m1_store import _check, _directory, _write, _encode
from .m2_resources import ID, HASH, library, asset_folder, private_library


def pins(store):
    path = store.meta/"bindings.json"
    try:
        _check(path)
    except FileNotFoundError:
        return {}
    return json.loads(path.read_bytes())


def _doc(record):
    try:
        value = json.loads(record["evidence"])
    except ValueError:
        return {}
    return value if isinstance(value,dict) and HASH.fullmatch(str(value.get("document",""))) else {}


def from_asset(record, *, saved=None):
    if assets.reference_only(record):
        raise ValueError("同系列共用模型仅供 measure 试排，不能绑定为具体款式。请核对对应版本的模型或实测。")
    m = record["measurement"]
    evidence = _doc(record)
    facts = {f"size_{axis}_mm":round(n,7) for axis,n in zip("xyz",m["size"])}
    facts["solids"] = m["solids"]
    refs = []
    if evidence:
        doc_id = evidence["document"]
        doc = (saved or {}).get(doc_id)
        if doc is None:
            from . import m2_research
            doc = m2_research.load(library(),doc_id)
        if doc["url"]!=evidence["url"] or doc["version"]!=doc_id:
            raise ValueError("引用的资料版本不一致")
        fields = {f["id"]:f for f in doc["fields"]}
        keys = evidence["fields"]
        if record["kind"]=="step" and not keys:
            keys = [key for key,f in fields.items() if not f.get("conflict")][:24]
        for key in keys:
            f = fields[key]
            if f.get("conflict"):
                raise ValueError("安装依据含冲突字段，须复核")
            refs.append({k:f[k] for k in ("id","label","values","unit","excerpt","locator")})
            facts[key] = f["values"][0] if len(f["values"])==1 else f["values"]
    return {"version":record["id"],"asset_id":record["id"],"model_version":record["version"],
            "name":record["name"],"source":record["source"],"kind":record["kind"],
            "evidence":refs,"document":evidence.get("document"),"url":evidence.get("url"),
            "basis":evidence.get("kind",record["evidence"]),"facts":facts,
            "scope":record["applicability"],"limitations":record["simplifications"],
            "bounds_mm":[m["min"],m["max"]],"datum":record["datum"]}


def bind(store, part, *, asset_id=None, description=None, expected=None, previous=None,measurement=None,drawing=None):
    """Only an explicit operator can pin, detach, or supersede a live input."""
    if not isinstance(part,str) or not ID.fullmatch(part):
        raise ValueError("需要稳定的英文零件 ID")
    if sum(v is not None for v in (asset_id,description,drawing))>1:
        raise ValueError("请分别指定模型资产或接口规格")
    if drawing is not None:
        from . import m2_drawing
        if type(expected) is not int or not isinstance(previous,str):
            raise ValueError("指定图纸须给出当前工程版本和上一绑定 ID，首次绑定用空字符串。")
        value = m2_drawing.prepare(store,drawing)
    elif asset_id:
        value = from_asset(assets.get_asset(asset_folder(store,asset_id),asset_id))
        ensure_fresh({part:value})
    elif description is not None:
        if (not isinstance(description,dict) or set(description)!={"name","scope","source","facts"}
            or not all(isinstance(description[k],str) and description[k].strip() for k in ("name","scope","source"))
            or not isinstance(description["facts"],dict) or not description["facts"]
            or len(_encode(description))>12000):
            raise ValueError("接口需有 name、source、scope 和非空 facts。请在字段名中标明单位")
        value = {**description,"kind":"operator","basis":"操作者提供的接口，未独立核实",
                 "version":digest(description),"asset_id":None}
    else:
        value = None
    with store.lock():
        state = store.read()
        if expected is not None and expected!=state["revision"]:
            raise ValueError("工程版本已改变，刷新后再指定接口")
        current = pins(store)
        old = current.get(part,{})
        if drawing is not None:
            from .m1 import current as release
            parts = {p["id"] for p in release(store,state).get("design",{}).get("parts",[])}
            if part not in parts or any(f["peer"] not in parts-{part} for f in value["fits"]):
                raise ValueError("请使用当前交付版的零件及其对件 ID。")
        if previous is not None and previous!=old.get("binding",""):
            raise ValueError("同一接口已被换版，刷新后再操作")
        ident = uuid4().hex
        after = {**value,"binding":ident} if value else None
        if value:
            current[part] = after
        else:
            current.pop(part,None)
        receipt={"part":part,"revision":state["revision"],"before":old,"after":after}
        if measurement is not None:
            receipt["measurement"]=measurement
        _write(_directory(store.meta/"binding-history")/(ident+".json"),_encode(receipt))
        _write(store.meta/"bindings.json",_encode(current))
        return {"status":"bound" if after else "unbound","part":part,"revision":state["revision"],
                "interface":after,"pins":current,"message":"已更新工作接口，当前发布版保持不变。"}


def measure(store,data,expected):
    """Pin explicit millimetre readings to a released part, preserving the original entry."""
    from .m1_mounting import NAMES
    from .m6_types import ident, label, obj
    state=store.read()
    obj(data,"release part previous operator text readings locations","实测记录")
    if (type(expected) is not int or expected<1 or expected!=state["revision"]
            or data.get("release")!=state["history"][-1]["sha256"] or not store.verify(state)["ok"]):
        raise ValueError("请刷新并核对当前交付版，不能将实测值绑定到其他版本。")
    part=ident(data.get("part"))
    release=json.loads((store.folder(state)/"engineering.json").read_bytes())
    slots=release.get("integration",{}).get("slots",[])
    source=next((p for p in release["design"]["parts"] if p["id"]==part),None)
    if (not source or release.get("project")!=store.base.name or release.get("revision")!=expected or
            not any(r["part"]==part for r in slots) or source["code"].startswith("asset:")):
        raise ValueError("只能登记当前交付版中已有简化模型的外购件。")
    prior=pins(store).get(part,{})
    if data.get("previous")!=prior.get("binding",""):
        raise ValueError("零件依据已变化，请刷新后再登记。")
    if prior and (prior.get("kind")!="operator" or prior.get("source")!="操作者实测 · 工作台录入"):
        raise ValueError("该零件已有其他工作接口，不能用本次读数覆盖。")
    label(data.get("operator"),64)
    text=data.get("text")
    if not isinstance(text,str) or not text.strip() or len(text)>500 or "\0" in text:
        raise ValueError("请写下实物版本、测量位置及原始现象。")
    readings=obj(data.get("readings"),"length width height "+" ".join(NAMES),"实测毫米值")
    def number(value):
        if (not isinstance(value,str) or not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,5})?",value)
                or not 0<float(value)<10000):
            raise ValueError("请填写实际测量的正数，单位为毫米。")
        return float(value)
    facts={name+"_mm":number(value) for name,value in readings.items()}
    from . import m1_located
    locations=m1_located.parse(data.get("locations",[]),part,read=number,report=release)
    if locations:
        if set(readings).intersection(r["key"] for r in locations):
            raise ValueError("同类尺寸已分位置登记，不能同时填入未指定位置的数值。")
        facts["mounting_locations"]=locations
    old={m1_located.identity(r) for r in prior.get("facts",{}).get("mounting_locations",[])}
    if old.difference(map(m1_located.identity,locations)):
        raise ValueError("替换实测记录时请包括上次登记的每个配合位置。")
    if not facts or not set(prior.get("facts",{}))<=facts.keys():
        raise ValueError("请填入实测值。替换同一件的测量记录时请包括上次已测的各项。")
    record={**data,"project":store.base.name,"revision":expected,"at":datetime.now(timezone.utc).isoformat()}
    # The engineering model needs the measurement location and the part
    # revision. The operator's identity belongs only in the local measurement log.
    scope={k:record[k] for k in ("project","revision","release","part","text","readings","at")}
    if locations:
        scope["locations"]=record["locations"]
    description=dict(name=source["name"]+" · 尺寸实测",source="操作者实测 · 工作台录入",facts=facts,
                     scope=json.dumps(scope,ensure_ascii=False,allow_nan=False))
    return bind(store,part,description=description,expected=expected,previous=data["previous"],measurement=record)


def import_file(store,path,*,shared=False,name=None,source=None,version=None,scope=None,limitations=None):
    path = Path(path)
    if path.stat().st_size>32*1024*1024:
        raise ValueError("单份 STEP 上限 32 MiB")
    _check(path)
    if type(shared) is not bool:
        raise ValueError("共享标志必须为布尔值")
    record = assets.import_step(library() if shared else private_library(store),path,name=name or path.stem,
        reference_libraries=(library(),private_library(store)),
        version=version or "local-"+sha256(path.read_bytes()).hexdigest()[:16],
        source=source or "操作者导入的 STEP",
        evidence="外部文件实测几何，来源身份、接口版本和实物公差需另行核实",
        applicability=scope or "使用源模型坐标作数字装配核查",
        simplifications=limitations or "保留导入实体。内部装配、缺失特征及非几何规格未验证")
    message=("已识别为系列共用模型，仅供试排，尚未改变设计。" if assets.reference_only(record)
             else "已导入并测量，尚未改变设计。")
    return {"status":"imported","asset":assets.summary(record),"message":message}


def resolve(store,work,active,*,live=None):
    """A pinned release records history. Only the live pin can reauthorize it.

    Keep independent STEP and document references that never required a
    working pin. Resolve against a single pin snapshot for each decision.
    """
    inherited={part:value for source in (active.get("interfaces",{}),work.get("selected",{}))
               for part,value in source.items() if not value.get("binding")}
    return {**inherited,**(pins(store) if live is None else live)}


def ensure_fresh(interfaces):
    for part,data in interfaces.items():
        if data.get("document"):
            from .m2_research import get_latest, freshness
            latest = get_latest(library(),data["url"])
            if latest and freshness(library(),data["url"])!="fresh":
                raise ValueError(f"{part} 的资料已过期，请刷新原始依据后重新核对")
            if latest and latest!=data["document"]:
                raise ValueError(f"{part} 的资料已更新，原接口与模型需重新核对，不能沿用旧证据发布")


def ensure_current(store,work,interfaces):
    if work.get("built_pins") != pins(store):
        raise ValueError("构建后工作接口已更换，旧候选已失效，需要重新装配")
    for part,value in {**work.get("selected",{}),**pins(store)}.items():
        if interfaces.get(part)!=value:
            raise ValueError(part+" 的实际装配与当前接口不一致")
        if value.get("kind")=="drawing":
            from . import m2_drawing
            m2_drawing.verify(store,value)
    if work.get("team"):
        from .m2_team import is_current
        if not is_current(work["team"],interfaces,work["revision"]):
            raise ValueError("协作有冲突或引用过期接口，须按新版本重新派发后复验")
    ensure_fresh(interfaces)


def stage(store,work,active,design,folder,previous):
    """Package selected evidence and original geometry beside the candidate."""
    live = pins(store)
    if work.get("decision_pins",live)!=live:
        raise ValueError("建模时工作接口有变更，旧方案需复核")
    work["built_pins"] = live
    chosen = {**work.get("selected",{}),**live}
    parts = {p["id"]:p for p in design["parts"]}
    for part,value in chosen.items():
        if part not in parts or (value.get("asset_id") and parts[part]["code"]!="asset:"+value["asset_id"]):
            raise ValueError(part+" 必须出现在装配中并保持指定的资产版本")
    source = Path(work["manual_root"]) if work.get("manual_root") else previous
    records = {r["code"]:r for r in assets.stage_assets(lambda i:asset_folder(store,i),design,folder,source)}
    docs = {}
    for record in records.values():
        info = _doc(record)
        if not info:
            continue
        key = info["document"]
        if source and (source/"evidence"/(key+".json")).exists():
            path = source/"evidence"/(key+".json")
            _check(path.parent,directory=True)
            _check(path)
            doc = json.loads(path.read_bytes())
            from .m2_research import verify_snapshot
            verify_snapshot(doc,key)
        else:
            from .m2_research import load
            doc = load(library(),key)
        docs[key] = doc
        _write(_directory(folder/"evidence")/(key+".json"),_encode(doc))
    interfaces = {}
    for pid,p in parts.items():
        if p["code"] in records:
            interfaces[pid] = from_asset(records[p["code"]],saved=docs)
        if pid in chosen:
            if pid in interfaces and not chosen[pid].get("asset_id"):
                raise ValueError(f"{pid} 的规格绑定不能覆盖实际装配资产的证据。请直接绑定对应 STEP，另行登记实测。")
            interfaces[pid] = chosen[pid]
    ensure_current(store,work,interfaces)
    return interfaces
