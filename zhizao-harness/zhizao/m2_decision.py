"""Action-specific engineering advice. A recommendation never grants an operation.

Only observations bound by the host to one current variant enter the comparison.
Keep comparison results intact so neither a merchant claim nor a provisional
design decision can become a measurement, purchase authorization or release.
"""
from __future__ import annotations

import re

from . import m2_requirements as req


def _quotes(rows, variant):
    if isinstance(rows, dict):
        rows = (dict(field=k, value=v) for k, v in rows.items())
    elif not isinstance(rows, (list, tuple)):
        return []
    quotes = []
    for row in rows:
        if (not isinstance(row, dict) or row.get("scope", "variant") != "variant"
                or req._clean(row.get("variant", variant)) != variant):
            continue
        field = req._clean(row.get("field"))
        value = row.get("value")
        value = str(value) if type(value) in (int, float) else req._clean(value)
        if not field or not value or len(field) > 100 or len(value) > 400 or ":" in field or "=" in field:
            continue
        if req._SENSITIVE.search(field + " " + value) or field in {"标题", "商品标题", "搜索词", "款式名"}:
            continue
        quotes.append(f"{field}：{value}")
    return quotes


def _design_reference(ctx, evidence):
    """A useful dimension on an unconstrained supply is a trial input only.

    Do not turn a product's model name, unit count, mass, publication title
    or unrelated rating into applicable evidence. A stated constraint always
    goes through the normal comparison. No implied connector or electrical fit.
    """
    from .m2_desktop_review import column_matches
    from .m2_desktop_views import canonical
    link=evidence.get("link")
    if (ctx.get("requirements") or ctx.get("part") or ctx.get("interface")
            or not isinstance(link,str) or not link
            or not any(canonical(link,site)==link for site in ("JD","Taobao"))
            or not column_matches(evidence["heading"],evidence["variant"])):
        return
    claims={}
    for quote in evidence["quotes"]:
        name,value=(s.strip().casefold() for s in req._clean(quote).split(":",1))
        kind=req.normalize_name(name)
        if name in ("线长","引线长","引线长度","线缆长度","导线长度","电缆长度","cable length","wire length"):
            kind="wire_length"
        if kind in ("length","width","thickness","diameter","bore","pin_pitch","pitch","wire_length"):
            match=re.fullmatch(r"(\d{1,6}(?:\.\d{1,5})?)\s*(mm|毫米|cm|厘米|m|米)",value)
            if not match or float(match[1])<=0:
                return
            scale={"mm":1,"毫米":1,"cm":10,"厘米":10,"m":1000,"米":1000}[match[2]]
            measure=round(float(match[1])*scale,5)
        elif kind in ("contact_count","conductor_count","port_count"):
            match=re.fullmatch(r"([1-9]\d{0,2})\s*(?:针|芯|孔|位|极|pin|p)?",value)
            if not match:
                return
            measure=int(match[1])
        else:
            continue
        if kind in claims and claims[kind][0]!=measure:
            return
        claims[kind]=(measure,quote)
    return next((pair[1] for pair in claims.values()),None)


def _explicit_capabilities(ctx,evidence,review):
    """Recognise literal connection forms, never arbitrary free-text capabilities."""
    from .m2_desktop_review import column_matches
    if not column_matches(evidence["heading"],evidence["variant"]):
        return
    for rule in ctx["requirements"]:
        key=rule["key"]
        if (not key.startswith("spec:") or not rule["hard"] or rule.get("kind")!="capability"
                or rule.get("value")!=key[5:]
                or not re.fullmatch(r"[一二三四五六七八九十多]{1,3}进[一二三四五六七八九十多]{1,3}出|"
                                    r"(?:螺钉|螺丝|卡扣|导轨|面板|法兰|侧面|底部|夹持|插拔|压接|焊接|直插|弯插)"
                                    r"(?:式)?(?:安装|固定|连接|出线|接线|端子|接头)",key[5:])):
            continue
        prop=key[5:]
        matches=[]
        forms={}
        for n,quote in enumerate(evidence["quotes"],1):
            label,value=(s.strip() for s in req._clean(quote).split(":",1))
            if label==prop and value in ("有","无","是","否","支持","不支持"):
                matches.append((n,quote,value in ("有","是","支持")))
            elif label in ("接线方式","连接方式","接线形式","接口形式","触点形式","安装方式","结构形式"):
                forms.setdefault(label,set()).add(value)
                if value==prop:
                    matches.append((n,quote,True))
        if not matches:
            continue
        for check in review["checks"]:
            if check["key"]!=key or check["status"]!="unknown" or check.get("source") or check.get("comparison"):
                continue
            states={m[2] for m in matches}
            conflict=any(prop in values and len(values)>1 for values in forms.values())
            status="conflict" if conflict or len(states)>1 else ("merchant" if True in states else "fail")
            check.update(comparison=status,source=f"商家参数 · {evidence['heading']} · 第{matches[0][0]}行",
                         evidence="、".join(m[1] for m in matches),quotes=[m[1] for m in matches])


def from_rows(ctx, *, variant, rows, link="", heading="", identity_confirmed=True, fresh=True):
    """Desktop adapter. Call only with same-variant public detail rows, never a title."""
    from . import m2_fit, m2_visual_assessment
    variant = req._clean(variant)
    scoped = isinstance(ctx, dict) and isinstance(ctx.get("requirements"), list)
    if not scoped:
        ctx = {"requirements": []}
    valid = bool(scoped and variant and identity_confirmed is True and fresh is True)
    evidence = dict(variant=variant, heading=req._clean(heading) or variant, link=link,
                    quotes=_quotes(rows, variant) if valid else [])
    observation = {}
    # A desktop readback does not establish there is only one SKU. Reuse a
    # measurement only when the operator tied it to this exact URL and option.
    detail = dict(selected=variant, options=[], fields=[], unknown=[])
    facts = m2_fit._operator(ctx.get("interface") or {}, dict(url=link, detail=detail), variant) if valid and link else []
    review = m2_visual_assessment.assess(evidence, ctx, facts=facts, observation=observation)
    if valid and req._clean(heading):
        _explicit_capabilities(ctx,evidence,review)
        if reference:=_design_reference(ctx,evidence):
            observation["design_reference"]=reference
    review["decision"] = evaluate(ctx, review, variant=variant, link=link,
                                  identity_confirmed=valid, fresh=fresh, observation=observation)
    return review


def _constraints(ctx, review, section):
    checks = {(c["key"], c["label"]): c for c in review["checks"]}
    # A scoped manufacturer comparison can settle a merchant-only observation.
    # A catalog lead, adjacent SKU or historical reading cannot.
    if review.get("technical"):
        from .m2_visual_catalog import scoped_checks
        for status in ("pass", "fail"):
            checks.update({(c["key"], c["label"]): c for c in scoped_checks(review, status)})
    for c in section.get("checks", []):
        key = c["key"], c["label"]
        old = checks.get(key, {})
        if c.get("comparison") == "conflict" or (old.get("status") == "unknown" and not old.get("comparison")):
            checks[key] = c
    for rule in ctx["requirements"]:
        key = rule["key"]
        item = checks.get((key, rule["label"]), {})
        scope = req.decision_scope(rule)
        state = item.get("comparison", item.get("status", "unknown"))
        if state == "merchant" and item.get("source") == "所选款式标注":
            state = "unknown"
        if rule["kind"] == "context" or scope["origin"] == "assumption":
            state = "reference"
        if rule.get("magnetic_action"):
            affects = ["assembly", "power"]
            remedy = "断电用通断档测这对触点，磁铁靠近应导通、远离应断开，再复核安装间隙。"
        elif key in ("servo_travel", "angle"):
            affects = ["assembly"]
            remedy = "先保留行程余量，试装后复核可用行程、限位和运动干涉。"
        elif key == "position_control":
            affects = ["assembly", "power"]
            remedy = "核对控制模式，试机时验证能否到达并保持目标位置。"
        elif key == "logic_voltage":
            affects = ["power"]
            remedy = "核对控制输入的高低电平阈值，供电电压不能代替信号电平。"
        elif key == "terminal_voltage":
            affects = ["power"]
            remedy = "查同款接线图，确认哪一个端子允许接入这路电源，再核对极性和保护。"
        elif key == "micropython":
            affects = ["design"]
            remedy = ("查同款固件支持清单，核对程序能否运行。" if scope["origin"] != "adjustable" else
                      "核对板卡支持的开发环境，必要时移植程序并重新编译测试。")
        elif key in ("button_input", "servo_signal"):
            affects = ["design", "power"]
            remedy = ("查引脚图，核对开关输入、上下拉和电平，再同步接线与程序。" if key == "button_input" else
                      "查引脚图和定时器资料，复核控制脉冲频率、脉宽和电平，再同步接线与程序。")
        elif scope["safety"]:
            affects = ["power"]
            remedy = "复核电压、极性、供电余量和过流保护，按实际负载验证。"
        elif scope["geometry"]:
            affects = ["fabrication"]
            remedy = "先做可调安装位或试样，核实基准和间隙后再定孔。"
        else:
            affects = ["assembly"]
            remedy = "核对同款接口和配件，装配前试接。"
        if rule["hard"] and scope["origin"] in ("fixed", "design"):
            affects.append("purchase")
        yield dict(key=key, label=rule["label"], basis=rule.get("basis"), hard=rule["hard"],
                   source=rule.get("source", ""), status=state, evidence=item.get("evidence", ""),
                   recheck_after_change=bool(rule.get("recheck_after_change") and scope["origin"]=="adjustable"),
                   evidence_source=item.get("source", ""), affects=affects, remedy=remedy, **scope)


def preference(decision):
    """Order equally applicable candidates by how many relevant constraints have support."""
    rank = {"reject": 0, "hold": 1, "revise": 2, "conditional": 3, "recommend": 4}
    return (rank[decision["status"]], sum(c["status"] == "pass" for c in decision["constraints"]),
            sum(c["status"] == "merchant" for c in decision["constraints"]))


def evaluate(ctx, review, *, variant, link="", identity_confirmed=True, fresh=True,
             section=None, revision=None, version=None, observation=None):
    """Derive current advice from a comparison, without editing the source review."""
    section = section or {}
    observation = observation or {}
    constraints = list(_constraints(ctx, review, section))
    active = [c for c in constraints if c["status"] != "reference"]
    failed = [c for c in active if c["status"] == "fail"]
    recheck = [dict(key=c["key"], label=c["label"]) for c in failed if c["recheck_after_change"]]
    hard_fail = [c for c in failed if c["origin"] != "adjustable"]
    supported = [c for c in active if c["status"] in ("merchant", "pass")]
    missing = [c for c in active if c["status"] == "unknown"]
    reservation = review.get("reservation_check") or section.get("reservation_check")
    conflict = (reservation == "source_conflict" or (review.get("technical") or {}).get("status") == "conflict"
                or any(c["status"] == "conflict" for c in active)
                or any("冲突" in gap for gap in review.get("gaps", [])))
    resizing = (reservation == "oversize" or review.get("mounting_conflicts") or ctx.get("failed_checks")
                or any(d["status"] == "resize" for d in review.get("design_reviews", [])))
    power = bool(ctx.get("power_pair") or observation.get("electrical") or review.get("power_check") or section.get("power_check")
                 or any(c["safety"] or c["key"] in ("servo_travel", "position_control", "micropython",
                                                   "servo_signal", "button_input") for c in constraints))
    functional = [c for c in supported if not (c["key"].startswith("spec:") and req.color_name(c["key"][5:]))]
    reference = observation.get("design_reference")
    screen = observation.get("supply_screen")
    if screen and not any(c["key"] == screen["key"] and c["basis"] == "design" for c in missing):
        screen = None
    has_evidence = bool(functional or reference or screen or observation.get("envelope_mm") or reservation in ("oversize", "orientation_check")
                        or review.get("dimensions") or review.get("features"))
    if fresh is not True or review["status"] == "pending":
        status, reason, action = "hold", "需要更新当前款式的资料。", "重新读取同款详情。"
    elif identity_confirmed is not True or not variant:
        status, reason, action = "hold", "还没有确认具体款式。", "先核对选中状态和对应参数。"
    elif conflict:
        status, reason, action = "hold", "同款资料有矛盾，暂缓采用。", "核对版本、测量基准和工况，再作比较。"
    elif hard_fail or (review["status"] == "mismatch" and not failed):
        name = hard_fail[0]["label"] if hard_fail else "当前要求"
        status, reason, action = "reject", f"不符合{name}。", "保留现有要求，继续比较其他款式。"
    elif not has_evidence:
        status, reason, action = "hold", "没有足够的同款参数。", "继续查阅对应款式的规格表或尺寸图。"
    elif resizing or failed:
        status, reason = "revise", "可作为首版参考，需要调整设计。"
        if recheck:
            reason = "与试排条件“" + "、".join(c["label"] for c in recheck) + "”不符，不能直接采用。"
            action = "保留用户要求，调整方案后重新核对同款参数。"
            if any(c["safety"] for c in failed):
                action += "重算供电、带载余量和信号电平，复查接线与保护。"
            if any(c["key"]=="servo_travel" for c in recheck):
                action += "保留目标动作，重算传动和限位，复查全行程干涉。"
            if resizing:
                action += "调整预留和安装方向，复查配合与干涉。"
        elif any(d.get("area") == "control" and d.get("status") == "resize"
                 for d in review.get("design_reviews", [])):
            action = "按板卡和驱动件资料重排信号引脚或供电路径，同步修改接线和程序并复查。"
            if reservation == "oversize" or review.get("mounting_conflicts") or ctx.get("failed_checks"):
                action += "同时复核预留、配合与干涉。"
        elif resizing:
            action = "调整预留和安装方向，复查配合、运动空间及干涉。"
        elif failed[0]["safety"]:
            action = "重算供电预算和保护条件，不能沿用原供电方案。"
        elif any(c["key"]=="micropython" for c in failed):
            action = "改用板卡支持的控制程序，重新核对电平、引脚和下载口，编译并验证动作。"
        else:
            action = "调整接线或连接件方案，复核装配条件。"
    elif reference and not active:
        status,reason,action=("conditional",f"同款标注「{reference}」，可用于方案试排，未核实接口配合。",
                              "先依据该标注安排位置或走线，再核对实物接口、长度和安装方式。")
    elif screen:
        status = "conditional"
        reason = (f"同款输入范围 {screen['min_v']:g}–{screen['max_v']:g} V 包含试排电压 "
                  f"{screen['rail_v']:g} V。仅供试排，接线与信号电平待核。")
        action = "先做可调布局。按同款资料确认供电入口和信号电平，再确定接线。"
    elif review["status"] == "verified" and not missing:
        status, reason, action = "recommend", "已核对当前硬性规格，可用于本版设计。", "按同款资料复查实际装配。"
    else:
        status = "conditional"
        reason = (f"同款资料支持「{supported[0]['label']}」，可先按这款设计。" if supported else
                  "这款的外形尺寸可用于首版试排，方向和安装接口待核实。")
        action = ("先预留可调安装位，按同款尺寸图复查方向和孔位。" if reservation or ctx.get("part") or observation.get("envelope_mm")
                  else "按已知规格继续设计，保留待核实项。")

    recommended = status in ("conditional", "revise", "recommend")
    actions = [action]
    if recommended:
        missing_keys = {c["key"] for c in missing}
        if missing_keys & {"button_input", "servo_signal", "micropython"}:
            actions.append("依据板卡资料核对程序环境和可用引脚。未指定的引脚可重排，接线和程序须同步复查。")
        if (nominal := observation.get("nominal_rotation")) and missing_keys & {"servo_travel","position_control","angle"}:
            message = nominal["description"] + "，仅供参考。"
            travel = next((r for r in ctx["requirements"] if r["key"] == "servo_travel"
                           and r["hard"] and r.get("op") == ">=" and "servo_travel" in missing_keys), None)
            if "position_control" in missing_keys:
                message += "还需确认能否定位并保持。"
            if travel:
                message += f"试装后验证带载可控行程能否达到 {travel['value']:g}°，再校准限位。"
            actions.append(message)
        if ctx.get("travel_pending"):
            actions.append("先保留行程余量，试装后校准限位并复查运动干涉。")
        if any(c["geometry"] and c["key"] not in ("angle", "servo_travel") for c in missing):
            actions.append("未定孔位先做试样，实测后再加工固定接口。")
        if power:
            logic = next((r for r in ctx["requirements"] if r["key"] == "logic_voltage" and
                          r.get("op") == "=" and r["hard"] and "logic_voltage" in missing_keys), None)
            signal = f"另核控制输入是否支持 {logic['value']:g} V 信号。" if logic else ""
            actions.append("通电前复核电压、极性、带载供电余量和过流保护。" + signal)
    stages = {name: dict(status="hold", reason=reason) for name in ("design", "fabrication", "purchase")}
    if recommended:
        stages["design"] = dict(status="continue" if status == "recommend" else "conditional", reason=action)
        uncertain_fit = (reference or screen or resizing or reservation or observation.get("envelope_mm") or review.get("installation_gaps") or ctx.get("travel_pending")
                         or any(c["geometry"] and c["status"] != "pass" for c in active))
        stages["fabrication"] = (dict(status="conditional", reason="可做试样，最终配合面和孔位待核实。")
                                 if uncertain_fit or ctx.get("part") and not review.get("dimensions")
                                 else dict(status="continue", reason="本次选型未新增加工限制，仍须按图纸和加工检查执行。"))
        from .m2_supply import domestic
        if status == "recommend" and domestic(link):
            stages["purchase"] = dict(status="conditional", reason="已匹配大陆平台商品页，包装、价格、库存及配送仍待核实。购买需另行授权。")
        elif status == "recommend":
            stages["purchase"] = dict(status="hold", reason="仅作工程参考，尚未核实大陆平台上的对应款式。")
        else:
            stages["purchase"] = dict(status="hold", reason="仅作设计参考，购买前核对同款关键要求和调整结果。")
    stages["power"] = (dict(status="hold", reason="通电须另行验证供电、接线、带载余量和保护。")
                       if power or reference else dict(status="not_applicable", reason="本次没有可判定的供电要求。"))
    stages["release"] = dict(status="hold", reason="还需独立完成生成、装配与工程检查。")
    if status=="revise" and recheck:
        stages["fabrication"] = dict(status="hold", reason="先消除当前设计冲突并重新检查。")
    result = dict(status=status, recommended=recommended, summary=reason, next=action,
                design_only=status in ("conditional","revise"), requirements_verified=status=="recommend",
                actions=actions, stages=stages, constraints=constraints, part=ctx.get("part"),
                revision=revision if revision is not None else ctx.get("revision"), version=version,
                variant=variant, link=link)
    if status=="revise" and recheck:
        result["required_recheck"]=recheck
    if missing:
        result["pending_checks"] = [{k:c[k] for k in ("key","label","origin","affects","remedy")} for c in missing]
    if recommended and screen:
        result["supply_screen"] = screen
    if recommended and observation.get("envelope_mm"):
        result["layout_estimate"] = dict(basis="merchant", unordered_edges_mm=observation["envelope_mm"],
                                         scope="仅供试排，轴向、安装耳与出线空间待核实。")
    if observation.get("nominal_rotation") and identity_confirmed and fresh:
        result["nominal_rotation"] = observation["nominal_rotation"]
    return result
