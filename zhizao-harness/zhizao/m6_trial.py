"""Whitelisted offline trial-build package. No project logs, account data or arbitrary paths."""
from __future__ import annotations

import csv
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from . import m1_integration, m6_control, m6_systems, m6_fit_samples, m6_isolation, m6_filament, printability, m6_assembly
from . import m6_wire_plan, m6_wire_lengths, m6_support_guidance, m6_avr, m6_input
from .m1_store import _check
from .m6_types import ident


_LIMIT=256*1024*1024
_PRIVATE=re.compile(r"https?://|(?<!\w)[a-zA-Z]:[\\/]|/Users/|/home/|"
                    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|(?<![A-Za-z0-9])1[3-9]\d{9}(?![A-Za-z0-9])|"
                    r"api[_ -]?(?:key|token)|password|authorization\s*[:=]|cookie\s*[:=]|access[_ -]?token|"
                    r"bearer\s+\w|sk-[A-Za-z0-9_-]{12,}|收件人|收货地址|登录密码|身份证号|账号[:：]|手机号[:：]",re.I)
_RESERVED=re.compile(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9])$",re.I)


def _digest(data):
    return sha256(data).hexdigest()


def _read(stage,name,*,expected=None):
    """Only host-created literal names or validated part IDs ever reach this helper."""
    path=stage
    for segment in name.split("/")[:-1]:
        path=path/segment
        _check(path,directory=True)
    path=path/name.split("/")[-1]
    _check(path)
    if not 0<path.stat().st_size<=_LIMIT:
        raise ValueError("试制文件缺失或过大")
    data=path.read_bytes()
    if expected is not None and (not expected or _digest(data)!=expected):
        raise ValueError("文件与本版数字检查记录不一致")
    return data


def _bill(rows):
    from .m6_workshop import buy_text
    stream=StringIO(newline="")
    writer=csv.writer(stream)
    writer.writerow(["清单行","零件 ID","物料","用量","款式或型号","选型依据","渠道","待核项目","每包数量","包装数","单价（元）","选购条件","设计说明（按实际款式复核）","余量","包装依据"])
    def cell(value):
        text=" ".join(str(value or "").split())
        # Excel evaluates commands after leading whitespace or control characters.
        return "'"+text if text[:1] in ("=","+","-","@","＝","＋","－","＠") else text
    for r in rows:
        per_pack=packs=spare="待核对"
        matched=r.get("supply_status")=="domestic_listing" and bool(r.get("platforms"))
        if matched and r.get("pack_count"):
            per_pack=f"{r['units_per_pack']} {r['piece_unit']}/{r['pack_unit']}"
            packs=f"{r['pack_count']} {r['pack_unit']}"
            spare=f"{r['surplus_units']} {r['piece_unit']}"
        cells=[r["line"],r["part"],r["name"],r["needed"],(r.get("variant") if matched else None) or "待核对",r["decision"],
               "、".join(r["platforms"]) if matched else "待核实","、".join(r.get("gaps",[])),per_pack,packs,"待核价",
               *buy_text(r),spare,r.get("pack_source","待核对") if matched else "待核对"]
        if r.get("status")=="self_supplied":
            cells[6]="自备"
            cells[8:11]=["不适用"]*3
            cells[13:15]=["不适用"]*2
        writer.writerow([cell(v) for v in cells])
    return stream.getvalue().encode("utf-8-sig")


def _json(content):
    return (json.dumps(content,ensure_ascii=False,allow_nan=False,indent=2)+"\n").encode()


def mechanical_scope(report,work):
    """An unpowered assembly needs its own evidence, never a dummy circuit."""
    from .m1_rules import digest
    spec=report.get("design",{})
    systems=report.get("systems",{})
    declared=spec.get("systems") or {}
    if ("integration" in report or work.get("layout") or m1_integration.needed(work)
            or any(declared.get(k) for k in ("components","control","wires","nets","supply"))
            or systems.get("circuit") or systems.get("firmware")
            or not systems.get("prints") or not report.get("motion",{}).get("spec",{}).get("joints")
            or not spec.get("mates") or report.get("assembly_tasks")):
        return
    parts={p["id"]:p for p in spec.get("parts",[])}
    bought={r.get("part") for r in work.get("source_items",[]) if r.get("part")}
    assets={}
    for key,part in parts.items():
        if not part.get("code","").startswith("asset:"):
            continue
        source=report.get("interfaces",{}).get(key,{})
        if (source.get("kind")!="step" or not source.get("document")
                or not source.get("asset_id") or part["code"]!="asset:"+source["asset_id"]):
            return
        assets[key]=[source["asset_id"],source["document"]]
    prints=set(systems["prints"])
    if not assets or prints.intersection(bought|set(assets)) or set(parts)!=(prints|bought|set(assets)):
        return
    return dict(kind="mechanical",revision=report["revision"],project=report["project"],
                input_digest=m1_integration.snapshot(work),assets=assets,design_digest=digest(spec),
                derived=sorted(set(assets)-bought))


def _validate(report,work,eligible):
    revision=report["revision"]
    if eligible is not True:
        return "数字设计工作未完成，请继续设计并复查。"
    if (revision!=report["base"]+1 or work.get("revision")!=report["base"] or
            not report.get("checks") or any(c["status"] not in ("pass","pending") for c in report["checks"]) or
            not any(c["id"]=="solids" and c["status"]=="pass" for c in report["checks"])):
        return "缺少本版有效的总装读回或数字检查未通过。"
    if (report.get("workshop",{}).get("revision")!=revision or report["workshop"].get("status")!="pending"
            or report.get("integration",{}).get("gaps")):
        return "试制手册或装配条件尚未就绪。"
    integration=report.get("integration",{})
    if "mechanical_trial" in report:
        scope=mechanical_scope(report,work)
        if not scope or scope!=report["mechanical_trial"]:
            return "机械装配、厂商资产或备料依据与本版不一致。"
        integration=scope
    if (integration.get("project")!=report["project"] or integration.get("revision")!=revision
            or integration.get("input_digest")!=m1_integration.snapshot(work)):
        return "机内布局或采购依据与本版装配不一致。"
    if integration.get("reserve_checks") and (report["design"]!=work.get("draft") or
            not m1_integration.reserve_current({"project":report["project"],**work},integration)):
        return "当前装配、接口或外观约束与预留试排不一致。"
    if (integration.get("support_checks") or any("user_envelope" in s for s in integration.get("slots",[]))) and (
            report["design"]!=work.get("draft") or any(r.get("status")!="pass" for r in integration.get("support_checks",[]))
            or any(s["user_envelope"].get("status")!="pass" for s in integration["slots"] if "user_envelope" in s)):
        return "整件外形或整面承托尚未通过本版复核。"
    systems=report.get("systems",{})
    if systems.get("status")=="fail" or any(p.get("slice_status")!="pass" for p in systems.get("prints",{}).values()):
        return "机电或打印数字检查未通过。"
    fw=systems.get("firmware")
    if fw and (not fw.get("generated") or fw.get("compile",{}).get("status")!="pass"):
        return "控制程序尚未完成编译检查。"
    return ""

def _samples(stage,report,workshop,add):
    data=report.get("fit_samples",{})
    if data!=workshop.get("fit_samples",{}):
        raise ValueError("手册与局部试样版本不一致")
    if not data.get("rows"):
        return
    # Unversioned releases selected the first matching bore, without a mesh comparison.
    if "selection_version" in data and data["selection_version"]!=m6_fit_samples.SELECTION_VERSION:
        raise ValueError("试印孔位选择版本无效")
    evidence={}
    planned=m6_fit_samples.select(report,stage if "selection_version" in data else None,evidence=evidence)
    seen=set()
    for row in data["rows"]:
        num=row["number"]
        if not re.fullmatch("0[1-9]",num) or num in seen or int(num)>len(planned):
            raise ValueError("试印编号重复或无效")
        seen.add(num)
        mate,request=planned[int(num)-1]
        source=report["systems"]["prints"][row["part"]]
        name=f"samples/{num}/fit.stl"
        receipt=f"samples/{num}/print-preflight.json"
        if (row["part"]!=request["part"] or row["mate"]!=mate or row["bands"]!=request["bands"] or
                row.get("wall_selection")!=evidence.get(int(num)-1) or
                row.get("shaft")!=m6_fit_samples.counterpart(report,mate) or
                row["assembly_sha256"]!=workshop["assembly_sha256"] or row["source_print_sha256"]!=source["stl_sha256"] or
                row["file"]!=name or row["receipt"]!=receipt or row["up"]!=source["up"] or row["material"]!=source["material"]):
            raise ValueError("试样与本版孔位、整件或打印配置不符")
        proof=json.loads(_read(stage,receipt,expected=row["receipt_sha256"]))
        if (proof["stl_sha256"]!=row["stl_sha256"] or proof["source_stl"]!="fit.stl" or
                proof["settings"]!=printability._profile(row["material"]) or not proof["manifold"] or
                proof["slicing"]["estimates"]!=row["estimates"] or proof["slicing"]["support_layers"]!=row["support_layers"]
                or not proof["slicing"]["object_layers"]):
            raise ValueError("局部试切回执不一致")
        mesh=_read(stage,name,expected=row["stl_sha256"])
        if "backing" in row:
            from . import m6_sample_backing
            m6_sample_backing.verify(stage,source,request,mesh,row["backing"])
        add(name,mesh)


def _sample_instructions(workshop,guide,report=None):
    from . import m6_workshop
    data=workshop.get("fit_samples",{})
    expected="\n".join(m6_fit_samples.guide(data)).strip()
    actual=[t for t in workshop.get("tests",[]) if t["id"].startswith("sample/")]
    tests=list(m6_fit_samples.bench_rows(data))
    for test in tests:
        if roots:=m6_workshop.review_sources(report or {},test["parts"]):
            test["review_sources"]=roots
    if ((expected and guide.replace("\r\n","\n").count(expected)!=1) or actual!=tests):
        raise ValueError("试印说明或待验清单未对应本版试样及配合件")


def _support_instructions(workshop,report,guide,assembly_hash,guide_hash):
    """Bind both the text and the installation data to this exact assembly."""
    from . import m6_workshop
    installation=workshop.get("installation",{})
    slots=m6_support_guidance.slots(report)
    rows=m6_support_guidance.records(report)
    related={row["part"] for row in rows}
    def pinned(items):
        return [{k:s[k] for k in ("part","mount","base_support","user_envelope","local_mm","step_mm","size") if k in s}
                for s in items if s["part"] in related or "user_envelope" in s or "base_support" in s]
    if (pinned(slots)!=pinned(installation.get("slots",[]))
            or rows!=installation.get("support_checks",[])):
        raise ValueError("试制包的整件外形或整面承托与工程报告不一致")
    expected=m6_workshop.support_guide(dict(slots=slots,support_checks=rows))
    if not expected:
        return
    if (rows and report["integration"].get("support_assembly_sha256")!=assembly_hash
            or guide_hash!=report["workshop"].get("guide_sha256")
            or guide.replace("\r\n","\n").count("\n".join(expected).strip())!=1
            or any(row["status"]!="pass" for row in rows)
            or any(s["user_envelope"]["status"]!="pass" for s in slots if "user_envelope" in s)):
        raise ValueError("试制包的整件外形或整面承托与本版装配或手册不一致")
    def physical(tests):
        return [t for t in tests if t["id"].startswith("support/")]
    tests=physical(m6_workshop._bench(report))
    for test in tests:
        if roots:=m6_workshop.review_sources(report,test["parts"]):
            test["review_sources"]=roots
    if physical(workshop.get("tests",[]))!=tests:
        raise ValueError("试制包缺少本版整面承托的实物复核步骤")


def _passage_instructions(workshop,report,guide,assembly_hash,guide_hash):
    from . import m6_passage_guide, m6_workshop
    from .m1_rules import digest
    rows=m6_passage_guide.records(report,assembly_hash)
    stored=workshop.get("installation",{}).get("passage_checks",[])
    stamp=report.get("workshop",{}).get("passage_sha256")
    tests=[t for t in workshop.get("tests",[]) if t["id"].startswith("passage/")]
    if not rows and not stored and not tests and stamp is None:
        return
    if (not rows or digest(rows)!=stamp or digest(stored)!=stamp
            or any(r["status"]!="pass" for r in rows)
            or guide_hash!=report["workshop"].get("guide_sha256")
            or guide.replace("\r\n","\n").count("\n".join(m6_passage_guide.guide(rows,m6_workshop._md)).strip())!=1):
        raise ValueError("试制包的通道要求、数字检查或试装说明与本版工程不一致")
    expected=list(m6_passage_guide.bench_rows(report))
    for test in expected:
        if roots:=m6_workshop.review_sources(report,test["parts"]):
            test["review_sources"]=roots
    if tests!=expected or any(m6_workshop._md(t["criterion"]) not in guide for t in expected):
        raise ValueError("试制包缺少本版通道的实物复核步骤")


def _rotary_instructions(workshop,report,guide,guide_hash):
    from . import m6_workshop, m6_rotary_faces
    def select(rows):
        return [r for r in rows if r["id"].startswith("rotary_face/")]
    checks=select(report.get("checks",[]))
    tests=select(workshop.get("tests",[]))
    marker=report["workshop"].get("rotary_face_version")
    if marker is None and not checks and not tests:
        return  # Immutable releases from before the rotary-face review.
    if marker!=1 or checks!=m6_rotary_faces.review(report):
        raise ValueError("旋转端面与本版轴孔或运动记录不一致")
    expected=select(m6_workshop._bench(report))
    for test in expected:
        if roots:=m6_workshop.review_sources(report,test["parts"]):
            test["review_sources"]=roots
    if (tests!=expected or checks and (guide_hash!=report["workshop"].get("guide_sha256")
            or any(m6_workshop._md(t["criterion"]) not in guide for t in expected))):
        raise ValueError("试制包缺少本版旋转端面试配记录")


def _pack(stage,report):
    _check(stage,directory=True)
    from . import m2_drawing
    m2_drawing.validate_report(report)
    rev=report["revision"]
    workshop=json.loads(_read(stage,"workshop.json"))
    from . import m6_stock_cuts
    m6_stock_cuts.verify(report,workshop)
    if scope:=report.get("mechanical_trial"):
        for pid,ids in scope["assets"].items():
            rows=[r for r in workshop["buy"] if r.get("part")==pid]
            if (len(rows)!=1 or (pid in scope["derived"] and
                    ([rows[0].get("asset_id"),rows[0].get("document")]!=ids
                     or rows[0].get("status")!="pending" or rows[0].get("needed")!="1 件"
                     or rows[0].get("platforms") or rows[0].get("pack_count") or rows[0].get("variant")))):
                raise ValueError("厂商零件未与本版备料表逐一对应")
    if (workshop["revision"]!=rev or workshop["project"]!=report["project"]
            or workshop["status"]!="pending" or workshop.get("physical_status")!="untested"):
        raise ValueError("手册记录未绑定到本版")
    files={}
    size=0
    def add(name,data):
        nonlocal size
        size+=len(data)
        if not data or size>_LIMIT or name.lower() in {k.lower() for k in files}:
            raise ValueError("文件重复、缺失或超过容量")
        if name.endswith((".md",".txt",".csv",".json",".py",".ino",".html")):
            text=data.decode("utf-8-sig")
            if _PRIVATE.search(text.replace("\\_","_")):
                raise ValueError("试制材料含私密字段或未经核验的链接")
        files[name]=data

    assembly=_read(stage,"assembly.step",expected=workshop.get("assembly_sha256") or "")
    if (not assembly.startswith(b"ISO-10303-21;") or b"END-ISO-10303-21;" not in assembly
            or _PRIVATE.search(assembly[:4096].decode("utf-8",errors="ignore").split("ENDSEC;",1)[0])):
        raise ValueError("缺少有效 STEP")
    add("assembly.step",assembly)
    html=_read(stage,"preview.html").decode("utf-8")
    if workshop.get("sequence",{})!=(report.get("motion") or {}).get("sequence",{}):
        raise ValueError("试装顺序与运动检查不一致")
    walkthrough=m6_assembly.plan(workshop,report)
    from .cad_viewer import extract,trigger_timing
    preview=extract(html.replace("\r\n","\n"),report["design"]) if "\nconst data=" in html else {}
    if walkthrough or workshop.get("walkthrough"):
        if (not walkthrough or walkthrough!=workshop.get("walkthrough")
                or _digest(html.encode("utf-8"))!=report["workshop"].get("preview_sha256")
                or preview.get("walkthrough")!=walkthrough
                or _digest(_read(stage,"workshop.md"))!=report["workshop"].get("guide_sha256")):
            raise ValueError("三维试装步骤与手册或装配不一致")
    if any("trigger" in entry for entry in (workshop,report["workshop"],preview)):
        expected=trigger_timing(report,_digest(assembly))
        if (not expected or any(entry.get("trigger")!=expected for entry in (workshop,report["workshop"],preview))
                or _digest(html.encode("utf-8"))!=report["workshop"].get("preview_sha256")):
            raise ValueError("单次触发预览与本版装配、程序或关节不一致")
    tag='<meta charset="utf-8">'
    if tag not in html or html.count("<script>")!=1 or html.count("</script>")!=1:
        raise ValueError("预览结构异常")
    # Restrict the standalone viewer even when opened outside the workbench.
    policy=('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
            'script-src \'unsafe-inline\'; style-src \'unsafe-inline\'; img-src data:; '
            'base-uri \'none\'; form-action \'none\'">')
    add("preview.html",html.replace(tag,tag+policy,1).encode())
    source_guide=_read(stage,"workshop.md")
    guide=source_guide.decode("utf-8").replace("逐件记录见 workshop.json，完整检查值见 engineering.json。","逐件待验记录见 workshop.json。")
    from . import m6_reserve_guidance, m6_workshop
    rows=m6_reserve_guidance.records(report)
    if rows!=workshop.get("installation",{}).get("reserve_checks",[]):
        raise ValueError("试制包中的预留空间与工程报告不一致")
    if rows and (report["integration"].get("reserve_assembly_sha256")!=_digest(assembly)
                 or _digest(source_guide)!=report["workshop"].get("guide_sha256")
                 or guide.replace("\r\n","\n").count("\n".join(m6_workshop.reserve_guide(rows)).strip())!=1):
        raise ValueError("试制包的预留复查与本版装配或手册不一致")
    _support_instructions(workshop,report,guide,_digest(assembly),_digest(source_guide))
    _passage_instructions(workshop,report,guide,_digest(assembly),_digest(source_guide))
    _rotary_instructions(workshop,report,guide,_digest(source_guide))
    add("workshop.md",guide.encode())
    exported={k:workshop[k] for k in ("revision","status","physical_status","assembly_sha256",
          "inventory","assembly","tests","open_checks","installation","budget","blockers","sequence","fasteners","walkthrough","assembly_guide_version") if k in workshop}
    # Older local references can contain the operator's original signed note.
    if records:=report.get("drawing_checks"):
        exported["drawing_checks"]={pid:{k:v for k,v in row.items() if k not in ("url","catalog_url")}
                                    for pid,row in records.items()}
    # Keep the part, dimensions and checked features, never the private record.
    for slot in exported.get("installation",{}).get("slots",[]):
        if "reference" in slot:
            ref=slot["reference"]
            slot["reference"]={k:ref[k] for k in ("status","dimensions","features","version") if k in ref}
            if ref.get("locations"):
                slot["reference"]["locations"]=[{k:r[k] for k in ("key","peer","axis","mm","version")}
                                                 for r in ref["locations"]]
    if workshop.get("fit_samples"):
        exported["fit_samples"]=[{k:v for k,v in row.items() if k not in ("receipt","receipt_sha256")}
                                 for row in workshop["fit_samples"]["rows"]]
    from . import m6_drive_load
    load=report.get("systems",{}).get("drive_load")
    m6_drive_load.verify(stage,report)
    if load:
        section="\n".join(m6_drive_load.guide(load)).strip()
        if (not section or guide.replace("\r\n","\n").count(section)!=1
                or load.get("revision",rev)!=rev
                or load.get("assembly_sha256",workshop["assembly_sha256"])!=workshop["assembly_sha256"]):
            raise ValueError("负载初筛与本版装配或手册不一致")
        exported["drive_load"]=load
    plan=m6_filament.derive(report,workshop["buy"])
    if plan:
        section="\n".join(m6_filament.guide(plan)).strip()
        if (plan!=report.get("filament") or plan!=workshop.get("filament")
                or plan!=report["workshop"].get("filament") or guide.replace("\r\n","\n").count(section)!=1):
            raise ValueError("耗材合计与试切或试制手册不一致")
        for i,row in enumerate(workshop["buy"],1):
            notes=[g["text"] for g in plan["groups"] if g.get("line")==i]
            if row.get("filament_notes",[])!=notes:
                raise ValueError("备料行与耗材估算不一致")
        exported["filament"]=plan
    controller=report.get("systems",{}).get("firmware",{})
    manual=workshop.get("firmware") or {}
    if controller.get("input_kind") or manual.get("input_kind"):
        declared=((report["design"].get("systems") or {}).get("control") or {}).get("enable")
        if (controller.get("enable")!=declared or manual.get("enable")!=declared
                or controller.get("input_kind")!=manual.get("input_kind")
                or m6_input.presentation(declared,report).get("input_kind")!=controller.get("input_kind")):
            raise ValueError("触发件、控制输入与本版手册不一致")
    avr=controller.get("runtime")==m6_avr.TARGET
    if avr and ((controller.get("enable") or {}).get("mode")!="once_low" or
                not m6_avr.selected(report["design"]["systems"]["control"]) or
                workshop.get("firmware",{}).get("runtime")!=m6_avr.TARGET):
        raise ValueError("AVR 控制目标或触发条件已变化")
    if (controller.get("enable") or {}).get("mode")=="once_low":
        from . import m6_virtual_io
        source=_read(stage,m6_avr.SOURCE if avr else "main.py",expected=controller["source_sha256"])
        if avr:
            image=_read(stage,m6_avr.HEX,expected=controller["compile"]["sha256"])
            result=m6_virtual_io.evaluate(controller,source,image=image)
        else:
            result=m6_virtual_io.evaluate(controller,source)
        if (not result or result.get("status")=="fail" or result!=controller.get("virtual_io")
                or result!=workshop.get("firmware",{}).get("virtual_io")
                or guide.count(m6_control.virtual_run_note(result))!=1):
            raise ValueError("模拟指令、控制程序或试制手册不一致")
        exported["virtual_io"]={**result,"source_sha256":controller["source_sha256"]}
    add("workshop.json",_json(exported))
    add("purchase.csv",_bill(workshop["buy"]))
    systems=report.get("systems",{})
    if systems.get("fasteners",{})!=workshop.get("fasteners",{}):
        raise ValueError("手册与紧固件检查不一致")
    printed={p["part"]:p for p in workshop["inventory"] if p["source"]=="print"}
    if set(printed)!=set(systems.get("prints",{})):
        raise ValueError("打印记录不一致")
    for key,record in systems.get("prints",{}).items():
        key=ident(key)
        name=f"print/{key}/print.stl"
        if (_RESERVED.fullmatch(key) or record["print_stl"]!=name or
                record["stl_sha256"]!=printed[key]["print"]["stl_sha256"]):
            raise ValueError("打印记录不一致")
        add(name,_read(stage,name,expected=record["stl_sha256"]))
        m6_filament.verify(stage,key,record,printed[key]["print"],_read)
    _samples(stage,report,workshop,add)
    _sample_instructions(workshop,guide,report)
    fw=systems.get("firmware",{})
    if circuit:=systems.get("circuit"):
        wires=json.loads(_read(stage,"wiring.json"))
        if wires!={"revision":rev,"project":report["project"],**circuit,"signals":fw.get("signals",[])}:
            raise ValueError("接线记录与当前设计不同")
        # Require the actual routing and isolation instructions, even when
        # another generated file happened to contain the same stale summary.
        if circuit["connection"]!=m6_systems.connection_note(report["design"]["systems"]):
            raise ValueError("接线与隔离说明和本版设计不同")
        from .m6_workshop import _md
        if _md(circuit["connection"]) not in guide:
            raise ValueError("试制手册缺少本版接线与隔离说明")
        if avr or fw.get("calibration",{}).get("offline_button") or "isolation" in circuit:
            # Rebuild coverage against the actual rows about to enter purchase.csv.
            # Matching two stale copies of wiring.json is not evidence of a plug.
            from .m1_rules import digest
            spec=report["design"]["systems"]
            if digest(spec)!=systems.get("spec_sha256"):
                raise ValueError("断开位置与本版系统声明不同")
            items=[]
            for n,item in enumerate(workshop["buy"],1):
                if item.get("line")!=n:
                    raise ValueError("断开位置引用的清单行号已变化")
                items.append({"name":item["name"],"part":item.get("part"),"quantity":item["needed"]})
            isolation=m6_isolation.evaluate(spec,circuit,fw.get("signals",[]),items,[])
            if (not isolation or isolation["status"]=="fail" or isolation!=circuit.get("isolation")
                    or not (avr or fw.get("calibration",{}).get("offline_button"))):
                raise ValueError("板端隔离位置与接线、控制程序或试制清单不一致")
            warning=m6_isolation.blocker(isolation)
            if ("\n".join(m6_isolation.guide(isolation,_md)).strip() not in guide.replace("\r\n","\n") or
                    warning and (warning not in workshop.get("blockers",[]) or _md(warning) not in guide)):
                raise ValueError("试制手册缺少本版板端断开位置或未核提示")
            # A valid block alone does not exclude a second, contradictory
            # set of instructions appended elsewhere in the manual.
            sequence=m6_control.commissioning(fw)
            instructions="\n".join(m6_control.calibration_guide(fw)).strip()
            if (not sequence or sequence!=circuit.get("commissioning")
                    or _digest(source_guide)!=report["workshop"].get("guide_sha256")
                    or guide.replace("\r\n","\n").count(instructions)!=1):
                raise ValueError("校准和正式程序的断电、测信号及空载工序与接线记录不一致")
        # Rebuild the route table from this revision, even when both stored
        # copies agree. A closed circuit does not identify the side of a plug.
        spec=report["design"]["systems"]
        declared={p["part"]:(p["parallel_to"],p.get("tap_side")) for p in spec["components"]
                  if p["role"]=="polarized_capacitor"}
        if declared!={pid:(p["parallel_to"],p.get("tap_side")) for pid,p in circuit["components"].items()
                      if p["role"]=="polarized_capacitor"}:
            raise ValueError("电容分支侧与本版设计不一致")
        probe={**circuit,"wires":m6_systems._wires(spec["wires"],circuit["components"],report["measurements"]["parts"])}
        probe["wire_lengths"]=m6_wire_lengths.evaluate(report,probe,fw.get("signals",[]),spec.get("wire_routes",[]),[])
        plan=m6_wire_plan.plan(probe)
        if (probe["wires"]!=circuit["wires"] or probe["wire_lengths"]!=circuit.get("wire_lengths")
                or plan!=circuit.get("wire_plan")):
            raise ValueError("分段接线、断开点或线长与本版设计不一致")
        warning=m6_wire_plan.blocker(circuit)
        table="\n".join(m6_wire_plan.guide(circuit,_md)).strip()
        if (m6_wire_plan.LOGICAL not in guide or table and table not in guide.replace("\r\n","\n")
                or warning and (warning not in workshop.get("blockers",[]) or _md(warning) not in guide)):
            raise ValueError("试制手册缺少分段接线或分支侧待核提示")
        add("wiring.json",_json(dict(revision=rev,wires=circuit["wires"],signals=fw.get("signals",[]),wire_plan=plan,
            connection=circuit["connection"],wire_lengths=circuit.get("wire_lengths",[]),
            **({"commissioning":circuit["commissioning"]} if "commissioning" in circuit else {}),
            **({"isolation":circuit["isolation"]} if "isolation" in circuit else {}),
            components={pid:{k:c[k] for k in ("name","role","terminals","logic_v","v","min_v","max_v","a","peak_a","parallel_to","capacitance_uf","tap_side") if k in c}
                        for pid,c in circuit["components"].items()})))
    if fw:
        primary,binary=(m6_avr.SOURCE,m6_avr.HEX) if avr else ("main.py","main.mpy")
        if not circuit or fw.get("source")!=primary or fw["compile"].get("file")!=binary:
            raise ValueError("控制文件未绑定到本版")
        add(primary,_read(stage,primary,expected=fw.get("source_sha256") or ""))
        add(binary,_read(stage,binary,expected=fw["compile"].get("sha256") or ""))
        m6_control.verify_deployment(fw,files[primary],guide)
        cal=fw.get("calibration") or {}
        if cal.get("offline_button"):
            for channel in cal["channels"]:
                pin=channel["pin"]
                data=m6_control.calibration_copy(files["main.py"],fw,pin)
                add(f"calibration/GPIO{pin}/main.py",data)
    if motion:=report.get("motion"):
        if motion.get("source_sha256")!=_digest(assembly) or motion.get("spec")!=report["design"].get("motion"):
            raise ValueError("运动数据与本版装配不一致")
        add("motion.json",_json(dict(revision=rev,assembly_sha256=_digest(assembly),
            spec={k:v for k,v in motion["spec"].items() if k!="assumptions"},timeline=motion["timeline"],
            sequence=motion.get("sequence",{}))))
    warning=(f"数字试制资料 r{rev:03d}（基于 r{report['base']:03d}）\n\n"
             "适用范围为备料核对、试印和断电试装。未验收实物，不可据此直接通电、批量生产或下单。\n"
             "候选或已发布状态以工作台记录为准。请勿与其他版本的零件、程序或现场记录混用。\n\n"
             "1. 先完整解压，阅读 workshop.md。用浏览器打开 preview.html，结合 assembly.step 对照装配位置。\n"
             "2. purchase.csv 中按清单行核对物料，使用本项目采购清单复查对应款式、单价和包装数。"
             "无选型依据的项目须先核实，自备件另核数量。商品链接及账户信息不随包导出。\n")
    if printed:
        warning+="3. 使用 print 文件夹内已定向的 STL，按实际设备复核材料与切片，先试印关键配合件。\n"
    if workshop.get("fit_samples",{}).get("rows"):
        warning+="samples 中是局部孔位试印件，按手册先试配。不可装机或替代 print 内整件。\n"
    if circuit:
        warning+="\n先核对 wiring.json 所列的端子和实物电源。开始任何接线前请断开所有电源和 USB。\n"
    if fw:
        warning+=("未烧录，未做实机验证。先读 workshop.md 中的“第一次连接控制板”，隔离动力并备份板上文件。"
                  "禁止电脑 USB 与外部电源同时供电。\n"+m6_control.deployment_brief(fw)+"\n"
                  "先检查控制侧波形和复位行为，再评估能否限流空载试验。\n")
    warning+="\n仍需处理\n"+"\n".join("- "+s for s in workshop["blockers"] or ["实物试装及对应功能试验"])+"\n"
    add("00-试制须知.txt",warning.encode("utf-8-sig"))
    add("checksums.json",_json({"revision":rev,"sha256":{k:_digest(v) for k,v in files.items()}}))
    output=BytesIO()
    with ZipFile(output,"w") as archive:
        for name,data in sorted(files.items()):
            entry=ZipInfo(name)
            entry.external_attr=0o100644<<16
            archive.writestr(entry,data,compress_type=ZIP_DEFLATED,compresslevel=5)
    return output.getvalue(),sorted(files)


_EXPORT_HINTS={
    "舵机初筛分项扭矩与合计不符":"按同版 STEP、运动和质量依据重算各项与合计，先保留当前结构。",
    "舵机初筛与本版总装、运动、称量或试切净质量不符":"核对本版总装、运动与质量来源，重新计算后再导出。",
    "单次触发预览与本版装配、程序或关节不一致":"合并同版运动、控制和总装数据，重新生成预览。",
    "旋转端面与本版轴孔或运动记录不一致":"按同版总装和关节重新检查端面。",
    "试制包缺少本版旋转端面试配记录":"按本版检查重新生成断电试装步骤。",
    "文件与本版数字检查记录不一致":"重新生成同版资料并复核文件校验值。",
}


def apply(stage,report,work,*,eligible=False):
    """Freeze before the host hashes the candidate. An optional export cannot upgrade its status."""
    trial=report["trial"]={"available":False,"revision":report["revision"],"base":report["base"]}
    reason=_validate(report,work,eligible)
    if not reason:
        try:
            blob,names=_pack(Path(stage),report)
            if len(blob)>_LIMIT:
                raise ValueError("文件过大")
            target=Path(stage)/"trial.zip"
            with target.open("xb") as stream:
                stream.write(blob)
            trial.update(available=True,filename="trial.zip",size=len(blob),sha256=_digest(blob),files=names,
                         summary="数字试制包，供核对、试印及断电试装。未验收实物。")
            return trial
        except (OSError,ValueError,KeyError,IndexError,TypeError,RuntimeError) as exc:
            reason="试制资料缺失、不一致或不宜导出，未生成试制包。"
            # Only exact, host-authored diagnostics can leave this boundary.
            if type(exc) is ValueError and (hint:=_EXPORT_HINTS.get(str(exc))):
                reason=f"未生成试制包。{exc}。{hint}"
    trial.update(reasons=[reason],summary=reason)
    return trial
