"""One ordered dry-fit walkthrough for the guide and the actual CAD meshes."""
from __future__ import annotations

import re

from . import assembly_entry, m6_control, m6_wire_lengths, m6_wire_plan, m6_input


def _directions(offset):
    axes=["右侧","后方","上方"]
    opposite=["左侧","前方","下方"]
    # Use world axes, not the current camera orientation.
    moving=[i for i,d in enumerate(offset) if d]
    if len(moving)!=1:
        return "沿声明的斜向路径试装"
    i=moving[0]
    start=(axes if offset[i]>0 else opposite)[i]
    return f"从{start}沿{'−' if offset[i]>0 else '+'}{'XYZ'[i]} 方向移入 {abs(offset[i]):g} mm"


def _fasteners(rows,numbered=False,processing=None,stock=None):
    result={}
    holds=set()
    for group in rows.get("groups",[]):
        if not group.get("line"):
            continue
        for index,hole in enumerate(group.get("holes",[]),1):
            for key,tool in (hole.get("tools") or {}).items():
                if not tool or key!=group["head"]:
                    continue
                prefix=""
                if numbered:
                    where="、".join(f"{axis}={v:.2f}" for axis,v in zip("XYZ",hole["center"])
                                   if axis.lower()!=group["axis"])
                    prefix=f"{group['a']} 与 {group['b']} 的孔 {index}（{where} mm）。"
                if group.get("status")=="pass" and hole.get("status")=="pass":
                    result[tool["path"]]=(prefix+f"清单第 {group['line']} 项 · {group['name']}，"
                        f"直径 {group['diameter_mm']:g} mm，长 {group['length_mm']:g} mm。"
                        f"从 {key} 侧沿 {hole['insert_toward']} 试配。{group.get('head_tool') or ''}。")
                elif numbered:
                    result[tool["path"]]=prefix+"暂停紧固，先核查手册的逐孔检查与承面要求。"
                    holds.add(tool["path"])
                if note:=(processing or {}).get(group["line"]):
                    path=tool["path"]
                    result[path]="暂停紧固，先验收加工件。"+note+result[path]
                    holds.add(path)
                elif note:=(stock or {}).get(group["line"]):
                    path=tool["path"]
                    result[path]="暂停紧固，先核对成品。"+note+result[path]
                    holds.add(path)
    return result,holds


def _location(pid,slot,report):
    mount=slot.get("mount")
    measured=report.get("measurements",{}).get("parts",{})
    if not mount or mount==pid or any(not all(k in measured.get(p,{}) for k in ("min","max"))
                                      for p in (mount,pid)):
        return ""
    origin=measured[mount]["min"]
    center=[(a+b)/2-d for a,b,d in zip(measured[pid]["min"],measured[pid]["max"],origin)]
    coords="、".join(f"{axis} {v:+.2f}" for axis,v in zip("XYZ",center))
    return (f"按 STEP 粗定位。以 {mount} 外包框的最小角为原点，{pid} 外包框中心在 {coords} mm。"
            "按总装坐标读数，实际定位以配合面和孔位为准。")


def _checkpoint(report,steps,preassembled,*,placement_aware=True,bench_first=False):
    """Locate the first driven link. Never infer access or a successful hardware test."""
    systems=report.get("systems",{})
    circuit=systems.get("circuit") or {}
    fw=systems.get("firmware") or {}
    power=circuit.get("commissioning") or []
    if not power or power!=m6_control.commissioning(fw):
        return None
    moving={p for output in fw["outputs"] for p in output.get("joint_evidence",{}).get("parts",[])}
    index=next((i for i,s in enumerate(steps) if s["kind"] in ("place","reference") and
                moving.intersection(s["moving"] or [s["part"]])),None)
    if index is None:
        return None
    gate=fw["enable"]["part"]
    board=fw["controller"]
    notes=["此处先停。模型仅示意位置。控制板保持可取出，插头够不到时移到机外下载，不能靠强弯线材或带电拆装解决。",
           "先按手册核对接线和隔离点，保持传动脱开。核实额定条件、端子和极性后才可按手册分段测试，每次改线前断开全部电源和 USB 并测残压。"]
    if placement_aware:
        notes[0]="控制板须能无损拆装。先试插未接电源和电脑的下载线。插头够不到时停下调整，勿强弯线材或带电拆装。"
    if circuit.get("wire_plan",{}).get("capacitor_branches"):
        notes.insert(0,m6_wire_plan.CAP_CHECK)
    if warning:=m6_wire_plan.blocker(circuit):
        notes.insert(0,warning)
    installed=set(steps[index]["installed"])
    if not placement_aware and gate in preassembled and gate not in installed:
        notes.append(f"触发件 {gate} 位于机外预装组。先将预装组稳放在机旁，保持开盖，断电接线。线不够长时移到机外一起验证，勿拉扯。")
    pins=[f"{a} → {b}" for a,b in fw["signals"] if gate in (a.split(".")[0],b.split(".")[0])]
    if pins:
        title=m6_input.nominal(fw) if fw.get("input_kind") else "按钮触点"
        notes.append(title+" · "+"，".join(pins)+"。")
        if fw.get("input_kind")=="magnetic_contact":
            notes.append(m6_input.test_contact(fw))
    # Power and signal connectors on one device can have separate BOM rows.
    # Keep each point's own reference and aggregate only the schedule labels.
    isolation=circuit.get("isolation") or {}
    contacts={}
    for pt in isolation.get("points",[]):
        part=pt["part"]
        ref=f"清单第 {pt['line']} 项" if pt.get("bound") else "清单待核"
        contacts.setdefault(part,{})[ref]=None
        notes.append(f"{part}（{ref}） · {pt.get('name') or '接头待核'} · {pt.get('location') or '断开位置待核'}")
    for pin in isolation.get("missing",[]):
        contacts.setdefault(pin.split(".")[0],{})["断开位置待核"]=None
    names={part:part+"（"+"、".join(refs)+"）" for part,refs in contacts.items()}
    needed={p for row in power for p in row["connected"]}
    relays={s[k] for s in circuit.get("wire_plan",{}).get("segments",[]) if s["route"]=="via"
            for k in ("from","to") if "." not in s[k]}
    missing=(needed|relays|({gate} - preassembled))-installed
    if bench_first:
        actuators="、".join(dict.fromkeys(o["part"] for o in fw["outputs"]))
        reach="便于安全触发" if fw.get("input_kind") else "手能按到"
        notes[:0]=[
            "在机外完成本步。暂不装壳、锁底或连接传动。先断开全部电源和 USB，确认无残压。",
            f"把控制板 {board} 放在绝缘台面上临时固定，露出下载口和隔离接头。将触发件 {gate} 临时固定在{reach}的位置，暂不扣进外壳。",
            f"单独稳固空载执行器 {actuators}，输出端周围留空。支承好已预穿线的零件，给线束留余量。"
            "线长不足、无法稳固或端子不便隔离时先停下调整。",
        ]
        junctions=sorted((needed|relays)-{gate,board,*(o["part"] for o in fw["outputs"])})
        if junctions:
            notes.insert(3,"在机外绝缘固定其余接线件 "+"、".join(junctions)+"，保持端子可达。")
    elif placement_aware:
        # This is a planned assembly state, never evidence of real fastening.
        # The enable device and wire junctions need not appear in the power table.
        participants=needed|relays|{gate,board}|{o["part"] for o in fw["outputs"]}
        onsite=participants & installed
        grouped=(participants-installed) & preassembled
        loose=participants-installed-grouped
        positioning=["暂停装配。先断开全部电源和 USB，测量确认无残压。按当前试装位置逐件核实，画面不代表实物已固定。"]
        if steps[index]["kind"]=="reference":
            positioning.append("传动安装次序待核。先确认能保持传动脱开，无法确认时停止。")
        if onsite:
            positioning.append("按本步顺序已就位 "+"、".join(sorted(onsite))+"。留在原位，核实各件可靠固定和端子可达。")
        if grouped:
            positioning.append("机外预装件 "+"、".join(sorted(grouped))+"。将预装组稳放在机旁，保持开盖，断电接线，勿拉扯线束。")
        if loose:
            positioning.append("尚未定位 "+"、".join(sorted(loose))+"。仅将这些散件在机外绝缘台面临时固定，确认端子可达，测试后断电并按后续顺序装回。")
        positioning.append("执行器本体保持固定，只脱开传动。各件须稳固、端子可隔离、线束够长且不受拉。任一条件不满足时停止，先调整试装方案。")
        notes[:0]=positioning
    elif steps[index]["kind"]=="reference" or missing:
        why="尚未定位 "+"、".join(sorted(missing))+"。" if missing else "传动安装次序待核。"
        notes.insert(0,why+"暂停装配。先断电，在机外分别固定控制板、空载执行器和接线件，确认端子可达再按手册复核。无法固定或隔离时停止。")
    if (isolation.get("status")!="pass" or not needed<=contacts.keys()
            or any("清单待核" in refs for refs in contacts.values()) or isolation.get("missing")):
        notes.insert(0,"断开位置、端子标记或对应物料尚未核清。先核对手册的断开位置表，未解决前不要接电脑 USB 或通电。")
    if any(row["source"]=="external" for row in power):
        notes.append("先备齐手册所列测试仪器。正式进线还没装好时，仅在手册允许外供的步骤，断电后用匹配的绝缘测试线接到已核实的外部供电入口，固定并卸力。"
                     "不可另接运行电源或绕过板端隔离。入口、极性或限流条件不清时停止。测试结束后断电、确认无残压并拆除临时线。")
    labels={"download":"隔离外电和全部执行器，再单独接电脑 USB 下载",
            "signals":"拔掉 USB，仅接控制侧测信号","unloaded":"拔掉 USB，信号通过后再接空载执行器"}
    schedule=[]
    for row in power:
        connected="、".join(names.get(p,p+"（断开位置待核）") for p in row["connected"]) or "全部拔开"
        schedule.append([row["program"],labels[row["step"]],connected])
    notes.append("每一步以手册的接线和校准方法为准。未通过时停止。空载通过后完全断电，核对起点再装传动。")
    if bench_first:
        notes.append("完成校准与正式程序复核后，拔掉 USB 和外电，确认无残压。标记插头、线序和起点，按需拆下临时接线，再按后续步骤试装。"
                     "重新接线后先复查导通、极性和隔离，不能沿用台架接线的结论。")
    view=next((s["offset_mm"] for s in steps[:index] if board in s["moving"] and s.get("offset_mm")),None)
    title="安装前 · 机外下载与空载校准" if bench_first else "连接传动前 · 先做开盖空载验证"
    return (0 if bench_first else index),dict(kind="checkpoint",title=title,action="现场复核，演示在此暂停。",
                      notes=notes,installed=[] if bench_first else steps[index]["installed"],moving=[],paths=[],before=[],bench=None,
                      focus=[board,gate,*dict.fromkeys(o["part"] for o in fw["outputs"])],hold=True,
                      view_from=None if bench_first else view,schedule=schedule,
                      power=[{k:r[k] for k in ("step","program","source","connected")} for r in power])


def _lead_preparation(circuit,signals,insertions,operations,names):
    """Separate feed-through preparation from mounting a passive carrier.

    The motion graph orders solids only. Do not move a wired component's own
    leads before its insertion, or infer permission to dismantle a connector.
    Only lift an independent, explicit leading clause. Never reschedule a
    mixed operation (fastening, testing, etc.) as an early instruction.
    """
    connected=set(circuit.get("components",{}))
    for pair in signals:
        connected.update(pin.split(".",1)[0] for pin in pair)
    for edge in [*circuit.get("wires",[]),*circuit.get("wire_plan",{}).get("segments",[])]:
        connected.update(edge[end].split(".",1)[0] for end in ("from","to"))
    prep={}
    for i,row in enumerate(insertions):
        pid=row["part"]
        key=f"insert{i}"
        op=operations.get(key,"")
        if pid in connected or pid not in names or not re.search(r"线|缆",op) or "穿" not in op:
            continue
        lead,*tail=re.split("[；;。]",op,maxsplit=1)
        if not (re.search(r"线|缆",lead) and "穿" in lead and
                re.search(r"过线|穿线|线孔|穿孔|穿板|穿壁|盖|罩|壳|面板|护套|线口|出线",lead+names[pid])):
            continue
        if re.search(r"通电|上电|带电|接通|焊|合盖|封盖|紧固|锁紧|拧|试机|校准|接好|压接|接入|插入|固定|剪|退针|切断|拆|禁止|不要|不可|不能|勿",lead):
            continue
        prep[key]=(pid,f"{names[pid]}（{pid}）",lead)
        operations[key]=tail[0].strip() if tail and tail[0].strip() else ""
    return prep


def _wire_order(steps,circuit,prep):
    """The guide and CAD player share these pauses. No cable fit is certified."""
    notes=["先断电并确认无残压。接线、装端头或固定分线件前，先试穿经过可拆件的线束。可拆件暂放一旁，留出检修和活动余量。",
           "有散线端时先穿散线端，隔离裸端。已有接插件时先核对插壳、卡扣和护套能否通过，不能通过就停下调整开口或连接方式，勿剪线、退针或强拉。"]
    if not prep:
        steps[0]["notes"][:0]=notes
        steps[0]["hold"]=True
        return
    for _,label,lead in dict.fromkeys(prep.values()):
        notes.append(f"接线前预穿 · {label} · {lead}。")
    carriers={pid:label for pid,label,_ in prep.values()}
    steps.insert(0,dict(kind="checkpoint",title="断电预穿线束",action="先核实线端和过线孔，再装端头或接线。画面仅示意过线件。",
                        notes=notes,installed=[],moving=[],paths=[],before=[],bench=None,hold=True,
                        focus=list(carriers),overview=list(carriers)))
    relays={edge[end] for edge in circuit.get("wire_plan",{}).get("segments",[])
            if edge.get("route")=="via" for end in ("from","to") if "." not in edge[end]}
    labels="、".join(carriers.values())
    for step in steps:
        if step["kind"]=="place" and relays.intersection(step["moving"]):
            step["notes"].insert(0,f"接线前复核 · {labels} 的相关线束须已预穿。未穿好时先停下，不要接线或固定端子。")
            step["hold"]=True
            break


def _controller_order(steps,board,operations,*,bench_first=False):
    """Keep dry-fit geometry in graph order and defer the complete installation
    instructions. A mixed operation is opaque. Never split it at a guessed verb
    or claim the same insertion path is still free after other parts go in.
    """
    placements=[(i,s) for i,s in enumerate(steps) if s["kind"]=="place" and board in s["moving"]]
    if not placements:
        return
    last=placements[-1][0]
    for i,s in enumerate(steps):
        if s["kind"]=="tool" and s["part"]==board:
            s["hold"]=True
            s["notes"].insert(0,"断电试配工具和接头，核实手指、线尾与插拔行程。只试配，暂不锁死。")
            last=max(i,last)
        if s.get("schedule") and board in s["focus"]:
            last=max(i,last)
    final=[]
    for i,s in placements:
        s["hold"]=True
        if "offset_mm" in s:
            s["notes"].insert(0,"本步只试放控制板，临时稳固并保持可拆。暂不揭离型纸、粘接或锁死。"
                              "确认断电，用另一端悬空的实际下载线试插和拔出，核对插壳、弯折和拆装空间。无法完成时停止。")
        else:
            s["notes"].insert(0,"装入路径未核清，暂停试放和固定。核实路径后还须断电试插下载线，确认能插拔和拆装。")
        actions=dict.fromkeys(operations[k] for k in s["paths"] if operations.get(k))
        final.extend(f"正式装回时按第 {i+1} 步核实的路径和顺序操作 · "+op for op in actions)
    anchor=steps[last]
    notes=["先断开全部电源和 USB，确认无残压。核实装机位置仍可插拔下载线，线束不受拉。"
           "未完成下载和所需的空载验证、装入或工具空间未核清时，都不要固定。",
           "整轮试装通过后才可正式装回。先确认能无损拆回原装入步骤。后装件可能挡路，不可在当前状态强行取出或重复压入。"]
    if bench_first:
        notes[0]=("先断开全部电源和 USB，确认无残压。复核下载和空载验证记录、线束余量和检修路径。"
                  "装壳后接口被挡时，记录如何无损拆回试插位置。不能安全拆回或需合壳下载却无法插拔时，先调整布局，不要固定。")
    notes.extend(final or ["固定工艺未注明，先核对实际安装方式和拆装条件。"])
    steps.insert(last+1,dict(kind="checkpoint",title=f"控制板（{board}）· 正式固定前复核",
                 action="在此暂停，以下工艺留到试装通过后使用。",hold=True,
                 notes=notes,installed=sorted(set(anchor["installed"])|set(anchor["moving"])),
                 moving=[],paths=[],before=[],bench=anchor["bench"],focus=[board],
                 view_from=placements[-1][1].get("offset_mm")))


def plan(data,report):
    seq=data.get("sequence") or {}
    if seq.get("status")!="ordered" or data.get("status")=="fail":
        return {}
    names={p["part"]:p["name"] for p in data["inventory"] if p["modeled"]}
    rows={r["check"]:r for r in data["assembly"]}
    paths={r["id"]:r for r in seq["paths"]}
    groups={g["root"]:g for g in seq.get("subassemblies",[])}
    tools={f"tool{i}":t for i,t in enumerate(report["design"]["motion"].get("tools",[]))}
    version=data.get("assembly_guide_version")
    detailed=version in (2,3,4,5,6,7)
    processing={row["line"]:row["processing_note"] for row in data.get("buy",[])
                if version in (3,4,5,6,7) and row.get("processing_note")}
    stock={row["line"]:row["stock_fit_note"] for row in data.get("buy",[])
           if version in (4,5,6,7) and row.get("stock_fit_note")}
    hardware,holds=_fasteners(data.get("fasteners") or {},detailed,processing,stock)
    slots={p["part"]:p for p in data.get("installation",{}).get("slots",[])}
    operations={}
    if detailed:
        from .m2_purchase import plain
        for prefix,field in (("insert","insertions"),("tool","tools")):
            for i,row in enumerate(report["design"]["motion"].get(field,[])):
                if row.get("operation"):
                    operations[prefix+str(i)]=plain(row["operation"])
    circuit=report.get("systems",{}).get("circuit") or {}
    fw=report.get("systems",{}).get("firmware") or {}
    board=fw.get("controller") if version in (6,7) else None
    prep=(_lead_preparation(circuit,fw.get("signals",[]),report["design"]["motion"].get("insertions",[]),operations,names)
          if circuit and version in (5,6,7) else {})
    def frame(s,bench=None):
        pid=s["part"]
        keys=s["paths"]
        target=names[pid]+"（"+pid+"）"
        notes=[]
        f=dict(part=pid,installed=s["installed"],paths=keys,before=s["before"],bench=bench,
               moving=[],focus=[pid],notes=notes)
        if s["action"]=="tool":
            key,=keys
            tool={k:v for k,v in tools[key].items() if k!="operation"}
            f.update(kind="tool",title=("机外操作 · " if bench else "")+target,
                     action=hardware.get(key,"核对操作空间，移开工具后再继续。"),
                     tool=dict(tool,withdrawal_mm=paths[key].get("sweep",{}).get("withdrawal_mm",0)))
            if detailed:
                f["title"]+=f" · 工具路径 {int(key[4:])+1}"
                if key not in hardware:
                    at="、".join(f"{axis}={d:g}" for axis,d in zip("XYZ",tool["at"]))
                    f["action"]=operations.get(key) or f"在总装坐标（{at} mm）试探操作通道，核实具体用途后再动手。"
                if f["action"]!=operations.get(key) and key in operations:
                    notes.append("设计动作 · "+operations[key])
                if key in holds:
                    f["hold"]=True
            notes.append(rows["motion/"+key]["action"])
            if bench:
                notes.append("机外操作完成后取出工具，预装组暂放一旁。")
        elif not keys:
            f.update(kind="reference",title=("机外定位 · " if bench else "临时定位 · ")+target,
                     action="暂按已就位显示。没有装入路径证据，先核实能否放入和取出。")
        else:
            group=groups.get(pid) if not bench else None
            f["moving"]=group["parts"] if group else [pid]
            f["focus"]=f["moving"]
            offsets={tuple(paths[k]["from"]) for k in keys}
            if group and (set(keys)!=set(group["paths"]) or len(offsets)!=1):
                raise ValueError("预装组合件路径不一致，无法演示整体移入")
            f.update(kind="place",title=("整体移入 "+"、".join(names[p] for p in f["moving"]) if group else
                     ("机外预装 · " if bench else "")+target))
            if len(offsets)==1:
                f["offset_mm"]=list(offsets.pop())
                f["action"]=_directions(f["offset_mm"])+"。"
                if (s.get("entry") or {}).get("status")=="extended":
                    receipt=report.get("motion") or {}
                    start=assembly_entry.checked_start(receipt,s,f["moving"],f["offset_mm"])
                    if not start or receipt.get("source_sha256")!=data.get("assembly_sha256"):
                        raise ValueError("装入起点与本版 STEP 或路径检查不一致")
                    f["entry_mm"]=start
                    delta=[a-b for a,b in zip(start,f["offset_mm"])]
                    f["action"]="先"+_directions(delta)+"，再"+f["action"]
                    notes.append("新增入口段按各移动件的扫掠包围盒核对已装实体。末段只检查采样位置，另核实手指和线束空间。")
            else:
                f["action"]="有多条不同的候选路径，只显示终位。先核实实际装法。"
            if "entry" in s and "entry_mm" not in f:
                f["hold"]=True
                f["action"]="暂停，外部入口未核清。仅作位置参考，勿强行压入。"
                f.pop("offset_mm",None)
            notes.extend(dict.fromkeys(rows["motion/"+k]["action"] for k in keys))
            if group:
                notes.insert(0,"机外核对各件能可靠固定后才可整体移动。断电复查线束余量和夹线风险。")
            if circuit.get("wire_lengths"):
                notes.extend(m6_wire_lengths.placement_notes(circuit,keys))
            if detailed:
                if any(k in prep for k in keys):
                    notes.insert(0,"复核已预穿的线束。确认止拉、检修余量和开合路径，勿夹线。未穿好时先停下，断电后回到预穿步骤。")
                    f["hold"]=True
                if board not in f["moving"]:
                    notes.extend("设计动作 · "+op for op in dict.fromkeys(operations[k] for k in keys if operations.get(k)))
                if pid in slots and not group:
                    slot=slots[pid]
                    if slot.get("access"):
                        notes.insert(0,"安装要求 · "+plain(slot["access"]))
                    if location:=_location(pid,slot,report):
                        notes.append(location)
        if not board and fw.get("controller")==pid and s["action"]=="place":
            notes.insert(0,"暂不固定控制板。先试插下载线并留拆装空间，无法插入时在机外完成下载和复核。")
        elif board==pid and f["kind"]=="reference":
            f["hold"]=True
            notes.insert(0,"控制板没有已核对的装入路径。先断电试插下载线，核实能无损取出和装回，未核清前不要固定。")
        if s["before"]:
            notes.append("完成此步后再装 "+"、".join(s["before"])+"。")
        if not (set(f["installed"])|set(f["moving"])|{pid})<=names.keys():
            raise ValueError("装入顺序含有本版未建模的零件")
        return f
    bench=[frame(step,g["root"]) for g in groups.values() for step in g["steps"]]
    main=[frame(step) for step in seq["steps"]]
    checkpoint=_checkpoint(report,main,{p for g in groups.values() for p in g["parts"]},
                           placement_aware=version in (6,7),bench_first=version==7)
    if checkpoint:
        i,gate=checkpoint
        if not gate["installed"]:
            # An unordered reference can be the first graph node. Show the
            # complete model as a reference only, never as installed evidence.
            gate["overview"]=list(names)
            gate["notes"].insert(0,"尚无已定位零件。画面仅为总装对照。")
        if version==7:
            bench.insert(0,gate)
        else:
            main.insert(i,gate)
    steps=bench+main
    if not steps:
        return {}
    if circuit and version in (5,6,7):
        _wire_order(steps,circuit,prep)
    elif circuit:
        first=main[0]
        first["notes"].insert(0,"先断电。按接线表安排穿线、卸力和分支，穿过可拆件的线须在装端头前穿好。可拆件暂不锁死。")
        first["hold"]=True
    if board:
        _controller_order(steps,board,operations,bench_first=version==7 and bool(checkpoint))
    covered=[p for f in steps for p in f["paths"]]
    placed=[p for f in main if f["kind"] in ("place","reference") for p in (f["moving"] or [f["part"]])]
    if sorted(covered)!=sorted(paths) or sorted(placed)!=sorted(names):
        raise ValueError("试装步骤与本版装入路径或零件不匹配")
    return dict(revision=data.get("revision"),assembly_sha256=data.get("assembly_sha256"),
                scope="断电试装参考。仅覆盖已声明的路径。橙色为操作空间示意，未验证实物、线束或通电安全。",
                steps=steps)
