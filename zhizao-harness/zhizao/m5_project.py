"""Versioned industrial-design interchange for the local operator and planner.

No planner operation accepts a host path or publishes. Every candidate is an
outer skin over a verified project, never a replacement mechanical program.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from . import m5_exchange as ex
from .m1_rules import digest
from .m1_store import _check, _directory
from .m5_mesh import content

_FILES = {"constraints.json", "reference.obj", "envelope.obj", "context.3dm",
          "source.obj", "source.3dm", "transfer.json", "baseline.json", "design.json", "check.json", "review.png"}


def _release(store, expected):
    from .m1 import current
    from .m2_interfaces import pins
    state = store.read()
    if type(expected) is not int or state["revision"] != expected:
        raise ValueError("请提供当前工程版本，旧版外形需重新导出。")
    report = current(store, state)
    if not report:
        raise ValueError("尚无已发布设计，请先以 form: 定义可改外形。")
    release = store.folder(state)
    if (report["project"] != store.base.name or report["revision"] != expected or
            ex._json(release/"design.json") != report["design"]):
        raise ValueError("工程身份或设计版本不一致")
    live = pins(store)
    scope = dict(project=store.base.name, revision=expected, manifest=state["history"][-1]["sha256"],
                 sha256=sha256(content(release/"assembly.step")).hexdigest(), bindings=digest(live))
    # Unreleased user bindings must be respected even before their first build.
    report["_locked_parts"] = set(live) | set(report.get("interfaces", {}))
    return state, report, scope


def _guard(store, scope):
    if _release(store, scope["revision"])[2] != scope:
        raise ValueError("工程基线或接口已更新，请重新导出")


def _root(store):
    return _directory(store.meta/"shape")


def _packet(store, scope, key, kind):
    if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
        raise ValueError("请指定本项目的外形交换编号")
    folder = _root(store)/key
    _check(folder, directory=True)
    record = ex._json(folder/"record.json")
    if digest(record) != key or record["scope"] != scope or record["kind"] != kind:
        raise ValueError("外形来源、工程版本或接口已变化，请重新导出")
    for name, checksum in record["files"].items():
        if name not in _FILES or sha256(content(folder/name)).hexdigest() != checksum:
            raise ValueError("已保存的交换文件发生变化。请另存编辑副本并重新导入。")
    return folder, record


def _save(store, scope, kind, part, folder):
    files = {p.name: sha256(content(p)).hexdigest() for p in folder.iterdir()}
    if not files.keys() <= _FILES:
        raise ValueError("外形交换暂存区包含未知文件。")
    record = dict(scope=scope, kind=kind, part=part, files=files)
    key = digest(record)
    ex._write(folder/"record.json", record)
    _guard(store, scope)
    dest = _root(store)/key
    if not dest.exists():
        try:
            folder.rename(dest)
        except FileExistsError:
            pass  # An identical request may have completed concurrently.
    _packet(store, scope, key, kind)
    return {kind:key, "folder":dest.relative_to(store.base).as_posix(), "files":sorted(files)}


def _part(report, part):
    p = next((p for p in report["design"]["parts"] if p["id"] == part), None)
    if not p:
        raise ValueError("零件 ID 不在当前交付版内")
    return p


def _editable(report, p):
    return p["code"].startswith("form:") and p["id"] not in report["_locked_parts"]


def _skin(item):
    """Reconstruct the actual unopened local loft, never use a hollow STL as input."""
    import cadquery as cq
    import numpy as np
    spec = ex.validate_form(item["code"])[0]
    keys = ("rings", "sections")
    surface = ex.solid(ex._code({k: v for k, v in spec.items() if k in keys}), cq)
    vertices, faces = surface.tessellate(.01, .06)
    # OCC repeats seam/end vertices with small floating point differences.
    v = np.round([p.toTuple() for p in vertices], 7)
    vertices, remap = np.unique(v, axis=0, return_inverse=True)
    return vertices, remap.reshape(-1)[np.asarray(faces)]


def _obj(path, meshes):
    offset = 1
    with path.open("x", encoding="ascii", newline="\n") as f:
        f.write("# mm, local, Z up\n")
        for part, (vertices, faces) in meshes.items():
            f.write("o "+part+"\n")
            for v in vertices:
                f.write("v %.12g %.12g %.12g\n"%tuple(v))
            for tri in faces:
                f.write("f %d %d %d\n"%tuple(tri+offset))
            offset += len(vertices)


def _constraints(report, p, scope):
    d = report["design"]
    spec = ex.validate_form(p["code"])[0] if _editable(report, p) else {}
    return dict(**scope, part=p["id"], editable=_editable(report, p),
                frame="网格和 features 使用零件局部坐标，毫米，Z 向上。配合轴、规则和检查截面沿用总装坐标。",
                offset_mm=p["offset"], rotation_deg=p.get("rotation", [0,0,0]),
                features={k:v for k,v in spec.items() if k not in ("sections","rings")},
                rules=[{k:v for k,v in r.items() if k!="source"} for r in d.get("rules",[])],
                mates=d.get("mates",[]), appearance={k:v for k,v in d.get("appearance",{}).items() if k!="intent"},
                references=[dict(id=i["id"], offset_mm=i["offset"], rotation_deg=i.get("rotation", [0,0,0]),
                                 local_size_mm=report["measurements"]["parts"][i["id"]].get("local_size"))
                            for i in d["parts"]],
                guide="只改外包络并另存。开孔、内壁、底厚、配合和内部件由工程基线恢复。参考网格为 STEP 细分，未验证实物。"
                       if spec else "仅供定位参照。保留原有建模程序和采购件。需要重塑时，请先在工程中定义独立的 form: 外壳。")


def _export(store, state, report, scope, item, fmt):
    if fmt not in ("obj", "3dm"):
        raise ValueError("导出格式须为 obj 或 3dm")
    part = item["id"]
    spec = _constraints(report, item, scope)
    meshes = ex.local_meshes(store.folder(state), report["design"], part, scope["sha256"])
    skin = _skin(item) if spec["editable"] else None
    with TemporaryDirectory(dir=_root(store)) as tmp:
        folder = Path(tmp)/"exchange"
        folder.mkdir()
        ex._write(folder/"constraints.json", spec)
        if fmt == "3dm":
            ex.write_rhino(folder/"context.3dm", scope, report["design"], part, skin, meshes)
        else:
            _obj(folder/"reference.obj", meshes)
            if skin is not None:
                _obj(folder/"envelope.obj", {part:skin})
                ex.envelope(content(folder/"envelope.obj", ex.MAX_BYTES), ".obj", part, units="mm", up="Z")
        packet = _save(store, scope, "context", part, folder)
    return dict(**packet, revision=scope["revision"], part=part, editable=spec["editable"],
                reference_count=len(meshes), guide=spec["guide"])


def _check_design(store, state, active, design, part, folder):
    """Run the production geometry, inspection and motion workers without publishing."""
    from . import m1_geometry, m1_rules, m2_drawing, m2_interfaces, visual_input
    from shutil import copyfile
    work = dict(revision=state["revision"], attempt=1)
    with TemporaryDirectory(dir=store.meta) as tmp:
        stage = Path(tmp)
        previous = store.folder(state)
        interfaces = m2_interfaces.stage(store, work, active, design, stage, previous)
        data = m1_geometry.build(stage, design, previous)
        checks = m1_rules.evaluate(design, data)
        result = dict(revision=state["revision"]+1, project=store.base.name, design=design,
                      measurements=data, checks=checks, interfaces=interfaces)
        m2_drawing.review(result)
        visual_input.inspect(store, dict(state, work=work), stage, result, previous)
        appearance = result["appearance"]
        if (stage/"appearance"/"cad-review.png").is_file():
            copyfile(stage/"appearance"/"cad-review.png", folder/"review.png")
        geom = next((r for r in appearance.get("geometry", []) if r["part"]==part), {})
        failed = [dict(name=c["name"], value=c.get("value"), unit=c.get("unit"), detail=c.get("detail"))
                  for c in checks if c["status"]=="fail"]
        passed = not failed and appearance["status"]=="pass" and geom.get("status")=="pass"
        return dict(eligible=passed, failures=failed, checks=len(checks),
                    pending=sum(c["status"]=="pending" for c in checks), appearance=appearance["status"],
                    step_sha256=appearance["sha256"], manufacturing_deviation_mm=geom.get("max_mm"),
                    scope="只核对装配几何、声明的外观及运动采样。整机发布需再执行工程流程，未试装。")


def _candidate(store, state, report, scope, part, source, **options):
    if not _editable(report, _part(report, part)):
        raise ValueError("该零件仅供参考，不能替换工程程序或采购件。")
    with TemporaryDirectory(dir=_root(store)) as tmp:
        folder = Path(tmp)/"proposal"
        candidate, transfer = ex.prepare(report["design"], part, source, folder, **options)
        check = _check_design(store, state, report, candidate, part, folder)
        ex._write(folder/"check.json", check)
        packet = _save(store, scope, "proposal", part, folder)
    return dict(**packet, revision=scope["revision"], part=part, max_mm=transfer["max_mm"], **check)


def _review(store, report, scope, proposal):
    folder, item = _packet(store, scope, proposal, "proposal")
    transfer = ex._json(folder/"transfer.json")
    part = item["part"]
    if transfer["part"] != part or transfer["format"] not in (".obj",".3dm") or not _editable(report, _part(report,part)):
        raise ValueError("提案与目标零件不符")
    options = dict(units=transfer["source_units"], up=transfer["source_up"], tolerance=transfer["tolerance_mm"],
                   sections=transfer["sections"], points=transfer["points"])
    design, measured = ex.fit(report["design"], part, folder/("source"+transfer["format"]), **options)
    if (design != ex._json(folder/"design.json") or report["design"] != ex._json(folder/"baseline.json")
            or measured["source_sha256"] != transfer["source_sha256"]):
        raise ValueError("无法从当前工程基线复算该提案。")
    check = ex._json(folder/"check.json")
    result = dict(part=part, revision=scope["revision"], proposal=proposal, max_mm=measured["max_mm"], **check)
    if check["eligible"]:
        result["code"] = next(p["code"] for p in design["parts"] if p["id"]==part)
        result["next"] = "将该 code 用于目标零件，保留原有程序、配合与约束，执行完整 build 后核对。"
    return folder, result


def _style(store, state, report, scope, item, profile):
    """Local deformation in the envelope frame. All interfaces are rebuilt unchanged."""
    if not _editable(report,item) or not isinstance(profile,list) or len(profile)!=5:
        raise ValueError("需要可编辑外壳和 [底X倍率,底Y倍率,顶X倍率,顶Y倍率,扭转角度]")
    for factor in profile[:4]:
        ex.number(factor,.4,2.5,"横截面倍率")
    ex.number(profile[4],-90,90,"扭转角度")
    import numpy as np
    v, f = _skin(item)
    t = (v[:,2]-v[:,2].min())/np.ptp(v[:,2])
    x,y = (v[:,:2]*((1-t[:,None])*profile[:2]+t[:,None]*profile[2:4])).T
    a = np.radians(t*profile[4])
    v[:,:2] = np.column_stack((x*np.cos(a)-y*np.sin(a),x*np.sin(a)+y*np.cos(a)))
    with TemporaryDirectory(dir=_root(store)) as tmp:
        path = Path(tmp)/"style.obj"
        _obj(path,{item["id"]:(v,f)})
        # Do not undersample an existing freeform design when re-styling it.
        spec, stations = ex.validate_form(item["code"])
        sections = max(9, len(stations)) if "rings" in spec else 9
        points = max(40, len(stations[0][1])) if "rings" in spec else 40
        return _candidate(store,state,report,scope,item["id"],path,units="mm",up="Z",tolerance=.18,
                          sections=sections,points=points)


def resource(store, expected, args, *, readonly=False):
    action = args.get("action", "inspect")
    fields = {"inspect":{"part"}, "export":{"part","format"}, "review":{"proposal"}, "style":{"part","profile"}}
    if action not in fields or set(args)-fields[action]-{"action"}:
        raise ValueError("请按外形操作分别指定相应参数。")
    if readonly and action not in ("inspect","review"):
        raise ValueError("导出或试算需要可修改的项目草稿。")
    state, report, scope = _release(store,expected)
    if action=="inspect":
        if args.get("part"):
            return _constraints(report,_part(report,args["part"]),scope)
        receipts = state.get("receipts", {})
        applied = [k[6:] for k,r in receipts.items() if re.fullmatch("shape-[0-9a-f]{64}", k)
                   and r.get("status")=="published" and r.get("revision")==expected]
        return dict(revision=expected, parts=[dict(part=p["id"], name=p["name"], editable=_editable(report,p))
                        for p in report["design"]["parts"]], applied=applied, **_proposals(store, scope))
    if action=="review":
        return _review(store,report,scope,args["proposal"])[1]
    item = _part(report,args["part"])
    if action=="export":
        return _export(store,state,report,scope,item,args.get("format","obj"))
    return _style(store,state,report,scope,item,args["profile"])


def _proposals(store, scope):
    parent = store.meta/"shape"
    if not parent.exists():
        return {"proposals":[]}
    _check(parent,directory=True)
    matching = []
    for folder in parent.iterdir():
        if not re.fullmatch("[0-9a-f]{64}", folder.name):
            continue
        _check(folder, directory=True)
        record = ex._json(folder/"record.json")
        if digest(record) == folder.name and record["scope"] == scope and record["kind"] == "proposal":
            matching.append(dict(part=record["part"], proposal=folder.name))
    return {"proposals":matching[-16:]}


def operator(store, expected, args):
    """Only the explicit local CLI can supply a path or request a release."""
    from . import m1
    state, report, scope = _release(store,expected)
    if args.get("action")=="import":
        required = {"action","context","file","units","up","tolerance"}
        if not required <= args.keys() <= required | {"sections","points"}:
            raise ValueError("导入需给出 context、file、units、up、tolerance，可另给 sections、points。")
        _, context = _packet(store,scope,args["context"],"context")
        if str(args["file"]).startswith(("//", "\\\\")):
            raise ValueError("请将可信的外形文件保存到本地再导入。")
        options = {k:args[k] for k in ("units","up","tolerance","sections","points") if k in args}
        result = _candidate(store,state,report,scope,context["part"],Path(args["file"]),**options)
        return dict(status="ok" if result["eligible"] else "blocked", **result)
    if args.get("action")!="apply" or set(args)!={"action","proposal"}:
        raise ValueError("请以 import 导入外包络，或 apply 指定提案编号并按当前版本复建。")
    if state.get("work") or state.get("purchase") or report.get("integration") or state.get("purchase_job"):
        raise ValueError("当前有工程任务或关联采购清单。请用 shape_exchange 的 review 在原任务内改版，保留采购与装配联动。")
    folder, review = _review(store,report,scope,args["proposal"])
    if not review["eligible"]:
        return dict(status="blocked",message="外形未通过检查，保留原交付。",**review)
    _guard(store,scope)
    result = m1.execute(store.base,"rebuild",str(folder/"design.json"),expected=expected,
                        request_id="shape-"+args["proposal"])
    if result["status"]!="published":
        return {k:result.get(k) for k in ("status","message","revision","active")}
    verified = ex.verify(folder,store.base,revision=expected+1)
    return dict(status="published",revision=verified["revision"],part=review["part"],proposal=args["proposal"],
                active=result["active"],step_sha256=verified["sha256"],max_mm=review["max_mm"],
                manufacturing_deviation_mm=verified["stl_to_step_sample_mm"],message="已按外形提案复建，通过数字检查。需另行核对实物和外观偏好。")
