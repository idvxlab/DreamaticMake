"""Compare a bound servo's ideal trajectory with an explicitly scoped merchant rating.

The time to travel 60 degrees is only a catalogue convention. A no-load
measurement never proves that an assembly can follow a time-varying signal.
"""
import math
import re

from . import kinematics, m2_requirements, m6_drive_load


_FIELDS={"速度","动作速度","工作速度","转动速度","旋转速度","运行速度","响应速度","舵机速度","转速",
         "speed","operatingspeed","rotationspeed"}
_NUMBER=r"[0-9]{1,4}(?:\.[0-9]{1,6})?"
_TIME=re.compile(r"("+_NUMBER+r")\s*(ms|s|sec|毫秒|秒)\s*[/／]\s*60\s*(?:°|度|deg(?:rees?)?)")
_VOLT=re.compile(r"("+_NUMBER+r")\s*(?:[vV]|伏特?|[vV]DC)")
_LOAD=re.compile(r"无负载|空载|无载|no[\s-]?load|带载|负载时|有负载|loaded",re.I)
_MOTOR=re.compile(r"连续旋转|连续转动|无限旋转|转速控制|多圈|continuous|360\s*(?:°|度)",re.I)


def _condition(text):
    """Accept whole conditions only. Never strip a sign or subtract a unit prefix."""
    text=text.strip(" \t,，;；@:/")
    if not text:
        return []
    if text[0] in "([":
        if text[-1]!=(")" if text[0]=="(" else "]"):
            return None
        text=text[1:-1]
    parts=re.split(r"\s*[,，;；@/]\s*|\s+(?=[0-9]|空载|无载|无负载|带载|no[- ]?load)",text.strip())
    out=[]
    for part in parts:
        if m:=_VOLT.fullmatch(part):
            out.append(("voltage",float(m[1])))
        elif _LOAD.fullmatch(part):
            out.append(("load","loaded" if part.lower() in ("带载","负载时","有负载","loaded") else "no_load"))
        else:
            return None
    return out


def _rating(label,value):
    conditions=[]
    if match:=_LOAD.match(label):
        conditions.extend(_condition(match[0]))
        label=label[match.end():]
    header=re.fullmatch(r"([^(\[]+)(.*)",label)
    if not header or header[1] not in _FIELDS:
        return
    times=list(_TIME.finditer(value))
    if len(times)!=1:
        return
    m=times[0]
    for text in (header[2],value[:m.start()],value[m.end():]):
        extra=_condition(text)
        if extra is None:
            return
        conditions+=extra
    if len(dict(conditions))!=len(conditions):
        return
    seconds=float(m[1])/(1000 if m[2] in ("ms","毫秒") else 1)
    if not .001<=seconds<=60:
        return
    binding=dict(conditions)
    return binding.get("voltage"),binding.get("load"),seconds


def _bounds(joint,period_s,period_ms):
    """Lower bound from sampled analytic velocities and a conservative upper bound."""
    span,upper,_=m6_drive_load._target(joint,period_s,period_ms)
    # The unchanged central part spans at least half a cycle. At least one
    # absolute sine maximum is present for every phase, even for one cycle.
    normal=span*math.pi*joint["cycles"]/period_s
    lower=normal
    if joint.get("time_law")=="rest_ends":
        for i in range(1,513):
            y=i/512
            shift=kinematics._ease(y)/4
            slope=y*y*(18+y*(-32+15*y))
            lower=max(lower,*(normal*slope*abs(math.sin(math.tau*(joint["phase"]+s*shift))) for s in (-1,1)))
    return 60/upper,60/lower


def _design(ctx):
    info=ctx.get("installation") or {}
    design=info.get("design") or {}
    pid=ctx.get("part")
    if not pid or (info.get("slot") or {}).get("part")!=pid:
        return
    span=m6_drive_load.direct_travel(design,pid,info.get("checks") or [],info.get("measurements") or {})
    if not span or not any(r.get("key")=="servo_travel" and r.get("basis")=="design" and
                            r.get("hard") is True and r.get("value")==span and r.get("op")==">="
                            for r in ctx.get("requirements",[])):
        return
    sys=design["systems"]
    out,=[c for c in sys["control"]["outputs"] if c["part"]==pid and c["kind"]=="servo"]
    comp,=[c for c in sys["components"] if c["part"]==pid]
    volt=m2_requirements.actuator_rail(sys,comp,ctx)
    if not volt:
        return
    motion=design["motion"]
    joint=motion["joints"][out["joint"]]
    if joint.get("time_law")=="rest_ends":
        gate=sys["control"].get("enable") or {}
        if gate.get("mode")!="once_low" or gate.get("cycles")!=joint["cycles"]:
            return
    return volt,*_bounds(joint,motion["period_s"],out["period_ms"])


def reference(ctx):
    """Only engineering targets reach the model. Omit variant names and page positions."""
    try:
        target=_design(ctx)
    except (TypeError,ValueError,IndexError,KeyError,ArithmeticError):
        return
    if target:
        voltage,conservative,sampled=target
        return dict(supply_v=voltage,conservative_s_per_60=round(conservative,6),
                    sampled_s_per_60=round(sampled,6))


def review(rows,ctx,variant):
    """Return advisory numbers only, using fields from the selected section."""
    fields=[(a,b) for a,b in rows if any(a.endswith(k) or a.startswith(k+"(") or a.startswith(k+"[")
                                        or k+"(" in a or k+"[" in a for k in _FIELDS)]
    if not fields or _MOTOR.search(" ".join([variant,*(a+b for a,b in rows)])):
        return
    try:
        target=_design(ctx)
    except (TypeError,ValueError,IndexError,KeyError,ArithmeticError):
        return
    if not target:
        return
    voltage,conservative,sampled=target
    signal=dict(kind="servo_speed",status="check",basis="direct_command",voltage_v=voltage,
                conservative_s_per_60=conservative,sampled_s_per_60=sampled)
    readings=[_rating(label,value) for label,value in fields]
    matching={r for r in readings if r and r[0]==voltage}
    if None in readings or len(matching)>1 or any(r and r[0] is None for r in readings):
        signal["comparison"]="unclear"
    elif not matching:
        signal["comparison"]="other_voltage"
    else:
        _,load,seconds=matching.pop()
        signal.update(marked_s_per_60=seconds,condition=load or "unspecified")
        if load!="no_load":
            signal["comparison"]="load_unknown"
        elif seconds>sampled+1e-8:
            signal["comparison"]="slow"
        elif seconds>conservative+1e-8:
            signal["comparison"]="margin"
        else:
            signal["comparison"]="screen_only"
    return signal


def note(s):
    kind=s["comparison"]
    voltage=s["voltage_v"]
    if kind in ("unclear","other_voltage"):
        issue="标注电压与本版不同" if kind=="other_voltage" else "工况或单位不完整，或不同标注相互矛盾"
        return f"速度{issue}。请核对同款在 {voltage:g} V 下每转 60° 的用时和负载。"
    seconds=s["marked_s_per_60"]
    if kind=="load_unknown":
        return f"商家在 {voltage:g} V 下标注 {seconds:g} 秒/60°，负载与本机能否对应仍待核实。"
    ref=f"商家标注 {voltage:g} V 空载 {seconds:g} 秒/60°。"
    if kind=="slow":
        return ref+f"本版指令峰速至少相当于 {s['sampled_s_per_60']:.4g} 秒/60°。即使空载也可能跟不上，优先比较更快款。"
    if kind=="margin":
        return ref+"未达到保守筛选值，仍可能跟得上。保留候选，核对实际带载表现。"
    return ref+"达到速度初筛值，仍须核对实际带载速度和扭矩。"
