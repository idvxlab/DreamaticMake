"""Persistent mechanical requirements, measured predicates and revision impact."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import math
import re

METRICS = ("clearance", "size_x", "size_y", "size_z", "min_x", "min_y", "min_z",
           "max_x", "max_y", "max_z", "volume", "bore_diameter", "outer_diameter", "bore_count", "bore_pitch")
REL = {"min": "≥", "max": "≤", "eq": "="}
EPS_MM = 1e-5
# Explicit distances are binding independently of the model response.
_GAP = re.compile(
    r"(?:最小|至少|不小于|最低|保持|保留)?\s*(?:净距(?:离)?|净间隙|间隙|净空|clearance)"
    r"\s*(?:的)?(?:下限|要求|最小值)?\s*(?:应|不得低于|不能低于|不允许低于)?\s*"
    r"(?:至少(?:为)?|不小于|不低于|保持|留出|留|为|改[为成到]|提高到|增加到|降至|调至|≥|>=|[:：=]|"
    r"最多(?:为)?|上限(?:为)?|不(?:得|能)?(?:大于|超过|高于)|至多|≤|<=)?\s*"
    r"(\d+(?:\.\d+)?)\s*(mm|毫米|cm|厘米)(?![a-z])", re.I)
_REVERSE_GAP = re.compile(r"(?:至少|最小|保留|保持|留出|留)\s*(\d+(?:\.\d+)?)\s*(mm|毫米|cm|厘米)\s*(?:的)?(?:净距|间隙|净空)",re.I)
_SIDE = re.compile(r"每(?:一)?(?:侧|边|个侧面)|单(?:侧|边)|(?:两|双|四|每个)(?:侧|边|面)(?:各)?|"
                   r"四周|左右(?:两侧)?各|前后(?:两侧)?各|各侧|侧向|侧壁|侧隙|per\s+side|each\s+side",re.I)
_GLOBAL = re.compile(r"整件|整体|全局|两件之间|任意位置|所有位置|全模型")
_OBSERVED = re.compile(r"实测|测得|量得|实量|读回|实际(?:测量|间隙|净距)|原来|曾经|此前|原本")
_SIDE_NUMBER = re.compile(
    r"(?:各|应|需|要|都|均|的|为|配合|安装|下限|不低于|不小于|至少|最小|保留|保持|预留|留出|留|"
    r"改为|改成|调至|调到|降低到|提高到|降至|增加到|净间隙|间隙|净距|净空|侧隙|clearance|gap|≥|>=|[:：=]|\s)*"
    r"(\d+(?:\.\d+)?)\s*(mm|毫米|cm|厘米)(?![a-z])",re.I)


def _clause(prefix):
    return re.split(r"[，,。；;！!\n]|同时|此外|另外|并且",prefix)[-1]


def side_requirements(text):
    """Explicit per-side dimensions never establish a whole-assembly minimum."""
    found=[]
    for marker in _SIDE.finditer(text):
        before=_clause(text[:marker.start()])
        if _OBSERVED.search(before):
            continue
        value=_SIDE_NUMBER.match(text,marker.end())
        if not value:
            # Also allow "间隙 0.3 mm 每侧" / "clearance 0.3 mm per side".
            preceding=list(_GAP.finditer(before))
            if not preceding or before[preceding[-1].end():].strip():
                continue
            value=preceding[-1]
        context=before[-12:]+marker[0]+value[0]
        if marker[0] in ("侧壁","两面","双面","四面","两个面","每个面") and not re.search(
                r"间隙|净空|净距|侧隙|留|clearance|gap",context+text[value.end():value.end()+5],re.I):
            continue
        mm=float(value[1])*(10 if value[2].lower() in ("cm","厘米") else 1)
        kind="side_min" if re.search(r"至少|最小|不小于|不低于|下限|≥|>=",context) else "side_gap"
        item=(number(mm),kind,4 if re.search(r"四[边面侧周]",context) else 2)
        if item not in found:
            found.append(item)
    return found


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def number(v):
    if type(v) not in (int, float) or not math.isfinite(v) or abs(v) > 1e10:
        raise ValueError("尺寸或检查值必须是有限数值")
    return float(v)


def gap_values(text,op="min"):
    found = []
    for rx in (_GAP, _REVERSE_GAP):
        for match in rx.finditer(text):
            clause = _clause(text[:match.start()])
            if _OBSERVED.search(clause):
                continue
            side = list(_SIDE.finditer(clause))
            if side and not _GLOBAL.search(clause[side[-1].end():]) and not re.search(
                    r"[0-9]\s*(?:mm|cm|毫米|厘米)",clause[side[-1].end():],re.I):
                continue
            if _SIDE.match(text[match.end():].lstrip()):
                continue
            upper=(re.search(r"上限|最多|至多|不(?:得|能)?(?:大于|超过|高于)|≤|<=",match[0])
                   or re.search(r"(?:最大|最多|至多)\s*$",clause)
                   or re.match(r"\s*(?:以内|以下|之内|及以下)",text[match.end():]))
            if ("max" if upper else "min")!=op:
                continue
            v = float(match[1]) * (10 if match[2].lower() in ("cm", "厘米") else 1)
            if v not in found:
                found.append(v)
    return found


def rule_key(r):
    return "|".join((r["metric"], r["a"], r["b"], r["op"]))


def normalize_rules(parts, old, supplied, request, revision, *, explicit=False):
    """Rules are deltas. An omitted predicate survives edits, retries and restarts."""
    from .m1_geometry import MAX_PARTS
    ids = {p["id"] for p in parts}
    if len(ids) != len(parts):
        raise ValueError("零件 ID 必须唯一，存在重名零件")
    if not 1 <= len(parts) <= MAX_PARTS:
        raise ValueError(f"本次提交 {len(parts)} 件，单次装配支持 1–{MAX_PARTS} 件。"
                         "保留必要实体和检查，无法建模的辅料列入清单并明确待试装范围。")
    if not isinstance(supplied, list) or len(supplied) > 128:
        raise ValueError("检查定义须为有限数组")
    table = {rule_key(r): dict(r) for r in old}
    for raw in supplied:
        r = {k: raw[k] for k in ("metric","a","b","op","value","source")}
        r["value"] = number(r["value"])
        if r["metric"] not in METRICS or r["op"] not in REL:
            raise ValueError("未知测量类型或比较方式")
        if r["metric"] == "clearance":
            if not r["a"] or not r["b"] or r["a"] == r["b"] or r["value"] < 0:
                raise ValueError("净距必须绑定两个不同零件且下限非负")
            r["a"], r["b"] = sorted((r["a"],r["b"]))
        elif r["b"] or (r["metric"] in ("volume","bore_diameter","outer_diameter","bore_count","bore_pitch") and not r["a"]):
            raise ValueError("单件测量参数不正确")
        key = rule_key(r)
        prev = table.get(key)
        if prev and prev["value"] == r["value"]:
            continue
        quote = r["source"].strip()
        if not explicit:
            if not quote or quote not in request:
                raise ValueError("硬性检查要引用本次用户原文。推断值应放入假设或待验事项。")
            if (r["metric"]=="clearance" and any(abs(v-r["value"])<=EPS_MM for v,_,_ in side_requirements(request))
                    and r["value"] not in gap_values(request)+gap_values(request,"max")):
                raise ValueError("单侧间隙请使用带插入轴的 mates.side_gap 或 side_min，不要填写整件最小净距 clearance")
            if prev and quote not in request.split("\n")[-1]:
                raise ValueError("变更已生效的要求必须引用最新用户授权")
            if prev and r["metric"]=="clearance" and r["value"] not in gap_values(
                    request.split("\n")[-1],"max" if r["op"]=="max" else "min"):
                raise ValueError("修改净距需要明确新的要求；现场实测不能代替要求")
            nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", quote)]
            if r["metric"]=="bore_count":
                for word in re.findall(r"([一二两三四五六七八九十])(?:个|处|孔)",quote):
                    nums.append(2 if word=="两" else "零一二三四五六七八九十".index(word))
            if not any(abs(r["value"] - n) < 1e-7 or
                       ("cm" in quote.lower() or "厘米" in quote) and abs(r["value"] - n * 10) < 1e-7
                       for n in nums):
                raise ValueError("约束数值须来自用户原文，推导尺寸请在模型中实现，勿编造硬约束")
        if prev:
            r["previous"] = {"value":prev["value"],"source":prev["source"],
                             "revision":prev.get("revision")}
        r["revision"] = revision
        table[key] = r

    for op in ("min","max"):
        gaps = gap_values(request.split("\n")[-1],op)
        if len(ids) == 2 and len(gaps) == 1:
            a,b = sorted(ids)
            k = "clearance|"+a+"|"+b+"|"+op
            if k not in table or table[k]["value"] != gaps[0]:
                prev=table.get(k)
                table[k] = {"metric":"clearance","a":a,"b":b,"op":op,"value":gaps[0],
                            "source":request, "revision":revision}
                if prev:
                    table[k]["previous"]={k:prev.get(k) for k in ("value","source","revision")}
        elif gaps and len(ids)>1:
            for v in gaps:
                if not any(r["metric"]=="clearance" and r["value"] == v and r["op"] in ("eq",op)
                           for r in table.values()):
                    suffix=f"；上限 {v:g} mm 请用 max" if op=="max" else ""
                    raise ValueError("无法将明确的净距要求绑定到零件对，请指定两个零件 ID"+suffix)
    if len(table) > 128:
        raise ValueError("检查项过多")
    for r in table.values():
        missing = {r["a"],r["b"]} - ids - {""}
        if missing:
            raise ValueError("不能让现有约束失去对象，保留稳定零件 ID：" + ", ".join(sorted(missing)))
    return list(table.values())


def evaluate(design, measured):
    checks = []
    pairs = {tuple(sorted((p["a"],p["b"]))):p for p in measured["pairs"]}
    parts = measured["parts"]
    ids = {p["id"] for p in design["parts"]}
    if ids != set(parts) or set(pairs) != {(a,b) for a in ids for b in ids if a < b}:
        raise ValueError("反读零件或配对检查不完整")
    checks.append({"id":"solids","name":"STEP 反读有效实体","status":"pass","value":len(parts),
                   "unit":"件","detail":"按零件 ID 与装配位姿逐件核对","parts":sorted(ids)})
    for (a,b), p in pairs.items():
        overlap = number(p["overlap"])
        checks.append({"id":f"overlap|{a}|{b}","name":f"{a} × {b} 相交体积",
                       "status":"pass" if overlap <= 1e-6 else "fail", "value":round(overlap,8),
                       "unit":"mm³", "detail":"静态装配，相交体积 ≤ 0.000001 mm³",
                       "parts":[a,b]})
    for r in design["rules"]:
        m, a, b = r["metric"],r["a"],r["b"]
        who = [x for x in (a,b) if x] or sorted(ids)
        label = " ↔ ".join(who) if a else "总装"
        unit = "mm"
        if m == "clearance":
            val = pairs[tuple(sorted((a,b)))]["clearance"]
            kind = "最小净距"
        elif m in ("bore_diameter","outer_diameter","bore_count","bore_pitch"):
            features = [f for f in parts[a].get("cylinders",[]) if f["internal"] == (m != "outer_diameter")]
            if m=="bore_count":
                kind,unit,val = "完整内圆柱面数","个",len(features)
            elif m=="bore_pitch":
                kind = "平行双孔轴间距"
                if len(features)!=2 or features[0]["axis"]!=features[1]["axis"]:
                    raise ValueError("双孔孔距要求两个可识别且平行的完整内圆柱面")
                a0,a1 = features
                def direction(f):
                    return f.get("direction") or [int(f["axis"]==axis) for axis in "xyz"]
                u,v = direction(a0),direction(a1)
                if math.dist(u,v)>1e-7:
                    raise ValueError("两孔轴不平行")
                delta = [x-y for x,y in zip(a0["center"],a1["center"])]
                along = sum(x*y for x,y in zip(delta,u))
                val = math.dist(delta,[along*x for x in u])
            else:
                kind = "内圆柱直径" if m=="bore_diameter" else "外圆柱直径"
                values = [f["diameter"] for f in features]
                if not values:
                    checks.append({"id":rule_key(r),"name":label+" "+kind,"status":"fail","value":None,
                                   "unit":"mm","detail":"未读到可验证的完整轴向圆柱面，请检查刀具是否切到实体或表面被分割。",
                                   "source":r["source"],"parts":who})
                    continue
                val = (min(values) if r["op"]=="min" else max(values) if r["op"]=="max"
                       else min(values,key=lambda v:abs(v-r["value"])))
        elif m == "volume":
            val = parts[a]["volume"]
            unit,kind = "mm³","实体体积"
        else:
            field, axis = m.split("_")
            idx = "xyz".index(axis)
            if a:
                val = parts[a][field][idx]
            elif field == "size":
                val = measured["size"][idx]
            else:
                val = (min if field == "min" else max)(p[field][idx] for p in parts.values())
            kind = axis.upper() + {"min":" 最小坐标","max":" 最大坐标","size":" 外包尺寸"}[field]
        val = number(val)
        limit,op = r["value"],r["op"]
        passed = {"min":val >= limit-EPS_MM, "max":val <= limit+EPS_MM,
                  "eq":abs(val-limit)<=EPS_MM}[op]
        checks.append({"id":rule_key(r),"name":f"{label} {kind}","status":"pass" if passed else "fail",
                       "value":round(val,7),"unit":unit,"detail":f"要求 {REL[op]} {limit:g} {unit}，STEP 反读 {val:g} {unit}",
                       "source":r["source"],"parts":who, "tolerance":EPS_MM})
    from .m2_mates import verify
    checks.extend(verify(design,measured))
    for i, note in enumerate(design.get("pending",[])):
        checks.append({"id":f"pending-{i}","name":note,"status":"pending","value":None,
                       "unit":"","detail":"未进行专项或实物验证","parts":sorted(ids)})
    return checks


def _fact_id(item):
    # Historical free text has no test identity. Keep it separate from any
    # later result, even when it mentions the same component.
    return item.get("fact_id") or digest([item["revision"],item.get("release"),item["text"]])[:32]


def _retested(facts,history,previous_review):
    """Only an explicit measurement on a matching release can close a test."""
    def valid(item):
        rev=item.get("revision")
        if not (type(rev) is int and 0<rev<=len(history)):
            return False
        entry=history[rev-1]
        return (entry.get("revision")==rev and entry.get("sha256")==item.get("release")
                and all(isinstance(item.get(k),str) and re.fullmatch("[0-9a-f]{"+str(n)+"}",item[k])
                        for k,n in (("release",64),("fact_id",32),("criterion_sha256",64)))
                and item.get("test_id") and item.get("parts") and item.get("operator")
                and item.get("at") and item.get("text"))
    floor={r["fact_id"]:r.get("review_from_revision",len(history)) for r in previous_review if r.get("fact_id")}
    prior={}
    closed=set()
    for row in facts:
        if not valid(row):
            continue
        previous=prior.get(row.get("supersedes"))
        if (previous and row["fact_id"]!=previous["fact_id"] and row.get("outcome")=="pass"
                and row["revision"]>=previous["revision"]
                and row["revision"]>=floor.get(previous["fact_id"],0)
                and row["test_id"]==previous["test_id"] and row["criterion_sha256"]==previous["criterion_sha256"]
                and set(row["parts"])==set(previous["parts"])):
            closed.add(previous["fact_id"])
        prior[row["fact_id"]]=row
    return closed


def _pending_reviews(facts,previous_review,history,changed=()):
    """Rehydrate only records that still exist among this project's operator facts."""
    closed=_retested(facts,history,previous_review)
    prior={r["fact_id"]:r for r in previous_review if r.get("fact_id")}
    legacy={(r["revision"],r["text"]):r for r in previous_review if not r.get("fact_id") and r.get("text")}
    updated=dict(changed)
    result={}
    for item in facts:
        key=_fact_id(item)
        if key in closed or key in result:
            continue
        old=prior.get(key) or legacy.get((item["revision"],item["text"]))
        if not old and key not in updated and item.get("outcome")!="fail":
            continue
        parts=item.get("parts") or (old or {}).get("parts") or updated.get(key,[])
        reason=("实物检查未通过，需重新试验。" if item.get("outcome")=="fail" else
                "相关零件、接口或检查条件已变化，原记录只适用于测试版。")
        result[key]={**{k:item[k] for k in ("revision","release","text","source","at","operator",
                                             "test_id","criterion_sha256","outcome") if k in item},
                     "fact_id":key,"parts":sorted(set(parts)),"reason":reason,
                     "review_from_revision":len(history)+1 if key in updated and history else
                         (old or {}).get("review_from_revision",max(item["revision"],len(history))),
                     "scope":"关联零件" if item.get("parts") else "未指定零件，按整机复核"}
        if old and old.get("review_sources"):
            result[key]["review_sources"]=list(old["review_sources"])
            result[key]["review_targets"]=dict(old.get("review_targets",{}))
    return list(result.values())


def physical_context(state,current):
    """A status-only view of carried physical work. No operator facts are edited."""
    if (not state.get("revision") or not current or current.get("revision")!=state["revision"]
            or not current.get("design") or current["design"].get("parts")==[] or not state.get("facts")
            or len(state.get("history",[]))<state["revision"]):
        return []
    return _pending_reviews(state["facts"],current.get("impact",{}).get("physical_review",[]),
                            state.get("history",[]))


def graph(design, measured, checks, previous, facts, changed_interfaces=(), *,
          previous_review=(), history=(), procurement_recheck=None):
    """Conservative graph: derive reads from measured predicates, preserve uncertain links."""
    old = {p["id"]:p for p in previous.get("parts",[])}
    new = {p["id"]:p for p in design["parts"]}
    changes = defaultdict(list)
    for pid,p in new.items():
        prior = old.get(pid,{})
        if p.get("rotation",[0,0,0])!=prior.get("rotation",[0,0,0]):
            changes["rotation"].append(pid)
        for k in ("code","offset","name","color"):
            if p[k] != prior.get(k):
                changes[k].append(pid)
    removed = sorted(set(old)-set(new))
    changes["removed"] = removed
    changed_interfaces=set(changed_interfaces)
    changes["interfaces"] = sorted(changed_interfaces)
    extras=[k for k in ("appearance","visual","motion","systems","passages") if design.get(k)!=previous.get(k)]
    if extras:
        changes["specifications"]=extras
    procurement_recheck=procurement_recheck or {}
    related={pid for row in procurement_recheck.values() for pid in row["parts"]}
    geometry=set(changes["code"] + changes["offset"] + changes["rotation"] + removed)
    physical=geometry | changed_interfaces | related
    oldrules = {rule_key(r):r["value"] for r in previous.get("rules",[])}
    revised = [rule_key(r) for r in design["rules"] if oldrules.get(rule_key(r)) != r["value"]]
    if design.get("mates",[])!=previous.get("mates",[]):
        revised.extend(c["id"] for c in checks if c["id"].startswith("mate/"))
    if "passages" in extras:
        revised.extend(c["id"] for c in checks if c["id"].startswith("passage/"))
        physical.update(p["part"] for d in (previous,design) for p in d.get("passages",[]))
    links = []
    for c in checks:
        reasons = []
        domain=c["id"].split("/")[0]
        depends_on_motion=c["id"].startswith(("system/timing/","system/travel/","system/burst/",
                                              "system/drive_load/")) or c["id"] in (
                                                  "system/virtual_io","system/compile","system/bench")
        if (domain=="appearance" and ("appearance" in extras or "visual" in extras or changes["color"])
                or (domain=="motion" or depends_on_motion) and "motion" in extras
                or domain=="system" and "systems" in extras):
            reasons.append("相关设计条件变化")
        if geometry.intersection(c["parts"]):
            reasons.append("几何或位姿变化")
        if related.intersection(c["parts"]) or changed_interfaces.intersection(c["parts"]):
            reasons.append("选型或接口依据变化")
        if c["id"] in revised:
            reasons.append("验收条件变化")
        # Aggregate STEP, all-pairs and pending checks have wide read sets.
        # Rerun them digitally, without treating every reader as a physical
        # dependency of a single changed component.
        if ("相关设计条件变化" in reasons or c["id"] in revised or
                (geometry.intersection(c["parts"]) and
                 (domain=="mate" or c["id"] in oldrules))):
            if domain!="passage":
                physical.update(c["parts"])
        links.append({"id":c["id"],"reads":c["parts"],"reason":reasons,
                      "basis":"声明待验" if c["status"]=="pending" else {
                          "appearance":"交付几何投影或截面对照","motion":"声明路径与 STEP 采样",
                          "passage":"用户给定截面与参考件定位下的直线扫掠",
                          "system":"按分项输入计算或由编译器、切片器检查"}.get(domain,"独立反读"),
                      "status":c["status"]})
    changed_records = {}
    for item in facts:
        linked = set(item.get("parts") or set(old).union(new))
        if physical.intersection(linked):
            changed_records[_fact_id(item)]=sorted(linked)
    recheck=_pending_reviews(facts,previous_review,history,changed_records)
    for row in recheck:
        linked=set(row["parts"])
        targets=row.get("review_targets",{})
        for pid,change in procurement_recheck.items():
            if match:=linked.intersection(change["parts"]):
                targets[pid]=sorted(match.union(targets.get(pid,[])))
        if targets:
            row["review_sources"]=sorted(targets)
            row["review_targets"]=targets
    # Inputs are explicit, so a threshold-only revision can reuse measurements.
    sources = {pid:{"source":"models/"+pid+".py","code_hash":digest(p["code"]),
                    "pose":p["offset"],"rotation_deg":p.get("rotation",[0,0,0]),
                    "asset":p["code"][6:] if p["code"].startswith("asset:") else None,"derived":[pid+".step",pid+".stl"]} for pid,p in new.items()}
    tasks = [{"id":"model/"+pid,"after":[],"status":"reused" if measured["parts"][pid].get("reused") else "done"}
             for pid in new]
    tasks += [{"id":"assembly","after":["model/"+pid for pid in new],"status":"done"},
              {"id":"step_readback","after":["assembly"],"status":"done"},
              {"id":"preview","after":["step_readback"],"status":"done"}]
    if measured.get("readback_from_revision"):
        for task in tasks:
            task["status"] = "reused"
    tasks.extend({"id":"check/"+edge["id"],"after":["step_readback"],"status":edge["status"]} for edge in links)
    tasks.append({"id":"geometric_gate","after":["preview"]+["check/"+e["id"] for e in links if e["status"]!="pending"],
                  "status":"fail" if any(e["status"]=="fail" for e in links) else "pass"})
    return {"measurement_source":measured.get("readback_from_revision","candidate"),"part_inputs":sources,"tasks":tasks,"changes":dict(changes),"rebuilt":[k for k,v in measured["parts"].items() if not v.get("reused")],
            "reused":[k for k,v in measured["parts"].items() if v.get("reused")],
            "changed_rules":revised,"invalidated":[e["id"] for e in links if e["reason"]],
            "rechecked":[e["id"] for e in links if e["status"]!="pending"],
            "physical_review":recheck,"procurement_recheck":procurement_recheck,"checks":links,
            "basis":"局部建模源相同且上一交付完整可复用单件。总装和检查按当前输入验证。未知现场关系扩大复核。"}
