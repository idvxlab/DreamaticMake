"""Read-back predicates for relative placement. No inference of retention or motion."""
import math
import re

from .m1_rules import EPS_MM, number, side_requirements
from .planner import TEXT, array, obj

NUM = {"type":"number"}
_SIDES=("side_gap","side_min")
SCHEMA = array(obj({"kind":{"type":"string","enum":["gap","face","hole_pattern","shaft_fit",*_SIDES]},
                    "a":TEXT,"b":TEXT,"axis":{"type":"string","enum":["x","y","z"]},
                    "diameter_a":NUM,"diameter_b":NUM,"count":{"type":"integer"},"value":NUM}))
GUIDE = """
mates 是从设计推导并独立反读的装配关系，区别于用户硬条件 rules。a、b 均为零件 ID，axis 是世界轴。
gap 核实两件真实最近距离等于 value 毫米，接触用 0。face 核实 a 的正向极端平面与 b 的负向极端平面沿 axis 的间距等于 value；
都要相对的平面法向。接触还需 gap=0。以上两类无关直径填0，count填0。非极端支承面不要用 face。
每侧或单边间隙须用 side_gap（逐侧等值）或 side_min（逐侧至少），不能写成整件 clearance 或 gap。a 是插入件，b 是槽或接纳件，axis 是世界坐标插入轴，count=2 表示至少核对一对相反侧面，四周配合填4，value 为单侧毫米数，两个直径填0。适用于沿世界轴的直边平面，按 STEP 实际相向侧壁和共同嵌入区逐侧核对。止挡肩面允许接触，贴合另用 gap=0。明确的整件最小净距仍须单列 rules.clearance。
hole_pattern 核实沿 axis 方向两件指定直径的全部内孔圆柱面数均为 count 且一对一同轴；shaft_fit 核实 a 的指定外轴与 b 的指定内孔同轴且沿轴有重叠，孔径不小于轴径。填实测或设计 diameter_a、diameter_b、count，value=0。两者都应明确圆柱轴方向。
一根连续轴穿同一件的多个分离同轴支耳时，shaft_fit 的 count 填所有孔段数。每个孔段均须同轴、孔径足够并与轴有效重合，不能忽略某个支耳。同件同轴出现多段相同直径的外圆时，只有唯一连续段完整穿过至少两个不同对件的全部指定孔，其他段完全分离，才可定位该段。不得为消除歧义微调无关尺寸、删除配合关系或改动采购件外形。
对外部资产装配，每件至少声明一条真实可验证的定位关系。要求孔组/轴配合时需给对应专门关系，不能用零干涉替代。每轮给完整 mates，空数组沿用旧关系。确需替换已有定位关系时，mate_change 逐字引用用户本轮更改该关系的原话，否则填空。
"""


def inherit(parts, original, prior, supplied, request, authorization="", manual=False):
    """Keep all previous independent relationships unless an explicit edit replaces them."""
    mates = list(supplied or prior.get("mates",[]))
    before = {p["id"]:p["code"] for p in original.get("parts",[])}
    after = {p["id"]:p["code"] for p in parts}
    lines=request.split("\n")
    # A clarification can precede the first successful draft. Re-read the last
    # actual side requirement, while accepting changes only from the latest turn.
    required=next((items for line in reversed(lines) if (items:=side_requirements(line))),[])
    allowed = manual or (authorization and authorization in lines[-1] and
              re.search(r"换|取消|拆除|去掉|不再|改|调整|change|replace|remove",authorization,re.I) and
              re.search(r"孔|轴|贴合|间隙|侧隙|每侧|每边|单边|单侧|四周|净距|接触|定位|安装|装配|配合|间距|mate|fit|gap|alignment|hole",authorization,re.I))
    replacement=side_requirements(authorization) if allowed and authorization else []
    def matches(m,requirement):
        value,kind,count=requirement
        return (m["kind"]==kind and m["count"]>=count and abs(number(m["value"])-value)<=EPS_MM)
    for old in original.get("mates",[]):
        if old in mates:
            continue
        pair = {old["a"],old["b"]}
        if old["kind"] in _SIDES and not manual:
            # A change of shaft, colour, asset or another mate cannot loosen a
            # previously checked fit. Require a replacement for the same pair.
            if allowed and any(matches(m,req) and m["a"]==old["a"] and m["b"]==old["b"]
                               and m["count"]>=old["count"] for req in replacement
                               for m in mates):
                continue
        elif allowed and (manual or not replacement):
            continue
        elif any(before.get(pid,"").startswith("asset:") and after.get(pid,"").startswith("asset:")
                 and before[pid]!=after[pid] for pid in pair):
            if any(m["kind"]==old["kind"] and {m["a"],m["b"]}==pair for m in mates):
                continue
        mates.append(old)
    validate_mates(parts,mates)
    for req in required:
        if not any(matches(m,req) for m in mates):
            raise ValueError(f"每侧 {req[0]:g} mm 需要 {req[1]} 装配关系，填插入件 a、接纳件 b、插入轴和至少 {req[2]} 个侧面")
    return mates


def validate_mates(parts, mates):
    if not isinstance(mates,list) or len(mates)>96:
        raise ValueError("装配关系须为最多 96 项的数组")
    ids = {p["id"] for p in parts}
    covered = set()
    for m in mates:
        a,b = m["a"],m["b"]
        if a not in ids or b not in ids or a==b or m["axis"] not in ("x","y","z"):
            raise ValueError("装配关系需要两个不同的零件 ID 与有效方向")
        if m["kind"] in ("hole_pattern","shaft_fit"):
            if (type(m["count"]) is not int or not 1<=m["count"]<=512 or
                    min(number(m["diameter_a"]),number(m["diameter_b"]))<=0):
                raise ValueError("定位圆柱必须给出正直径和数量")
        elif m["kind"] in _SIDES:
            if type(m["count"]) is not int or m["count"] not in (2,4) or number(m["value"])<0:
                raise ValueError("单侧间隙须指定 2 或 4 个侧面及非负毫米值")
        elif m["kind"] not in ("face","gap") or number(m["value"])<0:
            raise ValueError("安装间距须为非负有限数")
        covered.update((a,b))
    missing = [p["id"] for p in parts if p["code"].startswith("asset:") and p["id"] not in covered]
    if len(ids)>1 and missing:
        raise ValueError("缺少外部件的装配定位判据 mates："+"、".join(missing))
    return mates


def _section_proof(group,parts):
    """Resolve a repeated OD only from full engagement with independent bores."""
    m=group[0][1]
    axis=m["axis"]
    k="xyz".index(axis)
    def matches(pid,d,inside):
        body=parts[pid]
        walls=body.get("cylinders",[])+body.get("cylindrical_bands",[])
        return [(i,c) for i,c in enumerate(walls) if c["axis"]==axis and
                c["internal"] is inside and abs(number(c["diameter"])-d)<=EPS_MM]
    def span(c):
        mid=number(c["center"][k])
        half=number(c["length"])/2
        return [mid-half,mid+half]
    shafts=matches(m["a"],m["diameter_a"],False)
    if not 2<=len(shafts)<=512:
        return
    holes=[]
    for _,mate in group:
        bores=matches(mate["b"],mate["diameter_b"],True)
        if len(bores)!=1:
            return
        holes.append(bores[0][1])
    for _,c in shafts+list(enumerate(holes)):
        if (len(c["center"])!=3 or number(c["length"])<=EPS_MM or number(c["diameter"])<=0 or
                "direction" in c and (len(c["direction"])!=3 or
                    any(abs(abs(number(v))-(j==k))>EPS_MM for j,v in enumerate(c["direction"])))):
            return
        if math.hypot(*(number(c["center"][j])-number(holes[0]["center"][j])
                        for j in range(3) if j!=k))>EPS_MM:
            return
    bores=[span(c) for c in holes]
    start=min(lo for lo,_ in bores)
    end=max(hi for _,hi in bores)
    ranges=[(i,span(c)) for i,c in shafts]
    chosen=[(i,bounds) for i,bounds in ranges if bounds[0]<=start+EPS_MM and bounds[1]>=end-EPS_MM]
    if len(chosen)!=1:
        return
    index,(lo,hi)=chosen[0]
    if any(i!=index and not (b<min(lo,start)-EPS_MM or a>max(hi,end)+EPS_MM)
           for i,(a,b) in ranges):
        return
    surface=dict(shafts)[index]
    if any(c["diameter"]+EPS_MM<surface["diameter"] or
           math.hypot(*(c["center"][j]-surface["center"][j] for j in range(3) if j!=k))>EPS_MM
           for c in holes):
        return
    return dict(surface=index,axis=axis,axial_range=[lo,hi],other_ranges=[
        dict(surface=i,axial_range=bounds) for i,bounds in ranges if i!=index],
        mates=[i for i,_ in group],peers=[v["b"] for _,v in group],bore_ranges=bores)


def shared_sections(mates,parts):
    groups={}
    for i,m in enumerate(mates):
        if m["kind"]=="shaft_fit":
            groups.setdefault((m["a"],m["axis"],m["diameter_a"]),[]).append((i,m))
    result={}
    for group in groups.values():
        if (len(group)<2 or len({m["b"] for _,m in group})!=len(group) or
                any(type(m["count"]) is not int or m["count"]!=1 for _,m in group)):
            continue
        proof=_section_proof(group,parts)
        if proof:
            result.update((i,proof) for i,_ in group)
    return result


def section_body(body,proof):
    if not proof:
        return body
    walls=body.get("cylinders",[])+body.get("cylindrical_bands",[])
    return dict(body,cylinders=[walls[proof["surface"]]],cylindrical_bands=[])


def _align(a,b,m):
    axis = m["axis"]
    k = "xyz".index(axis)
    shaft = m["kind"]=="shaft_fit"
    def select(part, diameter, internal):
        walls = part.get("cylinders",[])
        if shaft:
            walls = walls + part.get("cylindrical_bands",[])
        return [c for c in walls if c["axis"]==axis and c["internal"]==internal
                and abs(c["diameter"]-diameter)<=EPS_MM]
    left = select(a,m["diameter_a"],not shaft)
    right = select(b,m["diameter_b"],True)
    feature = "完整圆周直段" if shaft else "完整圆柱面"
    detail = f"沿 {axis.upper()}，直径 {m['diameter_a']:g}/{m['diameter_b']:g} mm，要求 {m['count']} 对，读到 {len(left)}/{len(right)} 个{feature}"
    if shaft and len(left)==1 and len(right)==m["count"]>1:
        # A single *continuous* pin can engage several disjoint coaxial ears.
        # Reject coincident duplicates, interrupted bands, and any missed bore.
        pin=left[0]
        def extent(c):
            mid,length=number(c["center"][k]),number(c["length"])
            return mid-length/2,mid+length/2
        lo,hi=extent(pin)
        walls=sorted(right,key=extent)
        errors=[]
        depths=[]
        last=None
        for hole in walls:
            a0,b0=extent(hole)
            if last is not None and a0-last<=EPS_MM:
                return False,None,detail+"。同轴孔段必须沿轴向分离，不能重复计数。"
            last=b0
            errors.append(math.hypot(*(number(pin["center"][j])-number(hole["center"][j])
                                       for j in range(3) if j!=k)))
            depths.append(min(hi,b0)-max(lo,a0))
            if (errors[-1]>EPS_MM or depths[-1]<=EPS_MM or
                    number(hole["diameter"])+EPS_MM<number(pin["diameter"])):
                return False,max(errors),detail+"。连续轴与各孔须同轴、逐段有轴向重合且孔径不小于轴径。"
        return True,max(errors),detail+f"。一根连续轴，逐段重合长度 {', '.join(f'{v:g}' for v in depths)} mm。未证明夹持、防脱或转动性能。"
    if len(left)!=m["count"] or len(right)!=m["count"]:
        return False,None,detail
    diffs, reaches = [], []
    for x in left:
        def deviation(y):
            return math.hypot(*(x["center"][j]-y["center"][j] for j in range(3) if j!=k))
        y = min(right,key=deviation)
        diffs.append(deviation(y))
        # No picking the best subset or counting one axis for several holes.
        if sum(deviation(c)<=EPS_MM for c in right)!=1:
            return False,max(diffs),detail+"。无唯一同轴配对，检查所有定位孔中心。"
        right.remove(y)
        if shaft:
            reach = min(x["length"],y["length"],
                        (x["length"]+y["length"])/2-abs(x["center"][k]-y["center"][k]))
            if reach<=EPS_MM or y["diameter"]+EPS_MM<x["diameter"]:
                return False,max(diffs),detail+"。轴向无有效重合或孔径小于轴。"
            reaches.append(reach)
    if reaches:
        detail += f"，最小轴向重合 {min(reaches):g} mm（不计局部凸出）"
    return True,max(diffs),detail+"。逐轴偏差均 ≤ 0.00001 mm，未检查贯通、固定及旋转。"


def _opposed(a,b,k,along):
    """Read two opposing clearances on the same section, never two unrelated faces.

    STEP windows are disjoint rectangles in the two coordinates orthogonal to
    each face normal. Within each cell below, all visible faces are constant.
    """
    windows=[]
    for owner,part in enumerate((a,b)):
        for face in part.get("planes",[]):
            if face["axis"]!="xyz"[k]:
                continue
            pos=number(face["center"][k])
            direction=number(face["normal"][k])
            if not math.isclose(abs(direction),1,abs_tol=1e-8):
                continue
            for cell in face.get("windows") or ():
                first,second=cell[:2],cell[2:]
                if along!=min(i for i in range(3) if i!=k):
                    first,second=second,first
                windows.append((*first,*second,owner,pos,direction))
    if len(windows)>1024:
        raise ValueError("相向侧面过多，超出侧隙读回上限")
    intervals=sorted({value for cell in windows for value in cell[:2]})
    result=[]
    work=0
    for start,end in zip(intervals,intervals[1:]):
        if end-start<=EPS_MM:
            continue
        active=[cell for cell in windows if cell[0]<(start+end)/2<cell[1]]
        cuts=sorted({value for cell in active for value in cell[2:4]})
        work+=len(cuts)*len(active)
        if work>500000:
            raise ValueError("局部侧隙的截面过多，请简化并重新验证")
        for low,high in zip(cuts,cuts[1:]):
            if high-low<=EPS_MM:
                continue
            insert,host=[],[]
            for _,_,u,v,owner,pos,direction in active:
                if u<(low+high)/2<v:
                    (host if owner else insert).append((pos,direction))
            if len(insert)<2 or len(host)<2:
                continue
            left,ln=min(insert)
            right,rn=max(insert)
            if right-left<=EPS_MM or ln>=0 or rn<=0:
                continue
            # The first wall encountered on each side must face the insert.
            # Do not search past the nearest wall for a more convenient value.
            lo=max((x for x in host if x[0]<=left+EPS_MM),default=None)
            hi=min((x for x in host if x[0]>=right-EPS_MM),default=None)
            if lo and hi and lo[1]>0 and hi[1]<0:
                result.append((start,end,max(0,left-lo[0]),max(0,hi[0]-right)))
    return result


def _sides(a,b,m):
    axis=m["axis"]
    k="xyz".index(axis)
    cross=[i for i in range(3) if i!=k]
    detail=f"插入轴 {axis.upper()}，要求至少 {m['count']} 个侧面，每侧{'至少' if m['kind']=='side_min' else '等于'} {m['value']:g} mm。"
    if any(p.get("side_profile_version")!=1 for p in (a,b)):
        return False,None,detail+"缺少本版侧面轮廓，请重新反读总装 STEP。",[]
    if _opposed(a,b,k,cross[0]):
        return False,None,detail+"沿所填插入轴也有相向封挡，请复核装入方向和结构。",[]
    groups=[]
    evidence=[]
    values=[]
    for j in cross:
        sections=_opposed(a,b,j,k)
        if not sections:
            continue
        groups.append(sections)
        for sign,index in (("-",2),("+",3)):
            gaps=[r[index] for r in sections]
            values.extend(gaps)
            evidence.append({"side":sign+"XYZ"[j],"min_mm":round(min(gaps),7),"max_mm":round(max(gaps),7),
                             "sections":len(sections)})
    detail+="；".join(f"{e['side']} {e['min_mm']:g}"+(f"–{e['max_mm']:g}" if e['max_mm']!=e['min_mm'] else "")+" mm"
                     for e in evidence)
    if len(evidence)<m["count"]:
        return False,None,detail+"。未读到足够的相向直边平面或共同嵌入区，不能用整件距离代替。",evidence
    if len(groups)==2:
        left=sorted(set(r[:2] for r in groups[0]))
        right=sorted(set(r[:2] for r in groups[1]))
        i=j=0
        while i<len(left) and j<len(right):
            if min(left[i][1],right[j][1])-max(left[i][0],right[j][0])>EPS_MM:
                break
            if left[i][1]<right[j][1]:
                i+=1
            else:
                j+=1
        else:
            return False,None,detail+"。各侧面没有共同的轴向嵌入区。",evidence
    expected=m["value"]
    if m["kind"]=="side_min":
        value=min(values)
        passed=value+EPS_MM>=expected
    else:
        value=max(values,key=lambda gap:abs(gap-expected))
        passed=abs(value-expected)<=EPS_MM
    detail+="。仅核对轴向直边平面的实际重合区域，不证明整条装入路径或非平面表面。"
    return passed,value,detail,evidence


def verify(design, data):
    parts = data["parts"]
    result = []
    mates=validate_mates(design["parts"],design.get("mates",[]))
    sections=shared_sections(mates,parts)
    for i,m in enumerate(mates):
        kind,a,b = m["kind"],m["a"],m["b"]
        label = {"gap":"最近距离","face":"相对安装平面间距","hole_pattern":"全孔组同轴偏差","shaft_fit":"轴孔同轴偏差",
                 "side_gap":"逐侧配合间隙","side_min":"逐侧最小间隙"}[kind]
        first,second = parts[a],parts[b]
        if kind in ("hole_pattern","shaft_fit"):
            passed,value,detail = _align(section_body(first,sections.get(i)),second,m)
            if i in sections:
                proof=sections[i]
                lo,hi=proof["axial_range"]
                detail+=f" 共 {1+len(proof['other_ranges'])} 段同径外圆，只有 {lo:g} 至 {hi:g} mm 段完整覆盖 {'、'.join(proof['peers'])} 的配合孔。"
        elif kind in _SIDES:
            passed,value,detail,evidence = _sides(first,second,m)
        else:
            value = next(p["clearance"] for p in data["pairs"] if {p["a"],p["b"]}=={a,b})
            detail = f"要求 {m['value']:g} mm，测量容差 {EPS_MM:g} mm"
            if kind=="face":
                k = "xyz".index(m["axis"])
                value = second["min"][k]-first["max"][k]
                for part,sign,extreme in [(first,1,"max"),(second,-1,"min")]:
                    if not any(abs(f["center"][k]-part[extreme][k])<=EPS_MM and
                               abs(f["normal"][k]-sign)<1e-8 for f in part.get("planes",[])):
                        value = None
                        detail += "。未读到指定方向相对的极端安装平面。"
                detail += "。核对平面位置，不证明接触面积。"
            passed = value is not None and abs(number(value)-m["value"])<=EPS_MM
            if kind=="face" and abs(m["value"])<=EPS_MM:
                distance = next(p["clearance"] for p in data["pairs"] if {p["a"],p["b"]}=={a,b})
                passed = passed and abs(number(distance))<=EPS_MM
                detail += f"接触条件须另满足最近距离为零，实际为 {distance:g} mm。"
        result.append({"id":f"mate/{i}/{kind}/{a}/{b}","name":f"{a} ↔ {b} {label}",
                       "value":None if value is None else round(value,7),"unit":"mm","tolerance":EPS_MM,
                       "detail":detail,"status":"pass" if passed else "fail","parts":[a,b]})
        if kind in _SIDES:
            result[-1]["sides"]=evidence
        if i in sections:
            result[-1]["shared_section"]=sections[i]
    return result
