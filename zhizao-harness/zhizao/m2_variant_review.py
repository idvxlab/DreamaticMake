"""Compare public, settled sections locally before a visual agent finishes its read.

Never persist a sibling, manufacture a selection, or expose page text in the
model's structured prompt. Only the normal independent final read can bind a
selected option. An estimate of layout effort is not a hard specification.
"""
import re

from . import m2_fit, m2_visible_section, m2_visual_assessment as assessment


def _space(slot):
    if m2_fit._xyz(size:=slot.get("size")) and max(size)<=1e5:
        return "预留空间 "+" × ".join(f"{v:g}" for v in size)+" mm"


def _conflict(row,rules):
    return any(m2_fit._compare(rule,dict(value=row["mm"],unit="mm")) is False
               for rule in rules if rule["hard"] and rule["key"]==row["key"])


def _faces(slot,info):
    from . import m1_located, m1_mounting
    groups=m1_located.references(slot["part"],info)
    if slot.get("feature_links"):
        # A stale explicit link invalidates a scalar even if another peer
        # still has a unique face. Never collapse multiple groups to one.
        linked={r["key"] for r in m1_mounting.targets(slot,info)}
        groups=[r for r in groups if r["ambiguous"] or r["key"] in linked]
    return groups


def _mounts(groups,rules,*,panel=False):
    """Use the same STEP and hard-rule checks as the procurement sheet.

    Re-project all mating faces instead of trusting cached labels or a
    feature link that only selects one of several distinct surfaces.
    """
    from . import m1_mounting
    for key,name in m1_mounting.NAMES.items():
        matching=[r for r in groups if r["key"]==key]
        if not matching or not all(r["locatable"] and 0<r["mm"]<=1e5 for r in matching):
            continue
        if key=="shaft_diameter":
            name="安装外圆" if panel else "配合外圆直径"
        if len(matching)>1:
            yield "多处"+name+" "+"、".join(f"{r['mm']:g}" for r in matching[:6])+" mm，须分位置核对"
            continue
        mm=matching[0]["mm"]
        if _conflict(matching[0],rules):
            yield name+"与硬性要求冲突，按要求选款后调整安装设计"
        else:
            yield f"{name} {mm:g} mm"


def _included(info,groups):
    """Summarize only explicit pack members whose STEP fit with this item passed."""
    slot=info["slot"]
    owner=slot["part"]
    design=info.get("design") or {}
    slots=(design.get("layout") or {}).get("slots",[])
    ids=[s.get("part") for s in slots]
    bodies=[p.get("id") for p in design.get("parts",[])]
    if slot not in slots or ids.count(owner)!=1 or bodies.count(owner)!=1 or slot.get("included_with"):
        return
    peers={p for r in groups if r["locatable"] for p in r["peers"]}
    for i,member in enumerate((s for s in slots if s.get("included_with")==owner),1):
        pid=member.get("part")
        if not pid or pid not in peers or ids.count(pid)!=1 or bodies.count(pid)!=1:
            continue
        linked=_faces(member,info)
        if not any(owner in r["peers"] and r["locatable"] for r in linked):
            continue
        # No model-generated part names, notes or IDs in the visual prompt.
        details=[_space(member),*_mounts(linked,[])]
        yield f"随附件 {i}（核对套餐，尺寸可调整） · "+"，".join(v for v in details if v)


def _supply_sizes(ctx,item):
    """A consumable without a CAD ID may have only provisional dimensions.

    Accept stand-alone, explicit dimensions, not a measurement mentioned
    in an assembly note. Neither the original text nor a selector is shared.
    """
    from . import m2_requirements as req
    if not item or item.get("part") or ctx.get("installation"):
        return []
    sizes={}
    flats=set()
    rules=ctx.get("requirements",[])
    for spec in item.get("specs",[]):
        if spec.get("basis")!="assumption":
            continue
        text=req._clean(spec.get("value",""))
        # An across-flats size is neither an inside nor an outside diameter.
        if m:=re.fullmatch(r"六角对边\s*(?:=|为)?\s*(\d{1,4}(?:\.\d{1,4})?)\s*(?:mm|毫米)",text,re.I):
            flats.add(float(m[1]))
            continue
        if not re.fullmatch(r"(?:[长宽厚高]度?|外径|(?:贯通)?内径)"
                            r"\s*(?:=|为|至少|不超过|≥|≤)?\s*\d{1,6}(?:\.\d{1,6})?\s*(?:mm|毫米|cm|厘米)",text,re.I):
            continue
        for key,op,num in req._dimensions(text):
            if not (key in ("length","width","thickness","height","diameter","bore") and
                    0<num<=1e5 and op in req._SIGN):
                continue
            same=[r for r in rules if r["key"]==key]
            if (len(same)==1 and not same[0]["hard"] and same[0]["unit"]=="mm" and
                    same[0]["op"]==op and same[0]["value"]==num):
                sizes[key]=f"设计假设（可调整） · {req._NAMES[key]}{req._SIGN[op]}{num:g} mm"
    if len(flats)==1 and (mm:=next(iter(flats)))>0 and not any(
            "对边" in r.get("label","") and r["hard"] for r in rules):
        sizes["hex"]=f"设计假设（可调整） · 六角对边 {mm:g} mm"
    return list(sizes.values())


def _current_reference(ctx,item):
    """Report a circuit budget and explicit load estimates, never seller facts.

    Do not merge a locked-rotor test into the drive's estimated peak, even
    when both happen to have the same number. Never forward free-form notes.
    """
    from . import m2_requirements as req
    rules=ctx.get("requirements",[])
    hard={r["key"] for r in rules if r.get("hard")}
    rails={r["value"] for r in rules if r.get("hard") and r["key"]=="voltage" and r.get("op")=="="}
    if budget:=req.current_budget(ctx):
        voltage,continuous,peak=budget
        if not rails or rails=={voltage}:
            amounts=[]
            if continuous and "operating_current" not in hard:
                amounts.append(f"持续 {continuous:g} A")
            if "peak_current" not in hard:
                amounts.append(f"峰值 {peak:g} A")
            if amounts:
                yield f"本版电流预算（可调整） · {voltage:g} V 下"+"、".join(amounts)+"，按同款同工况复核"
    if not item or (item.get("part") or "")!=(ctx.get("part") or ""):
        return
    advice={}
    for spec in item.get("specs",[]):
        text=req._clean(spec.get("value"))
        if (not req.provisional_current(spec) or req._SENSITIVE.search(text) or
                re.search("不要求|不限|不需要|不必|不要|排除|实测|量得",text)):
            continue
        fields=list(req._dimensions(req.budget_text(text)))
        currents=[(key,op,value) for key,op,value in fields if key in req._BUDGET_CURRENT_KEYS]
        supply=[value for key,op,value in fields if key=="voltage" and op=="="]
        if len(currents)!=1 or len(supply)>1 or len(fields)!=len(currents)+len(supply):
            continue
        key,op,value=currents[0]
        if key in hard or not 0<value<1e5 or supply and (not 0<supply[0]<1e5 or rails and set(supply)!=rails):
            continue
        if not any(r["key"]==key and r.get("basis")=="assumption" and r["op"]==op
                   and r["value"]==round(value,7) for r in rules):
            continue
        qualifier=f"{supply[0]:g} V 下" if supply else ""
        advice.setdefault(key,set()).add(f"{qualifier}{req._NAMES[key]}{req._SIGN[op]}{value:g} A")
    for values in advice.values():
        if len(values)==1:
            yield "设计假设（可调整） · "+next(iter(values))


def reference(ctx,*,item=None):
    """Bounded references for the model only. Never included in the marketplace query."""
    from . import m2_control_fit, m2_panel_fit, m6_drive_load
    from . import m2_plug_fit, m2_power_output
    notes=[pairing] if (pairing:=m2_power_output.reference(ctx)) else []
    if note:=m2_plug_fit.reference(ctx):
        return [note,*_current_reference(ctx,item)]
    if stock:=ctx.get("sheet_stock"):
        from . import m2_sheet_fit
        return m2_sheet_fit.reference(stock)
    info=ctx.get("installation") or {}
    slot=info.get("slot") or {}
    if not ctx.get("part"):
        return [*notes,*_supply_sizes(ctx,item),*_current_reference(ctx,item)]
    if not slot:
        return [*notes,*_current_reference(ctx,item)]
    if ctx["part"]!=slot.get("part"):
        return []
    if size:=_space(slot):
        notes.append(size)
    groups=_faces(slot,info)
    panel=m2_panel_fit.reference(ctx)
    rules=ctx.get("requirements",[])
    if (thread:=m2_panel_fit.thread_reference(ctx)) and any(
            r["key"]=="mount_thread_nominal" and r["basis"]=="assumption" for r in rules):
        notes.append("设计假设（可调整） · 安装螺纹 "+m2_panel_fit.designation(thread))
    notes.extend(_mounts(groups,rules,panel=bool(panel and "barrel" in panel)))
    if panel:
        for key,title in (("cutout","面板开孔"),("panel_thickness","夹持厚度")):
            if key in panel:
                notes.append(f"{title} {panel[key]:g} mm")
    if target:=m2_control_fit.reference(ctx):
        if "drive" in target:
            hz,low,high=target["drive"]
            notes.extend([f"舵机帧频 {hz:g} Hz",f"控制脉宽 {low:g}–{high:g} μs"])
            if speed:=m6_drive_load.screen(info["design"],ctx["part"]):
                notes.append(speed)
        else:
            for pin,kind in target["pins"][:8]:
                notes.append(f"GPIO{pin} "+{"gpio_pwm":"PWM 输出","gpio_input":"输入","gpio_output":"输出"}[kind])
            from . import m2_pin_functions
            notes.extend(m2_pin_functions.descriptions(target))
            if target["terminal"]:
                v=target["voltage"]
                notes.append(target["terminal"].upper()+" 供电"+(f" {v:g} V" if v else ""))
    if groups:
        notes.extend(_included(info,[r for r in groups if not _conflict(r,rules)]))
    notes.extend(_current_reference(ctx,item))
    return notes


def bound_section(detail):
    """Recover only the specific technical section saved by a confirmed formal study."""
    from . import m2_study
    proof=detail.get("section") or {}
    sku=detail.get("sku_review") or {}
    selected=detail.get("selected")
    rows=detail.get("parameters")
    if not isinstance(proof,dict) or not isinstance(sku,dict):
        return
    heading=proof.get("heading")
    if (not selected or detail.get("stale") or detail.get("search_expired")
            or not detail.get("version")
            or not isinstance(detail.get("selection"),dict) or detail["selection"].get("requested")!=selected
            or proof.get("variant")!=selected or not re.fullmatch("[a-f0-9]{64}",str(proof.get("table_digest","")))
            or not isinstance(rows,list) or len(rows)!=proof.get("rows") or not 1<=len(rows)<=32
            or not all(m2_visible_section._public(s,180) and m2_visible_section._FIELD.fullmatch(s) for s in rows)
            or not m2_visible_section._public(heading,130) or sku.get("status")!="confirmed"
            or not m2_study._sku_readback(dict(sku={k:sku[k] for k in ("status","groups","actions") if k in sku},
                                               selected=selected,options=detail.get("options")))
            or len(sku["groups"])!=1 or m2_visible_section._matches(heading,detail["options"])!=[selected]):
        return
    return dict(heading=heading,variant=selected,quotes=list(rows))


def _observed(evidence,ctx,rules,*,drive=None):
    claims,_,dims,disputed=assessment._section(evidence,ctx)
    covered=set()
    conflicts=set()
    for rule in rules:
        rows=claims.get(rule["key"],[])
        if not rows:
            continue
        first=rows[0][2]
        if first is None or any(claim!=first for _,_,claim in rows):
            continue
        result=m2_fit._compare(rule,first)
        if result is not None:
            covered.add(rule["label"])
            if not result:
                conflicts.add(rule["label"])
    warnings=set()
    from . import m2_power_output
    if m2_power_output.direct(ctx,[c for _,_,c in claims.get("output_current",[])]) is False:
        warnings.add("power_lead")
    if disputed or assessment.reservation(dims,ctx)=="oversize":
        warnings.add("envelope")
    for item in assessment.design_reviews(evidence,ctx):
        if item["status"]=="resize":
            warnings.add(item["area"])
        if item["area"]=="control":
            for s in item["signals"]:
                if s["kind"]=="servo_scale":
                    # Keep the linear estimate separate from a rated travel
                    # conflict. It can guide another look, never reject a SKU.
                    if not s["low_deg"]<=s["target_deg"]<=s["high_deg"]:
                        warnings.add("servo_scale")
                    if drive is not None:
                        drive["servo_scale"]=True
                if s["kind"]=="servo_speed":
                    if s["comparison"]=="slow":
                        warnings.add("servo_speed")
                    elif s["comparison"]=="other_voltage":
                        warnings.add("servo_conditions")
                    if drive is not None:
                        drive["speed"]=s["comparison"]
                if (drive is not None and s["kind"] in ("servo_frame","servo_pulse")
                        and s["status"]=="check" and "min" in s):
                    drive[s["kind"]]=True
    return covered,conflicts,warnings


def selection_key(table,variant):
    """Local, ephemeral comparison key. Only call after validating the full table."""
    from .m1_rules import digest
    return digest([table["link"],table["title"].removesuffix(table["selected"]),
                   table["options"],table["sections"],variant])


def screen(table,platform,ctx,constraints,*,improvements=None):
    """A better option must actually address every known contradiction.

    A missing parameter is never an improvement. The model locates controls
    using its screenshot. No DOM positions, SKUs, raw claims or URLs are sent.
    """
    profiles=m2_visible_section._extract(table,platform,comparison=True)
    if not profiles:
        return
    rules=[r for r in ctx["requirements"] if r["hard"] and r["kind"]!="context"]
    pairs=set(assessment._intervals(rules))
    rules=[dict(r,required_interval=True) if r["key"] in pairs and r["op"] in (">=","<=")
           else r for r in rules]
    current=next(p for p in profiles if p["variant"]==table["selected"])
    drive={}
    covered,failed,risks=_observed(current,ctx,rules,drive=drive)
    if not failed and not risks:
        return
    from . import m2_control_fit
    pin_ok,pin_conflicts=m2_control_fit.pin_coverage(current,ctx)
    alternatives=0
    compatible=[]
    fallback=[]
    if (failed or risks.intersection({"plug","power_lead","servo_speed","servo_conditions","servo_scale"}) or pin_conflicts) and failed.issubset(set(constraints)):
        for entry in profiles:
            if entry is current:
                continue
            other_drive={}
            present,other_failed,other_risks=_observed(entry,ctx,rules,drive=other_drive)
            # A blank speed field or a rating at a different voltage cannot
            # resolve the current risk. Preserve frame, pulse and the ability
            # to compare commanded travel even without a speed rating.
            if drive.get("speed") in ("slow","margin","screen_only","other_voltage") and (
                    other_drive.get("speed") not in ("margin","screen_only")):
                continue
            if any(k not in other_drive for k in drive if k!="speed"):
                continue
            if pin_ok or pin_conflicts:
                supported,_=m2_control_fit.pin_coverage(entry,ctx)
                if not (pin_ok | pin_conflicts)<=supported:
                    continue
            if ctx.get("plug_trial"):
                from . import m2_plug_fit
                section=m2_plug_fit.review(entry,ctx)
                if (not section or section["status"]!="check" or not section["signals"]
                        or not m2_plug_fit.compatible(current,entry,ctx)):
                    continue
            if not other_failed and not other_risks-{"power_lead"} and covered<=present:
                (fallback if "power_lead" in other_risks else compatible).append(entry)
        # A different connector can remain a candidate for a revised lead.
        # It does not fix the current bill's fixed plug. A provisional plug
        # must never exclude an otherwise viable alternative.
        if not compatible and failed and not (ctx.get("power_pair") or {}).get("fixed"):
            compatible=fallback
        alternatives=len(compatible)
        if improvements is not None:
            improvements.update(selection_key(table,e["variant"]) for e in compatible)
    if not alternatives and not (ctx.get("power_pair") or {}).get("fixed"):
        risks.discard("power_lead")
    if not alternatives:
        risks.discard("servo_conditions")
        risks.discard("servo_scale")
    labelled=[label for label in constraints if label in failed]
    if labelled or risks:
        return dict(conflicts=labelled[:8],alternatives=alternatives,layout_or_control=sorted(risks))
