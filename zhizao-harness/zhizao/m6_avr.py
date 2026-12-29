"""Optional, model-selectable target. Target identity is a design choice, never a purchase verdict."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re
import subprocess

from . import m6_avr_tools, nano_avr, m6_input
from .m6_types import check, label

TARGET = "arduino_avr_nano"
BOARD = "Arduino Nano A000005"
SOURCE = "nano_once/nano_once.ino"
HEX = "nano_once/nano_once.hex"
PIN_NOTE = "D 编号是丝印数字脚号，记录中的 GPIO2 即 D2，不能按排针顺序数脚。"
PROMPT = """
按实物逻辑电压、板型、固件环境与空间自主选控制目标。原有 MicroPython 板默认保持不变，可显式填 control.target="micropython"。
仅在使用原厂经典 Arduino Nano A000005、一个常开干接点触发一个位置舵机往返一次时，可选 control.target="arduino_avr_nano"，board="Arduino Nano A000005"。必须保留原厂型号，兼容版、Nano Every、Nano 33 和其他 CPU 不能代用此目标。
仅适用 16 MHz ATmega328P，control.available_pins、outputs 与 enable 数字均为 D2–D12 丝印编号，按钮与信号不可同脚。enable 用 NO、dry_contact=true、once_low、cycles=1。一个 rotate 正弦关节、运动周期与舵机 period_ms 一致，50 Hz，544–2400 µs 内按实物限定。生成 Arduino 草图和 AVR HEX，自动做指令级引脚验证。
该目标采用稳压 5 V 外部供电接 +5V 和 GND（不可接 VIN），舵机单独分支共地，须确认接收端支持 5 V 逻辑。控制板和模块均声明 logic_v=5，舵机信号端不要接动力。下载用机外单独 Mini-B USB，外电与执行器全部拔开。设计时给排针、底部元件和接插留空间，不能沿用 Pico 的平胶垫安装。Nano 含排针外包约 18×45×18.6 mm，PCB 图纸 18×43.2×1.6 mm，孔 Ø1.8、中心距 15.24×40.64 mm。工作台程序不会自动上传。"""


def selected(raw):
    """Never pick this board by matching a fuzzy marketing name."""
    target = raw.get("target")
    name = label(raw["board"]) if "board" in raw else ""
    precise = name.casefold() in {"arduino nano a000005","arduino nano (a000005)","a000005"}
    if target not in (None,TARGET,"micropython"):
        raise ValueError("控制目标仅支持 micropython 或 arduino_avr_nano")
    if target == TARGET or precise:
        if (name and not precise) or target=="micropython":
            raise ValueError("板型与运行时不符。经典 Nano 需明确 Arduino Nano A000005 和 AVR 目标")
        return True
    if re.search(r"(?i)(?:arduino\s*nano|a000005|\batmega328p?\b|^nano\b)",name):
        raise ValueError("请核对准确板型。仅原厂经典 Nano A000005 使用 AVR 目标，其他板卡不可据名称推定运行环境")
    return False


def validate(raw, components, checks, report=None):
    """Check the physical design assumptions separately from firmware compilation."""
    key = raw["controller"]
    board = components[key]
    controller = board.get("name","")+" "+board.get("basis","")
    spec = (report or {}).get("design",{}).get("systems",{})
    plan = spec.get("connection","")
    controller = re.sub(r"(?:不接受|不选|不用|排除|非)(?:克隆|兼容|仿制|替代)板","",controller)
    if re.search(r"(?i)兼容板|克隆|仿制|替代板|非原厂|clone|compatible|CH340|RP2040|Pico|ESP32|Nano\s*(?:Every|33|ESP|R4)|USB[- ]?C|Type[- ]?C",controller):
        raise ValueError("控制板身份或接口与原厂 A000005 不符，不能沿用经典 Nano 验收")
    if re.search(r"(?i)VSYS|(?<![a-z])GP\d+|Pico|MicroPython",plan):
        raise ValueError("换板后接线仍引用其他控制器，须更新电源、按钮、信号和下载口")
    def valid_power(pins, *, generic=False):
        pos = str(pins.get("pos","")).upper().replace(" ","")
        neg = str(pins.get("neg","")).upper().replace(" ","")
        return ((pos in ("+5V","5V","5V+") or generic and pos in ("","POS"))
                and (neg=="GND" or generic and neg in ("","NEG")))
    if not valid_power(board.get("terminals",{}),generic=True):
        raise ValueError("经典 Nano 稳压 5 V 方案须接 +5V 及 GND，不能接 VIN、VSYS 或 3V3")
    for point in spec.get("isolation",[]):
        if isinstance(point,dict) and point.get("part")==key:
            pins=point.get("pins")
            if not isinstance(pins,dict) or not valid_power(pins):
                raise ValueError("Nano 隔离点的板端供电脚应为 +5V 和 GND，请核对电源与下载口隔离")
    channels = raw.get("outputs") or []
    if len(channels)!=1 or channels[0].get("kind")!="servo":
        raise ValueError("经典 Nano 当前支持单个位置舵机，一次触发一次往返")
    out = channels[0]
    receiver = components[out["part"]]
    if board.get("v")!=5 or board.get("logic_v")!=5 or receiver.get("logic_v")!=5:
        raise ValueError("本目标要求控制器使用稳压 5 V、5 V 逻辑，并确认舵机信号端适配 5 V。不可直接沿用 3.3 V 接线")
    if any(not 2<=p<=12 for p in raw.get("available_pins",[])):
        raise ValueError("经典 Nano 的可用数字引脚清单限 D2–D12，保留串口和板载 LED")
    if "available_pins" in raw and len(raw["available_pins"])!=len(set(raw["available_pins"])):
        raise ValueError("可用数字引脚清单有重复")
    check(checks,"avr_target","经典 Nano 运行环境",True,
          "设计目标为原厂 A000005、16 MHz ATmega328P、Arduino AVR Boards 和 Servo。只核对所选目标，不确认采购件真伪。",
          [key])
    check(checks,"avr_physical","Mini-B 下载、供电与支承",None,
          "核对原厂板标记、引导程序、Mini-B 插头、背面器件与排针避空。机外单独 USB 下载，"
          "实测稳压 5 V 极性和执行器信号耐压，不使用 VIN。兼容板须另行核实。",[key,out["part"]])
    measured = (report or {}).get("measurements",{}).get("parts",{}).get(key)
    if measured:
        span = sorted(round(hi-lo,4) for hi,lo in zip(measured["max"],measured["min"]))
        pose = next((p for p in report["design"]["parts"] if p["id"]==key),{})
        orthogonal = all(abs(a/90-round(a/90))<1e-8 for a in pose.get("rotation",[0,0,0]))
        match = (17.9<=span[0]<=18.5 and 18.5<=span[1]<=19.1 and 43.1<=span[2]<=45.5) if orthogonal else None
        check(checks,"avr_body","含排针控制板外包",match,
              f"STEP 世界包围盒边长 {span} mm。经典 Nano 带排针约 18 × 45 × 18.6 mm，PCB 图纸长 43.2 mm。"
              +("只筛查外包，焊点、安装、线材和插头仍待复核。" if orthogonal else "斜置件须按局部坐标单独复核。"),[key])
    else:
        check(checks,"avr_body","控制板外包尚未核实",None,"未提供板卡 STEP。需另核约 18 × 45 × 18.6 mm 的空间和安装基准。",[key])


def plan_for(fw):
    from . import m6_control, m6_virtual_io
    gate = fw.get("enable") or {}
    if (gate.get("mode")!="once_low" or gate.get("cycles")!=1 or gate.get("dry_contact") is not True
            or gate.get("port")!="NO" or len(fw["outputs"])!=1):
        raise ValueError("经典 Nano 需要常开干接点 NO 接地触发，once_low、cycles=1 和一个舵机")
    channels, _ = m6_virtual_io._plan(fw["outputs"],gate)
    ch, raw = channels[0], fw["outputs"][0]
    joint = raw.get("joint_evidence",{})
    if (joint.get("timing")!="pass" or joint.get("kind")!="rotate" or joint.get("law")!="sine"
            or "sine_phase" not in ch):
        raise ValueError("经典 Nano 的舵机须绑定到与控制周期相符的旋转往返关节")
    _, period, lo, hi = ch["drive"]
    if not (544<=lo<hi<=2400 and period>=400):
        raise ValueError("AVR Servo 支持 544–2400 µs 范围，往返周期需至少 400 ms")
    if any(not 2<=pin<=12 for pin in (ch["pin"],gate["pin"])):
        raise ValueError("经典 Nano 按钮和舵机输出仅支持丝印 D2–D12，不能复用串口")
    start = m6_control._calibration([raw],gate)["channels"][0]["start_us"]
    debounce, home = m6_control.RUN_DEBOUNCE_MS, m6_control.RUN_HOME_MS
    stages=[]
    for key, text, at, duration, active in m6_virtual_io._schedule(period,fw.get("input_kind"))[0]:
        item=dict(id=key,label=text,press_at_ms=at,press_ms=duration,bursts=int(active),
                  cycles=int(active),active_ms=period+home if active else 0)
        if active:
            item.update(signal_start_ms=at+debounce,signal_stop_ms=at+debounce+period+home)
        stages.append(item)
    return dict(servo_pin=ch["pin"],button_pin=gate["pin"],period_ms=period,home_ms=home,
                debounce_ms=debounce,low_us=lo,high_us=hi,start_us=start,phase=ch["sine_phase"],
                reverse=ch.get("reverse",False),rest_ends=raw.get("time_law")=="rest_ends",stages=stages)


def _evidence(plan,source_hash,obs,input_kind=None):
    traces = obs["traces"]
    channel = dict(pin=plan["servo_pin"],frequency_hz=50,min_us=plan["low_us"],max_us=plan["high_us"],
                   start_us=plan["start_us"],home_us=plan["start_us"],cycles_per_burst=[1]*len(traces),
                   stopped=obs["idle_at_end"])
    if plan["rest_ends"]:
        channel["time_law"]="rest_ends"
    triggered=(m6_input.simulation(input_kind) if input_kind else
               "上电按住和短抖动未触发，短按、长按和释放后再按各一次")
    return dict(status="pass",mode=TARGET,source_sha256=source_hash,physical_status="pending",
                **({"input_kind":input_kind} if input_kind else {}),
                scope="AVR 处理器和端口仿真，未烧录，不含实物供电、机构和负载。",
                button_pin=plan["button_pin"],cycles=1,motion_ms=plan["period_ms"],period_ms=plan["period_ms"],
                home_ms=plan["home_ms"],stages=plan["stages"],channels=[channel],avr=obs,
                summary=f"实际编译镜像离线执行 {obs['simulated_ms']} ms。{triggered}。回到起点后停发。")


def generate(stage, fw, checks, involved):
    plan=plan_for(fw)
    source=nano_avr.sketch(plan).encode("ascii")
    target=Path(stage)/SOURCE
    target.parent.mkdir(exist_ok=False)
    target.write_bytes(source)
    fw.update(generated=True,source=SOURCE,source_sha256=sha256(source).hexdigest())
    try:
        if plan["period_ms"]>60_000:
            raise TimeoutError("当前 AVR 仿真时间预算不足")
        build, image, obs = m6_avr_tools.run(source,plan)
        fw["compile"]={**build,"file":HEX}
        fw["virtual_io"]=_evidence(plan,fw["source_sha256"],obs,fw.get("input_kind"))
        (Path(stage)/HEX).write_bytes(image)
        state=True
        why=f"Arduino AVR Boards 1.8.8 · ATmega328P，程序 {build['flash_bytes']}/30720 B，静态 RAM {build['static_ram_bytes']}/2048 B。HEX 已回读。"
    except (OSError,subprocess.TimeoutExpired):
        state=None
        why="未取得锁定版本的 Windows AVR 工具链、Node.js 或仿真超时。仅保存草图，需在开发环境配置工具后复核。"
    except (ValueError,subprocess.CalledProcessError):
        state=False
        why="AVR 工具摘要、编译、HEX 回读或引脚仿真未通过。请核对离线工具与控制范围。"
    if state is not True:
        fw["compile"]={"status":"pending" if state is None else "fail"}
        fw["virtual_io"]=dict(status=fw["compile"]["status"],mode=TARGET,summary=why,physical_status="pending")
    check(checks,"compile","Arduino AVR 编译和 HEX 回读",state,why,involved)
    check(checks,"virtual_io","AVR 输入触发与舵机脉冲模拟" if fw.get("input_kind") else
          "AVR 按键和舵机脉冲模拟",state,fw["virtual_io"]["summary"],involved)
    check(checks,"bench","控制器实机核对",None,"未烧录。断开全部执行器后先测波形，再限流空载验证。",involved)
    return fw


def verify(fw,source,image):
    """Independently reproduce the archived image and the recorded virtual inputs."""
    plan=plan_for(fw)
    if (fw.get("target")!=BOARD or fw.get("source")!=SOURCE or fw["compile"].get("file")!=HEX or
            source!=nano_avr.sketch(plan).encode("ascii") or sha256(source).hexdigest()!=fw["source_sha256"]):
        raise ValueError("AVR 草图与目标、关节或引脚不一致")
    if sha256(image).hexdigest()!=fw["compile"].get("sha256"):
        raise ValueError("AVR HEX 与交付记录不一致")
    try:
        build, actual, obs=m6_avr_tools.run(source,plan)
    except (OSError,subprocess.SubprocessError) as error:
        raise ValueError("无法独立复算 AVR 程序和引脚证据") from error
    if build!={k:v for k,v in fw["compile"].items() if k!="file"} or image!=actual:
        raise ValueError("AVR HEX 与本次编译不一致")
    return _evidence(plan,fw["source_sha256"],obs,fw.get("input_kind"))


def briefing(fw):
    return f"原厂经典 Nano A000005。用 Arduino IDE 打开 {SOURCE}，选择 Arduino AVR Boards 1.8.8 的 Arduino Nano、ATmega328P 和 Servo 1.3.0。{HEX} 是同版校验文件，不含引导程序。"


def deployment(fw):
    return ["#### 第一次连接控制板","",briefing(fw),"",
            "1. 核对实物为原厂 A000005、16 MHz、ATmega328P，确认引导程序和原程序备份。克隆板、其他 Nano 和旧版引导程序须单独核实。",
            "2. 断开全部电源、执行器和外供正负线，测残压并隔离线端。把板取到机外，单独接电脑 Mini-B 数据线。核实正确端口后先编译检查，再由操作者决定是否上传。上传会覆盖原程序。禁止电脑 USB 与外电同时供电。",
            "3. 核实写入结果，拔除电脑 USB。此程序独占 Timer1，修改舵机库、定时器或板型要重新编译和核对。",
            PIN_NOTE,""]


def commissioning(fw):
    if not fw.get("generated") or fw["compile"]["status"]!="pass":
        return []
    plan=plan_for(fw)
    board=fw["controller"]
    part=fw["outputs"][0]["part"]
    contact=fw.get("input_kind")
    test=m6_input.test_contact(fw) if contact else ""
    device=m6_input.nominal(fw) if contact else "按钮"
    release,act,held=("保持触点断开","再闭合一次","持续闭合") if contact else ("稳定松开","再按一次","长按")
    return [dict(step=step,program=SOURCE,source=src,connected=ids,text=text) for step,src,ids,text in (
        ("download","computer_usb",[],"按首次连接步骤，断开外供与执行器，单独用电脑 Mini-B 下载。检查结果后拔掉 USB。"),
        ("signals","external",[board],
         f"{test}断电时将{device} NO 接 D{plan['button_pin']}、COM 接 GND。外供稳压 5 V 接 +5V 与 GND，不接 VIN。"
         f"保持执行器断开，限流上电。{release}至少 {plan['debounce_ms']} ms，{act}并测 D{plan['servo_pin']}。"
         f"预期 50 Hz、{plan['low_us']}–{plan['high_us']} µs，往返 {plan['period_ms']} ms，保持起点 {plan['start_us']} µs 共 {plan['home_ms']} ms 后停发。"),
        ("unloaded","external",[board,part],
         "波形符合后断电、测残压。核对接收端允许 5 V 信号，舵机独立分支供电并共地。脱开传动限流空载试验，"
         f"验证零位、方向与端点，{held}只触发一次。停发不保证保持或制动。异常立即硬件断电。"))]


def calibration(fw):
    rows=commissioning(fw)
    if not rows:
        return []
    return ["#### Nano 空载复核","",*[f"{i}. {r['text']}" for i,r in enumerate(rows,1)],
            "本版不带点动菜单。空载核对完毕后完全断电，再决定是否连接传动。",""]
