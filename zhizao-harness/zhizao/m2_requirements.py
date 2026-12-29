"""Project-scoped procurement constraints, independent of discovery and seller text.

Only a structured material need, a requirement scoped to that part or an
explicit interface can constrain a candidate. Installed geometry, catalog
examples, other BOM lines and assembly limits are useful context, not SKU facts.
"""
from __future__ import annotations

import math
import re
import unicodedata

from . import m2_dimension_scope as dimension_scope

# A bare number without its test conditions cannot settle a starting or
# locked-rotor limit. These labels must never fall through to 额定电流.
_LOAD_CURRENTS = {
    "stall_current":("堵转电流","锁转电流","stall_current","locked_rotor_current"),
    "starting_current":("启动电流","起动电流","starting_current","startup_current"),
    "inrush_current":("浪涌电流","冲击电流","inrush_current"),
    "no_load_current":("空载电流","no_load_current"),
    "standby_current":("待机电流","standby_current"),
}
_NAMES = {
    **dimension_scope.NAMES,
    **{key:names[0] for key,names in _LOAD_CURRENTS.items()},
    "length":"长度", "width":"宽度", "height":"高度", "thickness":"厚度",
    "diameter":"外径", "shaft_diameter":"轴径", "bore":"内径", "hole_diameter":"孔径",
    "pitch":"孔距", "pin_pitch":"针距", "voltage":"工作电压", "current":"额定电流",
    "power":"功率", "angle":"摆角", "servo_travel":"舵机可控总摆角",
    "logic_voltage":"逻辑电平", "peak_current":"峰值电流",
    "input_voltage":"输入电压", "output_voltage":"输出电压", "operating_current":"工作电流",
    "input_current":"输入电流", "output_current":"输出电流",
    "withstand_voltage":"耐压", "capacitance":"电容量", "panel_thickness":"适配面板厚度",
    "head_diameter":"头部直径", "head_height":"头部高度",
    "contact_count":"连接器极数", "contact_current":"每触点额定电流",
    "conductor_count":"导线芯数","port_count":"接线孔数","stranded_copper_area":"多股铜线截面积",
}
_ALIASES = {
    **dimension_scope.ALIASES,
    **_LOAD_CURRENTS,
    "shaft_diameter":("输出轴直径","轴直径","输出轴径","轴径","shaft_diameter","shaft_dia"),
    "bore":("内孔直径","内孔径","内径","内孔","bore_diameter","inner_diameter","bore"),
    "hole_diameter":("安装孔直径","安装孔径","孔径","开孔直径","hole_diameter","mounting_hole_diameter"),
    "pitch":("安装孔中心距","安装孔间距","安装孔距","孔中心距","孔间距","孔距","bore_pitch","hole_pitch","pitch","mounting_hole_pitch"),
    "pin_pitch":("插针间距","排针间距","针距","pin_pitch","header_pitch","connector_pin_pitch"),
    "diameter":("外径","外直径","直径","diameter","outer_diameter","od","φ","ø"),
    "length":("长度","板长","全长","总长","长","length","size_x"),
    "width":("宽度","板宽","宽","width","size_y"),
    "height":("高度","板高","高","height","size_z"),
    "thickness":("厚度","板厚","厚","thickness"),
    "panel_thickness":("适配面板厚度","安装面板厚度","面板厚度","面板厚","panel_thickness"),
    "head_diameter":("螺钉头部直径","螺钉头直径","头部直径","头径","头部外径","head_diameter"),
    "head_height":("螺钉头部高度","头高","头部高度","head_height"),
    "withstand_voltage":("额定耐压","电容耐压","耐压","withstand_voltage","voltage_rating"),
    "capacitance":("标称电容量","电容量","电容值","容量","capacitance"),
    "voltage":("工作电压","额定电压","供电电压","电源电压","电压","voltage","nominal_voltage",
               "rated_voltage","supply_voltage","operating_voltage","supply"),
    "input_voltage":("输入电压","输入额定电压","输入","input_voltage","vin"),
    "output_voltage":("输出电压","输出额定电压","输出","output_voltage","vout"),
    "logic_voltage":("信号电压","信号电平","逻辑电平","逻辑电压","控制电平","logic_voltage","logic",
                     "logic_level","gpio_voltage","pwm_signal_voltage","signal_voltage"),
    "current":("额定电流","电流","rated_current","current"),
    "peak_current":("峰值电流","最大瞬时电流","peak_current","peak"),
    "operating_current":("工作电流","运行电流","operating_current","working_current"),
    "input_current":("输入电流","input_current"),
    "output_current":("输出电流","output_current"),
    "power":("额定功率","功率","power","rated_power"),
    "angle":("摆动角度","摆角","角度","angle"),
    "contact_count":("连接器极数","极数","触点数","芯数","针数","contact_count","pole_count","pin_count"),
    "contact_current":("每触点额定电流","电源触点额定电流","单触点额定电流","每触点电流",
                       "每触点额定","电源触点额定","单触点额定",
                       "contact_current","rated_current_per_contact","current_rating_per_contact","current_per_contact"),
    "conductor_count":("导线芯数","导体数","conductor_count","number_of_conductors"),
    "port_count":("接线孔数","接线口数量","port_count","number_of_wire_ports"),
}
_FIELDS = {alias:key for key,aliases in _ALIASES.items() for alias in aliases}
_UNITS = {**{key:"V" for key in _NAMES if key.endswith("voltage")},
          **{key:"A" for key in _NAMES if key.endswith("current")},"power":"W","angle":"°","capacitance":"μF",
          "contact_count":"芯","conductor_count":"芯","port_count":"孔","stranded_copper_area":"mm²",
          "servo_travel":"°"}
# Only identify features with explicit positive language. "USB" on its own
# establishes neither programming support nor a usable actuator supply.
_CAPS = {
    **dimension_scope.CAPS,
    "solderless":("免焊连接",r"免焊|无需焊接|不用焊接|预焊好|已焊排针|solderless"),
    "usb_program":("USB 下载程序",r"USB\s*(?:可|支持|直接|程序|接口|数据线|在线|通过|进行|的|\s){0,5}(?:编程|下载|烧录|刷写)"),
    "programmable":("支持编程",r"可编程|支持编程|支持二次开发"),
    "button_input":("外接按键输入",r"(?:外接|外部)?(?:按钮|按键)(?:输入|接口|接入)|接(?:入)?(?:按钮|按键)"),
    "onboard_button":("板载可编程按键",r"板载(?:可编程|自定义)?(?:按钮|按键)"),
    "servo_signal":("舵机信号接口",r"舵机(?:信号|控制)?(?:插口|接口|口|输出|插针)|PWM\s*舵机控制"),
    "power_path":("负载供电通路和额定电流",r"供电通路|电源通路|USB.{0,12}(?:电源脚|供电路径|供电能力)"),
    "data":("支持数据传输",r"可传数据|(?:支持)?数据传输"),
    "position_control":("位置控制",r"位置控制|位置闭环"),
    "switch_contact":("常开自复位",r"常开(?:型)?(?:自复位|瞬时型?)"),
    "micropython":("支持MicroPython",r"(?:支持|可运行|兼容)\s*MicroPython"),
    "polarized_connector":("机械防反插",r"^(?:机械|带|支持)?防反插(?:结构|接头|连接器)?$"),
    "usb_output":("USB 供电输出接口",r"^USB\s*(?:电源|供电)?输出(?:接口|端口|口)$"),
    "self_tapping":("自攻螺纹",r"^自攻(?:牙|螺纹|螺钉|螺丝)$"),
    "pre_soldered_headers":("已焊排针",r"^(?:预焊|已焊)(?:好)?排针$"),
    "dry_contact":("无源触点",r"^(?:(?:无源干?|干)(?:接点|触点)|(?:dry|(?:potential|volt)[ -]?free)[ -]?contact)$"),
    "normally_open":("常开触点",r"^常开(?:型|触点)?$"),
    "prewired":("已接引线",r"^(?:免焊带线|已接引线|预接引线)$"),
    "usb_a_plug":("USB-A 公头",r"^USB[ -]?A\s*公头$"),
    "usb_c_plug":("USB-C 公头",r"^(?:USB[ -]?(?:Type[ -]?)?|Type[ -]?)C\s*公头$"),
    "usb_a_output":("USB-A 输出口",r"^USB[ -]?(?:Type[ -]?)?A\s*(?:母口|母座)?输出(?:口|接口|端口)?$"),
    "usb_c_output":("USB-C 输出口",r"^(?:USB[ -]?(?:Type[ -]?)?|Type[ -]?)C\s*(?:母口|母座)?输出(?:口|接口|端口)?$"),
    "stripped_leads":("预剥线端",r"^预剥线(?:端)?$"),
    "common_bus":("接线孔内部共通",r"^(?:接线孔|各孔)内部(?:共通|相通)$"),
    "female_connector":("母头",r"^母头$"),
    "male_servo_connector":("舵机公插",r"^舵机公(?:插|头)$"),
    "pwm_input":("PWM 控制输入",r"^PWM\s*(?:控制|信号)?输入$"),
    "overcurrent_protection":("过流保护",r"(?:带有?|具备|支持)过流保护"),
}
_FIELD_RX = "|".join(map(re.escape,sorted(_FIELDS,key=len,reverse=True)))
_VALUE = r"\d{1,6}(?:\.\d{1,6})?"
_UNIT = r"(?:厘米|毫米|毫安|伏特?|安培?|瓦特?|度|°|微法|纳法|μf|uf|nf|cm|mm|ma|vdc|v(?!\d)|a|w)(?![a-zA-Z])"
_SCALE = {"厘米":("mm",10), "cm":("mm",10), "毫米":("mm",1), "mm":("mm",1),
          "ma":("A",.001), "毫安":("A",.001), "安":("A",1),"安培":("A",1),"a":("A",1),
          "v":("V",1),"vdc":("V",1),"伏":("V",1),"伏特":("V",1),
          "w":("W",1),"瓦":("W",1),"瓦特":("W",1),"度":("°",1),"°":("°",1),
          "微法":("μF",1),"μf":("μF",1),"uf":("μF",1),"nf":("μF",.001),"纳法":("μF",.001)}
_UPPER = r"不超过|不能超过|不得超过|不大于|不高于|最多|最大|上限|至多|<=|≤|以内|以下|装入|装进|可用空间|预留空间|安装空间"
_LOWER = r"不小于|不少于|不低于|不得低于|不能低于|至少|最小|最少|下限|>=|≥|及以上|以上"
_LESS = r"<|小于|低于"
_MORE = r">|大于|高于"
_OP = rf"(?:{_UPPER}|{_LOWER}|{_LESS}|{_MORE})"
_JOIN = rf"(?:\s|:|=|为|要求|需|须|应|是|要|在|必须|改为|限制在|控制在|{_OP}){{0,8}}"
_BUDGET_CURRENT_KEYS = frozenset(_LOAD_CURRENTS) | {"peak_current","operating_current"}
_BUDGET_QUALIFIER = re.compile(
    r"("+"|".join(re.escape(label) for key in sorted(_BUDGET_CURRENT_KEYS) for label in _ALIASES[key])+
    r"|峰值)\s*(?:预算|估算|预计|预估|约|暂按)(?:为)?",re.I)
_NUM = re.compile(rf"(?<![\d.±])({_VALUE})\s*({_UNIT})?(?:\s*[-~～至到–—]\s*({_VALUE})\s*({_UNIT}))?", re.I)
_BOX = re.compile(rf"(?<![\d.])({_VALUE})\s*(mm|cm|毫米|厘米)?\s*[x×*]\s*({_VALUE})\s*(mm|cm|毫米|厘米)?\s*[x×*]\s*({_VALUE})\s*(mm|cm|毫米|厘米)(?![a-z])",re.I)
_BEFORE = re.compile(rf"({_FIELD_RX}){_JOIN}(?:φ|ø)?\s*$",re.I)
_AFTER = re.compile(rf"^\s*(?:的)?({_FIELD_RX})",re.I)
_SIGNAL_PRE = re.compile(
    rf"(?:GPIO\s*\d*|PWM|控制信号|信号线|逻辑|信号|控制端)(?:引脚|端口|输入|输出|信号|高电平|电平|电压|端)*{_JOIN}$",re.I)
_SIGNAL_POST = re.compile(
    r"^(?:的)?(?:PWM(?!控制器|控制板|电源)|GPIO|逻辑|信号(?:电平|电压|线)?|控制(?:信号|电平|兼容性|输入|端|$))",re.I)
_SENSITIVE = re.compile(r"https?://|[@<>]\w*@|\d{9}|收件人|收货|手机号|电话|密码|账号|账户|地址|验证码|身份证|凭证|密钥|口令|"
                        r"api[_ -]?key|cookie|password|secret|token|bearer|[\w.+-]+@[\w.-]+",re.I)
_APPROX = re.compile(r"假设|暂按|暂定|例如|参考|预计|建议|大约|约为|约\s*\d|左右|实测|量得|待核|可选|优先|最好|尽量|能否|能不能|是否")
_TRIAL = re.compile(r"试排|试算|占位|暂估|暂留|预留|简模|假设|暂按|暂定|待核|参考尺寸|初步包络")
_FLEXIBLE = re.compile(r"试排|暂留|暂估|暂按|暂定|占位|初步包络|重排|重新布局|预留.{0,28}可调整|"
                       r"(?:可|允许)(?:以)?调整(?:布局|空间|预留|包络|朝向|位置)")
_LOCKED = re.compile(r"图纸|实测|配合要求|配合尺寸|接口要求|硬性|硬限制|硬约束|硬上限|锁定|固定尺寸|外形固定|"
                     r"(?:不可|不能|不得)(?:调|改|重排)")
_LINEAR = re.compile(r"\d\s*(?:mm|cm|毫米|厘米|μm|微米)(?![a-z])",re.I)
_NEGATED = re.compile(r"不要求|无需(?:支持)?|不用(?:支持)?|无须|不需要|不必|不支持|不要|排除|不含|拒绝|避免|不能|无需有|非$")
_ASSEMBLY = re.compile(r"整机|整体|总装|机身|外壳|底座|整件|整套")
_AXIS = {"size_x":"length","size_y":"width","size_z":"height"}
_ENVELOPE_FIELDS = "|".join(re.escape(v) for k in _AXIS.values() for v in _ALIASES[k])
_ENVELOPE_TERM = re.compile(
    rf"(?:{_OP})?\s*(?:{_BOX.pattern}|(?:{_ENVELOPE_FIELDS}){_JOIN}{_VALUE}\s*"
    rf"(?:mm|cm|毫米|厘米)(?![a-z]))(?:\s*(?:以内|以下|以上))?",re.I)
_RELS = {"min":">=","max":"<=","eq":"=","≤":"<=","≥":">=","<=":"<=",">=":">=","=":"="}
_SIGN = {"<=":"≤",">=":"≥","=":"=","":"","<":"<",">":">"}
_BASIS = {"user":"用户要求","design":"设计要求","assumption":"设计假设","interface":"绑定接口","check":"尺寸检查","measurement":"用户实测","reference":"参考几何"}


def decision_scope(rule):
    """Decide what may change, separately from the check against the current design."""
    key, basis = rule["key"], rule.get("basis")
    electrical = (key.endswith(("_voltage", "_current")) or key in
                  {"voltage", "current", "power", "power_path", "polarized_connector",
                   "stranded_copper_area", "capacitance", "common_bus"})
    geometry = rule.get("unit") in ("mm", "°") or rule.get("source") == "布局假设"
    if basis in ("user", "check", "measurement", "interface") or rule.get("source") == "固定供电限制":
        origin = "fixed"
    elif basis in ("assumption", "reference"):
        origin = "assumption"
    elif basis == "design" and (rule.get("recheck_after_change") or rule.get("source") == "本版峰值电流上限" or
                               key in {"pre_soldered_headers", "prewired", "solderless", "stripped_leads"}
                               or (key, rule.get("source")) in {("micropython", "本版控制程序"),
                                       ("button_input", "外接开关"), ("servo_signal", "控制接口")}):
        origin = "adjustable"
    else:
        # A design drawing may itself carry an immutable mating limit. An
        # unlabeled design constraint never implies permission to change it.
        origin = "design" if basis == "design" else "fixed"
    return dict(origin=origin, safety=electrical, geometry=geometry)


def _mark_provisional_targets(requirements, component, interface, item, requests):
    """Keep a draft target mandatory for this build, but allow a checked redesign.

    Only a stated estimate in the generated circuit can grant this path. A
    bare design spec, user requirement, bound interface, or drawing cannot.
    """
    basis=_clean(component.get("basis"))
    if (not component or interface or item.get("specified") or item.get("self_supplied")
            or item.get("purchase_needed") is False or _LOCKED.search(_clean(item.get("detail")))
            or not re.search(r"试排|试算|暂估|暂按|暂定|假设|初步估算|暂取",basis)
            or _LOCKED.search(basis) or re.search(
                r"用户|指定|必须|铭牌|额定|实物|现有|已有|已购|厂家|厂商|数据手册|固定|保护阈值|保险丝",basis)):
        return
    targets={
        "output_current": ("电源设计",),
        "output_voltage": ("电路设计",),
        "voltage": ("电路设计","本版直连供电"),
        "terminal_voltage": ("本版控制板直连供电",),
        "logic_voltage": ("电路设计",),
        "servo_travel": ("本版直连输出轴的运动行程",),
    }
    fixed=[r for r in requirements if r["basis"] in ("user","measurement","interface","check")
           or r["source"]=="固定供电限制"]
    # A system-wide rating need not have been assigned to a particular part.
    # Do not infer permission to change it from a generated component note.
    requested=" ".join(_clean(text) for text in (requests or []))
    units={"A":r"m?a(?![a-z])|毫安|安培?", "V":r"m?v(?![a-z])|毫伏|伏特?", "°":r"°|度|deg"}
    for rule in requirements:
        if rule["basis"]!="design" or rule["source"] not in targets.get(rule["key"],()):
            continue
        if any(r["key"]==rule["key"] or r.get("unit")==rule["unit"] for r in fixed):
            continue
        if re.search(r"\d\s*(?:"+units[rule["unit"]]+")",requested,re.I):
            continue
        rule["recheck_after_change"]=True


def _clean(value):
    if not isinstance(value,str):
        return ""
    return " ".join(unicodedata.normalize("NFKC",value).split())


def material_key(value):
    """Keep polymer grades distinct: PLA, PLA+ and PLA-CF are not aliases."""
    token=_clean(value).upper()
    if re.fullmatch(r"(?:PLA|PETG|PET|ABS|ASA|TPU|TPE|PA(?:6|11|12|66)?|PC|PE|PP|POM|PMMA|PVC|HIPS|PVA|PEEK|PTFE|HDPE|LDPE)(?:\+|-(?:CF|GF))?",token):
        return "compatible_material:"+token
    return ""


_COLORS={"black":"黑色","white":"白色","red":"红色","orange":"橙色","橘色":"橙色","yellow":"黄色","green":"绿色",
         "blue":"蓝色","purple":"紫色","pink":"粉色","brown":"棕色","gray":"灰色","grey":"灰色",
         "transparent":"透明"}


def color_name(value):
    text=_clean(value).casefold()
    return text if text in _COLORS.values() else _COLORS.get(text,"")


def filament_field(label,value):
    """Exact properties of one selected filament, never spool or packaging material."""
    name=_clean(label).casefold()
    if name in ("线材材质","线材材料","打印材料","耗材材质","耗材类型","材质","材料","filament material","filament type"):
        return ("filament_material",_clean(value).upper()) if material_key(value) else ("filament_material",None)
    if name in ("线材颜色","耗材颜色","颜色","filament color","filament colour","color","colour"):
        return "filament_color",color_name(value) or None
    return None


def contact_count(text):
    """A single explicitly counted connector. Never infer contacts from GPIO or wire gauge."""
    text=_clean(text)
    count=r"([1-9]\d{0,2}|[一二两三四五六七八九十])"
    match=(re.fullmatch(r"(?:连接器)?(?:极数|芯数|针数|触点数)\s*:?\s*"+count,text) or
           re.fullmatch(r"(?:连接器|接头|插头|极数|芯数|针数|触点数)?\s*:?\s*"+count+
                        r"\s*(?:芯|针|极|pins?)(?:\s*(?:机械|带|支持)?防反插)?(?:连接器|接头|插头)?",text,re.I))
    if not match:
        return None
    token=match[1]
    return int(token) if token.isascii() else "一二三四五六七八九十".index(token.replace("两","二"))+1


def normalize_name(name):
    """Return a stable feature key for an unambiguous label, never a number."""
    name=_clean(name).casefold().replace(" ","_")
    name=re.sub(r"[\[(](?:mm|ma|v|a|w|μf|uf|nf|毫米|°)[\])]$|_(?:mm|ma|v|a|w|μf|uf|nf)$","",name).rstrip("_")
    if name in _NAMES or name in _CAPS:
        return name
    if name in _FIELDS:
        return _FIELDS[name]
    for key,(label,pattern) in _CAPS.items():
        if label.replace(" ","")==name.replace("_","") or re.fullmatch(pattern,name.replace("_",""),re.I):
            return key
    return ""


def _op(prefix, suffix):
    text=prefix+suffix
    if re.search(_UPPER,text):
        return "<="
    if re.search(_LOWER,text):
        return ">="
    if re.search(_LESS,text):
        return "<"
    if re.search(_MORE,text):
        return ">"
    return "="


def _dimensions(text):
    """Parse labelled dimensions, common units, intervals and L×W×H boxes."""
    if thread:=dimension_scope.thread_spec(text):
        for key,n in thread:
            yield key,"=",n
        return
    if lead:=dimension_scope.lead_metres(text):
        yield "lead_length",_op(*lead[:2]),lead[2]
        return
    if footprint:=dimension_scope.foot_spec(text):
        for key,n in footprint:
            yield key,"=",n
        return
    for box in _BOX.finditer(text):
        pre=text[:box.start()].strip()
        post=text[box.end():].strip()
        if re.search(r"孔距|中心距|螺纹|内径|外径|轴径|间隙|公差",pre):
            continue
        op=_op(pre,post[:2])
        axes=dimension_scope.local_box_keys(pre) or ("length","width","height")
        for key,pos in zip(axes,(1,3,5)):
            unit=box[pos+1] or box[6]
            yield key,op,float(box[pos])*_SCALE[unit.lower()][1]
    text=_BOX.sub(" ",text)
    for match in _NUM.finditer(text):
        magnitude,unit,stop,last=match.groups()
        if not (unit or last):
            continue
        pre=text[:match.start()].strip()
        post=text[match.end():].strip()
        if re.search(r"[\d.+±*/×~-]$|[A-Za-z]_\d*$",pre) or post.startswith(("±","×","*")):
            continue
        label=_BEFORE.search(pre)
        symbol,scale=_SCALE[(unit or last).lower()]
        after=_AFTER.match(post)
        if not label and after and (_UNITS.get(normalize_name(after[1]),"mm")==symbol or
                                   symbol=="A" and after[1] in ("输入","输出")):
            label=after
        key=normalize_name(label[1]) if label else {"V":"voltage","A":"current","W":"power","°":"angle",
                                                    "μF":"capacitance"}.get(symbol)
        if (symbol=="V" and (_SIGNAL_PRE.search(pre) or
                (_SIGNAL_POST.match(post) and not re.search(r"(?:供电|电源|工作电压|额定电压|VSYS|VIN)(?:为|是|可接|接入|=|:|\s)*$",pre,re.I)))):
            key="logic_voltage"
        if symbol=="V" and re.match(r"^(?:直流|交流)(?:稳压)?输出",post):
            key="output_voltage"
        if symbol=="mm" and re.match(r"^厚(?:的)?面板",post):
            key="panel_thickness"
        if label and label[1] in ("输入","输出") and symbol=="A":
            key="input_current" if label[1]=="输入" else "output_current"
        if symbol=="A" and re.search(rf"峰值{_JOIN}$",pre):
            key="peak_current"
        if not key or _UNITS.get(key,"mm")!=symbol:
            continue
        value=float(magnitude)*scale
        if stop:
            if _SCALE[last.lower()][0]==symbol and value<=float(stop)*_SCALE[last.lower()][1]:
                yield key,">=",value
                yield key,"<=",float(stop)*_SCALE[last.lower()][1]
            continue
        bound=re.search(rf"(?:{_OP})?(?:{_FIELD_RX})?{_JOIN}$",pre,re.I)
        yield key,_op(bound[0] if bound else "",post[:2]),value


def dimension_keys(text):
    """Equivalent units and bound notation should only appear once in a public query."""
    text=_clean(text)
    keys={(key,op,round(value,7)) for key,op,value in _dimensions(text)}
    for term in text.split():
        keys.update((rule[0],rule[1],round(rule[2],7)) for rule in _connection_specs(term) if len(rule)==3)
    return keys


def _connection_specs(text):
    """Decompose only complete interface specifications. A pin, a loose
    conductor and a clamping port are different quantities."""
    if match:=re.fullmatch(rf"(?:预焊|已焊)\s*({_VALUE})\s*mm\s*排针",text,re.I):
        return [("pin_pitch","=",float(match[1])),("pre_soldered_headers",),("solderless",)]
    if match:=re.fullmatch(rf"({_VALUE})\s*mm\s*(单孔母头转(?:预)?剥线|[一二两三四五六七八九十\d]+针舵机公插)",text,re.I):
        pitch=("pin_pitch","=",float(match[1]))
        if match[2].startswith("单孔"):
            return [pitch,("contact_count","=",1),("female_connector",),("stripped_leads",)]
        if count:=contact_count(match[2].removesuffix("舵机公插")):
            return [pitch,("contact_count","=",count),("male_servo_connector",)]
    if match:=re.fullmatch(r"(单|双|[一二两三四五六七八九十\d]+)(芯预剥线|孔(?:内部)?共通|线PWM位置控制)",text,re.I):
        count=contact_count({"单":"一","双":"二"}.get(match[1],match[1])+"芯")
        if count and match[2].startswith("孔"):
            return [("port_count","=",count),("common_bus",)]
        if count and match[2].startswith("芯"):
            return [("conductor_count","=",count),("stripped_leads",)]
        if count:
            return [("conductor_count","=",count),("pwm_input",),("position_control",)]
    if match:=re.fullmatch(rf"适配\s*({_VALUE})\s*(?:至|到|[-–~])\s*({_VALUE})\s*(?:平方毫米|mm2)\s*多股铜线",text,re.I):
        if 0<float(match[1])<float(match[2]):
            return [("stranded_copper_area",">=",float(match[1])),("stranded_copper_area","<=",float(match[2]))]
    if text.startswith("常开") and re.fullmatch(_CAPS["dry_contact"][1],text[2:]):
        return [("normally_open",),("dry_contact",)]
    return []


def layout_spec(spec,item,layout):
    """Resolve copied slot bounds identically for discovery, SKU choice and replay.

    Only a tentative allocation for this part can explain a matching envelope.
    Other axes, minimum ratings, interfaces and independently sourced limits
    remain separate constraints. Never edit an existing bill in place.
    """
    value=_clean(spec.get("value"))
    if (not layout or spec["basis"]!="design" or not _LINEAR.search(value) or _LOCKED.search(value)
            or re.search(r"±|\d\s*(?:mm|cm|毫米|厘米)?\s*[-~至到–—]\s*\d",value,re.I)):
        return spec
    if _TRIAL.search(value):
        return {**spec,"basis":"assumption"}
    part=item.get("part")
    zone=next((s for s in layout.get("slots",[]) if part and s.get("part")==part),None)
    if not zone:
        return spec
    note=_clean(item.get("detail"))+" "+_clean(zone.get("access"))
    if not _FLEXIBLE.search(note):
        return spec
    axes={k for k,_,_ in _dimensions(value)}
    for clause in re.split("[;；。,，]",note):
        if _LOCKED.search(clause):
            locked={k for k,_,_ in _dimensions(clause)}
            if not locked or axes & locked:
                return spec
    limits=dict(zip(_AXIS.values(),zone["size"]))

    def copied(text):
        dims=list(_dimensions(text))
        return bool(dims) and all(k in limits and op in ("<=","=") and math.isclose(mm,limits[k])
                                  for k,op,mm in dims)

    # Combined entries can contain an independent electrical or mating
    # requirement. Keep it when the envelope was supplied in the same field.
    retained=_ENVELOPE_TERM.sub(lambda m:" " if copied(m[0]) else m[0],value)
    if retained==value:
        return spec
    retained=" ".join(retained.split())
    if not retained or re.fullmatch(r"(?:整板|板卡|外形|包络|外包|尺寸|含插头|含线|含接头|含接插件|本体|最大|优先|:\s*)+",retained):
        return {**spec,"basis":"assumption"}
    # An unknown qualifier (e.g. the shaft in '输出轴长度') can change the
    # feature being dimensioned. Do not infer a package boundary from it.
    if dimension_keys(retained) or any(re.search(rx,retained,re.I) for _,rx in _CAPS.values()):
        return {**spec,"value":retained}
    return spec


def provisional_size(spec):
    return spec["basis"]=="assumption" and bool(_LINEAR.search(_clean(spec.get("value"))))


def provisional_current(spec):
    """An estimated load does not narrow discovery. Ratings remain separate."""
    if spec.get("basis")!="assumption":
        return False
    return any(key in _BUDGET_CURRENT_KEYS for key,_,_ in _dimensions(budget_text(spec.get("value"))))


def budget_text(value):
    """Normalize numeric qualifiers only on rows already classified as estimates."""
    return _BUDGET_QUALIFIER.sub(r"\1",_clean(value))


def actuator_rail(systems,comp,ctx):
    """A load's permissible voltage interval is not the selected supply voltage."""
    volt=comp.get("v")
    components=systems.get("components",[])
    if not isinstance(components,list) or not all(isinstance(c,dict) for c in components):
        return
    sources=[c for c in components if c.get("role")=="supply"]
    if sources:
        if len(sources)!=1:
            return
        src,dst=sources[0].get("part"),comp.get("part")
        if not all(isinstance(pid,str) and pid for pid in (src,dst)) or src==dst:
            return
        wires=systems.get("wires")
        if not isinstance(wires,list):
            return
        for pin in (".pos",".neg"):
            if not any(w in ([src+pin,dst+pin],[dst+pin,src+pin]) for w in wires):
                return
            other=".neg" if pin==".pos" else ".pos"
            if any(w in ([src+pin,dst+other],[dst+other,src+pin]) for w in wires):
                return
        if volt is not None and volt!=sources[0].get("v"):
            return
        volt=sources[0].get("v")
    low,high=comp.get("min_v",0),comp.get("max_v",24)
    if not all(type(v) in (float,int) for v in (volt,low,high)) or not 0<volt<=24 or not low<=volt<=high:
        return
    if any(r.get("value")!=volt for r in ctx.get("requirements",[]) if r.get("hard")
           and r.get("key")=="voltage" and r.get("op")=="="):
        return
    return volt


def current_budget(ctx):
    """Only the unique electrical load in this installation may supply an estimate."""
    info=ctx.get("installation") or {}
    part=ctx.get("part")
    if not part or (info.get("slot") or {}).get("part")!=part:
        return
    systems=(info.get("design") or {}).get("systems") or {}
    components=systems.get("components",[])
    matching=[c for c in components if c.get("part")==part]
    if len(matching)!=1 or matching[0].get("role") not in (None,"controller","driver","actuator","sensor","load"):
        return
    voltage,continuous,peak=(matching[0].get(k) for k in ("v","a","peak_a"))
    if matching[0].get("role")=="actuator":
        voltage=actuator_rail(systems,matching[0],ctx)
    if not all(type(v) in (int,float) and 0<v<1e5 for v in (voltage,peak)):
        return
    if type(continuous) not in (int,float) or not 0<continuous<=peak:
        continuous=None
    return voltage,continuous,peak


def assembly_only(text,item):
    value=_clean(text)
    return bool(_ASSEMBLY.search(value) and not any(
        re.search(pattern,value,re.I) for pattern in _targets(item,[item])))


_MANY = re.compile(r"多(?:种|款|型号|尺寸|规格|选)|可选|选配|任选|定制|可调|伸缩|可变|可换|调节|范围|系列|"
                   r"不同(?:规格|型号)|两款|多合一|套装|组合|和|或|[~±/／]|"
                   r"\d\s*(?:mm|cm|厘米|毫米)?\s*[-–—×x*、至到]\s*\d",re.I)
_UNCERTAIN = re.compile(r"适用|适合|兼容|配套|适配|可配|可接|另购|赠送|参考|推荐|标称约|包装|净空|空间|"
                        r"边距|间隙|公差|约|左右|不含|大概|未标|[<>≤≥]|(?:尺寸|宽|长|高|径|厚|距)可达")
_NEGATIVE = {
    "solderless":r"(?<![免无不勿非])(?:需要?|必须)(?:自行|手工|自己)?焊接|排针未焊|未焊接排针|不支持免焊",
    "usb_program":r"不支持\s*USB\s*(?:程序)?(?:烧录|编程|下载)|不可编程",
    "programmable":r"不可编程|不支持编程",
    "button_input":r"不支持外接(?:按键|按钮)|无外接(?:按键|按钮)输入",
    "servo_signal":r"不支持舵机(?:信号|控制)|无舵机信号输出",
    "data":r"仅充电|只能充电|不支持数据传输|不能传数据",
    "position_control":r"不支持位置控制|无位置控制|^(?:360[°度]?\s*)?连续旋转(?:型|款)?(?:舵机)?$",
    "self_tapping":r"非自攻(?:牙|螺纹)?|不是自攻|^(?!.*(?:自攻|排除|不要|非机|不是机)).*(?:机牙|机用螺纹|机螺钉|machine screw)",
    "polarized_connector":r"无防反插|不防反插|不支持防反插|无键位",
}


def conflict(label,requirements):
    """Negative-only title screening. An empty reply never verifies a candidate."""
    text=_clean(label)
    if not text or len(text)>180 or _SENSITIVE.search(text) or _MANY.search(text) or _UNCERTAIN.search(text):
        return ""
    hard=[r for r in requirements if r.get("hard") is True and r.get("kind")!="context"
          and r.get("basis") not in ("assumption","measurement","interface","reference")]
    for row in hard:
        key=row["key"]
        if key=="contact_count" and (count:=contact_count(text)) and count!=row["value"]:
            return f"所示连接器为 {count} 芯，与{row['label']}不符。"
        if row["kind"]!="capability" or key not in _NEGATIVE:
            continue
        negative=re.search(_NEGATIVE[key],text,re.I)
        if negative:
            rest=text[:negative.start()]+text[negative.end():]
            if not re.search(_CAPS[key][1],rest,re.I):
                return f"标题标注「{negative[0]}」，与{row['label']}不符。"
    # Unlabelled sizes, ranges and multi-axis product codes are not safe to
    # attribute to a corresponding installed feature. Never compare a voltage
    # printed on a title with a circuit rating.
    if len(re.findall(r"\d\s*(?:mm|cm|毫米|厘米)(?![a-z])",text,re.I))!=1 or re.search(_OP,text):
        return ""
    numbers=[(key,n) for key,op,n in _dimensions(text) if op=="=" and _UNITS.get(key,"mm")=="mm"]
    if len(numbers)!=1:
        return ""
    key,n=numbers[0]
    if (key in _AXIS.values() and re.search(r"板[长宽高](?:度)?\s*[:=]?\s*\d",text)
            and {r["key"] for r in hard}.issuperset(_AXIS.values())):
        # A board-only title cannot veto a requirement for the whole module.
        return ""
    for row in hard:
        if (row["key"]!=key or row.get("unit")!="mm" or row["kind"] not in ("limit","exact")
                or type(row.get("value")) not in (int,float)):
            continue
        value=row["value"]
        same=math.isclose(n,value,rel_tol=1e-9,abs_tol=1e-9)
        if {"=":not same, "<":n>value or same, ">":n<value or same,
            "<=":n>value and not same, ">=":n<value and not same}.get(row["op"],False):
            return f"标题标注{_NAMES[key]} {n:g} mm，与{row['label']}不符。"
    return ""


def _rule_key(metric,source,op,value,rotated):
    """A part may be installed sideways. Prefer its explicitly named dimension."""
    if metric in _AXIS:
        names={k for k,rel,n in _dimensions(_clean(source)) if k in ("length","width","height","thickness")
               and rel==op and n==value}
        if len(names)==1:
            return names.pop()
        if rotated:
            # A world-axis bound cannot be applied to a supplier's local
            # L/W/H without a known transform and datum.
            return f"spec:安装后 {metric[-1].upper()} 向尺寸{_SIGN[op]}{value:g} mm"
    return normalize_name(metric)


def _targets(item,items):
    """A shortened category must pick one line. Never substring-match a part ID."""
    name=_clean(item.get("name"))
    names=[name] if name and not _SENSITIVE.search(name) else []
    for suffix in ("开发板","控制板","按钮","按键","舵机","电机","马达","螺钉","轴承","联轴器","转接板","模块","适配器","电源","传感器"):
        if (name.endswith(suffix) or suffix=="控制板" and name.endswith("控制开发板")) and not any(
                suffix in _clean(row.get("name")) and row.get("name")!=name for row in items):
            names.append(suffix)
    ids=[item.get("part")] if item.get("part") else []
    return [r"(?<![A-Za-z0-9_])"+re.escape(part)+r"(?![A-Za-z0-9_])" for part in ids]+[
            re.escape(n) for n in sorted(set(names),key=len,reverse=True)]


_NOT_RATING=re.compile(r"(?:不得|禁止|严禁|不将|勿将|切勿|不要|不能|避免|不允许|勿|不)(?:把|将)?[^，,。；;]{0,12}(?:接|通电|短路)|"
                       r"(?:负载|用电|耗电|峰值|总电流|电流|功耗).{0,6}(?:估算|试算|预计|估计)|"
                       r"(?:估算|试算|预计|估计).{0,8}(?:负载|用电|耗电|峰值|总电流|功耗)")
_MATING_PART=re.compile(r"(?:沉孔|底孔|导孔|预钻孔|螺柱孔|进线槽|走线槽|过线槽|线槽|让位槽|沉头孔|"
                        r"连接总厚|夹层总厚|叠层厚度|螺柱高度|刀具直径|批头直径|工具直径)")
# These dimensions belong to a test coupon or the mating panel. Remove only
# that feature, leaving a real outside diameter in the same sentence intact.
_TRIAL_BORE=re.compile(
    rf"(?:试配孔|试装孔|试孔|试打孔|试样孔|试验孔|测试孔|(?:面板|盖板|上盖|外壳)(?:的)?(?:试)?开孔)"
    rf"(?:的)?(?:直径|孔径|径|尺寸)?{_JOIN}(?:[φø]|\s)*{_VALUE}\s*(?:mm|毫米|cm|厘米)",re.I)
_BRANCH_VOLTAGE=re.compile(
    rf"(?:用于|用在|接在|接入|连接)\s*{_VALUE}\s*V\s*(?:(?:和|与|及|/)(?:地线|GND))?"
    r"(?:电源)?(?:支路|分支|母线|供电线|供电线路|回路)",re.I)


def wiring_note(clause):
    return bool(_NOT_RATING.search(clause))


def _fasteners(item,items,systems):
    """Bind hardware by the actual ordered BOM row and exact name, never a stale line hint."""
    line=next((n for n,row in enumerate(items,1) if row is item),None)
    if line is None:
        # A public projection may have dropped an adjustable search term.
        matching=[n for n,row in enumerate(items,1) if all(row.get(k)==item.get(k)
                  for k in ("name","part","quantity","detail","line"))]
        if len(matching)!=1:
            return []
        line=matching[0]
    return [row for row in systems.get("fasteners",[]) if isinstance(row,dict) and
            row.get("kind") in ("self_tap","threaded","bolt_nut") and type(row.get("line")) is int
            and row["line"]==line and row.get("name")==item.get("name")]


def _related(item,items,design):
    """Keep only related identities and public specifications, not arbitrary notes."""
    from .m2_processing import stock_specs
    part=item.get("part")
    links=set()
    for rule in [*design.get("mates",[]),*design.get("rules",[])]:
        if part and part in (rule.get("a"),rule.get("b")):
            links.update((rule.get("a"),rule.get("b")))
    systems=design.get("systems") or {}
    for wire in systems.get("wires",[]):
        if part and isinstance(wire,list):
            ends={end.split(".")[0] for end in wire if isinstance(end,str)}
            if part in ends:
                links.update(ends)
    control=systems.get("control") or {}
    if part and part==control.get("controller"):
        links.add((control.get("enable") or {}).get("part"))
        links.update(o.get("part") for o in control.get("outputs",[]))
    links.discard(None)
    links.discard("")
    phrases=["按键|按钮|开关","舵机","电机|马达","电源|供电","USB","传感器","插头|连接线|跳线","轴承","螺钉|螺丝","齿轮"]
    note=" ".join([_clean(item.get("name")),_clean(item.get("detail"))])
    result=[]
    for row in items:
        name=_clean(row.get("name"))
        other=_clean(row.get("part"))
        if (not name or name==item.get("name") and part==other or other and other==part or len(name)>44 or
                _SENSITIVE.search(name+other) or other and not re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,47}",other)):
            continue
        if other not in links and name not in note and not any(
                re.search(pattern,note,re.I) and re.search(pattern,name,re.I) for pattern in phrases):
            continue
        specs=[_clean(resolved.get("value")) for s in stock_specs(row) if isinstance(s,dict)
               and s.get("basis") in ("design","user")
               and (resolved:=layout_spec(s,row,design.get("layout")))["basis"]!="assumption"]
        public=[x for x in specs if x and len(x)<=32 and not _SENSITIVE.search(x)]
        result.append({"part":other,"name":name,"detail":"、".join(public[:3])})
    return result[:8]


def _edited_hardware(item,previous,parsed,stock_limits):
    """Allow an explicit point or validated stock interval for this search only."""
    from .m6_fasteners import _bom_dimensions
    def fields(specs):
        values={}
        for n in _bom_dimensions({"specs":specs},{})[2]:
            if n["basis"] in ("design","user"):
                values.setdefault(n["field"].removesuffix("_mm"),set()).add(n["mm"])
        return values
    old=fields(previous)
    revised=fields(item.get("specs",[]))
    replaced={key for key,values in revised.items() if len(values)==1 and values!=old.get(key)
              and key not in stock_limits and parsed.get((key,"=",next(iter(values))),{}).get("hard")}
    if stock_limits:
        from . import m6_stock_limits
        prior=m6_stock_limits.parse({"specs":previous})
        for key,limit in stock_limits.items():
            # Reject a mixed exact size and interval, and keep the CAD nominal
            # when only quantity or spelling changed. Reattach user constraints below.
            bounds=(limit["min_mm"],limit["max_mm"])
            before=prior.get(key.removeprefix("head_"))
            if key in revised or before and bounds==(before["min_mm"],before["max_mm"]):
                continue
            expected={("<=",bounds[1])}
            if bounds[0] is not None:
                expected.add((">=",bounds[0]))
            actual={(op,value) for (field,op,value),rule in parsed.items() if field==key and rule["hard"]}
            if actual==expected:
                replaced.add(key)
    return replaced


def build(item, *, items=(), design=None, checks=(), requests=(), interfaces=None, readback=None,
          hardware_edit=None):
    """Derive local constraints without reading seller results or returning prompt text."""
    design=design or {}
    part=item.get("part") or ""
    items=[row for row in items if isinstance(row,dict)]
    installed=next((p for p in design.get("parts",[]) if part and p.get("id")==part),None)
    layout=design.get("layout") or {}
    reserved=any(part and zone.get("part")==part for zone in layout.get("slots",[]))
    rotated=bool(installed and any(installed.get("rotation") or []))
    related=_related(item,items,design)
    from . import m2_usb
    usb_link=m2_usb.link(item,items,design)
    envelope=[]
    rows={}
    targets=_targets(item,items)
    scope=re.compile("|".join(targets),re.I) if targets else None
    systems=design.get("systems") or {}
    hardware=_fasteners(item,items,systems)
    from .m2_processing import head_diameter, finish_keys, finish_specs, stock_specs, stock_text, is_finish
    finish=head_diameter(item)
    processed=finish_keys(item)
    stock_limits={}
    if hardware or re.search(r"螺钉|螺丝|螺栓",item.get("name") or ""):
        from . import m6_stock_limits
        parsed=m6_stock_limits.parse(item)
        stock_limits={"head_"+field:parsed[field] for field in ("diameter","height") if parsed[field]}
    component=next((entry for entry in systems.get("components",[]) if part and entry.get("part")==part),{})
    role=component.get("role")
    from . import m2_control_fit
    supply=m2_control_fit.controller_supply(systems,component)
    filament=re.fullmatch(r"([A-Za-z0-9+-]+)\s*(?:3D\s*)?(?:打印耗材|打印线材|线材)",_clean(item.get("name")),re.I)

    def add(key,basis,op="",value=None,*,source=None):
        hard=basis in ("user","design","check")
        if key in _CAPS:
            name=_CAPS[key][0]
            kind,unit="capability",""
            value=name
        elif key.startswith("compatible_material:"):
            name=value="适用材料 "+key.split(":",1)[1]
            kind,unit,op="capability","",""
        elif key in ("filament_material","filament_color"):
            name=("线材材质" if key=="filament_material" else "线材颜色")+" "+value
            kind,unit,op="property","",""
        elif key=="usb_download_port":
            name="主控板下载口 "+value
            kind,unit,op="usb_connector","",""
        elif key=="terminal_voltage" and supply:
            pin=supply["terminal"]
            name=pin.upper()+" 输入需支持" if pin else "外部供电输入（端子待核）需支持"
            kind,unit="exact","V"
        elif key.startswith("spec:"):
            name=value=key[5:]
            kind,unit,op="capability","",""
        elif key in _NAMES and op in _SIGN:
            if type(value) not in (float,int) or not math.isfinite(value) or not 0<value<=1e6:
                return
            value=round(float(value),7)
            name=_NAMES[key]
            unit=_UNITS.get(key,"mm")
            kind="exact" if op=="=" else "limit"
            if key in _LOAD_CURRENTS:
                # The evidence schema currently carries no operating voltage
                # on current readings. Keep the limit visible and unresolved.
                kind="conditional_current"
        else:
            return
        if basis in ("measurement","interface","reference"):
            kind="context"
        label=name if not op else f"{name}{_SIGN[op]}{value:g} {unit}"
        if key=="terminal_voltage":
            label=f"{name} {value:g} V"
        ident=key,op,value
        prior=rows.get(ident)
        if prior and (not hard or prior["hard"] and basis!="user"):
            return
        rows[ident]=dict(key=key,label=label,name=name,kind=kind,source=source or _BASIS[basis],
                         basis=basis,hard=hard,op=op,value=value,unit=unit)
        if key=="terminal_voltage":
            rows[ident]["terminal"]=supply["terminal"]

    # A typed filament grade is independent of the colour vocabulary. A
    # matching print plan is design evidence, never evidence of the SKU.
    grade=filament[1].upper() if filament and material_key(filament[1]) else ""
    if grade:
        planned=any(isinstance(p,dict) and _clean(p.get("material")).upper()==grade
                    for p in systems.get("prints",[]))
        tentative=any(s.get("basis")=="assumption" and _clean(s.get("value")).upper()==grade
                      for s in item.get("specs",[]) if isinstance(s,dict))
        if planned or not tentative:
            add("filament_material","design",value=grade,source="本版打印设定与清单材质" if planned else "所列线材材质")

    def parse(clause,basis,*,spec=False,trial=False):
        if _SENSITIVE.search(clause) or re.search(r"不要求|不限制|不限|不必|排除|不需要|不要|无须",clause):
            return False
        if _NOT_RATING.search(clause):
            return False
        if re.search(r"实测|测得|量得",clause):
            basis="measurement"
        elif _APPROX.search(clause):
            basis="assumption"
        known=False
        # A reference to a connected load's rating does not set the controller's rating.
        own=clause if spec else re.sub(
            rf"{_VALUE}\s*{_UNIT}\s*(?=舵机|电机|马达|控制器|按钮|传感器|开关|电源线|发光二极管|风扇)",
            "",clause,flags=re.I)
        if not spec and basis!="user":
            own=_TRIAL_BORE.sub(" ",own)
            if re.search(r"电线|导线|线材|线束|线缆|线芯|接线端子",item.get("name","")):
                own=_BRANCH_VOLTAGE.sub(" ",own)
            # The PCB laminate is not the installed height of a populated
            # module. Keep the actual board gauge in the displayed notes.
            if re.search(r"控制板|开发板|主控板|驱动板|扩展板|模块",item.get("name","")):
                own=re.sub(rf"(?:PCB|基板|电路板|板)厚(?:度)?{_JOIN}{_VALUE}\s*(?:mm|毫米|cm|厘米)"," ",own,flags=re.I)
        if spec and hardware:
            # The fastener declaration calls the same shank size 杆径 or 直径.
            own=re.sub(r"^(?:毛坯|原坯|加工前)?杆径(?=\s*[=:：]?\s*\d)","直径",own)
        dimensions=list(_dimensions(budget_text(own) if basis=="assumption" else own))
        if spec:
            if usb_link and usb_link["role"]=="board" and (port:=m2_usb.declared_port(own)):
                add("usb_download_port",basis,value=port)
                return False
            for requirement in _connection_specs(own):
                known=True
                add(requirement[0],basis,*requirement[1:])
            if grade and (color:=color_name(own)):
                known=True
                add("filament_color",basis,value=color)
            if grade and material_key(own):
                known=True
                add("filament_material",basis,value=own.upper())
        if count:=contact_count(own):
            known=True
            add("contact_count",basis,"=",count)
            if "防反插" in own:
                add("polarized_connector",basis)
        if role=="supply" and re.fullmatch(r"(?:支持)?USB\s*供电",own,re.I):
            known=True
            add("usb_output",basis)
        material=re.fullmatch(r"(?:适用于?|兼容|可粘接|可粘合|适用材料)\s*[:：]?\s*(\S+)",own)
        if material and (key:=material_key(material[1])):
            known=True
            add(key,basis)
        for key,op,value in dimensions:
            known=True
            # System power may enter a regulator. A board's working voltage
            # and its GPIO level are separate, independently testable claims.
            if (supply and key in ("voltage","input_voltage") and op=="=" and value==supply["rail"]
                    and re.search(r"供电|系统电源|外部电源|外接电源",own)
                    and not re.search(r"工作电压|额定电压|芯片|USB|电池|输出",own,re.I)
                    and not any(pin.casefold()!=supply["terminal"] for pin in
                                re.findall(r"VSYS|VBUS|VIN|VCC|VDD|RAW|3V3",own,re.I))):
                key="terminal_voltage"
            if role=="polarized_capacitor" and key=="voltage":
                # A polarized part is not a second supply. Its circuit rail
                # is distinct from its rated withstand voltage.
                if not spec and re.search(r"正接|负接|并联|跨接|接入|供电侧|电源侧|接在",clause):
                    continue
                if re.search(r"额定电压|耐压",clause):
                    key="withstand_voltage"
            if role=="supply" and key in ("voltage","current"):
                key="output_"+key
            if not spec and basis=="design" and key not in _UNITS:
                if _MATING_PART.search(clause) and not _LOCKED.search(clause):
                    continue
                if re.search(r"螺钉|螺丝|螺栓",item.get("name","")):
                    if key in ("hole_diameter","bore","thickness","height","width","pitch"):
                        continue
            # A tentative drawing described in prose can span several comma-
            # separated clauses. An independently sourced rule, requirement or
            # structured spec still wins through add()'s precedence.
            tentative=(trial and key not in _UNITS) or (reserved and not spec and key in _AXIS.values())
            size_basis="assumption" if tentative and basis=="design" and not _LOCKED.search(clause) else basis
            add(key,size_basis,op,value)
        for key,(_,pattern) in _CAPS.items():
            found=re.search(pattern,clause,re.I)
            if found and not _NEGATED.search(clause[:found.start()][-8:]):
                if key=="button_input" and clause[:found.start()].endswith("板载"):
                    continue
                known=True
                add(key,basis)
        # Do not silently drop specific, already-public BOM conditions (e.g.
        # IP67). Unsupported conditions cannot be certified by other checks.
        if spec and not known and re.fullmatch(r"[\w .+#/()×°±ØøΦφΩμ-]{1,32}",clause):
            add("spec:"+clause,basis)
        return bool(dimensions)

    for spec in stock_specs(item):
        if isinstance(spec,dict) and spec.get("basis") in ("user","design","assumption"):
            spec=layout_spec(spec,item,layout)
            basis=spec["basis"]
            for sentence in re.split("[,，;；。、]" if stock_limits else "[,，;；。]",_clean(spec.get("value"))):
                interval=next(((field,limit) for field,limit in stock_limits.items()
                               if _clean(limit["value"])==sentence.strip() and limit["basis"]==basis),None)
                if interval:
                    field,limit=interval
                    if limit["min_mm"] is not None:
                        add(field,basis,">=",limit["min_mm"])
                    add(field,basis,"<=",limit["max_mm"])
                    continue
                if dimension_scope.foot_spec(sentence) or not _ASSEMBLY.search(sentence) or scope and scope.search(sentence):
                    parse(sentence,basis,spec=True)
    replaced=set()
    if hardware_edit and hardware and all(s["line"]==hardware_edit[0] for s in hardware):
        previous=hardware_edit[1]
        replaced=_edited_hardware(item,previous,rows,stock_limits)
        # Retain a previously user-pinned requirement even if a planner
        # forgot it while submitting the new full row.
        for spec in stock_specs({"specs":previous}):
            if spec.get("basis")=="user":
                for sentence in re.split("[,，;；。]",_clean(spec.get("value"))):
                    if not _ASSEMBLY.search(sentence) or scope and scope.search(sentence):
                        parse(sentence,"user",spec=True)
    others=[_clean(i.get("name")) for i in items if i.get("name")!=item.get("name") and i.get("name")]
    for sentence in re.split("[;；。]",stock_text(_clean(item.get("detail")))):
        trial=bool(layout and (_TRIAL.search(sentence) or "试配" in sentence))
        for clause in re.split(r"[,，]|、(?=(?:额定|每触点|电源触点|单触点|峰值|工作电流|输入电流|输出电流))",sentence):
            if (_ASSEMBLY.search(clause) and not (scope and scope.search(clause)) or
                    any(name in clause for name in others) and not (scope and scope.search(clause))):
                continue
            parse(clause,"design",trial=trial)

    # An unscoped request may specify the assembled envelope. Do not guess how
    # much of that space a particular part can occupy. Keep those limits separate.
    for request in ([requests] if isinstance(requests,str) else requests):
        continued=False
        for clause in re.split(r"([,，;；。、!?！？\n])",stock_text(_clean(request))):
            if clause in (",","，","、"):
                continue
            if not clause or _SENSITIVE.search(clause):
                continued=False
                continue
            target=scope.search(clause) if scope else None
            numeric_tail=continued and re.match(rf"^\s*(?:{_OP})?\s*(?:{_FIELD_RX})",clause,re.I)
            continued=False
            if target and not any(name in clause for name in others):
                text=_ASSEMBLY.split(clause[target.end():],maxsplit=1)[0]
                prefix=clause[:target.start()].strip()
                if (not _ASSEMBLY.search(prefix) and re.search(rf"{_UNIT}\s*(?:的)?$",prefix,re.I)
                        and not re.search(r"搭配|适配|配合|连接|电机|舵机|传感器|按钮",prefix)):
                    parse(prefix,"user")
                continued=parse(text,"user") and not _ASSEMBLY.search(clause[target.end():])
            elif numeric_tail and not _ASSEMBLY.search(clause) and not any(name in clause for name in others):
                continued=parse(clause,"user")
            elif whole:=_ASSEMBLY.search(clause):
                for key,op,value in _dimensions(clause[whole.end():]):
                    if key in ("length","width","height","thickness","diameter") and 0<value<=1e6:
                        envelope.append(f"{whole[0]}{_NAMES[key]}{_SIGN[op]}{value:g} mm")

    for rule in design.get("rules",[]):
        if is_finish(rule.get("source")):
            continue
        metric=rule.get("metric","")
        op=_RELS.get(rule.get("op"))
        value=rule.get("value")
        if not op or type(value) not in (int,float) or not 0<value<=1e6:
            continue
        key=_rule_key(metric,rule.get("source"),op,value,rotated)
        if not rule.get("a") and metric in _AXIS:
            axis=metric[-1].upper()
            if not any(f"{_SIGN[op]}{value:g} mm" in limit and limit.startswith(("整机","整体","总装")) for limit in envelope):
                envelope.append(f"总装 {axis} 向{_SIGN[op]}{value:g} mm")
        elif part and rule.get("a")==part and not rule.get("b"):
            add(key,"design",op,value,source="零件尺寸约束")
    for check in checks or ():
        # Check.value is a measured result, not the required size.
        if is_finish(check.get("source")):
            continue
        ids=check.get("id","").split("|")
        if len(ids)!=4 or not part or ids[1:3]!=[part,""] or check.get("unit")!="mm":
            continue
        limit=re.match(rf"要求\s*([≥≤=])\s*({_VALUE})\s*mm",_clean(check.get("detail")))
        if limit and _RELS.get(ids[3])==_RELS[limit[1]]:
            op,value=_RELS[limit[1]],float(limit[2])
            add(_rule_key(ids[0],check.get("source"),op,value,rotated),"check",op,value)

    interface=(interfaces or {}).get(part,{}) if part else {}
    for name,value in interface.get("facts",{}).items():
        key=normalize_name(name)
        if not key or key not in _NAMES:
            continue
        if not name.lower().endswith("_"+_UNITS.get(key,"mm").lower()):
            continue
        # A nominal envelope measured on a reference STEP is not a part limit.
        if interface.get("kind")=="operator":
            add(key,"interface","=",value,source="操作者绑定值")
        else:
            add(key,"reference","=",value)
    for screw in hardware:
        if screw["kind"]=="self_tap":
            add("self_tapping","design",source="本版紧固配合")
        for key in ("diameter","length","head_diameter","head_height"):
            if key in replaced:
                continue
            if key in stock_limits and screw.get(key+"_mm")==stock_limits[key]["max_mm"]:
                # The CAD represents the most restrictive envelope of an
                # admissible stock interval. Do not turn it into an exact SKU.
                continue
            if key in processed:
                # Installed dimensions of machined features never establish
                # the purchased stock, even if the two numbers coincide.
                continue
            add(key,"design","=",screw.get(key+"_mm"),source="本版紧固配合")
    if component:
        if role=="polarized_capacitor":
            add("capacitance","design","=",component.get("capacitance_uf"),source="电路设计")
            add("withstand_voltage","design",">=",component.get("max_v"),source="电路设计")
        elif supply:
            add("terminal_voltage","design","=",supply["rail"],source="本版控制板直连供电")
            if component.get("v")!=supply["rail"]:
                add("voltage","design","=",component.get("v"),source="电路设计")
        else:
            add("output_voltage" if role=="supply" else "voltage","design","=",component.get("v"),source="电路设计")
            if "min_v" in component and "max_v" in component and "v" not in component:
                # A component's allowed interval is not two required supply
                # points. Only a direct pair of wires establishes the rail.
                wiring={frozenset(w) for w in systems.get("wires",[]) if isinstance(w,list) and len(w)==2}
                sources=[s for s in systems.get("components",[]) if s.get("role")=="supply" and s.get("part")]
                if len(sources)==1 and all(frozenset((sources[0]["part"]+pin,part+pin)) in wiring
                                           for pin in (".pos",".neg")):
                    add("voltage","design","=",sources[0].get("v"),source="本版直连供电")
        add("logic_voltage","design","=",component.get("logic_v"),source="电路设计")
        # A budget entry alone is an assumption. Accept only an explicit
        # upper bound in this component's own basis matching its design value.
        if role in ("controller","driver","actuator","sensor","load"):
            basis_text=_clean(component.get("basis"))
            locked_current=(_LOCKED.search(basis_text) or
                            re.search(r"额定|铭牌|现有|已有|已购|实物|厂家|厂商|数据手册|保险丝|保护阈值",basis_text))
            for clause in re.split("[,，;；。]",basis_text):
                if _APPROX.search(clause) or _NOT_RATING.search(clause):
                    continue
                for key,op,value in _dimensions(clause):
                    if key=="peak_current" and op in ("<","<=") and value==component.get("peak_a"):
                        add(key,"design",op,value,source="固定供电限制" if locked_current else "本版峰值电流上限")
        if role=="supply":
            add("output_current","design",">=",component.get("a"),source="电源设计")
    control=systems.get("control") or {}
    gate=control.get("enable") or {}
    check_contact_action=False
    # A controller's passive input contact is intentionally absent from
    # the powered components. Bind by the input's own ID, not by a button
    # name, the board's presence, or an active-low signal alone.
    if (part and gate.get("part")==part and gate.get("dry_contact") is True
            and not component and part!=control.get("controller")
            and gate.get("port","NO")=="NO" and gate.get("mode","while_low") in ("while_low","once_low","toggle_low")):
        add("dry_contact","design",source="本版控制输入接线")
        if gate.get("port")=="NO" and not any(r["hard"] and r["key"]=="switch_contact" for r in rows.values()):
            add("normally_open","design",source="本版控制输入接线")
            check_contact_action=True
    elif role=="switch":
        # The circuit schema defines this role as an isolated SPST contact.
        # It says nothing about normal position, momentary action or a GPIO.
        add("dry_contact","design",source="本版独立开关触点")
    if usb_link and usb_link["role"]=="cable":
        add("data","design",source="主控板程序下载")
        if usb_link["board"]:
            peer=next((i for i in items if i.get("part")==usb_link["board"]),None)
            if peer and not any(r["part"]==usb_link["board"] for r in related):
                related=[dict(part=usb_link["board"],name="主控板",detail="需匹配程序下载口"),*related][:8]
    elif usb_link:
        add("usb_program","design",source="配套数据线下载程序")
    if (part and systems.get("solder") is False and
            (role in ("controller","sensor","driver","actuator","switch","inline_switch") or
             (control.get("enable") or {}).get("part")==part)):
        add("solderless","design",source="本版免焊接线")
    travel_pending=False
    if part and any(o.get("part")==part and o.get("kind")=="servo" for o in control.get("outputs",[])):
        add("position_control","design",source="角度控制程序")
        from .m6_drive_load import screen, direct_travel
        if target:=screen(design,part):
            add("spec:"+target,"assumption",source="直驱运动估算")
        if span:=direct_travel(design,part,checks,readback):
            add("servo_travel","design",">=",span,source="本版直连输出轴的运动行程")
        elif (design.get("motion") or {}).get("joints"):
            travel_pending=True
    if part and part==control.get("controller"):
        from . import m6_avr
        try:
            use_avr=m6_avr.selected(control)
        except ValueError:
            # A partial or legacy draft may not have a resolvable target yet.
            # Firmware generation independently rejects contradictory targets.
            use_avr=None
        if control.get("outputs") and use_avr is False:
            # Only derive this runtime from a MicroPython build. An explicit
            # user requirement is collected separately and remains in force.
            add("micropython","design",source="本版控制程序")
        if (control.get("enable") or {}).get("part"):
            add("button_input","design",source="外接开关")
        if any(o.get("kind")=="servo" for o in control.get("outputs",[])):
            add("servo_signal","design",source="控制接口")

    for zone in layout.get("slots",[]):
        if part and zone.get("part")==part:
            dims=" × ".join(f"{v:g}" for v in zone["size"])
            add("spec:"+f"机内预留 XYZ {dims} mm（可调整方向和布局）","assumption",source="布局假设")
    for key,op,value in dimension_scope.user_module(item,items,design,requests):
        add(key,"user",op,value)
    requirements=list(rows.values())
    # A magnetic sensor may be labelled relative to the closed door instead
    # of the unactuated contact. Keep the key and provenance even when a BOM
    # requirement already supplied the same constraint before the wiring did.
    if gate.get("part"):
        from . import m6_input
        kind=m6_input.presentation(gate,{"design":design}).get("input_kind")
        for req in requirements:
            if check_contact_action and req["key"]=="normally_open" and kind=="magnetic_contact":
                req["magnetic_action"]=True
                req["label"]="磁铁靠近导通、远离断开（核对实际通断）"
            if req["basis"]!="design":
                continue
            if req["key"]=="button_input" and req["source"]=="外接开关" and kind:
                req["label"]="外部数字信号输入" if kind=="signal" else "外接无源触点输入"
    if usb_link and usb_link["role"]=="cable":
        requirements.append(dict(key="usb_pair",label="数据线板端插头匹配主控板下载口",name="板端插头",
                                 source="本版控制板与下载线配对",kind="usb_pair",hard=True,basis="design",
                                 op="",value="",unit=""))
    if any(r["key"]=="usb_program" and r["hard"] for r in requirements):
        requirements=[r for r in requirements if r["key"]!="programmable"]
    _mark_provisional_targets(requirements,component,interface,item,requests)
    hard=[r for r in requirements if r["hard"]]
    numeric=[r for r in hard if r["op"]]
    terms=[]
    for entry in numeric:
        if entry["key"] in ("base_length","base_width","head_diameter","head_height","panel_thickness","contact_count",
                            "conductor_count","port_count","stranded_copper_area","servo_travel","terminal_voltage"):
            # Check the exact interface at selection time. Searching on head
            # clearance or panel gauge would hide stock variants. Keep the
            # original contact-count phrase, e.g. 三芯, in its own SKU query.
            continue
        prefix="" if entry["key"] in ("voltage","current","power","angle") else entry["name"]
        prefix+={"<":"小于",">":"大于"}.get(entry["op"],"")
        ending={"<=":"以内",">=":"以上"}.get(entry["op"],"")
        term=f"{prefix}{entry['value']:g}{entry['unit']}{ending}"
        if term not in terms and not re.search(r"(?<![\d.])"+re.escape(term),_clean(item.get("query")),re.I):
            terms.append(term)
    return {**({"finish_head":finish} if finish else {}),
            **({"stock_limits":stock_limits} if stock_limits else {}),
            **({"processing":True} if processed or finish_specs(item) else {}),
            "requirements":sorted(requirements,key=lambda r:(not r["hard"],not bool(r["op"]))),
            "drive_target":next((r["label"] for r in requirements if r["source"]=="直驱运动估算"),""),
            "travel_pending":travel_pending,"usb_link":usb_link,
            "related":related,"part_present":installed is not None,"envelope":list(dict.fromkeys(envelope))[:8],"terms":terms,
            "external_supply":bool(role=="supply" and not reserved and not installed)}
