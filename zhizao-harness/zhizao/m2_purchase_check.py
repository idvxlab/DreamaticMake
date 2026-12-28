"""Read-only purchase companion. Never edit a checked trial or adopt a merchant claim."""
from collections import Counter
from datetime import datetime, timezone
from unicodedata import normalize
import json
import re

from . import m1_integration, m2_interfaces, m2_order, m6_workshop
from .m1_rules import digest
from .m1_store import _check

_ERRORS = (ValueError, TypeError, KeyError, AttributeError, IndexError, OSError, OverflowError)
_TESTS = {"fit": "断电试装", "printed": "试印和测量", "isolation": "下载程序前断电隔离", "power_off": "断电核线",
          "switch": "开关触点", "signals": "控制信号", "unloaded": "空载测试", "trigger": "启动与停止", "coupled": "装机联动",
          "size": "尺寸检查", "travel": "断电检查行程", "passage": "插拔通道试配", "rotary_face": "旋转端面间隙", "support": "支承面试放"}


def _bind(store, state, active, order, preview):
    """A linked draft cannot borrow installation data from the previous release."""
    work = state.get("work") or {}
    rev = state["revision"]
    project = store.base.name
    linked = work.get("revision") == rev and m2_order.link(dict(work), order)
    if linked and work.get("draft"):
        if not preview or preview.get("previous") or not preview.get("trial", {}).get("available"):
            return
        from .m1 import checked_candidate
        folder, report = checked_candidate(store, state)
        if folder.name != preview["id"] or report["design"] != work["draft"]:
            return
        candidate = folder.name
        rev += 1
    else:
        candidate = ""
        report, folder = active, store.folder(state)
        if (not report or not folder or report.get("facts") != state["facts"]
                or m2_interfaces.resolve(store, {}, active) != active.get("interfaces", {})):
            return
    integration = report.get("integration", {})
    trial = report.get("trial", {})
    if (not trial.get("available") or trial["revision"] != rev
            or any(r["revision"] != rev or r["project"] != project for r in (report, integration))
            or integration.get("bill_hash") != m1_integration._bill_hash(order["items"])):
        return
    path = folder / "workshop.json"
    _check(path)
    book = json.loads(path.read_bytes())
    if (book["project"] != project or book["revision"] != rev
            or len(book["buy"]) != len(order["items"])):
        return
    for n, (buy, item) in enumerate(zip(book["buy"], order["items"]), 1):
        if (buy["line"] != n or buy["part"] != item.get("part", "")
                or buy["name"] != m6_workshop._plain(item["name"])
                or buy["needed"] != m6_workshop._plain(item.get("quantity") or "待核量")):
            return
    return report, book, candidate, trial["sha256"]


def _effects(report, book, line, part):
    """Use explicit part/line and zero-based mate references only."""
    effects = []
    for slot in book.get("installation", {}).get("slots", []):
        if part and slot.get("part") == part and slot.get("size"):
            mount = "，安装在 " + slot["mount"] if slot.get("mount") else ""
            effects.append("设计预留 " + " × ".join(f"{n:g}" for n in slot["size"]) + " mm" + mount + "，须按实物复核。")
    groups = [g for g in book.get("fasteners", {}).get("groups", []) if g.get("line") == line]
    parts = {p for g in groups for p in (g.get("a"), g.get("b")) if p}
    if parts:
        effects.append("紧固位置涉及 " + "、".join(sorted(parts)) + "。")
    if part:
        parts.add(part)
    steps = [str(i) for i, step in enumerate(book.get("walkthrough", {}).get("steps", []), 1)
             if step.get("part") in parts or parts.intersection(step.get("moving", []))]
    if steps:
        effects.append("装配演示第 " + "、".join(steps) + " 步。")
    mates = report["design"].get("mates", [])
    samples = []
    for row in book.get("fit_samples", {}).get("rows", []):
        idx = row.get("mate")
        if type(idx) is not int or not 0 <= idx < len(mates):
            continue
        pair = mates[idx]
        if ((part and part in (pair.get("a"), pair.get("b")))
                or any(g.get("mate") == idx for g in groups)):
            samples.append(row["number"])
    if samples:
        effects.append("相关试样 " + "、".join(dict.fromkeys(samples)) + "，更换款式后复核配合。")
    retest = [t["id"].split("/", 1)[1] for t in book.get("tests", [])
              if part and t["id"].startswith("sample/") and part in t.get("review_sources", [])]
    if retest:
        effects.append("本次变更需复核试样 " + "、".join(dict.fromkeys(retest)) + "。")
    names = [f"{i} · " + _TESTS.get(t["id"].split("/", 1)[0], "其他试验")
             for i, t in enumerate(book.get("tests", []), 1)
             if part and not t["id"].startswith("sample/")
             and (part in t.get("parts", []) or part in t.get("review_sources", []))]
    if names:
        effects.append("试制包核对项 " + "、".join(names) + "。")
    return effects


def _verified_choice(study):
    if (study.get("stage") != "read" or study.get("screen_stale") or study.get("offer_stale")
            or study.get("review", {}).get("status") != "verified"):
        return
    matches = [c for c in study["choices"] if c.get("review", {}).get("status") == "verified"]
    if len(matches) == 1:
        detail = matches[0].get("detail") or {}
        if detail.get("version") and detail.get("selected") and not detail.get("stale"):
            return matches[0]


def _selected(study):
    choice = _verified_choice(study)
    return choice["detail"]["selected"] if choice else ""


def _other_offer(choice, visual):
    """Require distinct listings or two distinct choices on the verified page."""
    from .m2_discovery import product_url
    try:
        site, url = product_url(choice["url"])
        platform, link = product_url(visual["link"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
    if platform != "JD":
        return False
    if site != platform:
        return True
    # An opaque JD path may be an alias for the numbered page. Tracking
    # parameters, changes of title and cosmetic label changes prove nothing.
    if ("/product/" in url) != ("/product/" in link):
        return False
    if url != link:
        if "/product/" in url:
            return True
        return int(url.rsplit("/", 1)[1].removesuffix(".html")) != int(link.rsplit("/", 1)[1].removesuffix(".html"))
    detail = choice["detail"]
    options = detail.get("options")
    if not isinstance(options, list) or not all(isinstance(v, str) for v in options):
        return False

    def key(v):
        return "".join(normalize("NFKC", v).casefold().split()) if isinstance(v, str) else ""

    selected, other = key(detail["selected"]), key(visual.get("variant"))
    counts = Counter(map(key, options))
    return bool(selected and other and selected != other and counts[selected] == counts[other] == 1)


def _sheet_note(out, review):
    sheet = review.get("sheet_check") or {}
    if (review.get("technical") or {}).get("status")=="conflict" or review.get("reservation_check")=="source_conflict":
        return
    if sheet.get("summary") and not any(sheet["summary"] in issue for issue in out["issues"]):
        out["issues"].append(sheet["summary"])
    if out["status"] == "conflict":
        return
    if sheet.get("status") == "design_conflict":
        out.update(status="revise",action="先核对裁切图与本版零件的尺寸，再复核排样和装配。")
    elif sheet.get("status") == "nominal_fit" and out["status"] == "check":
        out["action"]="确认同款原片尺寸、厚度及每包张数，再计入切缝、试粘和备件用量。"


def _visual(out, visual):
    from . import m2_visual_catalog
    review = visual["review"]
    tech = review.get("technical") or {}
    out["offer"] = dict(site="JD", source=tech.get("summary", ""), heading=visual["product"], section=visual["heading"],
                        **{k: visual[k] for k in ("variant", "link", "quotes", "version",
                                                  "observed_at", "expires_at")})
    issues = out["issues"]
    for note in visual.get("excluded", []):
        dest = "其他商品" if note["different_product"] else "其他款式"
        issues.append("初筛时因先前款式与" + "、".join(note["conflicts"]) + "不符，已另看" + dest + "。")
    failures = m2_visual_catalog.scoped_checks(review, "fail")
    issues.extend("同款厂家资料不符，" + c["label"] for c in failures)
    for check in review["checks"]:
        if check["status"] == "fail":
            issues.append("商家标注不符，" + check["label"] + "。" + check.get("evidence", ""))
    if review.get("gaps"):
        issues.append("缺少同款依据，待核实" + "、".join(review["gaps"]) + "。")
    if review.get("power_check"):
        issues.append("需复核供电电流及余量。")
    placement = review.get("reservation_check")
    disputed = tech.get("status") == "conflict" or placement == "source_conflict"
    layout = review.get("layout_review") or {}
    usable = (tech.get("status")=="matched" and review.get("status")!="mismatch"
              and layout.get("basis")=="manufacturer" and bool(review.get("layout_note"))
              and len([d for d in tech.get("documents",[]) if d.get("same_variant") is True])==1)
    if disputed:
        issues.append("资料存在冲突，先核实同款图纸和版本，暂不据此改图。")
    elif usable:
        issues.append(review["layout_note"])
    elif placement == "oversize":
        issues.append("所列外形按轴向换向仍超出预留，须先查对含接口的尺寸图。")
    elif placement == "orientation_check":
        issues.append("至少一种轴向排列可能放入，仍需复核安装方向和走线。")
    changes = [] if disputed else review.get("design_reviews", [])
    issues.extend(d["summary"] for d in changes if d.get("summary"))
    if failures or review["status"] == "mismatch":
        out.update(status="conflict", action=("指定款式与要求冲突，请先核实指定条件，暂不替换。"
                   if visual.get("retry_allowed") is False else "暂不采用这款。按不符项另找候选，再核对同款资料。"))
    elif disputed:
        out.update(status="check", action="先核实对应款式、资料版本和实物尺寸，再评估是否调整设计。")
    elif usable and layout.get("status")=="reorient" and not any(d.get("status")=="resize" for d in changes):
        out.update(status="revise",action="先复核换向后的安装面和出线，再决定是否需要改动外壳。")
    elif placement == "oversize" or any(d.get("status") == "resize" for d in changes):
        out.update(status="revise", action="比较换款与调整布局。确认尺寸后再改图，复查装配和干涉。")
    else:
        out.update(status="check", action="核对同款图纸或实测值，确认接口、安装位置及包装数量。")
    _sheet_note(out,review)


def _row(n, item, raw, bound):
    if any(item.get(k) != raw.get(k) for k in ("name", "quantity")):
        raise ValueError("清单行已变化")
    part = raw.get("part", "")
    criteria = list(item.get("criteria", []))
    keys = ["fit_note", "processing_note"]
    if bound:
        keys.extend(["drive_target", "mounting_note", "seat_note", "stock_fit_note"])
    for key in keys:
        if item.get(key):
            criteria.append(item[key])
    if bound:
        criteria.extend(item.get("filament_notes", []))
        buy = bound[1]["buy"][n-1]
        if buy.get("stock_fit_note"):
            criteria.append(buy["stock_fit_note"])
    if not criteria:
        criteria.extend(x["value"] for x in raw.get("specs", []) if x.get("value"))
    out = dict(line=n, part=part, name=item["name"], quantity=item["quantity"],
               criteria=list(dict.fromkeys(criteria)), issues=[],
               effects=_effects(*bound[:2], n, part) if bound else [],
               status="unsearched", action="按本行要求检索具体款式，核对规格和每包数量。")
    study = item.get("study") or {}
    verified = _verified_choice(study)
    selected = verified["detail"]["selected"] if verified else ""
    visual = item.get("visual_review") or {}
    if selected:
        out.update(selected=selected, status="verified", action="确认下单款式与已核对的款式一致，再核包装数量和到货实物。")
    if visual.get("retained") is True and visual.get("status") == "candidate":
        if verified and _other_offer(verified, visual):
            # The printable companion has just one offer slot. Do not put
            # an alternative's purchase link beside the verified choice.
            alternate = dict(issues=[])
            _visual(alternate, visual)
            _sheet_note(out, verified["review"])
            note = {"conflict": "存在冲突", "revise": "需复核设计", "check": "仍待核对"}[alternate["status"]]
            out["issues"].append("另查的京东候选「" + visual["variant"] + "」" + note + "，未替换正式选型。"
                                 "该候选的链接和原文可在工作台查看。")
            out["issues"].extend("另查候选 · " + issue for issue in alternate["issues"])
        else:
            _visual(out, visual)
            if selected:
                out["issues"].insert(0, "京东候选可能对应已选款式，需复核新证据，未替换正式选型。")
    elif not selected:
        if history:=item.get("visual_history"):
            out.update(status="check",action="仅供回看。下单或采用参数前须重新检索，核对同款资料。")
            out["issues"].append("历史选项「"+history["variant"]+"」的商品记录已过期。")
            if history["conflicts"]:
                out["issues"].append("上次初筛曾与"+"、".join(history["conflicts"])+"不符，待重新核对。")
                if not history["retry_allowed"]:
                    out["action"]="上次指定款式存在冲突，须先复核原指定条件。"
        elif item.get("visual_refresh_due") or study.get("stage") == "historical" or study.get("offer_stale") or study.get("screen_stale"):
            out["action"] = "旧记录已失效，重新检索本行并核对款式。"
        elif study or any(c.get("candidates") for c in item.get("channels", [])):
            review = study.get("review") or {}
            follow = review.get("design_followup") or {}
            status = ("conflict" if review.get("status") == "mismatch" else
                      "revise" if review.get("status") == "blocked" and follow.get("needs_geometry") else "check")
            out.update(status=status, action=review.get("next") or "打开商品页，选定具体款式后核对参数。")
            if review.get("status") == "verified":
                out["action"] = "有多款符合硬性要求，先确认具体款式及包装数量。"
            if review.get("summary") and review.get("status") != "verified":
                out["issues"].append(review["summary"])
    if (not visual and not item.get("visual_history") and not item.get("visual_refresh_due")
            and study.get("stage")=="read" and not study.get("offer_stale") and not study.get("screen_stale")
            and len(study.get("choices",[]))==1):
        choice=study["choices"][0]
        detail=choice.get("detail") or {}
        if detail.get("version") and detail.get("selected") and not detail.get("stale"):
            _sheet_note(out,choice.get("review") or {})
    return out


def _servo_rechecks(bound, rows, items):
    """Link an advisory to the released channel. No merchant value becomes a reading."""
    if not bound or bound[2] or not any(r.get("offer") for r in rows):
        return []
    from . import m1_servo
    report, book = bound[:2]
    tests = [t for t in book.get("tests", []) if t.get("id") == "unloaded"]
    if len(tests) != 1 or book.get("assembly_sha256") != (report.get("motion") or {}).get("source_sha256"):
        return []
    channels = m1_servo.channels(report)
    parts = Counter(r["part"] for r in rows)
    hints = []
    for row, item in zip(rows, items):
        part = row["part"]
        offer = row.get("offer")
        if (not offer or not part or parts[part] != 1 or item.get("part") != part or
                row.get("selected") or row["status"] == "conflict" or (item.get("study") or {}).get("choices")):
            continue
        visual = item.get("visual_review") or {}
        review = visual.get("review") or {}
        if (visual.get("version") != offer["version"] or review.get("status") != "blocked" or
                (review.get("technical") or {}).get("status") == "conflict" or
                review.get("reservation_check") == "source_conflict"):
            continue
        matches = [c for c in channels if c["part"] == part]
        if len(matches) != 1:
            continue
        c = matches[0]
        if not {part,c["controller"]}.issubset(tests[0].get("parts", [])):
            continue
        controls = [v for v in review.get("design_reviews", []) if v.get("area") == "control"]
        if len(controls) != 1 or controls[0].get("status") != "check":
            continue
        signals = controls[0]["signals"]
        scales = [s for s in signals if s.get("kind") == "servo_scale" and s.get("basis") == "linear_assumption"]
        pulses = [s for s in signals if s.get("kind") == "servo_pulse" and s.get("status") == "check"]
        if len(scales) != 1 or len(pulses) != 1:
            continue
        s, p = scales[0], pulses[0]
        a, b = c["range_deg"]
        target = abs(b-a)
        if (abs(s["target_deg"]-target) > 1e-6 or
                [p["required_min"], p["required_max"]] != c["limits_us"]):
            continue
        risk = ("可能摆动不足" if s["high_deg"] < target else
                "可能超出目标，需检查限位与干涉" if s["low_deg"] > target else
                "估算范围覆盖目标，仍需实测")
        text = (f"关节目标 {a:g}° 到 {b:g}°，总行程 {target:g}°。按候选款标注线性估算约 "
                f"{s['low_deg']:g}–{s['high_deg']:g}°，{risk}。")
        hints.append(dict(line=row["line"], part=part, pin=c["pin"], version=offer["version"], text=text))
    return hints


def project(store, state, active, sheet, preview):
    """Version all evidence, including visual receipts which do not change the order ID."""
    if not sheet:
        return None
    try:
        order = state.get("purchase")
        if (not order or not order["items"] or order["revision"] != state["revision"]
                or sheet["revision"] != state["revision"] or not re.fullmatch("[a-f0-9]{32}", sheet["id"])
                or len(order["items"]) != len(sheet["items"])):
            return None
        try:
            bound = _bind(store, state, active, order, preview)
        except _ERRORS:
            bound = None
        rows = [_row(n, item, raw, bound) for n, (item, raw) in enumerate(zip(sheet["items"], order["items"]), 1)]
        counts = Counter(r["status"] for r in rows)
        labels = (("conflict", "有冲突"), ("revise", "复核设计"), ("check", "待核对"),
                  ("unsearched", "待检索"), ("verified", "规格已核对"))
        summary = f"共 {len(rows)} 项，" + "，".join(f"{counts[k]} 项{v}" for k, v in labels if counts[k])
        deadlines = [datetime.fromisoformat(v) for v in
                     [sheet.get("next_expiry"), *(r.get("offer", {}).get("expires_at") for r in rows)] if v]
        if deadlines and min(deadlines) <= datetime.now(timezone.utc):
            return None
        candidate = bound[2] if bound else ""
        result = dict(project=store.base.name, revision=state["revision"], sheet=sheet["id"],
                      scope="candidate" if candidate else "release" if bound else "order", candidate=candidate,
                      summary=summary, title=bound[0]["design"]["title"] if bound else store.base.name,
                      expires_at=min(deadlines).isoformat() if deadlines else "", rows=rows)
        if hints := _servo_rechecks(bound, rows, sheet["items"]):
            result["servo_rechecks"] = hints
            for hint in hints:
                rows[hint["line"]-1]["effects"].append(
                    f"若实物与候选款一致，空载复核 GPIO{hint['pin']}。{hint['text']}只记录实测，不要扩大脉宽。")
        result["version"] = digest([result, order, sheet, state.get("facts"), m2_interfaces.pins(store), state.get("_generation"),
                                    bound[3] if bound else None])
        return result
    except _ERRORS:
        return None
