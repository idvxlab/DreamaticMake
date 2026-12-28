"""Optional local test prints cut from this assembly. Never count them as usable parts."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from . import m1_geometry, m2_mates, m6_fasteners, m6_print, m6_sample_backing, m6_sample_walls, printability
from .m1_rules import EPS_MM
from .m6_types import file_hash, MAX_PATTERN_SAMPLES, MAX_SHAFT_SAMPLES

SELECTION_VERSION=m6_sample_walls.VERSION


def _shaft_bores(m,measurements,section):
    """A successful local shaft fit alone does not prove two complete printable rims."""
    pid=m["b"]
    first=m2_mates.section_body(measurements.get(m["a"],{}),section)
    second=measurements.get(pid,{})
    if not m2_mates._align(first,second,m)[0]:
        return []
    k="xyz".index(m["axis"])
    walls=[c for c in second.get("cylinders",[]) if c["axis"]==m["axis"] and c["internal"] and c["length"]>EPS_MM]
    anchors=[c for c in walls if abs(c["diameter"]-m["diameter_b"])<=EPS_MM]
    if len(anchors)!=m["count"]:
        return []
    pairs=[]
    for wall in anchors:
        spans=m6_fasteners._profile(wall,walls,k)
        if not spans:
            return []
        pairs.append((list(wall["center"]),{pid:spans}))
    return sorted(pairs,key=lambda pair:pair[0])


def counterpart(report,mate):
    m=report["design"]["mates"][mate]
    if m["kind"]=="shaft_fit":
        return {"part":m["a"],"diameter":m["diameter_a"]}


def select(report,stage=None,*,evidence=None):
    """At most one example per part and bore profile, favouring costly reprints."""
    design=report["design"]
    measurements=report["measurements"]["parts"]
    prints=report.get("systems",{}).get("prints",{})
    parts={p["id"]:p for p in design["parts"]}
    passed={r["id"] for r in report["checks"] if r["status"]=="pass"}
    sections=m2_mates.shared_sections(design.get("mates",[]),measurements)
    choices={}
    for i,m in enumerate(design.get("mates",[])):
        kind=m["kind"]
        if kind not in ("hole_pattern","shaft_fit") or f"mate/{i}/{kind}/{m['a']}/{m['b']}" not in passed:
            continue
        if kind=="shaft_fit" and m["b"] not in prints:
            continue
        axis=m["axis"]
        k="xyz".index(axis)
        pairs=(_shaft_bores(m,measurements,sections.get(i)) if kind=="shaft_fit"
               else m6_fasteners.bore_pairs(m,measurements))
        if not pairs or len(pairs)!=m["count"]:
            continue
        for center,profiles in pairs:
            for pid,spans in profiles.items():
                print_row=prints.get(pid,{})
                if print_row.get("slice_status")!="pass" or len(spans)>32:
                    continue
                length=spans[-1][1]-spans[0][0]
                # Small switch and shaft openings can exceed the fastener range.
                if length>25 or max(d for _,_,d in spans)>(25 if kind=="shaft_fit" else 10):
                    continue
                key=(pid,axis,tuple((round(d,4),round(hi-lo,4)) for lo,hi,d in spans))
                bands=[]
                for lo,hi,d in spans:
                    c=list(center)
                    c[k]=(lo+hi)/2
                    bands.append(dict(axis=axis,center=c,diameter=d,length=hi-lo,internal=True))
                part=parts[pid]
                request=dict(part=pid,bands=bands,offset=part["offset"],rotation=part.get("rotation",[0,0,0]),
                             freeform=part.get("code","").startswith("form:"))
                mass=print_row["estimates"]["filament_g"]
                # Keep the existing screw samples, then spend any remaining
                # slots on the costliest panels with a directly mating shaft.
                priority=(int(kind=="shaft_fit"),-mass,i)
                if key not in choices or priority<choices[key][0]:
                    choices[key]=(priority,[request])
                elif priority==choices[key][0]:
                    choices[key][1].append(request)
    ordered=sorted(choices.values(),key=lambda v:v[0])
    patterns,shafts=[],[]
    for (shaft,_,index),options in ordered:
        (shafts if shaft else patterns).append((index,options))
    picks=[]
    for index,options in patterns[:MAX_PATTERN_SAMPLES]+shafts[:MAX_SHAFT_SAMPLES]:
        request=options[0]
        if stage is not None and len(options)>1:
            request,details=m6_sample_walls.choose(stage,prints[request["part"]],options)
            if evidence is not None:
                evidence[len(picks)]=details
        picks.append((index,request))
    return picks


def _preflight(stage,temp,index,mate,request,source,assembly_hash):
    pid=request["part"]
    number=f"{index+1:02d}"
    target=temp/number
    target.mkdir()
    mesh=target/"fit.stl"
    _,manifest=m6_print._orient(temp/f"sample-{index}.stl",mesh,source["up"])
    data=printability.preflight_stl(mesh,target,material=source["material"])
    receipt=target/"print-preflight.json"
    stats=data["slicing"]
    estimates=stats["estimates"]
    if (data!=json.loads(receipt.read_bytes()) or data["source_stl"]!=mesh.name or
            data["stl_sha256"]!=file_hash(mesh) or data["stl_sha256"]!=manifest["stl_sha256"] or
            data["settings"]!=printability._profile(source["material"]) or
            any(data["settings"].get(k)!=v for k,v in source["process"].items()) or
            not data["manifold"] or not stats["object_layers"] or not estimates.get("duration") or
            not estimates.get("filament_g") or estimates["filament_g"]>=source["estimates"]["filament_g"] or
            source["stl_sha256"]!=file_hash(stage/source["print_stl"])):
        raise ValueError("试切未确认或样件不比原件节省材料")
    folder=stage/"samples"/number
    folder.mkdir(parents=True)
    for file in (mesh,receipt):
        shutil.copyfile(file,folder/file.name)
    return dict(number=number,part=pid,mate=mate,bands=request["bands"],material=source["material"],up=source["up"],
                assembly_sha256=assembly_hash,source_print_sha256=source["stl_sha256"],
                file=f"samples/{number}/fit.stl",stl_sha256=data["stl_sha256"],
                receipt=f"samples/{number}/print-preflight.json",receipt_sha256=file_hash(receipt),
                estimates=estimates,support_layers=stats["support_layers"])


_ERRORS=(OSError,RuntimeError,ValueError,KeyError,IndexError,TypeError,subprocess.SubprocessError)


def apply(stage,report):
    """Optional failures leave the design intact, with no unverified files in the trial archive."""
    if (not report.get("integration") or report["integration"].get("gaps") or
            not report.get("systems",{}).get("prints") or any(c["status"]=="fail" for c in report["checks"])):
        return
    start=monotonic()
    evidence={}
    picks=select(report,stage,evidence=evidence)
    if not picks:
        return
    samples=report["fit_samples"]=dict(rows=[],skipped=[])
    if evidence:
        samples["selection_version"]=SELECTION_VERSION
    try:
        with TemporaryDirectory(prefix="zhizao-fit-") as work:
            temp=Path(work)
            shutil.copyfile(stage/"assembly.step",temp/"assembly.step")
            assembly_hash=file_hash(temp/"assembly.step")
            for _,request in picks:
                source=report["systems"]["prints"][request["part"]]
                if wall:=m6_sample_backing.probe(stage,source,request):
                    request["backing"]=wall
            reply=m1_geometry._run_worker(temp,{"action":"fit_samples","samples":[r for _,r in picks]})
            if assembly_hash!=file_hash(stage/"assembly.step"):
                raise ValueError("总装已变更")
            for i,(mate,request) in enumerate(picks):
                pid=request["part"]
                try:
                    result=reply["samples"][i]
                    if result["index"]!=i or result["ok"] is not True or monotonic()-start>45:
                        raise ValueError("裁取或重读未确认")
                    source=report["systems"]["prints"][pid]
                    row=_preflight(stage,temp,i,mate,request,source,assembly_hash)
                    if result.get("backing") and request.get("backing"):
                        m6_sample_backing.verify(stage,source,request,(stage/row["file"]).read_bytes(),request["backing"])
                        row["backing"]=request["backing"]
                    if i in evidence:
                        row["wall_selection"]=evidence[i]
                    if shaft:=counterpart(report,mate):
                        row["shaft"]=shaft
                    samples["rows"].append(row)
                except _ERRORS:
                    samples["skipped"].append(dict(part=pid,mate=mate))
    except _ERRORS:
        samples["skipped"]=[dict(part=r["part"],mate=i) for i,r in picks]
        samples["rows"]=[]
    samples["status"]="partial" if samples["skipped"] else "ready"
    if not samples["rows"]:
        samples["status"]="pending"


def _selection_text(row):
    details=row.get("wall_selection")
    if not details:
        return ""
    count=details["candidates"]
    if details["status"]!="sampled":
        return f"共 {count} 处同规格孔，未能比较孔周余厚，按原顺序取样。其余孔位仍需复核。"
    depth=details["sections_per_band"]
    wall=details["near_wall_mm"]
    loc="、".join(f"{v:g}" for v in row["bands"][0]["center"])
    reason=(f"本孔抽查到的较薄处约 {wall:g} mm" if wall is not None else
            f"各孔在 {m6_sample_walls.MARGIN:g} mm 取样余量内未见更近的外缘")
    return (f"按整件打印网格比较 {count} 处同规格孔，每段取 {depth} 个截面。"
            f"取样孔首段中心（总装 X、Y、Z）为（{loc}）mm。{reason}，不代表全孔最薄处或拧紧后的强度。")


def criterion(row):
    bands="、".join(f"Ø{b['diameter']:g} × 直段长 {b['length']:g}" for b in row["bands"])
    fit=""
    if shaft:=row.get("shaft"):
        fit=(f"与 {shaft['part']} 试配，模型外径 Ø{shaft['diameter']:g} mm。先量实物外径，"
             "断电轻试，卡住时不要强压。另核整件的夹持厚度与安装空间。")
    return (f"试印 {row['number']}（{row['part']} 局部，{row['material']}，原件局部 {row['up']} 朝上）。"
            f"孔段标称 {bands} mm。{_selection_text(row)}{m6_sample_backing.describe(row)}{fit}"
            "记录实际孔径、支撑能否清除、试配松紧和开裂情况。仅验证此处试样。")


def bench_rows(samples):
    for row in samples.get("rows",[]):
        parts=[row["part"]]
        if shaft:=row.get("shaft"):
            parts.append(shaft["part"])
        yield dict(id="sample/"+row["number"],parts=parts,criterion=criterion(row),status="untested")


def guide(samples):
    if not samples:
        return []
    out=["","### 整件打印前的局部试样",""]
    if samples["rows"]:
        out.extend(["以下文件由本版装配 STEP 裁取，按整件的成形方向和材料试切。按毫米、100% 导入，"
                    "先在实际设备上复核切片。试样另计耗材，不装机、不计入库存。"
                    "裁切改变了周围支撑和刚度，不能据此判断整件强度、孔距或装配已通过。","",
                    "|试样与原件|孔轴与孔段（直径 × 长度，mm）|材料与朝上轴|试切估算|","|---|---|---|---|"])
        for row in samples["rows"]:
            bands=" → ".join(f"Ø{b['diameter']:g} × {b['length']:g}" for b in row["bands"])
            estimates=row["estimates"]
            axis=row["bands"][0]["axis"].upper()
            peer=row.get("shaft")
            link=f" 与 {peer['part']} 试配（模型外径 Ø{peer['diameter']:g} mm）" if peer else ""
            out.append(f"| {row['file']} · {row['part']}{link} | 沿 +{axis}，{bands} | {row['material']} · {row['up']} | "
                       f"{estimates['filament_g']} g，{estimates['duration']}，支撑 {row['support_layers']} 层 |")
        for row in samples["rows"]:
            if text:=_selection_text(row)+m6_sample_backing.describe(row):
                out.extend(["",f"试印 {row['number']} · {text}"])
    if samples["skipped"]:
        ids="、".join(dict.fromkeys(row["part"] for row in samples["skipped"]))
        out.extend(["",f"{ids} 有局部试样未完成裁取或试切确认，未放入试制包。对应孔位仍需单独试印。"])
    return out+[""]
