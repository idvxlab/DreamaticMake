"""Deterministic millimetre B-rep construction, checks and fabrication artifacts."""

from dataclasses import dataclass
from pathlib import Path
import json
import math

import cadquery as cq

from .design import normalize


FAN_SPEC = "https://www.noctua.at/en/products/nf-a4x10-5v/specifications"
FAN_GUIDE = "https://www.noctua.at/en/products/nf-a4x10-5v/downloads"
ACTUATOR = "https://www.actuonix.com/l12-50-50-6-r"
ACTUATOR_PDF = "https://www.actuonix.com/assets/images/datasheets/ActuonixL12Datasheet.pdf"
MAESTRO = "https://www.pololu.com/product/1350"
MAESTRO_MANUAL = "https://www.pololu.com/docs/0J40/all"


@dataclass
class Part:
    id: str
    name: str
    shape: cq.Shape
    color: str
    stage: int
    printable: bool = False
    moving: bool = False
    approach: tuple = (0, 0, 18)
    bom_id: str = ""


def box(x, y, z, dx, dy, dz):
    return cq.Solid.makeBox(dx, dy, dz, (x, y, z))


def cylinder(point, direction, radius, length):
    return cq.Solid.makeCylinder(radius, length, point, direction)


def holes(shape, centers, diameter, z, height):
    tools = [cylinder((x, y, z - 1), (0, 0, 1), diameter / 2, height + 2) for x, y in centers]
    return shape.cut(*tools).clean()


def pattern(px, py):
    return [(i*px/2, j*py/2) for i in (-1, 1) for j in (-1, 1)]


def row(id, name, qty, action, spec, model="", source=""):
    return dict(id=id, name=name, qty=qty, action=action, mode=action, spec=spec, model=model, source=source)


def step(title, instruction, *parts):
    return dict(title=title, instruction=instruction, parts=list(parts))


def check(name, ok, value, unit, basis):
    return dict(name=name, status="pass" if ok else "fail", value=value, unit=unit, basis=basis)


def pending(name, basis):
    return dict(name=name, status="pending", value=None, unit="", basis=basis)


def _plate(p):
    w,h,t,px,py,d = (p[k] for k in ("width","height","thickness","pitch_x","pitch_y","hole_d"))
    centers = pattern(px, py)
    plate = holes(box(-w/2,-h/2,0,w,h,t), centers,d,0,t)
    edge = (min(w-px, h-py)-d)/2
    expected = (w*h-math.pi*d*d)*t
    checks = [check("四孔贯通体积",abs(plate.Volume()-expected)<0.01,round(plate.Volume(),3),"mm³",
                    "实体体积与板坯体积减去四个贯通圆柱的体积比对，容差 0.01 mm³。"),
              check("最薄孔边",edge>=1.5,round(edge,3),"mm","由输入尺寸计算的最小边距。"),
              pending("配对零件适配与承载","提供对件的孔距、紧固件和载荷后试装验证。")]
    parts=[Part("plate","四孔安装板",plate,"#1e8994",1,True)]
    bom=[row("plate","四孔安装板",1,"print",f"{w:g} × {h:g} × {t:g} mm；4 × Ø{d:g} mm")]
    steps=[step("打印安装板",f"将 plate.stl 的大平面贴床打印。板厚 {t:g} mm。","plate"),
           step("实测接口",f"清理孔口，以卡尺或通止规检查孔径 Ø{d:g} mm。两同径孔的外跨距减去一个实测孔径即中心距；目标 X {px:g}、Y {py:g} mm。","plate")]
    return parts,bom,steps,checks,[],[]


def _fan_duct(p):
    pitch,w,h,length,offset,wall = (p[k] for k in ("fan_pitch","outlet_width","outlet_height","length","offset","wall"))
    centers = pattern(pitch,pitch)
    # Reserve a 5.3 mm-radius wrench corridor at all four fasteners at the inlet.
    inner = min(16.5, pitch / math.sqrt(2) - 5.3 - wall)
    flange = holes(box(-22,-22,0,44,44,3), centers,4.5,0,3)
    def loft(r, a, b):
        return (cq.Workplane("XY").workplane(offset=3).circle(r).workplane(offset=length)
                .center(offset,0).rect(a,b).loft(ruled=True).val())
    shell = loft(inner+wall,w+2*wall,h+2*wall).cut(loft(inner,w,h))
    duct = flange.cut(cylinder((0,0,-1),(0,0,1),inner,5)).fuse(shell).clean()
    fan_frame = holes(box(-20,-20,-12,40,40,12),centers,4.3,-12,12).cut(
        cylinder((0,0,-13),(0,0,1),17.2,14)).clean()
    corridors = [cylinder((x,y,3.01),(0,0,1),5.0,8) for x,y in centers]
    interference=sum(duct.intersect(c).Volume() for c in corridors)
    if interference > 1e-4:
        raise ValueError("风道靠近螺母扳手空间；请增大风道长度、减小出口偏移或出口宽度。")
    parts=[Part("duct","打印风道",duct,"#187f91",1,True),
           Part("fan","风扇框架（安装包络）",fan_frame,"#bd8157",2,approach=(0,0,-24))]
    bolts=[]
    for x,y in centers:
        bolts += [cylinder((x,y,-12.8),(0,0,1),2,25).fuse(cylinder((x,y,-16.8),(0,0,1),3.5,4))]
    parts.append(Part("bolt","4 根 M4 螺钉（光杆简模）",cq.Compound.makeCompound(bolts),"#939fab",3,approach=(0,0,-20)))
    standard = pitch==32
    fan_name="Noctua NF-A4x10 5V" if standard else "待确认的40 mm三针5 V风扇"
    bom=[row("duct","40 mm 转接风道",1,"print",f"入口 Ø{2*inner:.1f}；出口 {w:g} × {h:g} mm"),
         row("fan",fan_name,1,"buy",f"孔距 {pitch:g} × {pitch:g}，框厚包络12 mm；5 V三针",fan_name,FAN_SPEC if standard else ""),
         row("bolt","M4×25 内六角圆柱头螺钉",4,"buy","由进风侧装入；确认实物孔可穿过 M4"),
         row("nut","M4 自锁螺母",4,"buy","风道侧固定，螺纹完全啮合"),
         row("washer","M4 平垫圈",8,"buy","螺钉头及螺母下各一片，外径不超过 9 mm"),
         row("supply","稳压5 V USB电源与风扇USB适配线",1,"buy","核对风扇包装中是否已含线；USB适配线需与该三针引脚匹配。")]
    steps=[step("打印风道",f"duct.stl 法兰面贴打印床。去除内腔支撑；实测入口孔距 {pitch:g} mm，确认出风口通畅。","duct"),
           step("对齐风向",f"将 {fan_name} 的排风侧贴合法兰，箭头指向风道，电缆从外侧引出。","fan"),
           step("固定四角","四根螺钉各套平垫从风扇侧穿入，每个出口侧螺钉装平垫和自锁螺母，交叉拧紧；检查叶轮与线束不接触。","bolt","nut","washer"),
           step("低压试转","核对风扇铭牌与适配线后接 5 V。标准型号的黑线为地、红线为 +5 V、黄线为测速；采用成品 USB 适配线。用薄纸在出口外侧确认风向，记录实测结果。","fan","supply")]
    checks=[check("风扇与风道实体相交体积",fan_frame.intersect(duct).Volume()<1e-4,round(fan_frame.intersect(duct).Volume(),5),"mm³","采用含减振垫的 12 mm 外形包络，风扇内腔和叶轮简化。"),
            check("四角工具空间",interference<1e-4,round(interference,5),"mm³","四个 Ø10 mm、高 8 mm 的套筒包络从法兰外面起检验，与风道求交。"),
            pending("风量、噪音与最薄实际壁厚","仅建模通道几何；斜面法向壁厚须切片检查，实测风量。")]
    if not standard:
        checks.append(pending("替代风扇接口","32 mm 以外孔距来自用户参数；替代件的板厚、孔径、外形、电压和引脚需核实。"))
    notes=["采购件为用于装配的简化模型。动画示意装入方向；垫圈、螺母和线束可在物料清单查看。"]
    if not standard: notes.append("该方案需要核对替代风扇，当前风扇仅作用户给定孔距的假设包络。")
    return parts,bom,steps,checks,[FAN_SPEC,FAN_GUIDE] if standard else [],notes


def build(kind, params, out: Path):
    p=normalize(kind,params)
    if kind == "stepper_slide":
        from .stepper_slide import build_slide
        return build_slide(p, out)
    functions={"plate":_plate,"fan_duct":_fan_duct,"linear_axis":_linear_axis}
    return export_assembly(kind,p,out,*functions[kind](p))


def export_assembly(kind,p,out,parts,bom,steps,checks,sources,notes,extra_artifacts=None,linkage=None):
    out=Path(out)
    out.mkdir(parents=True,exist_ok=True)
    if not all(part.shape.isValid() and part.shape.Volume()>0 for part in parts):
        raise ValueError("CAD 实体无效或体积为零。")
    checks.append(check("实体有效性",True,len(parts),"项","Open CASCADE 实体校验及正体积检查。"))
    assembly=cq.Assembly(name=f"{kind}_assembly")
    files={}
    for part in parts:
        assembly.add(part.shape,name=part.id,color=cq.Color(part.color))
        if part.printable:
            bb=part.shape.BoundingBox()
            printable=part.shape.translate((-bb.xmin,-bb.ymin,-bb.zmin))
            files[part.id]={ext:f"{part.id}.{ext}" for ext in ("stl","step")}
            for ext,path in files[part.id].items():
                cq.exporters.export(printable,str(out/path))
    assembly.export(str(out/"assembly.step"))
    result=dict(kind=kind,params=p,bom=bom,steps=steps,checks=checks,sources=sources,notes=notes,
                assembly_parts=[dict(id=a.id,bom_id=a.bom_id or a.id,name=a.name,stage=a.stage,
                                     moving=a.moving,printable=a.printable) for a in parts],
                artifacts=dict(assembly="assembly.step",viewer="assembly.html",guide="guide.md",parts=files,**(extra_artifacts or {})))
    from .cad_viewer import write_viewer
    write_viewer(out/"assembly.html",kind,parts,steps,p.get("travel",0),p.get("joint"),linkage)
    _guide(out/"guide.md",result)
    (out/"cad-result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    return result


def _guide(path,r):
    lines=["# 制作与装配", "", "单位为毫米。assembly.html 可离线播放装配过程与可用行程。","",
           "## 物料","", "| 项目 | 数量 | 规格 |","|---|---:|---|"]
    for item in r["bom"]:
        lines.append(f"| {item['name']} | {item['qty']} | {item['spec']} |")
    lines+=["","## 制作步骤",""]
    for i,s in enumerate(r["steps"],1):
        lines.append(f"{i}. **{s['title']}**　{s['instruction']}")
    lines+=["","## 已检查与待验证",""]
    for c in r["checks"]:
        value="" if c['value'] is None else f" {c['value']} {c['unit']}"
        lines.append(f"- {c['status']} · {c['name']}{value}。{c['basis']}")
    lines+=["",*r["notes"],"",*r["sources"]]
    path.write_text("\n".join(lines)+"\n",encoding="utf-8")


def _linear_axis(p):
    from .cad_axis import linear_axis
    return linear_axis(p)
