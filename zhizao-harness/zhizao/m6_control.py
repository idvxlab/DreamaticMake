"""Compile a numeric signal plan for an explicitly supported controller runtime."""
from __future__ import annotations

from hashlib import sha256
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from .m6_types import check, file_hash, ident, label, num, obj, seq
from . import m6_pulse, m6_avr, m6_input


_WINDOWS_MPY = "a566def289ba50aa40f748a5a3f264f5bc647c82516d6f97a421e7b9818e6dda"
_MPY_DOC = "https://docs.micropython.org/en/latest/reference/mpyfiles.html"


def _compiler():
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        binary = (Path(os.environ["LOCALAPPDATA"]) / "ZhizaoHarness" / "firmware"
                  / "mpy-1.26.1" / "mpy_cross" / "mpy-cross.exe")
        if binary.is_file():
            if file_hash(binary) != _WINDOWS_MPY:
                raise ValueError("本机 mpy-cross 版本摘要变化，未执行编译")
            return binary
    # Unix installations can make the compiler available via the host tool path.
    installed = shutil.which("mpy-cross")
    if not installed:
        raise FileNotFoundError("未找到 mpy-cross")
    return Path(installed).resolve()


def _compile(source, target):
    compiler = _compiler()
    with tempfile.TemporaryDirectory(prefix="zhizao-mpy-") as tmp:
        scratch = Path(tmp)
        (scratch/"main.py").write_bytes(source.read_bytes())
        def run(*args):
            return subprocess.run([str(compiler),*args], cwd=scratch, capture_output=True,
                                  timeout=10, check=True, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        version = run("--version").stdout.decode("utf-8","replace").strip()[:160]
        run("-o","main.mpy","main.py")
        data = (scratch/"main.mpy").read_bytes()
        if not 4 < len(data) <= 256000 or data[0]!=ord("M"):
            raise ValueError("未得到合法的 MicroPython 模块头")
        target.write_bytes(data)
        return {"status":"pass", "compiler":version, "compiler_sha256":file_hash(compiler),
                "file":target.name, "sha256":file_hash(target), "mpy_version":data[1],
                "min_small_int_bits":data[3], "size":len(data), "format":_MPY_DOC}


def _drive(channel):
    kind = channel.get("kind")
    cycle = num(channel.get("period_ms"), "完整往返周期 ms", 100, 3600000, integer=True)
    if kind=="pulse":
        if set(channel).intersection(("freq_hz","duty_pct","low_us","high_us","reverse")):
            raise ValueError("单脉冲仅设置 period_ms、pulse_ms 和对应直线关节 joint")
        return m6_pulse.drive(cycle,channel.get("pulse_ms"))
    if "pulse_ms" in channel:
        raise ValueError("仅 pulse 模式可设置 pulse_ms")
    if kind=="servo":
        if set(channel).intersection(("freq_hz","duty_pct")):
            raise ValueError("舵机使用 low_us/high_us 脉宽范围，按 50 Hz 生成")
        start = num(channel.get("low_us"), "舵机最小脉宽 μs", 500, 2500, integer=True)
        end = num(channel.get("high_us"), "舵机最大脉宽 μs", 500, 2500, integer=True)
        if end <= start or cycle < 200:
            raise ValueError("舵机需要递增的脉宽范围和至少 200 ms 的往返周期")
        return 50, cycle, start, end
    if kind not in ("digital","pwm") or "low_us" in channel or "high_us" in channel:
        raise ValueError("仅支持 servo、digital、pulse、pwm 四种控制信号")
    duty = num(channel.get("duty_pct"), "占空比 %", 0, 100)
    if kind=="digital" and "freq_hz" in channel:
        raise ValueError("数字定时输出的开关周期由 period_ms 指定")
    if kind=="digital":
        return 0, cycle, round(cycle*duty/100), 0
    return num(channel.get("freq_hz"),"PWM 频率",1,50000,integer=True), cycle, round(65535*duty/100),0


def _link_motion(channels, motion, board, checks):
    """Bind timing and commanded direction. Physical travel still needs measurement."""
    joints=motion.get("joints",[])
    servo_count=sum(c["kind"]=="servo" for c in channels)
    unique=(len(joints)==1 and servo_count==1 and joints[0]["kind"]=="rotate"
            and joints[0]["law"]=="sine" and not any("joint" in c for c in channels))
    for row in channels:
        pin=row["pin"]
        servo=row["kind"]=="servo"
        targets=[board,row["part"]]
        inferred="joint" not in row
        if inferred and servo and unique:
            row["joint"]=0
        if "joint" not in row:
            if "reverse" in row:
                raise ValueError(f"GPIO{pin} 的 reverse 需要唯一确定的旋转往返关节，请指定 joint")
            if servo or joints:
                check(checks,f"timing/{pin}",f"GPIO{pin} 运动关联",None,
                      "无法唯一认定受控关节。请在输出填 joint（从 0 计数）并核对传动及往返周期。"
                      "单独的信号计划不能证明实际运动。",targets)
            continue
        index=row["joint"]
        if index>=len(joints):
            raise ValueError(f"GPIO{pin} 声明的关节 {index} 不在本版 motion.joints 中，序号从 0 开始")
        joint=joints[index]
        if "reverse" in row and (not servo or joint["kind"]!="rotate" or joint["law"]!="sine"):
            raise ValueError(f"GPIO{pin} 的 reverse 只适用于绑定旋转往返关节的舵机")
        targets+=joint["parts"]
        cycles=num(joint["cycles"],"每段运动的往返次数",1,12,integer=True)
        interval=num(motion["period_s"],"运动时长",.05,100000)
        phase=num(joint["phase"],"关节周期相位",-1,1)
        expected=1000*interval/cycles
        link=row["joint_evidence"]={
            "binding":"inferred" if inferred else "explicit",
            "parts":joint["parts"],"law":joint["law"],"kind":joint["kind"],
            "phase":phase,"cycles":cycles,"motion_period_s":interval,
            "expected_period_ms":expected,"mechanical_calibration":"pending"}
        if "time_law" in joint:
            if joint["time_law"]!="rest_ends" or not servo or joint["kind"]!="rotate" or joint["law"]!="sine":
                raise ValueError("平滑起停仅支持受舵机控制的旋转往返关节")
            row["time_law"]=link["time_law"]="rest_ends"
        if joint["kind"]=="rotate" and "range" in joint:
            bounds=seq(joint["range"],2,"旋转关节角度范围",2)
            link["range_deg"]=[num(v,"关节角度",-1000000,1000000) for v in bounds]
            if bounds[0]==bounds[1]:
                raise ValueError("旋转关节两个角度端点不能相同")
        info=f"{'推定' if inferred else '指定'}关节 {index}（{'、'.join(joint['parts'])}），"
        state=None
        if row["kind"]=="pulse":
            state=(joint["kind"]=="slide" and joint["law"]=="sine" and phase==0 and cycles==1
                   and joint["range"][0]==0 and math.isclose(expected,row["drive"][1],abs_tol=1e-7))
            link["range_mm"]=list(joint["range"])
            info+=("单脉冲与示意往返的触发窗口一致。示意位移没有反馈，脉冲不决定实际行程。" if state else
                    "需要零位出发、零相位、一次往返的直线关节，最小触发间隔等于整段示意时间。")
            check(checks,f"travel/{pin}",f"GPIO{pin} 直线行程和复位",None,
                  "先断开动力测脉冲，再限流空载测行程、返回时间、实际温升和允许的触发频率。",targets)
        elif not servo:
            info+="开关或固定占空比无法确定机械周期与相位，请补充驱动和传动关系。"
        elif joint["law"]!="sine":
            state=False
            info+="本版运动为匀速单程，舵机程序为周期往返。请调整运动规律或驱动计划。"
        else:
            actual=row["drive"][1]
            # An integral millisecond controller cannot track arbitrary fractional
            # periods without drift. Rounding within half a tick stays unverified.
            state=True if math.isclose(expected,actual,rel_tol=1e-12,abs_tol=1e-7) else (
                None if abs(expected-actual)<=.5 else False)
            row["sine_phase"]=phase
            if state is True and "range_deg" in link:
                # The first target is the next extremum, even for descending
                # ranges. Reversing the drive only mirrors the pulse mapping.
                link["first_target_deg"]=link["range_deg"][1 if phase%1 < .5 else 0]
            info+=f"{interval:g} s 内往返 {cycles} 次，应为 {expected:g} ms，控制周期 {actual} ms。"
            info+=("按同一余弦规律和相位生成归一化指令，未计执行延迟。" if state is True else
                   "整毫秒取整会积累相位差，请调整周期并实测。" if state is None else
                   "请使 period_ms 与 period_s × 1000 / cycles 一致。")
        link["timing"]="pending" if state is None else "pass" if state else "fail"
        check(checks,f"timing/{pin}",f"GPIO{pin} 控制与运动时序",state,info,targets)
        if servo:
            check(checks,f"travel/{pin}",f"GPIO{pin} 行程标定",None,
                  "脉宽不能直接换算为本机的角度或位移。先分离负载，测零位、方向和端点，再核对传动、限位与堵转。",targets)


_JOG_US = 20
_JOG_MS = 300
_BUTTON_TIMING = {"debounce_ms":40,"hold_ms":1000,"home_ms":3000}
RUN_DEBOUNCE_MS = 30
RUN_HOME_MS = 300


def _calibration(channels, gate):
    servos = []
    for row in channels:
        _, _, lo, hi = row["drive"]
        if not hi:  # digital and constant PWM use zero in this slot
            continue
        phase = row.get("sine_phase", 0)
        # Mirror the rounded pulse, never the joint phase. The same rule is
        # used by command() for the first frame and the return-to-start hold.
        delta = int((hi-lo) * (1-math.cos(2*math.pi*phase)) / 2 + .5)
        start = hi-delta if row.get("reverse") else lo+delta
        servos.append({"pin":row["pin"], "mid_us":(lo+hi)//2, "start_us":start})
    if servos:
        cal = {"step_us":_JOG_US, "pulse_train_ms":_JOG_MS, "channels":servos,
               "manual_run":not gate, "physical_status":"pending"}
        if gate and gate.get("dry_contact") is True:
            cal["offline_button"] = {"pin":gate["pin"],**_BUTTON_TIMING}
        return cal


def calibration_copy(source_bytes, fw, pin):
    """Derive an offline one-axis test image from the exact released source."""
    marker = b"BENCH_PIN = None"
    gate = fw.get("enable") or {}
    cal = fw.get("calibration") or {}
    if (type(pin) is not int or not fw.get("generated") or gate.get("dry_contact") is not True
            or cal.get("offline_button",{}).get("pin")!=gate.get("pin")
            or not any(c.get("pin")==pin for c in cal.get("channels",[]))
            or not any(c.get("pin")==pin and c.get("kind")=="servo" for c in fw.get("outputs",[]))
            or not isinstance(source_bytes,bytes) or sha256(source_bytes).hexdigest()!=fw.get("source_sha256")
            or source_bytes.count(marker)!=1 or marker not in source_bytes.splitlines()
            or cal!=_calibration(fw["outputs"],gate)
            or source_bytes.replace(b"\r\n",b"\n")!=_source(fw["outputs"],gate).encode("utf-8")):
        raise ValueError("校准副本须对应本版原程序、常开触点和已声明的舵机引脚")
    return source_bytes.replace(marker,f"BENCH_PIN = {pin}".encode("ascii"))


def commissioning(fw):
    """One ordered power sequence for human instructions and the wiring record."""
    if fw.get("runtime")==m6_avr.TARGET:
        return m6_avr.commissioning(fw)
    cal=fw.get("calibration") or {}
    if not fw.get("generated") or not cal.get("offline_button"):
        return []
    rows=[]
    targets={r["pin"]:r["part"] for r in fw["outputs"]}
    board=fw["controller"]
    contact=fw.get("input_kind")
    device=m6_input.nominal(fw)
    def add(step,program,source,connected,text):
        rows.append(dict(step=step,program=program,source=source,connected=connected,text=text))
    for channel in [*cal["channels"],None]:
        if channel:
            pin=channel["pin"]
            program=f"calibration/GPIO{pin}/main.py"
            image=f"校准 {targets[pin]}，将 `{program}` 保存为板上的 `main.py`，确认 `BENCH_PIN = {pin}`。"
            receivers=[targets[pin]]
            test="按下方点动方法测中点与各步脉宽。"
            wiring="只接该路空载舵机的电源、地和信号，其他执行器保持断开。"
            action="按下方点动方法逐步标定。"
        else:
            program="main.py"
            image="恢复未改动的本版原程序 `main.py`，确认 `BENCH_PIN = None`。"
            receivers=list(dict.fromkeys(targets.values()))
            gate=fw["enable"]
            released="保持触点断开" if contact else "稳定松开按钮"
            test=f"复位后先{released}至少 {RUN_DEBOUNCE_MS} ms，再按正式触发方式测待机、起动、完整周期和停机波形。"
            wiring="按运行接线接回全部受控模块，保持传动脱开。"
            if gate["mode"]=="once_low":
                held="持续闭合" if contact else "长按"
                test+=f"一次触发应往返 {gate['cycles']} 次，结束时发起点指令 {RUN_HOME_MS} ms 后停发。{held}不应重复触发。"
                action="空载验证触发次数、停止和实际回位。停发不保证保持位置。"
            else:
                action="空载验证触发与停止。停发不会主动回位，安装传动前须重新确认起点。"
        add("download",program,"computer_usb",[],
            "断开全部电源与 USB，按器件说明安全放电并测残压。拔开执行器所有线和板端外部供电正负线，"
            "隔离裸露端。确认无其他供电路径后单独接电脑 USB。"+image+"核对板上文件后拔掉电脑 USB。")
        add("signals",program,"external",[board],
            f"仅测控制板 {board}。电脑 USB 保持拔出，执行器的电源、地和信号全部断开。"
            f"断电接好板端外部供电线和{device}，检查极性、绝缘与无短路后接外部限流电源。"
            f"测复位和{'触点' if contact else '按键'}信号。"+test+"结果不符或无法测量时停止。完全断电并测残压后再改线。")
        add("unloaded",program,"external",[board,*receivers],
            "信号核对通过且无残压后，"+wiring+
            "复核极性、共地及绝缘后再接外部限流电源。"+action+
            "完成后完全断电，确认无残压。")
    return rows


def deployment_brief(fw):
    """Name the first file and board destination for this controller's actual entry point."""
    if not fw.get("generated") or fw.get("compile",{}).get("status")!="pass":
        return ""
    if fw.get("runtime")==m6_avr.TARGET:
        return m6_avr.briefing(fw)
    cal=fw.get("calibration") or {}
    if cal.get("offline_button"):
        pin=cal["channels"][0]["pin"]
        first=(f"先用 calibration/GPIO{pin}/main.py，保存为板上的 main.py，核对 BENCH_PIN = {pin}。"
               "逐路校准通过后，再按相同隔离步骤写回包根目录的 main.py，核对 BENCH_PIN = None。")
    elif cal:
        first="先将包根目录的 main.py 另存为板上的 bench.py，在交互终端逐路校准。"
        first+=("本版由终端手动启动。" if cal["manual_run"] else "校准通过后才把原版 main.py 写回板上作为启动程序。")
    else:
        first="使用包根目录的 main.py，保存为板上的 main.py。复位时可能立即输出，保持执行器断开。"
    return ("本版只部署 MicroPython 源码。main.mpy 仅供核对编译结果，不上传、不改名，也不能当作系统固件。"+first)


def deployment_guide(fw):
    brief=deployment_brief(fw)
    if not brief:
        return []
    if fw.get("runtime")==m6_avr.TARGET:
        return m6_avr.deployment(fw)
    out=["#### 第一次连接控制板","",brief,"",
         "1. 先核对实物板型号、版本、引脚和供电说明。确认支持通过电脑 USB 单独供电和传输数据后，"
         "断开所有电源和 USB，确认无残压。拔开执行器所有线及板端外部供电正负线，隔离线端。"
         "排除其他供电路径后，只用 USB 数据线连接电脑。旧程序可能立即运行。",
         "2. 打开支持 MicroPython 的编辑器，选择实物板对应的解释器和串口。进入交互终端（REPL），"
         "必要时按 Ctrl+C 中断旧程序。在 `>>>` 后输入 `import sys`，再输入 `print(sys.implementation)`，"
         "应看到 `micropython`。核对版本，再输入 `from machine import Pin, PWM`，应无报错。"
         "无提示符时先检查数据线、端口和串口占用。若缺少固件，先备份，再按这个型号的官方说明安装。"
         "型号不明、无法备份或检查失败时停下，不要擦除或尝试其他板卡的固件。",
         "3. 将板上原文件备份到电脑，停用旧项目的自动启动代码，保留板卡必需的初始化。"
         "按板卡说明找到启动目录。正常启动时，若有 `boot.py`，它应先执行并返回，随后才运行 `main.py`。"
         "在编辑器打开本次指定的源码，选择“另存到设备”，保存到该目录。仅在电脑上保存或点一次运行不会完成部署。",
         "4. 每次写入后，从设备文件列表重新打开目标文件，逐项比对文件名、内容和本次源码。"
         "不一致时停下。退出编辑器并拔掉电脑 USB，再按下方工序测信号。禁止电脑 USB 与外部电源同时供电。",""]
    cal=fw.get("calibration") or {}
    if cal and not cal.get("offline_button"):
        out.extend(["空载点动需要交互终端。外部供电时须使用经板卡资料确认、不会另行供电的隔离通信接口。"
                    "无法保持供电隔离时，停在断电检查阶段。",""])
    return out


def verify_deployment(fw,source,guide):
    """Do not package instructions for a different startup mode or different source."""
    section="\n".join(deployment_guide(fw)).strip()
    if fw.get("runtime")==m6_avr.TARGET:
        if (not section or guide.replace("\r\n","\n").count(section)!=1
                or fw.get("calibration") or source!=m6_avr.nano_avr.sketch(m6_avr.plan_for(fw)).encode("ascii")):
            raise ValueError("首次部署说明、Nano 控制目标与本版草图不一致")
        return
    outputs,gate=fw["outputs"],fw.get("enable")
    if (not section or guide.replace("\r\n","\n").count(section)!=1
            or fw.get("calibration")!=_calibration(outputs,gate)
            or source.replace(b"\r\n",b"\n")!=_source(outputs,gate).encode("utf-8")):
        raise ValueError("首次部署说明、启动方式与本版控制程序不一致")


def _direction_note(channel):
    """State endpoint intent separately from the phase-dependent boot pose."""
    joint=channel.get("joint_evidence")
    if "sine_phase" not in channel or not joint:
        return ""
    note=(f"对应关节 {channel['joint']}（{'、'.join(joint['parts'])}），"
          f"设计相位 {channel['sine_phase']:g} 周期。")
    if joint["kind"]=="rotate":
        first,last=channel["drive"][2:]
        if channel.get("reverse"):
            first,last=last,first
        limits=joint.get("range_deg")
        a,b=(f"{limits[0]:g}°",f"{limits[1]:g}°") if limits else ("第一端点","第二端点")
        note+=("反向映射" if channel.get("reverse") else "正向映射")
        note+=f"的设计目标为 {a} 对应 {first} μs，{b} 对应 {last} μs。"
        note+=f"增大脉宽时，预期朝{a if channel.get('reverse') else b}移动。"
        # Older trial packs must still reproduce their original guide.
        if limits and "first_target_deg" in joint:
            if channel["sine_phase"]%1 in (.25,.75):
                mid=f"{sum(limits)/2:g}°"
                target,other=(a,b) if joint["first_target_deg"]==limits[0] else (b,a)
                note+=f"每周期目标角顺序为 {mid} → {target} → {mid} → {other} → {mid}。"
            else:
                note+=f"从程序起点先朝 {joint['first_target_deg']:g}° 移动。"
    if channel.get("time_law")=="rest_ends":
        note+="整段开始和结束各用四分之一周期平滑起停，中间往返连续。实际加减速还需空载核对。"
    return note+"实测脉宽增大时的转向，核对预览起点和首段方向。相位一致不能证明实物转向或角度正确。"


def _button_guide(fw):
    cal=fw["calibration"]
    key = cal["offline_button"]
    contact=fw.get("input_kind")
    out = ["", "#### "+m6_input.calibration_title(fw), "",
           "先拆开传动与舵盘，固定舵机。按实际板卡和舵机资料核对供电、共地、信号电平和整段脉宽。"
           "资料不符或缺少安全范围时先停下。准备可立即断电的限流电源。首次中点指令也可能引起大幅转动。",
           "固定控制板前先断电试插下载口，确认装机后仍可拔插。先备份并停用旧启动程序。"
           "试制包缺少对应校准副本时先停止，重新核对版本与文件完整性。"
           "若仅有独立源码，复制本版原件，仅在副本中把 `BENCH_PIN = None` 改为所列值。"
           "请勿同时安装正常程序或其字节码。", "",
           f"{m6_input.nominal(fw)} NO 接 GPIO{key['pin']}，COM 接控制板地。每路校准通过后再继续下一路，最后恢复正式程序。",""]
    if contact:
        out.extend([m6_input.test_contact(fw)+"禁止将触点接到电源正极或有源输出。",""])
    outputs={r["pin"]:r for r in fw["outputs"]}
    for row in cal["channels"]:
        pin = row["pin"]
        out.append(f"- GPIO{pin} 首次指令为中点 {row['mid_us']} μs，程序起点为 {row['start_us']} μs。")
        if note:=_direction_note(outputs[pin]):
            out.append("  "+note)
    out.extend(["","**按顺序核对供电和接线**",""])
    for i,row in enumerate(commissioning(fw),1):
        out.append(f"{i}. {row['text']}")
    out.extend(["","上述空载检查通过后才可断电安装传动，按已校准的起点定位。断电复查全行程，再进行带载试验。","",
           "**点动方法（仅在校准副本运行时使用）**",""])
    if contact:
        out.append(
           f"上电后先保持触点断开。闭合和断开均需通过 {key['debounce_ms']} ms 消抖，两种状态各留至少 0.1 秒。"
           "每次闭合后再断开才发指令。第一次只发中点指令，与闭合时长无关。"
           f"之后闭合不足 {key['hold_ms']/1000:g} 秒增大脉宽，闭合 {key['hold_ms']/1000:g} 秒至不足 "
           f"{key['home_ms']/1000:g} 秒减小，闭合至少 {key['home_ms']/1000:g} 秒再断开只向程序起点靠近一步。"
           f"增减只指脉宽。每步最多 {cal['step_us']} μs，约 {cal['pulse_train_ms']} ms 后停发。"
           "每次间隔至少 1 秒，持续闭合不连发，已到端点时继续向外调无输出。复位后从中点重新开始。")
    else:
        out.append(f"上电后先稳定松开按钮。按下与松开均需通过 {key['debounce_ms']} ms 消抖，两种状态各留至少 0.1 秒。"
           "松开后才发指令。首次有效按键只发中点指令，与按住时长无关。"
           f"之后短按不足 {key['hold_ms']/1000:g} 秒增大脉宽，长按 {key['hold_ms']/1000:g} 秒至不足 "
           f"{key['home_ms']/1000:g} 秒减小，按住至少 {key['home_ms']/1000:g} 秒再松开只向程序起点靠近一步。"
           f"增减只指脉宽。每步最多 {cal['step_us']} μs，约 {cal['pulse_train_ms']} ms 后停发。"
           "每次间隔至少 1 秒，按住不连发，已到端点时继续向外按无输出。复位后从中点重新开始。")
    out.extend([f"逐步记录本版号、零件 ID、{'触点操作' if contact else '按键操作'}、实测脉宽、角度、方向及端点余量。不要靠撞限位寻找端点。"
           "停发不保证保持或回位，异常立即切断动力。方向或范围不符时先修改设计并重新生成。",""])
    return out


def calibration_guide(fw):
    """Describe only the entries in this revision of the generated controller."""
    if fw.get("runtime")==m6_avr.TARGET:
        return m6_avr.calibration(fw)
    cal = fw.get("calibration")
    if not cal or not fw.get("generated"):
        return []
    if cal.get("offline_button"):
        return _button_guide(fw)
    out = ["", "#### 上板前的准备与空载点动", "",
           "1. 固定控制板前先留出 USB 下载口。断开全部电源和 USB，拆开舵盘与传动，固定舵机本体。"
           "按实物资料核对脉宽范围和电平，备好可立即切断动力的开关。首次指令可能让轴大幅转动。",
           "2. 保持动力断开，备份并停用板上自动运行的程序。把本版 `main.py` 另存为板上的 `bench.py`，"
           "在 MicroPython 交互终端输入 `import bench`。导入不输出。先测波形，断电接线后才限流空载试验。",
           "3. 每次只操作一路。先给中点指令，再逐次增减，测轴转向和角度。每次只输入一条命令，"
           f"每步最多 {cal['step_us']} μs，约 {cal['pulse_train_ms']} ms 后自动停发。"
           "记录实测安全范围，不要用撞限位来找端点。遇到异响、卡滞或电流异常立即切断动力。", ""]
    outputs={r["pin"]:r for r in fw.get("outputs",[])}
    for row in cal["channels"]:
        pin = row["pin"]
        out.append(f"- GPIO{pin} 首次 `bench.jog({pin})` 发中点 {row['mid_us']} μs。"
                   f"用 `bench.jog({pin}, 1)` 增大，`bench.jog({pin}, -1)` 减小。"
                   f"用 `bench.jog({pin}, 'start')` 每次向程序起点 {row['start_us']} μs 靠近一步。")
        if note:=_direction_note(outputs.get(pin,{})):
            out.append("  "+note)
    out.extend(["", "返回值为本次指令脉宽（μs），不代表实测位置。再次省略步向会重发上一条指令。"
                "停发后不保证保持或回位。复位后从中点重新校准。先核实方向、起点和两端余量，"
                "若不符先改设计并重新生成。通过后断电接入传动，复查机械起点与行程，再做带载试验。",
                ("本版没有使能输入，上电不自动运行。确认可连续动作后在终端调用 `bench.run()`，"
                 "用 Ctrl+C 退出，紧急时直接切断动力。" if cal["manual_run"] else
                 f"正常运行时先断开动力，按目标板说明安装原版 `main.py`。上电后使能输入需先稳定释放至少 {RUN_DEBOUNCE_MS} ms，"
                 "复核使能输入和复位行为后再接动力。"), ""])
    return out


_JOG_SOURCE = '''
_last_us = {}


def jog(pin, step=0):
    # Import as bench.py. Disconnect the linkage and verify servo limits first.
    if type(pin) is not int or (step != "start" and (type(step) is not int or step not in (-1, 0, 1))):
        raise ValueError("use servo GPIO and -1, 0, 1 or 'start'")
    if pin not in CAL:
        raise ValueError("not a servo output")
    lo, hi, start = CAL[pin]
    if pin not in _last_us and step != 0:
        raise ValueError("issue midpoint with jog(pin) first")
    pulse = _last_us.get(pin, (lo + hi) // 2)
    if step == "start":
        delta = max(-JOG_US, min(JOG_US, start - pulse))
    else:
        delta = step * JOG_US
    target = max(lo, min(hi, pulse + delta))
    if step in (-1, 1) and target == pulse:
        raise ValueError("command limit reached")
    line = Pin(pin, Pin.OUT, value=0)
    pwm = PWM(line, freq=50, duty_u16=0)
    try:
        pwm.duty_u16((target * 65535 + 10000) // 20000)
        # Even a shortened pulse train may move the shaft. Bound the next
        # change against the last command, never an inferred physical pose.
        _last_us[pin] = target
        sleep_ms(JOG_MS)
    finally:
        try:
            pwm.duty_u16(0)
        finally:
            pwm.deinit()
    return target

'''


_BUTTON_SOURCE = '''

def button_jog(pin):
    if type(pin) is not int or pin not in CAL:
        raise ValueError("invalid bench servo pin")
    for gpio, _, _, _, _, _ in CHANNELS:
        Pin(gpio, Pin.OUT, value=0)
    button = Pin(ENABLE, Pin.IN, Pin.PULL_UP)
    _last_us.clear()
    raw = not bool(button.value())
    changed = ticks_ms()
    armed = False
    started = None
    while True:
        now = ticks_ms()
        down = not bool(button.value())
        if down != raw:
            raw, changed = down, now
        if ticks_diff(now, changed) >= DEBOUNCE_MS:
            if raw and armed:
                started, armed = changed, False
            elif not raw and started is not None:
                # A held input never moves the shaft. Only a complete
                # debounced press/release after arming can issue one train.
                duration = ticks_diff(changed, started)
                started = None
                if duration >= DEBOUNCE_MS:
                    if pin not in _last_us:
                        jog(pin)
                    else:
                        lo, hi, home = CAL[pin]
                        current = _last_us[pin]
                        if duration >= HOME_MS_BUTTON:
                            if current != home:
                                jog(pin, "start")
                        elif duration >= HOLD_MS:
                            if current > lo:
                                jog(pin, -1)
                        elif current < hi:
                            jog(pin, 1)
                # Discard input during the pulse train. Require a fresh
                # stable release before the next press, including on reset.
                raw, changed = not bool(button.value()), ticks_ms()
            elif not raw:
                armed = True
        sleep_ms(10)


def boot():
    if BENCH_PIN is None:
        run()
    else:
        button_jog(BENCH_PIN)

'''


_REST_ENDS_SOURCE = '''def burst_phase(ms, period):
    total = BURST * period
    if ms <= 0 or ms >= total:
        return 0
    edge = min(ms, total - ms)
    if 4 * edge >= period:
        return ms % period
    y = 4 * edge / period
    start = period / 4 * y * y * y * (6 + y * (-8 + 3 * y))
    return start if ms < total - ms else period - start
'''


def _source(channels, gate):
    # The only variable literals interpolated into this source are integers,
    # booleans and bounded numeric phase offsets. No model text.
    if len(channels)==1 and channels[0].get("kind")=="pulse":
        return m6_pulse.source(channels[0],gate,RUN_DEBOUNCE_MS)
    vals = [(row["pin"],*row["drive"],row.get("sine_phase")) for row in channels]
    reversed_pins=tuple(row["pin"] for row in channels if row.get("reverse"))
    mirror=(f"\n        if spec[0] in {reversed_pins!r}:\n            pulse_us = hi - (pulse_us - lo)"
            if reversed_pins else "")
    button = gate.get("pin") if gate else None
    mode = gate["mode"] if gate else ""
    calibration = _calibration(channels, gate)
    jog = ""
    startup = "run()"
    if calibration:
        bounds = {row["pin"]:row["drive"][2:] for row in channels}
        table = {c["pin"]:(*bounds[c["pin"]],c["start_us"]) for c in calibration["channels"]}
        jog = f"\nCAL = {table!r}\nJOG_US = {_JOG_US}\nJOG_MS = {_JOG_MS}\n" + _JOG_SOURCE
        if calibration["manual_run"]:
            startup = 'print("Servo idle. Import as bench.py for unloaded jog() before manual run().")'
        elif key := calibration.get("offline_button"):
            jog += (f"\nBENCH_PIN = None\nDEBOUNCE_MS = {key['debounce_ms']}\n"
                    f"HOLD_MS = {key['hold_ms']}\nHOME_MS_BUTTON = {key['home_ms']}\n" + _BUTTON_SOURCE)
            startup = "boot()"
    phase_rule="elapsed % spec[2] if elapsed < BURST * spec[2] else 0"
    if any("time_law" in c for c in channels):
        if mode!="once_low" or not all(c.get("time_law")=="rest_ends" for c in channels):
            raise ValueError("平滑起停需要所有舵机按一次同步往返")
        phase_rule="burst_phase(elapsed, spec[2])"
        jog+="\n"+_REST_ENDS_SOURCE
    return f'''# MicroPython. Verify board GPIO, logic levels, supplies and travel before use.
# Use logic inputs on an isolated driver or powered receiver, never drive a motor from GPIO.
from machine import Pin, PWM
from math import cos, pi
from time import sleep_ms, ticks_ms, ticks_diff

CHANNELS = {vals!r}  # gpio, Hz (0=digital), cycle ms, duty or low us, high us, optional phase
ENABLE = {button!r}
ACTIVE_LOW = {mode != "while_high"!r}
TOGGLE = {mode == "toggle_low"!r}
BURST = {gate["cycles"] if mode=="once_low" else 0}
HOME_MS = {RUN_HOME_MS}  # issue the start command before going quiet, verify unloaded
{jog}

def command(spec, phase):
    _, hz, period, lo, hi, offset = spec
    if not hz:
        return int(phase < lo)
    if not hi:
        return lo
    if offset is None:
        triangle = period - abs(period - 2 * phase)
        pulse_us = lo + (hi - lo) * triangle // period
    else:
        fraction = (1 - cos(2 * pi * (phase / period + offset))) / 2
        pulse_us = lo + int((hi - lo) * fraction + 0.5){mirror}
    return (pulse_us * 65535 + 10000) // 20000


def run():
    button = None if ENABLE is None else Pin(ENABLE, Pin.IN, Pin.PULL_UP if ACTIVE_LOW else Pin.PULL_DOWN)
    outputs = []
    phases = [0] * len(CHANNELS)
    enabled = button is None
    pressed = stable = False
    armed = {not bool(calibration)!r}  # servo gates require a stable release after boot
    elapsed = 0
    try:
        for pin, hz, _, _, _, _ in CHANNELS:
            line = Pin(pin, Pin.OUT, value=0)
            outputs.append(PWM(line, freq=hz, duty_u16=0) if hz else line)
        previous = changed = ticks_ms()
        while True:
            now = ticks_ms()
            dt = max(0, ticks_diff(now, previous))
            previous = now
            if BURST and enabled:
                elapsed += dt
                if elapsed >= BURST * CHANNELS[0][2] + HOME_MS:
                    enabled = False
            if button is not None:
                level = bool(button.value()) != ACTIVE_LOW
                if level != pressed:
                    pressed, changed = level, now
                if not pressed and not enabled and ticks_diff(now, changed) >= {RUN_DEBOUNCE_MS}:
                    armed = True
                if stable != pressed and ticks_diff(now, changed) >= {RUN_DEBOUNCE_MS}:
                    stable = pressed
                    if BURST:
                        if stable and armed and not enabled:
                            enabled, armed, elapsed = True, False, 0
                    elif TOGGLE:
                        if armed and stable:
                            enabled = not enabled
                    else:
                        enabled = armed and stable
            for i, spec in enumerate(CHANNELS):
                if BURST:
                    phases[i] = {phase_rule}
                else:
                    phases[i] = (phases[i] + dt) % spec[2] if enabled else 0
                value = command(spec, phases[i]) if enabled else 0
                if spec[1]:
                    outputs[i].duty_u16(value)
                else:
                    outputs[i].value(value)
            sleep_ms(10)
    finally:
        for i, line in enumerate(outputs):
            if CHANNELS[i][1]:
                line.duty_u16(0)
                line.deinit()
            else:
                line.value(0)


if __name__ == "__main__":
    {startup}
'''


def virtual_run_note(result):
    status={"pass":"符合预期","pending":"尚未完成","fail":"发现冲突"}[result["status"]]
    title="传感触发和单脉冲模拟" if result.get("mode")=="pulse" else "按钮和舵机指令模拟"
    if result.get("input_kind") and result.get("mode")!="pulse":
        title="输入触发与舵机指令模拟"
    return (title+status+"。"+result["summary"].rstrip("。")+
            "。模拟不含实物接线、板卡时钟误差和机械负载，仍须测信号、空载和装机复验。")


def build(stage, raw, parts, checks, *, motion=None, check_wiring=None, report=None):
    obj(raw, "controller outputs enable available_pins board target", "控制计划")
    avr=m6_avr.selected(raw)
    board = ident(raw.get("controller"))
    if board not in parts or parts[board]["role"]!="controller":
        raise ValueError(f"控制器 {board} 需要引用 role=controller 的受电模块")
    known_pins = None
    if "available_pins" in raw:
        known_pins = {num(i,"可用 GPIO",0,255,integer=True)
                      for i in seq(raw["available_pins"], 128, "可用 GPIO", 1)}
    pins, endpoints, channels = set(),set(),[]
    signals = []
    def connect(channel, direction):
        pin = num(channel.get("pin"), "GPIO", 0, 255, integer=True)
        if pin in pins:
            raise ValueError(f"GPIO{pin} 同时分配给多个端口")
        pins.add(pin)
        part = ident(channel.get("part"))
        if part not in parts or part==board or parts[part]["role"] not in ("load","sensor","actuator","driver"):
            raise ValueError(f"{part} 须为声明供电的输入模块、驱动器或执行器")
        port = ident(channel.get("port"))
        if (port.lower() in ("pos","neg","gnd","vcc","vin","vout","ground","vdd","power","supply","bat","out_pos","out_neg")
                or port.casefold() in {n.casefold() for n in parts[part]["terminals"].values()}):
            raise ValueError("GPIO 不能接到供电、回路或电机动力端子")
        if (part,port.casefold()) in endpoints:
            raise ValueError(f"{part}.{port} 重复接线")
        endpoints.add((part,port.casefold()))
        logic = parts[part].get("logic_v")
        mcu = parts[board].get("logic_v")
        both = logic is not None and mcu is not None
        check(checks, f"logic/{pin}", f"GPIO{pin} 信号电平",
              mcu==logic if both else None,
              f"控制器 {mcu:g} V，{part}.{port} 声明 {logic:g} V。只核对标称逻辑域，"
              "输入门限、耐压和电平转换待核对。" if both else "补充两端的逻辑电压与输入门限。",
              [board,part])
        signal = f"{board}.GPIO{pin}"
        endpoint = f"{part}.{port}"
        signals.append([signal,endpoint] if direction=="out" else [endpoint,signal])
        return pin

    for out in seq(raw.get("outputs"), 8, "信号输出", 1):
        obj(out,"part port pin kind period_ms low_us high_us duty_pct freq_hz joint reverse pulse_ms", "控制输出")
        pin = connect(out,"out")
        drive = _drive(out)
        channels.append({"pin":pin,"part":out["part"],"port":out["port"],"kind":out["kind"],"drive":list(drive)})
        if "reverse" in out:
            if type(out["reverse"]) is not bool or out["kind"]!="servo":
                raise ValueError("reverse 应为布尔值，只适用于绑定旋转往返关节的舵机")
            channels[-1]["reverse"]=out["reverse"]
        if "joint" in out:
            channels[-1]["joint"]=num(out["joint"],"关节序号",0,15,integer=True)
    _link_motion(channels, motion or {}, board, checks)
    for channel in channels:
        channel.setdefault("reverse",False)
    gate = raw.get("enable")
    pulse=any(c["kind"]=="pulse" for c in channels)
    if pulse and (len(channels)!=1 or parts[channels[0]["part"]]["role"]!="driver"
                  or "joint" not in channels[0] or not isinstance(gate,dict)
                  or gate.get("mode")!="once_low" or gate.get("cycles")!=1):
        raise ValueError("单脉冲须由独立驱动器输出，绑定直线关节，采用 once_low 且 cycles 为 1")
    if gate is not None:
        obj(gate,"part port pin mode dry_contact cycles","控制输入")
        presentation=m6_input.presentation(gate,report)
        if gate.get("mode") not in ("toggle_low","while_high","while_low","once_low"):
            raise ValueError("输入模式应为 toggle_low、while_high、while_low 或 once_low")
        if gate["mode"]=="once_low":
            count=num(gate.get("cycles"),"单次触发往返次数",1,12,integer=True)
            if not pulse and (any(c["kind"]!="servo" for c in channels) or len({c["drive"][1] for c in channels})!=1):
                raise ValueError("once_low 仅支持同周期舵机，不能把数字高电平当作回位指令")
            for channel in channels:
                link=channel.get("joint_evidence")
                state=(count==link["cycles"]) if link else None
                trigger=(f"触发一次往返 {count} 次，持续有效不重复。" if presentation else
                         f"按下触发 {count} 次，松开不打断，长按不重复。")
                check(checks,f"burst/{channel['pin']}","单次触发与动画往返次数",state,trigger+
                      (f"动画为 {link['cycles']} 次。" if link else "未找到对应动画。"),
                      [board,channel["part"],*(link or {}).get("parts",[])])
        elif "cycles" in gate:
            raise ValueError("只有 once_low 可以设置单次触发的 cycles")
        if type(gate.get("dry_contact",False))!=bool:
            raise ValueError("dry_contact 应为布尔值")
        if gate.get("dry_contact"):
            part=ident(gate.get("part"))
            pin=num(gate.get("pin"),"GPIO",0,255,integer=True)
            if gate.get("mode") not in ("toggle_low","while_low","once_low") or gate.get("port")!="NO":
                raise ValueError("常开无源触点只支持 NO 接低有效输入，COM 接控制板地")
            if part in parts or pin in pins:
                raise ValueError("无源触点须使用独立零件 ID 和未复用的输入引脚，禁止再接电源母线")
            pins.add(pin)
            endpoints.add((part,"no"))
            signals.extend([[part+".NO",f"{board}.GPIO{pin}"],[part+".COM",board+".GND"]])
            check(checks,"contact/"+part,"无源常开触点",None,
                  "使用控制器内部上拉，触点断开时应开路，闭合时将输入接地。断电核对 NO 与 COM，禁止接电源或有源输出。",
                  [part,board])
        else:
            connect(gate,"in")
    joints=(motion or {}).get("joints",[])
    if any("time_law" in j for j in joints):
        if (not gate or gate["mode"]!="once_low" or len(channels)!=len(joints)
                or {c.get("joint") for c in channels}!=set(range(len(joints)))
                or any(c.get("time_law")!="rest_ends" or c["joint_evidence"]["timing"]!="pass"
                       or c["joint_evidence"]["cycles"]!=gate["cycles"] for c in channels)):
            raise ValueError("平滑起停需要 once_low，所有往返关节须与舵机一一对应且周期、次数完全一致")
    used = sorted(pins)
    check(checks, "gpio", "控制板引脚分配", pins<=known_pins if known_pins is not None else None,
          "使用 GPIO " + ", ".join(str(p) for p in used) +
          ("。按声明的可用引脚比较，复用功能、PWM 资源及启动状态待板上核验。" if known_pins is not None
           else "。未提供可用引脚清单，须核对控制板的实际引脚与复用资源。"),[board])
    result = {"controller":board,"target":label(raw.get("board","MicroPython，具体控制板待核对")),
              "signals":signals,"outputs":channels,"enable":gate,"uploaded":False,"tested_on_board":False}
    if gate:
        result.update(presentation)
    if avr:
        result.update(runtime=m6_avr.TARGET,target=m6_avr.BOARD)
        m6_avr.validate(raw,parts,checks,report)
        m6_avr.plan_for(result)
    if check_wiring is not None:
        check_wiring(signals)
    involved = [board]+[p for p,_ in endpoints]
    if gate:
        check(checks,"disable","停机行为与断电",None,
              "禁止输出时将 PWM 占空比或数字输出置零，重新使能后从周期起点执行。无脉冲不能保证位置保持或立即制动，请空载验证。",
              involved)
    if any(c["status"]=="fail" for c in checks):
        check(checks,"compile","控制程序编译",None,"存在冲突，先修正供电、信号或运动时序。",involved)
        return {**result,"generated":False,"compile":{"status":"skipped"}}
    if avr:
        return m6_avr.generate(stage,result,checks,involved)
    source = stage/"main.py"
    source.write_text(_source(channels,gate),encoding="utf-8")
    result.update(generated=True,source=source.name,source_sha256=file_hash(source))
    if calibration := _calibration(channels,gate):
        result["calibration"] = calibration
    if (gate or {}).get("mode")=="once_low":
        from . import m6_virtual_io
        simulation=m6_virtual_io.evaluate(result,source.read_bytes())
        if simulation:
            result["virtual_io"]=simulation
            check(checks,"virtual_io","传感触发与单脉冲模拟" if pulse else
                  ("输入触发与舵机指令模拟" if presentation else "按键与舵机指令模拟"),
                  {"pass":True,"fail":False,"pending":None}[simulation["status"]],
                  virtual_run_note(simulation),involved)
    try:
        result["compile"] = _compile(source,stage/"main.mpy")
        state = True
        why = "mpy-cross 已生成字节码，未验证目标板固件版本、驱动模块与实际信号。"
    except (OSError,subprocess.TimeoutExpired,ValueError):
        state = None
        why = "未取得可信的 mpy-cross 编译结果。源程序已保存，请在目标环境编译。"
    except subprocess.CalledProcessError:
        state = False
        why = "mpy-cross 编译失败，须核对构建环境与生成程序。"
    if not state:
        result["compile"] = {"status":"fail" if state is False else "pending"}
    check(checks,"compile","MicroPython 程序编译",state,why,involved)
    check(checks,"bench","控制器实机核对",None,"未烧录、未接负载。核对目标支持的 GPIO、PWM 定时器和共地，"
          "先在断开动力的条件下测信号与复位停机行为，再限流空载试运行。", involved)
    return result
