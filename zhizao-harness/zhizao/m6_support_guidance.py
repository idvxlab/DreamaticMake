"""Operator-facing evidence for component envelopes and continuous support."""
from hashlib import sha256
from math import isfinite, isclose, prod

from . import m1_support
from .m2_purchase import plain


def _number(v):
    return type(v) in (float,int) and isfinite(v)


def _size(v,n):
    return isinstance(v,list) and len(v)==n and all(_number(x) and x>0 for x in v)


def _source(row,report):
    revision=row.get("source_revision")
    if type(revision) is not int or not 0<revision<=report["revision"]:
        return False
    if row.get("basis")=="设计声明":
        return revision==report["revision"] and row.get("request_sha256") is None
    return row.get("basis")=="用户设计要求" and any(
        r.get("revision")==revision and sha256(r["text"].encode("utf-8")).hexdigest()==row.get("request_sha256")
        for r in report.get("requirements",[]))


def slots(report):
    """Keep the original user wording and its fingerprint only in engineering history."""
    rows=[]
    for slot in (report.get("integration") or {}).get("slots",[]):
        if "user_envelope" not in slot:
            rows.append(slot)
            continue
        pin=slot["user_envelope"]
        pid=slot["part"]
        wanted=pin.get("local_mm")
        actual=slot.get("local_mm")
        measured=report["measurements"]["parts"].get(pid,{}).get("local_size")
        if (pin.get("part")!=pid or pin.get("basis")!="用户设计要求" or not _source(pin,report)
                or not _size(wanted,3) or (actual or None)!=([round(n,5) for n in measured] if measured else None)):
            raise ValueError("整件外形与本版零件、用户要求或 STEP 局部读回不一致")
        status=("missing" if not _size(actual,3) else
                "mismatch" if any(abs(x-y)>.001 for x,y in zip(actual,wanted)) else "pass")
        if status!=pin.get("status"):
            raise ValueError("整件外形的复核结论与本版读回不一致")
        rows.append(dict(slot,user_envelope={k:pin[k] for k in ("part","basis","source_revision","local_mm","status")}))
    return rows


def path(row):
    return [row["part"],*([row["through"]] if row.get("through") else []),row["mount"]]


def records(report):
    """Bind geometry evidence to the matching host check and the original requirement."""
    integration=report.get("integration") or {}
    items=integration.get("support_checks",[])
    checks=[c for c in report.get("checks",[]) if c["id"].startswith("support/")]
    if not items and not checks:
        return []
    indexed={c["id"]:c for c in checks}
    if (integration.get("project")!=report["project"] or integration.get("revision")!=report["revision"]
            or len(checks)!=len(indexed) or len(items)!=len(checks)):
        raise ValueError("整面承托复核与本版布局或数字检查数量不一致")
    by_part={s["part"]:s for s in integration["slots"]}
    names={p["id"]:" ".join(plain(p["name"]).split())+f"（{p['id']}）" for p in report["design"]["parts"]}
    result=[]
    for item in items:
        pid=item["part"]
        slot=by_part.get(pid)
        ids=path(item)
        check=indexed.pop("support/"+pid,None)
        status=item.get("status")
        size=item.get("size_mm")
        required=item.get("required_mm2")
        missing=item.get("missing_mm2")
        gap=item.get("gap_mm")
        if (item.get("project")!=report["project"] or type(item.get("revision")) is not int
                or item["revision"]!=report["revision"] or not _source(item,report)
                or not slot or slot["mount"]!=item["mount"] or len(ids)!=len(set(ids))
                or not check or check["parts"]!=ids or check.get("value")!=missing
                or status not in ("pass","fail","projected","unknown")
                or check["status"]!=(status if status in ("pass","fail") else "pending")
                or status in ("pass","projected") and not all(p in names for p in ids)):
            raise ValueError("整面承托复核与原始要求、零件或本版检查不一致")
        if (not _size(size,2) or not _number(required) or not isclose(required,prod(size),rel_tol=1e-9)
                or missing is not None and (not _number(missing) or not 0<=missing<=required+1e-8)
                or gap is not None and (not _number(gap) or gap<0)
                or status in ("pass","projected") and (missing!=0 or gap is None)
                or status=="pass" and not item.get("through") and gap>1e-6
                or status=="projected" and (item.get("through") or gap<1e-6)):
            raise ValueError("整面承托复核的面积、间距或贴合结论不一致")
        declaration=slot.get("base_support",{})
        if status=="pass":
            through,expected_gap=m1_support._contact(report["design"],pid,item["mount"],declaration)
            # STEP compares the unrounded coordinates at 1e-6 mm. Its receipt
            # rounds spans to six decimals and gaps to seven.
            spans=item.get("base_span_mm")
            if (through!=item.get("through") or expected_gap is not None and abs(expected_gap-gap)>1.051e-6
                    or declaration and not m1_support._same(declaration["size_mm"],size)
                    or spans is not None and (not _size(spans,2)
                        or any(abs(x-y)>1.501e-6 for x,y in zip(sorted(spans),sorted(size))))
                    or item["basis"]=="设计声明" and not declaration):
                raise ValueError("整面承托与本版矩形底面、间距或中间层不一致")
        row={k:item.get(k) for k in ("project","revision","part","mount","through","size_mm","required_mm2",
                                     "missing_mm2","gap_mm","status","basis","source_revision")}
        row["path_names"]=[names.get(p,p) for p in ids]
        row["reason"]=" ".join(plain(item["reason"]).split())
        result.append(row)
    return result
