"""Project the current bill's notes without editing the order or its evidence."""
import re

from . import m2_requirements as rules


# Only a whole, explicitly provisional selection clause is eligible. Do not
# apply the dimension extractor to arbitrary prose, e.g. another part's rating,
# a measured result, the mating end of a cable or a conditional test report.
_TRIAL = re.compile(
    rf"(?:暂按|暂定|暂估|初选按|建议按)\s*(?P<rail>{rules._VALUE}\s*(?:V|伏特?))?\s*"
    rf"(?P<field>{rules._FIELD_RX}|峰值)\s*(?:{rules._OP})\s*"
    rf"{rules._VALUE}\s*{rules._UNIT}\s*(?:选|选购|选型)?", re.I)
_LIMIT = re.compile(rf"(?:{'|'.join(map(re.escape,rules._NAMES.values()))})\s*[≤≥<>＝=]\s*"
                    rf"{rules._VALUE}\s*{rules._UNIT}",re.I)
_REF = re.compile(r"(?<![A-Za-z0-9_])(?:[A-Z]{1,4}\d{1,4})(?![A-Za-z0-9_])")


def _current_advice(detail,criteria):
    """Retire only a looser trial bound on the same metric and operating rail."""
    if not detail or not criteria:
        return detail
    clauses=re.split(r"([。；;\n])",detail)
    limits=None
    for i in range(0,len(clauses),2):
        text=rules._clean(clauses[i])
        match=_TRIAL.fullmatch(text)
        if not match:
            continue
        if limits is None:
            limits=set()
            for label in criteria:
                if _LIMIT.fullmatch(rules._clean(label)):
                    limits.update(rules.dimension_keys(label))
        values=rules.dimension_keys(text)
        if match["rail"]:
            rail=rules.dimension_keys(match["rail"])
            # A different or unspecified voltage could be a separate rating.
            if len(rail)!=1 or {v for v in limits if v[0]=="voltage"}!=rail or not rail<=values:
                continue
            values-=rail
        if len(values)!=1:
            continue
        key,op,value=values.pop()
        field=match["field"]
        if key!=("peak_current" if field=="峰值" else rules.normalize_name(field)):
            continue
        bounds=[(sign,n) for k,sign,n in limits if k==key]
        if len(bounds)!=1:
            continue
        sign,n=bounds[0]
        if ((op in ("<","<=") and sign in ("<","<=") and value>n) or
                (op in (">",">=") and sign in (">",">=") and value<n) or
                (value==n and (op,sign) in (("<=","<"),(">=",">")))):
            clauses[i]=f"原试选的{rules._NAMES[key]}范围较宽，请按本版条件核对"
    return "".join(clauses)


def _connection_note(circuit,line,name,detail):
    """Quote an explicitly linked segment, never infer a minimum cut length."""
    points=circuit.get("isolation",{}).get("points",[])
    bound=[p for p in points if p.get("bound") and p.get("line")==line and p.get("name")==name]
    if len(bound)!=1:
        return ""
    refs=set(_REF.findall(bound[0].get("location",""))) & set(_REF.findall(detail))
    if len(refs)!=1:
        return ""
    ref=refs.pop()
    if sum(ref in _REF.findall(p.get("location","")) for p in points)!=1:
        return ""
    segments=[]
    for clause in re.split(r"[，,。；;\n]",circuit.get("connection","")):
        if (set(_REF.findall(clause))=={ref} and re.search(r"\d\s*(?:mm|cm|毫米|厘米)",clause,re.I)
                and re.search(r"线长|余线|(?:线|芯).{0,8}(?:留长|暂留|预留|余量)",clause)):
            segments.append(clause.strip())
    if segments:
        return "接线方案中写明“"+"，".join(segments)+"”。采购前逐侧核对可用线长和端接余量，按实物比长后再裁。"
    return ""


def selection_note(detail,criteria,*,circuit=None,line=None,name=None):
    """Project the original advice plus any same-revision wiring cross-reference."""
    text=_current_advice(detail,criteria)
    if circuit and line and name and (note:=_connection_note(circuit,line,name,detail)):
        if note not in text:
            text=text.rstrip("。")+"。"+note
    return text
