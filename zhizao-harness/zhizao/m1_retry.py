"""Short-lived repair input. Never treat a rejected proposal as a checked design."""
from copy import deepcopy
import json

from . import m1_integration
from .m1_rules import digest


_FIELDS=("title","parts","rules","mates","mate_change","appearance","motion","systems","assumptions","pending")


def _scope(state,work):
    return digest([work.get("project"),state["revision"],state.get("active"),state.get("facts"),
                   work.get("requests"),work.get("decision_pins"),work.get("visual"),work.get("draft"),
                   work.get("selected"),m1_integration.snapshot(work)])


def remember(state,work,decision,error):
    # Keep only bounded proposal fields. Never replay tools, team actions, an
    # order, a previous plan, a prior message, or a publish decision.
    raw={k:v for k,v in decision.items() if k in _FIELDS}
    if not isinstance(raw.get("parts"),list) or not 1<=len(raw["parts"])<=16:
        return
    try:
        if len(json.dumps(raw,ensure_ascii=False,allow_nan=False).encode("utf8"))>128000:
            return
        scope=_scope(state,work)
        key=digest([scope,raw,work["attempt"]])[:24]
    except (TypeError,ValueError,OverflowError,RecursionError):
        return
    work["rejected_input"]=dict(id=key,scope=scope,attempt=work["attempt"],proposal=deepcopy(raw),error=str(error)[:420])


def _current(state,work):
    row=work.get("rejected_input")
    if (row and row["attempt"]==work["attempt"] and row["scope"]==_scope(state,work)
            and row["id"]==digest([row["scope"],row["proposal"],row["attempt"]])[:24]):
        return row


def context(state,work):
    if not work.get("readonly") and (row:=_current(state,work)):
        return {"rejected_input":{key:deepcopy(row[key]) for key in ("id","attempt","error","proposal")}}
    return {}


def merge(state,work,decision):
    if not decision.get("retry_of"):
        return decision
    saved=_current(state,work)
    if not saved or decision["retry_of"]!=saved["id"]:
        raise ValueError("修订依据已过期或不属于本次构建。请重新提交完整设计。")
    raw=saved["proposal"]
    # A nonempty replacement is a complete section. An empty one always
    # means inheritance here, never deletion. New parts are not appended.
    changed={k:v for k,v in decision.items() if k in _FIELDS and v not in (None,"",[])}
    if not changed or not any(raw.get(k)!=v for k,v in changed.items()):
        raise ValueError("请明确修改被拒的设计字段，再重新构建。")
    return {**decision,**deepcopy(raw),**changed}
