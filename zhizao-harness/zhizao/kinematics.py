"""Declared rigid motion and access paths checked on reloaded assembly solids."""
from __future__ import annotations

import json
from math import hypot, isfinite, cos, pi
from itertools import combinations
from hashlib import sha256
from fractions import Fraction
from graphlib import CycleError, TopologicalSorter

GUIDE = """要运动的装配在 build 的 motion 给 JSON 字符串，描述实际建模的运动件、轴线、安装和工具路径。按需选字段
{"period_s":2,"samples":13,"joints":[{"parts":["arm"],"kind":"rotate","axis":[0,1,0],"origin":[0,0,15],"range":[-15,15],"law":"sine","cycles":1,"phase":0}],"insertions":[{"part":"arm","from":[0,0,30],"against":["base"]}],"tools":[{"part":"bolt","at":[0,0,10],"axis":[0,0,1],"radius":4,"length":30,"against":["arm"]}],"assumptions":"驱动、负载、限位、固定、维护及待试验项"}。
世界坐标 mm，角度为相对设计姿态的度数，slide 为沿轴移动，sine 为往返，linear 为匀速单程，phase 是周期分数。各刚体只属一个关节。from 是预装位置相对最终位置的直线位移，against 列出已装或阻挡的零件；工具圆柱从 at 沿轴伸向手部。支持 5–49 个采样点，关节仅按声明同步运动，不能据此认定连杆闭合、动力足够或连续无干涉。"""


GUIDE+="\nsine 的 phase 范围为 [-1,1]，单位为周期。range=[a,b] 时，phase=0 从 a 出发，phase=0.5 从 b 出发。若装配零位是行程中点，取对称范围。phase=0.25 从中点先到 b，再经中点到 a，最后回中。phase=-0.25 从中点先到 a。按轴向和观察方向说明哪边先动。控制输出的 reverse 只改变舵机脉宽映射，动画方向由关节声明决定。"
GUIDE+="\n有限次数、同步的正弦往返可在全部关节显式指定 time_law=rest_ends，往返次数须相同。整段开头和结尾各四分之一周期平滑起停，中间各次连续运行。省略该字段沿用原时间规律。保留原动作时也须保留时间规律。"
GUIDE+="\n装入和工具路径的 against 是该步已就位的障碍件。系统还会按其余零件的实际遮挡推导先后顺序。避免互相要求对方先装的循环依赖，布线和空载校准须在封闭及带载前完成。"
GUIDE+="\n机外预装后整体移入时，先给附件相对主件的局部路径，再给主件和每个附件各自相同的 from 和外部 against。套筒工具可另填 inner_radius 描述贯通的圆柱内孔，外半径仍为 radius。必须写明实际工具或假设并核实，不能用空心参数消除真实阻挡。"
GUIDE+="\n预装附件的工具若仅要求组内零件已装，则在机外操作。须等整体装入才能操作时，against 必须包含相应的外部已装件。工具从工作位沿 axis 直线退出到总装外部，核查整段通道。"
GUIDE+="\n在每条 insertions 和 tools 里用 operation 写该步的具体试装动作、对象或孔位及先决条件（最多 240 字）。区分锁紧、检修和接头插拔，不得把工具包络检查当成实物已操作。from 尽量从已装件外开始。若仅给了内部末段，系统尝试从外部沿一根坐标轴送到起点。外部入口未核清时请调整路径、顺序或开口。"
GUIDE+='\n两个不同运动组需贴合随动时，在 motion.contacts 填 [{"driver":"主动件ID","follower":"从动件ID","max_gap_mm":0.05}]。须说明允许间隙依据。按 STEP 各采样姿态复查两实体最近距离与穿透，只证明这些采样点的整体贴近，不能证明传力、连续接触、齿形或回位。'


MAX_PATHS=16


def _num(x, limit=100000):
    if type(x) not in (int,float) or abs(x)>limit or not isfinite(x):
        raise ValueError("运动参数应为有限数值并在量程内")
    return x


def _vector(v, n=3, unit=False):
    if not isinstance(v,list) or len(v)!=n:
        raise ValueError(f"运动参数应包含 {n} 个数")
    a=[_num(x) for x in v]
    if unit:
        length=hypot(*a)
        if length<1e-9:
            raise ValueError("轴向量不能为零")
        return [x/length for x in a]
    return a


def _check(item, keys):
    if not isinstance(item,dict) or set(item)-set(keys.split()):
        raise ValueError("运动或路径字段无效，检查 joints、insertions、tools 的键名")


def normalize(raw, parts):
    if not raw:
        return {}
    _check(raw,"period_s samples joints insertions tools contacts assumptions")
    ids={p["id"] for p in parts}
    n,period=raw.get("samples",13),_num(raw.get("period_s",2))
    if type(n)!=int or not 5<=n<=49 or period<.05:
        raise ValueError("运动采样需 5–49 个点，周期至少 0.05 秒")
    spec={"samples":n,"period_s":period,"assumptions":raw.get("assumptions","")}
    if not isinstance(spec["assumptions"],str) or len(spec["assumptions"])>1600:
        raise ValueError("需简述运动假设")
    used=set()
    for key in ("joints","insertions","tools"):
        rows=raw.get(key,[])
        if not isinstance(rows,list) or len(rows)>MAX_PATHS:
            raise ValueError(f"运动检查 {key} 最多 {MAX_PATHS} 条，本次提交 {len(rows) if isinstance(rows,list) else '非列表'}")
        spec[key]=[]
        for item in rows:
            if key=="joints":
                _check(item,"parts kind axis origin range law cycles phase time_law")
                targets=item["parts"]
                if not isinstance(targets,list) or not targets or len(set(targets))!=len(targets) or set(targets)-ids or used.intersection(targets):
                    raise ValueError("关节需要存在且不重复的零件")
                used.update(targets)
                kind,law=item["kind"],item.get("law","sine")
                lo,hi=_vector(item["range"],2)
                cycles=item.get("cycles",1)
                if (kind not in ("rotate","slide") or law not in ("linear","sine") or lo==hi
                        or type(cycles)!=int or not 1<=cycles<=(n-1)//4):
                    raise ValueError("请检查关节类型、运动范围、规律及每周期采样数")
                phase=_num(item.get("phase",0),1)
                if law=="linear" and (cycles!=1 or phase!=0):
                    raise ValueError("匀速单程运动仅支持 cycles=1、phase=0")
                row=dict(parts=targets,kind=kind,law=law,cycles=cycles,phase=phase,
                         range=[lo,hi],origin=_vector(item["origin"] if kind=="rotate" else item.get("origin",[0]*3)),
                         axis=_vector(item["axis"],unit=True))
                if "time_law" in item:
                    if item["time_law"]!="rest_ends" or law!="sine":
                        raise ValueError("time_law 仅支持有限正弦往返的 rest_ends")
                    row["time_law"]="rest_ends"
            else:
                _check(item,"part against from operation" if key=="insertions" else "part against at axis radius length inner_radius operation")
                pid=item["part"]
                others=item.get("against",sorted(ids-{pid}))
                if (pid not in ids or not isinstance(others,list) or not others or len(set(others))!=len(others)
                        or set(others)-(ids-{pid})):
                    raise ValueError("装入和工具路径需要有效的目标与障碍零件")
                row={"part":pid,"against":others}
                if "operation" in item:
                    op=item["operation"]
                    if not isinstance(op,str) or not op.strip() or len(op)>240:
                        raise ValueError("试装动作 operation 应为 1 到 240 字的说明")
                    row["operation"]=" ".join(op.split())
                if key=="insertions":
                    row["from"]=_vector(item["from"])
                    if hypot(*row["from"])<1e-5:
                        raise ValueError("请给出非零的装入行程")
                else:
                    row.update(at=_vector(item["at"]),axis=_vector(item["axis"],unit=True),
                               radius=_num(item["radius"]),length=_num(item["length"]))
                    if min(row["radius"],row["length"])<=0:
                        raise ValueError("工具半径和长度必须为正")
                    if "inner_radius" in item:
                        inner=_num(item["inner_radius"])
                        if not 0<inner<row["radius"]:
                            raise ValueError("套筒内半径必须大于零并小于外半径")
                        row["inner_radius"]=inner
            spec[key].append(row)
    if not any(spec[k] for k in ("joints","insertions","tools")):
        raise ValueError("运动检查至少需要一个关节、装入路径或工具包络")
    if (any("time_law" in j for j in spec["joints"]) and
            len({(j.get("time_law"),j["cycles"]) for j in spec["joints"]})!=1):
        raise ValueError("平滑起停需要所有关节使用 rest_ends 并同步完成相同次数的往返")
    if "contacts" in raw:
        contacts=raw["contacts"]
        if not isinstance(contacts,list) or not 1<=len(contacts)<=MAX_PATHS:
            raise ValueError(f"随动接触应为 1 至 {MAX_PATHS} 对")
        spec["contacts"]=[]
        moving={p:i for i,j in enumerate(spec["joints"]) for p in j["parts"]}
        pairs=set()
        for item in contacts:
            _check(item,"driver follower max_gap_mm")
            a,b=item.get("driver"),item.get("follower")
            if (not isinstance(a,str) or not isinstance(b,str) or a not in moving or b not in moving
                    or moving[a]==moving[b] or frozenset((a,b)) in pairs):
                raise ValueError("请指定不同运动组的主动件与从动件，每对仅声明一次")
            limit=_num(item.get("max_gap_mm"))
            if limit<0:
                raise ValueError("随动件允许间隙不可小于零")
            pairs.add(frozenset((a,b)))
            spec["contacts"].append(dict(driver=a,follower=b,max_gap_mm=limit))
    return spec


def _ease(y):
    # The first two derivatives vanish at rest. At y=1 the value, slope
    # and curvature join the unmodified clock. Keep Fraction inputs exact.
    return y*y*y*(6+y*(3*y-8))


def _inverse_ease(y):
    # Strictly increasing on (0,1). A cube-root bracket keeps near-zero
    # phase offsets accurate without dividing by the zero starting slope.
    if y==0 or y==1:
        return y
    low,high=0.,min(1.,2*y**(1/3))
    for _ in range(60):
        mid=(low+high)/2
        if _ease(mid)<y:
            low=mid
        else:
            high=mid
    return (low+high)/2


def _clock(j,x,*,inverse=False):
    """Warp elapsed cycles, never the phase of the individual sine wave."""
    if j.get("time_law")!="rest_ends":
        return x
    total=j["cycles"]
    if x<=0 or x>=total:
        return 0 if x<=0 else total
    distance=min(x,total-x)
    if distance>=.25:
        return x
    mapped=(_inverse_ease if inverse else _ease)(4*distance)/4
    return mapped if x<.25 else total-mapped


def value(j,t):
    a,b=j["range"]
    u=t if j["law"]=="linear" else (1-cos(2*pi*(_clock(j,j["cycles"]*t)+j["phase"])))/2
    return a+(b-a)*u


def _pose(s,j,t):
    v=value(j,t)
    if j["kind"]=="slide":
        return s.translate(tuple(x*v for x in j["axis"]))
    p=j["origin"]
    return s.rotate(tuple(p),tuple(a+b for a,b in zip(p,j["axis"])),v)


def _volume(a,b,x=None,y=None):
    if x is None:
        x=a.BoundingBox()
    if y is None:
        y=b.BoundingBox()
    if any(min(getattr(x,d+"max"),getattr(y,d+"max")) <= max(getattr(x,d+"min"),getattr(y,d+"min")) for d in "xyz"):
        return 0.
    vol=sum(abs(s.Volume()) for s in a.intersect(b).Solids())
    if not isfinite(vol):
        raise ValueError("交叠体积不确定，需简化装配重试")
    return vol


def _pose_key(j,instant):
    # Match repetitions by the exact nominal phase. Spatial rounding could
    # wrongly merge nearby poses on a long lever or across a tight clearance.
    if j["law"]=="linear":
        return instant
    phase=(_clock(j,j["cycles"]*instant)+Fraction(j["phase"]))%1
    return min(phase,1-phase)


def sample_times(spec):
    """Map display times to exact instants for interference pose reuse."""
    n=spec["samples"]
    times={i/(n-1):Fraction(i,n-1) for i in range(n)}
    for j in spec["joints"]:
        if j["law"]!="sine":
            continue
        count=j["cycles"]
        if j.get("time_law")=="rest_ends":
            # The minimum grid can land entirely on quarter cycles. Include
            # both joins and an interior sample in each modified interval.
            for offset in (Fraction(1,8*count),Fraction(1,4*count)):
                for instant in (offset,1-offset):
                    times[float(instant)]=instant
        for i in range(-2,count*2+3):
            x=i/2-j["phase"]
            if 0<=x<=count:
                t=_clock(j,x,inverse=True)/count
                times.setdefault(t,Fraction(t))
    if len(times)>128:
        raise ValueError("关节相位过多，请减少同时运动的组数")
    return times


def _subassemblies(paths):
    """Recognize a repeated group move only with a complete local mounting tree.

    Equal displacements alone (e.g. two unrelated screws) do not establish a
    subassembly. Every child needs both its own local path and the common
    insertion, checked against the same external obstacles as the parent.
    """
    moves={}
    for row in paths:
        if "from" in row:
            moves.setdefault((tuple(row["from"]),tuple(sorted(row["against"]))),[]).append(row)
    groups=[]
    for group in moves.values():
        ids={p["part"] for p in group}
        if len(ids)<2 or len(ids)!=len(group):
            continue
        local=[p for p in paths if p["part"] in ids and "from" in p and p not in group]
        roots=ids-{p["part"] for p in local}
        if len(roots)!=1 or len(local)!=len(ids)-1 or any(not set(p["against"])<=ids for p in local):
            continue
        root=next(iter(roots))
        # A counterhold on the root can belong to the same bench operation
        # as a driver on its child. Require an explicit internal counterpart
        # and let the local order prove that all prerequisites can coexist.
        # Any external prerequisite keeps that visit after group insertion.
        local.extend(p for p in paths if p["id"].startswith("tool")
                     and p["part"] in ids and p.get("against")
                     and set(p["against"])<=ids-{p["part"]})
        relative=[dict(p,obstructed_by=sorted(ids.intersection(p["obstructed_by"]))) for p in local]
        inner=_sequence(sorted(ids),relative)
        if inner.get("status")=="ordered":
            groups.append(dict(root=root,parts=sorted(ids),local=[r["id"] for r in local],
                               paths=[r["id"] for r in group],steps=inner["steps"]))
    return [g for g in groups if all(g is h or not set(g["parts"]).intersection(h["parts"]) for h in groups)]


def _assembly_order(ids,paths):
    groups=_subassemblies(paths)
    if not groups:
        return _sequence(ids,paths)
    parent={p:g["root"] for g in groups for p in g["parts"]}
    local={key for g in groups for key in g["local"]}
    external=[]
    for path in paths:
        if path["id"] in local:
            continue
        pid=parent.get(path["part"],path["part"])
        def expand(field):
            return sorted({parent.get(p,p) for p in path[field]})
        blocked=expand("obstructed_by")
        required=expand("against")
        if "from" in path:
            # During a common move, the relative position of its members
            # is constant. Their mutual fit is checked by the local paths.
            blocked=[b for b in blocked if b!=pid]
        external.append(dict(path,part=pid,obstructed_by=blocked,against=required))
    children={p for p,root in parent.items() if p!=root}
    result=_sequence([p for p in ids if p not in children],external)
    result["subassemblies"]=groups
    targets={p["id"]:p["part"] for p in paths}
    for step in result["steps"]:
        step["installed"]=[p for p in ids if parent.get(p,p) in step["installed"]]
        if step["action"]=="tool":
            # The group root was just the dependency node. The physical
            # fastener or other target remains the original accessory.
            step["part"]=targets[step["paths"][0]]
    return result


def _sequence(ids,paths):
    """Partial order for a single mounting of each part, with tool visits as separate nodes."""
    if not paths:
        return {}
    parts={pid:"place/"+pid for pid in ids}
    needs={node:set() for node in parts.values()}
    operations={}
    for path in paths:
        a=path["part"]
        node=parts[a]
        if path["id"].startswith("tool"):
            node=path["id"]
            needs[node]={parts[a]}
        needs[node].update(parts[b] for b in path["against"])
        operations.setdefault(node,[]).append(path)
        for b in path["obstructed_by"]:
            needs[parts[b]].add(node)
    steps=[]
    installed=[]
    preference=list(operations)
    while needs:
        available=[key for key,req in needs.items() if not req]
        if not available:
            blocked={k:sorted(v) for k,v in needs.items()}
            try:
                TopologicalSorter(blocked).prepare()
            except CycleError as error:
                return dict(status="fail",steps=[],blocked=blocked,cycle=error.args[1])
            raise ValueError("尚未确定装配先后顺序")
        # Prefer immediately accessible tools, use declaration order only to break ties.
        node=min(available,key=lambda k:(not k.startswith("tool"),preference.index(k) if k in operations else -1,k))
        checks=operations.get(node,[])
        pid=checks[0]["part"] if checks else node.split("/")[1]
        steps.append(dict(part=pid,action="tool" if node.startswith("tool") else "place",
                          paths=[p["id"] for p in checks],installed=list(installed),
                          before=sorted({b for p in checks for b in p["obstructed_by"]})))
        if node.startswith("place/"):
            installed.append(pid)
        needs.pop(node)
        for req in needs.values():
            req.discard(node)
    return dict(status="ordered",steps=steps)


def _tool_sweep(path,world,bounds,cq):
    """Exact straight withdrawal of the declared cylinder or annular socket.

    Project every part's world box onto the withdrawal axis. Once the working
    face is past that plane the entire tool is outside. Translation along the
    cylinder's own axis preserves its bore, so the union is one longer solid.
    """
    at,axis=tuple(path["at"]),tuple(path["axis"])
    def far(box):
        return sum((getattr(box,d+("max" if u>0 else "min"))-x)*u
                   for d,x,u in zip("xyz",at,axis))
    travel=max(0.,max(far(box) for box in bounds.values()))
    def envelope(length):
        tool=cq.Solid.makeCylinder(path["radius"],length,at,axis)
        if inner:=path.get("inner_radius"):
            tool=tool.cut(cq.Solid.makeCylinder(inner,length,at,axis))
            if not tool.isValid() or len(tool.Solids())!=1:
                raise ValueError("套筒工具包络无效。请核对内外半径。")
        return tool
    swept=envelope(path["length"]+travel)
    box=swept.BoundingBox()
    samples=[(_volume(swept,world[b],box,bounds[b]),None,path["part"],b)
             for b in sorted(world) if b!=path["part"]]
    conflicts={b:round(v,8) for v,_,_,b in samples if v>1e-4}
    working={}
    if conflicts:
        pose=envelope(path["length"])
        for b in conflicts:
            volume=_volume(pose,world[b],pose.BoundingBox(),bounds[b])
            if volume>1e-4:
                working[b]=round(volume,8)
    return samples,dict(withdrawal_mm=travel,working_overlap_mm3=working,swept_overlap_mm3=conflicts)


def _missed_window(a,b,offset,n):
    """Midpoint of a possible AABB encounter skipped by every uniform sample."""
    lo,hi=0.,1.
    for axis,travel in zip("xyz",offset):
        low=getattr(b,axis+"min")-getattr(a,axis+"max")
        high=getattr(b,axis+"max")-getattr(a,axis+"min")
        if not travel:
            if not low<0<high:
                return None
            continue
        x,y=1-low/travel,1-high/travel
        lo,hi=max(lo,min(x,y)),min(hi,max(x,y))
        if hi<=lo:
            return None
    if not any(lo<i/(n-1)<hi for i in range(n)):
        return (lo+hi)/2
    return None


def review(stage,spec,world,cq):
    checks=[]
    ids=sorted(world)
    worst=[]
    def record(key,name,parts,samples,suggestion):
        peak=max(samples,key=lambda x:x[0]) if samples else (0.,0.,None,None)
        vol,t,a,b=peak
        fail=vol>1e-4
        if t is None:
            note=(f"{a} 的工具沿轴插拔时与 {b} 的扫掠交叠体积为 {vol:.5g} mm³。"+suggestion
                  if fail else "工作位置和沿轴直线插拔至外部的通道均未与所列已装件发生超过 0.0001 mm³ 的交叠。")
        else:
            note=(f"{a} 与 {b} 在路径 {t:.1%} 处相交 {vol:.5g} mm³。"+suggestion if fail else "所列对象在已查位置未发现超过 0.0001 mm³ 的实体交叠。")
        checks.append(dict(id="motion/"+key,name=name,parts=sorted(parts),status="fail" if fail else "pass",
                           detail=f"共 {len(samples)} 次配对检查。"+note,value=round(vol,8),unit="mm³"))
        worst.append(dict(id=key,pair=[a,b],fraction=t,volume_mm3=vol,comparisons=len(samples)))
    def unknown(k,title,detail):
        checks.append(dict(id="motion/"+k,name=title,parts=ids,status="pending",value=None,unit="",detail=detail))
    n=spec["samples"]
    schedule=sample_times(spec)
    bounds={k:s.BoundingBox() for k,s in world.items()}
    joints={k:j for j in spec["joints"] for k in j["parts"]}
    timeline=[]
    contacts=spec.get("contacts",[])
    gaps=[[] for _ in contacts]
    if joints:
        pairs=[(a,b) for a,b in combinations(ids,2) if joints.get(a) is not joints.get(b)]
        samples=[]
        poses={}
        distances={}
        for t in sorted(schedule):
            timeline.append({"fraction":t,"values":[value(j,t) for j in spec["joints"]]})
            instant=schedule[t]
            key=tuple(_pose_key(j,instant) for j in spec["joints"])
            if key not in poses:
                moved={k:_pose(world[k],j,t) for k,j in joints.items()}
                pos={**world,**moved}
                boxes={**bounds,**{k:s.BoundingBox() for k,s in moved.items()}}
                poses[key]=[(_volume(pos[a],pos[b],boxes[a],boxes[b]),a,b) for a,b in pairs]
                if contacts:
                    distances[key]=[pos[c["driver"]].distance(pos[c["follower"]]) for c in contacts]
                    if not all(isfinite(d) and d>=0 for d in distances[key]):
                        raise ValueError("无法取得随动件的有限最近距离")
            for points,gap in zip(gaps,distances.get(key,())):
                points.append((gap,t))
            samples.extend((v,t,a,b) for v,a,b in poses[key])
        if pairs:
            record("travel",f"运动干涉 · {len(schedule)} 个姿态",ids,samples,"调整行程、轴心或避让空间后重查。")
            for i,(link,points) in enumerate(zip(contacts,gaps)):
                a,b,limit=link["driver"],link["follower"],link["max_gap_mm"]
                peak,when=max(points)
                penetration=max(v for v,_,u,w in samples if {a,b}=={u,w})
                checks.append(dict(id=f"motion/contact{i}",name=f"{a} 与 {b} 随动间隙",parts=[a,b],
                    status="pass" if peak<=limit+1e-7 and penetration<=1e-4 else "fail",
                    value=round(peak,8),unit="mm",
                    detail=(f"{len(points)} 个姿态中，最大最近距离 {peak:.6g} mm（行程 {when:.1%}），"
                            f"允许 {limit:g} mm，最大交叠 {penetration:.5g} mm³。"
                            "仅核对两实体的最近点，未证明指定接触面、连续传力、预紧或回位。")))
        else:
            unknown("travel","相对运动","只有一个运动组且没有静止件，缺少相对运动检查对象。")
    paths=[]
    def access(key,path,samples,**evidence):
        # A collision with an omitted part requires a precedence constraint.
        # An explicitly preinstalled obstacle is handled by the hard path check.
        blockers={b for volume,_,_,b in samples if volume>1e-4 and b not in path["against"]}
        row=dict(id=key,part=path["part"],against=path["against"],obstructed_by=sorted(blockers),**evidence)
        if "from" in path:
            row["from"]=path["from"]
        paths.append(row)
        return [row for row in samples if row[3] in path["against"]]
    for i,path in enumerate(spec["insertions"]):
        a=path["part"]
        samples=[]
        for step in range(n):
            t=step/(n-1)
            obj=world[a].translate(tuple(d*(1-t) for d in path["from"]))
            box=obj.BoundingBox()
            samples.extend((_volume(obj,world[b],box,bounds[b]),t,a,b) for b in ids if b!=a)
        for b in ids:
            if b==a:
                continue
            t=_missed_window(bounds[a],bounds[b],path["from"],n)
            if t is not None:
                obj=world[a].translate(tuple(d*(1-t) for d in path["from"]))
                samples.append((_volume(obj,world[b],obj.BoundingBox(),bounds[b]),t,a,b))
        record(f"insert{i}",a+" 直线装入",[a,*path["against"]],access(f"insert{i}",path,samples),"改变装入方向或先装该件，再装遮挡件。")
    for i,path in enumerate(spec["tools"]):
        a=path["part"]
        samples,sweep=_tool_sweep(path,world,bounds,cq)
        if path.get("inner_radius"):
            unknown(f"socket{i}",a+" 套筒实物尺寸",
                    "只按声明的贯通内孔检查。核对实际套筒壁厚、台阶、孔深、手柄和有效啮合。")
        record(f"tool{i}",a+" 工具空间",[a,*path["against"]],
               access(f"tool{i}",path,samples,sweep=sweep),"预留工具通道或调整紧固顺序。")
    sequence=_assembly_order(ids,paths)
    source=sha256((stage/"assembly.step").read_bytes()).hexdigest()
    if sequence:
        from . import assembly_entry
        sequence["paths"]=paths
        assembly_entry.extend(sequence,world,bounds,cq,checks,source)
        fail=sequence["status"]=="fail"
        checks.append(dict(id="motion/sequence",name="装入与工具的先后关系",parts=ids,
                           status="fail" if fail else "pass",value=None,unit="",
                           detail=("装配顺序冲突，先后关系成环。"+" → ".join(sequence["cycle"])+
                                   "。复核装入方向、外部障碍、机外预装和工具实心或空心形状。"
                                   if fail else "按声明的已装件和其余零件的实体遮挡推导顺序。只覆盖声明的采样路径，不含线束、手柄及操作空间。")))
    if not spec["insertions"]:
        unknown("access","装入顺序","未声明直线装入路径。先试装最深处零件，再装挡件。")
    if not spec["tools"]:
        unknown("tool","工具与固定","缺少工具包络，试装时复核紧固、拆卸与后续遮挡。")
    scope="按总装 STEP 检查离散运动姿态、装入采样和工具沿自身轴线的直线插拔。工具只核声明包络对其他零件的避让，未核手柄、目标件内部或操作空间。尚未证明机构连续无干涉、闭合、限位强度、负载或实机可用。"
    unknown("bench","机构与负载实测",scope+"断电手动走完全程，再按设计负载试验。")
    data={"source_sha256":source,"spec":spec,
          "timeline":timeline,"worst":worst,"checks":checks,"scope":scope,"sequence":sequence,
          "status":"fail" if any(c["status"]=="fail" for c in checks) else "pending"}
    data["distinct_poses"]=len(poses) if joints else 0
    if contacts:
        data["contacts"]=[{**c,"gap_mm":[round(d,8) for d,_ in points]} for c,points in zip(contacts,gaps)]
    (stage/"motion.json").write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
    return data
