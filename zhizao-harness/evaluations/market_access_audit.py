"""Offline audit of Dec 18-23, 2026 purchase records and separate supervised logs.

Run with Python 3.10+ from any directory. By default print JSON to stdout.
`python -B evaluations/market_access_audit.py --write` refreshes only
.runs/cua26/access-audit.json. No browser, network, project imports or model.
"""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / ".runs/cua26/access-audit.json"
SOURCE = ".runs/m1/*/.m1/operations/*.json"
LOCAL = timezone(timedelta(hours=8))
FIRST, LAST = date(2026, 12, 18), date(2026, 12, 23)
PLATFORMS = ("JD", "Taobao")
METHODS = ("market_search", "market_read")

# Each entry has a documented initial condition, independent of its outcome.
# No recursive glob across copied projects, synthetic stores, or extension tests.
EDGE = {
    "coordination-1222/edge-jd-signin.jsonl": ("login_handoff", 703),
    "coordination-1222/edge-jd-live-1.jsonl": ("home_search", 704),
    "coordination-1222/edge-jd-section-2.jsonl": ("open_detail", 706),
    "coordination-1222/edge-jd-switch-21.jsonl": ("open_detail", 839),
    "coordination-1223/live-check/edge-servo-27.jsonl": ("home_search", 948),
    "bench24/edge-owl.jsonl": ("open_detail", 973),
    "bench24/edge-search.jsonl": ("home_search", 974),
}
# Never echo free-form model responses, URLs, identifiers or user-supplied strings.
REASONS = {"site_challenge", "site_throttled", "sign_in_requested", "site_page_error",
           "page_interrupted", "project_profile_in_use", "no_extractable_listing",
           "cua_stopped", "cua_target_changed", "action_limit"}


def digest(data):
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(raw.encode()).hexdigest()


def reason(data):
    value = data.get("reason")
    if value == "需要同款参数原文":
        return "variant_evidence_unbound"
    return value if value in REASONS else ("other" if value else "none")


def instant(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("Missing timestamp zone")
    return stamp.astimezone(LOCAL)


def operations():
    rows, duplicate = {}, 0
    for path in sorted(ROOT.glob(SOURCE)):
        item = json.loads(path.read_bytes())
        t = item.get("trace") or {}
        if t.get("name") not in METHODS or t.get("platform") not in PLATFORMS:
            continue
        if not FIRST <= instant(t["at"]).date() <= LAST:
            continue
        r, uid = item["result"], t["id"]
        if (not uid or t["result_sha256"] != digest(r) or t["platform"] != r["platform"]
                or t["status"] != r["status"] or type(r.get("cached")) is not bool):
            raise ValueError("Inconsistent market operation")
        if uid in rows:
            if rows[uid] != (t, r):
                raise ValueError("Conflicting duplicate operation")
            duplicate += 1
        else:
            rows[uid] = (t, r)
    if not rows:
        raise ValueError("No primary receipts in the audit period")
    return list(rows.values()), duplicate


def summarize(entries):
    fresh = [(t, r) for t, r in entries if not r["cached"]]
    ok = [r for _, r in fresh if r["status"] == "ok"]
    links = [v["url"] for r in ok for v in r["results"] if v.get("url")]
    terminal = Counter("ok" if r["status"] == "ok" else reason(r) for _, r in fresh)
    observed = [instant(r["observed_at"]) for t, r in fresh if reason(r) == "site_challenge"
                and r.get("observed_at") and t.get("elapsed_s", 0) > 0]
    return {
        "operations": len(entries),
        "cache_hits": len(entries) - len(fresh),
        "uncached": len(fresh),
        "uncached_terminal": dict(terminal),
        "observed_challenge_receipts": len(observed),
        "distinct_challenge_observation_times": len(set(observed)),
        "challenge_without_separate_observation": terminal["site_challenge"] - len(observed),
        "ok_url_mentions": len(links),
        "ok_unique_exact_urls": len(set(links)),
    }


def by_platform(rows, platform):
    chosen = [(t, r) for t, r in rows if t["platform"] == platform]
    groups = {key: [(t, r) for t, r in chosen if t["name"] == key] for key in METHODS}
    successes = [r for _, r in groups["market_read"] if r["status"] == "ok" and not r["cached"]]
    studies = [r["study"]["detail"] for r in successes if r.get("study", {}).get("detail")]
    return {
        "operations": len(chosen),
        **{key: summarize(values) for key, values in groups.items()},
        "uncached_detail_study": {
            "records": len(studies),
            "reads_without_study": len(successes) - len(studies),
            "verdicts": dict(Counter(d["verdict"] if d.get("verdict") in
                                      {"candidate", "unknown", "mismatch", "verified"} else "other"
                                      for d in studies)),
            "selected_variant_visible": sum(bool(d.get("selected")) for d in studies),
            "page_selection_confirmed": sum((d.get("sku_review") or {}).get("status") == "confirmed"
                                             for d in studies),
        },
    }


def supervised():
    sessions = []
    products = set()
    for name, (start, line) in EDGE.items():
        rows = [json.loads(s) for s in (ROOT / ".runs" / name).read_text("utf-8-sig").splitlines() if s.strip()]
        if rows[0].get("environment") != "JD" or rows[0].get("simulated") is not False:
            raise ValueError("Missing live JD metadata")
        turns = [r["turn"] for r in rows if "turn" in r]
        outcome, = [r["outcome"] for r in rows if "outcome" in r]
        if ((start == "login_handoff") != (len(turns) == 0)
                or (start == "home_search") != any(t.get("action") == "input_query" for t in turns)):
            raise ValueError("Unexpected supervised start")
        status = outcome["status"]
        if status not in {"waiting_user", "candidate", "invalid_action", "stopped"}:
            raise ValueError("Review new terminal status before publishing")
        summary = {"source": ".runs/" + name, "history_line": line, "start": start,
                   "terminal": status, "reason": reason(outcome), "reported_turns": outcome["turns"]}
        if status == "candidate":
            evidence = outcome["evidence"]
            match = re.fullmatch(r"https://item[.]jd[.]com/([0-9]+)[.]html", evidence["link"])
            if not match:
                raise ValueError("Unsupported candidate link")
            products.add(match[1])
            summary["merchant_quote_lines"] = len(evidence["quotes"])
        sessions.append(summary)
    return {
        "count": len(sessions),
        "by_start": {start: dict(Counter(s["terminal"] for s in sessions if s["start"] == start))
                     for start in ("login_handoff", "home_search", "open_detail")},
        "unique_candidate_product_numbers": len(products),
        "sessions": sessions,
    }


def audit():
    rows, duplicate = operations()
    return {
        "schema": 1,
        "method": [
            "主库仅取京东、淘宝 market_search 和 market_read。按 trace.id 去重，核验 result_sha256。",
            "平台和操作分列。终态与成功链接均排除缓存。原始 URL 完全相同才去重，链接数不等于款式数。",
            "验证仅统计终态 site_challenge。observed_at 存在且耗时大于零才计有观测，按平台、操作、时间去重。不能换算成独立用户或风控触发率。",
            "未提取列表、失焦、窗口占用、目标变化、页面异常不归为明确验证。登录与验证可能发生在同一任务中，也可能在成功终态前已解决。",
            "详情研究按成功、未缓存、带 study.detail 的操作计数。确认页面已选款不代表已核实工程接口。",
            "仅另列经历史记录核定起点的七份真实京东受监督日志，不计入主库或独立自动选型成功率。商品编号仅用于去重。",
        ],
        "primary": {
            "local_date_inclusive": [FIRST.isoformat(), LAST.isoformat()],
            "zone": "Asia/Shanghai",
            "source": SOURCE,
            "operations": len(rows), "identical_duplicates_removed": duplicate,
            "projects": len({t["project"] for t, _ in rows}),
            "cache_hits": sum(r["cached"] for _, r in rows),
            "platforms": {p: by_platform(rows, p) for p in PLATFORMS},
        },
        "supervised_jd_edge": supervised(),
        "history_context_not_added_to_totals": {
            "source": "evaluations/history.md",
            "230": "淘宝曾登录后取得候选，终态为成功。",
            "639": "淘宝详情等待登录后以目标变化终止。",
            "640,681,684": "后续同一次验证等待被多次记录，当时无法细分验证和限频。",
            "689": "同一采购浏览器配置脱离自动化仍异常，无法单独归因于操作驱动。",
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Refresh the fixed report path instead of stdout")
    args = parser.parse_args()
    data = json.dumps(audit(), indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    if args.write:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(data, encoding="utf-8", newline="\n")
    else:
        import sys
        sys.stdout.buffer.write(data.encode("utf-8"))
