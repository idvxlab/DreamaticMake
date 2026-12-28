"""Exercise the normal offline recheck and packet export on disposable copies.

Usage: python evaluations/reserve-recheck.py NEW_EVIDENCE_DIR PROJECT [PROJECT ...]
Copy the current release, its appearance references and local state. Never invoke a planner.
"""
import json
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path
from shutil import copytree
from time import monotonic
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zhizao import m1, m1_motion_lock, m6_reserve_guidance, m6_workshop, visual_input
from zhizao.m1_store import Store


def no_planner(*args, **kwargs):
    raise AssertionError("offline verification must not request a planner")


def verify(source, output, *, expected_task=None):
    started = monotonic()
    state_path = source / ".m1/state.json"
    previous = state_path.read_bytes()
    state = json.loads(previous)
    revision = state["revision"]
    if not revision or state.get("work") or state.get("active") != state["history"][-1]["path"]:
        raise ValueError("需要没有进行中任务的已发布工程")
    folder = (source / state["active"]).resolve()
    if folder.parent != source / "deliveries" or not folder.is_dir():
        raise ValueError("交付目录不在工程中")
    project = output / source.name
    project.mkdir()
    (project / ".m1").mkdir()
    (project / ".m1/state.json").write_bytes(previous)
    copytree(folder, project / state["active"], symlinks=True)
    store = Store(project)
    before = m1.current(store, store.read())
    policy = dict(regenerate=True, revision=revision, requests=[])
    visual_input.inherit_preservation(policy, before)
    references = {lock["revision"] for lock in before["design"].get("visual", {}).get("locks", [])}
    if policy.get("appearance_preservation"):
        references.add(policy["appearance_preservation"]["revision"])
    motion=m1_motion_lock._baseline(policy,before)
    baselines=references|({motion} if motion else set())
    for rev in sorted(baselines - {revision}):
        if not 1 <= rev < revision:
            raise ValueError("外观或运动基准版本不在有效范围内")
        relative = state["history"][rev - 1]["path"]
        baseline = (source / relative).resolve()
        if baseline.parent != source / "deliveries":
            raise ValueError("外观基准目录不在工程中")
        copytree(baseline, project / relative, symlinks=True)
    result = m1.execute(project, "recheck", expected=revision, request_id=f"reserve-recheck-r{revision}", planner=no_planner)
    if expected_task:
        current = store.read()
        work = current.get("work") or {}
        tasks = work.get("integration",{}).get("design_tasks",[])
        if (result["status"]!="blocked" or current["revision"]!=revision or current["active"]!=state["active"]
                or work.get("ready") or not any(t["id"].startswith(expected_task) for t in tasks)
                or not store.verify(current)["ok"] or previous!=state_path.read_bytes()
                or work.get("metrics",{}).get("calls")!=0):
            raise AssertionError((result["status"],result.get("message"),tasks))
        return dict(project=source.name,base=revision,revision=revision,retained=True,status="blocked",
                    model_calls=0,seconds=round(monotonic()-started,3),tasks=tasks)
    if result["status"] != "published" or result["revision"] != revision + 1:
        raise AssertionError((result["status"], result.get("message")))
    current = store.read()
    report = m1.current(store, current)
    if (before.get("motion_preservation",{}).get("status")=="pass"
            and report.get("motion_preservation",{}).get("status")!="pass"):
        raise AssertionError("缺失原本通过的运动保留证据")
    dest = store.folder(current)
    integration = report["integration"]
    visible = m1.view(store, current)["integration"]["reserve_checks"]
    rows = integration["reserve_checks"]
    if not rows or integration["gaps"] or before["design"] != report["design"]:
        raise AssertionError("incomplete or changed design")
    assembly = (folder / "assembly.step").read_bytes()
    if ((dest / "assembly.step").read_bytes() != assembly
            or sha256(assembly).hexdigest() != integration["reserve_assembly_sha256"]):
        raise AssertionError("source geometry changed")
    with ZipFile(dest / "trial.zip") as package:
        installation = json.loads(package.read("workshop.json"))["installation"]
        guide = package.read("workshop.md").decode("utf-8")
        if (installation["reserve_checks"] != visible or visible != m6_reserve_guidance.records(report)
                or package.read("assembly.step") != assembly
                or not all(m6_workshop._md(row["note"]) in guide for row in installation["reserve_checks"])):
            raise AssertionError("operator packet differs from the checked report")
    if previous != state_path.read_bytes() or not store.verify(current)["ok"]:
        raise AssertionError("project state changed or copy failed integrity check")
    return dict(project=source.name, base=revision, revision=current["revision"],
                seconds=round(monotonic()-started, 3), model_calls=0, unchanged_assembly=True,
                appearance_baselines=sorted(references),motion_baseline=motion,
                rows=rows, checks=Counter(c["status"] for c in report["checks"]), physical=integration["physical"],
                package=str((dest / "trial.zip").relative_to(output)))


def main(output, *sources):
    output = Path(output).resolve()
    projects = [Path(p).resolve() for p in sources]
    if not projects or any(p == output or p in output.parents for p in projects):
        raise ValueError("请指定独立的新验收目录及项目目录")
    output.mkdir(parents=True)
    results = []
    for project in projects:
        row = verify(project, output)
        results.append(row)
        (output / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(row["project"], row["revision"], row["seconds"], row["package"], flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
