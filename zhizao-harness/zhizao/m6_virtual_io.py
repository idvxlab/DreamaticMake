"""Exercise the host's numeric MicroPython template with isolated virtual GPIO.

Caller bytes are evidence only. The only compiled text comes from m6_control
after rebuilding a small, strictly numeric plan. Never import project files,
install fake modules globally or touch a device.
"""
from hashlib import sha256
from math import cos, isclose, pi
from types import SimpleNamespace

from . import m6_control, m6_avr, m6_input
from .m6_types import num


_STEP=10
_MAX_SAMPLES=120_000  # Includes every pin, idle samples and all three bursts.
_MAX_SOURCE=64*1024
_SCOPE="仅核对模拟引脚指令，实机波形、角度和负载待测。"


class _Pending(Exception):
    pass


class _End(Exception):
    pass


def _require(ok,reason):
    if not ok:
        raise ValueError(reason)


def _check_joint(row,channel,cycles):
    """Check a bound trajectory independently of the firmware literals.

    Opposite quarter phases have the same first and final pulse. A matching
    source digest alone cannot identify which side should be reached first.
    """
    if "joint" not in row and "joint_evidence" not in row:
        _require("time_law" not in row,"平滑起停缺少对应关节")
        return
    link=row.get("joint_evidence")
    _require(type(link) is dict and link.get("law")=="sine","缺少对应关节的往返运动记录")
    phase=num(link.get("phase"),"关节相位",-1,1)
    _require(phase==channel.get("sine_phase"),"关节与程序的起始相位不一致")
    _require(num(link.get("cycles"),"关节往返次数",1,12,integer=True)==cycles,"关节与按键触发的往返次数不一致")
    expected=1000*num(link.get("motion_period_s"),"运动时长",.05,100000)/cycles
    actual=channel["drive"][1]
    exact=isclose(expected,actual,rel_tol=1e-12,abs_tol=1e-7)
    if "time_law" in row or "time_law" in link:
        _require(row.get("time_law")==link.get("time_law")=="rest_ends"
                 and exact and link.get("kind")=="rotate" and "joint" in row,
                 "平滑起停与关节类型、时间规律或周期不一致")
        channel["time_law"]="rest_ends"
    _require(num(link.get("expected_period_ms"),"关节周期",0,100000000)==expected and
             (exact and link.get("timing")=="pass" or
              not exact and abs(expected-actual)<=.5 and link.get("timing")=="pending"),
             "关节与程序的往返周期记录不一致")
    if "first_target_deg" in link:
        bounds=link.get("range_deg")
        _require(exact and link.get("kind")=="rotate" and type(bounds) is list and len(bounds)==2,
                 "首个目标角缺少旋转关节依据")
        a,b=(num(v,"关节角度",-1000000,1000000) for v in bounds)
        target=num(link["first_target_deg"],"首个目标角",-1000000,1000000)
        _require(a!=b and target==(b if phase%1<.5 else a),"首个目标角与关节相位不一致")


def _plan(outputs,gate):
    """Whitelist only the literal operands that the trusted template needs."""
    key=num(gate.get("pin"),"触发引脚",0,255,integer=True)
    cycles=num(gate.get("cycles"),"每次往返次数",1,12,integer=True)
    dry=gate.get("dry_contact",False)
    _require(type(dry) is bool,"按键类型无效")
    control=dict(mode="once_low",cycles=cycles,pin=key,dry_contact=dry)
    used={key}
    channels=[]
    for row in outputs:
        pin=num(row.get("pin"),"输出引脚",0,255,integer=True)
        _require(pin not in used,"控制引脚重复")
        used.add(pin)
        drive=row.get("drive")
        _require(type(drive) is list and len(drive)==4 and all(type(v) is int for v in drive),
                 "舵机输出须声明频率、周期和两个整数脉宽")
        hz,period,lo,hi=drive
        _require(hz==50 and 200<=period<=3600000 and 500<=lo<hi<=2500,"舵机频率、周期或脉宽范围无效")
        _require(not channels or channels[0]["drive"][1]==period,"多路单次触发须使用相同周期")
        reverse=row.get("reverse",False)
        _require(type(reverse) is bool and (not reverse or "sine_phase" in row),"舵机反向或相位声明无效")
        channel=dict(pin=pin,kind="servo",drive=[hz,period,lo,hi],reverse=reverse)
        if "sine_phase" in row:
            channel["sine_phase"]=num(row["sine_phase"],"往返相位",-1,1)
        _check_joint(row,channel,cycles)
        channels.append(channel)
    if any("time_law" in c for c in channels):
        _require(all(c.get("time_law")=="rest_ends" for c in channels) and
                 {num(r.get("joint"),"关节序号",0,15,integer=True) for r in outputs}==set(range(len(outputs))),
                 "平滑起停的各路舵机与关节必须一一对应并同步")
    return channels,control


def _schedule(motion_ms, input_kind=None):
    # Test an already-held button at boot, a sub-debounce pulse, a released
    # short press, a hold extending well past stop, then re-arm and repeat.
    span=(motion_ms+_STEP-1)//_STEP*_STEP+m6_control.RUN_HOME_MS
    held=400+span+300
    again=held+span+600
    boot,bounce,short,hold,repeat=m6_input.labels(input_kind)
    return [("boot_held",boot,0,150,False),
            ("bounce",bounce,250,20,False),
            ("short",short,400,100,True),
            ("held",hold,held,span+400,True),
            ("repress",repeat,again,100,True)],again+span+300


def _capture(template,channels,gate,stages,end):
    """One continuous run so boot, re-arm and long-press behavior share state."""
    now=0
    traces={c["pin"]:[] for c in channels}
    stopped=set()
    released=set()

    class Pin:
        IN,OUT,PULL_UP,PULL_DOWN=range(4)

        def __init__(self,pin,mode,pull=None,*,value=None):
            self.pin=pin
            if mode==self.IN:
                _require(pin==gate["pin"] and pull==self.PULL_UP,"按键输入或上拉配置不符")
            else:
                _require(mode==self.OUT and pin in traces and value==0,"输出引脚或初始电平不符")

        def value(self,value=None):
            if self.pin in traces:
                _require(type(value) is int and value in (0,1),"数字输出电平无效")
                if now==end:
                    _require(value==0,"退出时未关闭数字输出")
                    released.add(self.pin)
                    return
                _require(len(traces[self.pin])*_STEP==now,"数字输出采样时序不连续")
                traces[self.pin].append(value)
                return
            return not any(start<=now<start+length for _,_,start,length,_ in stages)

    class PWM:
        def __init__(self,line,*,freq,duty_u16):
            self.pin=line.pin
            _require(self.pin in traces and freq==50 and duty_u16==0,"舵机 PWM 频率或上电占空比不符")

        def duty_u16(self,value):
            _require(type(value) is int and 0<=value<=65535,"PWM 占空比超出范围")
            if now==end:
                _require(value==0,"退出时仍有输出")
                stopped.add(self.pin)
                return
            trace=traces[self.pin]
            _require(len(trace)*_STEP==now,"PWM 采样时序不连续")
            trace.append(round(value*20000/65535))

        def deinit(self):
            _require(self.pin in stopped,"退出前未停发脉冲")
            released.add(self.pin)

    def sleep(ms):
        nonlocal now
        if ms!=_STEP:
            raise _Pending("模板的轮询间隔已变化，需重新核对采样时刻")
        now+=_STEP
        if now>=end:
            raise _End

    libraries={"machine":SimpleNamespace(Pin=Pin,PWM=PWM),
               "math":SimpleNamespace(cos=cos,pi=pi),
               "time":SimpleNamespace(sleep_ms=sleep,ticks_ms=lambda:now,ticks_diff=lambda a,b:a-b)}

    def load(name,globals=None,locals=None,fromlist=(),level=0):
        if level or name not in libraries:
            raise _Pending("程序需要模拟环境未提供的模块")
        return libraries[name]

    builtins={"__import__":load,"int":int,"bool":bool,"len":len,"range":range,
              "enumerate":enumerate,"abs":abs,"min":min,"max":max,"type":type,"ValueError":ValueError}
    try:
        exec(compile(template,"<trusted GPIO template>","exec",dont_inherit=True),
             {"__name__":"__main__","__builtins__":builtins})
    except _End:
        pass
    _require(now==end and released==set(traces),"模拟未完成或 PWM 未正常关闭")
    _require(all(len(values)*_STEP==end for values in traces.values()),"输出记录不完整")
    return traces


def _expected(channel,elapsed,cycles=1):
    """Independent numerical reference at a sampled point in the declared cycle."""
    _,period,lo,hi=channel["drive"]
    t=elapsed%period
    if "sine_phase" not in channel:
        return lo+(hi-lo)*2*min(t,period-t)//period
    if channel.get("time_law")=="rest_ends":
        end=period*cycles
        y=4*min(elapsed,end-elapsed)/period
        if elapsed>=end:
            t=0
        elif y<1:
            fraction=(6*y**3-8*y**4+3*y**5)/4
            t=period*(fraction if elapsed<end/2 else 1-fraction)
    fraction=(1-cos(2*pi*(t/period+channel["sine_phase"])))/2
    delta=int((hi-lo)*fraction+.5)
    return hi-delta if channel["reverse"] else lo+delta


def _inspect(channel,trace,stages,end,cycles):
    pin=channel["pin"]
    hz,period,lo,hi=channel["drive"]
    motion=period*cycles
    home=m6_control.RUN_HOME_MS
    start_us=_expected(channel,0)
    rows=[]
    counts=[]
    for index,(key,label,start,length,active) in enumerate(stages):
        stop=stages[index+1][2] if index+1<len(stages) else end
        samples=trace[start//_STEP:stop//_STEP]
        rises=[i for i,v in enumerate(samples) if v and (not i or not samples[i-1])]
        prefix=f"GPIO{pin} {label}时"
        _require(len(rises)==int(active),prefix+"触发组数与预期不符")
        row=dict(id=key,label=label,press_at_ms=start,press_ms=length,bursts=len(rises),cycles=0,active_ms=0)
        rows.append(row)
        if not active:
            continue
        a=rises[0]
        b=next((i for i in range(a,len(samples)) if not samples[i]),len(samples))
        _require(a*_STEP==m6_control.RUN_DEBOUNCE_MS,prefix+"按键消抖时长不符")
        _require(b<len(samples),prefix+"未按时停发")
        observed=(b-a)*_STEP-home
        _require(0<=observed-motion<_STEP,prefix+"输出时长与周期和起点保持时间不符")
        movement=samples[a:a+observed//_STEP]
        hold=samples[a+len(movement):b]
        _require(movement[0]==start_us and hold and all(v==start_us for v in hold),prefix+"起点或回位指令不符")
        _require(all(v==_expected(channel,i*_STEP,cycles) for i,v in enumerate(movement)),prefix+"脉宽或往返相位不符")
        # Ring closure back to the start counts one upward mid-crossing per
        # complete cycle, even when the waveform starts near the midpoint.
        count=sum(2*x<lo+hi<=2*y for x,y in zip(movement,movement[1:]+[hold[0]]))
        if count!=cycles:
            raise _Pending(prefix+"采样变化不足以独立分辨每个往返周期")
        counts.append(count)
        row.update(cycles=count,active_ms=(b-a)*_STEP,signal_start_ms=start+a*_STEP,
                   signal_stop_ms=start+b*_STEP)
    return rows,dict(pin=pin,frequency_hz=hz,min_us=min(v for v in trace if v),max_us=max(trace),
                     start_us=movement[0],home_us=hold[-1],cycles_per_burst=counts,stopped=trace[-1]==0,
                     **({"time_law":"rest_ends"} if "time_law" in channel else {}))


def _pulse(row,gate,fw,source_bytes,base):
    """Check exact source, held-at-boot inhibition, retrigger block and turn-off."""
    from . import m6_pulse
    base["mode"]="pulse"
    pin=num(row.get("pin"),"输出引脚",0,255,integer=True)
    key=num(gate.get("pin"),"传感引脚",0,255,integer=True)
    num(row.get("joint"),"直线关节",0,15,integer=True)
    drive=row.get("drive")
    _require(type(drive) is list and len(drive)==4 and all(type(v) is int for v in drive)
             and tuple(drive)==m6_pulse.drive(drive[1],drive[2]),"驱动脉冲声明无效")
    _,period,width,_=drive
    link=row.get("joint_evidence") or {}
    _require(link.get("kind")=="slide" and link.get("timing")=="pass" and link.get("phase")==0
             and link.get("cycles")==1 and link.get("law")=="sine"
             and isclose(num(link.get("motion_period_s"),"运动周期",.05,100000)*1000,period,abs_tol=1e-7)
             and isclose(num(link.get("expected_period_ms"),"最小间隔",200,3600000),period,abs_tol=1e-7),
             "直线关节的触发间隔与程序不一致")
    channel=dict(kind="pulse",pin=pin,drive=drive)
    template=m6_pulse.source(channel,gate,m6_control.RUN_DEBOUNCE_MS)
    expected=template.encode("utf-8")
    if source_bytes is None or not fw.get("source_sha256"):
        raise _Pending("缺少本版源程序或摘要")
    _require(type(source_bytes) is bytes and source_bytes in (expected,expected.replace(b"\n",b"\r\n"))
             and sha256(source_bytes).hexdigest()==fw["source_sha256"],"单脉冲程序或摘要与本版不一致")
    stages,end=_schedule(period,fw.get("input_kind"))
    # Include a short, debounced closure before lockout expires.
    stages.insert(3,("lockout","间隔内重触发",530,50,False))
    if end//_STEP>_MAX_SAMPLES:
        raise _Pending("触发间隔超出本次模拟采样上限")
    trace=_capture(template,[channel],gate,stages,end)[pin]
    expected_trace=[0]*len(trace)
    records=[]
    for name,label,start,length,active in stages:
        tick=(start+m6_control.RUN_DEBOUNCE_MS)//_STEP
        if active:
            expected_trace[tick:tick+width//_STEP]=[1]*(width//_STEP)
        records.append(dict(id=name,label=label,press_at_ms=start,press_ms=length,
                            bursts=int(active),active_ms=width if active else 0))
    _require(trace==expected_trace,"触发次数、高电平时长、重触发抑制或关断不符合预期")
    # A stable release must have re-armed the input before the prohibited
    # closure. Keep that closure past the cooldown to catch deferred firing.
    retry=[("first","首次",100,80,True),("early","提前再闭合",240,period+100,False)]
    second_end=period+500
    if (end+second_end)//_STEP>_MAX_SAMPLES:
        raise _Pending("重触发模拟超出采样上限")
    repeated=_capture(template,[channel],gate,retry,second_end)[pin]
    _require(all(level==int(100+m6_control.RUN_DEBOUNCE_MS<=i*_STEP<100+m6_control.RUN_DEBOUNCE_MS+width)
                 for i,level in enumerate(repeated)),"间隔内提前闭合导致延迟补发")
    return dict(base,status="pass",button_pin=key,cycles=1,period_ms=period,motion_ms=period,
                home_ms=0,sample_ms=_STEP,source_sha256=fw["source_sha256"],stages=records,
                channels=[dict(pin=pin,pulse_ms=width,stopped=trace[-1]==0)],
                summary=f"上电已闭合、短抖动及间隔内再触发均无新脉冲。短时闭合、持续闭合和重新闭合各输出一次 {width} ms 高电平，再关断。")


def evaluate(fw,source_bytes,*,image=None):
    """Return a bounded virtual verification receipt for generated one-shot servos."""
    if type(fw) is not dict or fw.get("generated") is not True:
        return {}
    gate=fw.get("enable")
    if type(gate) is not dict or gate.get("mode")!="once_low":
        return {}
    base={"physical_status":"pending","scope":_SCOPE}
    kind=fw.get("input_kind")
    if kind:
        base["input_kind"]=kind
    try:
        if fw.get("runtime")==m6_avr.TARGET:
            if source_bytes is None or image is None:
                raise _Pending("缺少本版 AVR 草图或 HEX，无法核对模拟的机器码")
            return m6_avr.verify(fw,source_bytes,image)
        outputs=fw.get("outputs")
        _require(type(outputs) is list and 1<=len(outputs)<=8 and all(type(c) is dict for c in outputs),
                 "单次触发输出声明缺失或超出范围")
        if len(outputs)==1 and outputs[0].get("kind")=="pulse":
            return _pulse(outputs[0],gate,fw,source_bytes,base)
        if any(row.get("kind")!="servo" for row in outputs):
            return {}
        channels,control=_plan(outputs,gate)
        if source_bytes is None or not fw.get("source_sha256"):
            raise _Pending("缺少本版源程序或摘要")
        _require(type(source_bytes) is bytes and 0<len(source_bytes)<=_MAX_SOURCE,"程序字节或大小不符")
        digest=sha256(source_bytes).hexdigest()
        _require(digest==fw["source_sha256"],"程序与本版摘要不一致")
        base["source_sha256"]=digest
        template=m6_control._source(channels,control)
        expected=template.encode("utf-8")
        _require(source_bytes in (expected,expected.replace(b"\n",b"\r\n")),"程序与本版控制模板不一致")
        if fw.get("calibration") is not None:
            _require(fw["calibration"]==m6_control._calibration(channels,control),"校准起点或按键参数与程序不一致")
        period=channels[0]["drive"][1]
        cycles=control["cycles"]
        motion=period*cycles
        stages,end=_schedule(motion,kind)
        base.update(button_pin=control["pin"],cycles=cycles,period_ms=period,motion_ms=motion,
                    home_ms=m6_control.RUN_HOME_MS,sample_ms=_STEP)
        if end//_STEP*len(channels)>_MAX_SAMPLES:
            raise _Pending("周期、次数或通道数超出本次模拟采样上限")
        traces=_capture(template,channels,control,stages,end)
        results=[]
        for channel in channels:
            rows,entry=_inspect(channel,traces[channel["pin"]],stages,end,cycles)
            _require(not results or rows==base["stages"],"各路触发和停止时间不一致")
            base["stages"]=rows
            results.append(entry)
        observed=rows[-1]["active_ms"]-m6_control.RUN_HOME_MS
        start=m6_input.simulation(kind) if kind else "上电按住和短抖动均未触发。短按、持续按住、松开再按各触发一次"
        summary=(f"{start}，每次往返 {cycles} 次，"
                 f"再发起点指令 {m6_control.RUN_HOME_MS} ms 后停发。")
        if observed!=motion:
            summary+=f"按 {_STEP} ms 采样，往返段比名义时长多 {observed-motion} ms。"
        return dict(base,status="pass",summary=summary,channels=results,
                    observed_motion_ms=observed,timing_error_ms=observed-motion)
    except _Pending as e:
        return dict(base,status="pending",summary=f"{'触发' if kind else '按键'}模拟待核。{e}。")
    except ValueError as e:
        return dict(base,status="fail",summary=f"{'触发' if kind else '按键'}模拟未通过。{e}。请核对本版程序和控制声明，暂缓通电。")
    except (ArithmeticError,KeyError,TypeError,IndexError,NameError,AttributeError,SyntaxError,RuntimeError):
        return dict(base,status="pending",summary="未能完成模拟。请核对控制模板和输入，暂缓通电。")
