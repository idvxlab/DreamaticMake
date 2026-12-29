"""Revision-scoped low-voltage, controller, material and manufacturing checks."""
from __future__ import annotations

from html import escape
import math
from pathlib import Path
import re

from . import electrical, m6_control, m6_fasteners, m6_isolation, m6_wire_lengths, m6_wire_plan, m6_pulse, m6_avr, m6_stock_cuts
from .m1_rules import digest
from .m6_types import check, file_hash, ident, label, num, obj, seq, store


PROMPT = """机电或加工需求在 build 的 systems 中声明，允许仅填相应子块。缺值留空并列待测，不冒充规格。
用户明确给出随机构运动的单件载荷时，把该物体作为独立参考零件加入对应 motion.joints.parts，并在 systems.moving_masses 填 [{"part":"零件ID","mass_g":克数,"basis":"user","revision":原需求版本整数,"quote":"含对象、数值和质量单位的用户原文片段"}]。首版需求为 1，改版沿用仍适用的原文和版本。不能只写在说明、采购清单或 pending 里。具体设计估值可用 {"part":"零件ID","mass_g":克数,"basis":"assumption","note":"估值依据"}，不要猜未知重量。每件只计一次，不可把总量分配给多个件或把用户指定值记为称量。仅支持绑定到单一舵机关节的运动件，核对改动后的对象与质量。
常开无源触点闭合一次自动往返 N 次后停止用 control.enable={part:实际触发件ID,port:"NO",pin:输入GPIO,mode:"once_low",cycles:N,dry_contact:true}。按钮、磁控开关等按实际设计命名，确认触发时闭合、平时断开，待核时列出实测步骤。所有输出用同周期舵机，关联关节的 cycles 同为 N。先确定装配零位、起始姿态和第一个目标，再选 range、phase。中位出发，依次到达两端并回中算一次完整往返。正式程序按相位回到起点指令，维持 300 ms 后停止脉冲，实物回位和停稳仍须验证。持续闭合不重复，重新触发前必须断开。其他输入模式不要填 cycles。
新设计用 once_low 驱动同步旋转舵机时，优先在每个 motion.joints 项设 time_law="rest_ends"，尤其是中位出发。所有关节与舵机须一一对应，控制周期精确匹配。整段首尾各四分之一周期平滑起停，中间往返不停顿。复核加减速、支承和停发后重力下垂。已有动作锁定时保留原时间规律。
无源常开开关作为输入时，独立 ID 不列入供电 components 或 wires，仅在 control.enable 内给 {part:开关ID,port:"NO",pin:输入GPIO,mode:"while_low",dry_contact:true}，COM 接控制板地。禁用时断开 PWM 信号，不能推断停在原位。
使用常开干接点与舵机时，系统生成分路离线触点校准。每次写入后须先拔电脑 USB，只接控制板的外部供电测信号，通过并断电后才接空载执行器。预留拔插条件和需要的端子。不要另写下载、复接、在线调试或改脉宽步骤。
components 数组，每件 {part:零件ID,name:未建模的外购物料必填,role:supply|switch|inline_switch|controller|sensor|load|driver|actuator,v:直流电压或开关限压,a:持续电流A或供电/开关额定A,peak_a:峰值A,logic_v:信号域V,basis:依据}。负载可改用 min_v,max_v 替代 v。仅单路≤24V低压直流。wires 为电源线端点对数组，如 [["p.pos","sw.a"],["sw.b","d.pos"],["p.neg","d.neg"]]，switch 用 a/b，inline_switch 用 in_pos/in_neg/out_pos/out_neg，其余用 pos/neg。reserve_pct 为电流余量百分比。solder 为是否需要焊接，can_solder 仅在用户说明焊接能力时填，connection 为插头、走线和固定说明。
清单、模型、接线沿用同一零件 ID。每个独立接线的器件都要列出端子和导线，不能仅写在 connection 里。独立有极性滤波电容填 {part:电容ID,role:"polarized_capacitor",parallel_to:所跨接的用电件或电源ID,capacitance_uf:容量μF,max_v:耐压V,basis:依据}。未建模时补 name。wires 将其 pos、neg 分别接到目标的正、负支路，不能隔开关。不要填工作电流或把耐压当供电电压。未支持的接法列为待核，禁止声称验证通过。
需控制程序可加 control:{controller:控制板ID,board:板名,available_pins:[允许的GPIO编号],outputs:[{part:单独供电的受控模块ID,port:信号端名,pin:控制板GPIO整数,kind:servo,period_ms:往返周期,low_us:低脉宽,high_us:高脉宽}]}。digital 和 pwm 改用 duty_pct 替代两脉宽，pwm 另需 freq_hz。control.enable 可选 {part:受电传感器或按键板ID,port:信号脚,pin:输入GPIO,mode:while_low|while_high|toggle_low}。生成 MicroPython 文件，未烧录。GPIO 禁止直接供电或接电机。
控制输出可加 joint（motion.joints 的零基整数序号）。仅单条舵机输出与唯一旋转往返关节可自动关联。舵机要求 law=sine 且 period_ms=1000×motion.period_s/关节 cycles，程序采用同相位的归一化波形，实际脉宽与机械行程须标定。按明确装配方向或同版实测，旋转往返舵机可用 reverse:true 令 range 第一端对应 high_us、第二端对应 low_us，两个脉宽仍从小到大填写。沿用适用的实测值，换件和改变传动时重新核对。取舍外观、轴距和摆速时核对带载速度与可用扭矩，初筛只含可核验质量的分项。
打印件填 prints:[{part:对应的自制零件ID,material:PLA|PETG|ABS,up:局部+Z或±X/Y/Z,ambient_c:最高环境温度,load_n:载荷N}]，可加 grade、max_service_c、area_mm2、allow_mpa、min_wall_mm、min_hole_mm、basis。每个打印件都按真实 STL 试切。数字通过仍需试装与断电复核。"""

PROMPT+="\n有外观配色要求时，各 prints 写 filament_color（单一线材色名，如 蓝色），与外观和备料一致。耗材按材质及颜色分行，如 name=PLA打印耗材、quantity=蓝色100g。先估算，构建后用 filament 的整件和试样用量复核。若明确不足，保留设计并改备料数量，重新构建。不得用改颜色或省略试样来规避缺量。"
PROMPT+="\nconnection 是单行接线与布线说明，最多 1200 字。零件电气参数和端子须另填结构化数据。"
PROMPT+="\n配线可加 systems.wire_routes 数组，from、to 必须按接线方向对应已有电源或信号线。直连可给 length_mm。经分线端子等中继时填 {from:'开关ID.COM',to:'控制板ID.GND',via:['已建模的接线端子ID'],segment_lengths_mm:[首段长度mm,次段长度mm]}。未知长度用 null，不把逻辑连接的总距离当某一段的长度。中继仅用于距离估算，电气连通与端子容量需另核。注明先接再装或中途插接，以及弯折、剥线、维护余量。"
PROMPT+='\n直线电磁推杆等弹簧复位负载可用单次高电平脉冲。控制输出仅一条 {part:驱动板ID,port:"IN",pin:GPIO,kind:"pulse",period_ms:最小触发间隔,pulse_ms:通电时长,joint:直线关节序号}，均为10ms整数倍，间隔至少200ms，脉冲至少20ms，留出至少50ms断电。配 once_low、cycles=1 的低有效传感输入。直线关节 slide 从0出发，sine 往返一次，phase=0，动画周期等于最小触发间隔，仅为行程示意。须列独立供电的 driver 和 actuator，在 systems.low_side 填 [{driver:驱动板ID,load:负载ID,max_a:持续输出电流上限,flyback:true}]，驱动板自身电流不含负载。驱动板 pos/neg 接电源，out_pos/out_neg 分别只接负载 pos/neg，单路低边驱动。续流保护以型号资料为准，未知不填并暂停通电。先核实硬件下拉、限流、热保护和允许占空比。'
_LOW_VOLTAGE = 24
PROMPT+="\n"+m6_fasteners.PROMPT
PROMPT+=m6_stock_cuts.PROMPT
PROMPT+="\n"+m6_isolation.PROMPT
PROMPT+="\n电容并联目标设有可拔隔离点时，在电容组件声明 tap_side 为 supply（接头电源侧）或 device（接头负载侧），两极在同一侧，并说明断开后的回路。外电侧电容拔下负载后仍可能有电。不能仅凭逻辑并联确定位置或引线长度。"

_LOADS = {"controller", "sensor", "load", "driver", "actuator"}
_CAP = "polarized_capacitor"
_CAP_RATINGS = {"rated_voltage_v":"max_v","max_v":"max_v","max_voltage_v":"max_v",
                "capacitance_uf":"capacitance_uf"}
POLARIZED_NOTE = ("有极性电容须核对实物正负标记、容量和耐压。断电后先按器件说明安全放电并测量残压，"
                  "再检查接线。持续电流合计不含充电浪涌，须另核启动电流、纹波和电压尖峰。")
_RATINGS = {"voltage_v":"v","nominal_voltage_v":"v","supply_voltage_v":"v","rated_voltage_v":"v",
            "input_voltage_v":"v","output_voltage_v":"v",
            "logic_v":"logic_v","logic_voltage_v":"logic_v","current_a":"a",
            "continuous_current_a":"a","peak_current_a":"peak_a","peak_a":"peak_a",
            "min_v":"min_v","min_voltage_v":"min_v","max_v":"max_v","max_voltage_v":"max_v"}


PROMPT = PROMPT.replace("生成 MicroPython 文件，未烧录。","默认生成 MicroPython 文件，未烧录。")+m6_avr.PROMPT


def connection_note(spec):
    try:
        text=label(spec.get("connection","待确认插接方式、极性、引线长度、走线和操作能力。"),1200)
    except ValueError as exc:
        raise ValueError("systems.connection 接线说明无效。"+str(exc)) from exc
    control=spec.get("control")
    if isinstance(control,dict) and isinstance(control.get("enable"),dict) and control["enable"].get("dry_contact") is True:
        outputs=control.get("outputs")
        if isinstance(outputs,list) and any(isinstance(row,dict) and row.get("kind")=="servo" for row in outputs):
            return m6_isolation.reference_note(text) or "按端子表核对接线。下载、测信号和空载检查按下方校准工序执行。"
    return text


def capacitor_candidate(name):
    """A hint to review an independent part, never evidence of polarity or rating."""
    return isinstance(name,str) and bool(re.search(r"电容(?!式|触摸|触控|屏|笔|麦|传感)|\bcapacitors?\b", name, re.I)
                and not re.search(r"板载|内置|支架|座架|固定座|外壳|模块|电路板|holder|mount|module|board", name, re.I))


def rating_cells(part, unknown="待核"):
    """Plain text shared by the electrical and workshop checklists."""
    if part.get("role")==_CAP:
        rating = f"{part['max_v']:g} V" if "max_v" in part else unknown
        capacity = f"{part['capacitance_uf']:g} μF" if "capacitance_uf" in part else unknown
        return f"耐压 {rating}，{capacity}", f"并联 {part['parallel_to']}，浪涌待核"
    voltage = str(part["v"]) if "v" in part else f"{part['min_v']}–{part['max_v']}" if "min_v" in part else unknown
    return f"{voltage} V", f"{part.get('a',unknown)} / {part.get('peak_a',unknown)} A"


def _component(raw, modeled, interfaces, checks):
    obj(raw, "part name role v a peak_a min_v max_v logic_v basis terminals parallel_to capacitance_uf tap_side", "电气模块")
    pid = ident(raw.get("part"))
    role = raw.get("role")
    if role not in (*_LOADS,"supply","switch","inline_switch",_CAP):
        raise ValueError(f"{pid} 未识别的低压直流模块类型")
    data = dict(raw)
    if pid not in modeled and not raw.get("name"):
        raise ValueError(f"{pid} 无对应模型，外购物料必须写明名称")
    data["name"] = label(modeled[pid]["name"] if pid in modeled else raw["name"])
    data["modeled"] = pid in modeled
    data["basis"] = label(raw.get("basis","设计假设，需核对实际型号和规格"))
    if role==_CAP:
        obj(raw,"part name role max_v capacitance_uf parallel_to tap_side basis terminals","有极性并联电容")
        ident(raw.get("parallel_to"))
        if "tap_side" in data and data["tap_side"] not in ("supply","device"):
            raise ValueError(f"{pid} 的 tap_side 必须为 supply（接头电源侧）或 device（接头负载侧）")
        if "capacitance_uf" in data:
            num(data["capacitance_uf"],f"{pid} 容量 μF",1e-9,1e9)
        # A withstand rating above 24 V does not raise the allowed supply voltage.
        if "max_v" in data:
            num(data["max_v"],f"{pid} 耐压 V",1e-6,10000)
    elif {"parallel_to","capacitance_uf","tap_side"}.intersection(data):
        raise ValueError(f"{pid} 只有有极性并联电容可用 parallel_to、capacitance_uf 和 tap_side")
    for field in ("v","min_v","max_v","a","peak_a","logic_v"):
        if role!=_CAP and field in data:
            num(data[field], f"{pid}.{field}", 0 if field=="min_v" else 1e-6,
                5.5 if field=="logic_v" else 100 if field in ("a","peak_a") else _LOW_VOLTAGE)
    if role!=_CAP and ("min_v" in data or "max_v" in data):
        if (role not in _LOADS or "v" in data or "min_v" not in data or "max_v" not in data
                or data["min_v"]>data["max_v"]):
            raise ValueError(f"{pid} 仅用电端可用有序的 min_v 和 max_v 替代 v")
    if "peak_a" in data and data["peak_a"]<data.get("a",0):
        raise ValueError(f"{pid} 峰值低于持续电流")
    # Exact, unit-bearing fields only. Do not assume that a free-text rating or
    # an operating point from another variant is an interface limit.
    bound = interfaces.get(pid,{})
    data["interface_version"] = bound.get("version")
    references = {}
    for key,value in bound.get("facts",{}).items():
        required = (_CAP_RATINGS if role==_CAP else _RATINGS).get(key)
        if not required or type(value) not in (int,float) or not math.isfinite(value):
            continue
        # The same part may be bound to a newer variant after the plan was
        # generated. Check the actual rail below even if a field was omitted.
        if key=="output_voltage_v" and role!="supply" or key=="input_voltage_v" and role not in _LOADS:
            continue
        references[key] = value
        if required=="v" and "min_v" in data:
            if not data["min_v"]<=value<=data["max_v"]:
                check(checks, f"binding/{pid}/{key}", f"{pid} 绑定电压冲突",False,
                      f"接口给出 {value:g} V，不在本次声明的输入区间中。",[pid])
            continue
        if required in data and not math.isclose(data[required],value,rel_tol=1e-8):
            check(checks, f"binding/{pid}/{key}", f"{pid} 接口变更",False,
                  f"已绑定接口 {key}={value:g}，本次声明 {required}={data[required]:g}。请核对版本。",[pid])
    data["bound_fields"] = references
    legacy_role = "load" if role in _LOADS else role
    ports = ("pos","neg") if role==_CAP else electrical.PORTS[legacy_role]
    custom = obj(raw.get("terminals",{})," ".join(ports),f"{pid} 端子")
    defaults = {"pos":"正极 (+)","neg":"负极 (−)"} if role==_CAP else {}
    terms = {key:label(custom.get(key,defaults.get(key,key)),40) for key in ports}
    if len(set(s.casefold() for s in terms.values()))!=len(terms):
        raise ValueError(f"{pid} 端子名称重复")
    if role==_CAP and custom:
        # Supplier pin numbers may be useful but must never erase polarity.
        for pin in custom:
            if terms[pin].casefold() in ({"-","−","neg","负极","gnd"} if pin=="pos" else {"+","pos","正极","vcc"}):
                raise ValueError(f"{pid} 电容端子标记与极性冲突")
            terms[pin] = f"{defaults[pin]} {terms[pin]}"
    data["terminals"] = terms
    legacy = {"part_id":pid,"role":legacy_role,"terminals":terms}
    for dest,src in (("voltage_v","v"),("current_a","a"),("min_v","min_v"),("max_v","max_v")):
        if src in data:
            legacy[dest] = data[src]
    return data,legacy


def _wires(items, parts, measured):
    pins = {f"{pid}.{pin}" for pid,part in parts.items() for pin in part["terminals"]}
    wiring,seen = [],set()
    for i,row in enumerate(seq(items,96,"电源线",1)):
        if isinstance(row, list):
            a,b = seq(row,2,"导线两端",2)
            row = {"from":a, "to":b}
        else:
            obj(row,"from to length_mm connector", "导线")
            a,b = row.get("from"),row.get("to")
        if not (isinstance(a,str) and isinstance(b,str) and a in pins and b in pins):
            raise ValueError(f"导线 {i+1} 未引用已声明端子，开关 a/b，普通电源与模块 pos/neg")
        pair=frozenset((a,b))
        if a==b or pair in seen:
            raise ValueError(f"导线 {i+1} 自连或重复")
        seen.add(pair)
        pa,pb = a.split(".")[0],b.split(".")[0]
        wire = dict(row)
        if "connector" in wire:
            wire["connector"]=label(wire["connector"],80)
        wire["distance_lower_bound_mm"] = m6_wire_lengths.distance(pa,pb,measured)
        if "length_mm" in wire:
            num(wire["length_mm"],"导线长度",0.01,100000)
        wiring.append(wire)
    return wiring


def _coverage(parts, modeled, circuit, checks, note):
    """Count physical power terminals only. Firmware validates signal-only contacts."""
    connected = {pin for wire in circuit["wires"] for pin in wire}
    missing = sorted(f"{pid}.{port}" for pid,p in parts.items() for port in p["terminals"]
                     if f"{pid}.{port}" not in connected)
    check(checks,"coverage/power","已声明的电源端子接线覆盖",not missing,
          "未接线端子："+"、".join(missing) if missing else "每个已声明电源端子均有导线，极性和通路另查。",
          [p.split(".")[0] for p in missing] if missing else parts)
    review = [pid for pid,p in modeled.items() if parts.get(pid,{}).get("role")!=_CAP
              and capacitor_candidate(p.get("name"))]
    for pid in review:
        check(checks,f"coverage/review/{pid}",f"{pid} 独立器件接线待核",None,
              "模型名称提示可能有独立电容，现有回路未核对其极性、耐压和并联位置。"
              "查明类型，有极性并联电容须按同一 ID 声明并接线。",[pid])
    if not review and not any(p["role"]==_CAP for p in parts.values()) and re.search(
            r"(?:电解电容|钽电容|有极性电容|polarized capacitor|electrolytic capacitor)",note,re.I):
        check(checks,"coverage/description","核对文字中提及的电容",None,
              "接线说明中提及电容，现有接线表未列独立有极性电容。若为独立器件，须补上 ID、额定值和两端接线。"
              "板载件请核实所属模块。",parts)
    return {"unwired_terminals":missing,"review_parts":review}


def _capacitors(parts, circuit, supplies, checks):
    caps = {k:p for k,p in parts.items() if p["role"]==_CAP}
    if not caps:
        return
    # The DC solver leaves capacitors open and excludes them from both the
    # continuous current budget and the count of loads cut by a switch.
    nets = electrical._nets(circuit)
    # Check actual copper connectivity with *all* switch contacts open.
    # Inline switches still have a continuous negative conductor.
    fixed = {"components":[dict(c,role="terminal") for c in circuit["components"]],
             "wires":circuit["wires"]+[[k+".in_neg",k+".out_neg"] for k,p in parts.items()
                                       if p["role"]=="inline_switch"]}
    direct = electrical._nets(fixed)
    def pair(mapping, pid):
        return mapping[pid+".pos"],mapping[pid+".neg"]
    for pid,p in caps.items():
        target = p["parallel_to"]
        if parts.get(target,{}).get("role") not in (*_LOADS,"supply"):
            raise ValueError(f"{pid} 的 parallel_to 必须指向电源或用电模块")
        matched = pair(direct,pid)==pair(direct,target) and direct[pid+".pos"]!=direct[pid+".neg"]
        check(checks,"dc/parallel."+pid,f"{pid} 并联位置",matched,
              f"按插合时的电气关系，正负端分别与 {target} 同极相通。分支位置另核。" if matched else
              f"须与 {target} 同极并联，检查漏接、反接和开关前后位置。",[pid,target])
        if len(supplies)==1:
            source = supplies[0]
            pos,neg = pair(nets,source)
            correct = pos!=neg and pair(nets,pid)==(pos,neg)
            check(checks,"dc/polarity."+pid,f"{pid} 电容极性",correct,
                  "正端接供电正极，负端接回路。" if correct else
                  "电容反接、悬空或母线异常，禁止通电。",[source,pid])
            voltage = parts[source].get("v")
            limits = [v for k,v in p["bound_fields"].items() if _CAP_RATINGS[k]=="max_v"]
            if "max_v" in p:
                limits.append(p["max_v"])
            rating = min(limits) if limits else None
            ok = None if rating is None or voltage is None else voltage<=rating
            check(checks,"dc/voltage."+pid,f"{pid} 直流耐压",ok,
                  "缺少电源电压或电容耐压，核实后再通电。" if ok is None else
                  f"标称供电 {voltage:g} V，电容耐压 {rating:g} V。" + (
                      "尚未核对电压波动和尖峰。" if ok else "超过耐压，禁止通电。"),
                  [source,pid],voltage,"V")
        check(checks,"transient/"+pid,f"{pid} 实物与瞬态核验",None,
              ("" if "capacitance_uf" in p else "容量未给出。")+POLARIZED_NOTE,[pid,target])


def _solder_limit(requirements):
    """Explicit task statements outrank the proposed circuit's self-description."""
    limit=None
    for rec in requirements:
        text=rec.get("text","") if isinstance(rec,dict) else str(rec)
        for clause in re.split(r"[。；;，,\n]",re.sub(r"\s+","",text)):
            if re.search(r"(?:不会|不能|不要|不想|不允许|不可以|禁止|无需|不需要)(?:自己|自行|手工)?焊接|没有(?:电)?烙铁|^(?:要求|必须|全程|请用|采用|整机|希望)?免焊(?:$|接|方案|设计|装配|制作)",clause):
                limit=True
            elif re.search(r"(?:不再要求|取消|不用|不必|无需)免焊|^(?:现在|这次|已经|改为|改成)?(?:我)?(?:允许|可以|能接受|会)(?:自己|自行|手工)?焊接",clause):
                limit=False
    return limit


def _power(spec,report,checks):
    modeled = {p["id"]:p for p in report["design"]["parts"]}
    parts, circuit = {},{"components":[],"reserve_pct":num(spec.get("reserve_pct",0),"电流余量",0,500)}
    for raw in seq(spec.get("components"),32,"电气模块",2):
        item,legacy = _component(raw,modeled,report.get("interfaces",{}),checks)
        pid = item["part"]
        if pid.casefold() in {key.casefold() for key in parts}:
            raise ValueError(f"重复的电气零件 {pid}")
        parts[pid] = item
        circuit["components"].append(legacy)
    drivers=m6_pulse.terminals(spec,parts)
    wiring = _wires(spec.get("wires"),parts,report["measurements"]["parts"])
    circuit["wires"] = [[row["from"],row["to"]] for row in wiring]
    connection = connection_note(spec)
    # Check every mentioned component, even in prose superseded by the power sequence.
    coverage = _coverage(parts,modeled,circuit,checks,spec.get("connection",connection))
    if drivers:
        circuit["wires"]=m6_pulse.energized(drivers,parts,circuit,checks)
    # Share the circuit solver with the legacy engineering tools, but keep
    # identity, evidence, firmware and release authority in the new project.
    rows,summary = electrical._evaluate(circuit)
    supplies = [key for key,p in parts.items() if p["role"]=="supply"]
    _capacitors(parts,circuit,supplies,checks)
    if len(supplies)==1:
        source = supplies[0]
        voltage = parts[source].get("v")
        for key,p in parts.items():
            if p["role"] not in _LOADS:
                continue
            for field,value in p["bound_fields"].items():
                kind = _RATINGS[field]
                if kind not in ("min_v","max_v") or kind in p:
                    continue
                ok = None if voltage is None else (voltage>=value if kind=="min_v" else voltage<=value)
                check(checks, f"rail/{key}/{field}",f"{key} 供电与已绑定接口",ok,
                      f"已绑定 {field}={value:g} V，供电 {voltage if voltage is not None else '待查'} V。"
                      "若不符，请调整电源或选择兼容模块后再次核对。",[source,key],voltage,"V")
    for row in rows:
        code = row["id"]
        affected = [code.split(".",1)[1]] if "." in code else list(parts)
        if code.startswith("voltage."):
            affected += [key for key,p in parts.items() if p["role"]=="supply"]
        if code.startswith(("series.","current.","polarity.","return.")):
            affected = list(parts)
        check(checks,"dc/"+code,row["name"],{"pass":True,"pending":None,"fail":False}[row["status"]],
              row["basis"],affected,row["value"],row["unit"])
    # Peak is a separate constraint. Never silently substitute steady current
    # for a missing motor startup or source/transient rating.
    loads = [key for key,p in parts.items() if p["role"] in _LOADS]
    for key,p in parts.items():
        if p["role"] not in ("supply","switch","inline_switch"):
            continue
        consumers = loads if p["role"]=="supply" else summary["switched_loads"].get(key,[])
        if not consumers:
            continue
        actual = sum(parts[pid].get("peak_a",parts[pid].get("a",0)) for pid in consumers)
        rated = p.get("peak_a")
        complete = all("peak_a" in parts[pid] for pid in consumers)
        charging = [pid for pid,item in parts.items() if item["role"]==_CAP
                    and (p["role"]=="supply" or item["parallel_to"] in consumers)]
        state = None if rated is None or not complete or charging else True
        if rated is not None and actual>rated+1e-8:
            state = False
        peak_detail = f"声明同时峰值{'合计' if complete else '下限'} {actual:g} A。"
        peak_detail += f"峰值容量 {rated:g} A。" if rated is not None else "未给峰值容量。"
        if not complete:
            peak_detail += "部分启动电流未知，额定工作电流仅作下限。"
        if charging:
            peak_detail += "未计入 "+"、".join(charging)+" 的充电浪涌，须核对瞬态能力。"
        check(checks, "peak/"+key, f"{key} 启动电流", state,peak_detail,[key,*consumers,*charging],
              actual if complete and not charging else None, "A")
    for field in ("solder","can_solder"):
        if field in spec and type(spec[field]) is not bool:
            raise ValueError(f"{field} 应为布尔值")
    solder,capable=spec.get("solder"),spec.get("can_solder")
    if _solder_limit(report.get("requirements",[])) is True:
        capable=False
    state = True if solder is False else capable if solder is True else None
    if capable is False and solder is None:
        state=False
    operations=re.sub(r"(?:无需|不必|不需要|禁止|不允许|不要)(?:自己|手工|自行)?焊接","",connection)
    if solder is False and re.search(r"(?<![无不免])(?:需要|必须|需)(?:自己|手工|自行)?焊接|自行(?:焊接|焊上|焊好)|用(?:电)?烙铁焊",operations):
        state=False
    check(checks, "solder", "焊接要求与操作条件", state,
          {True:"按本版声明满足焊接条件或无需焊接，连接器仍需核对。",
           None:"焊接需求或用户操作条件待确认，请先核对是否可以用预制线束。",
           False:"焊接要求与操作条件冲突。请使用预装接口及配套线束，在接线说明和 solder 字段中明确免焊方式。"}[state],parts)
    connection_check="预装接头匹配" if solder is False else "焊接条件"
    check(checks,"actual","低压回路与连接实测",None,
          f"按声明值核算，未核实所有 SKU、供电波动、线径、插头极性、{connection_check}和启动峰值。"
          "断电查导通、正负短接及开关断开，限流空载后再核对温升与堵转。",parts)
    return {"components":parts,"wires":wiring,"summary":summary,"solder":solder,"can_solder":capable,
            "coverage":coverage,"connection":connection,**({"low_side":drivers} if drivers else {})}


def _guide(data):
    def safe(text):
        return escape(str(text)).replace("[","&#91;").replace("]","&#93;").replace("|","&#124;")
    out = [f"# r{data['revision']:03d} 制作核对单", "",
           "按本版零件 ID 核对各项声明。本页不表示已经实测、通电或验证安全。",""]
    if data.get("stock_cuts"):
        out.extend(["## 矩形裁片","","按本版 STEP 读回尺寸裁切，每个零件取一片。",""])
        for group in data["stock_cuts"]:
            out.extend([f"备料第 {group['line']} 行 · {safe(group['material'])}。"+m6_stock_cuts.note(group),""])
            out.extend(f"- {p['part']}　{p['length_mm']:g} × {p['width_mm']:g} mm" for p in group["pieces"])
            out.append("")
    if "circuit" in data:
        c = data["circuit"]
        out.extend(["## 先断电，按实际端子逐一核对", "",
                    "|ID|模块|供电或耐压|持续 / 峰值电流或并联位置|依据（待人工核实）|",
                    "|---|---|---|---|---|"])
        for key,p in c["components"].items():
            voltage,current = rating_cells(p,"待查")
            out.append(f"|{key}|{safe(p['name'])}|{safe(voltage)}|{safe(current)}|{safe(p['basis'])}|")
        if any(p["role"]==_CAP for p in c["components"].values()):
            out.extend(["",POLARIZED_NOTE])
        out.extend(["",m6_wire_plan.LOGICAL,"所有信号地必须有匹配的回流路径。",""])
        def term(pin,branch=None):
            return safe(m6_isolation.terminal_name(c,pin,branch))
        taps=m6_wire_plan.branch_links(c)
        for i,wire in enumerate(c["wires"],1):
            branch=taps.get((wire["from"],wire["to"]))
            length=f"　{wire['length_mm']:g} mm" if "length_mm" in wire else ""
            out.append(f"{i}. {term(wire['from'],branch)} → {term(wire['to'],branch)}　{safe(wire.get('connector',''))}{length}")
        out.extend(m6_wire_plan.guide(c,safe))
        out.extend(m6_isolation.guide(c.get("isolation"),safe))
        out.extend(m6_wire_lengths.guide(m6_isolation.display_lengths(c,safe)))
        solder = {True:"方案需要焊接，先确认工具和能力。",False:"方案按无焊接接口设计，先核对接插件和线束。",None:"尚未确认焊接条件。"}
        out.extend(["",solder[c["solder"]],m6_isolation.reference_heading(c)+safe(c["connection"]),"",
                    "断电测量正负母线是否短接和开关通断。核对实物方向、绝缘、线径、余量和固定。",""])
    if "firmware" in data:
        fw = data["firmware"]
        out.extend(["## 控制与信号", "", f"控制器 {fw['controller']} · {safe(fw['target'])}", ""])
        out.extend(f"- 信号 {i}　{term(s)} → {term(t)}" for i,(s,t) in enumerate(fw["signals"],1))
        out.extend(["", "先在不带动力负载时核对下列预期信号。",""])
        for row in fw["outputs"]:
            hz,period,lo,hi=row["drive"]
            if row["kind"]=="servo":
                schedule=f"{hz} Hz，脉宽 {lo}–{hi} μs，往返周期 {period} ms"
            elif row["kind"]=="pulse":
                schedule=f"高电平 {lo} ms 后关断，最小触发间隔 {period} ms。软件定时，核对实际温升和复位"
            elif row["kind"]=="digital":
                schedule=f"周期 {period} ms，高电平 {lo} ms，软件定时可能有偏差"
            else:
                schedule=f"固定 {hz} Hz，占空比约 {lo*100/65535:.2f}%"
            if row.get("joint_evidence"):
                link=row["joint_evidence"]
                schedule+=f"。关节 {row['joint']}（{'、'.join(link['parts'])}）"
                if "sine_phase" in row:
                    schedule+=f"，余弦往返，相位 {row['sine_phase']:g} 周期，需实测脉宽对应的行程"
            out.append(f"- GPIO{row['pin']}　{schedule}")
        if fw["enable"]:
            mode={"while_low":"低电平时运行","while_high":"高电平时运行","toggle_low":"低电平触发一次切换",
                  "once_low":f"短按一次往返 {fw['enable'].get('cycles')} 次，长按不重复。起点指令保持 {m6_control.RUN_HOME_MS} ms 后停脉冲，实物回位与保持待测"}[fw["enable"]["mode"]]
            if fw.get("input_kind") and fw["enable"]["mode"]=="once_low":
                event="低电平触发" if fw["input_kind"]=="signal" else "触点闭合"
                mode=(f"{fw['enable']['part']} {event}一次往返 {fw['enable']['cycles']} 次，持续有效不重复。"
                      f"起点指令保持 {m6_control.RUN_HOME_MS} ms 后停脉冲，实物回位与保持待测")
            if fw["outputs"][0]["kind"]=="pulse":
                mode="上电先释放。低电平触发一次，持续闭合不重复，间隔内触发会丢弃。动画行程为示意，回位待测"
            out.append(f"- GPIO{fw['enable']['pin']}　{mode}，正式程序软件消抖 {m6_control.RUN_DEBOUNCE_MS} ms")
        avr=fw.get("runtime")==m6_avr.TARGET
        status={"pass":"已编译并回读 AVR HEX" if avr else "已编译为字节码","pending":"尚未取得编译结果","skipped":"未编译","fail":"编译失败"}[fw["compile"]["status"]]
        if fw.get("virtual_io"):
            out.extend(["",m6_control.virtual_run_note(fw["virtual_io"])])
        out.extend(["", f"程序状态为{status}，未烧录、未验证实机。","",
                    "信号只接兼容的驱动板或模块输入，GPIO 不提供动力。输出参数见 systems.json。",
                    "先核对板卡固件、GPIO、定时器和信号电平。移开负载并容许机械全行程，确认可立即硬件断电。",
                    "控制程序先在断开动力时测波形、复位和输入去抖，再限流空载测试。"+
                    ("停发不保证保持或制动。" if avr else "无使能端时调用 run() 即输出，软件停止无法保证卸力。"),
                    ((f"草图为 {m6_avr.SOURCE}。只在编译和引脚仿真通过后按手册验证。" if avr else
                      "主程序为 main.py。若生成 main.mpy，须匹配目标 MicroPython 版本，不能将其直接烧写成板卡系统镜像。")
                     if fw["generated"] else "电气或运动条件有冲突，未生成控制程序。"),
                    ""])
        if avr:
            out.extend(m6_control.deployment_guide(fw))
        out.extend(m6_control.calibration_guide(fw))
    if data.get("drive_load"):
        from . import m6_drive_load
        out.extend(m6_drive_load.guide(data["drive_load"]))
    out.extend(m6_fasteners.guide(data.get("fasteners")))
    if data.get("prints"):
        out.extend(["## 打印件", ""])
        for key,row in data["prints"].items():
            est = row.get("estimates",{})
            out.append(f"- {key} · {row['material']} · 模型局部 {row['up']} 朝上 · {est.get('filament_g','待估')} g · {est.get('duration','时间待估')}。")
            if row.get("process"):
                p=row["process"]
                out.append(f"  试切用 {p['nozzle_diameter']} mm 喷嘴、{p['layer_height']} mm 层高、{p['perimeters']} 圈轮廓、"
                           f"{p['fill_density']} 填充，生成 {row['support_layers']} 层支撑。")
            out.append(f"  本版试切网格 `{row['print_stl']}`。材料与受力条件依据为{safe(row['basis'])}。")
        out.extend(["", "先试印关键配合段，量孔、薄壁和支撑拆除空间。再按实际材料、方向和载荷做强度与热态试验。",""])
    out.extend(["## 未通过或仍需核对", ""])
    out.extend("- "+safe(r["name"])+"　"+safe(r["detail"]) for r in data["checks"] if r["status"]!="pass")
    return "\n".join(out)+"\n"


def apply(stage, report, work=None):
    """Recompute from this proposed design and this stage's actual artifacts."""
    stage = Path(stage)
    raw = report["design"].get("systems",{})
    patterns=any(m.get("kind")=="hole_pattern" for m in report["design"].get("mates",[]))
    if (raw is None or raw=={}) and not patterns:
        return None
    spec = obj({} if raw is None else raw,"components wires wire_routes reserve_pct control prints fasteners isolation solder can_solder connection moving_masses low_side stock_cuts","systems")
    checks = []
    data = {"revision":report["revision"],"project":report["project"],"spec_sha256":digest(spec),
            "checks":checks,"artifacts":["systems.json","build-guide.md"]}
    if patterns or "fasteners" in spec:
        data["fasteners"]=m6_fasteners.evaluate(stage,report,work,checks)
    if spec.get("isolation") and not spec.get("control"):
        raise ValueError("断开位置须对应本版控制计划")
    if "moving_masses" in spec and (not spec.get("control") or not report.get("motion")):
        raise ValueError("运动件质量须绑定到本版已检查的运动关节和控制输出")
    if set(spec)-{"prints","fasteners","isolation","stock_cuts"}:
        data["circuit"] = _power(spec,report,checks)
        motion=report["design"].get("motion",{})
        receipt=report.get("motion")
        if receipt is not None and (motion!=receipt.get("spec")
                or receipt.get("source_sha256")!=file_hash(stage/"assembly.step")):
            raise ValueError("本版运动检查与装配或关节声明不一致，请重新读回后检查配线与控制程序")
        def check_wiring(signals):
            circuit=data["circuit"]
            isolation=m6_isolation.evaluate(spec,circuit,signals,(work or {}).get("source_items",[]),checks)
            if isolation:
                circuit["isolation"]=isolation
            circuit["wire_lengths"]=m6_wire_lengths.evaluate(
                report,circuit,signals,spec.get("wire_routes",[]),checks)
            circuit["wire_plan"]=m6_wire_plan.plan(circuit,checks)
        if "control" in spec:
            fw = data["firmware"] = m6_control.build(stage,spec["control"],data["circuit"]["components"],checks,
                                                    motion=motion,check_wiring=check_wiring,report=report)
            for output in fw["outputs"]:
                if output["kind"]=="pulse" and output["part"] not in data["circuit"].get("low_side",{}):
                    raise ValueError("单脉冲驱动器必须在 low_side 声明对应负载、允许电流与输出接线")
            if motion:
                fw["motion_spec_sha256"]=digest(motion)
                fw["motion_assembly_sha256"]=receipt.get("source_sha256") if receipt else None
            if fw["generated"]:
                data["artifacts"].append(fw["source"])
                if sequence:=m6_control.commissioning(fw):
                    data["circuit"]["commissioning"]=sequence
            if fw["compile"]["status"]=="pass":
                data["artifacts"].append(fw["compile"]["file"])
        else:
            check_wiring([])
        store(stage/"wiring.json",{"revision":report["revision"],"project":report["project"],**data["circuit"],
              "signals":data.get("firmware",{}).get("signals",[])})
        data["artifacts"].append("wiring.json")
    if spec.get("prints"):
        from . import m6_print
        data["prints"] = m6_print.build(stage,spec["prints"],report,checks,data["artifacts"])
    elif "prints" in spec:
        seq(spec["prints"],16,"打印件")
    if "stock_cuts" in spec:
        data["stock_cuts"]=m6_stock_cuts.derive(report,(work or {}).get("source_items",[]))
        for g in data["stock_cuts"]:
            check(checks,f"stock_cut/{g['line']}","矩形裁片与原料行对应",True,m6_stock_cuts.note(g),
                  [p["part"] for p in g["pieces"]])
    if not checks:
        return None
    if data.get("firmware",{}).get("generated") and report.get("motion"):
        from . import m6_drive_load
        load=m6_drive_load.assess(stage,{**report,"systems":data})
        if load.get("channels"):
            data["drive_load"]=load
            for item in load["channels"]:
                check(checks,f"drive_load/{item['pin']}",f"{item['part']} 带载速度与扭矩",None,
                      m6_drive_load.brief(item),[item["part"],*item["parts"]])
    data["status"] = "fail" if any(r["status"]=="fail" for r in checks) else (
        "pending" if any(r["status"]=="pending" for r in checks) else "pass")
    store(stage/"systems.json",data)
    (stage/"build-guide.md").write_text(_guide(data),encoding="utf-8")
    report["systems"] = data
    report["checks"].extend(checks)
    return data
