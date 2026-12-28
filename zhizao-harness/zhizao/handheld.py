"""Serviceable USB-A handheld fan with a printed grip and two vendor-supplied guards."""
import json
import math
from pathlib import Path

from .design import dimension


FAN_SOURCE = "https://www.adafruit.com/product/6099"
SWITCH_SOURCE = "https://www.adafruit.com/product/1620"
PARAMETERS = {
    "grip_length": dimension(105, 85, 135, "圆角握把从安装框下缘至握把底端的长度"),
    "grip_width": dimension(32, 27, 40, "握把宽度"),
}


def normalize_handheld(params):
    if not isinstance(params, dict) or set(params) - PARAMETERS.keys():
        raise ValueError("手持风扇可调 grip_length 和 grip_width。")
    result = {}
    for key, d in PARAMETERS.items():
        v = params.get(key, d["default"])
        if type(v) not in (float, int) or not d["min"] <= v <= d["max"] or not math.isfinite(v):
            raise ValueError(f"{key} 须在 {d['min']}–{d['max']} mm 内。")
        result[key] = float(v)
    return result


def _grip(length, width):
    from .cad import box, cq, cylinder, holes, pattern
    frame = (cq.Workplane("XY").rect(55,55).extrude(4).edges("|Z").fillet(5).val()
             .cut(cylinder((0,0,-1),(0,0,1),24,6)))
    frame = holes(frame, pattern(40,40), 3.5, 0, 4)
    # The narrow neck overlaps the bottom rail. The rest of the grip starts
    # below the fan's 50 mm frame, keeping the upper face free for either grille.
    neck = box(-width/2+4,-39,0,width-8,14.5,4)
    grip = (cq.Workplane("XY").center(0,-27.5-length/2).rect(width,length).extrude(16)
            .edges("|Z").fillet(6).edges(">Z").fillet(2.4).val())
    grip = frame.fuse(neck,grip).clean()
    # Side-open wire bed: neither the USB-A plug nor the switch has to fit through it.
    channel = box(width/2-4.5,-27.5-length-1,9,6,length+2,10)
    slots = [box(width/2-9,y-3.2,-1,2.4,6.4,19) for y in (-44, -27.5-length+14)]
    return grip.cut(channel,*slots).clean()


def _guard(z):
    from .cad import box, cq, cylinder, holes, pattern
    mount = pattern(40,40)
    rings = [cq.Solid.makeTorus(r,0.55,(0,0,z),(0,0,1)) for r in (4,8,12,16,20,23)]
    bars = [box(-28.3,-0.55,z-0.55,56.6,1.1,1.1).rotate((0,0,0),(0,0,1),a) for a in (45,-45)]
    lugs = [cylinder((x,y,z-0.55),(0,0,1),3.4,1.1) for x,y in mount]
    return holes(rings[0].fuse(*rings[1:],*bars,*lugs),mount,3.5,z-0.55,1.1)


def _fan(z):
    from .cad import box, cq, cylinder, holes, pattern
    case = holes(box(-25,-25,z,50,50,11).cut(cylinder((0,0,z-1),(0,0,1),23,13)),
                 pattern(40,40),3.5,z,11)
    hub = cylinder((0,0,z+2),(0,0,1),7,7)
    # Schematic rotor identifies the blade zone and never enters the printable files.
    blade = (cq.Workplane("XY").workplane(offset=z+4).moveTo(1,6)
             .threePointArc((3,14),(-2,21)).lineTo(-7,19)
             .threePointArc((-4,11),(-3,6)).close().extrude(1.4).val())
    blades = [blade.rotate((0,0,0),(0,0,1),n*360/7) for n in range(7)]
    spokes = [box(-1,0,z,2,24,2.5).rotate((0,0,0),(0,0,1),a) for a in (0,120,240)]
    return case.fuse(hub,*spokes,*blades).clean()


def _wire(coords, radius=1.15):
    from .cad import cq, cylinder
    sections = []
    for start, end in zip(coords, coords[1:]):
        delta = tuple(b-a for a,b in zip(start,end))
        length = math.hypot(*delta)
        sections.append(cylinder(start,tuple(d/length for d in delta),radius,length))
    sections.extend(cq.Solid.makeSphere(radius,p) for p in coords[1:-1])
    return cq.Compound.makeCompound(sections)


def build_handheld(params, out):
    from .cad import Part, box, check, cq, cylinder, export_assembly, pattern, pending, row, step
    p = normalize_handheld(params)
    out = Path(out)
    length, width = p["grip_length"], p["grip_width"]
    grip = _grip(length, width)
    rear, front = _guard(-0.55), _guard(15.55)
    motor = _fan(4)
    # Fastener envelope: use separate plain-shank solids; the hardware list
    # carries actual M3 hardware and checks the real grip stack on assembly.
    fasteners = []
    for x,y in pattern(40,40):
        fasteners.append(cylinder((x,y,-8.9),(0,0,1),1.5,25)
                         .fuse(cylinder((x,y,16.1),(0,0,1),2.8,2.2)))
    nuts = [(cq.Workplane("XY").workplane(offset=-5.1).center(x,y).polygon(6,6.35).extrude(4).val()
             .cut(cylinder((x,y,-5.3),(0,0,1),1.55,4.4))) for x,y in pattern(40,40)]
    bottom = -27.5-length
    edge = width/2-1.8
    cable = _wire([(24.5,-22,10),(27,-27,12),(edge,-36,11.5),(edge,bottom+2,11.5),
                   (edge+2,bottom-3,11.5),(30,bottom-10,9),(42,bottom-8,8)])
    # Keep the rated 60×26×14 enclosure. The flexible cables are displayed
    # shortened next to the grip so that the connector sequence remains legible.
    plug = box(42,bottom-12,4,9,8,8)
    socket = box(51,bottom-13,3,12,10,10)
    switch_y = bottom+16
    switch_parts = [socket, _wire([(63,bottom-8,8),(67,bottom-8,8),(69,bottom,8),(69,switch_y,8)]),
                    box(56,switch_y,1,26,60,14), box(64,switch_y+22,15,10,16,1.6),
                    _wire([(69,switch_y+60,8),(69,switch_y+72,8)]),
                    box(64,switch_y+71,4.5,10,10,7),box(63,switch_y+81,5.75,12,9,4.5)]
    parts = [
        Part("grip","圆角握把和安装框",grip,"#287e91",1,True),
        Part("rear_guard","原配进风侧护网（示意）",rear,"#828f98",2,approach=(0,0,-18),bom_id="fan_kit"),
        Part("fan_core","50 mm USB 风扇（叶轮示意）",motor,"#343c47",3,bom_id="fan_kit"),
        Part("front_guard","原配出风侧护网（示意）",front,"#a2aeb6",3,bom_id="fan_kit"),
        Part("fasteners","四根可拆卸穿栓",cq.Compound.makeCompound(fasteners),"#c8ab74",4,bom_id="bolts"),
        Part("nuts","四个防松螺母",cq.Compound.makeCompound(nuts),"#7a8890",4,approach=(0,0,-18)),
        Part("wire","风扇原线与 USB 插头（线长缩示）",cq.Compound.makeCompound([cable,plug]),"#505f70",5,
             approach=(16,0,8),bom_id="fan_kit"),
        Part("switch","外置 USB 线控开关与公母接口（包络示意）",cq.Compound.makeCompound(switch_parts),"#385674",5,
             approach=(20,0,0)),
    ]
    bom = [
        row("grip","圆角握把和安装框",1,"print",f"PETG 设计选材，握把 {length:g} × {width:g} × 16 mm；四孔 Ø3.5，孔距 40×40 mm。"),
        row("fan_kit","Adafruit 6099 双护网 USB 风扇套件",1,"buy","50×50×11 mm，安装孔 40×40 mm、Ø3.5 mm，额定 5 V / 0.2 A。套件包含两面护网、约 1 m USB-A 线和原配螺钉。","Adafruit 6099",FAN_SOURCE),
        row("bolts","M3×25 盘头机螺钉",4,"buy","用于增加 4 mm 安装框后的总叠厚。实测护网安装耳与螺母后的剩余牙数。"),
        row("nuts","M3 防松螺母",4,"buy","与 M3 穿栓匹配，确认锁紧部与螺纹啮合。"),
        row("ties","可重复使用窄扎带",2,"buy","设计规格：穿带段宽 ≤5 mm、厚 ≤2 mm；扣头留在握把背面，能解开检修。"),
        row("switch","Adafruit 1620 USB-A 线控电源开关",1,"buy","USB-A 公至母，切换 +5 V，厂家额定 2 A，原线整体插接。","Adafruit 1620",SWITCH_SOURCE),
        row("power","成品 5 V USB-A 移动电源",1,"buy","持续供电 ≥0.2 A；手持使用时电源放口袋，实测低负载下是否会自动关断。"),
    ]
    steps = [
        step("打印握把","将 grip.stl 的大平面朝下切片，确认四个风扇孔、两个穿带槽和开放走线槽可成形。去除孔口毛刺，实测 40×40 mm 孔距，试握并检查颈部裂纹。","grip"),
        step("托住进风侧护网","拔开 USB，把原配两片网和扇体分开。将进风侧网的四个安装耳贴在打印安装框背面，网罩凸起朝外。以实物确认孔位和网罩边缘受支撑。","fan_kit","grip"),
        step("放入风扇与第二面护网","扇体进风侧贴框正面，转动方形扇框使出线角接近握把导槽。将另一原配网放在出风侧，罩凸起朝外。两片网均须就位。","fan_kit"),
        step("锁紧四角","四根 M3×25 螺钉从出风侧依次穿过前网、扇框、打印框和后网，在背面拧入防松螺母。交叉轻紧，确认未压弯网罩、螺纹完全啮合、外露螺纹不刮手。","bolts","nuts","grip","fan_kit"),
        step("固定原线，连接开关","从扇框外缘将原线放入握把开放槽，留小弯作为应力释放；两根扎带穿过槽孔，轻收至线不能窜入叶轮，扣头置于避手一侧。原 USB 插头直插线控开关母座，整根线无需剪断。","ties","fan_kit","switch"),
        step("双面检查并试转","先断电，检查双面护网固定、边缘无翘起、握持和拉线时均无挠入叶轮。将线控开关置关并接入 5 V 成品移动电源。握柄朝离人方向，拨开关短试，再关断，确认停机。检查振动、异常声及电源低负载掉电。","grip","fan_kit","switch","power"),
        step("拆下风扇检修","关闭线控开关并拔除 USB。解开两根可重复扎带，从开放槽侧面提起原线，托住两面护网后拆下四角螺母和穿栓，沿轴向取出风扇模块。更换后从双面检查重新验证。","ties","fan_kit","nuts","bolts"),
    ]
    steps[-1]["withdraw"] = {"fasteners":[0,0,44],"front_guard":[0,0,27],"fan_core":[0,0,14],
                             "rear_guard":[0,0,-15],"nuts":[0,0,-28],"wire":[12,0,14],"switch":[28,0,0]}
    mounted = [grip, rear, motor, front]
    probes = [cylinder((x,y,-2),(0,0,1),1.51,21) for x,y in pattern(40,40)]
    intrusion = sum(s.intersect(probe).Volume() for s in mounted for probe in probes)
    clashes = sum(s.intersect(motor).Volume() for s in (grip,rear,front))
    single = len(grip.Solids()) == 1
    checks = [
        check("握把与框架连成一个打印实体",single,len(grip.Solids()),"个","Open CASCADE 实体分量。"),
        check("四个穿栓通道贯通",intrusion<1e-6,round(intrusion,5),"mm³","用 Ø3.02 mm 同轴探针贯穿两片护网、打印框和扇框。"),
        check("风扇与握把及护网简模无实体干涉",clashes<1e-6,round(clashes,5),"mm³","比较归位处模型的正体积交集。护网耳厚与网丝位置采用示意几何。"),
        check("外侧走线避开叶轮区", cable.intersect(cylinder((0,0,4),(0,0,1),23,11)).Volume()<1e-6,
              23,"mm","把简模叶轮区视为半径 23 mm、长 11 mm 的完整圆柱，检查所示线束与该体积的交集。"),
        check("开关额定电流比较",2.0>=0.2,2.0,"A","Adafruit 1620 开关额定 2 A，6099 风扇标称 5 V、0.2 A。"),
        pending("实物指护、夹持和握持","原配两面护网完整固定；实测网孔、变形、边缘可触及区域，确认正常握持时无法接触叶轮。验证导线和头发不会被吸入。"),
        pending("实配线径与固定件","用两片实物护网校核 M3 长度、螺母锁紧和外露长度；用原线试装导槽与扎带，轻拉后绝缘完整、线束远离叶轮。"),
        pending("运行试验","确认成品移动电源在该负载下保持 5 V，记录起停、握持舒适度、噪声、振动与持续运行情况。"),
    ]
    notes = ["前后护网、叶轮与螺钉采用装配示意模型。制造商文档提供扇框、电气额定值及套件内容；握把、导槽、安装余量为本设计。",
             "本机使用外置成品 USB-A 移动电源，开关位于电源一端。动画缩短了柔性线束的显示长度，外置开关没有安装在握把上。额定电流不能代替实测启动电流和续航。",
             "[供电连接与取件示意](wiring.md)"]
    result = export_assembly("handheld_fan",p,out,parts,bom,steps,checks,[FAN_SOURCE,SWITCH_SOURCE],notes)
    wiring = """# 供电连接与拆卸

```text
USB-A 移动电源（5 V 母口）
   └─ #1620 开关公头 → 线控开关（切换 +5 V）→ 开关母座
                                                  └─ #6099 风扇原装公头 → 约 1 m 原线 → 5 V 风扇
```

原线从扇框外缘走向握把开放槽，经两道可解扎带固定。插接处在移动电源一侧。拨到 OFF 后叶轮可能惯性转动，拆装前拔掉电源并等到叶轮静止。

从出风侧向进风侧，紧固叠层依次为螺钉头、前网安装耳、风扇方框、4 mm 打印安装框、后网安装耳、防松螺母。拆除紧固件及两道扎带后，整个带原线模块可取出。
"""
    (out/"wiring.md").write_text(wiring,encoding="utf-8")
    result["artifacts"]["wiring"] = "wiring.md"
    (out/"cad-result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    return result
