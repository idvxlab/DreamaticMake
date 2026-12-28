"""One build and optional fit coupons. Slicing is evidence of demand, never inventory."""
from __future__ import annotations

from decimal import Decimal
import json
import re
from unicodedata import normalize

from . import printability
from .m6_types import check, ident, num


_COLOR=r"(?:[\u4e00-\u9fffA-Za-z]{1,11}色|#[0-9A-Fa-f]{6})"
_MASS=re.compile(rf"({_COLOR})?\s*([0-9]{{1,6}}(?:\.[0-9]{{1,4}})?)\s*(g|克|kg|千克|公斤)",re.I)


def color_label(value):
    """Keep free-form finish or vendor names out of the material key."""
    if not isinstance(value,str) or not re.fullmatch(_COLOR,value):
        raise ValueError("filament_color 应写单一耗材色名（如 蓝色）或 #RRGGBB")
    return value.upper()


def _seconds(value):
    hit=re.fullmatch(r"\s*(?:(\d+)d\s*)?(?:(\d+)h\s*)?(?:(\d+)m\s*)?(?:(\d+)s)?\s*",str(value))
    if hit:
        return sum(int(n or 0)*factor for n,factor in zip(hit.groups(),(86400,3600,60,1))) or None


def _lots(items):
    """Only an explicit filament line, named material and exact weight. Never infer a spool size."""
    lots={}
    for i,item in enumerate(items,1):
        name=normalize("NFKC",item["name"]).upper()
        if not re.search(r"耗材|打印丝|打印线材|FILAMENT",name):
            continue
        materials=re.findall(r"(?<![A-Z])(?:PLA|PETG|ABS)(?![A-Z0-9+_-])",name)
        if len(materials)!=1:
            continue
        qty=normalize("NFKC",item.get("quantity") or item.get("needed") or "")
        weights=[_MASS.fullmatch(t.strip()) for t in re.split("[、,;]",qty)]
        if any(not w or Decimal(w[2])<=0 for w in weights):
            continue
        for w in weights:
            key=materials[0],(w[1] or "").upper()
            mass=Decimal(w[2])*(1000 if w[3].lower() in ("kg","千克","公斤") else 1)
            lots.setdefault(key,[]).append((i,mass))
    return lots


def _color(part,row,colors):
    if "filament_color" in row:
        return color_label(row["filament_color"]),"design"
    rgb=part.get("color","").upper()
    if not re.fullmatch(r"#[0-9A-F]{6}",rgb):
        return "颜色待定","unknown"
    # Older projects have only preview colors. Restrict estimates to neutral
    # dark/light previews when the bill itself calls for the matching color.
    if rgb not in colors:
        channels=[int(rgb[n:n+2],16) for n in (1,3,5)]
        if max(channels)-min(channels)<=24:
            if max(channels)<=72 and "黑色" in colors:
                return "黑色","preview"
            if min(channels)>=230 and "白色" in colors:
                return "白色","preview"
    return rgb,"preview"


def _mass(row):
    return Decimal(str(num(row["estimates"]["filament_g"],"试切用量",1e-8)))


def _time(seconds):
    if not seconds:
        return "时间待估"
    h,left=divmod(seconds,3600)
    m,s=divmod(left,60)
    return (f"{h} 小时 " if h else "")+f"{m} 分 {s} 秒"


def derive(report,items):
    prints=report.get("systems",{}).get("prints",{})
    if not prints:
        return {}
    parts={p["id"]:p for p in report["design"]["parts"]}
    lots=_lots(items)
    groups={}
    missing=[]
    for key,row in prints.items():
        if row.get("slice_status")!="pass":
            missing.append(key)
            continue
        material=row["material"]
        color,basis=_color(parts[key],row,{c for m,c in lots if m==material})
        group=groups.setdefault((material,color),dict(parts=[],samples=[],assumed=False))
        group["parts"].append(key)
        group["assumed"]|=basis!="design"
    for row in report.get("fit_samples",{}).get("rows",[]):
        matches=[g for g in groups.values() if row["part"] in g["parts"]]
        if len(matches)!=1 or row["material"]!=prints[row["part"]]["material"]:
            raise ValueError("试样缺少同材料的整件试切依据")
        matches[0]["samples"].append(row["number"])
    samples={r["number"]:r for r in report.get("fit_samples",{}).get("rows",[])}
    def totals(rows):
        durations=[_seconds(r["estimates"].get("duration")) for r in rows]
        return sum((_mass(r) for r in rows),Decimal(0)),None if None in durations else sum(durations)
    rows=[]
    for (material,color),g in groups.items():
        whole,t1=totals([prints[k] for k in g["parts"]])
        extra,t2=totals([samples[k] for k in g["samples"]])
        g.update(material=material,color=color,parts_g=float(whole),samples_g=float(extra),
                 total_g=float(whole+extra),parts_s=t1,samples_s=t2)
        matching=lots.get((material,color),[])
        # A single unnamed weight is not evidence of a particular color.
        if len(matching)==1 and not missing and not lots.get((material,"")):
            line,planned=matching[0]
            margin=planned-whole-extra
            g.update(line=line,planned_g=float(planned),margin_g=float(margin))
        suffix="（按预览暂分色）" if g["assumed"] else ""
        text=f"{material} {color}{suffix} · 整件 {whole:f} g，试样 {extra:f} g，合计 {whole+extra:f} g"
        if "line" in g:
            text+=f"。清单第 {line} 行计划 {planned:f} g，"+("差 " if margin<0 else "预计余 ")+f"{abs(margin):f} g"
        else:
            text+="。未对应到唯一的同色备料克数"
        g["text"]=text+"。"
        rows.append(g)
    mass,elapsed=totals([r for r in prints.values() if r.get("slice_status")=="pass"])
    extra,more=totals(list(samples.values()))
    total_seconds=None if None in (elapsed,more) else elapsed+more
    summary=("仅已试切部分" if missing else "单机逐件试切")+f" · 整件 {mass:f} g，试样 {extra:f} g，共 {mass+extra:f} g。"
    summary+=f"整件用时 {_time(elapsed)}。"
    if samples:
        summary+=f"含试样共 {_time(total_seconds)}。"
    return dict(revision=report["revision"],project=report["project"],summary=summary,groups=rows,
                missing=missing,parts_g=float(mass),samples_g=float(extra),parts_s=elapsed,samples_s=more,
                total_g=float(mass+extra),total_s=total_seconds)


def apply(report,work):
    plan=derive(report,work.get("source_items",[]))
    if not plan:
        return
    report["filament"]=plan
    for i,g in enumerate(plan["groups"]):
        if "margin_g" not in g:
            continue
        check(report["checks"],"filament/"+str(i),"同色耗材备料量",
              None if g["assumed"] else g["margin_g"]>=0,
              g["text"]+"按本版试切估算，备料量不代表实际库存。",g["parts"],g["margin_g"],"g")


def guide(plan):
    if not plan:
        return []
    lines=["","### 打印备料与单机时间","",plan["summary"],""]
    for g in plan["groups"]:
        ids="、".join(g["parts"])
        if g["samples"]:
            ids+="，试样 "+"、".join(g["samples"])
        lines.append("- "+g["text"]+"对应 "+ids+"。")
    if plan["missing"]:
        lines.append("- 试切缺失，未计入合计的零件有 "+"、".join(plan["missing"])+"。")
    lines+=["","每个整件和所列试样各印一次，按同版切片估算，含生成的支撑。未计失败重印、换料和人工时间。"
            "清单用量不代表手头库存。按预览暂分的颜色须与实物线材核对。",""]
    return lines


def verify(stage,key,record,inventory,read):
    """Rebind the full print and its estimates at export, just as for a fit sample."""
    key=ident(key)
    name=f"print/{key}/print-preflight.json"
    if record.get("report")!=name or not record.get("report_sha256"):
        raise ValueError("缺少本版整件试切回执")
    proof=json.loads(read(stage,name,expected=record["report_sha256"]))
    split=printability.extrusion_mass(proof["slicing"],proof["settings"])
    if (record.get("extrusion_mass")!=split or
            ("extrusion_mass" in proof["slicing"] and not split)):
        raise ValueError("试切本体与支撑用量和本版回执不符")
    if (record["part"]!=key or proof["stl_sha256"]!=record["stl_sha256"] or proof["source_stl"]!="print.stl"
            or proof["settings"]!=printability._profile(record["material"]) or not proof["manifold"]
            or any(proof["slicing"][k]!=record[k] for k in ("estimates","object_layers","support_layers"))
            or not record["object_layers"] or any(inventory.get(k)!=record.get(k) for k in
                ("material","up","stl_sha256","report","report_sha256","estimates","support_layers","filament_color"))):
        raise ValueError("整件试切回执与备料表或同版 STL 不一致")
