"""Describe the input device without changing its electrical or firmware contract."""
from __future__ import annotations

import re


def presentation(gate, report):
    """Use a label only for wording. Never infer a dry contact or polarity from it.

    Older packets and button controls keep the original button presentation.
    With no identifiable actuator, describe just the declared contact or signal.
    """
    if not gate:
        return {}
    if gate.get("dry_contact") is not True:
        return {"input_kind":"signal"}
    part=gate.get("part")
    names=[str(p.get("name") or "") for p in (report or {}).get("design",{}).get("parts",[])
           if p.get("id")==part]
    name=" ".join(names).casefold()
    if re.search(r"门磁|磁簧|干簧|磁控开关|磁性开关|\breed[ -]?switch\b|\bmagnetic[ -]?contact\b",name):
        return {"input_kind":"magnetic_contact"}
    if re.search(r"按钮|按键|\b(?:push[ -]?)?button\b",name):
        return {}
    if (not name or name in ("开关","触点","常开开关",str(part).casefold())) and re.fullmatch(
            r"(?:push|key|button|push_?button)(?:_?\d+)?",str(part),re.I):
        return {}
    return {"input_kind":"contact"}


def nominal(fw):
    kind=fw.get("input_kind")
    if not kind:
        return "常开按钮"
    label={"magnetic_contact":"磁控常开触点","contact":"常开触点","signal":"触发信号"}[kind]
    return f"{label} {fw['enable']['part']}"


def test_contact(fw):
    name=nominal(fw)
    if fw.get("input_kind")=="magnetic_contact":
        return (f"断电测量{name} 的 NO 与 COM。用配对磁铁操作，远离时应断开、靠近时应闭合。"
                "实测吸合和释放距离，核对回差、安装间隙和重复触发。实际通断相反或不稳定时停止，先复核方案。")
    if fw.get("input_kind"):
        return f"断电测量{name} 的 NO 与 COM。未触发时应断开，触发时应闭合。实测不符时先停下核对。"
    return "断电量 NO 与 COM。松开应断开，按下应导通。"


def labels(kind):
    if kind=="signal":
        return ("上电已为低电平","短抖动","短时低电平","持续低电平","恢复高电平后再次拉低")
    if kind:
        return ("上电已闭合","短抖动","短时闭合","持续闭合","断开后再次闭合")
    return ("上电时已按住","短抖动","短按一次","持续按住","松开再按")


def simulation(kind):
    boot,bounce,short,held,again=labels(kind)
    return f"{boot}和{bounce}均未触发。{short}、{held}、{again}各触发一次"


def calibration_title(fw):
    return "用常开触点做离线空载校准" if fw.get("input_kind") else "先用按键做离线空载校准"
