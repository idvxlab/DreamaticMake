"""Compare a selected contact's two physical states, independently of NO/NC."""
from __future__ import annotations

import re

from . import m2_requirements as req


_FIELDS = {"开关形式","开关类型","开关状态","开关动作","开关动作方式","触点类型","触点形式",
           "触点状态","触点动作","触点位置","开关触点","工作方式","工作原理","动作说明",
           "动作方式","通断状态","通断说明","通断方式","通断逻辑","感应方式","磁铁位置","输出状态"}
_NEAR = {"靠近","接近","合并","合拢","贴合","靠拢"}
_CLOSED = {"导通","闭合","接通","通路"}
_STATE = re.compile(
    r"(?:磁铁|磁体|磁石|门磁|磁块|磁钢)?(靠近|接近|合并|合拢|贴合|靠拢|远离|离开|移开|分开|分离)"
    r"(?:开关|门磁|干簧管|感应器)?(?:的时候|时|后)?(?:开关信号|触点|开关|电路|信号)?"
    r"(?:为|是|处于)?(导通|闭合|接通|通路|断开|不导通|开路|断路)(?:状态)?")
_TYPE = re.compile(r"(?:(?:nc|no)-*)?(?:常[开闭]型?)?:?")
_NAMES = re.compile(r"常[开闭]|(?<![a-z])(?:nc|no)(?![a-z])",re.I)
_MIXED = re.compile(r"任选|混装|多款|可选|示例|参考|假设|暂定|随机|全系列|以实物为准|常开.{0,8}常闭|常闭.{0,8}常开")


def _names(text):
    # A name can bind a clause to a SKU but never establishes conductivity.
    return {"nc" if s.casefold() in ("nc","常闭") else "no" for s in _NAMES.findall(text)}


def rows(evidence):
    """Reject mixed sections. Parse whole clauses, never matches inside prose or SKU titles."""
    from .m2_desktop_review import column_matches
    heading,variant=evidence["heading"],evidence.get("variant","")
    names=_names(variant)
    if not column_matches(heading,variant) or _MIXED.search(variant) or len(names)>1:
        return []
    refs={}
    readings={True:set(),False:set()}
    for i,quote in enumerate(evidence["quotes"],1):
        label,value=(s.strip() for s in re.split("[:=]",req._clean(quote),maxsplit=1))
        if label in {"款式","款式名称","颜色分类","规格型号","型号","产品型号","SKU"}:
            if not column_matches(value,variant):
                return []
            continue
        if label in {"备注","说明","适用范围","规格"} | _FIELDS and _MIXED.search(value):
            return []
        # Either a complete action under a dedicated field, or a condition
        # in the field name followed by a single electrical state.
        text=re.sub(r"\s+","",value if label in _FIELDS else label+value).casefold()
        if label in _FIELDS:
            prefix=_TYPE.match(text)
            text=text[prefix.end():].removesuffix("(整套)")
            if re.search(r"靠近|接近|合并|合拢|贴合|靠拢|远离|离开|移开|分开|分离",text):
                names.update(_names(value))
                if len(names)>1:
                    return []
        clauses=re.split(r"[,;、。]",text.rstrip("。;"))
        states=[_STATE.fullmatch(c) for c in clauses]
        if not all(states):
            continue
        for state in states:
            near=state[1] in _NEAR
            readings[near].add(state[2] in _CLOSED)
            refs[i]=quote
    if not refs:
        return []
    # Variant ranking and detailed review consume the same aggregate fact.
    # One position can contradict the requirement but cannot prove both.
    conflict=any(len(values)>1 for values in readings.values())
    fail=any((not near) in values for near,values in readings.items())
    value=None if conflict or not fail and not all(readings.values()) else not fail
    observed="、".join(("靠近" if near else "远离")+("导通" if True in values else "断开")
                       for near,values in readings.items() if values)
    claim=dict(value=value,unit="",magnetic_action=True,conflict=conflict,observed=observed,
               missing="远离" if readings[True] else "靠近")
    return [(i,quote,claim) for i,quote in refs.items()]


def check(rule,rows,heading):
    from . import m2_fit as fit
    empty=dict(fit._check(rule,[]),quotes=[],evidence="需核对同款磁铁靠近和远离时的通断，不能只看常开或常闭标注")
    if not rows:
        return empty
    refs={i:q for i,q,_ in rows}
    source=f"商家参数 · {heading} · 第"+"、".join(map(str,refs))+"行"
    empty.update(source=source,quotes=list(refs.values()))
    claim=rows[0][2]
    if claim["conflict"]:
        return dict(empty,comparison="conflict",evidence="同一磁铁位置的通断说明互相冲突，需核对所选款")
    observed=claim["observed"]
    if claim["value"] is None:
        return dict(empty,evidence=f"商家仅说明磁铁{observed}，{claim['missing']}时通断待核实")
    fact=dict(claim,key=rule["key"],source=source,authoritative=False)
    result=fit._check(rule,[fact])
    result.update(quotes=empty["quotes"],evidence="磁铁"+observed+("，仅有商家声明" if claim["value"] else "，与本版要求不符"))
    return result
