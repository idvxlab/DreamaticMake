"""Apply two explicitly observed, release-bound endpoints to a single servo output."""
from copy import deepcopy

from .m1_rules import digest, physical_context
from .m1_trial_log import summary


def unresolved_failure(state,active,reviews=None):
    """Keep the workbench and calibration gate aligned across releases."""
    if reviews is None:
        reviews=physical_context(state,active)
    return (any(row.get("outcome")=="fail" for row in reviews) or
            any(row["outcome"]=="fail" for row in summary(state).values()))


def channels(report):
    """The endpoints follow joint range order, independent of phase, sign or current pulse order."""
    fw=(report.get("systems") or {}).get("firmware") or {}
    motion=report.get("motion") or {}
    design=report.get("design") or {}
    control=(design.get("systems") or {}).get("control") or {}
    joints=motion.get("spec",{}).get("joints",[])
    if (not fw.get("generated") or fw.get("compile",{}).get("status")!="pass" or
            not fw.get("source_sha256") or not motion.get("source_sha256") or
            motion.get("spec")!=design.get("motion") or fw.get("motion_spec_sha256")!=digest(motion["spec"]) or
            fw.get("motion_assembly_sha256")!=motion["source_sha256"] or fw.get("controller")!=control.get("controller")):
        return []
    result=[]
    for row in fw.get("outputs",[]):
        index=row.get("joint")
        if (row.get("kind")!="servo" or type(index) is not int or not 0<=index<len(joints)
                or (row.get("joint_evidence") or {}).get("timing")!="pass"):
            continue
        joint=joints[index]
        outputs=[o for o in control.get("outputs",[]) if o.get("pin")==row["pin"]]
        if (joint.get("kind")!="rotate" or joint.get("law")!="sine" or len(outputs)!=1 or
                sum(c.get("joint")==index for c in fw["outputs"])!=1):
            continue
        out=outputs[0]
        if (any(out.get(k)!=row[k] for k in ("kind","part","port")) or
                out.get("joint",index)!=index or row["drive"]!=[50,out["period_ms"],out["low_us"],out["high_us"]]
                or bool(out.get("reverse"))!=bool(row.get("reverse"))):
            continue
        result.append(dict(pin=row["pin"],part=row["part"],controller=fw["controller"],joint=index,
                           range_deg=joint["range"],axis=joint["axis"],moving=joint["parts"],
                           limits_us=row["drive"][2:],reverse=bool(row.get("reverse"))))
    return result


def measurement(report,raw,fact):
    if (not isinstance(raw,dict) or set(raw)!={"pin","first_us","second_us"} or
            any(type(v) is not int for v in raw.values()) or fact["test_id"]!="unloaded"
            or fact["outcome"]!="observed" or fact["revision"]!=report["revision"]):
        raise ValueError("请用本版空载测试的「只记录现象」登记两端实测脉宽，单位为整数微秒。")
    selected=[c for c in channels(report) if c["pin"]==raw["pin"]]
    if (len(selected)!=1 or selected[0]["part"] not in fact["parts"] or
            selected[0]["controller"] not in fact["parts"] or fact["assembly_sha256"]!=report["motion"]["source_sha256"]):
        raise ValueError("这份记录不能对应到同版的唯一旋转关节及空载舵机。")
    channel=selected[0]
    low,high=channel["limits_us"]
    x,y=raw["first_us"],raw["second_us"]
    if x==y or not 500<=low<=min(x,y)<max(x,y)<=high<=2500:
        raise ValueError(f"两端读数须不同并位于本版 {low} 至 {high} μs 内。超出范围请先复核驱动和限位，不能直接扩大行程。")
    return {**channel,**raw,"firmware_sha256":report["systems"]["firmware"]["source_sha256"]}


def revision(state,active,record_id):
    """Construct the only allowed change again at publication. No inferred readings or alternative joints."""
    rows=[f for f in state["facts"] if f.get("fact_id")==record_id and f.get("servo")]
    if len(rows)!=1:
        raise ValueError("请选择当前版本已登记的一条空载标定记录。")
    fact=rows[0]
    value=fact["servo"]
    if (fact["revision"]!=state["revision"] or fact["release"]!=state["history"][-1]["sha256"]
            or active["revision"]!=state["revision"] or active["facts"]!=state["facts"][:len(active["facts"])]):
        raise ValueError("实测记录与当前交付版本不符，请重新核对。")
    if unresolved_failure(state,active):
        raise ValueError("仍有未复核的实物试验失败记录，请先排查并明确复测，暂不改写控制程序。")
    since=state["facts"][len(active["facts"]):]
    if (fact not in since or any(f.get("revision")!=state["revision"] or not f.get("test_id") for f in since)
            or any(f.get("test_id")=="unloaded" and (not f.get("servo") or f["servo"]["pin"]==value["pin"])
                   for f in since[since.index(fact)+1:])):
        raise ValueError("实物记录已变化，请使用当前版最新的空载标定记录。")
    actual=measurement(active,{k:value[k] for k in ("pin","first_us","second_us")},fact)
    if actual!=value:
        raise ValueError("记录中的程序、关节或舵机与当前版本不符。")
    design=deepcopy(active["design"])
    out=next(o for o in design["systems"]["control"]["outputs"] if o["pin"]==value["pin"])
    x,y=value["first_us"],value["second_us"]
    if (out["low_us"],out["high_us"],bool(out.get("reverse")))==(min(x,y),max(x,y),x>y):
        raise ValueError("本版程序已经采用这两个端点，无需发布相同版本。")
    out.update(low_us=min(x,y),high_us=max(x,y),reverse=x>y)
    return design,value


def check_build(state,active,report,record_id):
    expected,observation=revision(state,active,record_id)
    found=[c for c in channels(report) if c["pin"]==observation["pin"]]
    x,y=observation["first_us"],observation["second_us"]
    if (report["design"]!=expected or report.get("facts")!=state["facts"] or len(found)!=1
            or found[0]!={**{k:observation[k] for k in found[0]},"limits_us":sorted([x,y]),"reverse":x>y}):
        raise ValueError("候选程序没有按本版记录落实标定，保留原交付。")
    return expected


def retain(active,report,record_id=None):
    """Carry settings, never a passed trial, across an unchanged actuator and transmission."""
    bound=[]
    after=report["design"]
    applied=active.get("servo_settings",[])
    if not (applied or record_id):
        return
    candidates=channels(report)
    def scope(design,interfaces,channel):
        parts={channel["controller"],channel["part"],*channel["moving"]}
        control=design["systems"]["control"]
        return digest([design["motion"]["joints"][channel["joint"]],
                       control.get("board"),[p for p in design["parts"] if p["id"] in parts],
                       [m for m in design.get("mates",[]) if m.get("a") in parts or m.get("b") in parts],
                       [c for c in design["systems"].get("components",[]) if c["part"] in parts],
                       {k:interfaces.get(k,{}).get("version") for k in parts}])
    fact=next((f for f in report.get("facts",[]) if record_id and f.get("fact_id")==record_id),None)
    for channel in candidates:
        pin=channel["pin"]
        signature=scope(after,report.get("interfaces",{}),channel)
        if fact and fact["servo"]["pin"]==pin:
            value=fact["servo"]
            bound.append(dict(pin=pin,part=channel["part"],fact_id=record_id,revision=fact["revision"],
                              first_us=value["first_us"],second_us=value["second_us"],scope=signature))
            continue
        prior=next((v for v in applied if v["pin"]==pin and v["part"]==channel["part"] and v["scope"]==signature),None)
        if not prior:
            continue
        expected=[prior["first_us"],prior["second_us"]]
        actual=channel["limits_us"][::-1] if channel["reverse"] else channel["limits_us"]
        if actual!=expected:
            raise ValueError(f"GPIO{pin} 仍用 r{prior['revision']:03d} 的实测端点 {expected[0]}、{expected[1]} μs。"
                             "保持该映射。如需调整，请先在本版空载测试登记新测量。")
        bound.append(prior)
    if bound:
        report["servo_settings"]=bound
