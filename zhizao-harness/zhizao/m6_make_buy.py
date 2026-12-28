"""Compare two verified revisions, never substitute stock or inherit physical tests."""
from __future__ import annotations

import argparse
import json
from math import isfinite
from pathlib import Path
import re

from .m1_store import Store
from .m6_types import file_hash, ident


def requested(work,slot):
    """An explicit change of fabrication method never authorizes removing a part."""
    pid=slot["part"]
    if (not work.get("revision") or not work.get("requests") or slot.get("role")!="other"
            or any(slot.get(k) for k in ("included_with","feature_links","base_support","require_box"))
            or pid not in work.get("checked_shapes",{}) or pid in work.get("decision_pins",{})
            or pid in (work.get("selected") or {}) or pid in work.get("protected_interfaces",[])
            or any(s.get("included_with")==pid for s in (work.get("layout") or {}).get("slots",[]))
            or any(s.get("part")==pid and s.get("reference")
                   for s in work.get("integration",{}).get("slots",[]))):
        return None
    # Do not accept a bare mention of "print", an example, another part or a question.
    for clause in re.split(r"[，,。；;！!\n]",work["requests"][-1]):
        if re.search(r"不|别|不要|取消|禁止|能否|是否|可否|如果|假设|例如|比如|[吗呢?？]",clause):
            continue
        pattern=(rf"(?<![A-Za-z0-9_]){re.escape(pid)}(?![A-Za-z0-9_])\s*"
                 r"(?:从(?:外购|购买|采购)(?:的)?[\u4e00-\u9fff]{0,10})?"
                 r"(?:改为|改成|换成|换为|改用|转为)\s*(?:可|自己|自行|自制|用|3[Dd]|FDM|PETG|PLA|ABS|\s)*打印")
        if re.search(pattern,clause):
            return dict(part=pid,from_revision=work["revision"],quote=clause.strip(),mount=slot["mount"])
    return None


def review_conversion(work,active,report,gaps,risks):
    """A removed procurement slot must reappear in CAD, mates and sliced stock."""
    parts=report["measurements"]["parts"]
    for pid,item in work.get("make_instead",{}).items():
        if (not active or active.get("revision")!=item["from_revision"]
                or item["quote"] not in work["requests"][-1]
                or pid in active.get("interfaces",{}) or pid in report.get("interfaces",{})
                or pid in work.get("decision_pins",{})
                or any(pid in f.get("parts",[]) or f.get("part")==pid
                       for record in (active,report) for f in record.get("facts",[]))):
            gaps.append(f"{pid} 的来源或授权已变更。保留图纸和实测件，另建独立的打印方案。")
            continue
        sliced=report.get("systems",{}).get("prints",{}).get(pid,{})
        if (pid not in parts or item["mount"] not in parts or sliced.get("slice_status")!="pass"
                or any(r.get("part")==pid for r in work.get("source_items",[]))):
            gaps.append(f"{pid} 改为打印后仍须有同 ID 的实体和安装对象，完成本版试切并移除独立采购行。")
        prior=[m for m in active["design"].get("mates",[]) if pid in (m["a"],m["b"])]
        def pairs(mates):
            return [(m["kind"],m["a"],m["b"],m["axis"],m["count"]) for m in mates]
        current=pairs(report["design"].get("mates",[]))
        for key in pairs(prior):
            if key not in current:
                gaps.append(f"{pid} 改为打印后还须逐项复核原有安装和配合关系。")
                break
            current.remove(key)
        risks.append(f"{pid} 改为打印件，另验公差、强度和磨损，原备料、装配和试验结果不可直接沿用。")


def _revision(store,state,revision,part,source):
    if (type(revision) is not int or not 1<=revision<=state["revision"] or
            not store.verify(state,revision)["ok"]):
        raise ValueError("交付清单校验失败，须先复建或恢复完整的原版本")
    root=store.at(state,revision)
    report=json.loads((root/"engineering.json").read_bytes())
    book=json.loads((root/"workshop.json").read_bytes())
    if (any(r["revision"]!=revision or r["project"]!=store.base.name for r in (report,book))
            or book["assembly_sha256"]!=file_hash(root/"assembly.step")
            or book["status"]=="fail" or any(c["status"]=="fail" for c in report["checks"])):
        raise ValueError("试制手册、工程检查和总装须对应同一有效版本")
    items=[r for r in book["inventory"] if r["part"]==part]
    if len(items)!=1 or items[0]["source"]!=source or not items[0]["modeled"]:
        raise ValueError(f"r{revision:03d} 的 {part} 未按指定来源纳入总装")
    buy=[r for r in book["buy"] if r["part"]==part]
    info=dict(project=report["project"],revision=revision,part=part,source=source,
              manifest_sha256=state["history"][revision-1]["sha256"],
              assembly_sha256=book["assembly_sha256"],size_mm=items[0]["size_mm"],
              name=items[0]["name"],physical_status="pending")
    if source=="buy":
        if len(buy)!=1 or "print" in items[0]:
            raise ValueError("外购版须有唯一备料行，不能同时计入打印")
        info["purchase"]={k:buy[0].get(k) for k in ("line","name","needed","status","variant")}
    else:
        row=items[0]["print"]
        if (buy or row["slice_status"]!="pass" or
                row["stl_sha256"]!=file_hash(root/"print"/part/"print.stl")):
            raise ValueError("打印版须移除该件独立采购行，使用已试切的本版 STL")
        info["print"]={k:row[k] for k in ("material","up","estimates","stl_sha256","slice_status")}
    return root,report,info


def _solids(path):
    import cadquery as cq
    from .m1_geometry import _component, _identifier
    bodies={}
    for obj,name,loc,_ in cq.Assembly.load(str(path/"assembly.step")):
        key=_identifier(name.split("/")[-1])
        if key in bodies:
            raise ValueError("总装 STEP 中零件 ID 重复")
        bodies[key]=_component([obj.moved(loc)],cq)
    return bodies


def _comparison(before,after,part):
    """Compare world-space solids, including features invisible in a bounding box."""
    if part not in before or part not in after:
        raise ValueError("两份总装 STEP 都要包含待比较的零件")
    differences={}
    for key in sorted(before.keys() & after.keys()):
        a,b=before[key],after[key]
        delta=sum(abs(s.Volume()) for shape in (a.cut(b),b.cut(a)) for s in shape.Solids())
        if not isfinite(delta):
            raise ValueError("不能量化两版实体差异")
        differences[key]=round(delta,9)
    changed=sorted({k for k,d in differences.items() if d>1e-4} | (before.keys() ^ after.keys()))
    return dict(changed=changed,symmetric_difference_mm3=differences)


def _paths(motion):
    # The operation text should change with the fabrication method. Compare the
    # motions and physical insertion/tool paths without that human instruction.
    result={k:v for k,v in motion.items() if k not in ("assumptions","insertions","tools")}
    for name in ("insertions","tools"):
        result[name]=[{k:v for k,v in row.items() if k!="operation"} for row in motion.get(name,[])]
    return result


def compare(project,buy_revision,print_revision,part):
    """Read-only, same-project comparison of one purchased and one printed release."""
    part=ident(part)
    base=Path(project).resolve()
    if not (base/".m1"/"state.json").is_file():
        raise ValueError("请选择已有版本的工程")
    store=Store(base)
    state=store.read()
    buy,a,first=_revision(store,state,buy_revision,part,"buy")
    printed,b,second=_revision(store,state,print_revision,part,"print")
    before,after=_solids(buy),_solids(printed)
    for solids,report in ((before,a),(after,b)):
        if set(solids)!=set(report["measurements"]["parts"]):
            raise ValueError("零件清单与总装 STEP 读回不一致")
    geometry=_comparison(before,after,part)
    same_motion=_paths(a["design"].get("motion") or {})==_paths(b["design"].get("motion") or {})
    same_mates=a["design"].get("mates")==b["design"].get("mates")
    same_control=(a["design"].get("systems") or {}).get("control")==(b["design"].get("systems") or {}).get("control")
    return dict(buy=first,print=second,geometry=geometry,same_motion=same_motion,same_mates=same_mates,
                same_control=same_control,
                status="same_nominal_geometry" if not geometry["changed"] and same_motion and same_mates and same_control
                       else "review_changes",
                scope="比较两版总装各实体的双向差集和运动声明。只能说明名义几何差异。"
                      "外购公差、打印偏差、耐磨、载荷、寿命和实物配合需分别确认。旧库存和试装记录不得跨版本沿用。")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description="核对同一零件的外购和打印交付版")
    parser.add_argument("project")
    parser.add_argument("part")
    parser.add_argument("--buy",type=int,required=True)
    parser.add_argument("--print",dest="printed",type=int,required=True)
    args=parser.parse_args()
    print(json.dumps(compare(args.project,args.buy,args.printed,args.part),ensure_ascii=False,indent=2,allow_nan=False))
