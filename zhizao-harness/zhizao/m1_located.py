"""Local dimensions identified by the feature, mating part and world axis.

A selector names a physical surface group, never the closest diameter or a
mutable mate index. An ambiguous selector cannot authorize a geometry change.
"""
from . import m1_mounting as mount
from .m6_types import obj,seq


def identity(entry):
    return entry["key"],entry["peer"],entry["axis"]


def _matches(groups,peer,axis):
    return [g for g in groups if peer in g["peers"] and g["axis"]==axis]


def references(part,report):
    """Always show *all* installed groups, even after one legacy link was set."""
    rows=mount.targets({"part":part},report)
    output=[]
    for row in rows:
        same=[g for g in rows if g["key"]==row["key"]]
        peers=sorted(row["peers"])
        unique=[p for p in peers if len(_matches(same,p,row["axis"]))==1]
        output.append(dict(key=row["key"],mm=row["mm"],axis=row["axis"],ambiguous=row["ambiguous"],
            peers=unique+[p for p in peers if p not in unique],locatable=bool(unique)))
    return output


def parse(raw,part,*,read=None,report=None):
    """The form retains the exact typed strings. Internal values are millimetres."""
    output=[]
    seen=set()
    fields=references(part,report) if report and raw else []
    for item in seq(raw,24,"分处测量"):
        obj(item,"key peer axis "+("value" if read else "mm"),"分处尺寸")
        key=item.get("key")
        if not isinstance(key,str) or key not in mount.NAMES:
            raise ValueError("请核对测量的是哪种安装尺寸。")
        target=mount.links({key:{"peer":item.get("peer"),"axis":item.get("axis")}},part)[key]
        row=dict(key=key,**target)
        mm=read(item.get("value")) if read else item.get("mm")
        if not mount._number(mm) or not 0<mm<10000:
            raise ValueError("安装位置的实测值须为正数，单位为毫米。")
        token=identity(row)
        if report is not None:
            groups=_matches([r for r in fields if r["key"]==key],row["peer"],row["axis"])
            if len(groups)!=1:
                raise ValueError("该位置未能对应本版唯一的配合面，请核对零件、对件和方向。")
            token=(key,tuple(sorted(groups[0]["peers"])),row["axis"])
        if token in seen:
            raise ValueError("同一处配合尺寸只能登记一次，共用一段轴的多个对件只需一份读数。")
        seen.add(token)
        output.append(dict(row,mm=mm))
    return sorted(output,key=identity)


def evidence(part,pin):
    """Called only after the caller checks local part or selected offer identity."""
    facts=pin.get("facts") or {}
    if "mounting_locations" not in facts:
        return []
    if not pin.get("version") or not pin.get("binding"):
        raise ValueError("分处测量缺少零件版本或实测绑定。")
    source="操作者实测 · "+pin["version"][:10]
    return [dict(row,source=source,binding=pin["binding"],version=pin["version"])
            for row in parse(facts["mounting_locations"],part)]


def compare(part,rows,report,gaps,missing):
    """Expose individual failures. Unobserved groups block a whole-product verdict."""
    results=[]
    for key in mount.NAMES:
        requested=[r for r in rows if r["key"]==key]
        if not requested:
            continue
        groups=mount._project({"part":part},report,key,strict=True)
        used=set()
        for reading in requested:
            peer,axis=reading["peer"],reading["axis"]
            name=f"{part} 与 {peer} 配合处的{mount.NAMES[key]}（{axis.upper()} 轴）"
            row=dict(key=key,axis=axis,peer=peer,label=name,expected_mm=reading["mm"],
                     source=reading["source"],status="pending")
            results.append(row)
            matches=_matches(groups,peer,axis)
            if len(matches)!=1:
                gaps.append(name+"缺少唯一的 STEP 配合面及通过记录，请核对全部对件。")
                continue
            group=matches[0]
            token=tuple(group["mates"])
            if token in used:
                gaps.append(name+"与另一读数落在同一处，核对测量位置和依据。")
                continue
            used.add(token)
            values=group["values"]
            row.update(actual_mm=[round(v,6) for v in values],peers=group["peers"],mates=group["mates"],
                       mate=next(i for i in group["mates"] if peer in (report["design"]["mates"][i]["a"],
                                                                       report["design"]["mates"][i]["b"])))
            row["status"]="pass" if all(abs(v-reading["mm"])<=mount.EPS for v in values) else "fail"
            if row["status"]=="fail":
                row["correction"]=(f"{name} STEP 读回 {row['actual_mm']} mm，{reading['source']} 为 {reading['mm']:g} mm。"
                                   "核对配合件和装入路径，保持其他未改位置。")
                gaps.append(row["correction"])
        for g in groups:
            if tuple(g["mates"]) not in used:
                missing.append(f"{part} 与 {'、'.join(g['peers'])} 配合处的{mount.NAMES[key]}"
                               f"（本版模型 {g['values'][0]:g} mm，须单独核对同款图纸或实测）")
    return results


def repair_tasks(record,drift):
    """Put an observed mismatch into the same retry loop as a failed CAD test."""
    from .m1_rules import digest
    pid=record["part"]
    tasks=[]
    for row in record.get("mounting",[]):
        if row["status"]!="fail" or not row.get("correction"):
            continue
        parts=[pid,*sorted(row["peers"])]
        key=f"located_fit/{pid}/{row['key']}/{row['peer']}/{row['axis']}"
        version=record["reference"]["version"]
        delta=max(abs(mm-row["expected_mm"]) for mm in row["actual_mm"])
        tasks.append(dict(id=key,parts=parts,name=row["label"]+"与实测不符",summary=row["correction"],
                   action="对照 coordination.located_fits 改正对应部位。只改变有依据的尺寸，再构建并逐处核对。",
                   metric=dict(key=key+"/"+digest([parts,version,row["expected_mm"]]),unit="mm",value=round(delta,6))))
    if drift:
        tasks.append(dict(id="located_datum/"+pid,parts=[pid],name=pid+" 的原配合位置需恢复",
                          summary=" ".join(drift),action="复原未授权移动的配合面，再检查当前读数、全部轴段及原有效重合。"))
    return tasks


def scoped_links(report,part,ref):
    """Yield one verified legacy-compatible view per selected physical group."""
    rows=ref.get("locations",[])
    if not report or not rows or not ref.get("version"):
        return
    for row in rows:
        key=row["key"]
        scalar=dict(ref,features={key:row})
        if (key in ref.get("features",{}) or not row.get("binding") or
                mount._sourced_size(scalar,key) is None):
            continue
        groups=mount._project({"part":part},report,key,strict=True)
        matched=_matches(groups,row["peer"],row["axis"])
        if len(matched)!=1 or sum(r["key"]==key and r["axis"]==row["axis"]
                                  and r["peer"] in matched[0]["peers"] for r in rows)!=1:
            continue
        link={key:dict(peer=row["peer"],axis=row["axis"])}
        yield dict(part=part,feature_links=link),scalar


def _seats(report,part):
    """STEP positions relative to the component datum, not the enclosing box."""
    if not report:
        return {}
    design=report["design"]
    members={p["id"]:p for p in design.get("parts",[])}
    if part not in members:
        return {}
    bodies=report["measurements"]["parts"]
    offset=members[part].get("offset",[0,0,0])
    mates=design.get("mates",[])
    sections=mount._verified_sections(report,mates,bodies)
    output={}
    for key in ("shaft_diameter","bore"):
        for group in mount._project({"part":part},report,key,strict=True):
            for i in group["mates"]:
                mate=mates[i]
                side="a" if key=="shaft_diameter" else "b"
                peer=mate["b" if side=="a" else "a"]
                axis=mate["axis"]
                local,=mount._faces(bodies[part],mate,side,sections.get(i)).values()
                other_side="b" if side=="a" else "a"
                other,=mount._faces(bodies[peer],mate,other_side,sections.get(i)).values()
                k="xyz".index(axis)
                reach=min(local["length"],other["length"],(local["length"]+other["length"])/2-
                          abs(local["center"][k]-other["center"][k]))
                address=(key,peer,axis)
                if address in output:
                    output[address]=None
                    continue
                output[address]=dict(mate=i,diameter_mm=round(local["diameter"],6),
                    peer_diameter_mm=round(other["diameter"],6),
                    center_from_datum_mm=[round(v-o,6) for v,o in zip(local["center"],offset)],
                    length_mm=round(local["length"],6),overlap_mm=round(reach,6),
                    rotation=members[part].get("rotation",[0,0,0]),peers=sorted(group["peers"]))
    return {k:v for k,v in output.items() if v}


def plans(report,references,layout):
    """Calculate the printed companion's target, retaining the previous design clearance."""
    if not report:
        return []
    design=report["design"]
    printed={v["part"] for v in (design.get("systems") or {}).get("prints",[])}
    slots={s["part"] for s in (layout or {}).get("slots",[])}
    members={p["id"]:p for p in design.get("parts",[])}
    changes=[]
    for part,ref in references.items():
        if not ref.get("locations") or part not in slots:
            continue
        seats=_seats(report,part)
        for slot,local in scoped_links(report,part,ref):
            key,=local["features"]
            item=local["features"][key]
            seat=seats.get(identity(item))
            if not seat or len(seat["peers"])>1 or abs(seat["diameter_mm"]-item["mm"])<=mount.EPS:
                continue
            peer=item["peer"]
            previous=seat["diameter_mm"]
            companion=round(seat["peer_diameter_mm"]+item["mm"]-previous,6)
            delta=round(abs(seat["peer_diameter_mm"]-previous),6)
            row=dict(part=part,key=key,peer=peer,axis=item["axis"],mate=seat["mate"],
                     previous_mm=previous,measured_mm=item["mm"],source=item["source"],
                     version=item["version"],diametral_clearance_mm=delta,
                     preserve={k:seat[k] for k in ("length_mm","overlap_mm","center_from_datum_mm")})
            if (peer in printed and peer not in slots and 0<companion<10000 and
                    not members[peer]["code"].startswith("asset:")):
                row.update(printed_target_mm=companion,basis="按原直径差计算打印对件，改后核对壁厚、装入路径和干涉")
            else:
                row.update(pending="保留对件原几何，另核对应款式和实际配合，不按新读数推算外购件")
            changes.append(row)
    return changes


def preserve(report,after,part,ref,gaps):
    """A diameter reading alone does not justify relocating or shortening a shaft."""
    if not report or not any(r["key"] in ("shaft_diameter","bore") for r in ref.get("locations",[])):
        return
    prior=_seats(report,part)
    current=_seats(after,part)
    changed={identity(r) for r in ref["locations"]}
    for address,old in prior.items():
        key,peer,axis=address
        name=f"{part} 与 {peer}（{axis.upper()} 轴）"
        new=current.get(address)
        if new is None or old["peers"]!=new["peers"]:
            gaps.append(name+"原有配合无法在本版 STEP 唯一定位，核对轴段和全部对件。")
            continue
        if (new["rotation"]!=old["rotation"] or
                any(abs(a-b)>mount.EPS for a,b in zip(old["center_from_datum_mm"],new["center_from_datum_mm"])) or
                abs(new["length_mm"]-old["length_mm"])>mount.EPS or
                new["overlap_mm"]<old["overlap_mm"]-mount.EPS):
            gaps.append(name+f"轴段位置、长度或重合改变。保持原基准、长度 {old['length_mm']:g} mm 和"
                        f"至少 {old['overlap_mm']:g} mm 有效重合，单独的直径读数不能确认这些改动。")
        if not any((key,p,axis) in changed for p in old["peers"]) and (
                abs(old["diameter_mm"]-new["diameter_mm"])>mount.EPS):
            gaps.append(name+"未取得这一段的新读数，不能跟随另一段改变直径。")
