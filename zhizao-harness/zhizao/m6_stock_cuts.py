"""Bind declared rectangular cut pieces to stock, using this revision's STEP readback."""
from __future__ import annotations

import math

from .m6_types import ident, label, num, obj, seq

PROMPT = """
用片材、卷材裁出的独立矩形实体须在 systems.stock_cuts 声明来源。每行原料一组
{line:从1起的备料行号,material:与本行name完全相同,thickness_mm:设计厚度,parts:[裁片零件ID,...]}。
只用于未绑定整件的原料行和轴对齐的实心长方体，厚度取最短边。勿把裁片另列外购、打印或随件。
裁切尺寸由 STEP 读回。只算各片长边沿卷长逐片裁切的净用量，实际余量、材料方向和工艺待核。
"""


def derive(report, items):
    """Do not infer a source, the number of rolls or a usable width from prose."""
    design=report["design"]
    raw=(design.get("systems") or {}).get("stock_cuts",[])
    if raw==[]:
        return []
    groups=[]
    used=set()
    lines=set()
    modeled={p["id"] for p in design["parts"] if not p.get("code","").startswith("asset:")}
    excluded={p.get("part") for p in items}
    excluded.update(p.get("part") for p in (design.get("systems") or {}).get("prints",[]))
    excluded.update(s.get("part") for s in report.get("integration",{}).get("slots",[]) if s.get("included_with"))
    for group in seq(raw,16,"裁切原料"):
        obj(group,"line material thickness_mm parts","裁切原料")
        line=num(group.get("line"),"原料行号",1,len(items),integer=True)
        material=label(group.get("material"),100)
        stock=items[line-1]
        if (line in lines or stock.get("name")!=material or stock.get("part")
                or stock.get("line",line) not in (0,line)):
            raise ValueError("每种裁切原料须绑定唯一、同名且未作为整件安装的备料行，请复核行号与名称。")
        lines.add(line)
        thickness=num(group.get("thickness_mm"),"裁片设计厚度",0.001,10000)
        pieces=[]
        for key in seq(group.get("parts"),16,"裁片零件",1):
            pid=ident(key)
            if pid in used or pid not in modeled or pid in excluded:
                raise ValueError(f"{pid} 的裁片来源无效、重复或与外购、打印件冲突。")
            used.add(pid)
            part=report["measurements"]["parts"].get(pid,{})
            size=seq(part.get("size"),3,"裁片 STEP 尺寸",3)
            t,w,h=sorted(num(x,"裁片尺寸",0.0001) for x in size)
            if (part.get("solids")!=1 or not math.isclose(part.get("volume",0),t*w*h,rel_tol=1e-7)
                    or not math.isclose(t,thickness,abs_tol=1e-5)):
                raise ValueError(f"{pid} 的 STEP 读回与声明厚度或矩形实体不符，不能按外包尺寸裁切。")
            pieces.append({"part":pid,"width_mm":round(w,6),"length_mm":round(h,6)})
        groups.append({"line":line,"material":material,"thickness_mm":thickness,"pieces":pieces,
                       "width_mm":max(p["width_mm"] for p in pieces),
                       "length_mm":round(sum(p["length_mm"] for p in pieces),6)})
    return groups


def note(group):
    return (f"矩形裁片共 {len(group['pieces'])} 件，设计厚 {group['thickness_mm']:g} mm。"
            f"沿长边逐片裁切，净料宽 {group['width_mm']:g} mm、长 {group['length_mm']:g} mm。"
            "另留切缝、修边和试作余量，核对材料方向、实厚与可用幅宽。")


def assign(groups, inventory, buy):
    parts={row["part"]:row for row in inventory}
    for group in groups:
        n=group["line"]
        row=buy[n-1]
        if row["line"]!=n or row["name"]!=group["material"] or row.get("part"):
            raise ValueError("裁切原料与本版备料表不一致。")
        row["cut_note"]=note(group)
        for piece in group["pieces"]:
            part=parts.get(piece["part"])
            if not part or part["source"]!="unknown" or not part["modeled"] or part.get("included_with"):
                raise ValueError(f"{piece['part']} 已有其他来源，不能重复申报为裁片。")
            part.update(source="cut",stock_line=n,cut_mm=[piece["length_mm"],piece["width_mm"],group["thickness_mm"]])


def verify(report, book):
    """Read the material identity, per-part instructions and order again before packing."""
    groups=derive(report,book["buy"])
    if groups!=(report.get("systems") or {}).get("stock_cuts",[]):
        raise ValueError("裁片与本版 STEP 尺寸或原料行不符。")
    expected={p["part"]:(g["line"],[p["length_mm"],p["width_mm"],g["thickness_mm"]])
              for g in groups for p in g["pieces"]}
    actual=[p for p in book["inventory"] if p["source"]=="cut" or "stock_line" in p or "cut_mm" in p]
    notes=[(r["line"],r["cut_note"]) for r in book["buy"] if "cut_note" in r]
    if (len(expected)!=len(actual) or {p["part"] for p in actual}!=set(expected)
            or any(not p.get("modeled") or p.get("included_with") for p in actual)
            or any(p["source"]!="cut" or expected[p["part"]]!=(p.get("stock_line"),p.get("cut_mm")) for p in actual)
            or sorted((g["line"],note(g)) for g in groups)!=notes):
        raise ValueError("试制包中的裁片明细、用量或原料行与本版不符。")
