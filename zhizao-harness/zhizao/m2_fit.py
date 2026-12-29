"""Compare requirements with exact-variant evidence. No page text can authorize a design edit."""
import math
import re
import unicodedata

from . import m2_interfaces, m2_packs, m2_requirements, m2_usb, m2_plug_fit, m2_plug_fields, m2_control_fit
from . import m2_dimension_scope as dimension_scope
from .m1_rules import digest


def inputs(store,active,work,items,requests=None):
    """Local context only. The browser sees a public query, never this object."""
    design=work.get("draft") or active.get("design") or {}
    if layout:=work.get("layout") or active.get("integration",{}).get("layout"):
        design={**design,"layout":layout}
    checks=active.get("checks",[])
    measured=active.get("measurements",{})
    if work.get("draft"):
        # STEP and mating checks must come from one build, never two observations.
        last=next((o for o in reversed(work.get("observations",[]))
                   if any(k in o for k in ("measurements","checks","error"))),{})
        checks=last.get("checks",[])
        measured=last.get("measurements",{}) if work.get("ready") and not last.get("error") else {}
    same_layout=not work.get("layout") or work["layout"]==(active.get("integration") or {}).get("layout")
    trial=None
    if (not work.get("draft") and same_layout and active.get("passage_checks")
            and getattr(getattr(store,"base",None),"name",None)==active.get("project")):
        trial=m2_plug_fit.bind(active,items)
    return dict(items=items,design=design,checks=checks,readback=measured,
                _plug_trial=trial,
                interfaces=m2_interfaces.resolve(store,work,active),
                requests=requests if requests is not None else work.get("requests",[]))


def project_inputs(store,state,active,record):
    from . import m2_order
    work=state.get("work") or {}
    if "revision" not in work or not m2_order.link(dict(work),record):
        work={}
    requests=list(work.get("requests") or [])
    entries=state.get("entries",[])
    saved=[entries[i].get("text","") for i in record.get("source_entries",[])
           if type(i) is int and 0<=i<len(entries) and entries[i].get("role")=="user"]
    requests=list(dict.fromkeys([*saved,*requests]))
    entry=record.get("entry")
    if not requests and isinstance(entry,int) and 0<entry<=len(entries) and entries[entry-1].get("role")=="user":
        requests.append(entries[entry-1].get("text",""))
    values=inputs(store,active,work,record["items"],requests)
    if state.get("revision")!=record.get("revision") or state.get("revision")!=active.get("revision"):
        values["_plug_trial"]=None
        values["_stale_power_bill"]=True
    return values


def context(item,values):
    from . import m2_power_output
    ctx=m2_requirements.build(item,**{k:v for k,v in values.items() if k not in ("_usb_review","_plug_trial","_stale_power_bill")})
    if not values.get("_stale_power_bill") and (pair:=m2_power_output.pairing(item,values["items"],values["design"])):
        ctx["power_pair"]=pair
    if ctx.get("usb_link"):
        m2_usb.attach(ctx,values,measured_interface)
        trial=values.get("_plug_trial")
        link=ctx["usb_link"]
        if trial and link["role"]=="cable" and link["board"]==trial["board"]:
            current=values["items"][trial["line"]-1]
            if all(item.get(k)==current.get(k) for k in ("part","name","quantity","detail")):
                ctx["plug_trial"]=trial
                link["passage_basis"]=trial["basis"]
    ctx["quantity"]=item.get("quantity")
    part=item.get("part")
    ctx["part"]=part
    ctx["interface"]=values["interfaces"].get(part,{}) if part else {}
    ctx["has_design"]=bool(values["design"].get("parts"))
    slot=next((s for s in (values["design"].get("layout") or {}).get("slots",[])
               if part and part==s.get("part")),None)
    if slot:
        ctx["installation"]=dict(slot=slot,design=values["design"],checks=values.get("checks",[]),
                                 measurements=values.get("readback",{}))
        if notes:=_mounting_notes(ctx):
            ctx["mounting"]=notes
    ctx["requests"]=values["requests"]
    from . import m2_sheet_fit
    if sheet:=m2_sheet_fit.prepare(item,ctx):
        ctx["sheet_stock"]=sheet
    ctx["failed_checks"]=[str(c.get("id","装配检查"))[:70] for c in values["checks"]
                          if isinstance(c,dict) and (c.get("status") in ("fail","failed") or c.get("pass") is False)
                          and part and part in (c.get("parts") or c.get("reads") or [])]
    return ctx


def _mounting_notes(ctx):
    """Local, advisory STEP readback. Keep it out of search terms and the evidence engine."""
    from . import m1_mounting
    info=ctx["installation"]
    by_key={}
    for row in m1_mounting.targets(info["slot"],info):
        by_key.setdefault(row["key"],[]).append(row["mm"])
    notes=[]
    for key,values in by_key.items():
        # A shaft_fit can also represent the mounting barrel of a panel switch.
        label="配合外圆直径" if key=="shaft_diameter" else m1_mounting.NAMES[key]
        rules=[r for r in ctx["requirements"] if r["key"]==key and r["hard"]]
        if len(values)>1:
            sizes="、".join(f"{v:g}" for v in values)
            if len(sizes)>64:
                sizes=""
            notes.append(f"多处{label}"+(f" {sizes} mm" if sizes else "")+"，须对图分清位置")
        elif any(_compare(r,dict(value=values[0],unit="mm")) is False for r in rules):
            notes.append(f"{label}与硬性要求冲突，按要求选款后调整安装设计")
        else:
            notes.append(f"{label} {values[0]:g} mm")
    return notes


def mounting_note(ctx):
    if note:=m2_plug_fit.reference(ctx):
        return note
    from . import m2_control_fit, m2_pin_functions
    notes=[]
    if ctx.get("mounting"):
        notes.append("当前模型参考（可调整） · "+"、".join(ctx["mounting"]))
    functions=list(m2_pin_functions.descriptions(m2_control_fit.reference(ctx) or {}))
    if functions:
        notes.append("程序引脚要求 · "+"，".join(functions)+"。换脚时同步复核接线和程序")
    return "。".join(notes)


def _screw_search(item,ctx):
    """Find a shelf size first. Keep head and driver checks in the variant review."""
    name=item.get("name","")
    if (item.get("specified") or not (ctx.get("processing") or ctx.get("stock_limits")) or
            not re.search(r"螺钉|螺丝|螺栓",name)):
        return
    rules=[r for r in ctx.get("requirements",[]) if r.get("hard")]
    if not any(r["key"] in ("head_diameter","head_height") for r in rules):
        return
    dims=[]
    for field in ("diameter","length"):
        values=[r for r in rules if r["key"]==field]
        if len(values)!=1 or values[0].get("op")!="=" or values[0].get("unit")!="mm":
            return
        dims.append(values[0]["value"])
    # A blank for a post-process is purchased by thread and under-head
    # length. Do not repeat shop notes, tooling or the final drawing here.
    category=re.sub(r"毛坯$","",name)
    return f"{category} 外径{dims[0]:g}mm 长度{dims[1]:g}mm"


def _search_features(base,ctx):
    """Recognize a repeated search token without changing any electrical checks."""
    present=m2_requirements.dimension_keys(base)
    rails={r["key"] for r in ctx.get("requirements",[]) if r.get("hard") and r["key"].endswith("voltage")}
    for term in base.split():
        if match:=re.fullmatch(r"(\d+(?:\.\d+)?)(m?V)逻辑(?:电平)?",term,re.I):
            present.update(m2_requirements.dimension_keys("逻辑电平"+match[1]+match[2]))
        elif (rails=={"output_voltage"} and "输出" in base and not re.search("输入|input",base,re.I)
              and (match:=re.fullmatch(r"直流(\d+(?:\.\d+)?m?V)",term,re.I))):
            present.update(m2_requirements.dimension_keys("输出电压"+match[1]))
    return present


def query(item,ctx):
    """Keep comparison operators in the constraints. Publish only normalized specification terms."""
    from . import m2_discovery
    if stock:=_screw_search(item,ctx):
        return m2_discovery.keywords(stock)
    base=m2_usb.discovery_query(item) or m2_discovery.keywords(item["name"])
    present=_search_features(base,ctx)
    for term in ctx.get("terms",[]):
        token=_plain(term)
        features=m2_requirements.dimension_keys(term)
        if (not token or not re.search(r"\d",term) or features and features<=present or
                re.search(r"(?<![\d.])"+re.escape(token)+r"(?![\da-z])",_plain(base))):
            continue
        try:
            base=m2_discovery.keywords(base+" "+term)
            present.update(features)
        except ValueError:
            continue
    return base


def _plain(value):
    return re.sub(r"\s+","",unicodedata.normalize("NFKC",str(value))).casefold()


def _number(value,unit):
    if isinstance(value,bool):
        return None
    try:
        n=float(value)
    except (TypeError,ValueError):
        return None
    if not math.isfinite(n):
        return None
    units={"cm":("mm",10),"厘米":("mm",10),"mm":("mm",1),"毫米":("mm",1),
           "μm":("mm",.001),"ma":("A",.001),"a":("A",1),"安":("A",1),"毫安":("A",.001),
           "mv":("V",.001),"v":("V",1),"vdc":("V",1),"伏":("V",1),"w":("W",1),"瓦":("W",1),"°":("°",1),
           "μf":("μF",1),"uf":("μF",1),"微法":("μF",1),"nf":("μF",.001),"纳法":("μF",.001)}
    u,factor=units.get(_plain(unit),(unit,1))
    return n*factor,u


def _fact(key,value,unit,source,authority):
    return {"key":key,"value":value,"unit":unit,"source":source,"authoritative":authority}


def measured_interface(interface):
    """An operator's measurement must be explicit and attributable to a version."""
    if (not interface or interface.get("kind")!="operator" or not interface.get("version")
            or not isinstance(interface.get("facts"),dict) or not interface["facts"]):
        return False
    source=str(interface.get("source",""))
    if (not re.search(r"实测|量测|测量|\bmeasured\b",source,re.I) or
            re.search(r"(?:未|非|待|无|没有|还没|计划|未经|尚未|不是|并非).{0,6}(?:实测|量测|测量)|假设|预计|推测|估算|模拟|"
                      r"\b(?:not|unmeasured|estimate|planned|assumed|simulated)\b",source,re.I)):
        return False
    return True


def _interface_basis(interface):
    return {k:interface[k] for k in ("version","binding") if interface and interface.get(k)}


def _choice_basis(study):
    # The compact view omits option lists but preserves the actual readback.
    # Keep this decision stamp separate from the archived document lookup key.
    # Earlier reviews could mix body and lead dimensions, stock and cut
    # sizes, or currents from different ports. Replay both kinds of SKU.
    selections=((c.get("detail") or {}).get("sku_review") for c in study["choices"])
    confirmed=any(isinstance(s,dict) and s.get("status")=="confirmed" for s in selections)
    return digest(["installed-parts-v4",confirmed,study.get("order"),proof_key(study),
                   [(c.get("detail") or {}).get("selected") for c in study["choices"]]])


def current_choice(study):
    return (isinstance(study.get("choices"),list)
            and (study.get("review") or {}).get("choice_basis")==_choice_basis(study))


def current_review(study,interface):
    """Legacy decisions without a provenance stamp must be re-evaluated."""
    saved=study.get("review") or {}
    return saved.get("interface_basis")==_interface_basis(interface) and current_choice(study)


def build_scope(values):
    """The same order may have several drafts at one base revision."""
    # The filament report is appended after installation review. Stock arithmetic
    # is not an input to checking the mounting of an electronic component.
    checks=[c for c in values["checks"] if not c.get("id","").startswith("filament/")]
    return digest([values["design"],values["readback"],checks])


def build_basis(scope,study,interface,pointer,observations):
    """A previous restriction applies only to the identical screen, choices and documents."""
    operations={}
    for obs in observations:
        source=obs.get("study") or {}
        if (obs.get("status")=="ok" and obs.get("platform")==study.get("platform")
                and all(source.get(k)==study.get(k) for k in ("screen","order","binding","revision"))):
            operations[source.get("url") or "screen"]=obs.get("_receipt")
    return digest([scope,_choice_basis(study),_interface_basis(interface),
                   study.get("platform"),study.get("version"),study.get("observed_at"),
                   operations,pointer.get("receipts",[]) if isinstance(pointer,dict) else []])


def _operator_matches(interface,choice,selected):
    from .m2_study_sources import identity
    if not selected or not measured_interface(interface):
        return False
    facts=interface["facts"]
    detail=choice["detail"]
    model=identity(detail)
    if (("product_url" in facts and facts["product_url"]!=choice.get("url")) or
            ("variant" in facts and facts["variant"]!=selected) or
            ("model" in facts and _plain(facts["model"])!=_plain(model))):
        return False
    # Multiple option groups are flattened to one composite selected label.
    # The model may be shared across distinct connector or packaging variants.
    sku=detail.get("sku_review") or {}
    single=(detail.get("options")==[selected] and
            (not sku or sku.get("status") in ("single","confirmed")) and
            all(g.get("options")==[g.get("selected")] for g in sku.get("groups",[])))
    return bool((single and model and facts.get("model")) or
                (facts.get("product_url") and facts.get("variant")==selected))


def _operator(interface,choice,selected):
    if not _operator_matches(interface,choice,selected):
        return []
    facts=interface["facts"]
    out=[]
    for name,value in facts.items():
        if name in ("model","product_url","variant","mounting_locations"):
            continue
        if section:=m2_plug_fields.rating(name,value):
            out.append({**_fact(section["key"],section["value"],"mm","操作者实测 · "+str(interface["version"])[:10],True),
                        **_interface_basis(interface),"kind":"plug_section"})
            continue
        if name in ("plug_overmold","plug_overmold_mm"):
            continue
        if connector:=m2_usb.rating(name,value):
            name,value=connector["key"],connector["value"]
        elif name in ("usb_device_plug","usb_download_port"):
            continue
        field,_,unit=name.rpartition("_")
        if field=="servo_travel" and unit.lower() in ("deg","°"):
            unit="°"
        elif unit.lower() not in ("mm","cm","v","a","ma","w","uf","μf","nf"):
            field,unit=name,""
        key={"size_x":"length","size_y":"width","size_z":"height"}.get(field,field)
        key=m2_requirements.normalize_name(field) or key
        if key in ("contact_count","conductor_count","port_count") and not unit:
            unit=m2_requirements._UNITS[key]
        out.append({**_fact(key,value,unit,"操作者实测 · "+str(interface["version"])[:10],True),
                    **_interface_basis(interface)})
    return out


_TRAVEL_GAP="舵机与运动件的传动关系及所需总摆角"
_TRAVEL_LABELS={"总摆角","总转角","总行程角","可控总摆角","可用总摆角","最大总摆角",
                "总旋转角度","可控总转角","舵机可控总摆角","totalangulartravel",
                "totalrotationangle","totaltravelangle","totalcontrollableangle"}


def _travel_rating(label,value,unit,quote):
    """Only an explicit, single, end-to-end range in degrees. Never double a half-angle."""
    name,text=_plain(label),_plain(quote)
    if name not in _TRAVEL_LABELS or _plain(unit) not in ("°","度","degree","degrees"):
        return False
    if (len(re.findall(r"\d(?:°|度|degrees?)",text))!=1 or
            re.search(r"±|\+/-|单侧|每侧|单边|各向|左右各|单向|每边|总计约|机械|死区|[<>≤≥~～]",text)):
        return False
    match=re.search(re.escape(name)+r"[:|=]*([0-9]+(?:\.[0-9]+)?)(?:°|度|degrees?)(?:$|[,;。|])",text)
    return bool(match and _number(value,"°")==_number(match[1],"°") and 0<float(match[1])<=1e6)


def _facts(choice,context,documents,*,published_boxes=None):
    detail=choice.get("detail") or {}
    selected=detail.get("selected","")
    requested=(detail.get("selection") or {}).get("requested")
    if (not selected or selected not in detail.get("options",[]) or requested and selected!=requested):
        return [],False
    result=_operator(context["interface"],choice,selected)
    for doc in documents:
        from . import m2_study_sources
        if (doc.get("choice_url")!=choice.get("url") or doc.get("selected")!=selected or
                _plain(m2_study_sources.identity(detail))!=_plain(doc.get("model","")) or
                doc.get("choice_version")!=detail.get("version") or not detail.get("version") or
                doc.get("matched") is not True or doc.get("scope")!="manufacturer_specification" or
                not doc.get("version")):
            continue
        for field in doc.get("fields",[]):
            if field.get("conflict") or not field.get("locator"):
                continue
            kind=field.get("kind")
            unit=field.get("unit","")
            if kind=="terminal_range":
                if (doc.get("model") and field.get("id")
                        and (claim:=m2_control_fit.input_field(field,context,manufacturer=True))):
                    result.append(dict(claim,version=doc["version"],authoritative=True,
                                       source="厂家资料 · "+str(doc["version"])[:10]+" · "+str(field["locator"])[:64]))
                continue
            if kind=="plug_section":
                section=m2_plug_fields.from_field(field,manufacturer=True)
                if not section or not doc.get("model") or not field.get("id"):
                    continue
                key,value=section["key"],section["value"]
            elif kind=="usb_connector":
                connector=m2_usb.from_field(field,manufacturer=True)
                if not connector or not doc.get("model") or not field.get("id"):
                    continue
                key,value=connector["key"],connector["value"]
            elif kind in ("capability","property","operating_range","wire_area_range","contact_count","conductor_count","port_count"):
                key,value=field.get("key"),field.get("value")
                if not field.get("excerpt") or not field.get("id"):
                    continue
                if kind=="capability":
                    material=isinstance(key,str) and key.startswith("compatible_material:") and (
                        m2_requirements.material_key(key.split(":",1)[1])==key)
                    if type(value) is not bool or unit or not (key in m2_requirements._CAPS or material):
                        continue
                elif kind=="property":
                    if unit or not ((key=="filament_material" and m2_requirements.material_key(value))
                                     or (key=="filament_color" and m2_requirements.color_name(value))):
                        continue
                elif kind in ("contact_count","conductor_count","port_count"):
                    if key!=kind or type(value) is not int or not 1<=value<=999 or unit!=m2_requirements._UNITS[key]:
                        continue
                elif ((kind=="operating_range" and (key not in ("voltage","input_voltage") or unit!="V"))
                      or (kind=="wire_area_range" and (key!="stranded_copper_area" or unit!="mm²"))
                      or not isinstance(value,list)
                      or len(value)!=2 or not all(type(x) in (int,float) and math.isfinite(x) for x in value)
                      or not 0<value[0]<value[1]):
                    continue
            else:
                numbers=field.get("values") or []
                if len(numbers)!=1:
                    # A same-SKU drawing without named axes can veto a
                    # contradiction but cannot provide local CAD dimensions.
                    if (published_boxes is not None and unit=="mm" and _xyz(numbers)
                            and field.get("label","").casefold() in ("product size","overall dimensions","dimensions")):
                        published_boxes.append(numbers)
                    continue
                value=numbers[0]
                label=field.get("label","")
                key=dimension_scope.scalar_key(label) or m2_requirements.normalize_name(label) or field.get("id","")
                if key in ("usb_device_plug","usb_download_port","plug_overmold"):
                    continue
                if _travel_rating(label,value,unit,field.get("excerpt","")):
                    key,unit="servo_travel","°"
                elif key=="servo_travel":
                    continue
                if unit=="°" and _plain(label) in ("rotationangle","operatingangle","angulartravel","travelangle"):
                    key="angle"
                if unit in ("μF","nF") and _plain(label) in ("ratedcapacitance","nominalcapacitance"):
                    key="capacitance"
                if doc.get("source")=="Panasonic":
                    from . import m2_cap_fit
                    if m2_cap_fit.applies(context):
                        key={("Rated voltage","V"):"withstand_voltage",("Body diameter","mm"):"case_diameter",
                             ("Body length","mm"):"case_length"}.get((label,unit),key)
            result.append({**_fact(key,value,unit,
                          "厂家资料 · "+str(doc["version"])[:10]+" · "+str(field["locator"])[:64],True),
                           "version":doc["version"],"kind":kind})
    from . import m2_power_output
    filament=any(r["key"]=="filament_material" and r["hard"] for r in context.get("requirements",[]))
    scoped_fields=set()
    result.extend(m2_power_output.quoted_fields(detail.get("fields",[]),context,selected,consumed=scoped_fields))
    for index,field in enumerate(detail.get("fields",[])):
        if index in scoped_fields or field.get("variant")!=selected:
            continue
        name,unit=field.get("name",""),field.get("unit","")
        if claim:=m2_control_fit.input_field(field,context):
            result.append(dict(claim,source="商品声明 · "+field["source"],authoritative=False))
            continue
        if section:=m2_plug_fields.from_field(field):
            result.append({**_fact(section["key"],section["value"],"mm","商品声明 · "+field["source"],False),
                           "kind":"plug_section"})
            continue
        original,reading=dimension_scope.original_label(field)
        if filament:
            quote=m2_requirements._clean(field.get("quote"))
            label,value=re.split("[:=]",quote,maxsplit=1) if re.search("[:=]",quote) else (original,reading)
            if prop:=m2_requirements.filament_field(label,value):
                if prop[1]:
                    result.append({**_fact(prop[0],prop[1],"","商品声明 · "+field.get("source",""),False),"kind":"property"})
                continue
        local=dimension_scope.clauses(original,reading)
        if local is not None:
            for key,value,local_unit in local:
                if value is not None:
                    result.append(_fact(key,value,local_unit,"商品声明 · "+field.get("source",""),False))
            continue
        if (whole:=dimension_scope.whole_label(original))!=original:
            from . import m2_visual_assessment
            if box:=m2_visual_assessment._box(whole,m2_requirements._clean(reading)):
                if box[1]:
                    for key,value in zip(box[1],box[0]):
                        result.append(_fact(key,value,"mm","商品声明 · "+field.get("source",""),False))
                else:
                    for key,claim in dimension_scope.excluded_axes(original+":"+reading,box[0],context["requirements"]):
                        result.append(dict(claim,key=key,source="商品声明 · "+field.get("source",""),authoritative=False))
            continue
        if connector:=m2_usb.from_field(field):
            result.append(_fact(connector["key"],connector["value"],"","商品声明 · "+field["source"],False))
        key=m2_requirements.normalize_name(name)
        if _travel_rating(name,field.get("value"),unit,field.get("quote","")):
            key,unit="servo_travel","°"
        elif key=="servo_travel":
            continue
        if key:
            if key=="contact_count" and _plain(unit) in ("","针","极","芯","pin","pins"):
                unit="芯"
            result.append(_fact(key,field["value"],unit,"商品声明 · "+field.get("source",""),False))
    # A contradictory read-back can stop this selection, but the option
    # text alone never supplies positive engineering evidence.
    for label in [g.get("selected","") for g in (detail.get("sku_review") or {}).get("groups",[])] or [selected]:
        if filament and m2_requirements.material_key(label):
            result.append({**_fact("filament_material",m2_requirements._clean(label).upper(),"","所选款式标注",False),"kind":"property"})
        if color:=m2_requirements.color_name(label):
            result.append({**_fact("filament_color",color,"","所选款式标注",False),"kind":"property"})
        if count:=m2_requirements.contact_count(label):
            result.append(_fact("contact_count",count,"芯","所选款式标注",False))
        for rule in context.get("requirements",[]):
            if rule["key"] in ("self_tapping","polarized_connector") and m2_requirements.conflict(label,[rule]):
                result.append(_fact(rule["key"],False,"","所选款式标注",False))
    # A named USB programming port establishes programming support. The
    # reverse inference is invalid: USB support does not name the connector.
    result.extend([{**f,"key":"usb_program","value":True,"kind":"capability"}
                   for f in result if f["key"]=="usb_download_port"])
    return result,True


def _compare(rule,fact):
    value=fact["value"]
    # The bare NO/NC property (even from a catalogue) has no magnet
    # reference position. Only a scoped action comparison can settle it.
    if rule.get("magnetic_action") and (not fact.get("magnetic_action") or type(value) is not bool):
        return None
    if rule.get("key")=="terminal_voltage":
        if not rule.get("terminal") or fact.get("terminal")!=rule["terminal"]:
            return None
        if fact.get("kind")=="terminal_denied" and value is False:
            return False
        if fact.get("kind")!="operating_range":
            return None
    if fact.get("kind")=="unassigned_box":
        return False if rule.get("op")=="=" and rule["value"]==fact.get("excluded") else None
    if rule["kind"]=="usb_connector":
        return rule["value"]==value
    if rule["kind"]=="property":
        if fact.get("kind")!="property":
            return None
        return _plain(rule["value"])==_plain(value)
    if fact.get("kind") in ("operating_range","wire_area_range"):
        # A rated operating interval can establish support for a specified
        # rail. It is neither a chosen output voltage nor an absolute rating.
        target=_number(rule["value"],rule["unit"])
        if not target or target[1]!=fact["unit"] or rule["op"]!="=" and not rule.get("required_interval"):
            return None
        return value[0]<=target[0]<=value[1]
    if rule.get("key")=="stranded_copper_area" and rule.get("required_interval"):
        # One measured conductor or nominal size cannot prove a clamp's range.
        return None
    if rule["kind"]=="capability":
        if type(value) is bool:
            return value
        if _plain(value) in ("不支持","无","否","不具备","不兼容","false","no"):
            return False
        if _plain(value) in ("支持","是","有","true","yes",_plain(rule["value"])):
            return True
        return None
    if rule["kind"] not in ("exact","limit"):
        return None
    actual,target=_number(value,fact["unit"]),_number(rule["value"],rule["unit"])
    if not actual or not target or actual[1]!=target[1]:
        return None
    a,b=actual[0],target[0]
    return {"<=":a<=b,">=":a>=b,"<":a<b,">":a>b,"=":math.isclose(a,b,rel_tol=1e-9,abs_tol=1e-9)}.get(rule["op"])


def _check(rule,facts):
    result={"label":rule["label"],"key":rule["key"],"hard":rule["hard"],"status":"unknown",
            "source":"","evidence":"缺少对应款式的规格"}
    compared=[]
    for f in facts:
        if f["key"]==rule["key"] and (passed:=_compare(rule,f)) is not None:
            compared.append((passed,f))
    if not compared:
        return result
    passed,value=next(((p,v) for p,v in compared if v["authoritative"]),compared[0])
    result["source"]=value["source"]
    result["evidence"]=("支持" if value["value"] else "不支持") if type(value["value"]) is bool else (
        str(value["value"])[:60]+str(value["unit"])[:12])
    if value.get("kind") in ("operating_range","wire_area_range"):
        lo,hi=value["value"]
        caption="多股铜线适用范围" if value["kind"]=="wire_area_range" else "工作范围"
        if rule["key"]=="terminal_voltage":
            caption=rule["terminal"].upper()+" 输入范围"
        result["evidence"]=f"{caption} {lo:g}–{hi:g} {value['unit']}"
    numbers={_number(f["value"],f["unit"]) for _,f in compared} - {None}
    ranges={tuple(f["value"]) for _,f in compared if f.get("kind") in ("operating_range","wire_area_range")}
    if len({p for p,_ in compared})!=1 or len(numbers)>1 or len(ranges)>1:
        return {**result,"comparison":"conflict","evidence":"不同来源的判定有冲突","source":"、".join(dict.fromkeys(f["source"] for _,f in compared))}
    if not passed:
        result["status"]="fail"
    elif value["authoritative"]:
        result["status"]="pass"
    else:
        result["comparison"]="merchant"
        result["evidence"]+="，仅有商家声明"
    return result


def _sizes(facts,keys=("length","width","height")):
    """Only exact, unambiguous dimensions. A merchant can flag a conflict,
    but only the corresponding specification or measurement can drive a revision."""
    sizes={}
    for key in keys:
        values=[]
        for f in facts:
            if f.get("key")!=key:
                continue
            n=_number(f.get("value"),f.get("unit",""))
            if n and n[1]=="mm" and 0<n[0]<10000:
                values.append((round(n[0],6),f))
        confirmed=[(x,f) for x,f in values if f["authoritative"]]
        if confirmed and len({x for x,_ in values})==1:
            x,f=confirmed[0]
            sizes[key]={"mm":x,"source":f["source"],**_interface_basis(f)}
    return sizes


def _short(gaps):
    return "、".join(gaps[:3])+("等" if len(gaps)>3 else "")


def _claim(detail,ctx):
    # A short observable difference helps compare candidates even when
    # nothing can be promoted to a verified interface.
    snippets=[]
    targets={r["key"] for r in ctx["requirements"] if r["hard"]}
    selected=detail.get("selected")
    for field in detail.get("fields",[]):
        name=str(field.get("name",""))
        value=str(field.get("value",""))+str(field.get("unit",""))
        if not value or len(value)>30 or len(name)>18 or selected and field.get("variant")!=selected:
            continue
        if _plain(field.get("unit")) in ("mm","cm","毫米","厘米"):
            value=re.sub(r"(?<=\d)[xX*](?=\d)"," × ",str(field.get("value","")))+" "+field["unit"]
        key=m2_requirements.normalize_name(name)
        rank=(4 if "丝印" in name else 0 if key in targets else 1 if re.search(r"外形|尺寸|孔距|板宽|外径|内径|轴径",name)
              else 2 if re.search(r"接口|插口|供电|信号|电流|按键|脉宽|电压|焊接",name) else 3)
        text=value if name in value else name+" "+value
        snippets.append((rank,text))
    top=list(dict.fromkeys(text for _,text in sorted(snippets,key=lambda x:x[0])))[:2]
    return "详情提到"+"、".join(top) if top else ""


def _requires_space(ctx):
    return bool(ctx.get("has_design") and ctx.get("part") and not ctx.get("part_present")
                and not ctx.get("external_supply"))


_OUTSIDE_SLOT="装配后的外形超出预留，需重新布局并检查"
_DISPUTED_SIZE="同款外形尺寸的来源不一致"
AMBIGUOUS_TARGET="需唯一确定本次改模对应的款式"


def _xyz(size):
    return (isinstance(size,(list,tuple)) and len(size)==3 and
            all(type(x) in (float,int) and math.isfinite(x) and x>0 for x in size))


def _fit_gaps(ctx,sizes,features,comparisons=None,*,locations=()):
    """Keep the chosen part's trusted dimensions available while redesign is pending."""
    from . import m1_mounting
    info=ctx.get("installation")
    if not info:
        return []
    slot=info["slot"]
    pid=slot["part"]
    body=info["measurements"].get("parts",{}).get(pid,{})
    axes=("length","width","height")
    gaps=[]
    missing=[name for key,name in zip(axes,("长","宽","高")) if key not in sizes]
    if missing and not ctx.get("sheet_stock"):
        gaps.append("对应款式含接口的外形"+"、".join(missing))
    local=body.get("local_size")
    if not _xyz(local):
        gaps.append("机内件 STEP 尺寸复核")
    elif sheet:=ctx.get("sheet_stock"):
        if sheet["design_status"]!="matched":
            gaps.append("核对原片裁切清单与本版成品 STEP 尺寸")
    elif any(abs(local[n]-sizes[k]["mm"])>.001 for n,k in enumerate(axes) if k in sizes):
        gaps.append("按所选款式调整占位并重查装配")
    # Only a mounted layout fixes the world axes. Older local-dimension
    # comparisons have no mounting datum and cannot establish orientation.
    if (slot.get("mount") and _xyz(body.get("size")) and _xyz(slot.get("size")) and
            any(x>y+.001 for x,y in zip(body["size"],slot["size"]))):
        gaps.append(_OUTSIDE_SLOT)
    required=set(slot.get("feature_links",{}))
    for m in info["design"].get("mates",[]):
        if pid not in (m.get("a"),m.get("b")):
            continue
        if m["kind"]=="hole_pattern":
            required.add("hole_diameter")
            if m.get("count")==2:
                required.add("pitch")
            elif m.get("count",0)>2:
                gaps.append("多孔阵列定位依据")
        if m["kind"]=="shaft_fit":
            required.add("shaft_diameter" if pid==m["a"] else "bore")
    for key in m1_mounting.NAMES:
        if key in required and key not in features and not any(r["key"]==key for r in locations):
            gaps.append("对应款式的"+m1_mounting.NAMES[key])
    if locations:
        from . import m1_located
        located=m1_located.compare(pid,locations,info,gaps,gaps)
        if comparisons is not None:
            comparisons.extend(located)
    if features and body:
        rows=m1_mounting.compare(slot,features,info,gaps)
        gaps.extend(m1_mounting.coverage_gaps(slot,features,info))
        if comparisons is not None:
            comparisons.extend(rows)
    return gaps


def build_gaps(ctx):
    """Require the new build's STEP, every relevant pair, rule and mate for this part."""
    from .m1_rules import rule_key
    info=ctx.get("installation")
    if not info:
        return ["机内安装空间"]
    pid=ctx["part"]
    design=info["design"]
    parts={p["id"] for p in design.get("parts",[])}
    body=info["measurements"].get("parts",{}).get(pid,{})
    gaps=[]
    if (pid not in parts or not _xyz(body.get("size")) or not _xyz(body.get("local_size"))
            or not _xyz(info["slot"].get("size"))):
        gaps.append("完整的 STEP 本体及装配尺寸与预留")
    elif any(x>y+.001 for x,y in zip(body["size"],info["slot"]["size"])):
        gaps.append(_OUTSIDE_SLOT)
    mount=info["slot"].get("mount")
    if mount and (mount not in parts or mount==pid):
        gaps.append("安装基准件")
    expected={"solids"}
    expected.update("overlap|"+"|".join(sorted((pid,other))) for other in parts-{pid})
    expected.update(rule_key(r) for r in design.get("rules",[])
                    if pid in (r["a"],r["b"]) or not r["a"] and not r["b"])
    expected.update(f"mate/{i}/{m['kind']}/{m['a']}/{m['b']}" for i,m in enumerate(design.get("mates",[]))
                    if pid in (m["a"],m["b"]))
    checks=[c for c in info["checks"] if pid in (c.get("parts") or []) and c.get("id") in expected]
    if (len(checks)!=len(expected) or {c["id"] for c in checks if c.get("status")=="pass"}!=expected):
        gaps.append("本版 STEP 实体、干涉及配合检查完整通过")
    return gaps


def release_gaps(ctx,study,choice):
    """Check a previously verified choice against this build's installed, local geometry."""
    if not current_review(study,ctx.get("interface")):
        return ["款式或接口证据版本已变更"]
    result=choice.get("review",{})
    passed={(c.get("key"),c["label"]) for c in result.get("checks",[]) if c["status"]=="pass"}
    gaps=[r["label"] for r in ctx["requirements"] if r["hard"] and (r["key"],r["label"]) not in passed]
    if (ctx.get("usb_link") or {}).get("role")=="cable":
        basis=digest(m2_usb.scoped(ctx,study)["usb_link"])
        if not any(c.get("key")=="usb_pair" and c.get("pair_basis")==basis and c["status"]=="pass"
                   for c in result.get("checks",[])):
            gaps.append("本版主控板下载口和数据线插头需重新核对")
    if ctx.get("travel_pending"):
        gaps.append(_TRAVEL_GAP)
    if not any(r["hard"] for r in ctx["requirements"]):
        gaps.append("可核对的硬性规格")
    if _requires_space(ctx):
        gaps.append("机内安装空间")
    if ctx.get("failed_checks"):
        gaps.append("关联装配检查")
    gaps.extend(_fit_gaps(ctx,result.get("dimensions",{}),result.get("features",{}),
                          locations=result.get("locations",[])))
    return list(dict.fromkeys(gaps))


def _assess(choice,ctx,documents,obsolete,*,advise=False,revision=None):
    detail=choice.get("detail")
    if detail and detail.get("stale"):
        claim=_claim(detail,ctx)
        return {"status":"pending","summary":"上次"+claim+"，需重查" if claim else "详情记录已过期，保留历史依据",
                "checks":[],"gaps":["最新商品详情"]}
    if not detail or obsolete:
        return {"status":"pending","summary":"保留历史记录，需重新查阅" if obsolete else "尚未查阅详情","checks":[],"gaps":[]}
    published_boxes=[]
    facts,selected=_facts(choice,ctx,documents,published_boxes=published_boxes)
    rules=[r for r in ctx["requirements"] if r["kind"]!="context"]
    # build() represents a requested closed interval as two bounds.
    # Check *both* endpoints for coverage. A single limit is not a target rail.
    bounds={key:[r for r in rules if r["key"]==key and r["hard"] and r.get("op") in (">=","<=")]
            for key in ("voltage","input_voltage","stranded_copper_area")}
    paired={key for key,pair in bounds.items() if len(pair)==2 and
            {r["op"] for r in pair}=={">=","<="} and
            next(r["value"] for r in pair if r["op"]==">=")<=next(r["value"] for r in pair if r["op"]=="<=")}
    checks=[m2_usb.assess(ctx,r,facts) if r["key"]=="usb_pair" else
            _check({**r,"required_interval":True} if r["key"] in paired and r["hard"] and
                   r.get("op") in (">=","<=") else r,facts) for r in rules]
    from . import m2_cap_fit, m2_variant_review, m2_visual_assessment, m2_power_output
    section=m2_variant_review.bound_section(detail) if selected else None
    observation={}
    section_review=m2_visual_assessment.assess(section,ctx,facts=facts,published=published_boxes,
                                                observation=observation) if section else None
    disputed_size=(section_review or {}).get("reservation_check")=="source_conflict"
    if section_review:
        rejected={c["label"]:c for c in section_review["checks"] if c["status"]=="fail"}
        for c in checks:
            if c["hard"] and c["label"] in rejected:
                if c["status"]=="pass":
                    c.update(status="unknown",comparison="conflict",evidence="商家与已有依据冲突，先核对具体款式和版本")
                elif c.get("comparison") in ("merchant","conflict"):
                    c.update(status="unknown",comparison="conflict",evidence="同款参数有冲突，先核对版本和工况")
                elif c["status"]=="unknown":
                    c.update(rejected[c["label"]])
    hard=[c for c in checks if c["hard"]]
    for check in hard:
        if (check["key"]=="power_path" and check["status"]=="pass" and
                not any(c["key"]=="output_current" and c["status"]=="pass" for c in hard)):
            check.update(status="unknown",evidence="已确认供电通路，尚缺负载所需电流与输出能力的对照")
    failed=[c for c in hard if c["status"]=="fail"]
    gaps=list(ctx.get("build_gaps",[]))
    if ctx.get("travel_pending"):
        gaps.append(_TRAVEL_GAP)
    if not selected:
        gaps.append("具体款式")
    gaps.extend(c["label"] for c in hard if c["status"]=="unknown")
    if selected and (pair:=ctx.get("power_pair")) and pair["role"]=="source":
        ratings=[f for f in facts if f["key"]=="output_current"]
        if not m2_power_output.direct(ctx,ratings) and (pair["fixed"] or gaps):
            gaps.append(m2_power_output.reference(ctx))
    if not hard:
        gaps.append("可核对的硬性规格")
    if detail.get("search_expired") and any(c["status"]=="pass" for c in hard):
        gaps.append("当前商品链接")
    if _requires_space(ctx):
        gaps.append("机内安装空间")
    from .m1_mounting import NAMES
    sizes,features=_sizes(facts),_sizes(facts,NAMES)
    if ctx.get("sheet_stock"):
        # A vendor's uncut panel must never drive a resize of the mounted piece.
        sizes={}
    # Only operator readings explicitly tied to this offer may support a
    # merchant verdict. A local part with similar measurements never qualifies.
    from . import m1_located
    pin=ctx.get("interface") or {}
    locations=[]
    if selected and ctx.get("part") and _operator_matches(pin,choice,detail["selected"]):
        if "mounting_locations" in pin["facts"]:
            try:
                locations=m1_located.evidence(ctx["part"],pin)
            except (ValueError,TypeError,KeyError):
                gaps.append("分处实测的版本或测量位置不完整")
            for key in {r["key"] for r in locations}:
                # Never substitute a generic reading for one of several
                # distinct locations or use it to silently suppress a clash.
                features.pop(key,None)
                if any(f["key"]==key for f in facts):
                    gaps.append("请核对未标位置的"+NAMES[key]+"与分处实测的对应关系")
                    locations=[r for r in locations if r["key"]!=key]
    comparisons=[]
    fit_gaps=([_DISPUTED_SIZE] if disputed_size else
              _fit_gaps(ctx,sizes,features,comparisons,locations=locations) if selected else [])
    cap=m2_cap_fit.published(facts,ctx) if selected else None
    design_reviews=[]
    if section and not disputed_size:
        if cap and any(m2_cap_fit.conflicts(section,ctx,m2_visual_assessment._claims(section,ctx)[0],facts,cap)):
            fit_gaps.append("同款电容的商家与厂家参数冲突，复核料号和尺寸图")
            cap=None
        else:
            design_reviews=[d for d in section_review.get("design_reviews",[])
                            if d["area"]!="plug" and (not cap or d["area"]!="body")]
            for warning in design_reviews:
                if warning["status"]=="resize":
                    fit_gaps.append({"panel":"按同款图纸复核开孔与面板夹持",
                                     "control":"按同款资料复核接线与控制配置",
                                     "body":"电容本体标注超出预留，复核同款尺寸图"}[warning["area"]])
    if cap and not disputed_size:
        fit_gaps.append("电容本体超出预留，复核选型或布局" if cap["status"]=="resize" else "电容引脚、绝缘和泄压空间")
        design_reviews.append(dict(area="body",basis="manufacturer",**cap))
    if selected and not disputed_size and (plug:=m2_plug_fit.review(section,ctx,facts)):
        fit_gaps.append(m2_plug_fit.gap(plug))
        design_reviews.append(plug)
    gaps.extend(fit_gaps)
    if ctx.get("failed_checks"):
        gaps.append("关联装配检查")
    if any("冲突" in str(t) and "数值" in str(t) for t in detail.get("unknown",[])):
        gaps.append("来源冲突")
    limits=ctx.get("build_choice_gaps",{}).get(choice.get("url"),[])
    if not failed and detail.get("verdict")!="reject":
        gaps.extend(limits)
    gaps=list(dict.fromkeys(gaps))
    if failed:
        summary="不符合"+"、".join(c["label"]+"（"+c["evidence"]+"）" for c in failed[:2])
        status="mismatch"
    elif detail.get("verdict")=="reject":
        status,summary="mismatch",detail.get("reason") or "详情不符合当前要求"
    elif disputed_size:
        status,summary="blocked",_DISPUTED_SIZE+"，暂不能按该款修改设计。"
    elif gaps:
        status="blocked"
        summary=_claim(detail,ctx) or "缺少"+_short(gaps)+"的依据"
        if summary.startswith("详情提到") and selected:
            summary+="，仍缺"+_short(gaps)+"的依据"
    else:
        status,summary="verified",f"已核对所选款式的 {len(hard)} 项硬性规格"
    result={"status":status,"summary":summary,"checks":checks,"gaps":gaps}
    if section_review and section_review.get("sheet_check"):
        result["sheet_check"]=section_review["sheet_check"]
    if selected and not disputed_size and not detail.get("search_expired") and status!="mismatch" and AMBIGUOUS_TARGET not in limits:
        if fit_gaps:
            result["installation_gaps"]=fit_gaps
        if cap:
            result["body_review"]=cap
        if design_reviews:
            result["design_reviews"]=design_reviews
        if sizes:
            result["dimensions"]=sizes
        if features:
            result["features"]=features
        if locations:
            result["locations"]=locations
        if conflicts:=[r for r in comparisons if r["status"]=="fail"]:
            result["mounting_conflicts"]=conflicts
            result["summary"]="所选款式的"+"、".join(r["label"] for r in conflicts)+"与模型不同，需调整安装设计"
    if advise and not detail.get("offer_stale"):
        from . import m2_decision
        sku=detail.get("sku_review") or {}
        confirmed=selected and (not sku or sku.get("status") in ("single","confirmed"))
        advice=m2_decision.evaluate(ctx,result,variant=detail.get("selected",""),link=choice.get("url",""),
            identity_confirmed=confirmed and AMBIGUOUS_TARGET not in limits,section=section_review,
            revision=revision,version=detail.get("version"),observation=observation)
        # A failed refresh keeps still-current negative evidence visible. It
        # cannot carry a previous recommendation into the next search.
        if not detail.get("search_expired") or not advice["recommended"]:
            result["decision"]=advice
    return result


def needs_alternative(choices,ctx):
    """A model shortlist cannot turn a failed hard constraint into a viable part."""
    from .m2_study_sources import identity
    for choice in choices:
        assessment=_assess(choice,ctx,[],False)
        if assessment["status"]=="verified":
            return False
        detail=choice.get("detail") or {}
        if (assessment["status"]!="mismatch" and detail.get("verdict")=="candidate"
                and detail.get("selected") and identity(detail)):
            return False
    return True


def review(study,ctx,research=None):
    """Derive on every read. Never restore a prior yes/no from a cached model answer."""
    research=research or {}
    ctx=m2_usb.scoped(ctx,study)
    obsolete=study.get("stage")=="historical"
    expired=bool(study.get("screen_stale"))
    choices=study["choices"]
    historical_offer=(study.get("offer_stale") and study.get("stage")=="read" and not (obsolete or expired)
                      and not any((c.get("detail") or {}).get("stale") for c in choices))
    documents=research.get("documents",[]) if research.get("revision")==study.get("revision") else []
    for choice in choices:
        choice["review"]=_assess(choice,ctx,documents,obsolete or expired,
            advise=study.get("stage")=="read" and not study.get("offer_stale"),revision=study.get("revision"))
        if choice.get("detail"):
            if (not historical_offer and choice["review"]["status"] in ("blocked","verified") and
                    (pack:=m2_packs.estimate(ctx.get("quantity"),choice["detail"]))):
                choice["review"]["package"]=pack
            choice["detail"].pop("search_expired",None)
    checked=[c for c in choices if c["review"]["status"]=="verified"]
    if (ctx.get("usb_link") or {}).get("role")=="board":
        facts=_facts(checked[0],ctx,documents)[0] if len(checked)==1 else []
        m2_usb.board_result(ctx,study,checked,facts)
    usable=[c for c in choices if c["review"]["status"]=="blocked"]
    sized=[c for c in usable if c["review"].get("features") or c["review"].get("dimensions") or c["review"].get("locations")]
    conflicts=(sized[0]["review"].get("mounting_conflicts",[])
               if not checked and len(sized)==1 and study.get("stage")=="read"
               and (sized[0].get("detail") or {}).get("version") else [])
    scoped=(usable[0] if not checked and len(usable)==1 and study.get("stage")=="read"
            and not historical_offer and usable[0]["detail"].get("version") else None)
    reviews=scoped["review"].get("design_reviews",[]) if scoped else []
    revise=[r for r in reviews if r["status"]=="resize"]
    gaps=list(dict.fromkeys(g for c in usable for g in c["review"]["gaps"]))
    actions=[]
    if ctx.get("related"):
        actions.append("已对照同一清单中的"+"、".join(i["name"] for i in ctx["related"][:4]))
    if study.get("dependencies"):
        actions.append("已关联当前设计中的配合零件和检查项")
    elif _requires_space(ctx):
        actions.append("当前模型里还没有这个零件，无法检查安装空间")
    if any(c.get("detail") for c in choices) and not (obsolete or expired):
        actions.append("已将商品详情与当前需求逐项比较")
    if any((c.get("detail") or {}).get("supplemented") for c in choices):
        actions.append("首批详情图依据不足，已继续查阅后续图片并检查参数冲突")
    if len(choices)>2:
        actions.append("前两件未能确认，已查阅同次初筛保留的备选商品")
    actions.extend(research.get("actions",[]))
    if not (obsolete or expired or historical_offer) and research.get("revision")==study.get("revision"):
        for hint in research.get("leads",[]):
            if (hint.get("kind")!="catalog_candidate" or hint.get("matched") is not False
                    or not all(hint.get(k)==study.get(k) for k in ("order","binding","screen","revision"))):
                continue
            for c in usable:
                d=c["detail"]
                if (c.get("url")!=hint.get("choice_url") or d.get("selected")!=hint.get("selected")
                        or d.get("stale") or d.get("version")!=hint["market"]["version"]):
                    continue
                c["review"]["catalog_hint"]=f"尺寸和电压范围与 {hint['publisher']} {hint['model']} 相同，厂家货号待确认。"
                actions.append(f"按品类复查发现 {hint['publisher']} {hint['model']} 与「{hint['selected']}」"
                               "标注的尺寸和工作电压范围相同。还需核实厂家货号，未采用这份资料判定适配。")
    if checked:
        status,summary="verified","已核实 "+checked[0]["detail"]["selected"]+" 的硬性接口规格"
        next_step="先检查实际安装和装配。购买前须另核同款、库存和配送。"
    elif expired and not obsolete:
        status,summary="pending","初筛已过期，原有候选仅供对照"
        next_step="继续选型时会重新搜索，再核对商品款式与参数。"
        study["recommendation"]=""
    elif obsolete or study.get("stage")=="screened":
        status,summary="pending","旧版记录仅供对照" if obsolete else "仍有候选未查完"
        next_step="重新选型以更新依据。" if obsolete else "继续选型时从尚未读取的商品开始。"
    elif any((c.get("detail") or {}).get("stale") for c in choices):
        status,summary="pending","商品详情已过期，原有结论仅供对照"
        next_step="需要重新查阅当前款式。"
        study["recommendation"]=""
    elif not usable:
        status,summary="mismatch","本轮没有符合条件的候选"
        next_step="需要更换候选，保留硬性要求。"
    else:
        status,summary="blocked",f"已查 {len(choices)} 件，暂不能确定购买款式"
        next_step=("先复核同款尺寸图、实测版本和测量范围，核清前不按该款修改设计。" if _DISPUTED_SIZE in gaps else
                   "按有依据的"+"、".join(r["label"] for r in conflicts)+"调整简模和对件，重新检查全部安装配合。"
                   if conflicts else
                   "根据有依据的尺寸调整机内布局，重新生成并检查安装和配合。" if "按所选款式调整占位并重查装配" in gaps or _OUTSIDE_SLOT in gaps else
                   "设计中还没有这个零件。继续设计时，先预留安装空间，再核对实物尺寸和孔位。" if "机内安装空间" in gaps else
                   "先核对舵机和运动件如何连接，再按输出轴需要转过的总角度复核款式。" if _TRAVEL_GAP in gaps else
                   "先确认本版主控板的下载口，再核对所选数据线的板端插头和数据传输能力。" if any(
                       c.get("key")=="usb_pair" and c.get("status")=="unknown"
                       for choice in usable for c in choice["review"]["checks"]) else
                   "缺少对应款式的资料，暂不把商品参数用于设计。")
    if revise and status=="blocked" and not conflicts:
        next_step=revise[0]["summary"]
    if historical_offer:
        notice="链接已过时，购买前需重新查看款式、包装、价格和库存。"
        actions.append("沿用同版同款的历史读数，仅作工程参考。"+notice)
        if checked:
            summary+="（仅作工程参考）"
        next_step+=notice
    study["verified"]=bool(checked)
    study["review"]=dict(status=status,summary=summary,actions=list(dict.fromkeys(actions)),
                         interface_basis=_interface_basis(ctx.get("interface")),choice_basis=_choice_basis(study),
                         gaps=gaps,next=next_step,requirements=[{k:r[k] for k in ("label","source","hard")} for r in ctx["requirements"]])
    decisions=[c["review"]["decision"] for c in choices if "decision" in c["review"]]
    if decisions and status!="pending":
        from .m2_decision import preference
        study["review"]["decision"]=max(decisions,key=preference)
    if ctx.get("envelope"):
        study["review"]["envelope"]=ctx["envelope"]
    follow_part=ctx.get("part") or (ctx.get("plug_trial") or {}).get("board")
    if not obsolete and follow_part:
        study["review"]["design_followup"]={
            "part":follow_part,"revision":study.get("revision"),
            "needs_geometry":bool(conflicts) or _requires_space(ctx) or "按所选款式调整占位并重查装配" in gaps or _OUTSIDE_SLOT in gaps,
            "existing_parts":[{k:x[k] for k in ("part","name")} for x in ctx.get("related",[])],
            "failed_checks":ctx.get("failed_checks",[]),"next":next_step}
        if conflicts:
            study["review"]["design_followup"].update(mounting_conflicts=conflicts,
                choice_version=sized[0]["detail"]["version"],selected=sized[0]["detail"]["selected"])
        if reviews:
            follow=study["review"]["design_followup"]
            follow.update(choice_version=scoped["detail"]["version"],selected=scoped["detail"]["selected"],
                          design_reviews=[dict(area=r["area"],basis=r.get("basis","merchant"),
                                               status=r["status"],signals=r["signals"]) for r in reviews])
            if any(r["area"] in ("body","panel","plug") for r in revise):
                follow["needs_geometry"]=True
            if any(r["area"]=="control" for r in revise):
                follow["needs_control_review"]=True
    if checked:
        study["recommendation"]=summary+"。"+next_step
        study["message"]="已核实所列硬性规格，安装和整机性能仍需独立验证。"
    elif status=="mismatch":
        study["recommendation"]=summary+"。"+next_step
    if historical_offer:
        study["message"]="本次工程复核沿用同款历史记录。"+notice
        if not checked:
            study["recommendation"]=""
    return study


def proof_key(study):
    return digest([study.get("binding"),study.get("revision"),study.get("screen"),
                   [(c.get("url"),(c.get("detail") or {}).get("version")) for c in study["choices"]]])
