"""Match a power output's current to the required rail and physical connector.

Only complete public rows of the selected variant are considered. A merchant
can contradict the bill, never certify an output or a programming interface.
"""
import re
import unicodedata

from . import m2_usb


_OUTPUT={"输出接口","输出端口","输出口","usb输出接口","输出接口类型","输出插座","电源输出接口",
         "输出接口规格","输出接头","输出端接口","outputport","outputconnector","outputinterface",
         "poweroutputport","poweroutputconnector","usboutputconnector","usboutputport"}
_INPUT={"输入插头","电源插头","输入接口","电源输入插头","电源端插头","输入端接口","输入端插头",
        "inputconnector","inputplug","powerplug","powerinputplug"}
_RATING={"输出","额定输出","输出规格","输出参数","直流输出","额定直流输出","标称输出","电源输出","usb输出",
         "输出档位","额定输出参数","输出电压/电流","输出电压及电流","output","ratedoutput","dcoutput",
         "outputratings","outputrating","outputvoltage/current","usboutput"}
_SINGLE={"单口输出","单口额定输出","单口输出规格","单端口输出","单口输出参数","单口独立输出"}
_TAG=re.compile(r"(?:(?:usb)?type|usb)([ac][1-9]?)(?:口|端口)?(?:单口|单独|独立)?(?:额定)?"
                r"(?:输出|输出参数|输出规格|输出档位|output)")
_POOLED=re.compile(r"共享|合计|总输出|输出总|多口|双口|同时输出|功率分配|组合输出|"
                   r"(?:usb|type)?[ac][1-9]?(?:口)?[+和及](?:usb|type)?[ac][1-9]?(?:口)?输出")
_CONDITIONAL=re.compile(r"协议|快充|协商|(?:pd|qc|pps)\d*(?:\.\d+)?",re.I)
_VALUE=r"(\d{1,5}(?:\.\d{1,5})?)"
_CURRENT=re.compile(_VALUE+r"\s*(mA|A|安培?|毫安)")
_PAIR=re.compile(r"(?:DC\s*)?"+_VALUE+r"\s*(mV|V|VDC|伏特?)\s*(?:[/⎓·=]|直流)?\s*"
                 +_VALUE+r"\s*(mA|A|安培?|毫安)")
_SPLIT=re.compile(r"[,、;]|(?:\s+或\s+)|(?<=[A安])\s*/\s*(?=\d)")
_LEAD=re.compile(r"(?:供电|取电|电源)(?:引线|线|电缆)|(?:usb|电源)开尾线")


def _text(s):
    return unicodedata.normalize("NFKC",str(s)).strip()


def pairing(item,items,design):
    """Link a single wired source and open-ended lead on this bill only.

    A data cable, a BOM neighbour or a search phrase is not a power path.
    Free text can locate the lead but cannot set its connector requirement.
    """
    if not item.get("part") and not _LEAD.search(m2_usb._key(item.get("name",""))):
        return
    systems=design.get("systems") or {}
    components=systems.get("components",[])
    sources=[c.get("part") for c in components if c.get("role")=="supply"]
    if len(sources)!=1 or not sources[0]:
        return
    source=sources[0]
    supplies=[(n,r) for n,r in enumerate(items,1) if r.get("part")==source]
    leads=[(n,r) for n,r in enumerate(items,1) if _LEAD.search(m2_usb._key(r.get("name","")))]
    if len(supplies)!=1 or len(leads)!=1:
        return
    (s,supply),(l,lead)=supplies[0],leads[0]
    if (item not in (supply,lead) or s==l or
            not all(re.fullmatch(r"1(?:条|根|只|个|件|套)?",m2_usb._key(r.get("quantity",""))) for r in (supply,lead))):
        return
    wires={frozenset(w) for w in systems.get("wires",[]) if isinstance(w,(list,tuple)) and len(w)==2
           and all(isinstance(node,str) for node in w)}
    if not any(all(frozenset((source+"."+terminal,part+"."+terminal)) in wires for terminal in ("pos","neg"))
               for c in components if (part:=c.get("part")) and part!=source):
        return
    detail=m2_usb._key(lead.get("detail",""))
    refs=set(re.findall(r"第(\d+)(?:项|行)",detail))
    if ("usb" not in m2_usb._key(lead.get("name","")) or not re.search(r"开尾|裸线|散线|剥线端",detail)
            or re.search(r"数据|下载|编程|设备端.{0,5}(?:usb|type)|双头|两头|转接头|备选|不接|不适配|另接|另一个",detail)
            or refs and refs!={str(s)}
            or not re.search(rf"(?:适配|连接|接入|接)第{s}(?:项|行)|(?:电源|适配器)(?:至|到|引出|接至)",detail)):
        return
    from .m2_requirements import _CAPS
    def types(row,end,bases):
        return {p for spec in row.get("specs",[]) if spec.get("basis") in bases
                for p in ("a","c") if re.fullmatch(_CAPS["usb_"+p+"_"+end][1],_text(spec["value"]),re.I)}
    fixed=types(lead,"plug",{"user","design"})
    assumed=types(lead,"plug",{"assumption"})
    sockets=types(supply,"output",{"user","design"})
    if not any(re.fullmatch(r"(?:支持)?USB\s*供电|"+_CAPS["usb_output"][1],_text(spec["value"]),re.I)
               for spec in supply.get("specs",[]) if spec.get("basis") in {"user","design"}) and not sockets:
        return
    targets=(fixed|sockets) or assumed
    plug=next(iter(targets)) if len(targets)==1 else ""
    return dict(role="source" if item==supply else "lead",source=s,lead=l,plug=plug,
                fixed=bool(plug and fixed),assumed=bool(plug and not fixed and not sockets))


def reference(ctx):
    pair=ctx.get("power_pair")
    if not pair:
        return
    location=f"第{pair['source']}项电源与第{pair['lead']}项供电线"
    if not pair["plug"]:
        return location+"须配套，插头类型未定。先核对同一输出口的电压、电流，再配开尾线。"
    port="USB-"+pair["plug"].upper()
    reason="引线设计要求" if pair["fixed"] else "暂按可换线假设" if pair["assumed"] else "电源指定"
    return location+f"配套，{reason} {port}。优先复查该口单独输出的电压和电流，其他口须另核引线。"


def direct(ctx,claims):
    """The same port must cover the load. A match is still only a merchant claim."""
    pair=ctx.get("power_pair") or {}
    if pair.get("role")!="source" or not pair.get("plug"):
        return None
    ratings=[(c.get("at_port",""),c["value"]) for c in claims if c and c.get("unit")=="A"]
    floor=[r["value"] for r in ctx["requirements"] if r["hard"] and r["key"]=="output_current"
           and r["op"]==">=" and r["unit"]=="A"]
    return bool(floor and ratings and len(ratings)==len(claims) and all(c==ratings[0] for c in ratings)
                and re.fullmatch("USB-"+pair["plug"].upper()+r"[1-9]?",ratings[0][0])
                and ratings[0][1]>=max(floor))


def _profiles(value):
    parts=_SPLIT.split(_text(value))
    if not 1<=len(parts)<=12:
        return {}
    options={}
    for part in parts:
        match=_PAIR.fullmatch(part.strip())
        if not match:
            return {}
        volts=round(float(match[1])*(.001 if match[2]=="mV" else 1),8)
        amps=round(float(match[3])*(.001 if match[4] in ("mA","毫安") else 1),8)
        if not 0<volts<=1000 or not 0<amps<=1000:
            return {}
        options.setdefault(volts,set()).add(amps)
    return options


def _scalar_current(label,value):
    suffix=re.search(r"\((mA|A)\)$",_text(label))
    raw=_text(value)
    if suffix and re.fullmatch(_VALUE,raw):
        raw+=suffix[1]
    if m:=_CURRENT.fullmatch(raw):
        return float(m[1])*(.001 if m[2] in ("mA","毫安") else 1)


def _targets(context):
    rules=[r for r in context.get("requirements",[]) if r.get("hard")]
    keys={r["key"] for r in rules}
    volts={r["value"] for r in rules if r["key"]=="output_voltage" and r.get("op")=="=" and r.get("unit")=="V"}
    outputs={k for k in ("a","c") if "usb_"+k+"_output" in keys}
    return keys,outputs,next(iter(volts)) if len(volts)==1 else None


def _named(result,profiles,names,invalid,declared,outputs,voltage,context,limits):
    """Choose one complete independent port, never the sum of port ratings."""
    kinds={p[0] for p in names}
    if len(outputs)>1 or declared and not kinds<=declared:
        return
    eligible={p for p in names if not outputs or p[0] in outputs}
    if not eligible:
        return
    # A port and its numbered siblings may name the same physical socket.
    if any(len(p)>1 and p[0] in eligible for p in eligible):
        return
    unreported=bool((outputs or declared)-kinds)
    candidates=[]
    other_rails={}
    for port in sorted(eligible):
        if port in invalid:
            continue
        entries=[(i,options) for i,p,options in profiles if p==port]
        amps={a for _,options in entries for a in options.get(voltage,())}
        if len(amps)==1:
            current,=amps
            locators=[i for i,options in entries if voltage in options]
            candidates.append((current,port,locators))
        elif not amps:
            rails={v for _,options in entries for v in options}
            if len(rails)==1:
                other_rails[entries[0][0]]=next(iter(rails))
    if not candidates:
        if not unreported and len(other_rails)==len(eligible) and len(set(other_rails.values()))==1:
            for i,v in other_rails.items():
                result[i]["output_voltage"]=dict(value=v,unit="V")
        return
    if unreported or len(eligible)>1:
        # A weak port alone cannot rule out a compatible second port. Only
        # compare the strongest rating for a minimum-current requirement.
        minimum=[r for r in context["requirements"] if r.get("hard") and r["key"]=="output_current"]
        if not minimum or any(r.get("op")!=">=" or r.get("unit")!="A" for r in minimum):
            return
        if ((unreported or len(candidates)+len(other_rails)!=len(eligible))
                and max(a for a,_,_ in candidates)<max(r["value"] for r in minimum)):
            return
    preferred=(context.get("power_pair") or {}).get("plug")
    matching=[c for c in candidates if c[1][0]==preferred]
    if matching and len(candidates)>1 and max(matching)[0]>=max(r["value"] for r in minimum):
        candidates=matching
    amps,port,locators=max(candidates)
    # A lower rating for the whole adapter contradicts the selected port.
    # A higher headline rating never increases that port's own current.
    if any(a<amps for a in limits):
        return
    for i in locators:
        result[i]["output_voltage"]=dict(value=voltage,unit="V")
        result[i]["output_current"]=dict(value=amps,unit="A",at_v=voltage,at_port="USB-"+port.upper())


def collect(lines,context):
    """Return facts grouped by line index. Ignore ratings for other ports."""
    keys,outputs,voltage=_targets(context)
    if not keys.intersection({"usb_a_plug","usb_c_plug","output_current","output_voltage","usb_output"}) and not outputs:
        return {}
    result={}
    profiles=[]
    ports=set()
    declared=set()
    invalid=set()
    conditional=set()
    pooled=False
    ambiguous=False
    named_ports=set()
    scalars=[]
    single=set()
    limits=[]
    rails=set()
    for i,(name,original) in enumerate(lines):
        key=m2_usb._key(name).replace("-","")
        value=_text(original)
        if key in _INPUT and keys.intersection({"usb_a_plug","usb_c_plug"}):
            # Require a plug type, not a host data socket or the cable's device end.
            if not re.search(r"(?:公头|公插|插头|male|plug)$",value,re.I):
                continue
            plug=m2_usb._connector(value)
            if plug in ("USB-A","USB-C"):
                result[i]={"usb_"+p+"_plug":dict(value=plug=="USB-"+p.upper(),unit="")
                           for p in ("a","c") if "usb_"+p+"_plug" in keys}
            continue
        if not (outputs or keys.intersection({"output_voltage","output_current","usb_output"})):
            continue
        if _POOLED.search(key) or ("输出" in key and _CONDITIONAL.search(key)):
            pooled=True
            result[i]={}
            # A conditional or combined mode cannot establish an independent
            # port rating. Its socket can still be a second, unrated outlet.
            conditional.update(re.findall(r"(?:usb(?:type)?|type)([ac][1-9]?)",key))
            if key in {"总输出","额定总输出","整机总输出","usb总输出","总额定输出"}:
                limits.extend(_profiles(value).get(voltage,()))
            continue
        if key in ("输出电流","outputcurrent","输出电流(a)","输出电流(ma)","outputcurrent(a)","outputcurrent(ma)"):
            scalars.append(i)
            continue
        if key in _OUTPUT or key=="usb输出" and not _profiles(value):
            sockets=[m2_usb._connector(v,socket=True) for v in re.split(r"[,、+和及/]",value)]
            if not sockets or not all(s in ("USB-A","USB-C","USB-B") for s in sockets):
                ambiguous=True
                continue
            kinds={s[-1].lower() for s in sockets}
            ports.update(kinds)
            declared.update(kinds)
            result[i]={"usb_"+p+"_output":dict(value=p in kinds,unit="") for p in outputs}
            result[i]["usb_output"]=dict(value=True,unit="")
            continue
        tag=_TAG.fullmatch(key)
        if not tag and key not in _RATING and key not in _SINGLE:
            continue
        options=_profiles(value)
        if key in _SINGLE:
            single.add(i)
            if not options:
                ambiguous=True
        if tag:
            port=tag[1]
            ports.add(port[0])
            named_ports.add(tag[1])
            result[i]={}
            if not options:
                invalid.add(port)
            elif port[0] in outputs or not outputs and "usb_output" in keys:
                result[i]["usb_output"]=dict(value=True,unit="")
                if port[0] in outputs:
                    result[i]["usb_"+port[0]+"_output"]=dict(value=True,unit="")
        elif not options and _CONDITIONAL.search(value):
            pooled=True
            result[i]={}
        if options:
            profiles.append((i,tag[1] if tag else None,options))
            rails.update(options)
    # A figure for the entire unit must not overrule the selected rail.
    # Empty entries consume an unscoped row before the generic scalar reader.
    if len(rails)>1 or ambiguous or pooled or named_ports or single or len(ports)>1 or (outputs and ports and ports!=outputs):
        result.update((i,{}) for i in scalars)
    if named_ports or single:
        # A single-rail adapter cannot deliver more than its own stated
        # current. Do not use the scalar as a rating for any one of its ports.
        limits.extend(a for i,p,opts in profiles if p is None and i not in single for a in opts.get(voltage,()))
        if len(rails)<=1 and len(ports)<=1:
            for i in scalars:
                if (a:=_scalar_current(*lines[i])) is not None:
                    limits.append(a)
    if named_ports:
        limits.extend(a for i,_,opts in profiles if i in single for a in opts.get(voltage,()))
        result.update((i,{}) for i,p,_ in profiles if p is None)
        if not ambiguous and voltage is not None and (outputs or "usb_output" in keys):
            _named(result,profiles,named_ports|conditional,invalid,declared,outputs,voltage,context,limits)
        return result
    # A total or unspecified port cannot supply the rating of a particular
    # port on a combination adapter. Never pair 5 V on one row with 9 V's amps.
    for i,port,options in profiles:
        selected={}
        if (ambiguous or pooled and not single or single and i not in single
                or len(ports)>1 or outputs and ports and ports!=outputs):
            result[i]={}
            continue
        if voltage is not None:
            if voltage in options:
                selected["output_voltage"]=dict(value=voltage,unit="V")
                amps=options[voltage]
                selected["output_current"]=(dict(value=next(iter(amps)),unit="A",at_v=voltage)
                                            if len(amps)==1 and not any(n<max(amps) for n in limits) else None)
                if selected["output_current"] and len(declared)==1 and context.get("power_pair"):
                    selected["output_current"]["at_port"]="USB-"+next(iter(declared)).upper()
            elif len(options)==1:
                selected["output_voltage"]=dict(value=next(iter(options)),unit="V")
        if selected:
            result[i]=selected
    return result


def quoted_fields(fields,context,selected,*,consumed=None):
    """Untrusted extracts require the quoted whole row, variant and locator."""
    lines=[]
    sources=[]
    indices=[]
    for index,f in enumerate(fields):
        if (not selected or f.get("variant")!=selected or not isinstance(f.get("quote"),str)
                or not re.fullmatch(r"参数表(?:第[1-9]\d*行)?|详情图[1-9]\d*",f.get("source",""))):
            continue
        row=re.fullmatch(r"([^:=|]{1,60})[:=|](.{1,180})",_text(f["quote"]))
        if (not row or m2_usb._key(row[1])!=m2_usb._key(f.get("name",""))
                or _text(row[2])!=_text(str(f.get("value",""))+str(f.get("unit","")))):
            continue
        lines.append((row[1],row[2]))
        sources.append(f["source"])
        indices.append(index)
    for i,claims in collect(lines,context).items():
        if consumed is not None:
            consumed.add(indices[i])
        for k,value in claims.items():
            if value:
                yield dict(key=k,**value,source="商品声明 · "+sources[i],authoritative=False)
