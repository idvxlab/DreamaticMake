"""Advisory comparison of a selected panel control and the current STEP.

Neither a seller's recommended cutout nor a modeled mounting barrel is a
measurement of the other. No result here can verify a purchase or edit CAD.
"""
from collections import defaultdict
import math
import re

from . import m1_mounting
from . import m2_dimension_scope as scope
from .m1_rules import EPS_MM as EPS
from .m2_requirements import _clean
from .m2_visible_section import _matches


_LABELS={name:kind for kind,names in {
    "cutout":("开孔","开孔直径","开孔尺寸","安装开孔","安装孔直径","安装孔径","安装孔尺寸",
              "面板开孔","面板开孔直径","面板开孔尺寸","面板安装孔径","推荐开孔直径","推荐开孔尺寸",
              "panel cutout","panel cutout diameter","mounting hole diameter"),
    "barrel":("螺纹安装径","安装螺纹直径","安装螺纹外径","安装柱外径","安装套筒外径","螺纹外径",
              "barrel diameter","mounting thread diameter"),
    "panel_thickness":("适配面板厚度","安装面板厚度","适用面板厚度","可夹持面板厚度","夹持厚度",
                       "可夹持厚度","面板厚度","面板厚","适用板厚","panel thickness"),
    "max":("最大可夹面板厚度","最大可夹持面板厚度","最大夹持厚度","最大可夹持厚度","最大适用面板厚度",
           "最大安装面板厚度","最大面板厚度","面板最大厚度","最大面板厚","最大板厚","面板厚度上限",
           "maximum panel thickness","max panel thickness"),
}.items() for name in names}
_UNITS={"mm":1,"毫米":1,"cm":10,"厘米":10}
_VALUE=r"([0-9]{1,4}(?:\.[0-9]{1,6})?)\s*(mm|毫米|cm|厘米)?"
_INTERVAL=re.compile(rf"{_VALUE}(?:\s*(?:至|到|~|–|—|-)\s*{_VALUE})?")
_MAX=re.compile(r"^(?:≤|<=|不大于|不超过|最大(?:为)?|至多)\s*")
_MIXED=re.compile(r"混装|多款|多种规格|全系列|随机发|示例|仅供参考|估算|样图|以实物为准|包装尺寸|不同型号")


def _claim(kind,value,unit):
    if kind!="panel_thickness":
        value=re.sub(r"^[φø⌀]\s*","",value)
    upper=_MAX.match(value)
    if upper:
        value=value[upper.end():]
    match=_INTERVAL.fullmatch(value)
    if not match:
        return
    a,u,b,v=match.groups()
    units={_UNITS.get(k) for k in (unit,u,v) if k}
    if len(units)!=1 or None in units or b and (upper or not (v or unit)):
        return
    scale=units.pop()
    low,high=round(float(a)*scale,6),round(float(b or a)*scale,6)
    if not 0<=low<=high<10000 or not high:
        return
    if b:
        if low<high and (low or kind=="panel_thickness"):
            return dict(min_mm=low,max_mm=high)
    elif upper:
        return dict(max_mm=high)
    elif kind!="panel_thickness":
        return dict(claimed_mm=high)


def _claims(evidence,origins=None):
    """Consume whole, variant-bound rows only. Conflicting aliases stay unknown."""
    heading,variant=evidence.get("heading"),evidence.get("variant")
    if not (isinstance(heading,str) and heading and isinstance(variant,str) and variant
            and _matches(heading,[variant]) and not _MIXED.search(variant)):
        return {}
    rows=defaultdict(list)
    for index,text in enumerate(evidence.get("quotes",[]),1):
        row=re.split(r"[:=]",_clean(text).casefold(),maxsplit=1)
        if len(row)!=2:
            return {}
        label,value=(s.strip() for s in row)
        if label in ("款式","型号","产品型号","规格型号","sku","model") and value not in (
                _clean(variant).casefold(),_clean(heading).casefold()):
            return {}
        if _MIXED.search(value):
            return {}
        if label in scope.THREAD_LABELS:
            rows["thread"].append(dict(scope.mounting_thread(value)))
            continue
        header=re.fullmatch(r"(.+?)\s*(?:\(([^()]+)\)|\[([^\[\]]+)\])",label)
        kind=_LABELS.get(header[1] if header else label)
        if not kind:
            continue
        unit=(header[2] or header[3]) if header else None
        if kind=="max":
            kind="panel_thickness"
            if not _MAX.match(value):
                value="≤"+value
        rows[kind].append(_claim(kind,value,unit))
        if origins is not None:
            origins.setdefault(kind,(index,text))
    return {k:v[0] for k,v in rows.items() if v[0] and all(x==v[0] for x in v)}


def grip_rows(evidence,ctx):
    """A declared limit can disprove a requested gauge, without measuring a panel."""
    origins={}
    limits=_claims(evidence,origins).get("panel_thickness")
    if not limits:
        return
    for rule in ctx["requirements"]:
        match=re.fullmatch(r"spec:可夹持\s*(\d{1,4}(?:\.\d+)?)\s*(mm|cm|毫米|厘米)\s*(?:厚)?面板",rule["key"],re.I)
        if not match:
            continue
        gauge=float(match[1])*_UNITS[match[2].casefold()]
        if gauge>limits["max_mm"]+EPS or "min_mm" in limits and gauge<limits["min_mm"]-EPS:
            yield rule["key"],(*origins["panel_thickness"],dict(value=False,unit=""))


def thread_reference(ctx):
    result={}
    for key in ("mount_thread_nominal","mount_thread_pitch"):
        rules=[r for r in ctx.get("requirements",[]) if r.get("key")==key and r.get("op")=="="
               and r.get("basis") in ("assumption","user","design")]
        if len(rules)==1:
            result[key]=rules[0]["value"]
    return result if "mount_thread_nominal" in result else {}


def designation(values):
    pitch=values.get("mount_thread_pitch")
    return f"M{values['mount_thread_nominal']:g}"+(f"×{pitch:g}" if pitch else "")


def _span(face,k):
    mid,half=face["center"][k],face["length"]/2
    return mid-half,mid+half


def _geometry(info):
    """Only a continuous, straight stack of identified printed panels.

    Resolve the shared external surface through all peers, including the
    retaining hardware. Count neither the nut nor any intervening gap as
    panel stock. Unknown axial sections cannot be substituted with a box.
    """
    slot=info["slot"]
    groups=[t for t in m1_mounting.targets(slot,info) if t["key"]=="shaft_diameter"]
    if len(groups)!=1 or slot.get("mount") not in groups[0]["peers"]:
        return {}
    group=groups[0]
    model={"barrel":group["mm"]}
    design=info["design"]
    bodies=info["measurements"]["parts"]
    printed={p["part"] for p in (design.get("systems") or {}).get("prints",[])}
    bundled={s["part"] for s in (design.get("layout") or {}).get("slots",[])
             if s.get("included_with")==slot["part"] and s.get("mount")==slot["part"]}
    if slot["mount"] not in printed or printed & bundled or set(group["peers"])-printed-bundled:
        return model
    axis=group["axis"]
    k="xyz".index(axis)
    mates=design["mates"]
    first=mates[group["mates"][0]]
    shafts=m1_mounting._faces(bodies[slot["part"]],first,"a")
    if len(shafts)!=1:
        return model
    shaft=next(iter(shafts.values()))
    start,end=_span(shaft,k)
    spans,hardware=[],[]
    for index in group["mates"]:
        mate=mates[index]
        body=bodies[mate["b"]]
        walls=[f for f in body.get("cylinders",[])+body.get("cylindrical_bands",[])
               if f["axis"]==axis and f["internal"] is True
               and math.hypot(*(p-q for j,(p,q) in enumerate(zip(f["center"],shaft["center"])) if j!=k))<=EPS]
        if len(walls)!=1 or abs(walls[0]["diameter"]-mate["diameter_b"])>EPS:
            return model
        lo,hi=_span(walls[0],k)
        if lo<start-EPS or hi>end+EPS:
            return model
        if mate["b"] in printed:
            spans.append((lo,hi,walls[0]["diameter"]))
        else:
            hardware.append((lo,hi))
    spans.sort()
    if not spans or any(abs(s[2]-spans[0][2])>EPS for s in spans):
        return model
    model["cutout"]=round(spans[0][2],6)
    # A separate washer, an unmeasured gap to the retainer, or more than
    # one possible retaining face makes the clamped thickness ambiguous.
    if len(hardware)>1 or any(abs(a[1]-b[0])>EPS for a,b in zip(spans,spans[1:])):
        return model
    forward=abs(spans[0][0]-start)<=EPS and (not hardware or abs(hardware[0][0]-spans[-1][1])<=EPS)
    reverse=abs(spans[-1][1]-end)<=EPS and (not hardware or abs(hardware[0][1]-spans[0][0])<=EPS)
    if forward or reverse:
        model["panel_thickness"]=round(spans[-1][1]-spans[0][0],6)
    return model


def reference(ctx):
    """Read the mounted panel in the current project, independently of a listing."""
    info=ctx.get("installation") or {}
    slot=info.get("slot") or {}
    pid=ctx.get("part")
    if not pid or slot.get("part")!=pid or not slot.get("mount"):
        return
    switch=any(r.get("key") in ("switch_contact","panel_thickness") for r in ctx.get("requirements",[]))
    if slot.get("role")!="input" and not (slot.get("role") is None and switch):
        return
    if not any(m.get("kind")=="shaft_fit" and m.get("a")==pid and m.get("b")==slot["mount"]
               for m in (info.get("design") or {}).get("mates",[])):
        return
    try:
        return _geometry(info)
    except (KeyError,ValueError,TypeError,IndexError,OverflowError,AttributeError):
        # An incomplete geometric receipt must not interrupt a product review.
        return {}


def review(evidence,ctx):
    """Return only advisory states and numerical signals. No seller prose leaves here."""
    model=reference(ctx)
    if model is None:
        return
    claims=_claims(evidence)
    signals,notes=[],[]
    expected=thread_reference(ctx)
    if expected and (thread:=claims.get("thread")):
        conflict=any(abs(thread[k]-expected[k])>EPS for k in thread.keys() & expected.keys())
        signals.append(dict(kind="mounting_thread",status="resize" if conflict else "check",
                            reference=expected,claimed=thread))
        notes.append(f"安装螺纹本版 {designation(expected)}，商家标注 {designation(thread)}"+
                     ("，有改模风险" if conflict else "，仍待核实")+"。孔径及未注明的螺距需另核")
    for kind,label in (("cutout","面板开孔"),("barrel","安装外圆"),("panel_thickness","夹持厚度")):
        claim=claims.get(kind,{})
        actual=model.get(kind)
        if kind=="barrel" and not claim:
            continue
        signal=dict(kind=kind,status="check",**claim)
        signals.append(signal)
        if actual is not None:
            signal["model_mm"]=actual
        if actual is None:
            notes.append(label+"缺少同版孔段依据")
            continue
        if not claim:
            notes.append(f"本版{label} {actual:g} mm，缺同款"+("可夹厚度范围或上限" if kind=="panel_thickness" else "开孔要求"))
            continue
        if "claimed_mm" in claim:
            spec=f"{claim['claimed_mm']:g}"
            risk=abs(actual-claim["claimed_mm"])>EPS
        else:
            low,high=claim.get("min_mm"),claim["max_mm"]
            spec=f"{low:g}～{high:g}" if low is not None else f"≤{high:g}"
            risk=actual>high+EPS or low is not None and actual<low-EPS
        if risk:
            signal["status"]="resize"
        notes.append(f"{label}本版 {actual:g} mm，商家标注 {spec} mm"+("，有改模风险" if risk else "，仍待核实"))
    status="resize" if any(s["status"]=="resize" for s in signals) else "check"
    return dict(status=status,signals=signals,summary="。".join(notes)+"。按同款尺寸图或实测复核孔口、螺纹及锁紧余量。")
