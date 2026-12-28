"""Local, BOM-linked material/process evidence. Product test data never set a part's load rating."""
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
from urllib.parse import urlsplit


PETG_TDS = "https://prusament.com/wp-content/uploads/2022/10/PETG_Prusament_TDS_2021_10_EN.pdf"
IGUS = "https://www.igus.com/us/pdf/g300.pdf#page=13"
VORON_MANUAL = "https://github.com/VoronDesign/Voron-0/blob/a0d5d1bc91d1b3bc0af6109384d8704f2bf97d10/Manuals/VORON_V0.2r1_Assembly_Manual.pdf"
PETG = dict(grade="Prusament PETG",manufacturer="Prusa Polymers",source=PETG_TDS,
            revision="1.1，2022-02-16",hdt_c=68,hdt_method="ISO 75，0.45 MPa 和 1.80 MPa 各测得 68 °C（第 2 页）",
            continuous_service_c=None,process_window_c={"nozzle":[240,260],"bed":[70,90]},
            coupon="第 2–3 页的打印力学试样使用 0.2 mm 层高、两圈、100% 直线填充、250 °C 喷嘴和 80 °C 热床。")
FASTENER = re.compile(r"螺[栓钉母]|垫圈|垫片|直销|销轴|轴承|衬套|\b(?:nuts?|bolts?|screws?|washers?|bearing|BHCS|SHCS|FHCS|shim|t-nut)\b",re.I)


def _json(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


def _requirements(manifest,rows):
    req=manifest.get("material_requirements",{})
    if not isinstance(req,dict) or set(req)-({r["id"] for r in rows}|{"*"}):
        raise ValueError("材料要求须按实际 BOM ID 提供，通用打印件要求可用 *")
    allowed={"grade","tds_url","max_service_temp_c","max_ambient_temp_c","load_n","load_direction","cycles","heat_soak_h"}
    for key,values in req.items():
        if not isinstance(values,dict) or set(values)-allowed:
            raise ValueError(f"{key} 的材料条件包含无法识别的字段")
        for k,v in values.items():
            if k in {"grade","tds_url","load_direction"}:
                if not isinstance(v,str) or not v.strip() or len(v)>500:
                    raise ValueError(f"{key}.{k} 需要明确的文本")
                if k=="tds_url":
                    u=urlsplit(v)
                    if u.scheme!="https" or not u.hostname or u.username or u.password or re.search(r"[\s<>]",v):
                        raise ValueError("原厂数据表请提供 HTTPS 网址")
            elif type(v) not in (float,int) or not math.isfinite(v):
                raise ValueError(f"{key}.{k} 须为有限数值")
            elif (k.endswith("_temp_c") and v < -273.15) or (k in {"load_n","cycles","heat_soak_h"} and v < 0):
                raise ValueError(f"{key}.{k} 超出有效范围")
            elif k=="cycles" and int(v)!=v:
                raise ValueError("循环次数须为整数")
    return req


def _route(row):
    action=row["action"]
    if action=="print":
        return "fff"
    if action in {"stock","make","owned"}:
        return {"stock":"stock","make":"fabrication","owned":"on_hand"}[action]
    if action=="buy":
        return "standard_part" if row.get("group")=="Fasteners" or FASTENER.search(row["name"]) else "purchase"
    return "review"


def _slice_profiles(manifest,part,out):
    """Collect saved profiles for this exact STL, including older single-report inputs."""
    rel=manifest.get("artifacts",{}).get("parts",{}).get(part,{}).get("stl")
    if not rel:
        return {}
    data=manifest.get("slice_evidence",{}).get(part)
    if data is None:
        path=out/"print-preflight.json"
        if not path.is_file():
            return {}
        data=json.loads(path.read_text("utf-8"))
    if not isinstance(data,dict):
        return {}
    source=(out/rel).resolve()
    if not source.is_relative_to(out.resolve()) or not source.is_file():
        return {}
    sha=hashlib.sha256(source.read_bytes()).hexdigest()
    if sha!=manifest.get("hashes",{}).get(rel,sha):
        return {}
    if "stl_sha256" in data:
        data={data.get("settings",{}).get("filament_type"):data}
    profiles={}
    for material,receipt in data.items():
        if (not isinstance(receipt,dict) or not material or receipt.get("source_stl")!=Path(rel).name
                or receipt.get("stl_sha256")!=sha or receipt.get("settings",{}).get("filament_type")!=material):
            continue
        profiles[material]=dict(settings=receipt["settings"],stl_sha256=sha,estimates=receipt.get("slicing",{}).get("estimates",{}),
                                source=f"当前 STL 的 {material} 材料类别切片配置；密度和温度均为该配置的假设")
    return profiles


def _specified_grade(row,req):
    grade=req.get("grade") or row.get("material_grade")
    if grade:
        if not isinstance(grade,str):
            raise ValueError("材料牌号须为文本")
        return grade
    tds=req.get("tds_url","")
    if not isinstance(tds,str):
        raise ValueError("材料数据表网址须为文本")
    if tds.split("#")[0]==PETG_TDS or row.get("spec","").strip().casefold()==PETG["grade"].casefold():
        return PETG["grade"]
    return None


def print_stock_review(previous,before,row,requirements):
    """Keep earlier pieces traceable without counting them as the newly specified material."""
    part=row['id']
    def grade(source,item):
        return _specified_grade(item,{**source.get('*',{}),**source.get(part,{})})
    wanted=grade(requirements,row)
    if not wanted:
        return None
    qty=previous.get('inventory',{}).get(part,0)
    history=before.get('material_stock_review')
    if qty:
        prior=grade(previous.get('material_requirements',{}),before)
        history=dict(revision=previous['revision'],grade=prior,qty=qty)
    if not history:
        return None
    old=' '.join((history['grade'] or '').split()).casefold()
    new=' '.join(wanted.split()).casefold()
    if new==old or (old==PETG['grade'].casefold() and new=='petg'):
        return None
    return {**history,'required_grade':wanted}


def _select(kind,row,req,profiles):
    grade=_specified_grade(row,req)
    if grade:
        return grade,"给定的材料牌号或数据表"
    if req.get("tds_url"):
        return "待核牌号","给定数据表的牌号尚未核实"
    if kind=="reference_printer":
        return "ABS / ASA","V0.2r1 官方装配手册第 4 页"
    if len(profiles)==1:
        return next(iter(profiles)),"当前 STL 唯一已核对的切片材料假设"
    return "PETG","尺寸试装用候选耗材；未指定厂家与牌号"


def _assess(kind,row,req,profiles):
    from .printability import MATERIALS
    grade,basis=_select(kind,row,req,profiles)
    families={m.casefold():(m,) for m in MATERIALS}
    families.update({PETG["grade"].casefold():("PETG",),"abs / asa":("ABS","ASA")})
    allowed=families.get(grade.strip().casefold(),())
    matching=[profiles[family] for family in allowed if family in profiles]
    slice_info=matching[0] if len(matching)==1 else None
    known=grade.strip().casefold()==PETG["grade"].casefold() and req.get("tds_url",PETG_TDS).split("#")[0]==PETG_TDS
    findings=[]
    def add(subject,state,detail):
        findings.append(dict(subject=subject,state=state,detail=detail))
    if not slice_info:
        reason=("牌号无法映射到已知切片配置。" if not allowed else
                "当前 STL 与所选材料没有唯一匹配的已保存切片。")
        add("切片依据","未匹配",reason+"本报告缺少该选材的用料与打印温度估算。")
    if req.get("tds_url") and not known:
        add("数据表身份","待核","已记录所给 TDS；需核对版本、实际牌号以及试样和打印条件。")
    if kind=="reference_printer" and not re.search(r"\b(?:ABS|ASA)\b",grade,re.I):
        add("上游材料要求","需要重新验证","本版 V0.2r1 手册第 4 页指定 ABS/ASA，所选替代材料需重新验证热环境和尺寸。")
    for k,label in (("max_ambient_temp_c","最高环境温度"),("max_service_temp_c","最高零件使用温度")):
        if k not in req:
            continue
        t=req[k]
        if known and t>=PETG["hdt_c"]:
            add(label,"需要热验证",f"{t:g} °C 达到或超过该牌号 ISO 75 试验的 {PETG['hdt_c']} °C。"
                "尺寸样件可用于冷态试装；服役选材需实际受力方向的热浸与变形数据，或改选有匹配长期数据的材料。")
        elif known:
            add(label,"需要热验证",f"{t:g} °C 低于该牌号 ISO 75 的 {PETG['hdt_c']} °C。"
                "持续使用温度资料仍缺；按最热点实测温度、持续时间和载荷检查蠕变与孔距。")
        else:
            add(label,"需要牌号数据",f"记录 {t:g} °C；需取得所选牌号在相应温度、载荷与时长下的设计数据。")
    if "load_n" in req:
        add("载荷","需要实测",f"记录 {req['load_n']:g} N，方向 {req.get('load_direction','未给定')}。"
            "核对受力截面、力臂、固定方式、层间方向与载荷时长，再做同向样件测试。")
    if "cycles" in req:
        add("循环磨损","需要实测",f"目标 {req['cycles']:g} 次。按配对材料、接触压力和速度试跑，测孔径变化、背隙及温升。")
    if "heat_soak_h" in req:
        add("热浸","需要实测",f"按给定持续 {req['heat_soak_h']:g} h，记录热浸前后尺寸及带载挠度。")
    if known and slice_info:
        for key,setting in (("nozzle","temperature"),("bed","bed_temperature")):
            v=slice_info["settings"].get(setting)
            if isinstance(v,(int,float)):
                lo,hi=PETG["process_window_c"][key]
                add("切片设定 "+key,"位于原厂建议区间" if lo<=v<=hi else "超出原厂建议区间",
                    f"{v:g} °C，原厂第 1 页建议 {lo}–{hi} °C。用于检查加工设定。")
    focus="按实际打印方向做同批试片，量装配孔和配合尺寸；结合服役温度、载荷与循环次数验证。"
    if kind=="linear_axis" and row["id"] in ("base","slider"):
        focus=("检查打印耳根的层间裂纹、销孔椭圆与导轨磨损。沿实际受力方向加载，在行程两端复测松旷；"
               "频繁往复后超出允许间隙时，可比较可更换衬套或机加工耳座。")
    elif kind=="fan_duct" or any(w in row["name"] for w in ("风道","软管","接管")):
        focus="按导出方向先试打印口部，量内外轮廓、夹紧后开裂和接口松动；在真实风源和温度下检查变形与漏气。"
    elif kind=="reference_printer":
        focus="按上游零件指南和手册确认打印取向与局部功能；运动、热端附近和承载安装位置需装机复核。"
    return dict(grade=grade,basis=basis,evidence="Prusament PETG v1.1" if known else None,
                requirements=req,findings=findings,focus=focus,slice=slice_info)


def _wear_option():
    return dict(status="设计备选，采购前需复核",trigger="打印孔磨损或反复运动后背隙超出装配允许值",
                model="igus GSM-0405-04",source=IGUS,catalog_pdf_sha256="9bd0696ff0606944fbe6538e3c6f74a7e3ecf527aee5812fa29d0d4fb248e181",
                geometry=dict(parts=["base","slider"],ears_per_part=2,old_bore_mm=4.4,seat_nominal_mm=5.5,
                              housing_range_mm=[5.5,5.512],length_mm=4,radial_stock_removed_mm=.55),
                procurement=dict(add=[dict(model="GSM-0405-04",qty=4)],review=["rear_pin","front_pin","shim"]),
                notes="目录第 6.13 页给出安装后内径 4.020–4.068 mm，轴径 3.970–4.000 mm。"
                      "核对两支 M4 光杆的实际直径、表面和可用长度；不符合时改购相应光轴并重新设计防脱。"
                      "打印孔的压配与热蠕变需做同材料试片，量装套后的内径、耳根剩余截面及耳间距。"
                      "若尺寸公差无法稳定保持，采用钻铰工序或外协金属耳座。")


def _machine_study(manifest,out,option):
    """Generate optional nominal machining study solids from the actual released part STEP files."""
    import cadquery as cq
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    results=[]
    for part in option["geometry"]["parts"]:
        rel=manifest["artifacts"]["parts"][part]["step"]
        source=(out/rel).resolve()
        if not source.is_relative_to(out.resolve()) or not source.is_file():
            raise ValueError(f"衬套改型需要当前交付中的 {part} 原始 STEP")
        sha=hashlib.sha256(source.read_bytes()).hexdigest()
        if manifest.get("hashes",{}).get(rel,sha)!=sha:
            raise ValueError(f"{part} 的原始 STEP 摘要与本次交付记录不符")
        shape=cq.importers.importStep(str(source)).val()
        tools=[]
        for face in shape.Faces():
            if face.geomType()!="CYLINDER":
                continue
            surface=BRepAdaptor_Surface(face.wrapped).Cylinder()
            line=surface.Axis()
            bb=face.BoundingBox()
            if abs(surface.Radius()-2.2)>1e-5 or abs(abs(line.Direction().Y())-1)>1e-7 or abs(bb.ylen-4)>1e-4:
                continue
            point=line.Location()
            tools.append(cq.Solid.makeCylinder(2.75,4.002,(point.X(),bb.ymin-.001,point.Z()),(0,1,0)))
        if len(tools)!=2:
            raise ValueError(f"{part} 需识别到两个 Ø4.4 mm、长 4 mm 的 Y 向耳孔")
        revised=shape.cut(*tools).clean()
        removed=shape.Volume()-revised.Volume()
        expected=2*math.pi*(2.75**2-2.2**2)*4
        if len(revised.Solids())!=1 or not revised.isValid() or abs(removed-expected)>.01:
            raise ValueError(f"{part} 耳孔改型实体校验失败")
        filename=f"materials-study/{part}-bushing-seat.step"
        (out/filename).parent.mkdir(exist_ok=True)
        cq.exporters.export(revised,str(out/filename))
        results.append(dict(part=part,file=filename,baseline_sha256=sha,
                            removed_mm3=round(removed,4),nominal_bores=2))
    return results


def _readable(out,data):
    lines=["# 材料与加工", "", "## 打印件", "",
           "| 零件 | 数量 | 材料与依据 | 工艺与试装 |","|---|---:|---|---|"]
    def cell(s):
        return str(s).replace("|","／").replace("\n"," ")
    for row in data["items"]:
        if row["route"]!="fff":
            continue
        a=row["selection"]
        lines.append(f"| {cell(row['name'])} | {row['qty']} | {cell(a['grade'])}（{cell(a['basis'])}） | {cell(a['focus'])} |")
    lines+=["","## 给定条件的核对","","持续使用温度取决于实际环境、载荷和时间。HDT 只描述规定弯曲应力和试验方法下的热变形结果。"]
    for row in data["items"]:
        s=row.get("selection",{})
        for f in s.get("findings",[]):
            lines.append(f"- {row['name']} · {f['subject']}（{f['state']}）。{f['detail']}")
        if s.get("slice"):
            slice_data=s["slice"]
            mass=slice_data.get("estimates",{}).get("filament_g")
            if mass is not None:
                family=slice_data['settings']['filament_type']
                lines.append(f"- {row['name']} 使用 {family} 类别的切片配置，估算用料 {mass:g} g。密度按配置假设；备料还需考虑试片和重打。")
        user_tds=s.get("requirements",{}).get("tds_url")
        if user_tds:
            lines.append(f"- {row['name']} 的给定资料。[材料数据表](<{user_tds}>)")
    lines+=["","## 采购件、标准件与加工料","","| 项目 | 数量 | 来源方式 | 供货/加工规格 |","|---|---:|---|---|"]
    names={"standard_part":"标准件采购","purchase":"成品采购","stock":"原料采购后加工","fabrication":"制作/外协","on_hand":"已有","review":"待核"}
    for row in data["items"]:
        if row["route"]!="fff":
            extra=("；已给工况 "+cell(json.dumps(row["user_conditions"],ensure_ascii=False))+"，待核该型号额定数据。"
                   if row.get("user_conditions") else "")
            lines.append(f"| {cell(row['name'])} | {row['qty']} | {names[row['route']]} | {cell(row['spec'])}{extra} |")
    if data["wear_option"]:
        opt=data["wear_option"]
        lines+=["","## 滑台耳座磨损时的改型","","基线滑台的前、后铰接各有两个 4 mm 厚打印耳。"
              "若循环试验显示销孔磨损超限，可比较更换衬套的方案。"
              "每个耳孔从 Ø4.4 改为名义 Ø5.5 mm 的座孔，单边多切除 0.55 mm。"
              "厂家给出的座孔范围为 5.500–5.512 mm，图纸可注 Ø5.5 H7。"
              "备选采购增加 4 只 GSM-0405-04，复核现有前后轴销与调隙垫片。", "",
              opt["notes"]+" [igus 目录尺寸行](<"+IGUS+">)"]
        for f in opt.get("study_parts",[]):
            lines.append(f"- [{f['part']} 改型研究模型](<{f['file']}>)。已重开两个耳孔，去除 {f['removed_mm3']:g} mm³。")
    if data.get("grade_evidence"):
        lines+=["","## 原厂试验依据","",PETG["hdt_method"]+"。"+PETG["coupon"]+
                " 按实际零件形式、打印方向、载荷和时长复核成品。[Prusament PETG 数据表](<"+PETG_TDS+">)"]
    if data["kind"]=="reference_printer":
        lines+=["","上游手册第 4 页给出 FDM 材料与切片要求。[Voron 官方手册](<"+VORON_MANUAL+">)"]
    if any(r["route"]=="fff" for r in data["items"]):
        lines+=["","## 样件验收","","记录实际耗材牌号、干燥状态和打印方向。测量最热位置与持续时间；"
                "按实际受力方向测试，检查层间开裂或变形。对滑动、夹持和反复装拆处，按目标循环次数测磨损及间隙。"]
    (out/"materials.md").write_text("\n".join(lines)+"\n",encoding="utf-8")


def write_materials(manifest,out,*,study_cache=None):
    out=Path(out)
    out.mkdir(parents=True,exist_ok=True)
    rows=manifest["bom"]
    req=_requirements(manifest,rows)
    items=[]
    kind=manifest["kind"]
    for row in rows:
        route=_route(row)
        item=dict(id=row["id"],name=row["name"],qty=row["qty"],action=row["action"],route=route,
                  spec=row.get("spec",""),model=row.get("model",""),source=row.get("source",""))
        if route=="fff":
            conditions={**req.get("*",{}),**req.get(row["id"],{})}
            item["selection"]=_assess(kind,row,conditions,_slice_profiles(manifest,row["id"],out))
        if route!="fff" and row["id"] in req:
            item["user_conditions"]=req[row["id"]]
        items.append(item)
    study=manifest.get("material_options",{}).get("linear_axis_bushings",False)
    if type(study) is not bool or study and kind!="linear_axis":
        raise ValueError("耳孔改型只适用于 linear_axis，linear_axis_bushings 须为布尔值")
    ids={row["id"] for row in items}
    option=_wear_option() if kind=="linear_axis" and {"base","slider","front_pin","rear_pin"}<=ids else None
    if study:
        if option is None:
            raise ValueError("耳孔改型缺少基线打印件或配套轴销")
        option["study_parts"]=study_cache if study_cache is not None else _machine_study(manifest,out,option)
    has_data=any(i.get("selection",{}).get("evidence") for i in items)
    data=dict(kind=kind,items=items,wear_option=option,grade_evidence=PETG if has_data else None)
    _json(out/"materials.json",data)
    _readable(out,data)
    return {"materials":"materials.md","materials_data":"materials.json"}


def material_inputs(decision, embedded=None):
    """Keep evidence inputs outside CAD parameters even when supplied inside a recipe."""
    result={}
    for key in ("material_requirements","material_options"):
        if key in (embedded or {}):
            result[key]=embedded.pop(key)
        if key in decision:
            if key in result and result[key]!=decision[key]:
                raise ValueError("配方与外层规格给出的材料条件冲突："+key)
            result[key]=decision[key]
    return result


def material_state(previous,updates):
    requirements={k:dict(v) for k,v in previous.get("material_requirements",{}).items()}
    patch=updates.get("material_requirements",{})
    if not isinstance(patch,dict):
        raise ValueError("material_requirements 须为按零件 ID 索引的对象")
    for k,v in patch.items():
        if v is None:
            requirements.pop(k,None)
            continue
        if not isinstance(v,dict):
            raise ValueError(f"{k} 的材料要求须为对象")
        fields={**requirements.get(k,{}),**v}
        fields={name:value for name,value in fields.items() if value is not None}
        if fields:
            requirements[k]=fields
        else:
            requirements.pop(k,None)
    opt=updates.get("material_options",{})
    if not isinstance(opt,dict) or set(opt)-{"linear_axis_bushings"}:
        raise ValueError("未知材料改型选项")
    options={**previous.get("material_options",{}),**opt}
    if "linear_axis_bushings" in options and type(options["linear_axis_bushings"]) is not bool:
        raise ValueError("linear_axis_bushings 须为布尔值")
    return requirements,{k:v for k,v in options.items() if v}


def reuse_study(previous,active,staging,manifest):
    """Copy a previous optional machining study only when its source parts and output hashes match."""
    if not (previous and manifest["material_options"].get("linear_axis_bushings")
            and active.get("material_options",{}).get("linear_axis_bushings")):
        return None
    from .reuse import file_hash
    receipt=previous/"materials.json"
    if not receipt.is_file() or file_hash(receipt)!=active["hashes"].get("materials.json"):
        return None
    prior=json.loads(receipt.read_text("utf-8")).get("wear_option") or {}
    rows=prior.get("study_parts",[])
    if prior.get("geometry")!=_wear_option()["geometry"] or sorted(r.get("part","") for r in rows)!=["base","slider"]:
        return None
    for r in rows:
        rel=f"materials-study/{r['part']}-bushing-seat.step"
        src=previous/rel
        orig=staging/manifest["artifacts"]["parts"][r["part"]]["step"]
        if (r.get("file")!=rel or not src.is_file() or file_hash(src)!=active["hashes"].get(rel) or
                not orig.is_file() or file_hash(orig)!=r.get("baseline_sha256")):
            return None
    for r in rows:
        dst=staging/r["file"]
        dst.parent.mkdir(exist_ok=True)
        shutil.copyfile(previous/r["file"],dst)
    return rows


def material_intent(message,active,pending=None):
    """Recognize explicit material-only updates; dimensional redesigns still use the design planner."""
    if not active or not message:
        return None
    if (pending or {}).get("reason","").startswith("材料条件应用于") and len(message.strip())<=40:
        message=pending["request"]+"；应用于 "+message
    if not re.search(r"材料(?:工况|要求|核对|评估|条件)|衬套(?:加工)?研究",message):
        return None
    if re.search(r"\d\s*(?:mm|毫米)|(?:行程|孔距|尺寸|外径)(?:改|增|减)",message,re.I):
        return None
    fields={}
    num=r"(-?\d+(?:\.\d+)?)"
    for k,pat in [
        ("max_ambient_temp_c",r"(?:环境温度|环境最高温度|环境温度上限)[为是约到达最高：:\s]*"+num+r"\s*(?:°\s*C|℃|摄氏度|度)"),
        ("max_service_temp_c",r"(?:使用温度|零件温度|工作温度)[为是约到达最高：:\s]*"+num+r"\s*(?:°\s*C|℃|摄氏度|度)"),
        ("load_n",r"(?:载荷|负载|受力)[为是约到达最大：:\s]*"+num+r"\s*(?:N\b|N(?=[\u3400-\u9fff])|牛顿)"),
        ("cycles",r"(?:目标循环|循环|往复)[为是约：:\s]*(\d+)\s*次"),
        ("heat_soak_h",r"(?:热浸|保温)[为是约：:\s]*"+num+r"\s*(?:h\b|小时)")]:
        m=re.search(pat,message,re.I)
        if m: fields[k]=int(m[1]) if k=="cycles" else float(m[1])
    grade=re.search(r"(?:牌号|耗材型号)\s*[为：:]?\s*([^，。；、,;\n]{1,70})",message)
    if grade:
        fields["grade"]=re.split(r"\s+(?:最高环境温度|环境温度|使用温度|工作温度|载荷|循环|热浸)",grade[1],maxsplit=1)[0].strip()
    elif re.search(r"Prusament\s+PETG(?=\s*[，。；、,;]|$)",message,re.I):
        fields["grade"]="Prusament PETG"
    url=re.search(r"https://[^\s，。；、<>]+",message)
    if url:
        fields["tds_url"]=url[0]
    direction=re.search(r"(?:载荷方向|受力方向)\s*[为：:]?\s*([^，。；、,;\n]{1,50})",message)
    if direction:
        fields["load_direction"]=direction[1].strip()
    options={}
    if "衬套" in message and "研究" in message:
        options["linear_axis_bushings"]=not bool(re.search(r"(?:取消|关闭|不再|不要|不用|移除).{0,10}衬套",message))
    if not fields and not options:
        return None
    decision=dict(action="design",kind=active["kind"],changes=[],owned=[],note="更新材料工况与设计研究，沿用当前交付的基线几何。")
    if fields:
        prints=[r for r in active["bom"] if r["action"]=="print"]
        keys=[r["id"] for r in prints if r["name"] in message or re.search(
            r"(?<![a-z0-9_])"+re.escape(r["id"])+r"(?![a-z0-9_])",message,re.I)]
        if re.search(r"(?:全部|所有|各个)打印件",message):
            keys=["*"]
        if not keys and len(prints)==1:
            keys=[prints[0]["id"]]
        if not keys:
            return dict(action="clarify",note="材料条件应用于哪个打印件？可写零件 ID 或所有打印件："+", ".join(r["id"] for r in prints))
        decision["material_requirements"]={k:fields.copy() for k in keys}
    if options:
        decision["material_options"]=options
    return decision
