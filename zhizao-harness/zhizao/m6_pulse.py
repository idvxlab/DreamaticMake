"""Numeric, active-high one-shot for an externally powered switching driver."""
from .m6_types import check, ident, num, obj, seq


def drive(period, width):
    period=num(period,"最小触发间隔 ms",200,3600000,integer=True)
    width=num(width,"高电平时长 ms",20,period-50,integer=True)
    if period%10 or width%10:
        raise ValueError("脉冲与最小触发间隔应为 10 ms 的整数倍")
    return (0,period,width,0)


def source(channel,gate,debounce):
    """Only integers revalidated here enter the target program."""
    pin=num(channel["pin"],"驱动引脚",0,255,integer=True)
    trigger=num(gate["pin"],"触发引脚",0,255,integer=True)
    _,period,width,_=drive(*channel["drive"][1:3])
    debounce=num(debounce,"消抖时长",10,1000,integer=True)
    if (trigger==pin or gate["mode"]!="once_low" or type(gate.get("cycles")) is not int
            or gate["cycles"]!=1):
        raise ValueError("单脉冲需要独立触发输入和一次低电平触发")
    return f'''# MicroPython. Use an active-high external driver with a hardware pull-down.
# Software timing is not a safety cutout. Verify flyback protection and thermal limits.
from machine import Pin
from time import ticks_ms, ticks_diff, sleep_ms

def run():
    output = Pin({pin}, Pin.OUT, value=0)
    try:
        trigger = Pin({trigger}, Pin.IN, Pin.PULL_UP)
        active = armed = False
        changed = ticks_ms()
        elapsed = {period}
        previous = changed
        while True:
            now = ticks_ms()
            elapsed = min({period}, elapsed + max(0, ticks_diff(now, previous)))
            previous = now
            level = not trigger.value()
            if level != active:
                active, changed = level, now
            if ticks_diff(now, changed) >= {debounce}:
                if not active:
                    armed = True
                elif armed:
                    armed = False
                    if elapsed >= {period}:
                        elapsed = 0
            output.value(int(elapsed < {width}))
            sleep_ms(10)
    finally:
        output.value(0)

if __name__ == "__main__":
    run()
'''


def terminals(spec,parts):
    """One isolated load per low-side driver. No polarity inference from prose."""
    result={}
    if "low_side" not in spec:
        return result
    used=set()
    for row in seq(spec["low_side"],8,"低边驱动负载",1):
        obj(row,"driver load max_a flyback","低边驱动负载")
        driver,load=ident(row.get("driver")),ident(row.get("load"))
        if (parts.get(driver,{}).get("role")!="driver" or driver in result
                or parts.get(load,{}).get("role") not in ("actuator","load") or load in used):
            raise ValueError("每路低边驱动需独立的驱动板和执行器或负载")
        used.add(load)
        num(row.get("max_a"),"驱动输出持续电流 A",1e-6,100)
        if "flyback" in row and type(row["flyback"]) is not bool:
            raise ValueError("续流保护须为布尔值，未知时不填")
        parts[driver]["terminals"].update(out_pos="负载输出正极 (+)",out_neg="受控负端 (OUT)")
        result[driver]=dict(row)
    return result


def energized(rows,parts,circuit,checks):
    """Project validated physical wiring onto the existing energized-state DC solver."""
    wires=circuit["wires"]
    substitutions={}
    for driver,row in rows.items():
        load=row["load"]
        for pole in ("pos","neg"):
            dest=f"{driver}.out_{pole}"
            endpoint=f"{load}.{pole}"
            pairs=[set(w) for w in wires if dest in w or endpoint in w]
            if pairs!=[{dest,endpoint}]:
                raise ValueError(f"{load} 须独占 {driver} 的输出端，按正负连接，禁止旁路或反接")
            substitutions[dest]=f"{driver}.{pole}"
        current=parts[load].get("a")
        limit=row["max_a"]
        check(checks,"driver/"+driver,"驱动输出持续电流",None if current is None else current<=limit,
              f"{driver} 声明允许 {limit:g} A，{load} 工作电流 " +
              (f"{current:g} A。" if current is not None else "待查。")+
              "仅按导通时的单路低边开关核算。压降、瞬态、接头、发热和允许通电时间待测。",[driver,load])
        flyback=row.get("flyback")
        check(checks,"flyback/"+driver,"感性负载续流保护",False if flyback is False else None,
              ("声明含续流保护，须对照对应驱动板电路及实物核实。" if flyback else
               "未确认续流保护，感性负载不得通电。"),[driver,load])
    return [[substitutions.get(pin,pin) for pin in wire] for wire in wires]
