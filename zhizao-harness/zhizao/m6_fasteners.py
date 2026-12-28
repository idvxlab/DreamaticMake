"""Per-hole stack-up and tool evidence from one reloaded assembly.

The purchase list supplies counts, never inferred dimensions. A pair of
coaxial cylinders is not by itself a declaration that a screw belongs there.
"""
from __future__ import annotations

from collections import defaultdict
from html import escape
import math
from pathlib import Path
import re

from .m1_rules import EPS_MM as EPS
from .m6_types import check, file_hash, ident, label, num, obj, seq


PROMPT = """
有成组配合孔时，在 systems.fasteners 按每个 hole_pattern 给一项。mate 是整个 mates 的从 0 起序号，
head 是螺钉头所在的零件 ID，kind 为 self_tap（自攻）、threaded（已有内螺纹）或 bolt_nut（穿栓配螺母）。
line 对应本版采购清单从 1 起的行号，name 照抄该行物料名，每孔一颗或一套，跨孔组合并计数。勿用包装数代替用量。
给 diameter_mm、length_mm（头下长度）、head_diameter_mm、head_height_mm、head_tool（工具类型和规格）、
note（从哪面穿、先装什么再紧固、拆卸和防松要求）。螺母另给 nut_thickness_mm 和 nut_tool（反扭工具及规格），
有垫片给 washer_mm 总厚；自攻或内螺纹给 min_engagement_mm 最少有效咬入，已有螺纹另给 thread_start_mm 入口到首牙的距离。
在 motion.tools 给每孔头侧沿轴向外的操作空间，配螺母时还须给背侧反扭路径。工具从孔口或沉孔台阶起，
against 要包含对件和当时已装的相关障碍件，须在同一装配状态可操作。侧夹或机外预装另写明，不能当作已验证。
逐孔检查头侧的平面承托范围。声明头径的圆环投影应落在承面内，勿让螺钉头悬出薄耳、跨槽或压到邻孔。
直接购买小头螺钉时，可在同一采购行的 user/design 规格中明确头径上下限和头高上限。模型按头径及头高各自最大值核对，最小头径仍须盖住孔口。选型要求不证明有现货。
孔位另有用途则只给 {"mate":0,"kind":"other","note":"实际用途和固定方式"}。
规格取自本版工程设计或具体款式证据，缺失就留待核实，勿根据搜索标题、单侧工具通过或孔径猜出实物参数。
"""

_KINDS={"self_tap":"自攻螺钉","threaded":"螺纹连接","bolt_nut":"螺栓与螺母","other":"其他用途"}
_DIMENSIONS=("diameter_mm","length_mm","head_diameter_mm","head_height_mm","nut_thickness_mm",
             "min_engagement_mm","washer_mm","thread_start_mm")


def _declarations(design, mates):
    rows=(design.get("systems") or {}).get("fasteners",[])
    result={}
    for r in seq(rows,96,"fasteners 紧固件"):
        obj(r,"mate kind head line name head_tool nut_tool note "+" ".join(_DIMENSIONS),"紧固件")
        i=num(r.get("mate"),"紧固件 mate 序号",0,len(mates)-1,integer=True)
        if i in result or mates[i]["kind"]!="hole_pattern":
            raise ValueError("每项紧固件须唯一引用一个 hole_pattern 配对序号")
        kind=r.get("kind")
        if not isinstance(kind,str) or kind not in _KINDS:
            raise ValueError("紧固件类型须为 self_tap、threaded、bolt_nut 或 other")
        if kind=="other":
            obj(r,"mate kind note","其他孔用途")
            label(r.get("note"),360)
        else:
            if ident(r.get("head")) not in (mates[i]["a"],mates[i]["b"]):
                raise ValueError("头侧零件必须是配对孔的其中一件")
            if "line" in r:
                num(r["line"],"采购行号",1,10000,integer=True)
            for key in ("name","head_tool","nut_tool","note"):
                if key in r:
                    label(r[key],360 if key=="note" else 180)
            for key in _DIMENSIONS:
                if key in r:
                    num(r[key],"紧固件 "+key,0 if key in ("washer_mm","thread_start_mm") else .001,10000)
            if kind!="bolt_nut" and ("nut_tool" in r or "nut_thickness_mm" in r):
                raise ValueError("只有穿栓配螺母可给螺母尺寸和反扭工具")
            if kind!="threaded" and "thread_start_mm" in r:
                raise ValueError("首牙距离只用于已有内螺纹")
        result[i]=r
    return result


_BASIS={"design":"设计要求","user":"用户要求","assumption":"设计假设"}


def _bom_dimensions(item,row):
    """Only explicit scalar specs. No titles, selling copy, queries or default sizes."""
    from .m2_processing import stock_specs
    keys={"公称直径":"diameter_mm","直径":"diameter_mm","杆径":"diameter_mm",
          "头下长度":"length_mm","螺杆长度":"length_mm","长度":"length_mm",
          "螺钉长度":"length_mm","螺栓长度":"length_mm","螺母厚度":"nut_thickness_mm"}
    for prefix in ("","螺钉","螺栓"):
        keys.update({prefix+k:"head_diameter_mm" for k in ("头径","头部直径","头直径","头部外径")})
        keys.update({prefix+k:"head_height_mm" for k in ("头高","头部高度","头高度")})
    errors,issues,nominals=[],[],[]
    for s in stock_specs(item):
        basis=s.get("basis")
        if basis not in _BASIS:
            continue
        for text in re.split("[，、,；;。]",s.get("value","")):
            match=re.fullmatch(r"([\u4e00-\u9fff]+)\s*[=:：]?\s*([0-9]{1,5}(?:\.[0-9]{1,6})?)\s*(?:mm|毫米)",
                               text.strip(),re.I)
            if not match or not (key:=keys.get(match[1])):
                continue
            mm=float(match[2])
            nominals.append({"field":key,"name":match[1],"mm":mm,"basis":basis})
            if key in row and abs(mm-row[key])>EPS:
                target=errors if basis in ("user","design") else issues
                target.append(f"清单{_BASIS[basis]}的{match[1]} {mm:g} mm 与声明的 {row[key]:g} mm 不一致")
    return errors,issues,nominals


def _head_advice(item,row,nominals):
    """A discrepancy prompts editing the bill, never a claim about a product."""
    observed=[(s["field"],s["mm"]) for s in nominals if s["basis"]=="assumption"]
    # Only direct trial instructions or standalone labelled specifications.
    # Stock before an explicitly declared finishing operation is a separate size.
    for clause in re.split(r"[。；;\n]",item.get("detail","")):
        if re.search(r"以前|原先|原来|旧|历史|不|勿|禁止|切忌|取消|曾经|拒绝|改为|实测|卖家|厂家|示例|毛坯|加工前",clause):
            continue
        size=(r"(?:螺钉)?(?:头径|头部直径|头直径|头部外径)\s*[=：:]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)"
              r"(?:[、，,]\s*(?:头部高度|头高|高)\s*[=：:]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米))?")
        match=(re.fullmatch(r"[^。；;]{0,36}按"+size+r"\s*试配(?:[，,].*)?",clause.strip(),re.I)
               or re.fullmatch(size,clause.strip(),re.I))
        if not match:
            continue
        observed.append(("head_diameter_mm",float(match[1])))
        if match[2]:
            observed.append(("head_height_mm",float(match[2])))
    names={"head_diameter_mm":"头径","head_height_mm":"头高"}
    return [f"清单试选{names[k]} {v:g} mm 与装配声明 {row[k]:g} mm 不一致" for k,v in dict.fromkeys(observed)
            if k in names and k in row and abs(row[k]-v)>EPS]


def _bom(rows,mates,work):
    """Count identical requirements across joints, never across package sizes."""
    lines=(work or {}).get("source_items") or []
    used=defaultdict(list)
    for i,r in rows.items():
        if r["kind"]!="other":
            used[r.get("line")].append(i)
    out={}
    for n,indices in used.items():
        need=sum(mates[i]["count"] for i in indices)
        item=lines[n-1] if n and n<=len(lines) else {}
        quantity=str(item.get("quantity","")).strip()
        m=re.fullmatch(r"([0-9]{1,7})\s*(?:颗|根|套|个|枚|件|只|支|pcs?)?",quantity,re.I)
        count=int(m[1]) if m else None
        bound=bool(item.get("name")) and all(rows[i].get("name")==item["name"] for i in indices)
        conflict=any(len({rows[i][k] for i in indices if k in rows[i]})>1
                     for k in ("kind","length_mm","diameter_mm","nut_thickness_mm","head_diameter_mm","head_height_mm"))
        for i in indices:
            errors,issues,nominals=_bom_dimensions(item,rows[i]) if bound else ([],[],[])
            out[i]={"bound":bound,"needed":need if n else None,"count":count if bound else None,
                    "conflict":bound and conflict,"errors":errors,"issues":issues,"nominals":nominals}
            if bound and (conflicts:=_head_advice(item,rows[i],nominals)):
                out[i]["head_conflicts"]=conflicts
                issues.extend(conflicts)
    return out


def _offset(c,d,k):
    return math.hypot(*(c[j]-d[j] for j in range(3) if j!=k))


def _profile(anchor,walls,k):
    """Connected full cylindrical bands only. A gap is never a bore extension."""
    def span(c):
        return (c["center"][k]-c["length"]/2,c["center"][k]+c["length"]/2,c["diameter"])
    stack=[span(anchor)]
    others=[span(c) for c in walls if c is not anchor and _offset(c["center"],anchor["center"],k)<=EPS]
    while others:
        neighbors=[s for s in others if abs(s[1]-stack[0][0])<=EPS or abs(s[0]-stack[-1][1])<=EPS]
        if not neighbors:
            break
        for s in neighbors:
            stack.append(s)
            others.remove(s)
        stack.sort()
    if any(abs(a[1]-b[0])>EPS for a,b in zip(stack,stack[1:])):
        return None
    return stack


def bore_pairs(m,measured):
    k="xyz".index(m["axis"])
    walls,anchors={},{}
    for side in ("a","b"):
        walls[side]=[c for c in measured.get(m[side],{}).get("cylinders",[])
                     if c.get("axis")==m["axis"] and c.get("internal") and c.get("length",0)>EPS]
        anchors[side]=[c for c in walls[side] if abs(c["diameter"]-m["diameter_"+side])<=EPS]
        if len(anchors[side])!=m["count"]:
            return []
    pairs=[]
    for a in anchors["a"]:
        matches=[b for b in anchors["b"] if _offset(a["center"],b["center"],k)<=EPS]
        if len(matches)!=1:
            return []
        b=matches[0]
        anchors["b"].remove(b)
        first,second=(_profile(c,walls[side],k) for side,c in (("a",a),("b",b)))
        if not first or not second:
            return []
        pairs.append((list(a["center"]),{m["a"]:first,m["b"]:second}))
    return sorted(pairs,key=lambda p:p[0])


def _receipt(stage,report):
    receipt=report.get("motion") or {}
    sequence=receipt.get("sequence") or {}
    spec=report["design"].get("motion") or {}
    path=Path(stage)/"assembly.step" if stage is not None else None
    if not (path and path.is_file() and not path.is_symlink() and receipt.get("spec")==spec
            and receipt.get("source_sha256")==file_hash(path)):
        return None,[]
    passed={c["id"] for c in receipt.get("checks",[]) if c.get("status")=="pass"}
    if sequence.get("status")!="ordered" or "motion/sequence" not in passed:
        return path,[]
    actual={p["id"]:p for p in sequence.get("paths",[])}
    result=[]
    for i,t in enumerate(spec.get("tools",[])):
        key=f"tool{i}"
        declared=actual.get(key,{})
        if ("motion/"+key not in passed or declared.get("part")!=t["part"] or
                declared.get("against")!=t["against"]):
            continue
        for group in [sequence,*sequence.get("subassemblies",[])]:
            for j,s in enumerate(group.get("steps",[]),1):
                if s["action"]!="tool" or s["part"]!=t["part"] or key not in s["paths"]:
                    continue
                installed=set(s["installed"])
                if (t["part"] not in installed or not set(t["against"])<=installed
                        or installed.intersection(declared.get("obstructed_by",[]))):
                    continue
                evidence={"path":key,"step":j,"installed":sorted(installed),"before":s.get("before",[]),
                          "diameter_mm":2*t["radius"],"length_mm":t["length"]}
                if group is not sequence:
                    if key not in group.get("local",[]) or not installed<=set(group["parts"]):
                        continue
                    evidence["subassembly"]=group["root"]
                result.append((t,evidence))
    return path,result


def _tool(tools,part,pair,center,k,sign,faces):
    for t,evidence in tools:
        if (t["part"]!=part or not pair<=set(evidence["installed"]) or
                not pair-{part}<=set(t["against"])):
            continue
        if (_offset(t["at"],center,k)<=EPS and any(abs(t["at"][k]-f)<=EPS for f in faces)
                and abs(t["axis"][k]-sign)<=EPS and math.hypot(*(t["axis"][j] for j in range(3) if j!=k))<=EPS):
            return evidence
    return None


class _Probe:
    """Read material on an axis, not just the projection of a part's box."""
    def __init__(self,path,measured):
        self.path,self.measured,self.world=path,measured,None

    def _load(self):
        if self.world is None:
            import cadquery as cq
            world={}
            for shape,name,loc,_ in cq.Assembly.load(str(self.path)):
                key=name.split("/")[-1]
                if key in world or key not in self.measured:
                    raise ValueError("总装零件 ID 不匹配")
                world[key]=shape.moved(loc)
            if world.keys()!=self.measured.keys():
                raise ValueError("总装零件不完整")
            self.world=world

    def seat(self,pid,center,k,sign,level,bore,head):
        """Bind a full circular inner rim to its actual, outward-facing STEP plane.

        The planar boundary may be a counterbore shoulder. Its edge is not
        necessarily the physical outside edge of the whole part. Never infer a
        pressure distribution or a minimum safe ligament from this projection.
        """
        import cadquery as cq
        self._load()
        at=list(center)
        at[k]=level
        point=cq.Vertex.makeVertex(*at)
        normal=[0.,0.,0.]
        normal[k]=sign
        disk=cq.Face.makeFromWires(cq.Wire.makeCircle(head/2,tuple(at),tuple(normal)))
        def rim(wire):
            return (abs(wire.Length()-math.pi*bore)<=2*math.pi*EPS and
                    all(e.geomType()=="CIRCLE" and abs(e.radius()-bore/2)<=EPS and
                        (e.arcCenter()-cq.Vector(*at)).Length<=EPS for e in wire.Edges()))
        candidates,planes=[],[]
        for f in self.world[pid].Faces():
            if (f.geomType()!="PLANE" or abs(f.Center().toTuple()[k]-level)>EPS or
                    (f.normalAt()-cq.Vector(*normal)).Length>EPS):
                continue
            planes.append(f)
            wires=f.innerWires()
            matches=[w for w in wires if rim(w)]
            if len(matches)==1:
                candidates.append((f,[w for w in wires if w is not matches[0]]))
        if len(candidates)!=1:
            raise ValueError("无法唯一对应孔口平面")
        face,neighbors=candidates[0]
        edge=face.outerWire().distance(point)
        near=min((w.distance(point) for w in neighbors),default=math.inf)
        area=face.intersect(disk).Area()
        ring=math.pi*(head**2-bore**2)/4
        tol=math.pi*head*EPS
        if (not all(map(math.isfinite,(area,edge,ring))) or ring<=tol or area<=0 or
                area>ring+tol or min(near,edge)<bore/2-EPS):
            raise ValueError("孔口与承面相交结果不确定")
        reason=None
        if area<ring-tol:
            # Split or disconnected coplanar patches may support part of the
            # disk. A boundary between two such faces is not a free edge.
            if any(other.intersect(disk).Area()>tol for other in planes if other is not face):
                raise ValueError("多个共面区域可能同时支承")
            if edge<head/2-EPS:
                reason="overhang"
            elif near<head/2-EPS:
                reason="neighbor"
            else:
                raise ValueError("承面缺口来源不确定")
        elif min(near,edge)<head/2-EPS:
            raise ValueError("最小边距与投影面积不一致")
        result={"method":"step_plane_ring","status":"pending" if reason else "pass","reason":reason,
                "center_mm":at,"bore_diameter_mm":round(bore,6),"head_diameter_mm":head,
                "edge_distance_mm":round(edge,6),"edge_land_mm":round(edge-bore/2,6),
                "edge_margin_mm":round(edge-head/2,6),"contact_area_mm2":round(area,6),
                "annulus_area_mm2":round(ring,6)}
        if math.isfinite(near):
            result["neighbor_margin_mm"]=round(near-head/2,6)
        return result

    def _hit(self,pid,point,k,sign,limit):
        from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
        from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
        self._load()
        shape=self.world[pid]
        ray=IntCurvesFace_ShapeIntersector()
        ray.Load(shape.wrapped,EPS)
        direction=[0.,0.,0.]
        direction[k]=sign
        ray.Perform(gp_Lin(gp_Pnt(*point),gp_Dir(*direction)),0.,limit)
        if not ray.IsDone():
            raise ValueError("轴线求交未完成")
        cuts=sorted([0.,limit,*[ray.WParameter(i+1) for i in range(ray.NbPnt())]])
        for lo,hi in zip(cuts,cuts[1:]):
            if hi-lo<=EPS:
                continue
            sample=point.copy()
            sample[k]+=sign*(lo+hi)/2
            if any(s.isInside(tuple(sample),EPS) for s in shape.Solids()):
                return max(0.,lo)
        return None

    def trace(self,ids,center,k,origin,sign,limit):
        """Positive AABB overlap is only a possible obstruction, never a failure."""
        point=center.copy()
        point[k]=origin
        possible=[]
        for pid in sorted(ids):
            part=self.measured.get(pid,{})
            low,high=part.get("min"),part.get("max")
            if not low or not high:
                return {"method":"unknown"}
            if any(point[j]<low[j]-EPS or point[j]>high[j]+EPS for j in range(3) if j!=k):
                continue
            a,b=sorted((sign*(low[k]-origin),sign*(high[k]-origin)))
            if b>EPS and a<limit:
                possible.append((max(a,0.),pid))
        result={"method":"step_axis","limit_mm":limit}
        if not possible:
            return {**result,"method":"box_clear"}
        if self.path:
            try:
                hits=[(v,pid) for _,pid in possible if (v:=self._hit(pid,point,k,sign,limit)) is not None]
                if hits:
                    distance,part=min(hits)
                    result.update(part=part,distance_mm=round(distance,6))
                return result
            except Exception:
                # Missing CAD runtime, unreadable geometry or a kernel error
                # must never turn a conservative warning into a rejection.
                self.path=None
        distance,part=min(possible)
        return {"method":"box_possible","part":part,"distance_mm":round(distance,6),"limit_mm":limit}


def _status(errors,issues):
    return "fail" if errors else "pending" if issues else "pass"


def _side(k,sign):
    return ("+" if sign>0 else "−")+"XYZ"[k]


def _stack(row,hole,front,back,seat,gap,k,drive,other,probe,errors,issues):
    """Spans are in signed coordinates increasing from the head toward the tip."""
    kind=row["kind"]
    d,length=row.get("diameter_mm"),row.get("length_mm")
    if not d or not length:
        issues.append("缺杆径或头下长度，不能计算咬入")
        return
    if any(d>s[2]+EPS and s[1]>seat+EPS for s in front):
        errors.append("杆径大于头侧通孔")
    if gap>EPS:
        issues.append("两件孔口之间有间隔，核对中间件、垫片和支承")
    if kind=="bolt_nut" and any(d>s[2]+EPS for s in back):
        errors.append("杆径大于螺母侧通孔")
    through=kind=="bolt_nut"
    end=back[-1][1]
    clamp=(end if through else back[0][0])-seat+row.get("washer_mm",0)
    free=length-clamp
    hole.update(clamp_mm=round(clamp,6),remaining_mm=round(free,6))
    if free<=EPS:
        errors.append("扣除夹厚后没有可用螺纹长度")
        return
    minimum=row.get("min_engagement_mm")
    if through:
        nut=row.get("nut_thickness_mm")
        if not nut:
            issues.append("螺母厚度未知，不能核实完整啮合")
        else:
            hole.update(engagement_mm=round(min(nut,free),6),projection_mm=round(free-nut,6))
            if free<nut-EPS:
                errors.append("余长不足以穿过声明的螺母厚度")
        if minimum and min(nut or free,free)<minimum-EPS:
            errors.append("螺母可用咬合长度低于设计最小值")
        return
    # A clearance lead-in on a pilot does not engage the self-tapper.
    if kind=="self_tap":
        start=next((s[0] for s in back if s[2]<d-EPS),None)
        if start is None:
            issues.append("未读到小于杆径的自攻底孔，不能确认咬入")
            return
        if any(s[0]>start+EPS and s[2]>=d-EPS for s in back):
            issues.append("底孔有中断或扩孔，须逐段复核咬入")
            return
        lead=start-back[0][0]
    else:
        lead=row.get("thread_start_mm")
        if lead is None:
            issues.append("已有内螺纹的首牙位置未声明")
    depth=end-back[0][0]
    hole.update(depth_mm=round(depth,6),depth_margin_mm=round(depth-free,6))
    if lead is not None:
        engagement=max(0,min(free,depth)-lead)
        hole.update(lead_mm=round(lead,6),engagement_mm=round(engagement,6))
        if engagement<=EPS or minimum and engagement<minimum-EPS:
            errors.append("扣除导入段后可用咬入不足")
    if not minimum:
        issues.append("最少咬入要求未声明")
    # A cylinder can terminate in free space. Reject a long screw only
    # when a solid is actually present in the projected axial overrun.
    if free>=depth-EPS:
        stop=probe.trace([other],hole["center"],k,end*drive,drive,max(.1,free-depth+.1))
        hole["tip_probe"]=stop
        if stop["method"]=="step_axis" and stop.get("distance_mm",math.inf)<free-depth-EPS:
            errors.append("螺钉尖端超出孔段并进入同版 STEP 实体，存在抵底冲突")
        else:
            issues.append("螺钉到达或超出已知孔段，须核实贯通、尖端余量和抵底风险")


def _head_seat(row,center,k,drive,segment,probe,verified,issues):
    if row.get("washer_mm",0)>0:
        reason="washer"
        issues.append("只知道垫片总厚，须核对垫片位置、内外径及实际承面")
    elif not verified or not probe.path:
        reason="unverified"
        issues.append("缺少同版 STEP 或孔组配对证据，暂不能核对螺钉头承面")
    else:
        try:
            seat=probe.seat(row["head"],center,k,-drive,segment[0]*drive,segment[2],row["head_diameter_mm"])
        except Exception:
            # Missing kernel, a non-planar seat or ambiguous topology is not
            # evidence of a physical conflict, nor of complete support.
            reason="unresolved"
            issues.append("未能从同版 STEP 唯一核实平面承托范围，须核对孔口、头型及实际承面")
        else:
            if seat["reason"]=="overhang":
                issues.append(f"螺钉头按声明头径投影超出承面外边 {-seat['edge_margin_mm']:g} mm，"
                              "不可直接试制。核对实物头型和可承托范围，调整孔位、支承或紧固方案后复查")
            elif seat["reason"]=="neighbor":
                issues.append("螺钉头按声明头径投影跨入相邻开口，不可直接试制。调整孔位或紧固方案后复查")
            return seat
    return {"method":"unverified","status":"pending","reason":reason}


def _finish_head(group,items):
    """Evaluate both extremes of a *finished* diameter on the same shoulder.

    The large end determines edge and neighbour clearance. The small end must
    still cover the throat at the very same depth, including in a counterbore.
    """
    from .m2_processing import head_diameter, finish_keys, dimensions
    bom=group["bom"]
    if not bom.get("bound"):
        return
    item=items[group["line"]-1]
    # A CAD nominal can agree with a finishing instruction without saying
    # anything about the received stock, tolerance or the as-made part.
    for field in dimensions(item):
        model=group.get(field["key"]+"_mm")
        target=field.get("nominal_mm")
        group.setdefault("finish_checks",[]).append(dict(field,modeled_mm=model))
        if target is None or model is None:
            issue=f"加工后{field['label']}缺少唯一、有依据的标称值或装配尺寸，须单独核对"
        elif abs(target-model)>EPS:
            issue=f"加工后{field['label']}标称 {target:g} mm 与模型 {model:g} mm 不一致，须复核加工要求和装配"
        else:
            continue
        group["issues"].append(issue)
        bom.setdefault("issues",[]).append(issue)
    limits=head_diameter(item)
    if not limits:
        if "head_diameter" in finish_keys(item):
            issue="加工后头径须给出唯一、明确的成品上下限及设计依据，不能从毛坯或假设推断"
            group["issues"].append(issue)
            bom.setdefault("head_conflicts",[]).append(issue)
        return
    low,high=limits["min_mm"],limits["max_mm"]
    modeled=group.get("head_diameter_mm")
    errors,issues,holes=[],[],[]
    if modeled is None:
        issues.append("缺少加工后的模型头径，须按成品上限检查")
    elif abs(modeled-high)>EPS:
        errors.append(f"加工后头径上限为 {high:g} mm，模型按 {modeled:g} mm 检查，须改用上限复核承面")
    else:
        for i,h in enumerate(group["holes"],1):
            seat=h.get("head_seat") or {}
            row={"hole":i,"upper":"pending","lower":"pending"}
            holes.append(row)
            if seat.get("method")=="step_plane_ring":
                bore=seat["bore_diameter_mm"]
                row.update(upper=seat["status"],bore_diameter_mm=bore,
                           radial_cover_mm=round((low-bore)/2,6),lower="pass" if low>bore+EPS else "fail")
            elif seat.get("reason")=="undersize":
                row["lower"]="fail"
            if row["lower"]=="fail":
                errors.append(f"孔 {i} 加工后头径下限 {low:g} mm 不能覆盖承面孔口，须调整范围或支承")
            elif row["lower"]!="pass" or row["upper"]!="pass":
                issues.append(f"孔 {i} 的加工后头径范围尚未在同一承面两端核实")
        if len(holes)!=group["count"]:
            issues.append("未能逐孔核对加工后头径范围")
    group["head_processing"]={**limits,"modeled_mm":modeled,"status":_status(errors,issues),
                              "holes":holes,"errors":errors,"issues":issues}
    group["errors"].extend(errors)
    group["issues"].extend(issues)
    if issues and not errors and not any(h.get("head_seat",{}).get("reason") in ("overhang","neighbor")
                                       for h in group["holes"]):
        bom.setdefault("head_conflicts",[]).extend(issues)


def _stock_head(group,items):
    from . import m6_stock_limits
    if not group["bom"].get("bound"):
        return
    result=m6_stock_limits.check(group,items[group["line"]-1])
    if result:
        group["stock_limits"]=result
        group["errors"].extend(result["errors"])
        group["issues"].extend(result["issues"])
        if result["issues"] and not result["errors"]:
            group["bom"].setdefault("head_conflicts",[]).extend(result["issues"])


def _hole(m,row,center,profiles,tools,probe,verified):
    k="xyz".index(m["axis"])
    head=row.get("head",m["a"])
    other=m["b"] if head==m["a"] else m["a"]
    left,right=profiles[head],profiles[other]
    errors,issues=[],[]
    hole={"center":center,"issues":issues,"errors":errors}
    if left[-1][1]<=right[0][0]+EPS:
        drive=1
    elif right[-1][1]<=left[0][0]+EPS:
        drive=-1
    else:
        issues.append("配合孔轴向重叠，无法确定夹层次序")
        return {**hole,"status":"pending"}
    def ordered(stack):
        return stack if drive==1 else [(-b,-a,d) for a,b,d in reversed(stack)]
    front,back=ordered(left),ordered(right)
    gap=back[0][0]-front[-1][1]
    center[k]=round(front[-1][1]*drive,6)
    hole["profiles"]={pid:[{"diameter_mm":round(d,6),"length_mm":round(b-a,6)} for a,b,d in stack]
                      for pid,stack in ((head,front),(other,back))}
    hole["directions"]={head:_side(k,-drive),other:_side(k,drive)}
    seat=front[0][0]
    hd,hh=row.get("head_diameter_mm"),row.get("head_height_mm")
    can_measure=True
    if row:
        if not hd or not hh:
            issues.append("缺头径或头高，须核实承压面和工具空间")
        if hd:
            shoulder=next((s for s in front if s[2]<hd-EPS),None)
            if shoulder is None:
                hole["head_seat"]=dict(method="bore_profile",reason="undersize",status="pending")
                issues.append("头径不能覆盖通孔，须补充支承或垫片尺寸")
                can_measure=False
            else:
                seat=shoulder[0]
                hole["head_seat"]=_head_seat(row,center,k,drive,shoulder,probe,verified,issues)
                recess=seat-front[0][0]
                hole["recess_mm"]=round(recess,6)
                if recess>EPS and hh and hh>recess+EPS:
                    issues.append("头高超过沉孔深度，核实突出及安装面")
        elif len(front)>1:
            issues.append("头侧有台阶，未确定实际落座面")
            can_measure=False
        if can_measure:
            _stack(row,hole,front,back,seat,gap,k,drive,other,probe,errors,issues)
        hole["insert_toward"]=_side(k,drive)
    pair={head,other}
    a=_tool(tools,head,pair,center,k,-drive,[front[0][0]*drive,seat*drive])
    b=_tool(tools,other,pair,center,k,drive,[back[-1][1]*drive])
    hole["tools"]={head:a,other:b}
    if row and not a:
        issues.append("未核实头侧同轴工具路径和装配顺序")
    if not row or row["kind"]=="bolt_nut":
        if row and not b:
            issues.append("未核实螺母侧反扭工具路径，不能以单侧检查代替")
        if a and b and a["installed"]!=b["installed"]:
            issues.append("两侧工具不在同一已装状态，须核实能否同时操作")
        # With one checked approach, inspect the opposite side in exactly
        # that assembly state. No side or fastener type is inferred from it.
        if bool(a)!=bool(b):
            known=a or b
            pid,outward,origin=(other,drive,back[-1][1]) if a else (head,-drive,front[0][0])
            trace=probe.trace(set(known["installed"])-pair,center,k,origin*drive,outward,known["length_mm"])
            hole["opposite_probe"]={**trace,"side":pid}
            if trace.get("part"):
                qualifier="轴线遇到" if trace["method"]=="step_axis" else "包围盒可能遮挡，涉及"
                issues.append(f"{pid} 侧向外 {trace['distance_mm']:g} mm 处{qualifier}{trace['part']}，若需反扭则复核侧夹或机外预装")
    if row:
        # Motion tools exclude the part they operate on. A blind cavity in
        # that part can look identical to a through hole in a cylinder list.
        for pid,outward,origin,evidence in ((head,-drive,front[0][0],a),(other,drive,back[-1][1],b)):
            if pid==other and row["kind"]!="bolt_nut" or not evidence:
                continue
            trace=probe.trace([pid],center,k,origin*drive,outward,evidence["length_mm"])
            hole.setdefault("mouth_probes",{})[pid]=trace
            if trace.get("part")==pid and trace["method"]=="step_axis" and trace["distance_mm"]<=EPS:
                errors.append(f"{pid} 外侧孔口被自身 STEP 实体封闭，复核进钉或穿出方向")
            elif trace.get("part") or trace["method"]=="unknown":
                issues.append(f"{pid} 自身可能遮挡工具，须核实孔口至操作面的空间")
    hole["status"]=_status(errors,issues)
    return hole


def evaluate(stage,report,work,checks):
    design=report["design"]
    measured=report.get("measurements",{}).get("parts",{})
    mates=design.get("mates",[])
    rows=_declarations(design,mates)
    bom=_bom(rows,mates,work)
    result={"status":"none","groups":[],"issues":[]}
    if not any(m["kind"]=="hole_pattern" for m in mates):
        return result
    path,tools=_receipt(stage,report)
    probe=_Probe(path,measured)
    verified={r["id"] for r in report.get("checks",[]) if r["status"]=="pass"}
    for i,m in enumerate(mates):
        if m["kind"]!="hole_pattern":
            continue
        row=rows.get(i,{})
        head=row.get("head")
        other=next((p for p in (m["a"],m["b"]) if p!=head),None) if head else None
        issues,errors,holes=[],[],[]
        group={**row,"mate":i,"a":m["a"],"b":m["b"],"axis":m["axis"],"count":m["count"],
               "head":head,"other":other,"line":row.get("line"),"name":row.get("name"),
               "kind":row.get("kind"),"holes":holes,"issues":issues,"errors":errors}
        result["groups"].append(group)
        if row.get("kind")=="other":
            group["status"]="none"
            continue
        if not row:
            issues.append("未声明孔组用途、紧固件或工具，不从孔径和物料名猜测")
        else:
            allocation=group["bom"]=bom[i]
            errors.extend(allocation["errors"])
            issues.extend(allocation["issues"])
            if not allocation["bound"]:
                issues.append("未按行号和名称对应本版采购项")
            elif allocation["conflict"]:
                errors.append("同一采购行分配了相互矛盾的规格")
            elif allocation["count"] is None:
                issues.append("清单未给可计数的件数或套数，不能由包装数推算")
            elif allocation["count"]<allocation["needed"]:
                errors.append(f"该行共需 {allocation['needed']}，清单仅有 {allocation['count']}")
            if not row.get("head_tool") or row["kind"]=="bolt_nut" and not row.get("nut_tool"):
                issues.append("须明确起子或扳手规格，配螺母还须说明反扭工具")
            if not row.get("note"):
                issues.append("未给紧固顺序和操作说明")
        mate_id=f"mate/{i}/hole_pattern/{m['a']}/{m['b']}"
        pairs=bore_pairs(m,measured)
        if not pairs or mate_id not in verified:
            issues.append("缺少同版逐孔配对通过记录或完整圆柱分段")
        if not path:
            issues.append("本版 STEP 与运动记录尚未核对，工具路径待核")
        for center,profiles in pairs:
            hole=_hole(m,row,center,profiles,tools,probe,mate_id in verified)
            holes.append(hole)
        if row:
            _finish_head(group,(work or {}).get("source_items") or [])
            _stock_head(group,(work or {}).get("source_items") or [])
        bad=errors+[s for h in holes for s in h["errors"]]
        unknown=issues+[s for h in holes for s in h["issues"]]
        status=group["status"]=_status(bad,unknown)
        title=f"{m['a']} ↔ {m['b']} 紧固件（{m['count']} 孔）"
        summary="；".join(dict.fromkeys(bad+unknown)) or "按声明的尺寸、清单数量和装配状态核对。实物配合、螺纹强度和工具操作仍须试装。"
        check(checks,f"fasteners/{i}",title,{"pass":True,"fail":False,"pending":None}[status],
              summary[:650],[m["a"],m["b"]])
        if status!="pass":
            result["issues"].append(title+" · "+summary[:350])
    states={g["status"] for g in result["groups"]}
    result["status"]=next(s for s in ("fail","pending","pass","none") if s in states)
    return result


def _md(text):
    from .m2_purchase import plain
    return re.sub(r"([\\`*\[\]|!~])",r"\\\1",escape(plain(str(text)),quote=False))


def seat_blocker(result):
    """Escalate only confirmed projection shortfalls, not missing evidence."""
    affected=[f"{g['head']} 第 {n} 孔" for g in (result or {}).get("groups",[])
              for n,h in enumerate(g.get("holes",[]),1)
              if h.get("head_seat",{}).get("reason") in ("overhang","neighbor","undersize")]
    if affected:
        return ("、".join(affected)+" 按声明头径投影未获完整承托，不可直接试制。"
                "见逐孔紧固与工具，核实实物头型并复查支承。")
    return None


def guide(result):
    if not result or not result.get("groups"):
        return []
    lines=["","### 逐孔紧固与工具","","先在预览中对照零件 ID。方向按总装坐标，正负号表示从哪一侧操作。"
           "孔段来自本版几何，夹厚和余长按设计声明计算。清单要求和假设都不能证明实物尺寸。"
           "数字检查只覆盖列出的孔和工具通道，采购款式、实际牙形、强度和手柄空间仍须核对。",""]
    if any(h.get("head_seat",{}).get("method")=="step_plane_ring"
           for g in result["groups"] for h in g.get("holes",[])):
        lines.extend(["承面按声明头径的平底圆环与同版 STEP 孔口平面求交。"
                      "沉孔按台阶面量边距。投影面积不能证明实际受力或边缘强度。",""])
    for g in result["groups"]:
        kind=g["kind"]
        pair=f"{g['a']} ↔ {g['b']}"
        if kind=="other":
            lines.append(f"- **{pair}** · {_md(g['note'])}")
            continue
        status={"pass":"本项数字检查通过","pending":"待核","fail":"有冲突，暂停紧固"}[g["status"]]
        lines.extend(["",f"**{pair} · {g['count']} 孔 · {status}**",""])
        if kind:
            source=f"清单第 {g['line']} 行" if g["bom"]["bound"] else "清单对应关系待核"
            spec=" × ".join(f"{g[k]:g}" if k in g else "待核" for k in ("diameter_mm","length_mm"))
            lines.append(f"- {source} · {_md(g['name'] or _KINDS[kind])}，杆径 × 头下长度 {spec} mm。"
                         f"本处用 {g['count']}{' 套' if kind=='bolt_nut' else ' 颗'}，从 {g['head']} 穿向 {g['other']}。")
            if g["bom"]["bound"]:
                lines.append(f"- 此物料各处合计需 {g['bom']['needed']}，清单用量 "
                             f"{g['bom']['count'] if g['bom']['count'] is not None else '待核'}。")
                values=[f"{_BASIS[v['basis']]} · {v['name']} {v['mm']:g} mm" for v in g["bom"].get("nominals",[])]
                lines.append("- 清单标称尺寸 · "+("，".join(values) if values else "未读到可直接对照的单项尺寸")+"。")
            if limits:=g.get("head_processing"):
                result_label={"pass":"两端数字检查通过","pending":"两端待核","fail":"范围有冲突，暂停紧固"}[limits["status"]]
                lines.append(f"- 加工后成品头径（{_BASIS[limits['basis']]}）· {limits['min_mm']:g} 至 "
                             f"{limits['max_mm']:g} mm，{result_label}。按上限检查外边和邻孔，按下限检查是否仍盖住孔口。"
                             "毛坯尺寸不能代替成品尺寸。加工后逐颗测量，另核头部强度和工具配合。")
            if stock:=g.get("stock_limits"):
                labels=[]
                for field,name in (("diameter","头径"),("height","头高")):
                    if dim:=stock.get(field):
                        low=dim["min_mm"]
                        lower=f"{low:g} 至 " if low is not None else "不超过 "
                        labels.append(f"{_BASIS[dim['basis']]} · {name}{lower}{dim['max_mm']:g} mm")
                if labels:
                    status={"pass":"所列尺寸数字检查通过","pending":"待核实","fail":"有冲突，暂停紧固"}[stock["status"]]
                    lines.append("- 直接采购成品 · "+"，".join(labels)+f"，{status}。"
                                 "模型按上限核对，头径有区间时另查下限能否盖住孔口。"
                                 "这些是选型要求，仍须核实具体款式、供货、头型和强度。")
            line="头侧用"+_md(g.get("head_tool","待确定的工具"))
            if kind=="bolt_nut":
                line+=f"，{g['other']} 侧用{_md(g.get('nut_tool','待确定的工具'))}夹持螺母"
            lines.append(f"- {line}。"+_md(g.get("note","")))
        for n,h in enumerate(g["holes"],1):
            center="、".join(f"{axis}={v:g}" for axis,v in zip("XYZ",h["center"]) if axis.lower()!=g["axis"])
            facts=[]
            for key,name in (("clamp_mm","夹厚"),("remaining_mm","头下余长"),("lead_mm","导入段"),
                             ("engagement_mm","可用咬入上限"),("depth_margin_mm","孔段余量"),("projection_mm","穿出螺母")):
                if key in h:
                    facts.append(f"{name} {h[key]:g} mm")
            lines.append(f"- 孔 {n}（{center} mm）"+(" · "+"，".join(facts) if facts else ""))
            seat=h.get("head_seat",{})
            if seat.get("method")=="step_plane_ring":
                lines.append(f"  - {g['head']} 承面 · 孔心至承面外边 {seat['edge_distance_mm']:g} mm，"
                             f"孔口至外边净宽 {seat['edge_land_mm']:g} mm，"
                             f"承托投影 {seat['contact_area_mm2']:.2f} / {seat['annulus_area_mm2']:.2f} mm²。")
            for pid,t in h.get("tools",{}).items():
                if pid==g["other"] and kind!="bolt_nut":
                    continue
                text="同轴工具未核实"
                if t:
                    text=f"已查 Ø{t['diameter_mm']:g} × {t['length_mm']:g} mm 通道"
                    if t["before"]:
                        text+="，须在装 "+"、".join(t["before"])+" 前操作"
                lines.append(f"  - {pid}（{h['directions'][pid]} 侧）· {text}。")
            for issue in h["errors"]+h["issues"]:
                lines.append("  - "+issue+"。")
        lines.extend("- "+s+"。" for s in g["errors"]+g["issues"])
    return lines+[""]
