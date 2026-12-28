"""Conditional direct-drive screening, using this build's motion, STEP and slicer receipts."""
from hashlib import sha256
from decimal import Decimal
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .m1_rules import digest
from .m1_store import _check
from .m6_types import file_hash, ident, label, num, obj, seq


SCOPE = ("按固定单轴、1∶1 直驱、总装 −Z 向下和正弦往返估算。"
         "将各件净质量按同版 STEP 实体均匀分布。试切估算排除支撑，填充和壁厚会改变实际重心。"
         "未计紧固件、外载、摩擦、冲击和传动损耗。非直驱需另算。")
_UNAVAILABLE = (ValueError, TypeError, KeyError, IndexError, OSError, ArithmeticError,
                RuntimeError, MemoryError, ImportError, AttributeError)

_MASS = re.compile(r"(?<![a-zA-Z0-9_.+\-−])([0-9]+(?:\.[0-9]+)?)\s*(kg|mg|g|千克|公斤|毫克|克)(?![a-zA-Z0-9/])",
                   re.IGNORECASE)
_GRAMS = {"kg":1000, "千克":1000, "公斤":1000, "mg":Decimal(".001"), "毫克":Decimal(".001")}


def inherited_requirement(key, grams, origin_revision):
    """A host-authored rebuild input, without copying any original private text."""
    return (f"复建依据，沿用原项目 r{origin_revision:03d} 的设计要求，"
            f"{key} 单件指定载荷 {Decimal(str(grams)):f} g，实物另行称量。")


def _user_mass(report, row, grams, used):
    """Bind the number in an exact excerpt to its original position, including unit.

    Matching in the full requirement prevents quoting the tail of '115 g' as
    '15 g'. One occurrence can never be allocated to several moving bodies.
    """
    revision = num(row.get("revision"), "原需求版本", 1, report["revision"], integer=True)
    quote = label(row.get("quote"), 240)
    matches = []
    for i, req in enumerate(report.get("requirements", [])):
        if req["revision"] != revision:
            continue
        text = req["text"]
        start = text.find(quote)
        if start < 0:
            continue
        if text.find(quote, start+1) >= 0:
            raise ValueError("质量引文重复，请截取包含对应零件的唯一原文")
        for found in _MASS.finditer(text):
            if start <= found.start() and found.end() <= start+len(quote):
                matches.append((i, found, text))
    if len(matches) != 1:
        raise ValueError("用户指定质量须逐字引用对应版本中含单件数值和质量单位的唯一片段")
    i, found, text = matches[0]
    value = Decimal(found[1])*_GRAMS.get(found[2].lower(), 1)
    if value != Decimal(str(grams)):
        raise ValueError("运动件的单件克数与所引用户原文不一致")
    token = (i, found.start())
    if token in used:
        raise ValueError("同一条用户质量不能重复分给多个运动件，请勿把总载荷重复计入")
    used.add(token)
    term = dict(mass_g=grams, basis="用户指定载荷", mass_source="user", requirement_revision=revision,
                requirement_index=i, requirement_sha256=digest(text), mass_offset=found.start())
    if row["basis"] == "inherited":
        origin_revision = num(row.get("origin_revision"), "复建来源版本", 1, 10**9, integer=True)
        origin = report.get("rebuild_origin") or {}
        # On later rechecks the historical first-revision requirement is
        # already part of the manifest-verified project history.
        if (revision != 1 or text != quote or text != inherited_requirement(row["part"], grams, origin_revision)
                or report["revision"] == 1 and (origin.get("revision") != origin_revision
                    or origin.get("moving_masses", {}).get(row["part"]) != grams)):
            raise ValueError("无法核对原版运动载荷，请从已验证交付复建或重新指定单件质量")
        term.update(basis="原项目指定载荷", mass_source="inherited", origin_revision=origin_revision)
    return term


def _declared_masses(report):
    design = report.get("design") or {}
    spec = design.get("systems") or {}
    if "moving_masses" not in spec:
        return {}
    joints = (design.get("motion") or {}).get("joints", [])
    outputs = (report.get("systems", {}).get("firmware") or {}).get("outputs", [])
    driven = [c.get("joint") for c in outputs if c.get("kind") == "servo"]
    parts = [key for j, joint in enumerate(joints) if driven.count(j) == 1 for key in joint["parts"]]
    entries, used = {}, set()
    for row in seq(spec["moving_masses"], 64, "运动件单件净质量", 1):
        obj(row, "part mass_g basis revision quote note origin_revision", "运动件单件净质量")
        key = ident(row.get("part"))
        if key in entries or parts.count(key) != 1:
            raise ValueError(f"{key} 质量重复或未唯一绑定至受控运动零件")
        grams = num(row.get("mass_g"), "单件净质量（克）", .001, 1e6)
        if row.get("basis") in ("user","inherited"):
            obj(row, "part mass_g basis revision quote" + (" origin_revision" if row["basis"]=="inherited" else ""),
                "用户指定载荷")
            entries[key] = _user_mass(report, row, grams, used)
        elif row.get("basis") == "assumption":
            obj(row, "part mass_g basis note", "设计假设质量")
            note = label(row.get("note"))
            entries[key] = dict(mass_g=grams, basis="设计假设", mass_source="assumption",
                                assumption_sha256=digest(note))
        else:
            raise ValueError("运动件质量来源仅支持 user 或 assumption，实测须另走称量记录")
    return entries


def worker(task):
    """Read the placed assembly once in the existing resource-limited CAD process."""
    import cadquery as cq
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from .m1_geometry import _component
    parts = {}
    for obj, name, pose, _ in cq.Assembly.load(str(Path.cwd()/"assembly.step")):
        key = ident(name.split("/")[-1])
        if key not in task["parts"]:
            continue
        if key in parts:
            raise ValueError("总装零件 ID 重复")
        shape = _component([obj.moved(pose)], cq)
        gp = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape.wrapped, gp)
        matrix = gp.MatrixOfInertia()
        # Unit-density volume integrals about the part centroid in world axes.
        parts[key] = dict(center=gp.CentreOfMass().Coord(), volume=gp.Mass(),
                          inertia=[[matrix.Value(i+1,j+1) for j in range(3)] for i in range(3)])
    return parts


def _mass(stage, key, row, volume):
    from . import printability
    if not row or row.get("slice_status") != "pass":
        raise ValueError("缺少对应的净质量或有效试切")
    folder = stage/"print"/ident(key)
    source, oriented, receipt = stage/(key+".stl"), folder/"print.stl", folder/"print-preflight.json"
    for path in (folder.parent,folder):
        _check(path,directory=True)
    for path in (source,oriented,receipt):
        _check(path)
    if (row["part"] != key or row["source_sha256"] != file_hash(source)
            or row["stl_sha256"] != file_hash(oriented) or row["report_sha256"] != file_hash(receipt)
            or not math.isclose(row["step_volume_mm3"],volume,rel_tol=1e-6)):
        raise ValueError("网格与试切依据不一致")
    data = json.loads(receipt.read_bytes())
    stats = data["slicing"]
    if (data["stl_sha256"] != row["stl_sha256"] or not data["manifold"]
            or data["settings"] != printability._profile(row["material"])
            or stats["support_layers"] != row["support_layers"] or stats["object_layers"] < 1
            or stats["estimates"] != row["estimates"]):
        raise ValueError("试切回执或配置不一致")
    hashes = dict(stl_sha256=row["stl_sha256"], report_sha256=row["report_sha256"])
    if ("extrusion_accounting" in stats or stats["support_layers"] or
            "extrusion_mass" in stats or "extrusion_mass" in row):
        split = printability.extrusion_mass(stats,data["settings"])
        if (stats.get("extrusion_accounting")!=1 or not split or row.get("extrusion_mass")!=split
                or data.get("engine")!="PrusaSlicer" or data.get("version")!=printability.VERSION):
            raise ValueError("试切无法核对本体和支撑的各自用料")
        return dict(mass_g=num(split["object_g"],"本体估重",1e-8,1e6),support_g=split["support_g"],
                    basis="试切本体挤出量估算",**hashes)
    # Historical receipts predate extrusion accounting. Never use their gross
    # mass when supports or another non-object path may be present.
    if not set(stats.get("extrusion_roles",[])) <= printability.OBJECT_ROLES:
        raise ValueError("旧试切回执有额外挤出路径")
    return dict(mass_g=num(stats["estimates"]["filament_g"],"耗材克数",1e-8,1e6),
                basis="无支撑试切用料，按总装 STEP 均质实体近似",**hashes)


def _peak_arm(axis, radial, span):
    """Max |axis · (R(theta) radial × -Z)| in mm, including interior extrema."""
    ax,ay,az = axis
    x,y,z = radial
    a = ay*x-ax*y
    b = ay*(ay*z-az*y)-ax*(az*x-ax*z)
    lo,hi = sorted(math.radians(v) for v in span)
    angle = math.atan2(b,a)
    if angle+math.ceil((lo-angle)/math.pi)*math.pi <= hi:
        return math.hypot(a,b)
    return max(abs(a*math.cos(t)+b*math.sin(t)) for t in (lo,hi))


def _contribution(key, mass, props, joint, accel, volume):
    grams = num(mass["mass_g"],"零件净质量",1e-8,1e6)
    if not math.isclose(props["volume"],volume,rel_tol=1e-6) or volume <= 0:
        raise ValueError("STEP 体积和本版测量不符")
    axis = joint["axis"]
    delta = [x-y for x,y in zip(props["center"],joint["origin"],strict=True)]
    axial = sum(x*y for x,y in zip(axis,delta,strict=True))
    radius = math.dist(delta,[axial*x for x in axis])
    central = sum(a*b*props["inertia"][i][j] for i,a in enumerate(axis)
                  for j,b in enumerate(axis))/volume
    if not math.isfinite(central) or central <= 0 or not math.isfinite(radius):
        raise ValueError("转动惯量未能核实")
    inertia = grams*1e-9*(central+radius**2)
    gravity = grams*.00980665*_peak_arm(axis,delta,joint["range"])
    return dict(part=key, center_mm=props["center"], radius_mm=radius,
                gravity_n_mm=gravity, inertia_kg_m2=inertia, inertia_n_mm=inertia*accel*1000,
                **mass)


def _target(joint, period_s, period_ms):
    """Frequency is set by the motion declaration, not by servo pulse widths."""
    if joint["kind"] != "rotate" or joint["law"] != "sine":
        raise ValueError("仅适用于正弦旋转关节")
    bounds = joint["range"]
    if not isinstance(bounds,(tuple,list)) or len(bounds)!=2:
        raise ValueError("行程端点不完整")
    lo,hi = (num(a,"角度",-1e5,1e5) for a in bounds)
    amplitude = num(abs(hi-lo)/2,"摆幅",1e-10,1e5)
    frequency = num(joint["cycles"],"周期数",1,12,integer=True)/num(period_s,"时长",.05,1e5)
    cycle = num(period_ms,"往返周期",200,3600000,integer=True)
    if not math.isclose(1000/frequency,cycle,rel_tol=1e-12,abs_tol=1e-7):
        raise ValueError("驱动周期不符")
    omega = math.tau*frequency
    if "time_law" in joint:
        if joint["time_law"]!="rest_ends":
            raise ValueError("未知运动时序")
        # In the first and last quarter of the entire run, normalized time
        # follows h(y)=6y³−8y⁴+3y⁵. max h'=h'(.6)=1.512, |h''|<4.
        # Bound both chain-rule terms. These are not measured peak values.
        ramp_s=.25/frequency
        return (2*amplitude, amplitude*omega*1.512,
                math.radians(amplitude)*((omega*1.512)**2+omega*4/ramp_s))
    return 2*amplitude, amplitude*omega, math.radians(amplitude)*omega**2


def _boundary(joint,period_ms,once):
    """Ideal command at the ends of an integer-cycle trajectory, in joint coordinates."""
    phase=num(joint["phase"],"关节相位",-1,1)
    a,b=joint["range"]
    smooth=joint.get("time_law")=="rest_ends"
    angle=(a+b)/2 if phase%1 in (.25,.75) else a+(b-a)*(1-math.cos(math.tau*phase))/2
    # Exact half-cycles are extrema. Avoid a spurious boundary at sin(pi).
    speed=(0. if smooth or phase%.5==0 else
           (b-a)*math.pi*1000/period_ms*math.sin(math.tau*phase))
    return dict(status="pending",time_law="rest_ends" if smooth else "uniform",
                start_deg=angle,edge_speed_deg_s=speed,from_rest_jump=speed!=0,
                to_hold_jump=(speed!=0 if once else None))


def _support_load(joint,terms,start_deg):
    """Sum the included bodies as vectors before resolving the static wrench."""
    if not terms:
        return None
    axis=joint["axis"]
    origin=joint["origin"]
    grams=math.fsum(t["mass_g"] for t in terms)
    def dot(a,b):
        return math.fsum(x*y for x,y in zip(a,b,strict=True))
    def cross(a,b):
        return [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]]
    def transverse(v):
        axial=dot(v,axis)
        return math.hypot(*(x-axial*u for x,u in zip(v,axis,strict=True)))
    # Placed STEP is angle zero, not necessarily the first commanded pose.
    arm=[math.fsum((t["center_mm"][i]-origin[i])*t["mass_g"] for t in terms)/grams for i in range(3)]
    angle=math.radians(start_deg)
    c,s=math.cos(angle),math.sin(angle)
    along=dot(arm,axis)
    start=[x*c+y*s+u*along*(1-c) for x,y,u in zip(arm,cross(axis,arm),axis,strict=True)]
    weight=[0.,0.,-grams*.00980665]
    moment=cross(start,weight)
    return dict(status="pending",included_mass_g=grams,origin_mm=list(origin),axis=list(axis),
                start_center_mm=[x+y for x,y in zip(start,origin,strict=True)],
                axial_n=abs(dot(weight,axis)),transverse_n=transverse(weight),
                gravity_torque_n_mm=dot(moment,axis),bending_n_mm=transverse(moment))


def screen(design, part):
    """Short sourcing target before STEP is available. Never infer a product rating."""
    try:
        ident(part)
        spec, motion = design["systems"],design["motion"]
        channels, joints = spec["control"]["outputs"],motion["joints"]
        if not isinstance(channels,list) or not isinstance(joints,list):
            return ""
        servos = [c for c in channels if c["kind"]=="servo"]
        output, = [c for c in servos if c["part"]==part]
        if "joint" in output:
            index = output["joint"]
            if (type(index) is not int or index<0
                    or sum(c.get("joint")==index for c in channels)!=1):
                return ""
        elif len(servos)==len(joints)==1 and not any("joint" in c for c in channels):
            index = 0
        else:
            return ""
        span,speed,_ = _target(joints[index],motion["period_s"],output["period_ms"])
        ratings = [c for c in spec.get("components",[]) if c["part"]==part]
        if len(ratings)>1:
            return ""
        voltage = ratings[0].get("v") if ratings else None
        supply = "" if voltage is None else f"{num(voltage,'设计电压',1e-6,24):g} V 下"
        basis="按缓起停保守速度上界筛查，" if joints[index].get("time_law")=="rest_ends" else ""
        return (f"按 1∶1 直驱估算，摆动行程 {span:g}°，{basis}{supply}带载每 60° 需约 {60/speed:.4g} 秒或更快，"
                "另核可用扭矩")
    except _UNAVAILABLE:
        return ""


def direct_travel(design, part, checks, readback):
    """Required end-to-end travel at a directly fitted output, never a pulse calibration.

    Use the same build's design, check receipts and placed STEP cylinders. A
    downstream joint, timing alone or a parallel shaft does not establish 1:1.
    """
    from .m2_mates import EPS_MM, _align
    try:
        motion = design["motion"]
        channels = design["systems"]["control"]["outputs"]
        channel, = [c for c in channels if c["kind"]=="servo" and c["part"]==part]
        index = channel["joint"]
        if (type(index) is not int or index<0 or sum(c.get("joint")==index for c in channels)!=1):
            return None
        joint = motion["joints"][index]
        span,_,_ = _target(joint,motion["period_s"],channel["period_ms"])
        moving = set(joint["parts"])
        if (part in moving or any(part in j["parts"] or moving.intersection(j["parts"])
                                  for i,j in enumerate(motion["joints"]) if i!=index)):
            return None
        (i,mate), = [(i,m) for i,m in enumerate(design["mates"]) if m["kind"]=="shaft_fit"
                     and m["a"]==part and m["b"] in moving]
        peer = mate["b"]
        slot, = [s for s in design["layout"]["slots"] if s["part"]==peer]
        if mate["count"]!=1 or slot.get("mount")!=part or slot.get("included_with")!=part:
            return None
        # The supported rigid assembly has no separate transmission stage.
        # Do not interpret an unvalidated ratio, including its direction.
        if any(k in entry for entry in (channel,joint,mate,slot)
               for k in ("transmission","gear_ratio","drive_ratio","ratio")):
            return None
        for key in ("motion/travel",f"mate/{i}/shaft_fit/{part}/{peer}"):
            row, = [c for c in checks if c["id"]==key]
            if row["status"]!="pass" or not {part,peer}.issubset(row["parts"]):
                return None
        # Recheck both mating surfaces. A passed coaxial fit does not in
        # itself establish that this is the motion axis.
        body, hub = (readback["parts"][p] for p in (part,peer))
        if not _align(body,hub,mate)[0]:
            return None
        k = "xyz".index(mate["axis"])
        axis,origin = joint["axis"],joint["origin"]
        if (len(axis)!=3 or len(origin)!=3 or not math.isclose(abs(axis[k]),1.,rel_tol=1e-8)
                or not all(abs(axis[j])<=1e-8 for j in range(3) if j!=k)):
            return None
        shaft, = [c for c in body.get("cylinders",[])+body.get("cylindrical_bands",[])
                  if c["axis"]==mate["axis"] and not c["internal"]
                  and abs(c["diameter"]-mate["diameter_a"])<=EPS_MM]
        if math.hypot(*(shaft["center"][j]-origin[j] for j in range(3) if j!=k))<=EPS_MM:
            return span
    except _UNAVAILABLE:
        pass
    return None


def _joint(channel, motion):
    index = channel["joint"]
    if type(index) is not int or index < 0:
        raise ValueError("缺少关节关联")
    joint = motion["joints"][index]
    link = channel["joint_evidence"]
    timing=(joint,link,channel)
    if any("time_law" in row for row in timing) and not all(row.get("time_law")=="rest_ends" for row in timing):
        raise ValueError("关节与控制器启停时序不一致")
    if (joint["kind"] != "rotate" or joint["law"] != "sine"
            or not math.isclose(math.hypot(*joint["axis"]),1.,abs_tol=1e-8)
            or len(joint["axis"]) != 3 or len(joint["origin"]) != 3
            or link["parts"] != joint["parts"] or link["timing"] != "pass"
            or link.get("range_deg",joint["range"]) != joint["range"]
            or link["motion_period_s"] != motion["period_s"] or link["cycles"] != joint["cycles"]
            or any(link[k] != joint[k] for k in ("kind","law","phase"))
            or channel["sine_phase"] != joint["phase"] or not joint["parts"]):
        raise ValueError("关节、信号或轴线未核实")
    _,speed,accel = _target(joint,motion["period_s"],channel["drive"][1])
    return joint,speed,accel


def _partial_torque(terms):
    """Use the same summation for the issued estimate and its exact replay."""
    if not terms:
        return None
    peaks=[]
    for term in terms:
        gravity,inertia=term["gravity_n_mm"],term["inertia_n_mm"]
        if any(type(v) not in (int,float) or not math.isfinite(v) or v<0 for v in (gravity,inertia)):
            raise ValueError("舵机初筛分项扭矩无效")
        peaks.append(gravity+inertia)
    try:
        total=math.fsum(peaks)
    except OverflowError:
        raise ValueError("舵机初筛分项扭矩超出可计算范围") from None
    if not math.isfinite(total):
        raise ValueError("舵机初筛分项扭矩超出可计算范围")
    return total


def assess(stage, report, *, weighed=None):
    """No missing mass, unbound channel or failed measurement is a zero load."""
    systems = report.get("systems") or {}
    firmware = systems.get("firmware") or {}
    outputs = [c for c in firmware.get("outputs",[]) if c.get("kind")=="servo"]
    declared = _declared_masses(report)
    result = dict(status="pending",scope=SCOPE,channels=[],mass_accounting=1,load_profile=2)
    if declared:
        result["declared_masses"] = declared
        result["scope"] = SCOPE.replace("未计紧固件、外载、摩擦、冲击和传动损耗。",
            "仅计下列单件质量。未列外载、摩擦、冲击和传动损耗另核。用户指定载荷和设计假设均非实测。")
    if not outputs:
        return result
    stage = Path(stage)
    receipt = report.get("motion") or {}
    motion = report["design"].get("motion") or {}
    prints = systems.get("prints") or {}
    if weighed is None:
        from .m1_weighing import retained
        weighed = retained(report)
    measures = report.get("measurements",{}).get("parts",{})
    step = stage/"assembly.step"
    raw = None
    try:
        _check(step)
        if (step.stat().st_size <= 96*1024*1024 and systems["revision"] == report["revision"]
                and systems["project"] == report["project"] and receipt["spec"] == motion
                and systems["spec_sha256"] == digest(report["design"]["systems"])
                and firmware["motion_spec_sha256"] == digest(motion)
                and firmware["motion_assembly_sha256"] == receipt["source_sha256"]):
            data = step.read_bytes()
            if sha256(data).hexdigest() == receipt["source_sha256"]:
                raw = data
                result.update(assembly_sha256=receipt["source_sha256"],revision=report["revision"])
    except _UNAVAILABLE:
        pass
    inputs = []
    for output in outputs:
        index = output.get("joint")
        item = dict(pin=output.get("pin"),part=output.get("part"),joint=index,parts=[],
                    peak_speed_deg_s=None,seconds_per_60deg=None,peak_accel_rad_s2=None,
                    partial_torque_n_mm=None,included=[],missing=[],scope=result["scope"],status="pending",
                    boundary=None,support_load=None)
        result["channels"].append(item)
        if raw is None:
            item["scope"] = "缺少可核验的同版 STEP、运动或控制记录，待复核。"
            continue
        try:
            joint,speed,accel = _joint(output,motion)
            if sum(c.get("joint")==index for c in outputs) != 1:
                raise ValueError("多个驱动器共用关节")
            gate=firmware.get("enable") or {}
            once=(gate.get("mode")=="once_low" and type(gate.get("cycles")) is int
                  and gate["cycles"]==joint["cycles"])
            if "time_law" in joint and not once:
                raise ValueError("缓起停缺少同次数的单次触发")
            boundary=_boundary(joint,output["drive"][1],once)
        except _UNAVAILABLE:
            item["scope"] = "仅支持一台舵机对应一个已核实周期的正弦旋转关节，需另核传动。"
            continue
        item.update(parts=joint["parts"],boundary=boundary,peak_speed_deg_s=speed,seconds_per_60deg=60/speed,
                    peak_accel_rad_s2=accel)
        for key in joint["parts"]:
            row = prints.get(key,{})
            # One body supplies one inertia term. A release-bound weighing
            # supersedes the design inputs. An assumption never hides a slice.
            claim = declared.get(key)
            mass = weighed.get(key)
            if not mass and claim and claim["mass_source"] in ("user","inherited"):
                mass = claim
            if not mass:
                try:
                    mass = _mass(stage,key,row,measures[key]["volume"])
                except _UNAVAILABLE:
                    if not claim:
                        reason = ("试切用料含支撑，需称量去支撑后的零件" if row.get("support_layers")
                                  else "缺少可核验的净质量或同版试切记录")
                        item["missing"].append(dict(part=key,reason=reason))
                        continue
                    mass = claim
            inputs.append((item,joint,key,mass))
    if inputs:
        from .m1_geometry import _run_worker
        try:
            with TemporaryDirectory(prefix="zhizao-load-") as tmp:
                root = Path(tmp)
                (root/"assembly.step").write_bytes(raw)
                props = _run_worker(root,dict(action="drive_load",parts=sorted({i[2] for i in inputs})))
        except _UNAVAILABLE:
            props = {}
        for item,joint,key,mass in inputs:
            try:
                term = _contribution(key,mass,props[key],joint,item["peak_accel_rad_s2"],measures[key]["volume"])
            except _UNAVAILABLE:
                item["missing"].append(dict(part=key,reason="总装 STEP 质量分布未能复核"))
                continue
            item["included"].append(term)
        for item in result["channels"]:
            item["partial_torque_n_mm"]=_partial_torque(item["included"])
            if item["included"]:
                item["support_load"]=_support_load(motion["joints"][item["joint"]],item["included"],
                                                   item["boundary"]["start_deg"])
    return result


def verify(stage, report):
    """Rebind estimates to the printed part and its own receipt when releasing a kit."""
    systems = report.get("systems") or {}
    load = systems.get("drive_load") or {}
    if (report.get("design",{}).get("systems") or {}).get("moving_masses") or "declared_masses" in load:
        if ("load_profile" not in load or "mass_accounting" not in load
                or load.get("declared_masses") != _declared_masses(report)):
            raise ValueError("运动件的质量来源与本版需求或初筛记录不一致")
    current="load_profile" in load
    joints=(report.get("design",{}).get("motion") or {}).get("joints",[])
    servos=[ch for ch in (systems.get("firmware") or {}).get("outputs",[]) if ch.get("kind")=="servo"]
    timed=bool(servos) and (any("time_law" in j for j in joints)
                           or any("time_law" in ch or "time_law" in (ch.get("joint_evidence") or {})
                                  for ch in servos))
    if timed and not load:
        raise ValueError("试制包缺少本版缓起停舵机的启停和受力复核")
    if (current and (type(load["load_profile"]) is not int or load["load_profile"]!=2 or "mass_accounting" not in load)
            or not current and (timed or any("boundary" in ch or "support_load" in ch for ch in load.get("channels",[])))):
        raise ValueError("舵机启停与受力记录版本不完整")
    if "mass_accounting" not in load:
        return  # Frozen earlier releases used only their gross, support-free estimates.
    if (type(load["mass_accounting"]) is not int or load["mass_accounting"]!=1
            or load.get("status")!="pending" or not load.get("channels")):
        raise ValueError("舵机初筛记录不完整")
    for item in load["channels"]:
        parts = [row["part"] for group in ("included","missing") for row in item[group]]
        if (item["status"]!="pending" or sorted(parts)!=sorted(item["parts"]) or len(parts)!=len(set(parts))):
            raise ValueError("舵机初筛存在重复、遗漏或未经实测的结论")
        if _partial_torque(item["included"])!=item["partial_torque_n_mm"]:
            raise ValueError("舵机初筛分项扭矩与合计不符")
    # A matching sum alone cannot defend against a changed contribution and
    # total, or a stale revision. Replay the original mass and STEP inputs.
    if current or any(row["included"] for row in load["channels"]):
        replay=assess(stage,report)
        if not current:
            # Replay the original fields verbatim for previously issued kits.
            replay.pop("load_profile",None)
            for ch in replay["channels"]:
                ch.pop("boundary",None)
                ch.pop("support_load",None)
        if digest(replay)!=digest(load):
            raise ValueError("舵机初筛与本版总装、运动、称量或试切净质量不符")


def _load_notes(item):
    edge=item["boundary"]
    if edge["time_law"]=="rest_ends":
        yield "整段开头和结尾各用四分之一周期缓起停，理论首末角速度为零。仍须核实实际启动姿态、指令量化和跟随误差。"
    elif edge["from_rest_jump"]:
        stop="，进入起点保持时又要突然停下" if edge["to_hold_jump"] else ""
        yield (f"从静止开始时，指令角速度会直接跳至 {edge['edge_speed_deg_s']:.4g}°/s{stop}。"
               "以下惯性扭矩只覆盖匀速计时的正弦段，不含启停冲击。先复查缓起停时序和驱动余量。")
    else:
        yield "正弦段从行程端点开始，理论首末角速度为零。仍须核实实际启动姿态和跟随误差。"
    support=item.get("support_load")
    if not support:
        yield "没有可核验的运动件质量，输出轴受力待复核。"
        return
    pt="、".join(f"{v:.5g}" for v in support["origin_mm"])
    yield (f"起点 {edge['start_deg']:.4g}° 时，已计零件合计约 {support['included_mass_g']:.4g} g。"
           f"重力沿轴向约 {support['axial_n']:.4g} N，横向约 {support['transverse_n']:.4g} N。")
    yield (f"相对关节原点（{pt}）mm，起点重力绕轴扭矩约 {support['gravity_torque_n_mm']:.4g} N·mm"
           f"（符号按关节轴正向），弯矩约 {support['bending_n_mm']:.4g} N·mm。"
           "弯矩不可加到驱动扭矩中。按实际支承位置复核轴承、舵盘和紧固件允许载荷。")
    if edge["to_hold_jump"] is not None:
        yield "停发脉冲不保证保持。带载前先支承活动件，复核失去保持力时的下落、夹碰及越界风险。"


def brief(item):
    """A pending check for the workbench, separate from the detailed manual."""
    if not item.get("seconds_per_60deg"):
        return item["scope"]
    edge=item.get("boundary") or {}
    smooth=edge.get("time_law")=="rest_ends"
    label="缓起停峰速保守上界" if smooth else "直驱试算峰速"
    info=f"{label} {item['peak_speed_deg_s']:.4g}°/s，约 {item['seconds_per_60deg']:.4g} 秒/60°。"
    if (torque:=item["partial_torque_n_mm"]) is not None:
        label="已计分项上界之和" if smooth else "已计分项各自峰值之和"
        info+=f"{label}约 {torque:.4g} N·mm。"
    if edge.get("from_rest_jump"):
        info+="从静止启动时指令速度不连续，未计启停冲击。"
    for term in item.get("included",[]):
        if term.get("mass_source"):
            info+=f"{term['part']} 按{term['basis']} {term['mass_g']:g} g 计入，待称量。"
    if item["missing"]:
        info+="未计 "+"、".join(m["part"] for m in item["missing"])+"，请逐件称量。"
    return info+"另核轴向和横向承载、弯矩、摩擦、紧固件及实际电压下的带载能力。"


def guide(summary):
    if not summary or not summary.get("channels"):
        return []
    out = ["","## 舵机负载初筛","",summary["scope"],""]
    for item in summary["channels"]:
        title = f"- {item['part']}（GPIO{item['pin']}）"
        speed = item["peak_speed_deg_s"]
        if speed is None:
            out.append(title+"　"+item["scope"])
            continue
        edge=item.get("boundary")
        smooth=edge and edge["time_law"]=="rest_ends"
        speed_label="指令峰速保守上界" if smooth else "目标峰速"
        accel_label=("角加速度保守上界" if smooth else
                     "正弦段内峰值角加速度" if edge and edge["from_rest_jump"] else "峰值角加速度")
        out.append(title+f"　{speed_label} {speed:.4g}°/s，折合 {item['seconds_per_60deg']:.4g} 秒/60°，"
                   f"{accel_label} {item['peak_accel_rad_s2']:.4g} rad/s²。")
        if edge:
            out.extend("  - "+line for line in _load_notes(item))
        for term in item["included"]:
            if term.get("mass_source") == "user":
                out.append(f"  - {term['part']} 按 r{term['requirement_revision']:03d} 用户指定载荷计算，实际质量与重心待核。")
            if term.get("mass_source") == "inherited":
                out.append(f"  - {term['part']} 沿用原项目 r{term['origin_revision']:03d} 指定载荷，实际质量与重心待核。")
            if term.get("mass_source") == "assumption":
                out.append(f"  - {term['part']} 的质量为设计假设，称量后复算。")
            if "support_g" in term:
                out.append(f"  - {term['part']} 按试切本体估重，另有支撑约 {term['support_g']:.4g} g，不计入负载。"
                           if term["support_g"] else f"  - {term['part']} 按无支撑试切本体估重。")
            if "measured_revision" in term:
                out.append(f"  - {term['part']} 取自 r{term['measured_revision']:03d} 操作者称量。"
                           "换件、改工艺或重新打印后请复称。")
            label="惯性扭矩保守上界" if smooth else "惯性扭矩峰值"
            out.append(f"  - {term['part']} 约 {term['mass_g']:.4g} g，重心距轴 {term['radius_mm']:.4g} mm，"
                       f"重力矩峰值 {term['gravity_n_mm']:.4g} N·mm，{label} {term['inertia_n_mm']:.4g} N·mm。")
        if (torque:=item["partial_torque_n_mm"]) is not None:
            if smooth:
                out.append(f"  - 已计零件的重力矩峰值与惯性扭矩上界相加约 {torque:.4g} N·mm，仅供初筛。")
            else:
                out.append(f"  - 已计分项的各自峰值相加约 {torque:.4g} N·mm，峰值可能不同时出现。")
        else:
            out.append("  - 缺少可计算的分项，扭矩待核。")
        for missing in item["missing"]:
            out.append(f"  - 未计 {missing['part']}，{missing['reason']}。")
    out.extend(["","以上仅供初筛。核对实际电压下的带载速度和可用扭矩，补齐缺项并实测。"
                "空载速度和堵转扭矩不能证明能按目标速度带载运行。",""])
    return out
