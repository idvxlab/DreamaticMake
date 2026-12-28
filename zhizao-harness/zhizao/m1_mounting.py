"""Tie a confirmed local feature to a specific mating pair, then check the actual STEP."""
from __future__ import annotations

from math import dist, isfinite
from .m1_rules import EPS_MM as EPS
from .m6_types import ident,obj


NAMES={"pitch":"双孔中心距","hole_diameter":"安装孔径","shaft_diameter":"轴径","bore":"配合内径"}
GUIDE="""
coordination.located_fits 是按部位复核的改版建议。printed_target_mm 是按原直径差计算的打印对件目标，非实测，改动对应简模、打印件和配合检查后必须重建 STEP。preserve 列的是相对零件基准的原轴线位置、轴段长度和原重合量。pending 表示还需独立证据，不自动改变外购对件。
coordination.sizing 的 locations 是按部位单独记录的实测毫米值，key、peer、axis 分别为尺寸类型、对件 ID、世界轴。每条只约束相应部位，同轴不同段分别复核。保留各段轴线、长度和实际配合重合，不能交换对件或用 feature_links 重定向实测。更新打印孔须保留原直径差，外购对件另核，不能把一段的读数复制到其他部位。
coordination.sizing 里 features 是有版本依据的局部安装接口（mm）。pitch 仅核对一对安装孔的中心距，hole_diameter 指安装孔径，shaft_diameter 指 shaft_fit 的外轴，bore 指其配合内孔。和尺寸一样，按证据更新采购件的简化模型和自制配合件，保持其他局部外包尺寸及配合检查。若一个零件有多个同类接口，在相应 layout.slots 的 feature_links 给明确配对，例如 {"shaft_diameter":{"peer":"被驱动件ID","axis":"y"}}。axis 是世界轴。不得把外径当轴径、针距当安装孔距。仅一对孔距不能证明中心偏置和多孔阵列。存在歧义时先核对接口图，不能按数值恰好接近就猜对应关系。
coordination.shared_fits 是同一段外圆同时穿过多个零件的改版计划。ready 时在同一轮同步修改本件和列出的全部孔、所有对应 mates，保留原轴线、直径差和其他定位检查。打印孔的目标为计算值，外购内孔必须另有依据。若缺依据或间隙有冲突，不擅自改动该组或将螺纹简化为已验证的光孔。改后仍须重新构建并检查。
"""


def links(raw,pid):
    result={}
    for feature,entry in obj(raw," ".join(NAMES),"局部安装接口").items():
        obj(entry,"peer axis","局部接口配对")
        peer=ident(entry.get("peer"))
        axis=entry.get("axis")
        if peer==pid or axis not in ("x","y","z"):
            raise ValueError("接口需指定另一件的 ID 和世界轴 x、y 或 z。")
        result[feature]={"peer":peer,"axis":axis}
    return result


def _matches(mates,pid,feature,slot):
    target=slot.get("feature_links",{}).get(feature)
    matches=[]
    for i,m in enumerate(mates):
        if pid not in (m["a"],m["b"]):
            continue
        side="a" if pid==m["a"] else "b"
        peer=m["b" if side=="a" else "a"]
        if target and (target["peer"]!=peer or target["axis"]!=m["axis"]):
            continue
        if feature in ("pitch","hole_diameter"):
            if m["kind"]!="hole_pattern":
                continue
        elif m["kind"]!="shaft_fit" or side!=("a" if feature=="shaft_diameter" else "b"):
            continue
        matches.append((i,side,peer))
    return matches


def _match(mates,pid,feature,slot):
    # A single link is not authorization to resize the other peers.
    matches=_matches(mates,pid,feature,slot)
    if len(matches)==1:
        return matches[0]


def _number(value):
    return type(value) in (int,float) and isfinite(value)


def _faces(body,m,side,section=None):
    """Identify actual faces by their indices in this part's immutable STEP readback."""
    shaft=m["kind"]=="shaft_fit"
    inside=not shaft or side=="b"
    diameter=m["diameter_"+side]
    if not _number(diameter) or diameter<=0 or m["axis"] not in ("x","y","z"):
        return {}
    walls=list(body.get("cylinders",[]))
    if shaft:
        walls.extend(body.get("cylindrical_bands",[]))
    return {i:c for i,c in enumerate(walls) if (not section or inside or i==section["surface"])
            and c["axis"]==m["axis"] and c["internal"] is inside
            and _number(c["diameter"]) and c["diameter"]>0 and abs(c["diameter"]-diameter)<=EPS}


def _checked_pair(m,parts,section=None):
    """A pass flag alone must not project a stale design onto a new candidate."""
    from .m2_mates import _align,section_body
    if m["a"]==m["b"]:
        return False
    for side in ("a","b"):
        faces=_faces(parts[m[side]],m,side,section)
        if len(faces)!=m["count"]:
            return False
        for c in faces.values():
            if (len(c["center"])!=3 or not all(_number(v) for v in c["center"])
                    or not _number(c.get("length")) or c["length"]<=0):
                return False
            if "direction" in c:
                k="xyz".index(m["axis"])
                if (len(c["direction"])!=3 or not all(_number(v) and abs(abs(v)-(j==k))<=EPS
                                                      for j,v in enumerate(c["direction"]))):
                    return False
    return _align(section_body(parts[m["a"]],section),parts[m["b"]],m)[0]


def _verified_sections(report,mates,parts):
    """Every bore must have the same current STEP proof, including for a bore-only lookup."""
    from .m2_mates import shared_sections
    verified={}
    for index,proof in shared_sections(mates,parts).items():
        if index!=proof["mates"][0]:
            continue
        for i in proof["mates"]:
            m=mates[i]
            mid=f"mate/{i}/shaft_fit/{m['a']}/{m['b']}"
            rows=[r for r in report.get("checks",[]) if r.get("id")==mid]
            if (len(rows)!=1 or rows[0].get("status")!="pass" or
                    rows[0].get("parts")!=[m["a"],m["b"]] or rows[0].get("shared_section")!=proof):
                break
        else:
            verified.update((i,proof) for i in proof["mates"])
    return verified


def _groups(slot,report,key,*,strict):
    """Return only complete groups, never a surviving subset of an ambiguous feature."""
    pid=slot["part"]
    mates=report["design"].get("mates",[])
    parts=report["measurements"]["parts"]
    own=parts[pid]
    matches=_matches(mates,pid,key,slot)
    if not matches:
        return []
    # Selecting a specific pair disambiguates a stepped shaft. It does not
    # exempt the other plates or nuts engaging that exact same surface.
    sections=_verified_sections(report,mates,parts) if key in ("shaft_diameter","bore") else {}
    selected={tuple(_faces(own,mates[i],side,sections.get(i))) for i,side,_ in matches}
    if () in selected:
        return []
    groups={}
    # Keep the explicitly named peer first when reporting a shared surface.
    ordered=matches+[v for v in _matches(mates,pid,key,{}) if v not in matches]
    for i,side,peer in ordered:
        m=mates[i]
        faces=_faces(own,m,side,sections.get(i))
        signature=tuple(faces)
        if signature not in selected:
            continue
        if (type(m["count"]) is not int or not 1<=m["count"]<=512 or len(faces)!=m["count"]
                or key=="pitch" and len(faces)!=2 or m["kind"]=="shaft_fit" and len(faces)!=1):
            return []
        group=groups.setdefault(signature,dict(key=key,axis=m["axis"],peers=[],mates=[],count=len(faces)))
        group["mates"].append(i)
        if peer not in group["peers"]:
            group["peers"].append(peer)
    for group in groups.values():
        # Old single-pair comparison records can contain just the local
        # readback. Projection and multi-pair inference always need both sides.
        full=strict or len(group["mates"])>1
        if full:
            ids={pid,*group["peers"]}
            if "parts" in report["design"]:
                listed=[p["id"] for p in report["design"]["parts"]]
                if any(listed.count(p)!=1 for p in ids):
                    return []
            solids=[r for r in report.get("checks",[]) if r.get("id")=="solids"]
            if solids and (len(solids)!=1 or solids[0].get("status")!="pass"
                           or "parts" in solids[0] and not ids.issubset(solids[0]["parts"])):
                return []
        for i in group["mates"]:
            m=mates[i]
            mid=f"mate/{i}/{m['kind']}/{m['a']}/{m['b']}"
            rows=[r for r in report.get("checks",[]) if r.get("id")==mid]
            both=m["a"] in parts and m["b"] in parts
            if (len(rows)!=1 or rows[0].get("status")!="pass"
                    or "parts" in rows[0] and set(rows[0]["parts"])!={m["a"],m["b"]}
                    or rows[0].get("shared_section")!=sections.get(i)
                    or (full or both) and not _checked_pair(m,parts,sections.get(i))):
                return []
        m=mates[group["mates"][0]]
        faces=list(_faces(own,m,"a" if m["a"]==pid else "b",sections.get(group["mates"][0])).values())
        values=[c["diameter"] for c in faces]
        if key=="pitch":
            # Axial depth is not part of the mounting pattern.
            k="xyz".index(group["axis"])
            centers=[[v for j,v in enumerate(c["center"]) if j!=k] for c in faces]
            if any(len(p)!=2 or not all(_number(v) for v in p) for p in centers):
                return []
            values=[dist(*centers)]
        if not all(_number(v) and v>0 for v in values) or max(values)-min(values)>EPS:
            return []
        group.update(values=values,ambiguous=len(groups)>1)
    return list(groups.values())


def _project(slot,report,key,*,strict):
    try:
        return _groups(slot,report,key,strict=strict)
    except (KeyError,IndexError,TypeError,ValueError,AttributeError,OverflowError):
        # A partially available or malformed readback cannot yield a dimension.
        return []


def targets(slot,report):
    """Suggestion-only dimensions of the installed part, never supplier evidence."""
    rows=[]
    for key in NAMES:
        for group in _project(slot,report,key,strict=True):
            values=group.pop("values")
            rows.append(dict(group,hard=False,mm=round(values[0],6),actual_mm=[round(v,6) for v in values]))
    return rows


def coverage_gaps(slot,features,report):
    """A supplier scalar can be assigned to one surface, not to every similar mate.

    Keep the selected comparison usable for a correction. For a whole-part
    decision, re-project *without* the link and group by STEP face identity.
    A shared shaft through several plates still consumes just one reading.
    """
    pid=slot["part"]
    mates=report["design"].get("mates",[])
    gaps=[]
    for key in NAMES:
        if key not in features or key not in slot.get("feature_links",{}):
            continue  # Missing or ambiguous unlinked fields are handled by compare / _fit_gaps.
        selected={i for i,_,_ in _matches(mates,pid,key,slot)}
        possible={i for i,_,_ in _matches(mates,pid,key,{}) if key!="pitch" or mates[i]["count"]==2}
        if not selected or not possible-selected:
            continue
        groups=_project({"part":pid},report,key,strict=True)
        if not groups:
            gaps.append(f"{pid} 多处{NAMES[key]}的本版完整配合证据（须逐一复核）")
            continue
        for group in groups:
            if selected.intersection(group["mates"]):
                continue
            peers="、".join(group["peers"])
            value=group["values"][0]
            gaps.append(f"{pid} 与 {peers} 配合处的{NAMES[key]}（本版模型 {value:g} mm，须单独核对同款图纸或实测）")
    return gaps


def compare(slot,features,report,gaps):
    """The declared diameter locates a surface. It is never itself a measurement."""
    pid=slot["part"]
    results=[]
    for key,ref in features.items():
        row=dict(key=key,label=NAMES[key],expected_mm=ref["mm"],source=ref["source"],status="pending")
        results.append(row)
        groups=_project(slot,report,key,strict=False)
        if not groups:
            gaps.append(f"{pid} 的{NAMES[key]}缺少唯一的 STEP 读回或通过的配合检查，核对安装图和全部对件。")
            continue
        if len(groups)!=1:
            gaps.append(f"{pid} {NAMES[key]}有依据但未对应唯一配合，请在 feature_links 指定对件和世界轴。")
            continue
        group=groups[0]
        peer="、".join(group["peers"])
        row.update(peer=group["peers"][0],axis=group["axis"],mate=group["mates"][0])
        if len(group["mates"])>1:
            row.update(peers=group["peers"],mates=group["mates"])
        values=group["values"]
        row["actual_mm"]=[round(v,6) for v in values]
        row["status"]="pass" if all(abs(n-ref["mm"])<=EPS for n in values) else "fail"
        if row["status"]=="fail":
            gaps.append(f"{pid} 与 {peer} 的{NAMES[key]} STEP 读回 {row['actual_mm']} mm，"
                        f"{ref['source']}要求 {ref['mm']:g} mm。同步修正简模、配合件和工具位置，保留其他尺寸。")
    return results


def _sourced_size(ref,key):
    item=ref.get("features",{}).get(key,{})
    value=item.get("mm")
    if (not ref.get("version") or not item.get("version") or not item.get("source")
            or not _number(value) or not 0<value<10000):
        return
    if ref.get("status")=="measured":
        if (not ref.get("binding") or item.get("binding")!=ref["binding"] or
                item["version"]!=ref["version"]):
            return
    elif ref.get("status") not in ("verified","blocked"):
        return
    return value


def _local_inputs(report,references,slots):
    from . import m1_located
    for pid,ref in references.items():
        if pid not in slots:
            continue
        yield pid,ref,slots[pid]
        for slot,single in m1_located.scoped_links(report,pid,ref):
            yield pid,single,slot


def shared_fits(report,references,layout):
    """Propose one atomic change to a STEP-proven shared shaft and its bores."""
    if not report or not references:
        return []
    slots={s["part"]:s for s in (layout or {}).get("slots",[])}
    design=report.get("design",{})
    printed={p["part"] for p in (design.get("systems") or {}).get("prints",[])}
    parts={p["id"]:p for p in design.get("parts",[])}
    plans=[]
    for pid,ref,slot in _local_inputs(report,references,slots):
        shaft=_sourced_size(ref,"shaft_diameter")
        if shaft is None or pid not in slots or pid not in parts or pid in printed:
            continue
        groups=_project(slot,report,"shaft_diameter",strict=True)
        if len(groups)!=1 or len(groups[0]["peers"])<2:
            continue
        group=groups[0]
        before=group["values"][0]
        if abs(shaft-before)<=EPS or len(group["peers"])!=len(group["mates"]):
            continue
        peers=[]
        for i in group["mates"]:
            m=design["mates"][i]
            peer=m["b"]
            clearance=m["diameter_b"]-m["diameter_a"]
            required=round(shaft+clearance,6)
            row=dict(part=peer,mate=i,diametral_clearance_mm=round(clearance,6))
            peers.append(row)
            if clearance<0 or not 0<required<10000 or peer not in parts:
                row["pending"]="核对原孔轴间隙与尺寸范围"
            elif peer in printed and peer not in slots and not parts[peer]["code"].startswith("asset:"):
                row.update(bore_mm=required,basis="按原直径差计算打印孔")
            else:
                bore=_sourced_size(references.get(peer,{}),"bore")
                local=_project(slots[peer],report,"bore",strict=True) if peer in slots else []
                if bore is None or len(local)!=1 or local[0]["mates"]!=[i]:
                    row["pending"]="缺少单独对应此孔的款式图纸或实测内径"
                elif abs(bore-required)>EPS:
                    row["pending"]="有依据的内径与原配合间隙不符，须另行核对"
                else:
                    row.update(bore_mm=bore,basis="该对件独立的内径依据")
        plans.append(dict(part=pid,axis=group["axis"],previous_mm=round(before,6),shaft_mm=shaft,
                          peers=peers,ready=all("bore_mm" in p for p in peers)))
    return plans


def _shared_replacements(plan,before,proposed):
    if not plan["ready"]:
        return {}
    changes={}
    for peer in plan["peers"]:
        i=peer["mate"]
        old=before[i]
        rows=[m for m in proposed if all(m.get(k)==old[k] for k in ("kind","a","b","axis"))]
        if len(rows)!=1:
            return {}
        new=rows[0]
        if (new.get("count")!=old["count"] or new.get("value")!=old["value"] or
                not _number(new.get("diameter_a")) or not _number(new.get("diameter_b")) or
                abs(new["diameter_a"]-plan["shaft_mm"])>EPS or
                abs(new["diameter_b"]-peer["bore_mm"])>EPS or
                abs(new["diameter_b"]-new["diameter_a"]-peer["diametral_clearance_mm"])>EPS):
            return {}
        changes[i]=new
    return changes


def revised_baseline(original,proposed,references,layout,*,report=None):
    """Permit only evidenced changes to prior cylindrical mates, preserving the paired checks."""
    if not proposed or not references:
        return original
    before=original.get("mates",[])
    slots={s["part"]:s for s in (layout or {}).get("slots",[])}
    result=list(before)
    if report and report.get("design")==original:
        for plan in shared_fits(report,references,layout):
            for i,row in _shared_replacements(plan,before,proposed).items():
                result[i]=row
    current=report if report and report.get("design")==original else None
    for pid,ref,slot in _local_inputs(current,references,slots):
        for key,value in ref.get("features",{}).items():
            if key=="pitch" or pid not in slots:
                continue
            old=_match(before,pid,key,slot)
            new=_match(proposed,pid,key,slot)
            if not old or not new:
                continue
            i,side,peer=old
            j,_,_=new
            a,b=before[i],proposed[j]
            # Naming one peer of the same shaft never permits a partial edit.
            if (a["kind"]=="shaft_fit" and a["diameter_a"]!=b["diameter_a"] and
                    any(k!=i and m["kind"]=="shaft_fit" and m["a"]==a["a"] and
                        m["axis"]==a["axis"] and abs(m["diameter_a"]-a["diameter_a"])<=EPS
                        for k,m in enumerate(before))):
                continue
            field="diameter_"+side
            other="diameter_"+("b" if side=="a" else "a")
            if any(a.get(k)!=b.get(k) for k in ("a","b","axis","kind","count","value")):
                continue
            if abs(b[field]-value["mm"])>EPS or abs(a[field]-b[field])<=EPS:
                continue
            if a[other]!=b[other]:
                # The matching printed surface can follow an evidenced size change
                # without silently changing the previously checked clearance.
                prints={p["part"] for p in (original.get("systems") or {}).get("prints",[])}
                if (peer not in prints or a["kind"]!="shaft_fit" or
                        abs((b[other]-a[other])-(b[field]-a[field]))>EPS):
                    continue
            result[i]=b
    return {**original,"mates":result}
