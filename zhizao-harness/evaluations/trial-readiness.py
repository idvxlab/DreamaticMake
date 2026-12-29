"""Read an existing M1 project. No planner, CAD execution, extraction or publication.

python -B -X utf8 evaluations/trial-readiness.py PROJECT [--scope auto|release|candidate]
Exit 0 means the frozen digital evidence is consistent, never that hardware passed.
Exit 2 means no downloadable target. Exit 1 means a failed or incomplete audit.
"""
import argparse
import csv
from collections import Counter
from contextlib import closing
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import sqlite3
import sys
from unittest.mock import patch
from zipfile import BadZipFile, ZipFile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zhizao import (assembly_entry, cad_viewer, kinematics, m1, m1_integration, m1_trial_log,
                    m2_interfaces, m2_research, m2_resources,
                    m6_assembly, m6_control, m6_drive_load, m6_filament, m6_stock_cuts, m6_trial, m6_workshop)
from zhizao.m1_store import Store, _check


class Unavailable(ValueError):
    pass


class ReadStore(Store):
    """Use the normal validation and hash readers without any directory creation."""
    def __init__(self, project):
        self.base = project
        self.meta = project / ".m1"
        self.path = self.meta / "state.json"
        _check(self.base, directory=True)
        _check(self.meta, directory=True)
        _check(self.path)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


def index(rows, key):
    result = {row[key]: row for row in rows}
    require(len(result) == len(rows), f"重复的 {key}")
    return result


def cache_head(root, url):
    """Same lookup as m2_research._head, without creating or migrating the library."""
    path = root / "evidence.sqlite3"
    if not path.exists():
        return None
    _check(root, directory=True)
    _check(path)
    if any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-journal")):
        raise Unavailable("资料库存在活动日志，无法确认只读快照。")
    def identity():
        info = path.stat()
        return info.st_ino, info.st_mtime_ns, info.st_size
    before = identity()
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        row = db.execute("SELECT version,seen,raw,reason FROM latest LEFT JOIN failures USING(url) WHERE url=?",
                         (url,)).fetchone()
    require(before == identity(), "读取期间资料库已变更")
    return row


def choose(store, state, mode):
    work = state.get("work") or {}
    if ((work.get("status") or state.get("last_status")) in ("running", "changed", "error")
            or (state.get("purchase_job") or {}).get("status") == "running"
            or (store.meta / "publishing.json").exists()):
        raise Unavailable("工程正在执行、尚未完成发布或状态异常，暂不提供试制包。")
    release = m1.current(store, state)  # Verify the full release against the manifest digest in history.
    candidate = m1.candidate_view(store, state) if mode != "release" and work.get("ready") else None
    if candidate and not candidate["previous"] and candidate.get("trial", {}).get("available"):
        folder, report = m1.checked_candidate(store, state)
        require(candidate["id"] == work["ready"]["id"] == folder.name and candidate["trial"] == report["trial"],
                "候选和已检查快照不一致")
        return "candidate", folder, report
    if mode == "candidate":
        raise Unavailable("当前没有可下载的已检查候选，旧稿或待复查草稿不可代替。")
    if not release.get("trial", {}).get("available"):
        raise Unavailable("当前版本没有可下载的试制包。")
    folder = store.folder(state)
    manifest = json.loads((folder / "manifest.json").read_bytes())
    require(manifest["revision"] == state["revision"] and manifest["hashes"]["trial.zip"] == release["trial"]["sha256"],
            "发布清单与试制包摘要不一致")
    return "release", folder, release


def archive(folder, report):
    trial = report["trial"]
    require(trial["available"] is True and trial["filename"] == "trial.zip" and
            trial["revision"] == report["revision"] == trial["base"] + 1 == report["base"] + 1,
            "试制版本或文件名不一致")
    blob = m6_trial._read(folder, "trial.zip", expected=trial["sha256"])
    require(len(blob) == trial["size"], "试制包字节数不一致")
    with ZipFile(BytesIO(blob)) as z:
        names = z.namelist()
        require(len(set(n.casefold() for n in names)) == len(names) and sorted(names) == sorted(trial["files"]),
                "ZIP 文件名重复或与试制包清单不一致")
        require(all(not n.startswith("/") and "\\" not in n and ":" not in n and
                    not {"", "..", "."}.intersection(n.split("/")) for n in names)
                and sum(f.file_size for f in z.infolist()) <= m6_trial._LIMIT, "ZIP 路径或展开体积异常")
        files = {n: z.read(n) for n in names}  # CRC is checked while reading, with no extraction.
    checks = json.loads(files["checksums.json"])
    require(checks["revision"] == report["revision"] and checks["sha256"] ==
            {k: digest(v) for k, v in files.items() if k != "checksums.json"}, "包内逐文件摘要不一致")
    for name in ("assembly.step", "main.py", "main.mpy"):
        if name in files:
            require(files[name] == m6_trial._read(folder, name), name + " 与本版源文件不一致")
    return files


def materials(state, scope, report, book, files, folder):
    items = book["buy"]
    def rows(data):
        return list(csv.DictReader(StringIO(data.decode("utf-8-sig"), newline=""), strict=True))
    actual, reference = rows(files["purchase.csv"]), rows(m6_trial._bill(items))
    require(len(actual) == len(items) and [b["line"] for b in items] == list(range(1, len(items) + 1)),
            "采购 CSV 与手册行数或行序不一致")
    wording = []
    for n, (a, ref, source) in enumerate(zip(actual, reference, items), 1):
        # Current prose templates may have changed since a release was sealed.
        # Neither a regenerated sentence nor a title is an independent dimension.
        different = {k for k in a.keys() | ref.keys() if a.get(k) != ref.get(k)}
        if different:
            require(different <= {"选购条件", "设计说明（按实际款式复核）"} and
                    all(text in a["选购条件"] for text in source.get("criteria", [])) and
                    all(source.get(k, "") in a["设计说明（按实际款式复核）"] for k in ("stock_fit_note", "processing_note")),
                    f"采购 CSV 第 {n} 行与手册数据不一致")
            wording.append(n)
    bill = report["integration"].get("bill_hash")
    order = state.get("purchase") or {}
    matched = (order.get("revision") == state["revision"] and
               bill == m1_integration._bill_hash(order.get("items", [])))
    # A later standalone search may legitimately have replaced the live order.
    raw = (state["work"].get("source_items", []) if scope == "candidate"
           else order["items"] if matched else None)
    if raw is not None:
        require(bill == m1_integration._bill_hash(raw) and len(raw) == len(items), "设计 BOM 摘要未对应本版清单")
        for b, src in zip(items, raw):
            require((b["part"], b["name"], b["needed"]) ==
                    (src.get("part", ""), m6_workshop._plain(src["name"]), m6_workshop._plain(src.get("quantity") or "待核量")),
                    f"清单第 {b['line']} 行的零件、名称或用量不符")
    inv = index(book["inventory"], "part")
    m6_stock_cuts.verify(report, book)
    inventory = m6_workshop._inventory(report, items)
    cuts = m6_stock_cuts.derive(report, items)
    if cuts:
        m6_stock_cuts.assign(cuts, inventory, [dict(row) for row in items])
        for group in cuts:
            n = group["line"]
            require(items[n-1]["cut_note"].rstrip("。") in actual[n-1]["选购条件"],
                    f"采购 CSV 第 {n} 行缺少本版裁切净用量")
    require(book["inventory"] == inventory, "设计、实测包络、供货方式与制造清单不同")
    systems = report.get("systems", {})
    prints = systems.get("prints", {})
    require(set(prints) == {key for key, part in inv.items() if part["source"] == "print"}, "打印件集合不一致")
    for key, part in prints.items():
        name = f"print/{key}/print.stl"
        require(part["slice_status"] == "pass" and part["print_stl"] == name and
                digest(files[name]) == part["stl_sha256"] and files[name] == m6_trial._read(folder, name),
                "整件打印文件或试切未对应 " + key)
        m6_filament.verify(folder, key, part, inv[key]["print"], m6_trial._read)
    m6_drive_load.verify(folder, report)
    if systems.get("drive_load"):
        load = systems["drive_load"]
        require(json.loads(files["workshop.json"])["drive_load"]==load and
                "\n".join(m6_drive_load.guide(load)).strip() in files["workshop.md"].decode("utf-8").replace("\r\n","\n"),
                "试制包的舵机初筛分项、手册和工程版不一致")
    require(book.get("fit_samples", {}) == report.get("fit_samples", {}), "试样与检查记录不同")
    samples = {}
    m6_trial._samples(folder, report, book, samples.__setitem__)
    for name, data in samples.items():
        require(files[name] == data, "试样与对应打印回执不同 " + name)
    require({k for k in files if k.endswith(".stl")} == set(samples) | {p["print_stl"] for p in prints.values()},
            "试样或整件 STL 缺失或重复")
    direct = {b["part"] for b in items if b["part"]}
    return dict(order_relation="matched" if matched else "different_or_unavailable" if items else "no_bill",
                lines=len(items), current_csv_wording_differs=wording,
                decisions=Counter(b["status"] for b in items), printed=len(prints),
                samples=len(samples), sources=Counter(p["source"] for p in inv.values()),
                unmodeled=[k for k, p in inv.items() if not p["modeled"]],
                no_direct_or_bundled_row=[k for k, p in inv.items() if p["source"] == "buy" and
                                          k not in direct and p.get("included_with") not in direct],
                processed_lines=[b["line"] for b in items if b.get("processing_note")])


def assembly(report, book, files, checks):
    design = report["design"]
    ids = sorted(index(design["parts"], "id"))
    require(ids == sorted(report["measurements"]["parts"]) == sorted(checks["solids"]["parts"])
            and checks["solids"]["status"] == "pass", "设计零件与 STEP 反读记录不同")
    def structural(rows, prose):
        return [{k: v for k, v in row.items() if k not in prose} for row in rows]
    instructions = m6_workshop._assembly(report, checks)
    require(structural(book["assembly"], {"action"}) == structural(instructions, {"action"}),
            "装配配合、路径与检查记录不同")
    for row in book["assembly"]:
        require(row["check"] in checks and row["status"] != "fail", "未找到有效装配检查 " + row["check"])
    motion = report.get("motion") or {}
    seq = motion.get("sequence", {})
    require(seq == book.get("sequence", {}), "手册装入顺序与运动记录不同")
    if motion:
        packed = json.loads(files["motion.json"])
        require(motion["source_sha256"] == packed["assembly_sha256"] == book["assembly_sha256"] and
                motion["spec"] == design["motion"] and packed["revision"] == report["revision"] and
                packed["spec"] == {k: v for k, v in motion["spec"].items() if k != "assumptions"} and
                packed["timeline"] == motion["timeline"] and packed["sequence"] == seq, "运动、STEP 或轨迹不一致")
    paths = index(seq.get("paths", []), "id")
    declared = {prefix + str(n): p for prefix, key in (("insert", "insertions"), ("tool", "tools"))
                for n, p in enumerate((design.get("motion") or {}).get(key, []))}
    require(set(declared) == set(paths), "装入或工具路径与设计声明不同")
    for key, spec in declared.items():
        require(all(spec.get(field) == paths[key].get(field) for field in ("part", "from", "against"))
                and checks["motion/" + key]["status"] == "pass", "装入或工具证据未对应 " + key)
    references, partial = [], []
    if seq:
        require(seq["status"] == "ordered" and checks["motion/sequence"]["status"] == "pass", "无有效装配顺序")
        rebuilt = kinematics._assembly_order(ids, seq["paths"])
        actual = [seq, *seq.get("subassemblies", [])]
        expected = [rebuilt, *rebuilt.get("subassemblies", [])]
        require(len(actual) == len(expected), "预装组数量不同")
        for section, proof in zip(actual, expected):
            stripped = [{k: v for k, v in step.items() if k != "entry"} for step in section["steps"]]
            require(stripped == proof["steps"], "按已声明的遮挡和先决条件推导出的装入顺序不一致")
            for step in section["steps"]:
                keys = step["paths"]
                if not keys:
                    references.append(step["part"])
                if "entry" in step:
                    if step["entry"]["status"] == "extended":
                        moving = {paths[k]["part"] for k in keys}
                        require(assembly_entry.checked_start(motion, step, moving, paths[keys[0]]["from"]),
                                "外部装入通道的证据不符合该步骤")
                    else:
                        partial.extend(keys)
    walk = book.get("walkthrough") or {}
    preview = cad_viewer.extract(files["preview.html"].decode("utf-8").replace("\r\n", "\n"), design)
    require((preview.get("walkthrough") or {}) == walk, "三维试装引导与封存手册不同")
    plan = m6_assembly.plan(book, report)
    require(structural(walk.get("steps", []), {"title", "action", "notes"}) ==
            structural(plan.get("steps", []), {"title", "action", "notes"}) and
            (not walk or (walk["revision"], walk["assembly_sha256"]) == (book["revision"], book["assembly_sha256"])),
            "三维试装次序、定位或工具步骤与本版设计不同")
    groups = book.get("fasteners", {}).get("groups", [])
    require(book.get("fasteners", {}) == report.get("systems", {}).get("fasteners", {}), "紧固件记录不一致")
    for group in groups:
        mate = design["mates"][group["mate"]]
        require(all(group[k] == mate[k] for k in ("a", "b", "axis", "count")), "孔组未对应设计配合")
        if group.get("line"):
            require(1 <= group["line"] <= len(book["buy"]) and not group.get("errors"), "紧固件行号或孔组异常")
    return dict(parts=len(ids), mates=Counter(m["kind"] for m in design.get("mates", [])),
                assembly_checks=Counter(row["status"] for row in book["assembly"]),
                fasteners=Counter(g["status"] for g in groups), sequence=seq.get("status", "not_declared"),
                insertions=sum(k.startswith("insert") for k in paths), tools=sum(k.startswith("tool") for k in paths),
                subassemblies=len(seq.get("subassemblies", [])), reference_only=references,
                partial_entry=partial, walkthrough=len(walk.get("steps", [])), timeline=len(motion.get("timeline", [])),
                pending_motion=[c["id"] for c in motion.get("checks", []) if c["status"] == "pending"],
                current_guide_wording_differs=walk != plan or instructions != book["assembly"])


def controls(report, book, files):
    systems = report.get("systems", {})
    circuit, fw = systems.get("circuit"), systems.get("firmware")
    require(bool(circuit) == ("wiring.json" in files) and bool(fw) == ("main.py" in files) == ("main.mpy" in files),
            "程序或接线文件与本版系统声明不一致")
    if circuit:
        wires = json.loads(files["wiring.json"])
        require(wires["revision"] == report["revision"] and wires["signals"] == (fw or {}).get("signals", []) and
                all(wires.get(k) == circuit.get(k) for k in
                    ("wires", "wire_plan", "wire_lengths", "connection", "isolation", "commissioning")),
                "接线、信号或隔离与本版工程记录不一致")
        require(set(wires["components"]) == set(circuit["components"]), "电气元件不一致")
        for pid, comp in wires["components"].items():
            require(comp["terminals"] == circuit["components"][pid]["terminals"] and
                    all(circuit["components"][pid].get(k) == v for k, v in comp.items()), "端子或电气参数不一致 " + pid)
        for wire in wires["wires"]:
            for pin in (wire["from"], wire["to"]):
                pid, port = pin.split(".")
                require(port in wires["components"][pid]["terminals"], "未定义的接线端 " + pin)
    if fw:
        require(circuit and fw["generated"] and fw["compile"]["status"] == "pass" and
                digest(files["main.py"]) == fw["source_sha256"] and digest(files["main.mpy"]) == fw["compile"]["sha256"]
                and fw["uploaded"] is False and fw["tested_on_board"] is False and
                all(fw.get(k) == v for k, v in book["firmware"].items()), "程序、编译记录或实机标记异常")
        m6_control.verify_deployment(fw, files["main.py"], files["workshop.md"].decode("utf-8"))
        if fw.get("calibration", {}).get("offline_button"):
            for channel in fw["calibration"]["channels"]:
                pin = channel["pin"]
                require(files[f"calibration/GPIO{pin}/main.py"] == m6_control.calibration_copy(files["main.py"], fw, pin),
                        "离线校准程序与正式程序不一致")
    return dict(wires=len((circuit or {}).get("wires", [])), signals=len((fw or {}).get("signals", [])),
                compile=(fw or {}).get("compile", {}).get("status"), virtual_io=(fw or {}).get("virtual_io", {}).get("status"),
                uploaded=(fw or {}).get("uploaded"), tested_on_board=(fw or {}).get("tested_on_board"))


def audit(project, mode):
    store = ReadStore(project)
    initial = store.path.read_bytes()
    state = store.read()
    # The regular fresh-document reader opens a writable SQLite connection even
    # on a cache miss. Change only the storage adapters for this CLI invocation.
    library = Path(os.environ.get("ZHIZAO_LIBRARY") or m2_resources.ROOT / ".runs/resources")
    with patch.object(m2_interfaces, "library", lambda: library), patch.object(m2_research, "_head", cache_head):
        scope, folder, report = choose(store, state, mode)
    rev = state["revision"] + int(scope == "candidate")
    book = json.loads(m6_trial._read(folder, "workshop.json"))
    for data in (book, report, report["integration"]):
        require((data["project"], data["revision"]) == (project.name, rev), "项目或版本不一致")
    for key in ("design", "integration", "systems", "motion"):
        if report.get(key):
            require(json.loads(m6_trial._read(folder, key + ".json")) == report[key], key + " 与本版报告不同")
    checks = index(report["checks"], "id")
    require(not m1.failures(report) and not report.get("assembly_tasks") and not report["integration"].get("gaps")
            and not report["integration"].get("design_tasks"), "本版仍有未解决的数字工程问题")
    files = archive(folder, report)
    packed = json.loads(files["workshop.json"])
    require(book["assembly_sha256"] == digest(files["assembly.step"]) and
            book["status"] == "pending" and book["physical_status"] == "untested" and
            all(packed.get(k) == book.get(k) for k in ("revision", "assembly_sha256", "inventory", "assembly", "tests",
                "status", "physical_status", "sequence", "walkthrough", "fasteners", "open_checks", "blockers")),
            "手册、装配模型或实物待验状态不一致")
    samples = [{k: v for k, v in sample.items() if k not in ("receipt", "receipt_sha256")}
               for sample in book.get("fit_samples", {}).get("rows", [])]
    require(samples == packed.get("fit_samples", []) and
            (packed.get("filament") or {}) == (book.get("filament") or {}), "包内试样或打印用料记录与手册不同")
    if "preview_sha256" in report["workshop"]:
        require(digest(m6_trial._read(folder, "preview.html")) == report["workshop"]["preview_sha256"],
                "预览文件与手册所引用版本不同")
    guide = m6_trial._read(folder, "workshop.md")
    require(digest(guide) == report["workshop"]["guide_sha256"] and
            guide.decode().replace("逐件记录见 workshop.json，完整检查值见 engineering.json。", "逐件待验记录见 workshop.json。")
            == files["workshop.md"].decode(), "包内手册未对应当前版本")
    require("未验收实物" in files["00-试制须知.txt"].decode("utf-8-sig"), "试制须知缺少实物未验提示")
    tests = index(book["tests"], "id")
    require([(t["id"], t["parts"]) for t in tests.values()] ==
            [(t["id"], t["parts"]) for t in m6_workshop._bench(report)] and
            all(t["status"] == "untested" and t["criterion"] for t in tests.values()), "实物试验项目或待验标记不一致")
    require(Counter(c["id"] for c in book["open_checks"]) ==
            Counter(k for k, c in checks.items() if c["status"] != "pass"), "手册待核项目与工程报告不一致")
    results = m1_trial_log.summary(state) if scope == "release" else {}
    summary = dict(project=project.name, scope=scope, revision=rev, candidate=folder.name if scope == "candidate" else None,
                   package=dict(sha256=report["trial"]["sha256"], files=len(files), bytes=report["trial"]["size"]),
                   checks=Counter(c["status"] for c in checks.values()),
                   materials=materials(state, scope, report, book, files, folder),
                   assembly=assembly(report, book, files, checks), controls=controls(report, book, files),
                   physical=dict(package_status=book["physical_status"], required=list(tests),
                                 recorded={k: v["outcome"] for k, v in results.items()},
                                 not_passed=[k for k in tests if results.get(k, {}).get("outcome") != "pass"],
                                 blockers=book["blockers"]))
    if scope == "candidate":
        pinfile = store.meta / "bindings.json"
        pins = {}
        if pinfile.exists():
            _check(pinfile)
            pins = json.loads(pinfile.read_bytes())
        require(pins == (state["work"].get("built_pins") or {}) and
                m1.footprint(folder) == state["work"]["ready"]["digest"], "候选或其接口已变化")
    else:
        require(store.verify(state)["ok"], "检查期间正式版本内容发生变化")
    require(store.path.read_bytes() == initial and not (store.meta / "publishing.json").exists(),
            "检查期间工程已改变，结果作废")
    return dict(status="digital_evidence_consistent", **summary,
                limits="仅核对已封存的数字证据，未重算几何、运行程序、查价、采购或验收实物。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--scope", choices=("auto", "release", "candidate"), default="auto")
    args = parser.parse_args()
    try:
        result = audit(args.project.absolute(), args.scope)
    except (ValueError, OSError, KeyError, IndexError, TypeError, AttributeError, RuntimeError,
            BadZipFile, csv.Error, sqlite3.Error) as exc:
        unavailable = isinstance(exc, Unavailable)
        print(json.dumps(dict(status="unavailable" if unavailable else "audit_failed", reason=str(exc)), ensure_ascii=False))
        sys.exit(2 if unavailable else 1)
    print(json.dumps(result, ensure_ascii=False, indent=2))
