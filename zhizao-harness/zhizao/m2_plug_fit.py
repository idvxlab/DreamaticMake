"""Relate a measured straight passage to the matching download lead on this bill.

A centered rectangular envelope can be screened without re-running CAD.
The result is conditional on the trial placement, not insertion evidence.
"""
import math
import re
from unicodedata import normalize

from . import m2_plug_fields as fields, m2_usb
from .m1_rules import digest


def _names_cable(report,line,section):
    """A board can have other openings. Require a separate statement of purpose."""
    from . import m1_passage
    cable=r"(?:数据线|下载线|编程线|烧录线)"
    def names(clause):
        lines=re.findall(r"第\s*(\d+)\s*[项行]",clause)
        return (re.search(cable,clause) and re.search("插头|包胶",clause)
                and (not lines or set(lines)=={str(line)})
                and not re.search(r"不用|取消|改用|不再|工具|电源线|供电线|或|替代|轴偏|斜插|弯头",clause))
    # Older designs may record the purpose in a design assumption instead.
    # Neither the assumed size nor the cutout is used as the measured section.
    sizes=[]
    for text in report["design"].get("assumptions",[]):
        for clause in re.split(r"[。；;\n]",normalize("NFKC",text)):
            if not re.search(cable,clause) or "包胶" not in clause:
                continue
            if not names(clause):
                return False
            pairs=re.findall(r"包胶\s*(?:按|为|尺寸|截面|外形|[:=])?\s*(?:宽\s*)?(\d+(?:\.\d+)?)"
                             r"\s*(?:mm|毫米)?\s*(?:[、,×x*]?\s*高|[x×*])\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)",clause,re.I)
            if len(pairs)!=1 or clause.count("包胶")!=1:
                return False
            sizes.append(list(map(float,pairs[0])))
    if sizes:
        return all(size==section for size in sizes)
    for r in reversed(report.get("requirements",[])):
        for sentence in reversed(re.split(r"[。；;\n]",normalize("NFKC",r.get("text","")))):
            if not re.search(cable,sentence) or not re.search("插头|包胶",sentence):
                continue
            return bool(m1_passage.requested(sentence)==section and any(
                names(c) and m1_passage._section(c)==section for c in sentence.split(",")))
    return False


def _endpoints(evidence):
    """Retain ambiguity when a named device connector cannot be parsed."""
    ends=set()
    for quote in evidence.get("quotes",[]):
        pair=re.split("[:=]",normalize("NFKC",quote),maxsplit=1)
        if len(pair)!=2:
            continue
        label,value=pair
        if m2_usb._key(label) in m2_usb._DEVICE|m2_usb._PAIR:
            ends.add((m2_usb.rating(label,value) or {}).get("value"))
    return ends


def compatible(current,entry,ctx):
    """A smaller overmold cannot compensate for a different plug or a charging lead."""
    from . import m2_visual_assessment
    target=set((ctx.get("usb_link") or {}).get("targets",[])) or _endpoints(current)
    if len(target)!=1 or None in target or _endpoints(entry)!=target:
        return False
    claims=m2_visual_assessment._section(entry,ctx)[0].get("data",[])
    if not claims or any(not fact or fact.get("value") is not True for _,_,fact in claims):
        return False
    return not any(re.search(r"仅充电|只能充电|不支持数据传输|不能传数据|charge[ -]?only",q,re.I)
                   for q in entry["quotes"])


def bind(report,items):
    """Use a verified build, a unique control board and its single matching cable."""
    if not report.get("passage_checks"):
        return
    from . import m1_integration, m6_passage_guide
    integration=report.get("integration") or {}
    assembly=(report.get("motion") or {}).get("source_sha256")
    if (not assembly or not report.get("project") or integration.get("project")!=report["project"]
            or integration.get("revision")!=report.get("revision")
            or integration.get("reserve_assembly_sha256",assembly)!=assembly
            or integration.get("bill_hash")!=m1_integration._bill_hash(items)):
        return
    design={**report["design"],"layout":integration.get("layout")}
    matches=[(i,s) for i,s in enumerate(items,1) if m2_usb._cable(s)]
    if len(matches)!=1:
        return
    line,item=matches[0]
    board=(m2_usb.link(item,items,design) or {}).get("board")
    if not board or sum(s.get("part")==board for s in items)!=1:
        return
    try:
        rows=[r for r in m6_passage_guide.records(report,assembly) if r["part"]==board]
        if len(rows)!=1 or rows[0]["status"]!="pass":
            return
        row=rows[0]
        # Only nearest witnesses and contacts are retained in the compact
        # report. The completed check binds the full set of screened parts.
        checked=next(c["parts"] for c in report["checks"] if c["id"]=="passage/"+row["id"])
        if (not row.get("nearest_parts") or sorted(checked)!=sorted(p["id"] for p in design["parts"])
                or not _names_cable(report,line,row["section_mm"])):
            return
    except (KeyError,TypeError,ValueError,StopIteration,ArithmeticError):
        return
    return dict(board=board,line=line,revision=row["revision"],section_mm=row["section_mm"],
                clearance_mm=row["nearest_other_mm"],reference_only=row["reference_only"],
                basis=digest([report["project"],integration["bill_hash"],row]))


def reference(ctx):
    if target:=ctx.get("plug_trial"):
        w,h=target["section_mm"]
        return (f"板端插头包胶按宽 {w:g} × 高 {h:g} mm 同轴直插试排，最小净距 {target['clearance_mm']:.5g} mm。"
                "请查所选款的板端包胶宽、高和伸入长度。试排尺寸只作选款参考。")


def _dimension(values):
    return (isinstance(values,(list,tuple)) and len(values)==2
            and all(type(v) in (int,float) and math.isfinite(v) and 0<v<=10000 for v in values))


def _margin(trial,size):
    # Every point of the enlarged swept prism is within 'growth' of a point
    # in the tested prism. Distance to the union of other parts is 1-Lipschitz.
    # Shrinking one axis cannot buy space for the other. No free rotation.
    growth=math.hypot(*(max(0,a-b)/2 for a,b in zip(size,trial["section_mm"])))
    raw=trial["clearance_mm"]-growth
    return max(0,math.floor(raw*1000)/1000)


def review(evidence,ctx,facts=()):
    trial=ctx.get("plug_trial")
    if not trial:
        return
    seen={}
    for fact in facts:
        if (fact.get("key")=="plug_overmold" and fact.get("kind")=="plug_section" and
                fact.get("unit")=="mm" and _dimension(fact.get("value"))):
            kind=("manufacturer" if fact.get("version") else "measurement") if fact.get("authoritative") else "merchant"
            seen.setdefault(tuple(fact["value"]),set()).add(kind)
    for quote in (evidence or {}).get("quotes",[]):
        if (r:=fields.from_line(quote)) and _dimension(r["value"]):
            seen.setdefault(tuple(r["value"]),set()).add("merchant")
    if len(seen)>1:
        return dict(area="plug",status="check",basis="conflict",signals=[],
                    summary="板端包胶宽高的来源不一致。先核对款式和尺寸图，暂不据此改图。")
    if not seen:
        return dict(area="plug",status="check",basis="pending",signals=[],
                    summary="缺少设备端插头包胶宽高。请查对应款尺寸图，不能用开口尺寸、线径或金属头尺寸代替。")
    size,kinds=next(iter(seen.items()))
    basis=next(k for k in ("measurement","manufacturer","merchant") if k in kinds)
    label={"measurement":"实测","manufacturer":"厂家标注","merchant":"商家标注"}[basis]
    margin=_margin(trial,size)
    w,h=trial["section_mm"]
    summary=(f"{label}的板端包胶为 {size[0]:g} × {size[1]:g} mm。本版按 {w:g} × {h:g} mm 试排。")
    if margin>1e-6:
        status="check"
        summary+=f"假设同轴同向直插，与周边的净距估计至少 {margin:.6g} mm。仍要核对插合深度、偏心和公差。"
    else:
        status="resize"
        summary+="原试排不能保证这款有余量。优先比较包胶更小的款式，或按实际宽高重新试排，尚不能判定干涉。"
    signal=dict(kind="plug_overmold",status=status,width_mm=size[0],height_mm=size[1],
                trial_width_mm=w,trial_height_mm=h,revision=trial["revision"],controller=trial["board"])
    if status=="check":
        signal["clearance_lower_bound_mm"]=margin
    return dict(area="plug",status=status,basis=basis,summary=summary,signals=[signal])


def gap(result):
    if result["basis"]=="conflict":
        return "板端插头包胶宽高的来源冲突"
    if result["status"]=="resize":
        return "按同款板端包胶宽高重新试排直插通道"
    if result["basis"] in ("merchant","pending"):
        return "同款设备端插头包胶宽高图纸或实测"
    return "实际下载口位置、插头偏心与插合深度"
