"""One-axis, unloaded bench demonstrator with an integral guided carriage."""
import math

import cadquery as cq

from .cad import (Part, box, cylinder, holes, row, step, check, pending, ACTUATOR,
                  ACTUATOR_PDF, MAESTRO, MAESTRO_MANUAL)


BOARD_DXF = "https://www.pololu.com/file/0J901/usc02a02-drill.dxf"
BOARD_DIMENSIONS = "https://www.pololu.com/file/0J1172/micro-maestro-6-channel-usb-servo-controller-dimensions.pdf"


def ears(x, gap, bottom, axis_z):
    # Both eyes are supported in double shear. Shim the purchased eye to centre.
    arms = [box(x-5, y, bottom,10,4,axis_z+5-bottom) for y in (-gap/2-4,gap/2)]
    bore = cylinder((x,-gap/2-5,axis_z),(0,1,0),2.2,gap+10)
    return [a.cut(bore) for a in arms]


def linear_axis(p):
    travel, gap = p["travel"], p["clearance"]
    rear, z = 12.0, 24.0
    front = rear+102+2                     # 2 mm reserved at the closed end
    rail_start, rail_end = front-16, front+50+16
    base_length=rail_end+3
    mounting_centers = [(12.0,-29.0), (rail_end-10,-29.0)]
    base=box(0,-23,0,base_length,46,4).fuse(box(14,20,0,46,33,4))
    for x,y in mounting_centers:
        base=base.fuse(cylinder((x,y,0),(0,0,1),8,4), box(x-8,y,0,16,9,4))
    base=holes(base,mounting_centers,4.6,0,4)
    guides = []
    for s in (-1,1):
        y0=17+gap if s==1 else -20-gap
        y1=13+gap if s==1 else -20-gap
        guides.extend([box(rail_start,y0,4,rail_end-rail_start,3,5.5),
                       box(rail_start,y1,7+gap,rail_end-rail_start,7,3)])
    board_x, board_y = 21.0, 27.0
    centers = [(board_x+2.54,board_y+2.54),(board_x+17.145,board_y+19.05)]
    bosses=[cylinder((x,y,4),(0,0,1),2.3,6) for x,y in centers]
    base=holes(base.fuse(*guides,*ears(rear,20.4,4,z),*bosses),centers,2.4,0,10)
    for x,y in centers:
        # M2 hex nut at 4 mm across flats, restrained while driving the screw from above.
        pocket=cq.Workplane("XY",origin=(x,y,-1)).polygon(6,4.3/math.cos(math.pi/6)).extrude(3.1).val()
        base=base.cut(pocket)
    base=base.clean()
    carriage=box(front-12,-17,4,24,34,3).fuse(
        box(front-12,-13,7,24,26,3),*ears(front,14,10,z)).clean()
    # Fixed housing and moving rod are envelope representations; do not export
    # them as manufactured parts. Cut the housing tunnel for a telescoping rod.
    housing=box(rear-6,-9,z-9,94,18,18)
    housing=housing.cut(cylinder((rear,-10,z),(0,1,0),2.125,20),
                        cylinder((rear+8,0,z),(1,0,0),4.8,90)).clean()
    eye=cylinder((front,-6,z),(0,1,0),4.5,12)
    rod=cylinder((front-71,0,z),(1,0,0),3,71).fuse(eye).cut(
        cylinder((front,-7,z),(0,1,0),2.125,14)).clean()
    pcb=holes(box(board_x,board_y,10,30.48,21.59,1.57),centers,2.18,10,1.57)
    rear_pin=cylinder((rear,-15,z),(0,1,0),2,40)
    front_pin=cylinder((front,-12,z),(0,1,0),2,35)
    parts=[Part("base","底座、导轨及电路板支柱",base,"#246f7e",1,True),
           Part("slider","滑块与前耳座",carriage,"#e7a337",2,True,True,(rail_end-front+15,0,0)),
           Part("actuator","推杆机身（包络）",housing,"#405663",5),
           Part("rod","伸缩杆与端耳（包络）",rod,"#a8b8bd",5,moving=True,bom_id="actuator"),
           Part("rear_pin","后轴销（光杆简模）",rear_pin,"#8b99a8",6,approach=(0,-25,0)),
           Part("front_pin","前轴销（光杆简模）",front_pin,"#8b99a8",6,moving=True,approach=(0,-25,0)),
           Part("controller","Micro Maestro 6 印制板外形",pcb,"#418755",3)]
    bom=[row("base","滑台底座",1,"print",f"约 {base_length:g} × 90 mm；含导轨、后耳座、两个 Ø4.6 mm 固定孔和电路板支柱"),
         row("slider","滑块",1,"print",f"每侧间隙 {gap:g} mm；以底面贴床打印"),
         row("actuator","Actuonix L12-R 线性舵机",1,"buy","6 V，50 mm最大行程，50:1；两端 Ø4.25 mm 销孔；三针RC版","L12-50-50-6-R",ACTUATOR),
         row("controller","Pololu Micro Maestro 6 已焊接版",1,"buy","编号1350；USB Mini-B；0号舵机通道","Pololu 1350",MAESTRO),
         row("rear_pin","后铰接螺栓 M4×40",1,"buy","部分螺纹六角头，头下光杆至少 25 mm，双耳外跨 28.4 mm，螺纹须穿过锁紧圈"),
         row("front_pin","前铰接螺栓 M4×35",1,"buy","部分螺纹六角头，头下光杆至少 18 mm，双耳外跨 22 mm，螺纹须穿过锁紧圈"),
         row("lock_nut","M4 尼龙锁紧螺母",2,"buy","各枢轴一只，保留转动自由度"),
         row("shim","M4 平垫圈及调隙垫片组合",1,"buy","备外垫 4 片（每片厚≤1 mm）；另备内径可过 M4 的薄垫片或隔套。两处耳座内跨分别为 20.4 和 14 mm，实测购件耳宽后分别配两侧等厚隔套，给转动留轴向游隙。"),
         row("pcb_fastener","M2×12 紧固件组",2,"buy","每组含螺钉、0.6–0.8 mm 绝缘垫及对边 4 mm/厚≤1.8 mm 的六角螺母各一；底部六角槽对边 4.3 mm，深 2.1 mm"),
         row("mount_bolts","托板固定螺栓组 M4×30",2,"buy","每组配两片平垫与一只螺母，固定 4 mm 厚的底座耳片与 15 mm 厚托板"),
         row("mount_board","滑台托板",1,"stock","平整可钻孔板材，约 230 × 110 × 15 mm，按底座两个固定孔转印钻孔"),
         row("usb","USB Mini-B 数据线",1,"buy","连接PC，给控制板逻辑供电",source=MAESTRO_MANUAL),
         row("psu","稳压 6 V DC 电源与舵机电源接头",1,"buy","额定至少 1 A；需适配板上 2.54 mm 三针排针的母插壳，中间接正、板边侧接地、信号孔留空。")]
    high_pulse=1040+20*travel
    steps=[step("打印与清理","导出件单位为毫米。底座和滑块以大平面贴床打印；清理导轨倒扣下方支撑及水平轴孔。用 M4 光杆试通两处枢轴。","base","slider"),
           step("从开口装滑块",f"从底座 +X 开口水平推入滑块，让下缘收进两侧导轨。断电手推预计行程 {travel:g} mm，遇阻先检查象脚和支撑残留。","slider","base"),
           step("安装控制板和固定底座",f"底面朝上将 M2 螺母放入六角槽，翻转时托住。板孔对支柱，垫绝缘垫后拧 M2×12；底面螺钉不得凸出。检查焊点不碰支柱并试插 USB。底座在托板上居中，转印两个 Ø4.6 mm 耳孔（中心距 {mounting_centers[1][0]-mounting_centers[0][0]:g} mm）后移开底座钻 Ø4.5 mm 通孔。垫片加 M4×30 自上而下锁住；用夹具把托板固定在工作台上，两处螺母悬空或用等厚垫条架空。","base","controller","pcb_fastener","mount_bolts","mount_board"),
           step("接线与电脑设置","推杆保持脱开。用未占用通道 CH1 中针接稳压 +6 V、板边针接地，信号孔留空；逻辑侧用 USB Mini-B 数据线供电。安装 Pololu Maestro 软件，打开 Control Center 并选中本板。Channel Settings 中 CH0 设 Servo、Period 20 ms、Speed 4，启动/错误选 Off，点 Apply Settings。CH0 保持未启用。接通外部电源，用万用表核实空载 CH0 中针对边针为正 6 V，再断开电源。插上推杆三线：板边 GND 接黑线，中排 + 接红线，板内侧 S 接白线。","controller","actuator","usb","psu"),
           step("实测两端并保存限值",f"推杆不连接滑块，固定机身使杆端能自由移动。重新给推杆上电，在 Status 页勾 CH0 的 Enabled，在 Target 输入微秒值。从中间位置小步调低，确认缩回。用两根同径光杆插入两端孔，量两销外侧跨距后减去一根销的实测直径。微调取得孔距 104 mm 的起点 A 和 {104+travel:g} mm 的终点 B，记录两个实测脉宽和孔距。名义 1040 与 {high_pulse:g} µs 仅作寻找参考；若二端不能在厂家 1000–2000 µs 内自由到达，停止装配。把 Channel Settings 的 CH0 Min/Max 设为实测 A/B 并 Apply Settings；回到 A，静止后切断 6 V。","actuator","base","slider","controller","psu","usb"),
           step("锁住两个铰点","推杆在 A，将滑块手推至销孔对正。测量耳宽，配对称调隙垫，后销 M4×40、前销 M4×35 均从 −Y 装入。各外侧加薄平垫，另一侧旋自锁螺母，螺纹穿出尼龙圈并至少露出一扣；光杆覆盖购件耳孔。检查销轴可转、两耳无夹紧变形，拔插 USB、扳手操作及线束全行程均有空间。","rear_pin","front_pin","lock_nut","shim","actuator","slider"),
           step("在电脑上生成一次往返","接回 6 V，滑块处于 A。先用 Target 分别移到 B 和 A，用秒表测去程、回程实际运动时间，每段到位后停歇至少该段运动时间的四倍。Sequence 页点 New Sequence，在 Status 中按 A、B、A 依次设置 CH0 并逐次 Save Frame。用 Frame properties 将每帧时长（毫秒）设为至少五倍较慢单程实测时间。取消 Play in a loop，回到 A，点 Play Sequence 只跑一次。用卡尺核对实际位移，记录两端、往返时间及卡滞情况。软件 Position 显示输出脉宽，滑块位置以实测为准；出现卡滞或持续带载顶推立即切掉 6 V。","base","slider","actuator","controller")]
    # Full continuous swept envelopes for each prismatic carriage section.
    # Bounding the ear sections fills their transverse bores (conservative);
    # moving rod/body overlap requires its intended housing tunnel.
    swept=box(front-12,-17,4,24+travel,34,3).fuse(box(front-12,-13,7,24+travel,26,3),
            box(front-5,-11,10,10+travel,4,z-5),box(front-5,7,10,10+travel,4,z-5))
    sweep_overlap=swept.intersect(base.fuse(housing,pcb)).Volume()
    # All guide profiles are constant in X. Bare carriage insertion is tested
    # over the additional distance from the open end to the working position.
    insertion_length=rail_end-front+15
    insertion=box(front-12,-17,4,24+insertion_length,34,3).fuse(
        box(front-12,-13,7,24+insertion_length,26,3))
    insertion_overlap=insertion.intersect(base).Volume()
    samples=[0,travel/4,travel/2,3*travel/4,travel]
    rod_overlap=max(rod.translate((d,0,0)).intersect(housing).Volume() for d in samples)
    board_fit=all(not pcb.isInside((x,y,10.7)) and not base.isInside((x,y,7)) for x,y in centers)
    # Approach straight from outside the double ears. A 12 mm OD socket envelope
    # starts just outside the washer seating face. The engaged fastener is omitted.
    fixed=base.fuse(housing,pcb)
    tool_overlap=0
    for x,outer in ((rear,14.2),(front,11),(front+travel,11)):
        fixture = fixed.fuse(carriage.translate((x-front,0,0))) if x != rear else fixed
        for side in (-1,1):
            tool = cylinder((x,side*(outer+0.2),z),(0,side,0),6,30)
            tool_overlap = max(tool_overlap,tool.intersect(fixture).Volume())
    mount_access=max(cylinder((x,y,4.01),(0,0,1),6,30).intersect(base.fuse(swept)).Volume()
                     for x,y in mounting_centers)
    checks=[check("滑块整段扫掠相交体积",sweep_overlap<1e-4,round(sweep_overlap,6),"mm³","沿 X 连续扫掠滑块台阶及耳座的保守包络，对固定底座、推杆机身包络和PCB求交。"),
            check("从端部装入的轨道间隙",insertion_overlap<1e-4,round(insertion_overlap,6),"mm³","沿从 +X 开口装入的整个路径，滑块两层轨道截面的扫掠体与底座求交。"),
            check("杆与壳体包络",rod_overlap<1e-4,round(rod_overlap,6),"mm³","起点、1/4、1/2、3/4、终点五个位置，检查简化伸缩杆与带内孔的机身。"),
            check("可用行程与端部余量",50-travel-2>=2,round(50-travel-2,3),"mm","起点距机械缩回端 2 mm，此数为终点到全伸出位置的剩余距离。"),
            check("控制板安装轴线",board_fit,2,"孔","厂商 DXF 的 Ø0.086 英寸十字中心为 (0.100,0.100) 和 (0.675,0.750) 英寸；检查PCB和基座均贯通。"),
            check("轴销紧固工具入口",tool_overlap<1e-4,round(tool_overlap,6),"mm³","后销与前销两端位各测两侧，用 Ø12 × 30 mm 直线套筒包络检查与打印实体、机身和板外形的相交。线束与板上接头需现场复查。"),
            check("底座锁紧工具入口",mount_access<1e-4,round(mount_access,6),"mm³","两耳的 Ø4.6 mm 通孔从上方装螺栓；Ø12 × 30 mm 套筒包络对底座与滑块全程扫掠求交。"),
            pending("到料配合与实测","外壳、杆端及板上器件采用代理几何。实测销孔方向、端耳宽度、动态线束、手工具空间、载荷和打印滑动阻力。")]
    if any(c["status"]=="fail" for c in checks):
        raise ValueError("运动或安装干涉：" + "，".join(c["name"] for c in checks if c["status"]=="fail"))
    notes=["PCB 外形和两孔来自 #1350 的 drill guide；USB 外壳、焊点、排针、紧固件螺纹和线束均未建模。",
           "1040 µs 及终点通过 1000–2000 µs 对应名义 0–50 mm 的线性换算获得；使用者需以无负载实测端点标定。",
           "Actuonix 数据表列出随件安装支架和 #8-32 英制紧固件。本打印耳座选用公制 M4 销及配套自锁螺母，按本清单成套备料。",
           "每侧打印间隙是给定设计值，实际材料收缩和打印方向须用试装确认。备卡尺、万用表、钻及 Ø4.5 mm 钻头、工作台夹具、绝缘垫条、配合的螺钉起子和两把 7 mm 扳手或外径不超过 12 mm 的套筒。",
           "电脑用 Control Center 的 Status、Channel Settings 和 Sequence 页面。Speed 4 对应目标脉宽最多变化 100 µs/s。20% 工作循环按实际通电驱动时间计，在端点静止且无持续驱动时才能计入停歇。装配阶段的往返、录帧调位与播放共用这个限制。"]
    return parts,bom,steps,checks,[ACTUATOR,ACTUATOR_PDF+"#page=3",MAESTRO,BOARD_DXF,BOARD_DIMENSIONS,
                                 MAESTRO_MANUAL,"https://www.pololu.com/docs/0J40/4.c","https://www.pololu.com/docs/0J40/7.b"],notes
