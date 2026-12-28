"""Independently read a published electromechanical trial kit. No model, network or hardware.

Run with the CAD Python environment and --project PROJECT --out EXTERNAL.json.
Exit codes: 0 digital checks passed, 1 inconsistent/incomplete, 2 unavailable.
Project files are never executed. STEP, slicer inputs and firmware are copied
from the audited ZIP into a temporary directory under locally chosen names.
"""
from __future__ import annotations

import argparse
import ast
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from itertools import combinations
import json
import math
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
_spec = spec_from_file_location("trial_readiness", Path(__file__).with_name("trial-readiness.py"))
trial = module_from_spec(_spec)
_spec.loader.exec_module(trial)
from zhizao import cad_viewer, kinematics, m1_rules, m6_control, printability


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(blob):
    return sha256(blob).hexdigest()


def near(a, b, epsilon=0.0005):
    return len(a) == len(b) and all(abs(x-y) <= epsilon for x, y in zip(a, b))


def bounds(shape):
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped, box, False, False)
    return box.Get()


def read_step(path, report, book, view):
    import cadquery as cq
    import numpy as np
    world = {}
    for shape, name, pose, _ in cq.Assembly.load(str(path)):
        pid = name.split("/")[-1]
        require(pid not in world, "STEP 零件 ID 重复 " + pid)
        world[pid] = shape.moved(pose)
    meshes = trial.index(view["parts"], "id")
    measured = report["measurements"]["parts"]
    parts = trial.index(report["design"]["parts"], "id")
    inventory = trial.index([r for r in book["inventory"] if r["modeled"]], "part")
    require(len(world) >= 2 and world.keys() == measured.keys() == meshes.keys() ==
            parts.keys() == inventory.keys(), "总装、设计、预览、试制清单的建模零件不同或不足两件")
    result = {}
    for pid, shape in world.items():
        solids = shape.Solids()
        ref, stock, part = measured[pid], inventory[pid], parts[pid]
        require(solids and len(solids) == ref["solids"] and shape.isValid() and
                len(shape.Faces()) == sum(len(s.Faces()) for s in solids) and
                all(s.Volume() > 0 for s in solids), "STEP 实体不完整 " + pid)
        box = bounds(shape)
        volume = shape.Volume()
        size = [b-a for a, b in zip(box[:3], box[3:])]
        require(near(box, ref["min"] + ref["max"]) and near(size, stock["size_mm"]) and
                math.isclose(volume, ref["volume"], rel_tol=1e-6, abs_tol=1e-5) and
                stock["offset_mm"] == part["offset"] and
                stock["rotation_deg"] == part.get("rotation", [0, 0, 0]), "STEP 与工程记录或手册位姿不同 " + pid)
        vertices = np.asarray(meshes[pid]["vertices"], dtype=float)
        faces = np.asarray(meshes[pid]["faces"])
        require(vertices.ndim == faces.ndim == 2 and vertices.shape[1] == faces.shape[1] == 3 and
                len(faces) > 0 and faces.dtype.kind in "iu" and 0 <= faces.min() and faces.max() < len(vertices)
                and np.isfinite(vertices).all(), "预览网格无效 " + pid)
        used = vertices[np.unique(faces)]
        error = float(np.max(np.abs(np.r_[used.min(0), used.max(0)] - box)))
        require(error <= 0.25, f"{pid} 预览与 STEP 包络偏差 {error:g} mm 超过 0.25 mm")
        result[pid] = dict(bounds_mm=box, volume_mm3=volume, solids=len(solids),
                           preview_faces=len(faces), preview_max_box_error_mm=error)
    return world, result


def motion_evidence(motion, view):
    spec = motion["spec"]
    joints, timeline = spec["joints"], motion["timeline"]
    require(joints and len(timeline) >= 5 and spec["period_s"] > 0, "缺少关节或可复查的运动采样")
    ids = {p["id"] for p in view["parts"]}
    groups = [pid for joint in joints for pid in joint["parts"]]
    require(groups and len(groups) == len(set(groups)) and set(groups) <= ids, "运动零件缺失或重复绑定")
    times = [frame["fraction"] for frame in timeline]
    require(times[0] == 0 and times[-1] == 1 and all(a < b for a, b in zip(times, times[1:])),
            "时间轴未连续覆盖起止点")
    for frame in timeline:
        expected = [kinematics.value(j, frame["fraction"]) for j in joints]
        require(near(frame["values"], expected, 1e-7), "轨迹与声明的运动规律不一致")
    probes = {0, len(times)-1, len(times)//2}
    for n in range(len(joints)):
        values = [frame["values"][n] for frame in timeline]
        require(max(values)-min(values) > 1e-7, f"关节 {n} 无位移")
        probes.update((values.index(max(values)), values.index(min(values))))
    paths = trial.index(motion["sequence"]["paths"], "id")
    steps = view["walkthrough"]["steps"]
    require(set(paths) == {ref for step in steps for ref in step["paths"]}, "试装动画路径未覆盖声明的装入与工具操作")
    moving = [step for step in steps if step["moving"]]
    require(moving, "试装引导中没有可移动的零件")
    for step in moving:
        require(set(step["moving"]) <= ids and math.dist(step["offset_mm"], [0, 0, 0]) > 0 and
                {paths[k]["part"] for k in step["paths"]} <= set(step["moving"]), "试装动画位移或零件无效")
    return dict(joints=len(joints), moving_parts=groups, frames=len(timeline), period_s=spec["period_s"],
                assembly_movements=len(moving), probe_frames=sorted(probes))


def probe_motion(world, motion, probes):
    joints = motion["spec"]["joints"]
    group = {pid: i for i, j in enumerate(joints) for pid in j["parts"]}
    pairs = [(a, b) for a, b in combinations(world, 2) if group.get(a) != group.get(b)]
    require(pairs, "没有相对运动的零件对")
    largest, cuts = 0., 0
    for index in probes:
        frame = motion["timeline"][index]
        pose = dict(world)
        for pid, i in group.items():
            joint, v = joints[i], frame["values"][i]
            axis = joint["axis"]
            if joint["kind"] == "slide":
                pose[pid] = world[pid].translate(tuple(v*x for x in axis))
            else:
                origin = joint["origin"]
                pose[pid] = world[pid].rotate(tuple(origin), tuple(x+y for x, y in zip(origin, axis)), v)
        boxes = {pid: bounds(shape) for pid, shape in pose.items()}
        for a, b in pairs:
            x, y = boxes[a], boxes[b]
            if any(x[i+3] <= y[i] or y[i+3] <= x[i] for i in range(3)):
                continue
            cuts += 1
            volume = sum(s.Volume() for s in pose[a].intersect(pose[b]).Solids())
            require(0 <= volume <= 1e-4, f"第 {index} 帧 {a}/{b} 相交 {volume:g} mm³")
            largest = max(largest, volume)
    return dict(probed_pairs=len(pairs)*len(probes), boolean_intersections=cuts, max_overlap_mm3=largest)


def check_guidance(report, book, guide):
    def printed(text):
        return bool(text) and (text in guide or trial.m6_workshop._md(text) in guide)

    require(book["buy"] and book["tests"] and book["assembly"], "缺少备料、试装或实物试验指引")
    require(all(row["name"] and row["needed"] for row in book["buy"]), "采购清单没有注明名称或用量")
    tests = book["tests"]
    require(all(printed(t["criterion"]) for t in tests), "离线手册缺少试验标准")
    actions = {x["check"]: x for x in book["assembly"]}
    paths = report["motion"]["sequence"]["paths"]
    for path in paths:
        key = "motion/" + path["id"]
        row = actions[key]
        require(path["part"] in row["parts"] and printed(row["action"]) and
                row["status"] == "pass", "手册中的路径或操作未对应检查 " + key)
    circuit = report["systems"]["circuit"]
    require(printed(circuit["connection"]) and circuit["commissioning"] and
            all(printed(stage["text"]) for stage in circuit["commissioning"]), "接线或分步试机内容未写入手册")
    return dict(paths=len(paths), commissioning_steps=len(circuit["commissioning"]), physical_tests=len(tests))


def trace_power(nodes, links):
    """Trace the two logical rails with declared switches closed. No inferred relay joins."""
    graph = {pid + "." + port: set() for pid, node in nodes.items() for port in node["terminals"]}
    edges = list(links)
    for pid, node in nodes.items():
        if node["role"] == "switch":
            edges.append((pid+".a", pid+".b"))
        if node["role"] == "inline_switch":
            edges.extend((pid+".in_"+pol, pid+".out_"+pol) for pol in ("pos", "neg"))
    for a, b in edges:
        require(a in graph and b in graph and a != b, "电源端子不存在或自接")
        graph[a].add(b)
        graph[b].add(a)
    def reachable(start):
        seen, stack = {start}, [start]
        while stack:
            new = graph[stack.pop()] - seen
            stack.extend(new)
            seen.update(new)
        return seen

    sources = {pid: (reachable(pid+".pos"), reachable(pid+".neg")) for pid, n in nodes.items()
               if n["role"] == "supply"}
    require(sources and not any(pos & neg for pos, neg in sources.values()), "缺少电源或接通时正负极短接")
    feeds = {}
    for pid, node in nodes.items():
        if node["role"] in {"supply", "switch", "inline_switch"}:
            continue
        choices = [src for src, (pos, neg) in sources.items() if pid+".pos" in pos and pid+".neg" in neg]
        require(len(choices) == 1, "接通后极性、回流或电源归属异常 " + pid)
        feeds[pid] = choices[0]
    return feeds


def check_wires(wiring, fw, motion, source):
    nodes, power, signals = wiring["components"], wiring["wires"], wiring["signals"]
    board = fw["controller"]
    require(nodes[board]["role"] == "controller" and power and signals and
            any(c["role"] == "supply" for c in nodes.values()), "缺少主控、电源或信号")
    nets = {"power": [(w["from"], w["to"]) for w in power], "signal": [tuple(s) for s in signals]}
    feeds = trace_power(nodes, nets["power"])
    chains = {}
    for seg in wiring["wire_plan"]["segments"]:
        for ref in seg["refs"]:
            key = ref["kind"], ref["index"]
            chains.setdefault(key, []).append((ref["segment"], seg["from"], seg["to"]))
    require(set(chains) == {(kind, i) for kind, links in nets.items() for i in range(len(links))},
            "实际接线分段和逻辑线数量不一致")
    for (kind, index), chain in chains.items():
        chain.sort()
        require([c[0] for c in chain] == list(range(len(chain))) and
                (chain[0][1], chain[-1][2]) == nets[kind][index] and
                all(a[2] == b[1] for a, b in zip(chain, chain[1:])), f"接线图 {kind}/{index} 不连通")
    constants = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in {"CHANNELS", "ENABLE", "ACTIVE_LOW", "BURST", "TOGGLE"}:
                require(name not in constants, "固件重复定义 " + name)
                constants[name] = ast.literal_eval(node.value)
    gate = fw.get("enable") or {}
    mode = gate.get("mode")
    channels, expected, joints = [], [], set()
    for out in fw["outputs"]:
        pin = out["pin"]
        require(out["part"] in nodes, "控制输出没有对应的供电部件")
        channels.append((pin, *out["drive"], out.get("sine_phase")))
        expected.append([f"{board}.GPIO{pin}", out["part"]+"."+out["port"]])
        if "joint" in out:
            idx = out["joint"]
            require(0 <= idx < len(motion["joints"]), "控制输出的关节索引失效")
            joints.add(idx)
            j = motion["joints"][idx]
            if out["kind"] == "servo":
                require(abs(out["drive"][1] - 1000*motion["period_s"]/j["cycles"]) <= 0.5 and
                        out.get("sine_phase") == j["phase"] and
                        (mode != "once_low" or gate["cycles"] == j["cycles"]), "固件周期、触发次数或相位与动画不符")
    if gate:
        expected.append([gate["part"]+"."+gate["port"], f"{board}.GPIO{gate['pin']}"])
        if gate.get("dry_contact"):
            expected.append([gate["part"]+".COM", board+".GND"])
    require(channels and signals == expected and constants == dict(CHANNELS=channels, ENABLE=gate.get("pin"),
            ACTIVE_LOW=mode != "while_high", BURST=gate.get("cycles", 0), TOGGLE=mode == "toggle_low"),
            "接线端点、固件 GPIO 或触发模式不一致")
    require(joints, "没有可对应到运动关节的固件输出")
    return dict(controller=board, power=len(power), supply_by_load=feeds, signals=signals, gpio_channels=channels,
                enable=gate, unbound_joints=sorted(set(range(len(motion["joints"]))) - joints))


def recompile(files, scratch, fw):
    source, target = scratch/"main.py", scratch/"main.mpy"
    source.write_bytes(files["main.py"])
    receipt = m6_control._compile(source, target)
    data = target.read_bytes()
    require(data == files["main.mpy"] and receipt["compiler_sha256"] == fw["compile"]["compiler_sha256"],
            "从离线源程序重新编译的字节码或编译器与封存记录不一致")
    return receipt


def estimate_deltas(actual, sealed):
    # Identical meshes/settings can differ by a few seconds across PrusaSlicer runs.
    def seconds(duration):
        match = re.fullmatch(r"(?:(\d+)d\s*)?(?:(\d+)h\s*)?(?:(\d+)m\s*)?(?:(\d+)s)?", duration)
        require(match and duration, "无法解析试切时长 " + duration)
        return sum(int(n or 0)*factor for n, factor in zip(match.groups(), (86400, 3600, 60, 1)))
    original = seconds(sealed["duration"])
    delta_s = seconds(actual["duration"]) - original
    delta_g = actual["filament_g"] - sealed["filament_g"]
    return dict(delta_s=delta_s, delta_g=delta_g, tolerance_s=max(5, original*0.001),
                tolerance_g=max(0.02, sealed["filament_g"]*0.0005))


def print_geometry(blob, item, inventory, measured):
    """Undo bed orientation, then place the exact printed triangles in the STEP frame."""
    import numpy as np
    dtype = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("att", "<u2")])
    mesh = np.frombuffer(blob, dtype=dtype, offset=84).copy()
    up = item["up"]
    k = "XYZ".index(up[1])
    order = [(k+1)%3, (k+2)%3, k]
    signs = [1, 1, 1] if up[0] == "+" else [1, -1, -1]
    require(order == item["axis_order"] and signs == item["axis_sign"], "切片方向与打印记录矛盾")
    for field in ("n", "v"):
        mesh[field] = (mesh[field]*signs)[..., np.argsort(order)]
    require(digest(blob[:84]+mesh.tobytes()) == item["source_sha256"], "反向旋转后与源 STL 不一致")
    faces = mesh["v"].astype(float)
    a, b, c = (faces - faces[0, 0]).transpose(1, 0, 2)
    volume = float(np.einsum("ij,ij->", a, np.cross(b, c))) / 6
    ref = measured["volume_mm3"]
    require(volume > 0 and abs(volume-ref) <= max(1e-6, ref*0.03), "打印 STL 与 STEP 的实体体积不一致")
    points = faces.reshape(-1, 3)
    for axis, degrees in enumerate(inventory["rotation_deg"]):
        if degrees:
            u, v = (axis+1)%3, (axis+2)%3
            theta = math.radians(degrees)
            co, sn = math.cos(theta), math.sin(theta)
            points[:, [u,v]] = points[:, [u,v]] @ np.array([[co, sn], [-sn, co]])
    points += inventory["offset_mm"]
    error = float(np.max(np.abs(np.r_[points.min(0), points.max(0)] - measured["bounds_mm"])))
    require(error <= 0.1, f"打印 STL 还原到装配坐标后相对 STEP 包络偏差 {error:g} mm")
    return dict(print_stl_volume_mm3=volume, print_max_box_error_mm=error)


def reslice(files, scratch, systems, book, geometry, release):
    results = []
    inventory = trial.index(book["inventory"], "part")
    rows = [(pid, item, item["print_stl"]) for pid, item in systems["prints"].items()]
    require(rows, "没有整件打印文件")
    rows.extend((row["part"], row, row["file"]) for row in book.get("fit_samples", {}).get("rows", []))
    for i, (pid, item, key) in enumerate(rows):
        folder = scratch / str(i)
        folder.mkdir()
        stl = folder / "input.stl"
        stl.write_bytes(files[key])
        receipt = printability.preflight_stl(stl, folder, material=item["material"])
        sealed_name = key.rsplit("/", 1)[0] + "/print-preflight.json"
        require(sealed_name == (item.get("report") or item["receipt"]), "封存切片回执路径错误 " + key)
        sealed = json.loads(trial.m6_trial._read(release, sealed_name))
        sliced = receipt["slicing"]
        est = sliced["estimates"]
        diff = estimate_deltas(est, item["estimates"])
        require(receipt["stl_sha256"] == item["stl_sha256"] and receipt["manifold"] and
                all(receipt[k] == sealed[k] for k in ("settings", "stl_sha256", "engine", "version")) and
                sliced["object_layers"] == sealed["slicing"]["object_layers"] > 0 and
                sliced["support_layers"] == item["support_layers"] and est["filament_g"] > 0 and
                abs(diff["delta_s"]) <= diff["tolerance_s"] and abs(diff["delta_g"]) <= diff["tolerance_g"],
                f"{key} 试切结果、层数或配置与封存记录不同，估算偏差 {diff}")
        if "print_stl" in item:
            require(sliced["object_layers"] == item["object_layers"] and
                    near(receipt["dimensions_mm"], item["dimensions_mm"]), "打印尺寸或层数不一致 " + pid)
            require(re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,47}", pid) and item["source_stl"] == pid+".stl",
                    "源 STL 文件标识异常")
            trial.m6_trial._read(release, pid+".stl", expected=item["source_sha256"])
            try:
                geometry[pid].update(print_geometry(files[key], item, inventory[pid], geometry[pid]))
            except ValueError as exc:
                raise ValueError(f"{pid} {exc}") from exc
        results.append(dict(file=key, sha256=receipt["stl_sha256"], engine=receipt["engine"],
                            version=receipt["version"], material=item["material"], layers=sliced["object_layers"],
                            support_layers=sliced["support_layers"], **est, **diff))
    return results


def verify(project):
    result = dict(project=project.name, status="failed", failures={}, independent={},
                  limits="仅检查正式数字版本。未执行项目代码或浏览器脚本，未联网核实商品、烧录、连接硬件或验收实物。运动抽查不证明连续避让。")
    errors, evidence = result["failures"], result["independent"]
    def run(name, func, *args):
        try:
            evidence[name] = func(*args)
        except Exception as exc:
            errors[name] = f"{type(exc).__name__} {exc}"
    try:
        store = trial.ReadStore(project)
        initial = store.path.read_bytes()
        state = store.read()
        result["revision"] = state["revision"]
        result["frozen"] = trial.audit(project, "release")
        folder = store.folder(state)
        report = json.loads(trial.m6_trial._read(folder, "engineering.json"))
        book = json.loads(trial.m6_trial._read(folder, "workshop.json"))
        files = trial.archive(folder, report)
        require(report["trial"]["sha256"] == result["frozen"]["package"]["sha256"], "试制包发生变更")
        result["request"] = report["requirements"][0]["text"]
        result["pending"] = dict(engineering=[row["id"] for row in report["checks"] if row["status"] != "pass"],
                                 procurement=[{k: r.get(k) for k in ("line", "part", "name", "status", "decision")}
                                              for r in book["buy"] if r["status"] != "self_supplied"
                                              and (not r.get("variant") or r["status"] == "pending")],
                                 hardware=book["physical_status"])
        needed = {"assembly.step", "motion.json", "wiring.json", "main.py", "main.mpy", "preview.html",
                  "purchase.csv", "workshop.md", "workshop.json"}
        require(not needed - files.keys(), "机电交付缺文件 " + ", ".join(sorted(needed-files.keys())))
        require(any(c["id"] == "motion/travel" and c["status"] == "pass" for c in report["checks"]),
                "未找到通过的相对运动干涉检查")
        systems = report["systems"]
        motion = json.loads(files["motion.json"])
        fw = systems["firmware"]
        require(fw["motion_assembly_sha256"] == motion["assembly_sha256"] == digest(files["assembly.step"])
                and fw["motion_spec_sha256"] == m1_rules.digest(report["design"]["motion"])
                and systems["spec_sha256"] == m1_rules.digest(report["design"]["systems"]),
                "控制、机电或总装引用的设计摘要与本版不符")
        view = cad_viewer.extract(files["preview.html"].decode().replace("\r\n", "\n"), report["design"])
        run("guidance", check_guidance, report, book, files["workshop.md"].decode())
        run("animation", motion_evidence, motion, view)
        run("wiring", check_wires, json.loads(files["wiring.json"]), fw, motion["spec"], files["main.py"])
        with TemporaryDirectory(prefix="p2-kit-") as temp:
            scratch = Path(temp)
            path = scratch / "assembly.step"
            path.write_bytes(files["assembly.step"])
            run("compile", recompile, files, scratch, fw)
            try:
                world, geometry = read_step(path, report, book, view)
                evidence["geometry"] = geometry
            except Exception as exc:
                errors["geometry"] = f"{type(exc).__name__} {exc}"
            else:
                if "animation" in evidence:
                    run("motion", probe_motion, world, motion, evidence["animation"]["probe_frames"])
                run("slices", reslice, files, scratch, systems, book, geometry, folder)
        require(store.verify(state)["ok"] and store.path.read_bytes() == initial and
                not (store.meta/"publishing.json").exists(), "验收期间项目已变更，结果作废")
        if not errors:
            result["status"] = "digital_pass"
    except Exception as exc:
        if isinstance(exc, trial.Unavailable):
            result["status"] = "unavailable"
        errors["release"] = f"{type(exc).__name__} {exc}"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    project, out = args.project.resolve(), args.out.resolve()
    if out.is_relative_to(project) or out.suffix.lower() != ".json" or (out.exists() and out.stat().st_nlink > 1):
        parser.error("报告必须是项目外的独立 JSON 文件")
    result = verify(project)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({k:result[k] for k in ("project", "status", "failures")}, ensure_ascii=False))
    return {"digital_pass":0, "unavailable":2, "failed":1}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
