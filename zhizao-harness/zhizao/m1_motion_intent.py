"""Check a verifiable consequence of an explicit two-sided return request.

Only a single directly controlled oscillating joint is unambiguous. The
mechanical zero, polarity and the meaning of left still need calibration.
"""
import re

from . import kinematics


_RETURN = re.compile(r"(?:回到?|返回|恢复到?|归|停在|停回)(?:原来(?:的)?|初始)?(?:正中|居中|中间|中位|中心|正前方|中立位)|回中(?!国)|回正")
_BOTH = re.compile(r"(?:左(?:右|、右)|右(?:左|、左)|两侧|两边|上下|上、下).{0,5}(?:转|摆|看|摇|扫|动|偏)|"
                   r"先(?:左[边侧]?[，,、 ]*(?:再|后)右|右[边侧]?[，,、 ]*(?:再|后)左|上[，,、 ]*(?:再|后)下|下[，,、 ]*(?:再|后)上)|"
                   r"(?:往|向|转|摆|偏|朝|看|扫|到)(左|右|上|下).{0,24}?(?:往|向|转|摆|偏|朝|看|扫|到)(左|右|上|下)")
_CLEAR = re.compile(r"(?:不必|不用|无需|不再|不要|取消|不要求|不需要|别|不)(?:最后|自动|再|在结束时)?(?:回中|回正|归中|回到?正?中|返回中)|"
                    r"(?:改为|改成|改到|最后|结束后)(?:只)?(?:停在|停到|留在)(?:最)?[左右上下](?:端|边|侧|极限)")


def requested(work):
    """Carry a stated constraint over unrelated revisions, honoring later changes."""
    required=bool(work.get("prior_two_sided_return"))
    for text in work.get("requests",[]):
        previous_motion=False
        for clause in re.split(r"[。！？；\n]+",text):
            if _CLEAR.search(clause):
                required=False
                previous_motion=False
                continue
            both=any(m[1] is None or m[1]+m[2] in ("左右","右左","上下","下上")
                     for m in _BOTH.finditer(clause))
            if _RETURN.search(clause) and (both or previous_motion and
                    re.match(r"\s*(?:最后|随后|然后|结束时|再)?[，, ]*(?:回|返|归|停|恢复)",clause)):
                required=True
            previous_motion=both
    return required


_REPLACEMENT = re.compile(
    r"(?:请(?:直接)?(?:使用|改用|刷入|烧录|运行|下载)|(?:正式|实际)(?:动作|运行|程序|固件|试机|控制)[^。！？\n]{0,8}?(?:改用|请用|采用|使用|换成|刷入|烧录))"
    r"[^。！？\n]{0,36}?([a-zA-Z0-9_-]+\.m?py)\b",re.I)
_CONTROLLER_CODE = re.compile(r"(?:^|\n)\s*(?:from\s+machine\s+import\b|import\s+machine\b)",re.I)


def alternative_program(message):
    """Catch explicit substitute firmware instructions in a release summary only."""
    for match in _REPLACEMENT.finditer(message):
        if match[1] not in ("main.py","main.mpy") and not re.search(
                r"(?:不要|禁止|切勿|不可|不能|请勿|不应|不建议)[^。！？，,\n]*$",message[:match.start()]):
            return True
    return bool(_CONTROLLER_CODE.search(message) and re.search(r"\b(?:PWM|duty_u16|duty_ns)\s*\(",message))


def check(report):
    """An end stop cannot be the neutral pose of a two-sided movement."""
    joints=((report.get("design") or {}).get("motion") or {}).get("joints") or []
    fw=((report.get("systems") or {}).get("firmware") or {})
    outputs=fw.get("outputs") or []
    if (len(joints)!=1 or len(outputs)!=1 or outputs[0].get("kind")!="servo"
            or outputs[0].get("joint")!=0 or joints[0].get("law")!="sine"
            or joints[0].get("kind")!="rotate" or (fw.get("enable") or {}).get("mode")!="once_low"):
        return
    joint=joints[0]
    start=kinematics.value(joint,0)
    low,high=sorted(joint["range"])
    signals=fw.get("virtual_io",{})
    measured=next((row for row in signals.get("channels",[]) if row["pin"]==outputs[0]["pin"]),None)
    if not low+1e-7<start<high-1e-7:
        why=f"程序从行程端点 {start:g}° 出发并返回同一端，无法依次到达起点两侧再回中。"
    elif signals.get("status")=="pass" and measured and not (
            measured["min_us"]<measured["start_us"]==measured["home_us"]<measured["max_us"]):
        why="实际生成的起点和回位脉宽没有落在两端脉宽之间，不能实现双向运动后回中。"
    else:
        return
    return dict(id="motion/two_sided_return",name="双向行程与回位",parts=joint["parts"],
                summary=why,action="按中位安装角复核关节、舵盘和随动件。对称行程可用 phase=0.25 或 -0.25，"
                "按轴向确定先动哪一侧。重新生成并检查同版程序和预览，不要另附未经检查的代码。")
