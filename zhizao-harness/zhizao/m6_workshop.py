"""Generate an offline, revision-bound trial-build packet from the candidate's own evidence."""
from __future__ import annotations

from html import escape
from pathlib import Path
import re

from . import m2_purchase, m2_sourcing, m2_study, m6_control, m6_fasteners, m6_systems, m6_wire_lengths
from . import m6_fit_samples, m6_isolation, m6_filament, m6_assembly, m6_wire_plan, m6_reserve_guidance
from . import m6_support_guidance, m6_passage_guide, m6_avr, m2_supply, m6_input
from .m6_types import file_hash, store
from .m2_purchase_notes import selection_note

_STATE = {"pass":"数字检查通过", "pending":"待验证", "fail":"不通过", "skipped":"未执行"}
_MARKET = {"Taobao":"淘宝","JD":"京东","Amazon":"亚马逊"}
_MATERIAL_TESTS = {
    "heat":"核对使用温度和材料长期耐温",
    "trial":"检查层间强度并做负载试验",
    "wall":"试印并量取斜面、曲面和局部薄壁",
    "holes":"试印后检查孔径、贯通和收缩",
    "process":"按实际牌号校准喷嘴和热床温度",
}
_MODE = {"while_low":"低电平期间工作，恢复高电平后停止输出",
         "while_high":"高电平期间工作，恢复低电平后停止输出",
         "toggle_low":"用低电平触发切换，分别测试启动和停止"}
_BUDGET = re.compile(r"(?:预算|总价|总费用|总成本)\s*(?:上限|为|控制在|不超过|最多|不高于|约为|约|限制在|[：:≤=])?"
                     r"\s*[¥￥]?\s*(\d{1,7}(?:\.\d{1,2})?)\s*(?:元|块钱|人民币)(?!起)")


def _plain(value):
    # Keep external Markdown, destinations and multiline commands out of the offline guide.
    return " ".join(m2_purchase.plain(str(value)).split())


def _md(value):
    return re.sub(r"([\\\x60*\[\]|!~]|(?<!\w)_|_(?!\w))",r"\\\1",escape(_plain(value),quote=False)).replace("\\|","&#124;")


def _vec(values,sep=", "):
    return sep.join(f"{n:.4f}".rstrip("0").rstrip(".") for n in values) if values else "待测"


def _buy(work,base,report=None):
    """Freeze bill order. Never issue links, reuse a different line or promote a stale offer."""
    from . import m1_head_options, m2_fit, m2_packs, m2_requirements, m2_processing, m6_stock_limits
    records=[]
    requests=work.get("requests") or [entry["text"] for entry in (report or {}).get("requirements",[])
                                      if isinstance(entry.get("text"),str)]
    allowed=m2_supply.policy(dict(work,requests=requests))["allowed"]
    head_notes=m1_head_options.notes(report or {})
    screw_lines={g.get("line") for g in ((report or {}).get("systems") or {}).get("fasteners",{}).get("groups",[])}
    batch=work.get("batch") or work.get("order_id")
    layout=((report or {}).get("integration") or {}).get("layout")
    circuit=((report or {}).get("systems") or {}).get("circuit")
    if layout:
        from . import m2_plug_fit
        values=dict(items=work.get("source_items",[]),design={**report["design"],"layout":layout},
                    _plug_trial=m2_plug_fit.bind(report,work.get("source_items",[])),
                    requests=work.get("requests",[]),checks=report["checks"],
                    interfaces=report.get("interfaces",{}),readback=report["measurements"])
    for number,item in enumerate(work.get("source_items",[]),1):
        source=work.get("sourcing",{}).get(m2_sourcing.key(item),{})
        study=source.get("study") or {}
        bound=(batch and work.get("revision")==base and study.get("order")==batch
               and study.get("binding")==m2_study.binding(item) and study.get("revision")==base)
        row={"line":number,"part":item.get("part",""),"name":_plain(item["name"]),
             "selection_note":_plain(item.get("detail",""))[:360],
             "needed":_plain(item.get("quantity") or "待核量"),"pack_count":None,"unit_price_cny":None,
             "platforms":[],"supply_status":"unverified",
             "requirements":[{"basis":s["basis"],"value":_plain(s["value"])} for s in item.get("specs",[])],
             "status":"pending","decision":"查清款式和接口","variant":None}
        if layout:
            ctx=m2_fit.context(item,values)
            row["requirements"]=[{"basis":s["basis"],"value":_plain(s["value"])}
                for s in (m2_requirements.layout_spec(raw,item,layout) for raw in item.get("specs",[]))]
            row["criteria"]=[_plain(r["label"]) for r in ctx["requirements"] if r["hard"]]
            if ctx.get("drive_target"):
                row["drive_target"]=_plain(ctx["drive_target"])
            if note:=m2_fit.mounting_note(ctx):
                row["mounting_note"]=_plain(note)
        if number in head_notes:
            row["seat_note"]=head_notes[number]
        if note:=m2_processing.note(item):
            row["processing_note"]=note
            if finish:=m2_processing.head_diameter(item):
                row["finish_head"]=finish
        elif number in screw_lines and (note:=m6_stock_limits.fit_note(item)):
            row["stock_fit_note"]=note
        row["selection_note"]=_plain(selection_note(row["selection_note"],row.get("criteria"),
                                                  circuit=circuit,line=number,name=row["name"]))
        if study and not bound:
            row["decision"]="历史选型，需按本版重查"
        elif bound:
            review=study.get("review") or {}
            row["status"]=status=review.get("status","pending")
            row["decision"]={"mismatch":"有冲突，先换件","blocked":"资料不足，待补查",
                             "pending":"需更新选型记录","verified":"本次所查规格有依据"}.get(status,"待核对")
            row["gaps"]=[_plain(g) for g in review.get("gaps",[])]
            choices=[c for c in study.get("choices",[]) if c.get("review",{}).get("status")=="verified"]
            choice=choices[0] if choices else {}
            detail=choice.get("detail") or {}
            if status=="verified":
                expired=m2_study.offer_expired(study,detail)
                interface=(report or {}).get("interfaces",{}).get(item.get("part"))
                if (study.get("verified") and study.get("stage")=="read" and detail.get("selected")
                        and detail.get("version") and m2_study.reference_current(study,detail)
                        and (not expired or m2_fit.current_review(study,interface))):
                    gaps=[]
                    if layout:
                        gaps=m2_fit.release_gaps(ctx,study,choice)
                    elif review.get("choice_basis") and not m2_fit.current_review(study,interface):
                        gaps=["款式或接口证据版本已变更"]
                    if gaps:
                        row.update(status="blocked",decision="按本版设计重新核对",gaps=[_plain(g) for g in gaps])
                        records.append(row)
                        continue
                    row.update(variant=_plain(detail["selected"]),source_revision=base,
                               evidence_version=detail["version"],observed_at=detail.get("observed_at"),
                               checks=[{"label":_plain(c["label"]),"source":_plain(c.get("source",""))}
                                       for c in choice["review"].get("checks",[]) if c["status"]=="pass"])
                    if expired:
                        row.update(offer_stale=True,supply_status="expired",decision="仅作工程参考，购买前重查链接、款式、包装、价格及库存")
                    elif site:=m2_supply.matched_listing(study,choice,allowed):
                        row.update(platforms=[_MARKET[site]],supply_status="domestic_listing",
                                   decision="已核对大陆平台同款规格，库存、价格和配送待核")
                    else:
                        row.update(decision="工程规格已核对，大陆平台同款待查")
                    if row["platforms"] and (pack:=m2_packs.estimate(item.get("quantity"),detail)):
                        row.update(pack_count=pack["pack_count"],units_per_pack=pack["units_per_pack"],
                                   piece_unit=pack["piece_unit"],pack_unit=pack["pack_unit"],
                                   surplus_units=pack["surplus_units"],pack_source=pack["source"])
                else:
                    row.update(status="pending",decision="款式或来源已变，需复查")
        if m2_purchase.self_supplied(item):
            row.update(status="self_supplied",supply_status="self_supplied",decision="自备，不另购。核对数量、规格和实际接口。",
                       platforms=[],variant=None,pack_count=None,unit_price_cny=None)
        elif row["status"]=="pending" and layout:
            from .m2_desktop_plan import fresh, matching
            for comparison in report["integration"].get("desktop_review",[]):
                ref=comparison["source"]
                changed=(comparison["status"]=="changed" and ref.get("part") and ref["part"]==item.get("part")
                         and sum(i.get("part")==ref["part"] for i in work["source_items"])==1)
                if changed or matching(ref,work["source_items"]) is item:
                    if (comparison["adopted"] and type(report.get("revision")) is int
                            and comparison.get("checked_revision")==report["revision"]):
                        row.update(variant=_plain(ref["variant"]),supply_status="design_reference",
                                   decision=f"参考 r{ref['revision']:03d} 同款标注复核设计，购买前另核实",
                                   gaps=[_plain(comparison["next"])])
                        site=m2_supply.domestic(ref.get("url"))
                        if (site and site in allowed and site==ref.get("platform") and fresh(ref)
                                and ref.get("receipt") and comparison.get("status") in ("conditional","recommend")):
                            # This records the design input, not a verified offer. The
                            # purchase CSV must still leave SKU, pack and channel open.
                            row.update(desktop_reference=site,source_revision=ref["revision"],
                                       observed_at=ref["observed_at"],evidence_version=ref.get("proof") or ref["receipt"],
                                       decision=f"已按 r{ref['revision']:03d} 清单的{_MARKET[site]}同款标注试排，购买前仍须核对")
                    else:
                        row.update(decision=_plain(comparison["summary"]))
                    break
        records.append(row)
    # A purely mechanical design can start with a manufacturer's solid and
    # never visit a merchant. Record the physical need without inventing a
    # listing, pack size, inventory count, link, or platform lookup.
    if report and not report.get("integration") and not circuit:
        covered={row["part"] for row in records}
        for part in report["design"]["parts"]:
            pid=part["id"]
            source=report.get("interfaces",{}).get(pid,{})
            if (pid in covered or source.get("kind")!="step" or not source.get("document")
                    or not source.get("asset_id") or part.get("code")!="asset:"+source["asset_id"]):
                continue
            records.append(dict(line=len(records)+1,part=pid,name=_plain(part["name"]),
                needed="1 件",status="pending",variant=None,platforms=[],requirements=[],
                pack_count=None,unit_price_cny=None,asset_id=source["asset_id"],document=source["document"],
                decision="厂商模型仅供设计参考，大陆平台同款待查",supply_status="design_reference",
                selection_note="对应总装中的一件。核对 "+_plain(source.get("name") or part["name"])+" 的实物接口和版本。",
                gaps=["实物尺寸、配合和包装数量待核"]))
    return records


def _estimate(report,buy):
    # M2 deliberately does not turn page prices into durable quotes. A missing price is unknown.
    requests=[entry["text"] for entry in report.get("requirements",[]) if isinstance(entry.get("text"),str)]
    match=next((m for text in reversed(requests) if (m:=_BUDGET.search(text))),None)
    custom=any(re.search(r"(?:计入|算上|包含|包括|不计|不含|含)[^。；，,]{0,16}"
                         r"(?:运费|邮费|快递|打印|耗材|螺丝|螺钉|杜邦线)|"
                         r"(?:运费|邮费|快递|打印|耗材|螺丝|螺钉|杜邦线).{0,8}(?:也算|计入|算上|包含|全包)",t)
               for t in requests)
    return {"reference_cny":float(match[1]) if match else None,"total_cny":None,
            "status":"pending" if buy or match else "not_requested",
            "basis":"按用户本版指定范围核算，先核实计入项目" if custom else
                    "默认不计 3D 打印和耗材、运费、螺丝、杜邦线，仍须备齐所需物料"}


def review_sources(report,parts):
    """Project the causes of retesting from the engineering impact record."""
    parts=set(parts)
    impact=report.get("impact",{})
    roots={pid for pid,change in impact.get("procurement_recheck",{}).items()
           if parts.intersection(change["parts"])}
    for prior in impact.get("physical_review",[]):
        roots.update(pid for pid,targets in prior.get("review_targets",{}).items() if parts.intersection(targets))
    return sorted(roots)


def _inventory(report,buy):
    systems=report.get("systems",{})
    circuit=systems.get("circuit",{})
    gate=systems.get("firmware",{}).get("enable") or {}
    external={r["part"]:r["name"] for r in buy if r["part"]}
    external.update({k:v["name"] for k,v in circuit.get("components",{}).items()})
    for slot in report.get("integration",{}).get("slots",[]):
        external.setdefault(slot["part"],"机内配套件")
    if gate.get("dry_contact"):
        external.setdefault(gate["part"],"常开无源触点")
    inventory=[]
    bundled={s["part"]:s["included_with"] for s in report.get("integration",{}).get("slots",[]) if s.get("included_with")}
    for part in report["design"]["parts"]:
        key=part["id"]
        measured=report["measurements"]["parts"].get(key,{})
        printing=systems.get("prints",{}).get(key)
        purchased=key in external or part.get("code","").startswith("asset:")
        origin="conflict" if printing and purchased else "buy" if purchased else "print" if printing else "unknown"
        row={"part":key,"name":_plain(part["name"]),"source":origin,"modeled":True,
             "size_mm":measured.get("size"),"offset_mm":part.get("offset"),"rotation_deg":part.get("rotation",[0,0,0]),
             "interface_version":report.get("interfaces",{}).get(key,{}).get("version")}
        if key in bundled:
            row["included_with"]=bundled[key]
        if origin=="print":
            row["print"]={k:printing[k] for k in ("print_stl","stl_sha256","source_sha256","material","up",
                          "slice_status","estimates","support_layers","process","report","report_sha256","filament_color") if k in printing}
        inventory.append(row)
        external.pop(key,None)
    inventory.extend({"part":k,"name":_plain(v),"source":"buy","modeled":False} for k,v in external.items())
    for row in inventory:
        if roots:=review_sources(report,[row["part"]]):
            row["review_sources"]=roots
    return inventory


def _bore_segments(report, pid, axis, diameter, count):
    """Show adjacent axial bands, not presumed clearance, pilot depth or screw fit."""
    k="xyz".index(axis)
    walls=[c for c in report.get("measurements",{}).get("parts",{}).get(pid,{}).get("cylinders",[])
           if c.get("axis")==axis and c.get("internal") and c.get("length",0)>0]
    anchors=[c for c in walls if abs(c["diameter"]-diameter)<=1e-5]
    if len(anchors)!=count:
        return ""
    profiles=[]
    for anchor in anchors:
        group=[anchor]
        for current in group:
            for c in walls:
                if c in group or any(abs(c["center"][j]-anchor["center"][j])>1e-5 for j in range(3) if j!=k):
                    continue
                if abs(abs(c["center"][k]-current["center"][k])-(c["length"]+current["length"])/2)<=1e-5:
                    group.append(c)
        profiles.append(tuple((round(c["diameter"],4),round(c["length"],4))
                              for c in sorted(group,key=lambda c:c["center"][k])))
    if len(set(profiles))>1:
        return f"{pid} 各孔的轴向分段不同，须逐孔核对。"
    if len(profiles[0])<2:
        return ""
    desc=" → ".join(f"Ø{d:g} × {h:g}" for d,h in profiles[0])
    return f"{pid} 沿 +{axis.upper()} 依次为 {desc} mm（直径 × 轴向长度）。"


def _assembly(report,index):
    """Describe only the constraints present in this design. A sampled path is not a fitted joint."""
    result=[]
    design=report["design"]
    motion=design.get("motion") or {}
    sequence=(report.get("motion") or {}).get("sequence") or {}
    inside={k for section in [sequence,*sequence.get("subassemblies",[])]
            for step in section.get("steps",[]) if "entry" in step for k in step["paths"]}
    def add(kind,ids,action,key):
        check=index.get(key,{})
        result.append({"kind":kind,"parts":ids,"action":action,"check":key,"status":check.get("status","pending"),
                       "result":check.get("value"),"unit":check.get("unit","")})
    for i,path in enumerate(motion.get("insertions",[])):
        prefix="以下仅为末段，入口见试装步骤。" if f"insert{i}" in inside else ""
        add("insert",[path["part"],*path["against"]],
            prefix+f"以装配位为终点，从偏移（{_vec(path['from'])}）mm 处直线移入。仅检查与 {'、'.join(path['against'])} 的避让。",
            f"motion/insert{i}")
    for i,m in enumerate(design.get("mates",[])):
        a,b,kind=m["a"],m["b"],m["kind"]
        axis=m["axis"].upper()
        if kind=="hole_pattern":
            segments="".join(_bore_segments(report,m[side],m["axis"],m["diameter_"+side],m["count"]) for side in ("a","b"))
            action=(f"沿 {axis} 轴对齐全部 {m['count']} 对孔，定位段直径分别为 {m['diameter_a']:g} 和 {m['diameter_b']:g} mm。"
                    +segments+"逐孔核对孔型和可用深度。同轴检查不证明贯通，盲孔和攻丝底孔不能强行试穿。")
        elif kind=="shaft_fit":
            action=(f"沿 {axis} 轴试配 {m['count']} 组轴孔，轴径 {m['diameter_a']:g} mm、孔径 {m['diameter_b']:g} mm。"
                    "检查轴向限位和有效啮合长度，装不进时停止，勿硬压。")
        elif kind in ("side_gap","side_min"):
            op="至少 " if kind=="side_min" else ""
            action=f"沿 {axis} 轴插入，量取 {m['count']} 个侧面的间隙，每侧{op}{m['value']:g} mm。"
        elif kind=="face":
            action=f"对齐 {a} 的 +{axis} 面和 {b} 的 −{axis} 面，安装面距离 {m['value']:g} mm。检查贴合与翘曲。"
        else:
            action=(f"最近距离目标 {m['value']:g} mm。按三维预览定位并检查实物间隙。" if m["value"] else
                    "按三维预览使指定位置接触，检查有无翘起、卡滞或晃动。")
        add(kind,[a,b],action,f"mate/{i}/{kind}/{a}/{b}")
    sweeps={p["id"] for p in (report.get("motion") or {}).get("sequence",{}).get("paths",[]) if p.get("sweep")}
    for i,tool in enumerate(motion.get("tools",[])):
        bore=(f"按贯通内孔直径 {2*tool['inner_radius']:g} mm 的套筒估算，核实实际孔深与壁厚。"
              if tool.get("inner_radius") else "")
        reach=("已按同一轴线核对工具出入通道，须在安装遮挡件前取出工具。" if f"tool{i}" in sweeps else "")
        add("tool",[tool["part"],*tool["against"]],
            f"从（{_vec(tool['at'])}）mm 沿（{_vec(tool['axis'])}）预留直径 {2*tool['radius']:g} mm、"
            f"长 {tool['length']:g} mm 的工具空间。{bore}实物复查手柄和拆卸路径。{reach}",f"motion/tool{i}")
    return result

def _bench(report):
    """Human tests start open, including jobs that reuse geometry or have prior observations."""
    data=report.get("systems",{})
    fw=data.get("firmware",{})
    circuit=data.get("circuit",{})
    motion=report["design"].get("motion") or {}
    rows=[]
    def add(test,parts,action):
        rows.append({"id":test,"parts":list(parts),"criterion":action,"status":"untested"})
    rows.extend(m6_fit_samples.bench_rows(report.get("fit_samples",{})))
    if data.get("prints"):
        add("printed",data["prints"],"先试印关键配合件，量取安装尺寸，检查孔道畅通、壁厚、变形与层间裂纹。")
    if len(report["design"]["parts"])>1:
        add("fit",[p["id"] for p in report["design"]["parts"]],
            "断电试装，逐个检查定位、止退和拆卸空间。所有配合达到本版要求后再固定。")
    for risk in report.get("checks",[]):
        if risk["id"].startswith("rotary_face/") and risk["status"]=="pending":
            add(risk["id"],risk["parts"],risk["detail"])
    for row in (report.get("integration") or {}).get("support_checks",[]):
        if row["status"]=="pass":
            layer="检查中间层上下两面是否都贴合。" if row.get("through") else ""
            add("support/"+row["part"],m6_support_guidance.path(row),
                f"断电试放，实测 {_vec(row['size_mm'],' × ')} mm 平底对应的托面。"+layer+
                "检查四角是否悬空、翘起或晃动，记录缺口和间隙。通过后再固定。")
    rows.extend(m6_passage_guide.bench_rows(report))
    for i,j in enumerate(motion.get("joints",[])):
        unit="°" if j["kind"]=="rotate" else " mm"
        lo,hi=j["range"]
        action=(f"断开传动，沿轴（{_vec(j['axis'])}）核对从 {lo:g}{unit} 到 {hi:g}{unit} 的全行程，"
                "记录两端位置和最小间隙。检查无碰擦、夹线或越过机械限位，不要强扭执行器。")
        add(f"travel/{i}",j["parts"],action)
    if isolation:=circuit.get("isolation"):
        isolate=m6_isolation.blocker(isolation) or (
            "断电、拔掉 USB 并确认无残压。逐处试拔板端外部供电及各执行器所有接线，核实已隔离、端子无裸露和误插风险。每次下载前均复查。")
        affected=[pin.split(".")[0] for pin in isolation["required"]]
        for site in circuit.get("wire_plan",{}).get("return_checks",[]):
            affected.extend([site["board"],site["relay"]])
            isolate+=m6_wire_plan.return_note(site)
        add("isolation",dict.fromkeys(affected),isolate)
    if circuit:
        caution=(m6_wire_plan.CAP_CHECK if circuit.get("wire_plan",{}).get("capacitor_branches")
                 else "断开所有电源和 USB，")
        add("power_off",circuit["components"],caution+"量正负母线无短路，逐线核对端子、极性和导通。")
    if fw:
        pins=[fw["controller"],*(row["part"] for row in fw["outputs"])]
        gate=fw.get("enable")
        if gate:
            pins.append(gate["part"])
            if gate.get("dry_contact"):
                add("switch",[gate["part"]],m6_input.test_contact(fw)+"不要把触点接到电源正极。")
        add("signals",pins,("每次写入校准副本或恢复正式程序后均须复核。拔掉电脑 USB，" if circuit.get("commissioning") else "")+
            "动力断开，仅给已核准的控制侧供电。测复位、待机和触发时各脚的电平与波形，对照本版程序。")
    if circuit:
        add("unloaded",circuit["components"],"先断电接入空载执行器或负载，再按核实过的额定条件限流试运行。"
            "记录启动峰值、工作电压、电流和温升。异常发热、压降、异响或卡滞时立即硬件断电。")
    if fw:
        if fw.get("calibration",{}).get("manual_run"):
            criterion="先断开动力，确认上电不自动发波。空载校准后手动启动，测一个完整周期和硬件断电行为。"
        elif not gate:
            criterion="每次上电或复位都可能立即输出，先隔离运动机构，测一个完整周期及硬件断电行为。"
        elif gate["mode"]=="once_low" and fw.get("input_kind"):
            event="短时低电平" if fw["input_kind"]=="signal" else "触点短时闭合"
            criterion=(f"{event}一次，实测恰好 {gate['cycles']} 个完整周期。记录起止位置、用时和是否回位。"
                       "持续有效时不能重复触发。待本次结束并恢复非触发状态后，再次触发应能重复。")
        elif gate["mode"]=="once_low":
            criterion=(f"短按一次，实测恰好 {gate['cycles']} 个完整周期。记录起止位置、用时和是否回位。"
                       "长按不能连续重触发，松开后再按应能重复。")
        else:
            criterion=_MODE[gate["mode"]]+"。记录实际动作、停止状态及再次触发结果。"
        add("trigger",pins,criterion)
    if circuit and motion.get("joints"):
        add("coupled",sorted({pid for j in motion["joints"] for pid in j["parts"]}),
            "前述项目通过后，断电回到校准位置并连接传动。在可随时硬件断电的条件下重复测试，核对实际行程和回位。")
    if not rows:
        add("size",[p["id"] for p in report["design"]["parts"]],"按 STEP 检查实物外形和关键尺寸，记录制造偏差。")
    return rows


def _snapshot(stage,report,work):
    design=report["design"]
    systems=report.get("systems",{})
    revision=report["revision"]
    integration=report.get("integration") or {}
    if integration and (integration["revision"]!=revision or integration["project"]!=report["project"]):
        raise ValueError("制作手册与布局报告项目或版号不一致")
    buy=_buy(work,report.get("base",revision-1),report)
    m6_wire_lengths.annotate_purchase(systems.get("circuit",{}),buy)
    plan=report.get("filament",{})
    for group in plan.get("groups",[]):
        if group.get("line"):
            buy[group["line"]-1].setdefault("filament_notes",[]).append(group["text"])
    parts=_inventory(report,buy)
    if systems.get("stock_cuts"):
        from . import m6_stock_cuts
        m6_stock_cuts.assign(systems["stock_cuts"],parts,buy)
    checks={c["id"]:c for c in report["checks"]}
    failed=[c for c in report["checks"] if c["status"]=="fail"]
    problems=[]
    for group in plan.get("groups",[]):
        if group.get("margin_g",0)<0:
            problems.append(group["text"]+"请核对颜色并补足余量。")
    if failed:
        problems.append(f"{len(failed)} 项数字检查未通过，先修正设计。")
    for row in (report.get("motion") or {}).get("checks",[]):
        if row["id"].startswith("motion/entry/") and row["status"]=="pending":
            problems.append(row["detail"]+"先核实外部入口，勿强行压入。")
    if integration.get("gaps"):
        problems.append("整机设计尚未齐备。详见安装空间与布局一节，暂缓整套制作。")
    conflict=any(p["source"]=="conflict" for p in parts)
    if conflict:
        problems.append("同一件同时列为打印与外购，须先澄清，暂不制作。")
    missing=[p["part"] for p in parts if p["source"]=="buy" and p.get("included_with",p["part"]) not in {r["part"] for r in buy}]
    if missing:
        problems.append("未关联采购行，需核对自备或补入清单的零件有 "+"、".join(missing)+"。")
    unknown=[p["part"] for p in parts if p["source"]=="unknown"]
    if unknown:
        problems.append("尚未指定制作方式的模型有 "+"、".join(unknown)+"。")
    if any(not p["modeled"] for p in parts):
        problems.append("存在未建模的配套件，位置、走线或插接空间仍待复核。")
    if any(row["status"] not in ("verified","self_supplied") for row in buy):
        problems.append("部分采购项未能确认适配款式，暂不能按整单购买。")
    if supply_note:=m2_supply.summarize(buy)["summary"]:
        problems.append(supply_note)
    for row in buy:
        if row.get("processing_note"):
            problems.append(f"清单第 {row['line']} 项须另行加工，不能直接安装毛坯。"+row["processing_note"])
        elif row.get("stock_fit_note"):
            problems.append(f"清单第 {row['line']} 项安装前先核对成品。"+row["stock_fit_note"])
    if len(design["parts"])>1 and not design.get("mates"):
        problems.append("缺少定位配合检查，先核实固定方式与配合尺寸。")
    if systems.get("fasteners",{}).get("status") in ("pending","fail"):
        problems.append("有配合孔的紧固方式、螺钉规格或工具空间尚未核清，见逐孔紧固与工具。")
    if warning:=m6_fasteners.seat_blocker(systems.get("fasteners")):
        problems.append(warning)
    if warning:=m6_isolation.blocker(systems.get("circuit",{}).get("isolation")):
        problems.append(warning)
    if warning:=m6_wire_plan.blocker(systems.get("circuit",{})):
        problems.append(warning)
    if any(p["source"]=="print" and p["print"].get("slice_status")!="pass" for p in parts):
        problems.append("部分输入网格未完成有效试切，请重查后再打印。")
    if systems and (systems.get("revision")!=revision or systems.get("project",report["project"])!=report["project"]):
        raise ValueError("制作手册与机电报告版号不一致")
    current=report.get("impact",{}).get("physical_review",[])
    updates=report.get("impact",{}).get("procurement_recheck",{})
    installation={k:integration.get(k,[]) for k in ("gaps","risks")}
    installation["slots"]=m6_support_guidance.slots(report)
    assembly_sha256=file_hash(stage/"assembly.step") if (stage/"assembly.step").is_file() else None
    if passages:=m6_passage_guide.records(report,assembly_sha256):
        installation["passage_checks"]=passages
    if support:=m6_support_guidance.records(report):
        if (integration.get("support_assembly_sha256")!=assembly_sha256
                or not assembly_sha256 and any(row["status"]=="pass" for row in support)):
            raise ValueError("整面承托复核与本版装配 STEP 不一致")
        installation["support_checks"]=support
    if rows:=m6_reserve_guidance.records(report):
        installation["reserve_checks"]=rows
        attention=[r["name"] for r in rows if r["status"]!="clear" or r.get("shared_with")]
        if attention:
            problems.append("先核对"+"、".join(attention)+"的空间，见断电试装中的“预留空间复核”。")
    if updates:
        installation["recheck"]={pid:{k:item[k] for k in ("base","parts","reasons","review") if k in item}
                                 for pid,item in updates.items()}
        if any("drive_after" in item for item in updates.values()):
            problems.append("驱动要求有变化。先按备料表复核舵机带载能力、支承和配合件，重新空载校准后再试装。")
        else:
            problems.append("选型或接口依据已变化。先按备料表核对相关库存和配合件，复测后再沿用。")
    tests=_bench(report)
    for test in tests:
        if roots:=review_sources(report,test["parts"]):
            test["review_sources"]=roots
    if current:
        problems.append("有旧版实物记录需复查，不沿用此前结果。")
    if systems.get("circuit"):
        problems.append("正式接电前须核对实物端子、极性、额定电流与供电通路。")
    return {"project":report["project"],"revision":revision,"title":_plain(design["title"]),
            "assembly_sha256":assembly_sha256,
            "status":"fail" if failed or integration.get("gaps") or conflict else "pending",
            "physical_status":"untested","blockers":problems,
            "fasteners":systems.get("fasteners",{}),
            "fit_samples":report.get("fit_samples",{}),
            "filament":plan,
            "installation":installation,
            "circuit_file":"wiring.json" if systems.get("circuit") else None,
            "firmware":{k:systems["firmware"][k] for k in ("controller","source","source_sha256","signals",
                        "enable","generated","uploaded","tested_on_board","calibration","virtual_io","runtime","input_kind") if k in systems.get("firmware",{})},
            "sequence":report.get("motion",{}).get("sequence",{}),
            "assembly_guide_version":7 if systems.get("circuit") else (
                4 if any(r.get("stock_fit_note") for r in buy) else 3),
            "inventory":parts,"buy":buy,"budget":_estimate(report,buy),"assembly":_assembly(report,checks),
            "tests":tests,"review_prior":[{k:r[k] for k in ("revision","parts","test_id","reason",
                                                "review_sources","review_targets") if k in r} for r in current],
            "open_checks":[{"id":c["id"],"parts":c.get("parts",[]),"status":c["status"],
                            "name":_plain(c["name"]),"detail":_plain(c.get("detail",""))}
                           for c in report["checks"] if c["status"]!="pass"]}


def _materials(out,data):
    out.extend(["## 1　备料与采购","","|零件 ID|名称|处理方式|装配姿态外包尺寸 X × Y × Z（mm）|","|---|---|---|---|"])
    for row in data["inventory"]:
        source={"print":"每件打印 1 份","buy":"外购或自备","unknown":"加工方式待定","conflict":"来源冲突","cut":"裁切"}[row["source"]]
        if row["source"]=="cut":
            source=f"从第 {row['stock_line']} 行裁 1 片，长 × 宽 × 厚 {_vec(row['cut_mm'],' × ')} mm"
        if row.get("included_with"):
            source="随 "+_md(row["included_with"])+" 配套，核对包装，勿重复买"
        if row.get("review_sources"):
            source+="。因 "+_md("、".join(row["review_sources"]))+" 变更，已有件须先复核配合"
        size=_vec(row.get("size_mm")," × ") if row["modeled"] else "未建模"
        out.append(f"|{_md(row['part'])}|{_md(row['name'])}|{source}|{size}|")
    out.extend(["","尺寸取自装配 STEP 读回。简化的外购模型仅用于布局，不能用其 STL 代替实物。",""])
    if data["buy"]:
        out.extend(["下表列出每件物料的筛选条件。渠道只列已核对同款的大陆平台或自备。设计参考型号不代表可购。标为假设的尺寸可随选型调整。"
                    "工作台里有商品链接时，请核对款式、包装数、价格和库存。包装数按用量除以每包数量向上取整。",
                    "","|行|物料和用量|选购条件|渠道|构建时的核实情况|","|---|---|---|---|---|"])
        for row in data["buy"]:
            who=f"{row['name']}（{row['part']}）" if row["part"] else row["name"]
            label=row["decision"]
            if row["variant"]:
                label+=(" · " if row.get("supply_status")=="domestic_listing" else " · 工程参考 ")+row["variant"]
            elif row.get("gaps"):
                label+=" · "+row["gaps"][0]
            if row.get("pack_count"):
                label+=(f" · 每{row['pack_unit']} {row['units_per_pack']} {row['piece_unit']}，"
                        f"需 {row['pack_count']} {row['pack_unit']}，余 {row['surplus_units']} {row['piece_unit']}"
                        f"（{row['pack_source']}）")
            channel="自备" if row["status"]=="self_supplied" else "、".join(row["platforms"]) or "待查"
            criteria,note=buy_text(row)
            if note:
                criteria=(criteria+"。" if criteria else "")+"设计说明（按实际款式复核）"+note
            criteria=criteria or "待补充"
            out.append(f"|{row['line']}|{_md(who)} × {_md(row['needed'])}|{_md(criteria)}|{channel}|{_md(label)}|")
        out.append("")
    if data["budget"]["status"]=="pending":
        b=data["budget"]
        out.extend([(f"预算参考 {b['reference_cny']:g} 元。" if b["reference_cny"] is not None else "")+
                    "缺少可核验的整单报价，未确认总价。未知价格不按零元计。"+b["basis"]+"。",""])


def _bench_tools(data,report):
    """List resources for the actual test plan, independently of product quantities."""
    systems=report.get("systems") or {}
    circuit=systems.get("circuit") or {}
    tests={t["id"] for t in data["tests"]}
    if not circuit or not tests.intersection({"power_off","signals","unloaded"}):
        return []
    out=["### 调试前单独准备","",
         "以下测试器材需自备、借用或另购，本节不计入产品备料和预算。缺少对应工具或无法确认接法时，停在断电检查阶段。",""]
    if "power_off" in tests:
        out.append("- 万用表和绝缘表笔。断开全部电源和 USB，测电压确认无残压后再测通断，排查短路并核对极性。")
    if "unloaded" in tests:
        out.extend(["- 电压与实物额定条件匹配、可限流且能立即切断输出的测试电源。普通运行适配器的额定电流不能证明它能按试验要求限流。",
                    "- 能记录启动峰值的电流测量设备和测温工具。核对量程与响应速度，不能用稳态读数代替启动峰值。"])
    if "signals" in tests:
        servo=any(row.get("kind")=="servo" for row in systems.get("firmware",{}).get("outputs",[]))
        target="复位电平、触发波形和舵机脉宽" if servo else "复位电平和触发波形"
        out.append(f"- 示波器或能测量{target}的等效设备。先核对探头量程和参考地，避免通过仪器地线短接或引入额外供电。")
    if circuit.get("commissioning"):
        lead="免焊预制测试线或绝缘转接夹" if circuit.get("solder") is False else "绝缘测试线或转接夹"
        out.append(f"- 与端子和电流匹配的{lead}。只在校准工序允许外供时使用。断电接线并固定，禁止电脑 USB 与外部电源同时供电。")
    return out+[""]


def buy_criteria(row):
    groups=[]
    criteria=row.get("criteria",[])
    if criteria:
        groups.append(("毛坯核对 " if row.get("processing_note") else "本版核对 ")+"、".join(criteria))
    if row.get("drive_target"):
        groups.append(row["drive_target"])
    if row.get("mounting_note"):
        groups.append(row["mounting_note"])
    groups.extend(note.rstrip("。") for note in row.get("filament_notes",[]))
    if row.get("cut_note"):
        groups.append(row["cut_note"].rstrip("。"))
    groups.extend(note.rstrip("。") for note in row.get("wire_notes",[]))
    def repeated(value):
        # Collapse only equivalent, simple labels. Keep qualifiers such as
        # “per contact”, connector inclusions and the user's exact wording.
        def canonical(text):
            text=re.sub(r"\s+|=","",text).replace("µ","μ")
            for old,new in (("至少","≥"),("小于","<"),("常开瞬时型","常开自复位"),("直流输出","输出")):
                text=text.replace(old,new)
            text=re.sub(r"^直径","外径",text)
            if row.get("processing_note") or row.get("stock_fit_note"):
                text=re.sub(r"^毛坯","",text)
                text=re.sub(r"^螺纹外径","外径",text)
                text=re.sub(r"^头下长度","长度",text)
                text=re.sub(r"^头径","头部直径",text)
                text=re.sub(r"^头高","头部高度",text)
            text=re.sub(r"^(\d+(?:\.\d+)?μF)$",r"电容量\1",text)
            text=re.sub(r"^([\d.]+V)供电$",r"工作电压\1",text)
            text=re.sub(r"^([\d.]+V)输出$",r"输出电压\1",text)
            return re.sub(r"^额定输出(?=≥?[\d.]+A$)","输出电流",text)
        if row.get("stock_fit_note"):
            from . import m6_stock_limits
            limits=m6_stock_limits.parse({"specs":[dict(value=value,basis="design")]})
            if not limits["issues"]:
                for key,title in (("diameter","头部直径"),("height","头部高度")):
                    bound=limits[key]
                    if not bound or bound["value"]!=value.strip():
                        continue
                    expected={title+"≤"+f"{bound['max_mm']:g}mm"}
                    if bound["min_mm"] is not None:
                        expected.add(title+"≥"+f"{bound['min_mm']:g}mm")
                    if expected.issubset({canonical(c) for c in criteria}):
                        return True
        return any(canonical(value)==canonical(c) for c in criteria)
    from . import m2_processing
    stock=m2_processing.stock_specs({"specs":row.get("requirements",[])})
    for basis,name in (("user","用户要求"),("design","设计要求"),("assumption","设计假设")):
        values=[s["value"] for s in stock if s["basis"]==basis and
                s["value"]!=row.get("finish_head",{}).get("value") and
                (basis=="user" or not repeated(s["value"]))]
        if values:
            groups.append(name+" "+"、".join(values))
    return "。".join(groups)


def buy_text(row):
    """Keep design advice separate from evidence in both the guide and CSV."""
    note=selection_note(row.get("selection_note",""),row.get("criteria"))
    return buy_criteria(row),row.get("processing_note","")+row.get("seat_note","")+note


def _print(out,parts):
    if not parts:
        return
    out.extend(["### 试印","","使用下表已经定向的文件，每件一份。切片器按毫米导入、缩放 100%，无需再次旋转。"
                "先试印含关键孔或轴的配合件，去除支撑并量尺寸，再决定是否整套打印。","",
                "|零件与文件|材料及原模型朝上轴|试切结果|估算|","|---|---|---|---|"])
    profiles=set()
    for part in parts:
        row=part["print"]
        estimates=row.get("estimates",{})
        amount=f"{estimates['filament_g']} g，{estimates.get('duration','时间待估')}" if estimates.get("filament_g") else "待估"
        status="试切通过" if row["slice_status"]=="pass" else "试切待核"
        if row.get("support_layers"):
            status+=f"，有 {row['support_layers']} 层支撑"
        out.append(f"|{_md(part['part'])} · {_md(row['print_stl'])}|{row['material']}，{row['up']}|{status}|{_md(amount)}|")
        if p:=row.get("process"):
            profiles.add(f"{row['material']} · 喷嘴 {p['nozzle_diameter']} mm，层高 {p['layer_height']} mm，"
                         f"外壁 {p['perimeters']} 圈，填充 {p['fill_density']}。")
    out.extend(["",*sorted(profiles),"试切仅供对照。按自己的设备、材料牌号和支撑情况重新切片，检查首层、薄壁及孔内残料。",""])

def reserve_guide(rows):
    if not rows:
        return []
    return ["### 预留空间复核","",
            "只检查当前姿态下已建模的零件。方向沿总装坐标轴，数值表示长方体在器件外形以外多留的长度，零件位置不动。"
            "长方体被挡时，异形实物仍可能放得下。未见重叠也要另查壳内边界、装入路径、插拔和弯线空间。","",
            *[f"- **{_md(row['name'])}** · {_md(row['note'])}" for row in rows],""]


def support_guide(installation):
    out=[]
    for slot in installation.get("slots",[]):
        if pin:=slot.get("user_envelope"):
            state={"pass":"相符","mismatch":"不符，先改图复核","missing":"缺少读回，待复核"}[pin["status"]]
            actual=_vec(slot["local_mm"]," × ")+" mm" if slot.get("local_mm") else "待测"
            out.append(f"- **{_md(slot['part'])}** · r{pin['source_revision']:03d} 用户要求整件长宽高 "
                       f"{_vec(pin['local_mm'],' × ')} mm，STEP 局部读回 {actual}。{state}。")
    if out:
        out[0:0]=["### 整件外形复核","",
                  "按零件自身的长、宽、高比较，装入后方向可能不同。购买前仍要核对对应款式和实物尺寸。",""]
        out.append("")
    if rows:=installation.get("support_checks"):
        out.extend(["### 整面承托复核","",
                    "按从上到下的顺序断电试放。这里只核对水平几何面，粘接、受压变形和强度须另验。",""])
        for row in rows:
            state={"pass":"模型整面贴合","fail":"未通过，先修正设计","projected":"仅投影覆盖，仍有间隔",
                   "unknown":"尚未核实贴合"}[row["status"]]
            names=" → ".join(_md(s) for s in row["path_names"])
            note=f" 缺少覆盖 {row['missing_mm2']:g} mm²。" if row["missing_mm2"] else ""
            if row.get("through") and row["gap_mm"] is not None:
                note+=f" 底面到托面间距 {row['gap_mm']:g} mm，试装时核对中间层厚度和两面贴合。"
            if row["status"]!="pass":
                note+=" "+_md(row["reason"])
            out.append(f"- **{names}** · r{row['source_revision']:03d} {row['basis']}，平底 "
                       f"{_vec(row['size_mm'],' × ')} mm（{row['required_mm2']:g} mm²）。{state}。{note}")
        out.append("")
    return out


def _fit(out,data,report):
    out.extend(["## 2　断电试装",""])
    shoulders=[row for row in data.get("tests",[]) if row["id"].startswith("rotary_face/")]
    if shoulders:
        out.extend(["### 旋转端面试配","","轴孔径向配合通过，仍需检查锁紧后的轴向间隙。",""])
        for row in shoulders:
            out.append(f"- {_md('、'.join(row['parts']))} · {_md(row['criterion'])}")
        out.append("")
    installation=data["installation"]
    out.extend(m6_passage_guide.guide(installation.get("passage_checks",[]),_md))
    if installation["slots"] or installation["gaps"]:
        out.extend(["### 安装空间与布局","",
                    "先按实际买到的款式量板体、突出的插座和装入空间。预留尺寸属于设计假设，STEP 列来自模型。"
                    "若超出预留，先调整安装件、出线和外形，再重建复查。",""])
        if installation["slots"]:
            out.extend(["|器件 → 安装件|预留 X × Y × Z（mm）|STEP 外形（mm）|安装与插拔|","|---|---|---|---|"])
            for slot in installation["slots"]:
                out.append(f"|{_md(slot['part'])} → {_md(slot['mount'])}|{_vec(slot['size'],' × ')}|"
                           f"{_vec(slot.get('step_mm'),' × ')}|{_md(slot['access'])}|")
            out.append("")
            for slot in installation["slots"]:
                for f in slot.get("mounting",[]):
                    readback=_vec(f.get("actual_mm"),"、") if f.get("actual_mm") else "未确定"
                    peers="、".join(f.get("peers") or [f.get("peer","对件待定")])
                    caption=f["label"] if f["label"].startswith(slot["part"]+" 与 ") else (
                            f"{slot['part']} → {peers} · {f['label']}")
                    out.append(f"- {_md(caption)}，"
                               f"{_md(f['source'])} {f['expected_mm']:g} mm，STEP 读回 {readback} mm。"
                               f"{_STATE[f['status']]}。")
            out.append("")
        out.extend(support_guide(installation))
        for issue in installation["gaps"]+installation["risks"]:
            out.append("- "+_md(issue))
        if rows:=installation.get("reserve_checks"):
            out.extend(["",*reserve_guide(rows)])
        out.extend(["","### 定位与工具空间",""])
    names={p["part"]:p["name"] for p in data["inventory"]}
    seq=data["sequence"]
    out.extend(["打开 preview.html，先隐藏遮挡件，确认总装坐标、位置和方向。",""])
    if trigger:=data.get("trigger"):
        start=("在总装预览点“模拟触发一次”，查看输入触发后的计划动作。" if trigger.get("input_kind") else
               "在总装预览点“模拟按一次”，查看按键触发后的计划动作。")
        out.extend([f"{start}{trigger['motion_ms']/1000:g} 秒内"
                    f"往返 {trigger['cycles']} 次，回到起点后继续发送起点指令 {trigger['home_ms']} 毫秒，随后停发。"
                    "演示停在最后指令姿态，实物方向、回位和停发后能否保持仍需实测。",""])
    if seq.get("status")=="ordered" and data["status"]!="fail":
        out.extend(["### 断电试装参考顺序","",
                    "先在台面上试装，暂不涂胶或锁死。顺序只覆盖已声明的路径和工具圆柱，未建模的线束、手柄和紧固件须实物复核。",""])
        if data.get("assembly_guide_version") in (6,7):
            out.extend(["设计动作中涉及粘接、压紧、锁死的工艺，留到整轮试装通过后按原顺序装回时执行。"
                        "试装期间用可靠、可拆的方式临时固定，无法稳固或无法安全拆回时停止。",""])
        if data["firmware"]:
            out.extend(["控制板固定前，按下一节核对程序和下载接口，留出插拔空间。断电预穿线，留出活动余量。"
                        "本轮只试配传动，空载校准时须脱开。完成接线和空载校准后再断电连接传动，复查夹线和工具空间，最后合盖。",""])
        walkthrough=data.get("walkthrough") or m6_assembly.plan(data,report)
        out.extend(["在 preview.html 点“分步试装”，步骤编号与此处一致。橙色表示工具或操作所需空间。"
                    "机外步骤只显示预装组，切回机内时先将预装组放在一旁。",""])
        for i,step in enumerate(walkthrough["steps"],1):
            out.append(f"{i}. **{_md(step['title'])}** · {_md(step['action'])}")
            out.extend("   - "+_md(note) for note in step["notes"])
            for n,(program,action,contacts) in enumerate(step.get("schedule",[]),1):
                out.append(f"   - 第 {n} 项 · {_md(program)} · {_md(action)}。外电及执行器接点 · {_md(contacts)}。")
        out.append("")
    elif seq.get("status")=="fail":
        out.extend(["**装入和工具先后条件相互冲突，须先修正，暂不试装。**",""])
    out.extend(["### 几何检查清单（按检查类型分组，不表示工序先后）",""])
    done=set()
    for row in data["assembly"]:
        who=row["parts"][:1] if row["kind"] in ("insert","tool") else row["parts"]
        done.update(who)
        action=row["action"] if row["status"]!="fail" else "路径或配合不通过，暂缓这一步。目标条件为 "+row["action"]
        title=" 与 ".join(f"{names[k]}（{k}）" for k in who)
        out.append(f"- **{_md(title)}** · {_md(action)}（{_STATE[row['status']]}）")
    rest=[p for p in data["inventory"] if p["modeled"] and p["part"] not in done]
    if rest:
        out.extend(["","以下零件按模型位置对照。未声明的固定方式和装入路径仍需试装。",""])
        for row in rest:
            out.append(f"- {_md(row['name'])}（{_md(row['part'])}）· 零件原点偏移（{_vec(row['offset_mm'])}）mm，"
                       f"转角（{_vec(row['rotation_deg'])}）°。")
    out.append("")
    motion=report["design"].get("motion") or {}
    for j in motion.get("joints",[]):
        desc=f"往返 {j['cycles']} 次" if j["law"]=="sine" else "单程"
        out.append(f"- 运动预览 · {_md('、'.join(j['parts']))} 在 {motion['period_s']:g} 秒内{desc}，仅按声明的姿态采样。")
    if motion.get("assumptions"):
        out.append("- 运动假设 · "+_md(motion["assumptions"]))
    out.append("")


def _wire(out,data):
    if "circuit" not in data:
        return
    circuit=data["circuit"]
    devices=circuit["components"]
    def endpoint(value,branch=None):
        return _md(m6_isolation.terminal_name(circuit,value,branch))
    out.extend(["## 3　按端子逐线核对","","先拔掉所有电源和 USB。下表使用设计声明的端子名，pos 和 neg 分别表示供电正极和回路。"
                "按实物标识和对应版本的引脚图确认每个端子，不能只凭线色。","","|模块|供电或限压|持续 / 峰值|依据|","|---|---|---|---|"])
    for key,part in devices.items():
        voltage,current=m6_systems.rating_cells(part)
        out.append(f"|{_md(key)}|{_md(voltage)}|{_md(current)}|{_md(part['basis'])}|")
    if any(part["role"]=="polarized_capacitor" for part in devices.values()):
        out.extend(["",m6_systems.POLARIZED_NOTE])
    required=circuit.get("summary",{}).get("required_capacity_a")
    out.extend(["",f"按声明计算，含余量的持续供电需求为 {required:g} A。启动峰值另核。" if required is not None else
                "持续供电需求尚未算全，补齐各模块工作电流和启动峰值后再确定电源。","",m6_wire_plan.LOGICAL,"","|线别|一端|另一端|线束或用途|","|---|---|---|---|"])
    taps=m6_wire_plan.branch_links(circuit)
    for i,w in enumerate(circuit["wires"],1):
        branch=taps.get((w["from"],w["to"]))
        desc=_md(w.get("connector","端子和线径待核"))
        if w.get("length_mm"):
            desc+=f" · {w['length_mm']:g} mm"
        out.append(f"|电源 {i}|{endpoint(w['from'],branch)}|{endpoint(w['to'],branch)}|{desc}|")
    fw=data.get("firmware")
    for i,pair in enumerate((fw or {}).get("signals",[]),1):
        out.append(f"|信号 {i}|{endpoint(pair[0])}|{endpoint(pair[1])}|控制信号或参考地|")
    out.extend(m6_wire_plan.guide(circuit,_md))
    out.extend(m6_isolation.guide(circuit.get("isolation"),_md))
    out.extend(m6_wire_lengths.guide(m6_isolation.display_lengths(circuit,_md)))
    out.extend(["",m6_isolation.reference_heading(circuit)+_md(circuit["connection"]),
                {True:"本方案需要焊接。",False:"本方案按免焊设计，确认插针已焊好且接插件匹配。",None:"焊接条件待核。"}[circuit["solder"]],
                "确认极性、接插件电流、可用引脚和共地。为活动线束留松量，固定应力释放点，避开机构行程。",""])
    if not fw:
        return
    out.extend(["### 控制与第一次试运行","",f"控制器 {_md(fw['controller'])} · {_md(fw['target'])}。"
                "GPIO 只传信号，不能给执行器供电。",""])
    if not fw["generated"]:
        out.extend(["控制程序未生成。先处理本版检查中列出的冲突，不通电。",""])
        return
    compiled=fw["compile"]["status"]=="pass"
    if fw.get("virtual_io"):
        out.extend([m6_control.virtual_run_note(fw["virtual_io"]),""])
    status=("本版已通过编译检查，未烧录、未做实机验证。" if compiled else
            "本版尚未通过编译检查。请先处理检查项并重新生成，不写入控制板，不通电。")
    out.extend([status+"下列信号为设计目标，须核对引脚编号、电平和 PWM 资源。",""])
    for row in fw["outputs"]:
        hz,period,low,high=row["drive"]
        schedule={"servo":f"{hz} Hz，脉宽 {low} 至 {high} μs，往返周期 {period} ms，先校准零位和安全端点",
                  "digital":f"周期 {period} ms，高电平 {low} ms",
                  "pulse":f"单次高电平 {low} ms 后关闭，最小触发间隔 {period} ms，持续闭合不重复，须核实复位和温升",
                  "pwm":f"{hz} Hz，占空比约 {low*100/65535:.2f}%"}[row["kind"]]
        out.append(f"- GPIO{row['pin']} → {endpoint(row['part']+'.'+row['port'])} · {schedule}。")
    if gate:=fw.get("enable"):
        mode=_MODE.get(gate["mode"]) or f"低电平触发一次，运行 {gate['cycles']} 个周期"
        out.append(f"- GPIO{gate['pin']} ← {_md(gate['part'])} · {mode}。")
    if compiled:
        out.extend(["",*m6_control.deployment_guide(fw)])
        if fw.get("calibration") or fw.get("runtime")==m6_avr.TARGET:
            out.extend(m6_control.calibration_guide(fw))
        else:
            out.extend(["保持执行器断开，按板卡说明单独给控制板限流供电。先测复位和各路信号，"
                        "全部符合预期后才可断电接线，进行限流空载试验。",""])
    out.extend(["","用可直接切断动力的开关或电源进行试验。程序停止输出不能保证机构保持位置或立即卸力。",""])


def installation_notes(report):
    """Single projection for the workbench and kit. Preserve original notes in design.json."""
    notes=report.get("design",{}).get("assumptions",[])
    systems=report.get("systems") or {}
    if (systems.get("circuit") or {}).get("isolation"):
        return [s for row in notes if (s:=m6_isolation.reference_note(row))]
    if (systems.get("firmware") or {}).get("calibration"):
        return [s for row in notes if (s:="".join(c for c in re.split(r"(?<=[，,。；;])",row)
                if not re.search(r"\d\s*(?:[μµu]s(?![a-z])|微秒)|脉宽|pulse\s*width",c,re.I)).strip())]
    return notes


def _guide(data,report):
    out=[f"# {_md(data['title'])} · r{data['revision']:03d} 试制作手册","",
         f"项目 {_md(data['project'])} · 本版尚未实物验收。"]
    if data["status"]=="fail":
        out.extend(["","**设计或数字检查未通过。下列内容仅供排查，暂缓采购、加工与通电。**"])
    if data["blockers"]:
        out.extend(["","### 开始前先处理","",*["- "+_md(s) for s in data["blockers"]]])
    out.append("")
    _materials(out,data)
    if drawings:=report.get("drawing_checks"):
        out.extend(["","### 有图纸依据的零件","",
                    "核对范围限于下列尺寸和轴孔。款式、包装、配件和实物试装另行确认。",""])
        for pid,row in drawings.items():
            state="尺寸相符" if row["status"]=="pass" else "未通过，暂停加工"
            out.append(f"- **{_md(row['name'])}**（{pid}） · {state} · 局部 XYZ {_vec(row['local_mm'],' × ')} mm。")
            for fit in row["fits"]:
                out.append(f"  - 外径 {fit['shaft_mm']:g} mm，{fit['peer']} 的设计孔径 {fit['hole_mm']:g} mm。")
            out.extend([f"  - 依据 · {_md(row['locator'])} · 资料摘要 {row['source_sha256'][:12]}",
                        f"  - {_md(row['scope'])}。{_md(row['notes'])}"])
        out.append("")
    out.extend(_bench_tools(data,report))
    if load:=report.get("systems",{}).get("drive_load"):
        from . import m6_drive_load
        out.extend(m6_drive_load.guide(load))
    out.extend(m6_filament.guide(data.get("filament")))
    _print(out,[p for p in data["inventory"] if p["source"]=="print"])
    out.extend(m6_fit_samples.guide(data.get("fit_samples")))
    _fit(out,data,report)
    out.extend(m6_fasteners.guide(data.get("fasteners")))
    _wire(out,report.get("systems",{}))
    n=4 if report.get("systems",{}).get("circuit") else 3
    out.extend([f"## {n}　实物验证与返工记录","","按顺序逐项完成。前置条件不满足时停止，记录原始现象，改版后复查受影响的项目。"
                "保留本版编号、操作人、日期和实测值。",""])
    for row in data["tests"]:
        review=(" · 因 "+_md("、".join(row["review_sources"]))+" 变更须复测" if row.get("review_sources") else "")
        label="、".join(row["parts"])
        if row["id"].startswith("passage/") and len(row["parts"])>3:
            label=row["parts"][0]+" 及通道邻件"
        out.append(f"- [ ] {_md(label)} · {_md(row['criterion'])}{review}")
    for old in data["review_prior"]:
        test=" · "+_md(old["test_id"]) if old.get("test_id") else ""
        out.append(f"- [ ] 另查 r{old['revision']:03d} 的实物记录{test} · {_md('、'.join(old['parts']))}。")
    out.extend(["","|日期和操作人|零件 ID|测试条件及原始读数|通过或返工|","|---|---|---|---|","| | | | |",""])
    if assumptions:=installation_notes(report):
        offline=report.get("systems",{}).get("circuit",{}).get("isolation")
        out.extend(["### 设计假设",""])
        if offline:
            title="Nano 空载复核" if data["firmware"].get("runtime")==m6_avr.TARGET else m6_input.calibration_title(data["firmware"])
            out.extend([f"以下为断电安装与布线参考。下载、测信号、空载和带载顺序以“{title}”为准。",""])
        out.extend("- "+_md(s) for s in assumptions)
        out.append("")
    if data["open_checks"]:
        out.extend(["### 未通过和待验证的项目","","逐件记录见 workshop.json，完整检查值见 engineering.json。",""])
        material={}
        for row in data["open_checks"]:
            parts=row["id"].split("/")
            if row["status"]=="pending" and len(parts)==3 and parts[0]=="system" and parts[1] in _MATERIAL_TESTS:
                material.setdefault(parts[1],[]).append(parts[2])
            elif row["id"].startswith("rotary_face/"):
                out.append(f"- 待验证 · {_md(row['name'])}，见断电试装中的旋转端面试配。")
            elif row["id"].startswith("pending-"):
                out.append(f"- 待验证 · {_md(row['name'])}")
            else:
                out.append(f"- {_STATE[row['status']]} · {_md(row['name'])} · {_md(row['detail'])}")
        for kind,ids in material.items():
            what="全部打印件" if len(ids)==sum(p["source"]=="print" for p in data["inventory"]) else "、".join(ids)
            out.append(f"- {_md(what)} · {_MATERIAL_TESTS[kind]}。")
    return "\n".join(out).strip()+"\n"


def apply(stage,report,work):
    """Create the packet before the candidate manifest is sealed. Never change a past release."""
    stage=Path(stage)
    data=_snapshot(stage,report,work)
    walkthrough=m6_assembly.plan(data,report)
    if walkthrough:
        data["walkthrough"]=walkthrough
    from .cad_viewer import refresh,trigger_timing
    trigger=trigger_timing(report,data["assembly_sha256"])
    if (stage/"preview.html").is_file() and (walkthrough or data["sequence"] or trigger):
        if trigger:
            data["trigger"]=trigger
        refresh(stage/"preview.html",walkthrough,report["design"],trigger=trigger)
    store(stage/"workshop.json",data)
    (stage/"workshop.md").write_text(_guide(data,report),encoding="utf-8")
    counts={"print":sum(p["source"]=="print" for p in data["inventory"]),"buy":len(data["buy"]),
            "verified":sum(b["status"]=="verified" for b in data["buy"]),"assembly":len(data["assembly"]),
            "physical_tests":len(data["tests"]),"open_checks":len(data["open_checks"])}
    summary=(f"打印 {counts['print']} 件，备料 {counts['buy']} 项，"
             f"试装检查 {counts['assembly']} 项，实物待验。")
    if cuts:=sum(p["source"]=="cut" for p in data["inventory"]):
        counts["cut"]=cuts
        summary+=f"另有 {cuts} 件按备料行裁切。"
    if walkthrough:
        counts["walkthrough"]=len(walkthrough["steps"])
        summary+=f"三维预览有 {counts['walkthrough']} 步试装引导。"
    if samples:=data["fit_samples"].get("rows"):
        counts["samples"]=len(samples)
        summary+=f"另有 {len(samples)} 个局部试样，供整件打印前试配。"
    report["workshop"]={"revision":data["revision"],"status":data["status"],"summary":summary,
                        "supply":m2_supply.summarize(data["buy"]),
                        "guide_sha256":file_hash(stage/"workshop.md"),
                        "counts":counts,"blockers":data["blockers"],"artifacts":["workshop.md","workshop.json"]}
    if passages:=data["installation"].get("passage_checks"):
        from .m1_rules import digest
        report["workshop"]["passage_sha256"]=digest(passages)
    if report.get("motion"):
        report["workshop"]["rotary_face_version"]=1
    if walkthrough or trigger:
        report["workshop"]["preview_sha256"]=file_hash(stage/"preview.html")
    if trigger:
        report["workshop"]["trigger"]=trigger
    if data["filament"]:
        report["workshop"]["filament"]=data["filament"]
    return report["workshop"]
