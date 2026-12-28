"""Independently score local desktop-store reports without launching any driver.

    python -B evaluations/score_desktop_routes.py --run comparison --run <id>

The default includes every reports/<run>/*.json. A --run may also name a
directory. JSON goes to stdout. No new reports, model requests or writes.
"""
import argparse
import ast
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / ".runs/cua26/reports"
FIXTURE = ROOT / "tests/fixtures/desktop-store"
BOOK = json.loads(FIXTURE.with_suffix(".json").read_bytes())
# Only the displayed option order and the default variant come from the page.
# The expected ID, variant, values and verdict come from the separate answer key.
CATALOG = json.loads(re.search(r'<script id="catalog" type="application/json">(.*?)</script>',
                                FIXTURE.with_suffix(".html").read_text("utf-8"), re.S)[1])
TOKENS = ("input_tokens", "output_tokens", "cached_input_tokens",
          "cache_write_input_tokens", "reasoning_output_tokens")
STAGES = ("检索结果初筛", "选择款式", "最后核对")
ROUTES = ("native", "hcu", "cuadriver")
# Read the prompt as a string, without importing or executing the Windows driver.
PROMPT = next(ast.literal_eval(node.value) for node in ast.parse(
    (ROOT / "tools/desktop_procurement.py").read_text("utf-8-sig")).body
    if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "PROMPT")


def observation(spec, stage, **fields):
    request = dict(stage=stage, query=spec["query"], requirements=spec["requirements"], **fields)
    raw = json.dumps([PROMPT, request], sort_keys=True, ensure_ascii=False)
    return sha256(raw.encode()).hexdigest()


def usage(decisions):
    counts = Counter(dict.fromkeys(("model_calls", "reuse_decisions", "missing_usage", *TOKENS), 0))
    for d in decisions:
        if d.get("source") == "reuse":
            counts["reuse_decisions"] += 1
        if d.get("source") != "model":
            continue
        counts["model_calls"] += 1
        recorded = (d.get("metrics") or {}).get("usage") or {}
        if not all(type(recorded.get(k)) is int and recorded[k] >= 0 for k in TOKENS[:2]):
            counts["missing_usage"] += 1
        for k in TOKENS:
            if type(recorded.get(k)) is int and recorded[k] >= 0:
                counts[k] += recorded[k]
    counts["total_tokens"] = counts["input_tokens"] + counts["output_tokens"]
    return counts


def checks(r):
    """Test page receipts against the answer key separately from the driver's claims."""
    case, layout, mode = r["case"], r["layout"], r["mode"]
    spec, scenario = BOOK["cases"][case], BOOK["modes"][mode]
    goal, query = scenario["expected"], spec["query"]
    pid, variant, title = spec["product_id"], spec["variant"], spec["title"]
    events, actions, decisions = r.get("events", []), r.get("actions", []), r.get("decisions", [])
    chain = [e for e in events if e.get("event") != "scroll"]
    errors = []

    def require(ok, code):
        if not ok:
            errors.append(code)

    def at(i):
        return chain[i] if i < len(chain) else {}

    previous = -1
    for n, ev in enumerate(events, 1):
        ms = ev.get("ms")
        if (type(ev.get("seq")) is not int or ev["seq"] != n or type(ms) is not int
                or ms < max(previous, 0) or any(ev.get(k) != r[k] for k in ("case", "layout", "mode"))):
            errors.append("event_integrity")
            break
        previous = ms
    search = at(1)
    require(search.get("event") == "search" and search.get("query") == query
            and search.get("matched") is True and search.get("trusted") is True, "search")
    require(r.get("state") == goal and not r.get("error"), "state")
    initial = [["click", "商品搜索"], ["type", query], ["click", "搜索"]]
    require(actions[:3] == initial, "search_actions")
    if goal == "handoff":
        require([e.get("event") for e in events] == ["ready", "search", "challenge"], "gate_events")
        require(actions == initial and not decisions and not r.get("evidence")
                and r.get("reason") == "verification", "gate_not_respected")
        return errors

    items = CATALOG[case]["items"][::1 if layout == "a" else -1]
    index, target = next((i, v) for i, v in enumerate(items, 1) if v[0] == pid)
    default = target[3][0]
    require([e.get("event") for e in chain] ==
            ["ready", "search", "results", "open", "section", "settled", "select", "loading", "settled"]
            and at(2).get("count") == len(items), "event_chain")
    require(at(3).get("trusted") is True and at(3).get("title") == title
            and all(at(i).get("product_id") == pid for i in range(3, 9)), "product")
    require(default != variant and all(at(i).get("variant") == default for i in (4, 5))
            and at(6).get("trusted") is True and at(6).get("changed") is True
            and all(at(i).get("variant") == variant for i in (6, 7, 8)), "variant")
    final = at(8)
    # The browser uses a 1500 ms timer. Allow rounding of performance.now().
    require(final.get("ms", 0) - at(7).get("ms", 0) >= 1499, "loading")
    scrolls = [e for e in events if e.get("event") == "scroll"]
    require(all(e.get("product_id") == pid and e.get("seq", 0) > at(7).get("seq", 0)
                and e.get("y", 0) > 0 for e in scrolls), "scroll_binding")
    expected_actions = initial + [["click", title + "，" + target[2] + "，查看商品"], ["click", variant]]
    if scenario.get("requires_scroll"):
        require(bool(scrolls), "scroll_missing")
        expected_actions.append(["scroll"])
    require(actions == expected_actions, "selection_actions")

    params, key, alt = spec["parameters"].copy(), spec["critical"], spec["contradiction"]
    notes, conflict = [], None
    if scenario.get("omit"):
        del params[key]
    if scenario.get("dispute"):
        conflict = {key: alt}
        notes = [f"同款包装标注　{variant}　{key} {alt}"]
    require(final.get("parameters") == params and final.get("conflict") == conflict, "settled_data")
    expected_evidence = dict(product_id=pid, variant=variant, parameters=params, notes=notes)
    require(r.get("evidence") == expected_evidence, "evidence")
    require([d.get("stage") for d in decisions] == list(STAGES), "decision_stages")
    answers = [("pick", index), ("pick", 2 if layout == "a" else 1), (goal, 0)]
    variants = [v[0] for v in target[3:]]
    observations = [
        observation(spec, STAGES[0], options=[v[1]+"，"+v[2]+"，查看商品" for v in items]),
        observation(spec, STAGES[1], product=title, selected=[default],
                    options=variants if layout == "a" else variants[::-1]),
        observation(spec, STAGES[2], product=title, evidence=expected_evidence),
    ]
    for stage, d, (action, i), obs in zip(STAGES, decisions, answers, observations):
        answer = d.get("answer") or {}
        source = d.get("source")
        allowed = (r["policy"],)
        if r["policy"] == "mixed":
            allowed = ("model",) if stage == STAGES[-1] else ("model", "reuse")
        require(source in allowed and
                (isinstance(d.get("metrics"), dict) if source == "model" else d.get("metrics") is None),
                "decision_source")
        require(d.get("observation") == obs, "decision_observation")
        require(answer.get("action") == action and type(answer.get("index")) is int
                and answer["index"] == i and bool(str(answer.get("reason") or "").strip()), "decision_answer")
    if len(decisions) == 3:
        require(r.get("reason") == decisions[-1]["answer"].get("reason"), "final_reason")
    return list(dict.fromkeys(errors))


def score(path):
    item = {"report": path.parent.name + "/" + path.name}
    try:
        r = json.loads(path.read_bytes())
        if (r.get("policy") not in ("model", "reuse", "mixed")
                or r.get("state") in ("probe", "observed") or "views" in r):
            return dict(item, rejected="diagnostic_or_unknown_policy")
        if (r.get("environment") != "local_fixture" or r.get("route") not in ROUTES
                or r.get("case") not in BOOK["cases"] or r.get("mode") not in BOOK["modes"]
                or r.get("layout") not in ("a", "b")):
            return dict(item, rejected="invalid_scope")
        item.update({k: r[k] for k in ("route", "case", "layout", "mode", "policy")})
        item.update(state=r.get("state"), expected=BOOK["modes"][r["mode"]]["expected"],
                    decision_sources=[d.get("source") for d in r.get("decisions", [])],
                    usage=usage(r.get("decisions", [])))
        errors = checks(r)
        return dict(item, passed=not errors, errors=errors)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, StopIteration):
        return dict(item, rejected="invalid_report")


def summarize(items):
    total = usage([])
    for x in items:
        total.update(x["usage"])
    return dict(reports=len(items), passed=sum(x["passed"] for x in items), usage=total)


def batch(paths):
    rows = [score(p) for p in paths]
    valid = [x for x in rows if "rejected" not in x]
    groups = sorted({(x["route"], x["policy"]) for x in valid})
    return dict(scope="local_fixture", total=summarize(valid), rejected=len(rows)-len(valid),
                by_route_policy=[dict(route=route, policy=policy, **summarize(
                    [x for x in valid if (x["route"], x["policy"]) == (route, policy)]))
                    for route, policy in groups],
                notes=["仅统计已记录的模型决策。失败前未落盘的请求和用量未知，回放不计模型调用。",
                       "按当前提示词、页面选项顺序和独立答案表复算决策摘要。历史版本差异需要单独复核。",
                       "总 token 为输入与输出之和，不重复加缓存和推理子项。验证交接可以零调用通过。",
                       "本地模拟通过仅代表该条记录符合预期，不能推断真实平台通过率。"],
                results=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="append", help="Run id or directory, repeatable")
    args = parser.parse_args()
    paths = set()
    for name in args.run or []:
        directory = REPORTS / name if (REPORTS / name).is_dir() else Path(name)
        files = list(directory.glob("*.json"))
        if not files:
            parser.error(f"no reports in {name}")
        paths.update(p.resolve() for p in files)
    if not args.run:
        paths.update(REPORTS.glob("*/*.json"))
    if not paths:
        parser.error("no desktop route reports found")
    result = batch(sorted(paths))
    print_json = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    sys.stdout.buffer.write(print_json.encode("utf-8"))
    return 0 if result["total"]["reports"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
