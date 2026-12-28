"""Isolate trial observations from verified product data and purchasing decisions."""
from __future__ import annotations

import re
from . import m2_desktop_proof, m2_requirements, m2_study
from .m1_rules import digest


def _angle(report, part):
    """Bind a rotation to one actual driven joint. An option cannot calibrate it."""
    design = report.get("design", {})
    motion = design.get("motion") or {}
    control = (design.get("systems") or {}).get("control") or {}
    channels = [row for row in control.get("outputs", []) if row.get("part") == part and row.get("kind") == "servo"]
    if len(channels) != 1:
        return
    index = channels[0].get("joint")
    joints = motion.get("joints", [])
    if type(index) is not int or not 0 <= index < len(joints):
        return
    joint = joints[index]
    limits = joint.get("range", [])
    if joint.get("kind") != "rotate" or not joint.get("parts") or len(limits) != 2:
        return
    keys = [part, *joint["parts"]]
    bodies = report.get("measurements", {}).get("parts", {})
    if not all(k in bodies and bodies[k].get("min") and bodies[k].get("max") for k in keys):
        return
    envelope = [[round(x, 3) for side in ("min","max") for x in bodies[k][side]] for k in keys]
    return dict(travel=abs(limits[1]-limits[0]), sweep=digest(envelope),
                motion=digest([motion.get("period_s"), joint, channels[0]]))


def _extent(value,count):
    numbers = re.findall(r"\d+(?:\.\d+)?",value)
    units = re.findall(r"毫米|厘米|米|mm|cm|m",value.lower())
    if len(numbers) != count or len(set(units)) != 1:
        return
    scale = {"毫米":1, "mm":1, "cm":10, "厘米":10, "m":1000, "米":1000}[units[0]]
    sizes = sorted(round(float(n)*scale,6) for n in numbers)
    if sizes[0] >= .01 and sizes[-1] <= 10000:
        return sizes


def _target(data, ctx, report):
    """No electrical, interface, material or unbound line may drive a fit."""
    part = data["part"]
    if not part or ctx.get("interface") or ctx.get("failed_checks"):
        return
    integration = report.get("integration") or {}
    slot = next((s for s in integration.get("layout",{}).get("slots",[]) if s["part"] == part), None)
    if not slot or any(s.get("user_envelope") for s in integration.get("slots",[]) if s.get("part") == part):
        return
    rows = data["option_reference"]["rows"]
    if len(rows) != 1:
        return
    if any(r.get("part")==part and r.get("parameters")==rows and r.get("changed")
           for r in integration.get("desktop_option_review",[])):
        return
    field, value = rows[0]["field"], m2_requirements._clean(rows[0]["value"])
    single = field in ("长度","宽度","高度","外形边长","总长","全长","板长","板宽","板高")
    if single or field in ("外形尺寸","整体尺寸","产品外形尺寸","产品尺寸","尺寸"):
        if any(r.get("hard") and r.get("unit")=="mm" for r in ctx["requirements"]):
            return
        # One stated extent only establishes a lower bound on the longest
        # reservation axis, never an orientation or a three-axis envelope.
        edges = _extent(value,1 if single else 3)
        if edges and any(a > b + .001 for a,b in zip(edges,sorted(slot["size"])[-len(edges):])):
            return dict(kind="reserve", edges=edges, prior=sorted(slot["size"]))
    if field == "标称转角" and slot["role"] == "actuator":
        if any(r.get("hard") and r.get("unit")=="°" and r["key"]!="servo_travel" for r in ctx["requirements"]):
            return
        driven = _angle(report,part)
        nominal = float(re.findall(r"\d+(?:\.\d+)?",value)[-1])
        if driven and 0 < driven["travel"] <= nominal < 360:
            return dict(kind="sweep", prior=driven)


def unopposed(run,data):
    """An independently witnessed alternative need not be the summary card."""
    same = [r for r in run.get("reviewed",[]) if isinstance(r,dict)
            and r.get("url")==data["url"] and r.get("variant")==data["variant"]]
    if len(same)!=1:
        return False
    if run.get("url")==data["url"] and run.get("variant")==data["variant"]:
        decision = run.get("decision") or {}
        if (not isinstance(decision,dict) or decision.get("status") in ("reject","revise")
                or run.get("rows") or run.get("heading")):
            return False
    gaps = same[0].get("gaps",[])
    if not isinstance(gaps,list) or any(not isinstance(g,dict) or g.get("status")!="unknown" for g in gaps):
        return False
    # A shared line cannot confirm an option. A conflicting reading on the
    # same property warrants another visit rather than picking one value.
    pages = same[0].get("page_rows",[])
    if not isinstance(pages,list):
        return False
    fields = data["option_reference"]["rows"]
    for page in pages:
        if not isinstance(page,dict):
            return False
        key = m2_requirements._clean(page.get("field"))
        for row in fields:
            if ((row["field"]=="标称转角" and re.search("角度|摆角|转角|行程",key))
                    or ("尺寸" in row["field"] and "尺寸" in key)):
                if m2_requirements._clean(page.get("value"))!=m2_requirements._clean(row["value"]):
                    return False
    return True


def prepare(store, baseline, revision, sheet, index, item, run):
    from . import m2_desktop_plan as plan, m2_visual_agent
    if (item.get("specified") or not item.get("part") or run.get("part")!=item["part"] or run.get("observation")
            or run.get("revision")!=revision or run.get("id")!=sheet or run.get("item")!=index):
        return
    options = list(m2_desktop_proof.recover_option(store,run))
    if not options:
        return
    try:
        task = m2_visual_agent.VisualTask.from_purchase(store,revision=revision,sheet_id=sheet,
            part=item["part"], environment=run["platform"], retain=False)
    except (ValueError, OSError):
        return
    for proof, data in options:
        if (data["scope"]!=task.scope or not task._fit_context or data["query"] not in task._desktop_queries
                or data["item"]!=index or not plan.fresh(data) or not unopposed(run,data)):
            continue
        target = _target(data,task._fit_context,baseline)
        if not target:
            continue
        ref = dict(data,run_id=run["run_id"],receipt=plan._fingerprint(run), protected=_protected(baseline),
                   option_proof=proof,binding=m2_study.binding(item),name=item["name"],target=target)
        if plan.live(store,ref):
            return ref


def context(refs):
    return [dict(part=r["part"],name=r["name"],revision=r["revision"],source="selected_option",
                 parameters=r["option_reference"]["rows"],
                 action=("仅按标注扩大试排预留，重检整块空间。单边只供最长边下限参考，不得据此定方向、孔位或加工尺寸。"
                         if r["target"]["kind"]=="reserve" else
                         "标称转角仅提示复查运动件空间。保留原动作、行程、控制时序和电气设计，勿据此调整脉宽或判定带载行程。"))
            for r in refs]


def _protected(report):
    # No option is an authority to change a circuit, wiring or controller.
    design = report.get("design",{})
    return digest([design.get("systems"),design.get("motion"),report.get("interfaces",{})])


def _changed(ref, report, integration):
    part, target = ref["part"], ref["target"]
    if target["kind"] == "sweep":
        current = _angle(report,part)
        return bool(current and current["motion"] == target["prior"]["motion"]
                    and current["sweep"] != target["prior"]["sweep"])
    slot = next((s for s in integration["layout"]["slots"] if s["part"] == part),None)
    box = next((b for b in integration.get("reserve_checks",[]) if b["part"] == part),{})
    edges = target["edges"]
    return bool(slot and box.get("status")=="clear" and not box.get("shared_with")
                and all(a <= b+.001 for a,b in zip(edges,sorted(slot["size"])[-len(edges):])))


def review(store,work,report,integration):
    from . import m2_desktop_plan as plan
    results = integration["desktop_option_review"] = []
    items = work.get("source_items",[])
    for ref in work["desktop_options"]:
        item = plan.matching(ref,items)
        valid = bool(item and plan.live(store,ref) and ref["revision"]==work["revision"])
        changed = valid and _changed(ref,report,integration)
        if not valid:
            integration["gaps"].append(f"{ref['name']} 的选项原文或本版需求已变化，先重新核对。")
        elif not work.get("desktop_requested") and _protected(report)!=ref["protected"]:
            integration["gaps"].append("选项试排不能修改电气、控制、运动或绑定接口。")
        results.append(dict(part=ref["part"], source="selected_option", option_proof=ref["option_proof"],
                            source_revision=ref["revision"],checked_revision=report["revision"],
                            parameters=ref["option_reference"]["rows"], changed=changed,
                            adopted=False, recommended=False, requirements_verified=False))
        integration["risks"].append(f"{ref['name']} 仅有选项原文参考，详情、接口及实物均待核实，不能据此购买或通电。")
    if not work.get("desktop_requested") and not any(r["changed"] for r in results):
        reason = "选项标注未带来可核查的相关试排改动，保留原设计。待取得具体款式详情后再复核。"
        integration["option_hold"] = reason
        integration["gaps"].append(reason)


def validate(store,work,report):
    from . import m2_desktop_plan as plan
    refs = work.get("desktop_options",[])
    integration = report.get("integration") or {}
    records = integration.get("desktop_option_review",[])
    if (len(refs)!=len(records) or integration.get("option_hold")
            or any(r.get("option_proof")!=ref["option_proof"] or r["checked_revision"]!=report["revision"]
                   or ref["revision"]!=work["revision"] or not plan.live(store,ref)
                   or not work.get("desktop_requested") and _protected(report)!=ref["protected"]
                   or r.get("changed")!=_changed(ref,report,integration)
                   for ref,r in zip(refs,records))
            or not work.get("desktop_requested") and not any(r["changed"] for r in records)):
        raise ValueError("选项试排依据或检查结果已变化，保留原设计，请重新复核。")
