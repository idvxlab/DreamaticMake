"""Single, measured shaft-fit previews. Never infer a mate from a similar number."""
import ast
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from . import m1_geometry as geometry, m1_integration, m1_located, m1_mounting, m2_interfaces, m2_order
from . import m1_radial_delta as delta
from .m1_store import _check


def _literals(code,spec):
    """Replace one scalar token. No unparse, substitution into arbitrary expressions or eval."""
    if code.startswith(("asset:","form:")):
        return []
    tree=geometry._program(code)
    assigned={s.targets[0].id:s.value for s in tree.body}
    writes=Counter(s.targets[0].id for s in tree.body)
    loads=Counter(n.id for n in ast.walk(tree) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load))
    methods={"circle":(0,"radius",2),"cylinder":(1,"radius",2),"hole":(0,"diameter",1)}
    lines=code.encode("utf8").split(b"\n")
    result=[]
    for call in ast.walk(tree):
        if not isinstance(call,ast.Call) or not isinstance(call.func,ast.Attribute) or call.func.attr not in methods:
            continue
        idx,key,scale=methods[call.func.attr]
        args=call.args[idx:idx+1]+[k.value for k in call.keywords if k.arg==key]
        if len(args)!=1:
            continue
        value=args[0]
        if isinstance(value,ast.Name) and loads[value.id]==1 and writes[value.id]==1:
            value=assigned.get(value.id)
        if (not isinstance(value,ast.Constant) or type(value.value) not in (int,float)
                or abs(value.value*scale-spec["old_mm"])>1e-6):
            continue
        line=value.lineno-1
        updated=lines.copy()
        updated[line]=lines[line][:value.col_offset]+repr(spec["new_mm"]/scale).encode()+lines[line][value.end_col_offset:]
        revised=b"\n".join(updated).decode("utf8")
        geometry._program(revised)
        result.append(revised)
    return result


def _targets(active,plan):
    design=active["design"]
    parts={p["id"]:p for p in design["parts"]}
    mate=design["mates"][plan["mate"]]
    bodies=active["measurements"]["parts"]
    section=m1_mounting._verified_sections(active,design["mates"],bodies).get(plan["mate"])
    if mate["kind"]!="shaft_fit" or mate["count"]!=1 or not m1_mounting._checked_pair(mate,bodies,section):
        raise ValueError("原配合未唯一定位到通过检查的一对轴孔。")
    targets=[]
    for side in ("a","b"):
        pid=geometry._identifier(mate[side])
        body=bodies[pid]
        (i,face),=m1_mounting._faces(body,mate,side,section).items()
        part=parts[pid]
        spec=dict(part=pid,internal=side=="b",axis=mate["axis"],center=face["center"],
                  length=face["length"],old_mm=face["diameter"],band=i>=len(body.get("cylinders",[])),
                  new_mm=plan["measured_mm" if pid==plan["part"] else "printed_target_mm"])
        delta._spec(spec)
        codes=_literals(part["code"],spec)
        if not 1<=len(codes)<=4:
            raise ValueError(pid+" 缺少可单独调整的半径或直径参数，或同值参数过多。")
        targets.append(dict(spec=spec,offset=part.get("offset",[0]*3),rotation=part.get("rotation",[0]*3),codes=codes))
    return targets


def _plan(store,state,active,live):
    layout=active["integration"]["layout"]
    current=m2_interfaces.resolve(store,{},active,live=live)
    old=active.get("interfaces",{})
    part,=[k for k in current.keys() | old.keys() if current.get(k)!=old.get(k)]
    pin=live[part]
    if not re.fullmatch("[0-9a-f]{32}",pin["binding"]) or set(pin["facts"])!={"mounting_locations"}:
        return None
    path=store.meta/"binding-history"/(pin["binding"]+".json")
    _check(path.parent,directory=True)
    _check(path)
    receipt=json.loads(path.read_bytes())
    recorded=receipt["measurement"]
    release=state["history"][-1]["sha256"]
    if (receipt["after"]!=pin or receipt["revision"]!=state["revision"] or receipt["part"]!=part
            or recorded["part"]!=part or recorded["revision"]!=state["revision"]
            or recorded["project"]!=store.base.name or recorded["release"]!=release
            or recorded["readings"] or not recorded["locations"]):
        return None
    ref=m1_integration.sizing(dict(revision=state["revision"],layout=layout,decision_pins={part:pin}))[part]
    seats=m1_located._seats(active,part)
    changes=[row for row in ref["locations"] if abs(seats[m1_located.identity(row)]["diameter_mm"]-row["mm"])>m1_mounting.EPS]
    if len(changes)!=1 or ref["status"]!="measured":
        return None
    plan,=m1_located.plans(active,{part:ref},layout)
    if "printed_target_mm" not in plan or plan["version"]!=pin["version"]:
        return None
    _targets(active,plan)
    return dict(plan,release=release,binding=pin["binding"])


def offer(store,state,active):
    """A stale, detached or non-workbench interface cannot authorize an edit."""
    if (state.get("work") or not state.get("revision") or (state.get("purchase_job") or {}).get("status")=="running"
            or active.get("revision")!=state["revision"] or active.get("project")!=store.base.name
            or not active.get("trial",{}).get("available") or active.get("facts")!=state.get("facts")
            or not (active.get("integration") or {}).get("layout") or not active["integration"].get("bill_hash")):
        return None
    try:
        live=m2_interfaces.pins(store)
        order=state.get("purchase") or {}
        if not live or order.get("revision")!=state["revision"] or not m2_order.can_reissue(order,active):
            return None
        return _plan(store,state,active,live)
    except (ValueError,KeyError,TypeError,OSError,IndexError,AttributeError):
        return None


def require(store,state,active,text):
    plan=offer(store,state,active)
    try:
        request=json.loads(text)
    except (ValueError,RecursionError):
        request=None
    if not plan or request!={k:plan[k] for k in ("part","binding","release")}:
        raise ValueError("无法按这组实测值局部改图。请刷新项目或发送设计要求复核。")
    return plan


def worker(task):
    """Run in the existing resource-limited CAD process with fixed file names."""
    import cadquery as cq
    result=[]
    for i,target in enumerate(task["targets"]):
        spec=target["spec"]
        pose=cq.Location(*target["offset"],*target["rotation"])
        def load(name):
            shape=cq.importers.importStep(name)
            if shape.size()!=1:
                raise ValueError("局部改图仅接受单实体 STEP")
            return geometry._single(shape.val(),cq).moved(pose)
        old=load(f"old-{i}.step")
        if task["verify"]:
            result.append(delta.validate(old,load(f"new-{i}.step"),spec,cq))
            continue
        matches=[]
        for index,code in enumerate(target["codes"]):
            try:
                shape=geometry._evaluate(code,cq)
                cq.exporters.export(shape,"probe.step")
                delta.validate(old,load("probe.step"),spec,cq)
                matches.append(index)
            except (RuntimeError,ValueError,TypeError):
                continue
        if len(matches)!=1:
            raise ValueError(spec["part"]+" 没有唯一通过实体差集复核的改法，保留原版。")
        result.append(matches[0])
    return result


def _run(previous,targets,stage=None):
    with TemporaryDirectory(prefix="zhizao-fit-") as root:
        folder=Path(root)
        for i,target in enumerate(targets):
            filename=geometry._identifier(target["spec"]["part"])+".step"
            shutil.copyfile(previous/filename,folder/f"old-{i}.step")
            if stage is not None:
                shutil.copyfile(stage/filename,folder/f"new-{i}.step")
        return geometry._run_worker(folder,dict(action="radial_fit",targets=targets,verify=stage is not None))


def revise(store,state,active):
    work=state["work"]
    plan=work["fit_preview"]
    if (work["decision_pins"]!=m2_interfaces.pins(store) or _plan(store,state,active,work["decision_pins"])!=plan or
            m2_order.identity(state["purchase"])!=work["order_id"]):
        raise ValueError("改图依据已变化，请重新核对。")
    targets=_targets(active,plan)
    choices=(_run(store.folder(state),targets) if any(len(t["codes"])>1 for t in targets) else [0,0])
    design=deepcopy(active["design"])
    parts={p["id"]:p for p in design["parts"]}
    for side,target,index in zip(("a","b"),targets,choices,strict=True):
        spec=target["spec"]
        parts[spec["part"]]["code"]=target["codes"][index]
        design["mates"][plan["mate"]]["diameter_"+side]=spec["new_mm"]
    return design


def verify(store,state,active,report,stage):
    """Check the actual files of the final assembly, even for a single eligible literal."""
    work=state["work"]
    plan=work["fit_preview"]
    targets=_targets(active,plan)
    parts={t["spec"]["part"] for t in targets}
    previous=store.folder(state)
    for p in active["design"]["parts"]:
        pid=geometry._identifier(p["id"])
        if pid not in parts and (previous/(pid+".step")).read_bytes()!=(stage/(pid+".step")).read_bytes():
            raise ValueError(pid+" 的非目标 STEP 发生变化。")
    proofs=_run(previous,targets,stage)
    m2_interfaces.ensure_current(store,work,report["interfaces"])
    if (len(proofs)!=2 or report["interfaces"][plan["part"]]["binding"]!=plan["binding"]
            or any(p["status"]!="pass" for p in proofs)):
        raise ValueError("缺少同版轴孔的改动证明。")
    return proofs
