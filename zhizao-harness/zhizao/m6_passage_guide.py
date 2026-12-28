"""Version-bound, operator-facing summaries of straight rectangular passage trials."""
from __future__ import annotations

import math
import re

from .m1_rules import digest
from .m2_purchase import plain


_CONTACT_MM = 1e-6
_ID = re.compile(r"[0-9a-f]{16}")
_HASH = re.compile(r"[0-9a-f]{64}")


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _vector(v, n):
    return isinstance(v, list) and len(v)==n and all(_number(x) for x in v)


def _hash(value):
    return isinstance(value, str) and _HASH.fullmatch(value)


def _source_project(spec,row,project):
    # The original design's revision can exceed r001 after a self-contained
    # rebuild. Only a project name bound by the criterion digest can say so.
    origin=spec.get("source_project",project)
    if (not isinstance(origin,str) or not origin.strip() or origin.strip()!=origin
            or origin in (".","..") or re.search(r"[\\/:\x00-\x1f]",origin)
            or row.get("source_project",origin)!=origin):
        raise ValueError("通道参考来源工程无效或与复核记录不一致")
    return origin if origin.casefold()!=project.casefold() else None


def _axes(row):
    origin, direction, width, travel = (row.get(k) for k in ("start_mm","direction","width_axis","travel_mm"))
    return (all(_vector(v,3) for v in (origin,direction,width)) and _number(travel) and travel>0
            and abs(math.hypot(*direction)-1)<1e-5 and abs(math.hypot(*width)-1)<1e-5
            and abs(sum(a*b for a,b in zip(direction,width)))<1e-5)


def _neighbors(row,names):
    """When the host retained pair witnesses, bind the displayed minimum to them."""
    if "pairs" not in row:
        return []
    pairs=row["pairs"]
    if not isinstance(pairs,list) or any(not isinstance(p,dict) or p.get("part") not in names
            or p.get("status") not in ("contact","interference","clear")
            or not _number(p.get("distance_mm")) or p["distance_mm"]<0 for p in pairs):
        raise ValueError("通道的逐件检查不完整")
    indexed={p["part"]:p for p in pairs}
    target=indexed.pop(row["part"],None)
    closest=min((p["distance_mm"] for p in indexed.values()),default=None)
    if (len(indexed)+1!=len(pairs) or not target or (target["status"]=="contact")!=row["target_contact"]
            or closest!=row["nearest_other_mm"]
            or sorted(k for k,p in indexed.items() if p["status"]=="contact")!=sorted(row["contacts"])
            or sorted(k for k,p in indexed.items() if p["status"]=="interference")!=sorted(row["blockers"])):
        raise ValueError("通道净距或接触部位与逐件检查不一致")
    return sorted(k for k,p in indexed.items() if p["distance_mm"]==closest)


def records(report, assembly_sha256):
    """Use only matching receipts, never infer a verdict from a line of model prose."""
    declarations=report["design"].get("passages",[])
    items=report.get("passage_checks",[])
    checks=[c for c in report.get("checks",[]) if c.get("id","").startswith("passage/")]
    if not declarations and not items and not checks:
        return []
    by_id={c["id"]:c for c in checks}
    if (not isinstance(declarations,list) or not isinstance(items,list)
            or not len(declarations)==len(items)==len(checks)==len(by_id)
            or not _hash(assembly_sha256)):
        raise ValueError("通道声明、复核记录和本版装配 STEP 不完整")
    revision=report["revision"]
    names={p["id"]:p["name"] for p in report["design"]["parts"]}
    out=[]
    for spec,row in zip(declarations,items):
        pid=spec.get("part")
        key=spec.get("id")
        size=spec.get("section_mm")
        source=spec.get("source_revision")
        origin=_source_project(spec,row,report["project"])
        check=by_id.pop(f"passage/{key}",None)
        if (not isinstance(key,str) or not _ID.fullmatch(key) or not check
                or not isinstance(pid,str) or not _hash(spec.get("candidate"))
                or not _hash(spec.get("candidate_sha256")) or type(spec.get("reference_only")) is not bool
                or type(source) is not int or source<1 or source>revision and not origin
                or not _vector(size,2) or min(size)<=0
                or any(row.get(k)!=spec[k] for k in ("id","part","section_mm","source_revision","reference_only","candidate_sha256"))
                or not _vector(row.get("section_mm"),2) or type(row.get("source_revision")) is not int
                or type(row.get("reference_only")) is not bool
                or type(row.get("revision")) is not int or row["revision"]!=revision
                or row.get("assembly_sha256")!=assembly_sha256 or row.get("criterion_sha256")!=digest(spec)):
            raise ValueError("通道复核与本版装配 STEP、参考件或检查要求不一致")
        status=row.get("status")
        nearest=row.get("nearest_other_mm")
        blockers,contacts=row.get("blockers"),row.get("contacts")
        if (status not in ("pass","fail") or status!=check.get("status")
                or check.get("criterion",row["criterion_sha256"])!=row["criterion_sha256"]
                or check.get("unit","mm")!="mm" or check.get("detail",row.get("detail"))!=row.get("detail")
                or "nearest_other_mm" not in row or "value" not in check or check["value"]!=nearest
                or nearest is not None and (not _number(nearest) or nearest<0 or not _number(check["value"]))
                or type(row.get("target_contact")) is not bool
                or not isinstance(blockers,list) or not isinstance(contacts,list)
                or any(not isinstance(x,str) or x not in names or x==pid for x in blockers+contacts)
                or status=="pass" and (pid not in names or not _axes(row) or not row["target_contact"]
                   or nearest is None or nearest<=_CONTACT_MM or blockers or contacts)):
            raise ValueError("通道复核与目标贴靠、邻件净距或数字检查不一致")
        # Source documents, paths, provider keys and any private notes stay in the project.
        public={k:row[k] for k in ("id","revision","part","section_mm","source_revision","reference_only",
                "assembly_sha256","candidate_sha256","criterion_sha256","status","nearest_other_mm",
                "target_contact","blockers","contacts")}
        if _axes(row):
            public.update({k:row[k] for k in ("start_mm","direction","width_axis","travel_mm")})
        if origin:
            public["source_project"]=origin
        if nearest_parts:=_neighbors(row,names):
            public["nearest_parts"]=nearest_parts
        if "reference_seat" in row:
            seat=row["reference_seat"]
            if (not isinstance(seat,dict) or seat.get("assembly_sha256")!=assembly_sha256
                    or seat.get("part")!=pid or seat.get("mount") not in names or seat["mount"]==pid
                    or seat.get("status") not in ("unknown","measured")):
                raise ValueError("参考件承面记录与装配不符")
            summary={k:seat[k] for k in ("status","mount")}
            if seat["status"]=="measured":
                if (not all(_number(seat.get(k)) for k in ("area_mm2","gap_mm","reference_area_mm2"))
                        or not 0<seat["area_mm2"]<=seat["reference_area_mm2"]+1e-6 or seat["gap_mm"]<0
                        or not _vector(seat.get("normal"),3) or abs(math.hypot(*seat["normal"])-1)>1e-6):
                    raise ValueError("参考件承面面积、方向或间隙无效")
                summary.update({k:seat[k] for k in ("area_mm2","gap_mm","normal")})
            public["reference_seat"]=summary
        public["name"]=" ".join(plain(names.get(pid,pid)).split())
        public["detail"]=" ".join(plain(row.get("detail") or "").split())[:320]
        out.append(public)
    return out


def _vec(values, sep="，"):
    return sep.join(f"{n:.8g}" for n in values)


def guide(rows, md):
    if not rows:
        return []
    lines=["### 直通空间复核","",
           "以下是参考件的几何试算，未据此选定型号，也未完成实物试配或电气验证。"
           "净距只算目标件以外的已建模零件，与邻件接触时没有间隙。制造偏差和装配余量仍须实测。",""]
    for number,row in enumerate(rows,1):
        size=_vec(row["section_mm"]," × ")
        verdict="数字检查通过" if row["status"]=="pass" else "未通过，暂停试装"
        source=f"r{row['source_revision']:03d}"
        if row.get("source_project"):
            source=f"原工程「{md(row['source_project'])}」{source}。本工程 r{row['revision']:03d} 已另行复核，两版资料勿混用"
        lines.append(f"- **通道 {number} · {md(row['name'])}（{md(row['part'])}）**　"
                     f"截面宽 × 高 {size} mm。{verdict}。参考依据来自 {source}。")
        nearest=row["nearest_other_mm"]
        contact="已贴靠目标件" if row["target_contact"] else "未确认贴靠目标件"
        gap=f"{nearest:.8g} mm" if nearest is not None else "待核"
        where="（最近为 "+md("、".join(row["nearest_parts"]))+"）" if row.get("nearest_parts") else ""
        lines.append(f"  - {contact}。与其余零件的最小净距为 {gap}{where}。")
        if seat:=row.get("reference_seat"):
            if seat["status"]=="measured":
                lines.append(f"  - 参考件与 {md(seat['mount'])} 承面的重叠投影约 {seat['area_mm2']:.2f} mm²，"
                             f"两面相距 {seat['gap_mm']:.6g} mm。投影不能证明贴合或强度。固定前先试放，核对垫层厚度、翘动和插拔受力。")
            else:
                lines.append("  - 未能确定唯一承面。请检查实际支撑位置和固定方式。")
        for field,label in (("blockers","发生干涉"),("contacts","发生接触")):
            if row[field]:
                lines.append(f"  - {label}的零件有 "+md("、".join(row[field]))+"。")
        if "start_mm" in row:
            lines.append(f"  - 总装 XYZ 起点（{_vec(row['start_mm'])}）mm，沿外移方向（{_vec(row['direction'])}）"
                         f"检查 {row['travel_mm']:.8g} mm。截面宽度方向（{_vec(row['width_axis'])}）。")
        else:
            lines.append("  - 位置或方向证据不全，须重新检查。")
        if row["status"]!="pass" and row["detail"]:
            lines.append("  - "+md(row["detail"]))
    if all(r["status"]=="pass" for r in rows):
        lines.extend(["","正式固定前先断电，用实际配套件核对外形、偏心和伸入长度。沿通道试进和退出，有阻力就停止，切勿强压。"])
    lines.append("")
    return lines


def bench_rows(report):
    parts={c["id"]:c.get("parts",[]) for c in report.get("checks",[]) if c.get("id","").startswith("passage/")}
    for index,row in enumerate(report.get("passage_checks",[]),1):
        if row["status"]!="pass":
            continue
        key="passage/"+row["id"]
        yield dict(id=key,parts=list(dict.fromkeys([row["part"],*parts.get(key,[])])),status="untested",
                   criterion=f"断电实测通道 {index} 与配套件。参考截面宽 × 高 {_vec(row['section_mm'],' × ')} mm。"
                             "固定前核实偏心和伸入长度，试进、退出均无卡碰，记录最小间隙。遇阻停止。"+
                             ("同时核对支承面、固定层厚度和插拔时是否翘动。" if row.get("reference_seat") else ""))
