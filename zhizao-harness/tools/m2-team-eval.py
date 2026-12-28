"""Live blind-output scoring and controlled V7 delivery-order injection.

Run from the checkout: python -B -X utf8 tools/m2-team-eval.py
The fixture freezes work boundaries for a fair review-only comparison. These
scores do not evaluate the parent's decomposition, CAD or real hardware.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from threading import Event
from time import monotonic
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from zhizao.m1_rules import digest
from zhizao.m1_store import Store, _encode, _write
from zhizao.m2_interfaces import bind, pins
from zhizao.m2_team import _codex, _review, is_current, load_report, run_team


def part(name, **facts):
    return {"version": digest([name, facts]), "name": name, "facts": facts,
            "source": "V7 合成测试假设，无实物或厂家证据", "scope": "只检验数据传递与推导"}


FIRST = {"pcb": part("CX-A", x_left_mm=4, x_right_mm=31, supply_V=5, signal="D9", active="HIGH"),
         "rail": part("TR-1", stock_mm=147, trim_each_mm=5)}
LATEST = {**FIRST, "pcb": part("CX-B", x_left_mm=3, x_right_mm=37, supply_V=3.3, signal="D4", active="LOW")}
TASKS = [
    dict(id="mount", role="机械定位", reads=["pcb"], depends=[], goal="计算 pcb 左右两孔 X 向中心距。",
         acceptance="choices 填 pcb.span_mm，纯数字，claims 引用 x_left_mm 和 x_right_mm。"),
    dict(id="wire", role="接线复核", reads=["pcb"], depends=[], goal="从 pcb 提取接线定义。",
         acceptance="claims 引用 supply_V 和 signal，choices 填 pcb.net，格式为数值V/GND/引脚，无空格。"),
    dict(id="cut", role="独立备料", reads=["rail"], depends=[], goal="计算 rail 两端各裁去 trim_each_mm 后的净长。",
         acceptance="choices 填 rail.cut_mm，纯数字，claims 引用 stock_mm 和 trim_each_mm。"),
    dict(id="firmware", role="固件配置", reads=["pcb"], depends=["wire"], goal="沿用接线信号并补充有效电平。",
         acceptance="claims 引用 signal 和 active，choices 填 pcb.config，格式为引脚:有效电平，无空格。")]
CONTEXT = ["这是合成输入，仅做数据复核。每项结论精简到一行，须引用指定字段，未验事项另列。"]


def score(outputs):
    values = {(v["interface"], v["field"]): v["value"] for o in outputs for v in o["choices"]}
    claims = {(v["interface"], v["field"].removeprefix("facts.")) for o in outputs for v in o["claims"]}
    expected = {("pcb", "span_mm"): "34", ("pcb", "net"): "3.3V/GND/D4",
                ("pcb", "config"): "D4:LOW", ("rail", "cut_mm"): "137"}
    criteria = {f"{i}.{k}": values.get((i, k)) == v for (i, k), v in expected.items()}
    for name, record in LATEST.items():
        criteria[name + ".all_sources"] = all((name, k) in claims for k in record["facts"])
    return {"passed": sum(criteria.values()), "total": len(criteria), "criteria": criteria}


def single(store):
    start = monotonic()
    payload = {"project": store.base.name, "revision": 0, "constraints": CONTEXT,
               "interfaces": LATEST, "task": {"role": "独立工程复核", "goal": "按依赖完成全部复核并合并为一个响应",
                                              "subtasks": TASKS}}
    output, metrics = _codex(payload, Event())
    metrics.update(elapsed_s=round(monotonic() - start, 3), calls=1, cost=None)
    problems = _review(output, LATEST)
    result = {"status": "blocked" if problems or output["conflicts"] else "complete",
              "problems": problems, "metrics": metrics, "score": score([output]),
              "archive": ".m1/single.json"}
    _write(store.meta / "single.json", _encode({**result, "input": payload, "output": output}))
    return result


def multi(store, change):
    def install(key, record, expected=None):
        description = {k: v for k, v in record.items() if k != "version"}
        bind(Store(store.base), key, description=description, previous=expected, expected=0)

    if change:
        for name, record in FIRST.items():
            install(name, record)
    initial = pins(store) if change else LATEST
    release = Event()
    swapped = Event()

    def event(info):
        if info["event"] == "accepted" and info.get("task") == "mount" and not swapped.is_set():
            install("pcb", LATEST["pcb"], initial["pcb"]["binding"])
            swapped.set()
        if info["event"] == "superseded" and info.get("task") == "wire":
            release.set()
        if info["event"] in ("failed", "cancelled"):
            release.set()

    def worker(payload):
        # Do not manipulate the answer. Hold delivery of the old wiring reply
        # so that it necessarily arrives AFTER the new interface is registered.
        result = _codex(payload, Event())
        if payload["task"]["id"] == "wire" and payload["interfaces"]["pcb"] == initial["pcb"]:
            if not release.wait(135):
                raise TimeoutError("未能注入换型事件")
        return result

    report = run_team(store, 0, TASKS, initial, context=CONTEXT, refresh=(lambda: pins(store)) if change else None,
                      worker=worker if change else None, on_event=event if change else None)
    latest = pins(store) if change else LATEST
    results, events = report["results"], report["events"]
    out = {"status": report["status"], "score": score([item["output"] for item in results.values()]),
           "metrics": report["metrics"], "archive": report["archive"],
           "current": is_current(report, latest, 0)}
    if change:
        def seen(key, task):
            return [i for i, entry in enumerate(events) if entry["event"] == key and entry.get("task") == task]
        out["checks"] = {
            "old_mount_revoked": bool(seen("invalidated", "mount")),
            "late_wire_discarded": bool(seen("stale", "wire")),
            "independent_cut_once": len(seen("started", "cut")) == 1,
            "affected_reviews_twice": all(len(seen("started", n)) == 2 for n in ("mount", "wire")),
            "firmware_after_new_wire": bool(seen("accepted", "wire") and seen("started", "firmware")
                                            and seen("accepted", "wire")[-1] < seen("started", "firmware")[0]),
            "same_revision": all(results.get(n, {}).get("basis", {}).get("pcb", {}).get("version")
                                 == latest["pcb"]["version"] for n in ("wire", "mount", "firmware"))}
    return out


def audit(root):
    """Recompute the scores, input references and overlap from local raw evidence."""
    if root.is_file():
        return audit_recovery(root)
    summary = json.loads((root / "results.json").read_bytes())
    checks = {}
    for name, case in summary.items():
        path = (root / name / case["archive"]).resolve()
        if not path.is_relative_to((root / name / ".m1").resolve()):
            raise ValueError("评测记录超出项目范围")
        record = json.loads(path.read_bytes())
        if name == "single":
            outputs = [record["output"]]
            checks["single_inputs"] = record["input"]["interfaces"] == LATEST and not _review(outputs[0], LATEST)
        else:
            attempts = record["attempts"]
            outputs = [r["output"] for r in record["results"].values()]
            if record["status"] != "complete":
                print(name, record["status"], json.dumps(record["errors"], ensure_ascii=False))
                checks[name + "_complete"] = False
                continue
            registry = root / name / ".m1" / "bindings.json"
            current = json.loads(registry.read_bytes()) if registry.exists() else LATEST
            checks[name + "_bindings"] = (is_current(record, current, 0) and all(
                current[k]["facts"] == v["facts"] for k, v in LATEST.items()))
            checks[name + "_claims"] = all(
                not _review(a["output"], a["input"]["interfaces"]) for a in attempts if a["status"] == "accepted")
            first = [next(a for a in attempts if a["task"] == key) for key in ("mount", "wire", "cut")]
            intervals = {a["task"]: [a["start_s"], a["end_s"]] for a in first}
            overlap = min(a["end_s"] for a in first) - max(a["start_s"] for a in first)
            checks[name + "_overlap"] = overlap > 0
            print(name, "首批任务起止秒", intervals, "共同重叠秒", round(overlap, 3))
            if all("server_pid" in a["metrics"] for a in first):
                servers = [a["metrics"] for a in first]
                checks[name + "_processes"] = len({a["server_pid"] for a in servers}) == 3
                checks[name + "_server_overlap"] = max(a["server_start"] for a in servers) < min(
                    a["server_end"] for a in servers)
            wire = next(a for a in attempts if a["task"] == "wire" and a["status"] == "accepted")
            firmware = next(a for a in attempts if a["task"] == "firmware" and a["status"] == "accepted")
            checks[name + "_order"] = (firmware["start_s"] >= wire["end_s"] and
                                       firmware["input"]["upstream"]["wire"] == record["results"]["wire"])
            if name == "switch":
                events = record["events"]
                changed = next(e["elapsed_s"] for e in events if e["event"] == "interfaces_changed")
                late = next(a for a in attempts if a["task"] == "wire" and a["status"] == "stale")
                checks["late_wire"] = (late["start_s"] <= changed <= late["end_s"] and
                                       late["input"]["interfaces"]["pcb"]["facts"] == FIRST["pcb"]["facts"])
                checks["reuse_cut"] = sum(a["task"] == "cut" for a in attempts) == 1
                checks["revoked_mount"] = any(e["event"] == "invalidated" and e["task"] == "mount"
                                              for e in events)
        checks[name + "_score"] = score(outputs) == case["score"] and case["score"]["passed"] == 6
        checks[name + "_metrics"] = case["metrics"] == record["metrics"]
    print(json.dumps(checks, ensure_ascii=False))
    return bool(checks) and all(checks.values())


def audit_recovery(path):
    summary = json.loads(path.read_bytes())
    folder = path.parent / "switch" / ".m1"
    current = json.loads((folder / "bindings.json").read_bytes())

    def read(archive):
        source = (folder.parent / archive).resolve()
        if not source.is_relative_to((folder / "teams").resolve()):
            raise ValueError("恢复记录超出协作归档范围")
        return json.loads(source.read_bytes())

    first = read(summary["first_archive"])
    final = read(summary["archive"])
    initial = [next(a for a in first["attempts"] if a["task"] == name)["metrics"]
               for name in ("mount", "wire", "cut")]
    cutoff = next(e["elapsed_s"] for e in first["events"] if e["event"] == "interfaces_changed")
    late = next(a for a in first["attempts"] if a["task"] == "wire" and a["status"] == "stale")
    firmware = next(a for a in final["attempts"] if a["task"] == "firmware" and a["status"] == "accepted")
    answers = score([r["output"] for r in final["results"].values()])
    checks = {
        "independent_servers": len({m["server_pid"] for m in initial}) == 3,
        "server_overlap": max(m["server_start"] for m in initial) < min(m["server_end"] for m in initial),
        "stale_wire": late["start_s"] <= cutoff <= late["end_s"] and
                      late["input"]["interfaces"]["pcb"]["facts"] == FIRST["pcb"]["facts"],
        "old_mount_revoked": any(e["event"] == "invalidated" and e["task"] == "mount" for e in first["events"]),
        "retained_first_failure": bool(first["errors"]) and first["errors"] == summary["first_errors"],
        "reused": all(final["results"].get(k) == v for k, v in first["results"].items()),
        "only_missing_tasks": sorted(first["pending"]) == sorted(a["task"] for a in final["attempts"]),
        "firmware_uses_latest_wire": firmware["input"]["upstream"]["wire"] == first["results"]["wire"],
        "current": is_current(final, current, 0) and current["pcb"]["facts"] == LATEST["pcb"]["facts"],
        "quality": answers == summary["score"] and answers["passed"] == answers["total"],
        "metrics": final["metrics"] == summary["metrics"]}
    print(json.dumps(checks, ensure_ascii=False))
    return all(checks.values())


def recover_switch(root):
    """Resume a failed live-registry case. Keep the first run and its costs intact."""
    case = json.loads((root / "results.json").read_bytes())["switch"]
    store = Store(root / "switch")
    prior = load_report(store, Path(case["archive"]).stem)
    current = pins(store)
    if (prior["status"] == "complete" or prior["tasks"] != TASKS
            or any(current[k]["facts"] != v["facts"] for k, v in LATEST.items())):
        raise ValueError("恢复要求同一测试计划、已换板和未完成的原始记录")
    restored = run_team(store, 0, TASKS, current, context=CONTEXT, previous=prior, refresh=lambda: pins(store))
    scorecard = score([item["output"] for item in restored["results"].values()])
    reused = [e["task"] for e in restored["events"] if e["event"] == "reused"]
    started = [e["task"] for e in restored["events"] if e["event"] == "started"]
    summary = {"first_archive": case["archive"], "first_errors": prior["errors"],
               "archive": restored["archive"], "status": restored["status"], "score": scorecard,
               "metrics": restored["metrics"], "errors": restored["errors"], "reused": reused,
               "started": started, "current": is_current(restored, pins(store), 0)}
    _write(root / ("recovery-" + restored["run_id"] + ".json"), _encode(summary))
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return (summary["current"] and scorecard["passed"] == scorecard["total"]
            and set(started) == set(prior["pending"]) and set(reused) == set(prior["results"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".runs" / "m2-team")
    parser.add_argument("--case", choices=("single", "multi", "switch", "all"), default="all")
    parser.add_argument("--verify", type=Path, help="离线读回评测目录或 recovery-*.json，复核时序、依据和答案")
    parser.add_argument("--resume-switch", type=Path, help="恢复换板后中断的复测，保留首测结果")
    args = parser.parse_args()
    if args.verify:
        return 0 if audit(args.verify) else 1
    if args.resume_switch:
        return 0 if recover_switch(args.resume_switch) else 1
    root = args.output / (datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8])
    print(root, flush=True)
    result = {}
    passed = True
    for name in ("single", "multi", "switch"):
        if args.case not in ("all", name):
            continue
        store = Store(root / name)
        case = single(store) if name == "single" else multi(store, name == "switch")
        result[name] = case
        _write(root / "results.json", _encode(result))
        print(name, json.dumps(case, ensure_ascii=False), flush=True)
        passed &= (case["status"] == "complete" and case["score"]["passed"] == case["score"]["total"]
                   and case.get("current", True) and all(case.get("checks", {}).values()))
        if case["status"] == "paused":
            break
    return 0 if passed and audit(root) else 1


if __name__ == "__main__":
    sys.exit(main())
