"""Disconnect points for switching between USB download and external bench power."""
from __future__ import annotations

from collections import Counter
import re
from unicodedata import normalize

from .m6_types import check, ident, label, num, obj, seq


PROMPT = """
离线按键校准需逐路下载校准副本，最后恢复正式程序。必须在永久焊接前规划可拔处，在 systems.isolation 给数组，每处一项
{part:受电零件ID,method:"plug",line:采购行号,name:该行原名,pins:{pos:"实物正端标记",neg:"实物负端标记"},location:"开盖后在何处拔，如何辨认和复接"}。
板端外部电源 pos/neg 都须可断；每个执行器同时覆盖 pos、neg 和 outputs.port 对应的实际信号端（如 PWM），
如已有自定义 terminals 请照抄实际标记。电源脚、地和控制信号必须按实物用途填写，不能把 GPIO 当电源。标记不明填待核，数字脚号的用途另查该型号的引脚图。可分多项，不能重复。隔离在受电件一侧，不能只拔墙插或电源输入，不能靠拆焊。
line 为本版清单从 1 起的行号。plug 每处需 1 套成对可拔接头或一条可拔转接线；header 每个引脚需 1 根可拔插针线。
清单写出相应物料、用量和适用线径/额定电流，不能用控制板或舵机本体行替代。预留拔插和绝缘空间。
下载前断开全部电源和 USB，拔下板端外部供电及执行器所有接线，再单独接电脑。每次写入后拔电脑 USB，先测仅控制侧信号，确认并完全断电后才接执行器。
上电、下载、校准和复接工序由宿主按程序与端子生成，不在 connection、location、assumptions 中另写。分句记录线号、端子、出线方向、预留长度、锁紧方式和装配基准。
"""

_NEGATIVE={"-","v-","vin-","neg","gnd","ground","vss","0v","负极","电源负","电源负极","供电负","供电负极","地","地线"}
_POSITIVE={"+","v+","vin+","pos","vcc","vdd","vsys","vbus","vin","正极","电源正","电源正极","供电正","供电正极"}
_SIGNAL={"s","sig","signal","data","pulse","pwm","信号","信号线","控制信号","脉冲","信号端"}
_UNKNOWN={"待核","待核实","待定","未知","未定","待测","不详","unknown","tbd","?"}
_METHOD={"plug":"成对可拔接头或转接线","header":"可拔插针线"}


# Older designs may contain a second set of commissioning instructions in
# prose. Keep their original text in the design, but publish physical notes
# separately from the controller's mandatory, ordered power transitions.
_SEQUENCE=re.compile(r"^(?:步骤\s*[\d一二三四五六七八九十]+|第[一二三四五六七八九十\d]+步)\s*[｜|：:、.]?\s*")
_OPERATION=re.compile(
    r"下载(?!口|接口|孔|线)|写入|烧录|刷写|固件|程序|上电|通电|送电|加电|启动|点动|校准|"
    r"复接|重接|重新接|接回|插回|接上|接通|插上|插好|合闸|接入(?:执行器|负载|舵机|电机)|恢复供电|接电脑|电脑.{0,4}USB|上外电|"
    r"(?:接入?|打开|开启|连|插|恢复|再用|切换至|使用)(?:独立|外部|外接|限流|稳压|直流|\s|\d+V)*(?:外电|电源|供电|USB|市电)(?!正|负|线|端|支路)|"
    r"空载(?:短按|校|点|测|试)|带[翼载](?:测|试|运行)|长按|短按|按下|松开(?:按键|按钮)|回起点|"
    r"main\.(?:py|mpy)|BENCH_PIN|(?:connect|restore|apply|switch on|plug in).{0,25}(?:power|usb|servo)|"
    r"\d\s*(?:[μµu]s(?![a-z])|微秒)|脉宽|pulse\s*width|"
    r"\b(?:upload|reconnect|power on|energize|flash firmware)\b",re.I)
_PHYSICAL=re.compile(
    r"焊|扎带|绝缘|热缩|线长|余线|引线|剥线|压接|走线|针序|键位|极性|拔插|下载口|装|锁|"
    r"粘|贴|角度|偏离|基准|紧固|螺|护套|卡扣|夹紧|固定|支承|孔|间隙|传动|舵盘|卸|预留|"
    r"GPIO\d+|GP\d+|VSYS|GND|VCC|PWM|电容|正极|负极|[0-9]\s*(?:mm|cm|°|μs|µs|AWG)|"
    r"拔出|拔下|上拔|后取|扶住|插头|线端|固定半|活动半|信号标记|防反|正负|舵机原线|断开端|逐芯|"
    r"供电线|电源线|转接线|传感器|板端|按钮|接地|地线|(?:正|负)支路|卸力|分支|端子|"
    r"[a-z][a-z0-9_+.-]*\s*(?:接|连|到|至|→|焊)|(?:接|连|到|至|→)\s*[a-z]",re.I)


def reference_heading(circuit):
    if not circuit.get("isolation"):
        return ""
    return "**断电布线与安装参考**　传动件须等校准和正式程序空载检查通过后再安装。电气操作仅按下方校准工序执行。"


def reference_note(text):
    """Extract static routing and mounting notes from legacy mixed-purpose prose."""
    text=_SEQUENCE.sub("",text)
    if not _OPERATION.search(text):
        return text
    kept=[]
    for sentence in re.split(r"[。；;！？]|\.(?=\s|$)",text):
        if not sentence.strip():
            continue
        if _OPERATION.search(sentence):
            # Keep an independently meaningful mounting dimension even if the
            # preceding clause describes a transition, e.g. a horn datum.
            chunks=re.split(r"[，,](?!\d)",sentence)
            chunks=[re.sub(r"^复接按(?=[^，,]{0,12}(?:键位|针序|标记|防反))","按",c) for c in chunks]
            sentence="，".join(c for c in chunks if _PHYSICAL.search(c) and not _OPERATION.search(c))
        if sentence.strip():
            kept.append(sentence.strip())
    return "。".join(kept)+("。" if kept else "")


def _pin_key(value):
    """Canonicalize printed aliases, never infer a GPIO number from a header position."""
    key=re.sub(r"\s+","",normalize("NFKC",value).casefold()).replace("−","-")
    gpio=re.fullmatch(r"gp(?:io)?[_-]?([0-9]{1,3})",key)
    return f"gpio{int(gpio[1])}" if gpio else key


def _rail(key):
    if match:=re.fullmatch(r"\+?([0-9]{1,2}(?:\.[0-9]+)?)v",key):
        return float(match[1])
    if match:=re.fullmatch(r"\+?([0-9]{1,2})v([0-9]+)",key):
        return float(f"{match[1]}.{match[2]}")


def _check_pin(part,port,pin,component,occupied,supply,errors,issues):
    endpoint=f"{part}.{port}"
    key=_pin_key(pin)
    terminal=component["terminals"].get(port,port)
    if terminal!=port and _pin_key(terminal)!=key:
        errors.append(f"{endpoint} 标记与本版 terminals 不一致，按接线表重新核对")
        return False
    other=occupied.get((part,key))
    if other is not None and other!=port:
        errors.append(f"{endpoint} 标记 {pin} 已用作 {part}.{other} 控制信号，不能重复接线")
        return False
    rail=_rail(key)
    if key in _NEGATIVE or rail==0:
        role="neg"
    elif key in _POSITIVE or rail is not None:
        role="pos"
    elif key in _SIGNAL or re.fullmatch(r"(?:gpio|pwm|sig)[0-9]+",key):
        role="signal"
    else:
        issues.append(f"{endpoint} 的标记 {pin} 无法确定用途，按该款引脚图核对电源、地与信号")
        return False
    if role!=(port if port in ("pos","neg") else "signal"):
        errors.append(f"{endpoint} 的实物标记 {pin} 与极性或信号用途冲突")
        return False
    if role=="pos" and rail is not None:
        voltage=supply if supply is not None else component.get("v")
        if voltage is None:
            issues.append(f"{endpoint} 标记 {pin}，实际供电电压待核")
            return False
        if voltage!=rail:
            errors.append(f"{endpoint} 标记 {pin} 与本版 {voltage:g} V 供电冲突")
            return False
    return True


def known_location(where):
    return bool(where and where.strip() and where.strip().casefold() not in _UNKNOWN)


def terminal_name(circuit,endpoint,branch=None):
    """Public label for a logical endpoint. Keep IDs intact in the machine-readable netlist."""
    if "." not in endpoint:  # An intermediate routing node has no logical port.
        return endpoint
    part,port=endpoint.split(".")
    isolation=circuit.get("isolation",{})
    terminal=isolation.get("terminal_map",{}).get(endpoint)
    if terminal is None:
        if endpoint in isolation.get("required",[]):
            return endpoint+"（标记待核）"
        terminal=circuit.get("components",{}).get(part,{}).get("terminals",{}).get(port,port)
    name=f"{part}.{terminal}"
    if branch and part==branch["target"]:
        name+="（接头"+{"supply":"电源侧","device":"负载侧","unknown":"分支侧待定"}[branch["side"]]+"）"
    return name


def display_lengths(circuit,md):
    """Render wire lengths with the same marks as the power and signal tables."""
    return [{**row,**{k:md(terminal_name(circuit,row[k],row.get("branch"))) for k in ("from","to")}}
            for row in circuit.get("wire_lengths",[])]


def _requirements(control,signals,wires):
    """Physical sockets are at the receiving end, not at an upstream power source."""
    board=control["controller"]
    ports={board:["pos","neg"]}
    pairs={tuple(s) for s in signals}
    for output in control["outputs"]:
        part,port=output["part"],output["port"]
        if (f"{board}.GPIO{output['pin']}",f"{part}.{port}") not in pairs:
            raise ValueError("隔离点控制信号与本版输出端子不一致")
        ports.setdefault(part,["pos","neg"]).append(port)
    powered={w[side] for w in wires for side in ("from","to")}
    unwired=[f"{p}.{key}" for p in ports for key in ("pos","neg") if f"{p}.{key}" not in powered]
    return ports,unwired


def _amount(text,method):
    match=re.fullmatch(r"([0-9]{1,7})\s*(套|对|副|条|根|支|组|件|个|只|pcs?)?",str(text).strip(),re.I)
    if not match:
        return None
    # A bag or a kit of unspecified headers cannot establish the pin count.
    if method=="header" and match[2] not in ("根","条","支","个","只","件"):
        return None
    if method=="plug" and match[2] not in ("套","对","副","条","根","组"):
        return None
    return int(match[1])


def _binding(point,items,parts,errors,issues):
    line=point["line"]
    if line is None or not point["name"]:
        issues.append(f"{point['part']} 还需填写可拔件的清单行号和物料原名")
        return
    if line>len(items):
        errors.append(f"第 {line} 行不在本版清单，须补可拔件或修正行号")
        return
    item=items[line-1]
    # source_items may retain a previous order's reference in its line field.
    # Both the current workshop and purchase.csv number the current array.
    if item.get("name")!=point["name"]:
        errors.append(f"第 {line} 行可拔件名称或行号与本版清单不符")
        return
    if item.get("part") in parts:
        errors.append(f"第 {line} 行是电气器件本体，不能代替可断开的接头或引线")
        return
    point["quantity"]=str(item.get("quantity") or "待核量").strip()
    point["available"]=_amount(point["quantity"],point["method"])
    point["bound"]=True


def evaluate(spec,circuit,signals,items,checks):
    """Check endpoint coverage before compilation, including shared BOM line demand."""
    control=spec.get("control") or {}
    gate=control.get("enable") or {}
    rows=seq(spec.get("isolation",[]),32,"isolation 断开位置")
    if not (gate.get("dry_contact") is True and any(r["kind"]=="servo" for r in control.get("outputs",[]))):
        if rows:
            raise ValueError("isolation 需对应本版有常开按键的离线舵机校准")
        return None
    ports,unwired=_requirements(control,signals,circuit["wires"])
    required=[f"{part}.{key}" for part,keys in ports.items() for key in keys]
    points,errors,issues=[],[],[]
    parts=circuit["components"]
    # The button COM legitimately shares board ground. All other firmware
    # endpoints, including both input and output GPIOs, reserve signal pins.
    occupied={}
    for pair in signals:
        for endpoint in pair:
            part,port=endpoint.split(".")
            if part in ports and _pin_key(port)!="gnd":
                occupied[part,_pin_key(port)]=port
    supplies=[p.get("v") for p in parts.values() if p["role"]=="supply"]
    supply=supplies[0] if len(supplies)==1 else None
    terminal_map={}
    if unwired:
        errors.append("缺少实际电源端子接线 "+"、".join(unwired))
    covered,labels=set(),set()
    by_line=Counter()
    for raw in rows:
        obj(raw,"part method line name pins location","断开位置")
        part=ident(raw.get("part"))
        method=raw.get("method")
        if method not in ("plug","header"):
            raise ValueError("断开位置须用 plug 成对可拔接头或 header 可拔插针线")
        if part not in ports:
            errors.append(f"{part} 不是本版控制板或输出受电件，不能以电源侧替代板端隔离")
            continue
        pins=raw.get("pins")
        if not isinstance(pins,dict) or not 1<=len(pins)<=10:
            raise ValueError("断开位置 pins 应给出端子及实物标记")
        clean={}
        for key,text in pins.items():
            endpoint=f"{part}.{ident(key)}"
            pin=label(text,40)
            clean[key]=pin
            if key not in ports[part]:
                errors.append(endpoint+" 不在本版需断开的供电或执行器信号端子中")
                continue
            if endpoint in covered:
                errors.append(endpoint+" 重复分配断开位置")
            covered.add(endpoint)
            normalized=_pin_key(pin)
            if normalized in _UNKNOWN:
                issues.append(endpoint+" 的实物端子标记待核")
                continue
            if (part,normalized) in labels:
                errors.append(part+" 不同端子不能使用相同实物标记")
            labels.add((part,normalized))
            if _check_pin(part,key,pin,parts[part],occupied,supply,errors,issues):
                terminal_map[endpoint]=pin
        where=label(raw["location"],240) if "location" in raw else ""
        where=reference_note(where) if where else where
        if not known_location(where):
            issues.append(part+" 未说明装入后可操作的拔插位置")
        line=num(raw["line"],"断开位置清单行",1,10000,integer=True) if "line" in raw else None
        point={"part":part,"method":method,"pins":clean,"location":where,"line":line,
               "name":label(raw["name"]) if "name" in raw else "","bound":False,
               "needed":1 if method=="plug" else len(pins)}
        _binding(point,items,parts,errors,issues)
        if point["bound"]:
            by_line[line]+=point["needed"]
        points.append(point)
    for n,needed in by_line.items():
        assigned=[p for p in points if p["bound"] and p["line"]==n]
        if len({p["method"] for p in assigned})>1:
            errors.append(f"第 {n} 行不能同时按整套接头和单根插针线计数")
            continue
        count=assigned[0]["available"]
        if count is None:
            issues.append(f"第 {n} 行需核对可拔件数量，整套接头按套、单根插针线按根列用量")
        elif count<needed:
            errors.append(f"第 {n} 行可拔件合计需 {needed}，清单仅 {count}")
    missing=[p for p in required if p not in covered]
    if missing:
        issues.append("未给可拔位置 "+"、".join(missing)+"。先补清单和 systems.isolation，逐项注明端子和开盖后的断开位置")
    status="fail" if errors else "pending" if issues else "pass"
    result={"status":status,"physical_status":"pending","controller":control["controller"],
            "solder":spec.get("solder"),
            "terminal_map":{} if errors else terminal_map,
            "required":required,"missing":missing,"points":points,"errors":errors,"issues":issues}
    detail="。".join(errors+issues) or "已按本版端子和物料用量核对断开位置。仍需实测拔插、极性、载流和绝缘。"
    check(checks,"isolation","校准和恢复程序前的板端隔离",False if errors else None if issues else True,
          detail,ports)
    return result


def blocker(result):
    if result and result["status"]!="pass":
        return ("板端隔离尚未核清。暂停永久焊接、接电脑 USB 和通电，按断开位置表补齐板端电源和执行器可拔件。"
                +(result["errors"]+result["issues"])[0])


def guide(result,md):
    if not result:
        return []
    out=["","### 校准和恢复程序前的断开位置",""]
    if blocker(result):
        out.extend(["**先暂停永久焊接、连接电脑 USB 和通电。** 先补齐或修正以下断开位置，再继续后续步骤。",""])
        out.extend("- "+md(issue) for issue in result["errors"]+result["issues"])
    if result["points"] and not result["errors"]:
        out.extend(["","|隔离对象|端子与实物标记（设计声明）|对应物料|断电后的操作位置|","|---|---|---|---|"])
        for p in result["points"]:
            pins="、".join(f"{k} → {v}" for k,v in p["pins"].items())
            item=f"清单第 {p['line']} 行 {p['name']}" if p["bound"] else "清单待补"
            unit="套" if p["method"]=="plug" else "根"
            out.append(f"|{md(p['part'])} · {_METHOD[p['method']]}|{md(pins)}|"
                       f"{md(item)}，此处 {p['needed']} {unit}|{md(p['location'] or '待说明')}|")
    finish={False:"按免焊方案使用预制插接线和配套端子。裸板未焊排针或缺少配对端时，先更换为预装款。",True:"焊接只固定接头两侧各自的引线，不能焊死可拔处。",
            None:"先确认线束和端子的连接方式，须能反复拔插。"}[result.get("solder")]
    out.extend(["","1. 接线和改线前断开所有电源和 USB，确认无残压。禁止电脑 USB 与外部电源同时供电。永久固定前先断电试拔。确认正负极和信号标记、插拔空间、载流和绝缘。"+finish,
                "2. 下载校准副本和恢复正式程序前均须拔掉全部电源与 USB。确认无残压后，拔开板端外部供电正负线及所有执行器的电源、地和信号，隔离裸露端。只拔外部电源插头不能代替板端隔离。",
                "3. 确认无其他供电路径后单独接电脑 USB。每次下载后先拔掉电脑 USB。按下方校准工序先测控制侧信号，执行器此时仍须断开。",""])
    return out
