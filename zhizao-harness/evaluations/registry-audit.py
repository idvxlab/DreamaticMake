"""只读审查冻结的操作目录。沙盒项目、库、统计和 CAD 试件仅存于临时目录。"""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.dont_write_bytecode = True
BASE = Path(__file__).resolve().parents[1] / ".runs/acceptance-20261219/baseline/system"
PUB = "https://maker.example.org/catalog/cell"
DOC = "https://www.adafruit.com/product/900045"
ITEM = "https://item.taobao.com/item.htm?id=31415926535"
STEP = "https://www.revrobotics.com/content/cad/fixture.step"
TEXT = "设计一个要打印的试件，比较淘宝方案，确认装配孔位，只查淘宝"


def blocked(*args, **kwargs):
    raise AssertionError("离线审查禁止网络、启动浏览器和模型请求")


def integrity(base):
    manifest = base.parent / "protocol.json"
    if not manifest.is_file():
        return {"manifest": "无冻结清单"}
    data = json.loads(manifest.read_text("utf-8-sig"))
    files = {name: h for name, h in data["files"].items() if not name.startswith(".runs/")}
    changed = [name for name, h in files.items() if not (base/name).is_file()
               or hashlib.sha256((base/name).read_bytes()).hexdigest() != h]
    assert not changed, changed
    return {"manifest": data["sha256"], "verified_files_outside_runs": len(files)}


def run(base, tmp, stack):
    sys.path.insert(0, str(base))
    stack.enter_context(patch.dict(os.environ, {"ZHIZAO_LIBRARY": str(tmp / "library")}))
    from zhizao import m1, m2_browser, m2_discovery, m2_public, m2_resources as r, m2_sources, m2_purchase
    from zhizao.m1_store import Store
    assert Path(r.__file__).resolve().is_relative_to(base)
    step = {}

    def vendor(url, *args, **kwargs):
        if url == DOC:
            return (b'<h1>Fixture optical cell</h1>Product ID: <span>900045</span>'
                    b'<section id="technical-details"><p>Width: 17 mm</p></section>')
        if url == STEP:
            return step["bytes"]
        if url.startswith("https://www.adafruit.com/search?"):
            return b'<a href="/product/900045" data-name="Fixture optical cell">Optical cell</a>'
        return b""

    def shop(row):
        assert row["platform"] == "Taobao", row
        return {"status": "results_observed", "candidates": [
            {"title": "合成试件", "url": ITEM, "options": ["短款", "长款"]}]}

    for module, name, function in [
        (socket, "getaddrinfo", blocked), (socket.socket, "connect", blocked),
        (m2_browser, "_start", blocked), (m2_sources, "fetch", vendor),
        (m2_discovery, "_probe", shop),
        (m2_discovery, "_search_bytes", lambda *a: (
            f'<h3 class="res-title"><a data-mdurl="{PUB}">Optical cell manual</a></h3>').encode()),
        (m2_public, "fetch", lambda url, **kw: (url, "text/html; charset=utf-8",
            b"<title>Fixture manual</title><p>Optical cell, audit fixture only.</p>"))
    ]:
        stack.enter_context(patch.object(module, name, function))
    store = Store(tmp/"first")
    other = Store(tmp/"second")
    evidence = {"protocol": integrity(base), "mode": "离线合成夹具，非自主调用，非真实商品或制造结论"}
    counts, summaries = {}, {}

    def call(work, operation, *, project=store, expected="ok", **args):
        value = r.invoke(project, work, operation, args)
        trace = work["tool_history"][-1]
        status = trace["status"]
        assert status == expected, (operation, str(value)[:500])
        assert (project.meta/"operations"/(trace["id"]+".json")).is_file()
        counts.setdefault(operation, []).append(status)
        if trace.get("summary"):
            summary = trace["summary"]
            assert all(summary[k] for k in ("title", "detail", "boundary", "label", "tone", "kind"))
            summaries.setdefault(operation, []).append(summary)
        return value

    def context(query=TEXT, rev=0):
        w = {"revision": rev, "requests": [query]}
        r.prepare(w, {})
        return w

    plain = context("两只齿轮咬合后能顺畅转一圈吗")
    w = context()
    evidence["visibility"] = {
        "plain": {"input": plain["requests"][0], "tools": sorted(r.prompt(plain)["tools"]),
                  "methods": sorted(plain.get("methods", {}))},
        "matched": {"input": TEXT, "tools": len(r.prompt(w)["tools"]),
                    "methods": sorted(w.get("methods", {}))},
        "query_all": len(call(w, "discover")["tools"]),
        "query_Chinese": len(call(w, "discover", query="两只齿轮咬合后能顺畅转一圈吗")["tools"]),
        "invoke_ungrouped": call(context("继续"), "assets")["assets"],
    }
    result = call(w, "method", id="assembly")
    assert result["steps"] and result["criterion"]
    first = w["methods"]["assembly"]["reason"]
    r.prepare(w, {})
    evidence["method_reason"] = [first, w["methods"]["assembly"]["reason"]]
    leads = call(w, "web_search", query="optical cell", engine="so")
    assert leads["results"][0]["url"] == PUB
    page = call(w, "web_read", url=PUB)
    assert page["scope"] == "unverified_public_text"
    candidate = call(w, "market_search", query="光学镜筒", platform="淘宝")
    assert candidate["results"][0]["url"] == ITEM
    detail = call(w, "market_read", url=ITEM)
    assert detail["results"][0]["options"] and not detail["results"][0]["selectedSkuVerified"]
    default = r.invoke(store, w, "market_search", {"query":"光学镜筒"})
    default_receipt = w["tool_history"][-1]
    assert default.get("reason")=="platform_not_allowed" or (
        default.get("platform")=="Taobao" and default.get("status")=="ok")
    counts["market_search"].append(default_receipt["status"])
    if default_receipt.get("summary"):
        summaries["market_search"].append(default_receipt["summary"])
    cache = call(w, "research_cache")
    other_cache = call(context(), "research_cache", project=other, expected="no_match")
    assert not other_cache.get("results")
    evidence["market"] = {
        "raw_hits": len(candidate["results"]), "options": detail["results"][0]["options"],
        "sku_verified": detail["results"][0]["selectedSkuVerified"],
        "platform_omitted": default.get("reason") or default.get("platform"), "first_request": m2_purchase.platforms(TEXT),
        "clarification_only": m2_purchase.platforms("把直径改小一点"),
        "effective_after_clarification": (m2_purchase.scope([TEXT,"把直径改小一点"])
                                         if hasattr(m2_purchase, "scope") else m2_purchase.platforms("把直径改小一点")),
        "cache_items": len(cache["results"]), "other_project": len(other_cache.get("results", []))}
    found = call(w, "search", query="optical cell")
    assert any(x["url"] == DOC for x in found["results"])
    doc = call(w, "read", url=DOC)
    version, field = doc["version"], doc["fields"][0]
    assert call(w, "document", version=version)["fields"][0] == field
    call(w, "remember", version=version, category="component", locator=field["locator"])
    assert call(w, "knowledge", query="optical cell", project=other)["knowledge"]
    compared = call(w, "compare", versions=[version],
                    criteria=[{"label": field["label"], "unit": "cm", "op": "max", "value": 2}])
    assert compared["rows"][0]["status"] == "unknown"
    report = {"requirements": ["尚未分类"], "interfaces": {"optics": {"evidence": ["示例"]}},
              "measurements": {"synthetic": True},
              "checks": [{"id": "mate/a", "status": "pass"}, {"id": "mate/b", "status": "fail"},
                         {"id": "voltage", "status": "pending"}]}
    evidence["proxy_signals"] = {"synthetic_report": report, "compare_status": compared["rows"][0]["status"],
        "results": {row["id"]: row["result"] for row in r.evaluate_methods(w, report)}}
    assert len(evidence["proxy_signals"]["results"]) == 7
    evidence["sources"] = {"structured_catalogues": sorted(set(m2_sources.SEARCH) | set(m2_sources.INDICES)),
                           "unlisted_manual_approved": bool(m2_sources.publisher(PUB))}
    asset_args = {"name": "Fixture", "applicability": "临时几何试件", "simplifications": "省略局部特征"}
    model = call(w, "model_asset", document=version, fields=[field["id"]],
                 code="result=cq.Workplane('XY').box(19,10,3)", **asset_args)
    ident = model["id"]
    private = call(w, "asset", id=ident)
    step["bytes"] = (r.private_library(store)/ident/"model.step").read_bytes()
    shared = call(w, "fetch_step", url=STEP, version="fixture-1", **asset_args)
    local_ids = {row["id"] for row in call(w, "assets")["assets"]}
    other_ids = {row["id"] for row in call(context(), "assets", project=other)["assets"]}
    assert ident in local_ids and ident not in other_ids and shared["id"] in other_ids
    call(w, "select", id=shared["id"], part="optic")
    assert "optic" in w["selected"]
    evidence["assets"] = {"document_width_mm": field["values"][0], "body_size_mm": private["measurement"]["size"],
        "modeled_visible_elsewhere": ident in other_ids, "imported_visible_elsewhere": shared["id"] in other_ids,
        "binding": sorted(w["selected"])}
    g = context("只做几何试算")
    trial = call(g, "trial", code="result=cq.Workplane('XY').circle(3).extrude(5)")
    call(g, "trial", code="import sys", expected="error")
    assert not store.read()["revision"]
    fixture = {"title": "审查试件", "parts": [
        {"id": key, "name": "试块"+key, "color": "#35778a", "offset": [x, 0, 0],
         "code": "result=cq.Workplane('XY').box(10,10,10)"} for key, x in (("a", 0), ("b", 12))],
        "rules": [], "mates": [], "assumptions": [], "pending": ["实物温升待测"]}
    path = tmp/"fixture.json"
    path.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
    built = m1.execute(store.base, "rebuild", str(path), planner=blocked)
    assert built["revision"] == 1, str(built)[:480]
    g = context("核对几何", rev=1)
    pair = call(g, "measure", a="a", b="b")["pair"]
    assert abs(pair["clearance"] - 2) < 1e-5
    checks = call(g, "check")["checks"]
    evidence["geometry"] = {"trial_size_mm": trial["size"], "trial_published": False,
                             "readback": pair, "check_statuses": [row["status"] for row in checks]}
    assert set(counts) == set(r.CATALOG) and all("ok" in statuses for statuses in counts.values())
    evidence["operations"] = counts
    if summaries:
        assert set(summaries) == set(r.CATALOG)
        assert "17" in summaries["model_asset"][0]["detail"]
        assert summaries["check"][0]["kind"] == "partial"
        assert summaries["compare"][0]["kind"] == "partial"
        evidence["summaries"] = summaries
    return evidence


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--system", type=Path, default=BASE)
    args = cli.parse_args()
    with TemporaryDirectory(prefix="registry-audit-") as folder, ExitStack() as resources:
        print(json.dumps(run(args.system.resolve(), Path(folder), resources), indent=2, ensure_ascii=False))
