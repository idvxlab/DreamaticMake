"""Variant-scoped warnings for a committed control plan. No CAD or purchase decisions."""
from __future__ import annotations

from collections import defaultdict
import re

from .m2_requirements import _clean
from .m2_visible_section import _matches
from .m6_control import _drive
from . import m2_pin_functions


_MIXED=re.compile(r"混款|混装|混合装|混发|多种规格|多规格|多型号|多版本|随机|任选|全系列|各规格|多款|通用参数|"
                  r"不同(?:型号|版本|规格|款式)|示例|示意|暂定|估算|试算|假设|仅[供作]参考|以实物为准|样图|举例|"
                  r"\b(?:example|assumed|estimated|various models|mixed|for reference only)\b",re.I)
_IDENTITY={"型号","产品型号","规格型号","商品型号","对应型号","适用型号","货号","款式","sku","model","model number"}
_PIN=re.compile(r"gp(?:io)?([0-9]{1,3})")
_POWER=("vsys","vbus","vin","vcc","vdd","raw","3v3","5v","gnd")
_YES={"支持","可以","是","有","可用","已引出","引出","可接","yes","supported","available"}
_NO={"不支持","不可用","无","否","无此脚","没有","不存在","未引出","不引出","禁用","未开放",
     "无法使用","不可接","不允许","禁止","no","unavailable","unsupported","notsupported","notexposed"}
_MISSING={"未引出引脚","未引出gpio","不可用引脚","禁用引脚","不可用gpio","不可用gpio引脚",
          "不支持的引脚","未引出的引脚","不支持gpio","未引出gpio引脚","未引出的gpio"}
_FRAME={"pwm帧频","pwm频率","pwm信号频率","pwm控制频率","pwm输入频率","pwm帧频率","控制信号频率",
        "输入信号频率","脉冲频率","信号帧频","帧频","pwmfrequency","pwmframefrequency","framerate"}
_PERIOD={"pwm帧周期","pwm周期","pwm信号周期","帧周期","脉冲周期","信号帧周期","pwmperiod","frameperiod"}
_PULSE={"脉宽","pwm脉宽","输入脉宽","信号脉宽","控制脉宽","pwm信号脉宽","pwm控制脉宽","控制信号脉宽",
        "脉冲宽度","控制脉冲宽度","pwm脉冲宽度","信号范围","控制信号范围","pulsewidth","pwmpulsewidth"}
_SCALE={"hz":1,"khz":1000,"赫兹":1,"千赫兹":1000,"us":1,"usec":1,"μs":1,"μsec":1,"微秒":1,
        "ms":1000,"msec":1000,"毫秒":1000,"v":1,"vdc":1,"伏":1,"伏特":1,"mv":.001}
_NUMBER=r"([0-9]{1,8}(?:\.[0-9]{1,8})?|\.[0-9]{1,8})"
_UNIT=r"(k?Hz|千?赫兹|[uμm]s(?:ec)?|[微毫]秒|m?V|VDC|伏特?)?"
_INTERVAL=re.compile(_NUMBER+_UNIT+r"(?:[-–—~至到]"+_NUMBER+_UNIT+r")?",re.I)


def _compact(text):
    return _clean(text).replace(" ","").casefold()


def _rows(evidence):
    """Retain only whole, labelled original fields from a bound variant."""
    heading,variant=evidence.get("heading"),evidence.get("variant")
    quotes=evidence.get("quotes")
    if (not _clean(heading) or not _clean(variant) or not _matches(heading,[variant])
            or re.search(r"(?:款|版|°|度)\s*[/、或]\s*\S|可选|二选一|组合款",_clean(variant))
            or not isinstance(quotes,list) or len(quotes)>128 or _MIXED.search(_clean(variant))):
        return []
    rows=[]
    for quote in quotes:
        text=_clean(quote)
        if len(text)>480 or _MIXED.search(text):
            return []
        fields=re.split("[:=]",text,maxsplit=1)
        if len(fields)!=2:
            return []
        label,value=(s.strip() for s in fields)
        if not label or not value:
            return []
        if label.casefold() in _IDENTITY and _compact(value) not in (_compact(heading),_compact(variant)):
            if not re.search(r"(?<![a-z0-9])"+re.escape(value.casefold())+r"(?![a-z0-9])",_clean(variant).casefold()):
                return []
        if label in ("参数范围","说明","备注","适用版本","适用范围","适用款式","版本") and re.search(
                r"[/、或]|共用|两款|两种|多个|系列通用|可选",value):
            return []
        if re.search(r"[\[(](?:[Mμmu]S|Ms|MV|mHz)[\])]",label):
            value="?"
        rows.append((_compact(label),value))
    return rows


def _range(value,domain,header="",*,single=False):
    """No guessed units, central pulses, conditional values, or alternative modes."""
    text=value.replace(" ","")
    match=_INTERVAL.fullmatch(text)
    if not match or not single and not match[3]:
        return None
    units={u.casefold() for u in (header,match[2],match[4]) if u}
    valid={"frequency":{"hz","khz","赫兹","千赫兹"},"time":{"us","usec","μs","μsec","微秒","ms","msec","毫秒"},
           "voltage":{"v","vdc","mv","伏","伏特"}}[domain]
    if (not units or not units<=valid or len({_SCALE[u] for u in units})!=1 or
            re.search(r"MHZ|MHz|mHz|MV|[uμmM]S|Ms",text)):
        return None
    scale=_SCALE[next(iter(units))]
    lo,hi=round(float(match[1])*scale,8),round(float(match[3] or match[1])*scale,8)
    if not 0<lo<=hi or not single and lo==hi:
        return None
    return lo,hi


def _servo(rows,drive):
    hz,low,high=drive
    claims=defaultdict(list)
    for name,value in rows:
        header=re.fullmatch(r"(.+?)(?:\(([^()]+)\)|\[([^\[\]]+)\])",name)
        unit=(header[2] or header[3]) if header else ""
        raw=header[1] if header else name
        key=raw.removesuffix("范围").removesuffix("range")
        if key in _FRAME:
            claims["servo_frame"].append(_range(value,"frequency",unit,single=True))
        elif key in _PERIOD:
            span=_range(value,"time",unit,single=True)
            claims["servo_frame"].append((1e6/span[1],1e6/span[0]) if span else None)
        elif key in _PULSE or raw in _PULSE:
            claims["servo_pulse"].append(_range(value,"time",unit))
    result=[]
    for kind,ranges in claims.items():
        frame=kind=="servo_frame"
        a,b=(hz,hz) if frame else (low,high)
        record=dict(kind=kind,status="check",required_min=a,required_max=b)
        if None not in ranges and len(set(ranges))==1:
            lo,hi=ranges[0]
            record.update(min=lo,max=hi)
            if lo>a+1e-7 or hi<b-1e-7:
                record["status"]="resize"
        result.append(record)
    return result


_SPAN_LABELS={"操作角度","工作角度","可控总摆角","舵机可控总摆角","总摆角","总转角","总行程角","可用总摆角",
              "总旋转角度","可控总转角","operatingangle","totalangulartravel","totalrotationangle"}
_ANGLE=re.compile(r"([0-9]{1,3}(?:\.[0-9]{1,4})?)(?:°|度|deg(?:rees?)?)"
                  r"(?:[±]([0-9]{1,2}(?:\.[0-9]{1,4})?)(?:°|度|deg(?:rees?)?))?",re.I)


def _scale_check(rows,signals,ctx,evidence):
    """An explicitly hypothetical scale check, never an endpoint or SKU rating.

    'Operating angle' need not be the total electrical travel. The sensitivity
    estimate is useful for choosing a bench test, not for rejecting the sale.
    """
    if any(s["status"]=="resize" for s in signals):
        return
    pulse=next((s for s in signals if s["kind"]=="servo_pulse" and "min" in s),None)
    if not pulse or not 0<pulse["min"]<pulse["max"]<=10000:
        return
    if re.search(r"连续旋转|无限旋转|连续转动|转速控制|多圈|continuous|360\s*(?:°|度)",
                 " ".join([_clean(evidence["variant"]),*(a+b for a,b in rows)]),re.I):
        return
    candidates=[value for name,value in rows if name in _SPAN_LABELS]
    if len(candidates)!=1 or not (angle:=_ANGLE.fullmatch(candidates[0].replace(" ",""))):
        return
    nominal,delta=float(angle[1]),float(angle[2] or 0)
    if not 0<nominal-delta<=nominal+delta<360:
        return
    # Require the actual direct-coaxial output and the same revision's
    # travel rule. A generic actuator envelope or a linkage is insufficient.
    info=ctx.get("installation") or {}
    from .m6_drive_load import direct_travel
    target=direct_travel(info.get("design") or {},ctx.get("part"),info.get("checks") or [],
                         info.get("measurements") or {})
    if not target or not any(r.get("key")=="servo_travel" and r.get("basis")=="design" and
                             r.get("hard") is True and r.get("op")==">=" and r.get("value")==target
                             for r in ctx.get("requirements",[])):
        return
    scale=(pulse["required_max"]-pulse["required_min"])/(pulse["max"]-pulse["min"])
    if not 0<scale<=1:
        return
    return dict(kind="servo_scale",status="check",basis="linear_assumption",
                target_deg=target,marked_deg=nominal,tolerance_deg=delta,
                estimate_deg=round(nominal*scale,6),low_deg=round((nominal-delta)*scale,6),
                high_deg=round((nominal+delta)*scale,6))


def _scale_note(row):
    target,estimate=row["target_deg"],row["estimate_deg"]
    mark=f"{row['marked_deg']:g}°"
    bounds=""
    if row["tolerance_deg"]:
        mark+=f"±{row['tolerance_deg']:g}°"
        bounds=f"（按角度公差约 {row['low_deg']:g}–{row['high_deg']:g}°）"
    risk=("可能达不到目标。" if row["high_deg"]<target else
          "可能超出目标，需检查限位和干涉。" if row["low_deg"]>target else "")
    return (f"本版直驱需摆动 {target:g}°。若标注的 {mark} 对应整段脉宽且线性变化，"
            f"预计摆动 {estimate:g}°{bounds}。"+risk)


def _denied(value):
    return True if value in _NO else False if value in _YES else None


def _gpio(rows,pin,kind):
    """GPIO numbers only. Physical header pin numbers are not GPIO identifiers."""
    states=[]
    function={"gpio_pwm":{"pwm","pwm输出","舵机信号","舵机信号输出","输出","数字输出"},
              "gpio_input":{"输入","数字输入","按键输入","开关输入"},
              "gpio_output":{"输出","数字输出"}}[kind]
    for label,raw in rows:
        value=_compact(raw)
        if label in _MISSING:
            pins=[_PIN.fullmatch(t) for t in re.split("[、,;]",value)]
            if all(pins) and any(int(match[1])==pin for match in pins):
                states.append(True)
            continue
        match=_PIN.match(label)
        if not match or int(match[1])!=pin:
            continue
        suffix=label[match.end():].removeprefix("引脚").removeprefix("是否支持")
        if suffix in function or suffix in ("可用","是否可用","是否引出","引出"):
            states.append(_denied(value))
        elif not suffix:
            if value in _YES|_NO:
                states.append(_denied(value))
            elif value in ("仅输入","仅支持输入","只能输入","inputonly"):
                states.append(kind!="gpio_input")
            elif value in ("仅输出","仅支持输出","只能输出","outputonly"):
                states.append(kind=="gpio_input")
            elif any(value==prefix+fn for fn in function for prefix in ("无","不支持","禁止","不可","不能")):
                states.append(True)
            elif any(value==fn+suffix for fn in function for suffix in ("不可用","不支持","禁用")):
                states.append(True)
            elif any(value==prefix+fn for fn in function for prefix in ("","支持","可")):
                states.append(False)
            else:
                states.append(None)
    if states:
        return dict(kind=kind,status="resize" if all(s is True for s in states) else "check",pin=pin)


def _supply(systems,component):
    """Read the named positive terminal and a wired supply; never parse design prose."""
    part=component["part"]
    terminals=component.get("terminals")
    labels=[terminals.get("pos") if isinstance(terminals,dict) else None]
    for point in systems.get("isolation") or []:
        if isinstance(point,dict) and point.get("part")==part and isinstance(point.get("pins"),dict):
            labels.append(point["pins"].get("pos"))
    names={_compact(x) for x in labels if x and _compact(x)!="pos"}
    name=next(iter(names)) if len(names)==1 and names<=set(_POWER)-{"gnd"} else None
    wires=set()
    for item in systems.get("wires") or []:
        if isinstance(item,dict):
            item=[item.get("from"),item.get("to")]
        if isinstance(item,list) and len(item)==2 and all(isinstance(x,str) for x in item):
            wires.add(frozenset(item))
    supplies=[p for p in systems.get("components",[]) if p.get("role")=="supply" and p.get("part")]
    if len(supplies)!=1 or not all(frozenset((f"{supplies[0]['part']}.{port}",f"{part}.{port}")) in wires
                                   for port in ("pos","neg")):
        return name,None
    voltage=supplies[0].get("v")
    return name,voltage if type(voltage) in (int,float) and 0<voltage<=24 else None


def controller_supply(systems,component):
    """Identify a wired controller input, without inferring a pin from a model name."""
    part=component.get("part")
    if (not part or component.get("role")!="controller"
            or (systems.get("control") or {}).get("controller")!=part
            or sum(p.get("part")==part for p in systems.get("components",[]))!=1):
        return None
    terminal,rail=_supply(systems,component)
    if rail is not None:
        return dict(terminal=terminal,rail=rail)


_INPUT_LABEL=re.compile(r"(vsys|vbus|vin|vcc|vdd|raw|3v3|5v)(引脚|pin)?"
                        r"(?:输入电压(?:范围)?|供电电压(?:范围)?|供电范围|inputvoltage(?:range)?|supplyvoltage(?:range)?)")


def _input_pin(label):
    match=_INPUT_LABEL.fullmatch(_compact(label))
    if match and (match[2] or not match[1][0].isdigit()):
        return match[1]


def _input_range(value):
    # A nominal value, absolute maximum or switchable settings do not
    # describe an interval of permitted rail voltages.
    if re.search(r"\d\s+\d|[.]\s+\d|\d\s+[.]",value):
        return None
    return _range(re.sub(r"\s+to\s+","~",value,flags=re.I),"voltage")


_INPUT_ROW=re.compile(r"([^:|=]+?)(?::\s*\||[:|=])([^:|=]+)")


def input_rating(line):
    """A single named power input in a complete manufacturer's table row."""
    row=_INPUT_ROW.fullmatch(_clean(line))
    if row and (pin:=_input_pin(row[1])) and (span:=_input_range(row[2].strip())):
        return dict(kind="terminal_range",key="terminal_voltage",terminal=pin,value=list(span),unit="V")


def input_field(field,ctx,*,manufacturer=False):
    """Replay the complete original row and restrict it to the wired rail."""
    rule=next((r for r in ctx.get("requirements",[]) if r.get("key")=="terminal_voltage" and r.get("hard")),None)
    if not rule or not rule.get("terminal"):
        return
    line=field.get("excerpt" if manufacturer else "quote")
    claim=input_rating(line)
    if manufacturer:
        if (not claim or not isinstance(field.get("value"),list) or any(type(n) not in (int,float) for n in field["value"])
                or any(field.get(k)!=v for k,v in claim.items())):
            return
    else:
        if not re.fullmatch(r"参数表(?:第[1-9]\d*行)?|详情图[1-9]\d*",_clean(field.get("source"))):
            return
        name=_compact(field.get("name"))
        value=_compact(field.get("value"))+_compact(field.get("unit"))
        row=_INPUT_ROW.fullmatch(_clean(line))
        if not row or _compact(row[1])!=name or _compact(row[2])!=value:
            return
        if not claim and _denied_input([(_compact(row[1]),row[2])],rule):
            return dict(kind="terminal_denied",key="terminal_voltage",terminal=rule["terminal"],value=False,unit="")
    if claim and claim["terminal"]==rule["terminal"]:
        return {**claim,"kind":"operating_range"}


def _denied_input(rows,rule):
    return any(s["kind"]=="supply_pin" and s["status"]=="resize"
               for s in _power(rows,rule["terminal"],rule["value"]))


def input_rows(evidence,ctx):
    """Offer the same selected-row evidence to both comparison and variant screening."""
    rule=next((r for r in ctx["requirements"] if r.get("key")=="terminal_voltage" and r.get("hard")),None)
    if not rule or not (pin:=rule.get("terminal")):
        return
    rows=_rows(evidence)
    # A supply pin that is explicitly unavailable cannot be used, even
    # when the internal rail on that board has a suitable operating range.
    exclusions=[i for i,row in enumerate(rows,1) if _denied_input([row],rule)]
    if exclusions:
        claim=dict(kind="terminal_denied",terminal=pin,value=False,unit="") if _denied_input(rows,rule) else None
        for i in exclusions:
            yield i,evidence["quotes"][i-1],claim
        return
    for i,(label,raw) in enumerate(rows,1):
        if _input_pin(label)==pin:
            span=_input_range(raw)
            claim=dict(kind="operating_range",terminal=pin,value=list(span),unit="V") if span else None
            yield i,evidence["quotes"][i-1],claim


def _power(rows,terminal,voltage):
    pin_states=[]
    spans=[]
    for label,raw in rows:
        value=_compact(raw)
        if terminal and label.startswith(terminal):
            suffix=label[len(terminal):].removeprefix("引脚")
            if _input_pin(label)==terminal and voltage is not None:
                spans.append(_input_range(raw))
            elif suffix in ("","供电","输入","外部供电","外接供电","电源输入","供电输入","是否引出","是否可用"):
                if value in {"仅输出","仅限输出","只允许输出","禁止接入电源","不支持供电","禁止供电","不支持外部供电",
                             "禁止输入","不支持输入","不可供电","不可接入电源","outputonly"}:
                    pin_states.append(True)
                elif voltage is not None and re.fullmatch(
                        r"(?:不支持|禁止|不可接|不能接|禁止接入)"+re.escape(f"{voltage:g}v")+r"(?:输入|供电)?",value):
                    pin_states.append(True)
                else:
                    pin_states.append(_denied(value))
            elif voltage is not None and suffix in (f"{voltage:g}v输入",f"{voltage:g}v供电"):
                pin_states.append(_denied(value))
        elif terminal and label in ("供电引脚","电源输入引脚","供电端子","供电接口"):
            if value in ("无"+terminal,"不支持"+terminal,terminal+"不可用",terminal+"未引出"):
                pin_states.append(True)
            elif terminal!="vbus" and voltage is not None and value in ("仅usb","仅usb供电","usbonly"):
                pin_states.append(True)
            elif value==terminal:
                pin_states.append(False)
        elif terminal and terminal!="vbus" and voltage is not None and label in (
                "外部供电","外接供电","外部电源输入","外接电源输入","外部引脚供电"):
            pin_states.append(_denied(value))
        elif terminal and voltage is not None and label in ("供电方式","供电模式","电源输入方式"):
            only=re.fullmatch(r"(?:仅|只支持|仅支持|仅限)(usb|vbus|vsys|vin)(?:供电)?",value)
            if only or value=="usbonly":
                pin=only[1] if only else "usb"
                if terminal!=("vbus" if pin=="usb" else pin):
                    pin_states.append(True)
    results=[]
    if pin_states:
        results.append(dict(kind="supply_pin",status="resize" if all(v is True for v in pin_states) else "check"))
    if spans:
        record=dict(kind="supply_voltage",status="check",required_min=voltage,required_max=voltage)
        if None not in spans and len(set(spans))==1:
            lo,hi=spans[0]
            record.update(min=lo,max=hi)
            if not lo<=voltage<=hi:
                record["status"]="resize"
        results.append(record)
    return results


def _note(signal,terminal):
    if details:=m2_pin_functions.note(signal):
        return details
    kind=signal["kind"]
    if kind.startswith("gpio_"):
        use={"gpio_input":"输入","gpio_output":"输出","gpio_pwm":" PWM 输出"}[kind]
        return f"GPIO{signal['pin']}{use}"
    if kind=="supply_pin":
        return (terminal.upper() if terminal else "外部引脚")+"供电"
    unit={"servo_frame":"Hz","servo_pulse":"μs","supply_voltage":"V"}[kind]
    label={"servo_frame":"舵机帧频","servo_pulse":"舵机脉宽","supply_voltage":(terminal or "").upper()+"输入"}[kind]
    def interval(lo,hi):
        return (f"{lo:g}" if lo==hi else f"{lo:g}–{hi:g}")+" "+unit
    required=interval(signal["required_min"],signal["required_max"])
    actual="，商家标注 "+interval(signal["min"],signal["max"]) if "min" in signal else ""
    return f"{label} {required}"+actual


def reference(ctx):
    """Only fixed enums and numerical design targets can leave the control plan."""
    if not isinstance(ctx,dict):
        return None
    part=ctx.get("part")
    install=ctx.get("installation") or {}
    if (not isinstance(part,str) or not part or (install.get("slot") or {}).get("part")!=part
            or ctx.get("has_design") is False):
        return None
    design=install.get("design") or {}
    systems=design.get("systems") or {}
    control=systems.get("control") or {}
    if not isinstance(control,dict) or not control.get("controller"):
        return None
    components=systems.get("components") or []
    outputs=control.get("outputs") or []
    if (not isinstance(components,list) or not all(isinstance(c,dict) for c in components)
            or not isinstance(outputs,list) or not all(isinstance(o,dict) for o in outputs)):
        return None
    matching=[c for c in components if c.get("part")==part]
    if len(matching)!=1:
        return None
    component=matching[0]
    terminal=None
    if part==control["controller"] and component.get("role")=="controller":
        uses=defaultdict(list)
        gate=control.get("enable")
        if isinstance(gate,dict) and gate.get("part") and type(gate.get("pin")) is int:
            uses[gate["pin"]].append("gpio_input")
        for out in outputs:
            if out.get("part") and type(out.get("pin")) is int and out.get("kind") in ("digital","pwm","servo"):
                uses[out["pin"]].append("gpio_output" if out["kind"]=="digital" else "gpio_pwm")
        terminal,voltage=_supply(systems,component)
        pins=[(pin,kinds[0]) for pin,kinds in uses.items() if 0<=pin<=255 and len(kinds)==1]
        return dict(pins=pins,terminal=terminal,voltage=voltage,functions=m2_pin_functions.reference(control,pins))
    else:
        servo=[o for o in outputs if o.get("part")==part and o.get("kind")=="servo"]
        if len(servo)!=1 or component.get("role") not in ("actuator","driver","load"):
            return None
        try:
            hz,_,low,high=_drive(servo[0])
        except (KeyError,TypeError,ValueError):
            return
        return dict(drive=(hz,low,high))


def pin_coverage(evidence,ctx):
    """Explicit support and exclusions for this program, not an approval of the board."""
    supported,excluded=set(),set()
    target=reference(ctx) or {}
    if target.get("functions") and (rows:=_rows(evidence)):
        signals=m2_pin_functions.review(rows,target["functions"],parse_range=_range,denied=_denied,
                                       covered=supported)
        excluded={(s["pin"],s["kind"]) for s in signals if s["status"]=="resize"}
    return supported,excluded


def review(evidence,ctx):
    """Return an advisory for one installed part. No text or URLs enter machine signals."""
    if not isinstance(evidence,dict) or not (target:=reference(ctx)) or not (rows:=_rows(evidence)):
        return
    terminal=target.get("terminal")
    speed=None
    if "pins" in target:
        signals=[s for pin,kind in target["pins"] if (s:=_gpio(rows,pin,kind))]
        signals.extend(m2_pin_functions.review(rows,target["functions"],parse_range=_range,denied=_denied))
        signals.extend(_power(rows,terminal,target["voltage"]))
    else:
        from . import m2_servo_speed
        signals=_servo(rows,target["drive"])
        speed=m2_servo_speed.review(rows,ctx,evidence["variant"])
        if scale:=_scale_check(rows,signals,ctx,evidence):
            signals.append(scale)
            pulse=next(s for s in signals if s["kind"]=="servo_pulse")
            summary=(_note(pulse,None)+"。"+_scale_note(scale)+
                     "先查同款角度对应表，再脱开负载实测两端和中位，勿按估算扩大脉宽。")
            if speed:
                signals.append(speed)
                summary+=m2_servo_speed.note(speed)
            return dict(status="check",summary=summary,signals=signals)
        if speed and not signals:
            return dict(status="check",summary=m2_servo_speed.note(speed),signals=[speed])
    if not signals:
        return None
    conflicts=[r for r in signals if r["status"]=="resize"]
    notes="；".join(_note(r,terminal) for r in (conflicts or signals)[:5])
    summary=("同款标注与本版控制方案有冲突，"+notes+"。请复核同款资料，再调整接线或程序。"
             if conflicts else "本版控制方案仍需核对，"+notes+"。请核对同款引脚图和信号要求。")
    if speed:
        signals.append(speed)
        summary+=m2_servo_speed.note(speed)
    return dict(status="resize" if conflicts else "check",summary=summary,signals=signals)
