"""Unloaded horizontal bench slide. Motor and controller reference dimensions are in mm."""
import json
import math
from pathlib import Path

from .cad import Part, box, check, cylinder, export_assembly, holes, pending, row, step

HERE = Path(__file__).parent
MOTOR_DRAWING = "https://cdn.robotshop.com/media/j/jsu/rb-jsu-11/pdf/uln2003a-stepper-motor-kit-datasheet.pdf"
UNO_DRAWING = "https://content.arduino.cc/assets/UNO-TH_Rev3e-reference.zip"
UNO_DOC = "https://docs.arduino.cc/resources/datasheets/A000066-datasheet.pdf#page=11"
DRIVER_DOC = "https://www.ti.com/lit/ds/symlink/uln2003a.pdf"
RADIUS = 20.0


def disc(x, y, z, radius, height):
    return cylinder((x, y, z), (0, 0, 1), radius, height)


def rotate_z(shape, angle):
    return shape.rotate((0, 0, 0), (0, 0, 1), angle)


def build_slide(params, out):
    travel = params["travel"]
    half = travel / 2
    angle = math.degrees(math.asin(half / RADIUS))
    out.mkdir(exist_ok=True, parents=True)
    mounts = [(-17.5, -8), (17.5, -8)]
    # Deck underside is the motor's mating face. The mounting ears are below it.
    deck = holes(box(-41, -22, 22, 82, 59, 3), mounts, 3.5, 22, 3)
    deck = deck.cut(disc(0, 0, 21, 4.8, 6))
    feet = [box(x, y, 0, 5, 9, 22) for x in (-41, 36) for y in (-22, 28)]
    # Open-top guides permit vertical engagement of the peg in the slot.
    ledges = [box(-39, y, 25, 78, 7, 8.2) for y in (-17, 30)]
    fences = [box(-39, y, 33.2, 78, 2.65, 4) for y in (-17, 34.35)]
    clamp_tabs = [box(x, -22, 0, 15, 9, 4) for x in (-51, 36)]
    base = deck.fuse(*feet, *ledges, *fences, *clamp_tabs).cut(box(-.3, 34.35, 36.5, .6, 2.65, 1)).clean()

    bore = disc(0, 0, 25.9, 2.6, 8).intersect(box(-1.6, -3, 25.9, 3.2, 6, 8))
    arm = disc(0, 0, 26.5, 5.6, 6).fuse(disc(0,0,26,4.2,.5),box(-3.8, 0, 26.5, 7.6, RADIUS, 6),
          disc(0, RADIUS, 26.5, 3.8, 6), disc(0, RADIUS, 32.5, 2, 5.6)).cut(bore).clean()
    slot = box(-2.3, 7, 32, 4.6, 15, 7).fuse(disc(0, 7, 32, 2.3, 7), disc(0, 22, 32, 2.3, 7))
    carriage = box(-10, -14, 33.2, 20, 48, 4).cut(slot, box(-.3, 31, 36.5, .6, 3, 1)).clean()
    # The motor can is a proxy, the two screw holes, output axis and flats are explicit.
    flange = holes(box(-21, -11.5, 21.1, 42, 7, .9), mounts, 4.2, 21, 1.2)
    shaft = disc(0, 0, 26, 2.5, 6).intersect(box(-1.5, -3, 26, 3, 6, 6))
    motor = disc(0, -8, 3, 14, 19).fuse(flange, disc(0, 0, 22, 4.5, 1.5)).clean()
    shaft = disc(0, 0, 23.5, 2.5, 2.5).fuse(shaft).clean()

    # Place the separate tray beside the mechanism. Use all four EAGLE board holes.
    ux, uy = -36, 53
    board_holes = [(ux+x, uy+y) for x, y in ((66.04, 35.56), (66.04, 7.62), (15.24, 50.8), (13.97, 2.54))]
    tray = box(ux-4, uy-4, 0, 122, 61, 3)
    for x, y in board_holes:
        tray = tray.fuse(disc(x, y, 3, 2.5, 4), disc(x, y, 7, 1.35, 2.6))
    # The driver is held by a tie through slots; it does not rely on a guessed hole pitch.
    dx, dy = ux+75, uy+8
    for y in (dy-3, dy+30):
        tray = tray.cut(box(dx+12, y, -1, 5, 2.4, 6))
    for x in (dx+3, dx+28):
        tray = tray.fuse(box(x, dy+2, 3, 2.5, 25, 2))
    for x in (dx+4, dx+12):
        tray = tray.cut(box(x, uy+48, -1, 3.6, 2.4, 6))
    tray = tray.clean()
    uno = holes(box(ux, uy, 7, 68.6, 53.4, 1.6), board_holes, 3.2, 7, 1.6)
    driver = box(dx, dy, 5, 34, 29, 1.6)
    parts = [Part("base", "电机支架与开口导轨", base, "#285961", 1, True),
             Part("tray", "控制板绝缘托盘", tray, "#356a76", 1, True),
             Part("motor", "28BYJ-48 电机外形和安装耳", motor, "#949da4", 2, approach=(0,-20,-14), bom_id="motor_kit"),
             Part("shaft", "输出轴双扁", rotate_z(shaft, angle), "#909ba2", 2, approach=(0,-20,-14), bom_id="motor_kit"),
             Part("crank", "双扁孔曲柄与驱动销", rotate_z(arm, angle), "#d67531", 3, True),
             Part("slider", "带横槽滑块", carriage.translate((-half,0,0)), "#e5b85d", 4, True, True),
             Part("uno", "UNO R3 板外形", uno, "#248d98", 5),
             Part("driver", "ULN2003 驱动板包络", driver, "#34815e", 5, bom_id="motor_kit")]

    checks = []
    y_min = math.sqrt(RADIUS**2-half**2)
    checks.append(check("销在横槽内的连续运动", 7 <= y_min and RADIUS <= 22,
                        round(y_min,3), "mm", "销心 y=√(20²−x²)，全程位于槽心线 7–22 mm；销 Ø4，槽宽 4.6 mm。"))
    checks.append(check("滑块导轨连续扫掠", carriage.translate((-half,0,0)).BoundingBox().xmin >= -39
                        and 10+half <= 39 and base.intersect(box(-half-10,-14,33.2,20+travel,48,4)).Volume()<1e-5,
                        travel, "mm", "全行程的实心长方体包络与导轨求交，两侧名义间隙各 0.35 mm。"))
    overlap = 0
    for i in range(17):
        x = -half + travel*i/16
        a = -math.degrees(math.asin(x/RADIUS))
        moving = rotate_z(arm, a)
        overlap = max(overlap, moving.intersect(base).Volume(),
                      moving.intersect(carriage.translate((x,0,0))).Volume())
    checks.append(check("曲柄装配运动抽查", overlap<1e-5, round(overlap,5), "mm³", "含两端、中位在内的17处，曲柄对底座和滑块实体。"))
    checks.append(check("双扁轴与曲柄配合", shaft.intersect(arm).Volume()<1e-5, 6, "mm",
                        "双扁段名义从26至32 mm，轮毂下凸0.5 mm落在圆轴向双扁过渡的肩面；轴 Ø5/双扁3，设计孔 Ø5.2/双扁3.2。"))
    nut_gap = 17.5-14-5.5/math.sqrt(3)
    checks.append(check("螺母对电机壳的径向间隙", nut_gap>0, round(nut_gap,2), "mm",
                        "M3六角螺母按对边5.5 mm换算外接半径，和 Ø28 名义机壳比较。逐个检查金属耳、外壳折边和导线。"))
    axes_ok = all(not base.isInside((x,y,23)) and not motor.isInside((x,y,21.5)) for x,y in mounts)
    checks.append(check("电机安装基准", axes_ok and motor.intersect(base).Volume()<1e-5, 35, "mm",
                        "电机耳孔中心距 35±0.2 mm；输出轴相对孔列中点偏 8 mm。底板通孔 Ø3.5，中心凸台避让 Ø9.6。"))
    checks.append(check("UNO 四个定位柱", uno.intersect(tray).Volume()<1e-5 and
                        all(tray.isInside((x,y,8)) and not uno.isInside((x,y,8)) for x,y in board_holes),
                        4,"孔","从原厂 UNO-TH Rev3e EAGLE 取四个 Ø3.2 孔中心，打印定位柱 Ø2.7、底部净高 4 mm。"))
    checks.append(check("曲柄与滑块名义轴向间隙", 33.2>32.5 and 38.1>37.2, .7, "mm",
                        "曲柄顶面 32.5、滑块底面 33.2、滑块顶面 37.2、销顶 38.1 mm。"))
    checks.append(pending("到料与实物复核","电机轴伸、双扁、驱动板外形及焊点、扎带路径、实际32 mm回差与失步、打印摩擦均须试装。"))
    shopping = json.loads((HERE/"slide-cn.json").read_text(encoding="utf-8"))
    bom = [row(p.id,p.name,1,"print","使用本修订 STL，PETG；清理孔与支撑后试装。") for p in parts if p.printable]
    for r in shopping:
        entry = row(r["id"], r["name"], r["qty"], "buy", r["spec"])
        entry["unit"] = r["unit"]
        bom.append(entry)
    steps = [
        step("打印四个零件","按本版 STL 打印底座、曲柄、带横槽滑块和绝缘托盘。底座可倒置让平台大面得到支撑；切片时检查桥下与导轨支撑。清除双扁孔和销边毛刺。","base","tray","crank","slider","filament"),
        step("从下方安装电机","先把底座翻转。电机凸台对准中心孔，两个安装耳对准孔距35 mm的通孔，线束朝开口。M3×10盘头螺钉依次套弹垫、平垫，再从台面向下穿过支架和耳片，下面锁M3六角螺母，确保螺丝头给曲柄让位。翻回后用工作台夹具夹住底座侧边压脚。","base","motor_kit","screws"),
        step("对中曲柄","断电。用卡尺核对输出轴 Ø5、双扁约3 mm。曲柄从上方套入，轮毂下凸台落在双扁轴肩，曲柄臂底面与台面名义相隔1.5 mm。轻合即可；太松会丢零，太紧应先修孔。可在卸下曲柄时轻点动电机调整双扁方向，再断电装回。","motor_kit","crank","base"),
        step("落入滑块并测中点","将销朝向导轨中部的 +Y，即曲柄与滑台行程方向垂直。从上方把横槽套住销，滑块两端搁在导轨台阶上。在底座标出滑块中位。装配动画默认显示左端；实际标定从中位开始。空载水平使用。","slider","crank","base"),
        step("安装电路板并接线","UNO四孔套到定位柱上，USB朝外。驱动板放在旁边绝缘托架上，用扎带经过空白PCB边固定，避开焊点、插座和元件；另一根固定出线。按接线表连接 D8–D11 到 IN1–IN4，电机五线插入带键插座。","tray","uno","motor_kit","ties","jumpers"),
        step("核对两路供电","先拔下驱动板。外置5 V电源插入DC5525母座，万用表实测端子电压和极性后断电；正端到驱动板＋，负端到驱动板－并分一根接UNO GND。电脑USB-B单独供UNO。两路只共地，外置正极与UNO的5V/VIN保持断开。","adapter","dc_socket","uno","motor_kit","usb_b","jumpers"),
        step("标定并从电脑运行一次往返",f"用 Arduino IDE 选择 Arduino Uno，上传 slide_control.ino。打开115200波特串口监视器。空载对准中点后发 Z；用 + 或 - 粗调、> 或 < 微调。从中点向两侧分别实测 {half:g} mm，在左端发 L，在右端发 R，确认两标记距离 {travel:g} mm 后发 G。滑块依次去左端、右端、返回左端后停止。! 停止并清零标定；断电、复位或轴打滑后重新标定。","crank","slider","uno","motor_kit")]
    pins = (8, 9, 10, 11)
    nets = [
        ("USB", ("PC.USB", "UNO.USB-B"), "USB 2.0 数据线；电脑单独给 UNO 供电"),
        ("+5V", ("DC5525.+", "ULN2003.+"), "实测正极接驱动板电机电源＋"),
        ("GND", ("DC5525.-", "ULN2003.-", "UNO.GND"), "两根线共接电源负端，各接一块板"),
        *((f"IN{i}", (f"UNO.D{pin}", f"ULN2003.IN{i}"), "2.54 mm 公对母跳线") for i,pin in enumerate(pins,1)),
        ("电机", ("ULN2003.五针插座", "28BYJ-48.五针插头"), "原配带键插头，电机铭牌必须为 5 V"),
    ]
    endpoints = [pin for _, pins_on_net, _ in nets for pin in pins_on_net]
    connected = {name:set(points) for name,points,_ in nets}
    valid = (len(set(endpoints)) == len(endpoints) and connected["+5V"] == {"DC5525.+","ULN2003.+"}
             and {"DC5525.-","ULN2003.-","UNO.GND"} == connected["GND"]
             and len(set(pins)) == 4 and not {"UNO.5V","UNO.VIN"}.intersection(endpoints))
    checks.append(check("供电和控制网络",valid,len(nets),"组","检查电源正极隔离、共同地线、四个独立GPIO与五针电机插接。固件和接线表取同一组引脚；极性和实际端子须用万用表确认。"))
    wiring = """# 接线与上电检查

| 网络 | 连接的端点 | 导线或连接器 |
|---|---|---|
"""
    wiring += "".join(f"| {name} | {' ↔ '.join(points)} | {note} |\n" for name,points,note in nets)
    wiring += "\n电源跳线保留板端所需的公/母头，另一端剥线压入转接头。核对板上丝印和电机铭牌。保留驱动板原配电源跳帽的导通配置。单独插电源、用万用表确认实际正负端和约 5 V 电压，断电接线后再通电。UNO 只由电脑 USB 供电。首次空载点动，抖动或只发热时断开电机电源复核线序。关机先断开电机电源，再拔 USB。\n"
    (out/"wiring.md").write_text(wiring, encoding="utf-8")
    firmware=out/"slide_control"/"slide_control.ino"
    firmware.parent.mkdir(exist_ok=True)
    limit=round((angle+5)*4096/360)
    sketch=(HERE/"slide-control.ino").read_text(encoding="utf-8").replace("__STEP_LIMIT__",str(limit))
    firmware.write_text(sketch.replace("__DRIVE_PINS__",", ".join(map(str,pins))),encoding="utf-8")
    return export_assembly("stepper_slide",params,out,parts,bom,steps,checks,[MOTOR_DRAWING,UNO_DRAWING,UNO_DOC,DRIVER_DOC],
        [f"设计计算：曲柄半径20 mm，指令端角为中位两侧各 {angle:.2f}°。实机开环，减速比和回差要用标尺标定。",
         "图纸尺寸来自电机参考件与原厂 UNO R3；采购页确认销售规格。驱动板34×29 mm为设计包络，未建模连接器、焊点与线束；用无金属托架现场确认。",
         "此版用于水平、空载演示。需自备3D打印设备、卡尺、万用表、剥线工具、十字起子、5.5 mm小扳手和桌夹。四个打印件与旧版分别领料。"],
        extra_artifacts={"firmware":"slide_control/slide_control.ino","wiring":"wiring.md"},
        linkage={"rotors":["crank","shaft"],"radius":RADIUS})
