"""A project has one atomically published state and immutable delivery folders."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
import re
import sys
from pathlib import Path
import tempfile
from time import monotonic, sleep
from uuid import uuid4

from . import __version__
from . import receipts
from .capabilities import build, catalog, normalize
from .planner import ROOT, SCHEMA, plan
from .context import find_pages, pending_turn, planner_context
from .workshop import checklist, observation_intent, record_observation
from .report import render
from .intents import local_intent
from .manual import ManualPageError, carry_bookmark, manual_intent, position
from .reuse import copy_geometry, digest, file_hash, impact, physical_parts, reusable_geometry, tool_signature


class InvalidAssembly(ValueError):
    """A generated recipe needs revision before it can be published."""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stage(name):
    call = os.environ.get("ZHIZAO_STAGE_CALL_ID")
    if call:
        print(json.dumps({"event":"dsh.tool.stage", "callId":call, "stage":name, "at":now()}),
              file=sys.stderr, flush=True)


def write_json(path, data):
    if receipts.capture_state(path,data):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def append_event(project, data):
    packet = {"at": now(), **data}
    if receipts.capture_event(project,packet):
        return
    with (project / ".zhizao" / "events.jsonl").open("a", encoding="utf-8") as output:
        output.write(json.dumps(packet, ensure_ascii=False) + "\n")


@contextmanager
def locked(project, wait_seconds=0):
    work = project / ".zhizao"
    work.mkdir(parents=True, exist_ok=True)
    with (work / "writer.lock").open("a+b") as lock:
        if lock.seek(0, 2) == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            acquire = lambda: msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            release = lambda: msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            acquire = lambda: fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            release = lambda: fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        deadline = monotonic()+wait_seconds
        while True:
            try:
                acquire()
                break
            except OSError as error:
                if monotonic() >= deadline:
                    raise ValueError("项目正在处理另一项修改；稍后重试，当前版本仍可查看。") from error
                sleep(0.05)
        try:
            receipts.recover(work,write_json)
            yield work
        finally:
            lock.seek(0)
            release()


def state(project):
    provisional = receipts.local_state(project)
    if provisional is not None:
        return provisional
    p = project / ".zhizao" / "state.json"
    return read_json(p) if p.is_file() else {"revision": 0, "delivery": None, "pending": None, "completed": {}}


def current(project, record):
    if not record["delivery"]:
        return {}
    path = manifest_path(project, record)
    if record.get("manifest_sha256") and file_hash(path) != record["manifest_sha256"]:
        raise ValueError("本版 manifest.json 与发布摘要不一致。可用 verify 查看，或用原始规格生成新版本。")
    return read_json(path)


def manifest_path(project, record):
    directory = (project / record["delivery"]).resolve()
    root = (project / "deliveries").resolve()
    if not directory.is_relative_to(root) or directory == root:
        raise ValueError("项目状态中的交付目录超出本项目。")
    return directory / "manifest.json"


def summary(project, record=None, active=None):
    record = state(project) if record is None else record
    active = current(project, record) if active is None else active
    return {**record, "project": str(project), "kind": active.get("kind"), "params": active.get("params"),
            "entry": str(project / record["delivery"] / "index.html") if active else None,
            "steps": [{"id": s["id"], "title": s["title"]} for s in active.get("steps", [])],
            "inventory": active.get("inventory", {}), "artifacts": active.get("artifacts", {})}


def assistance(project, record, action):
    active = current(project, record)
    if not active:
        return {"status": "no_design_yet", "message": "先描述要做的东西、手头已有零件和关键尺寸。"}
    if action == "shopping":
        sourcing = read_json(project / record["delivery"] / "procurement.json")
        from .purchase_links import reviewed_products, shopping_lines
        for row in sourcing["items"]:
            if "purchase_products" not in row:
                row["purchase_products"] = reviewed_products(row)
        return {"status": "shopping", "revision": record["revision"], "items": [
            {k: row.get(k) for k in ("id", "name", "model", "to_buy", "unit", "selection_note", "purchase_products")}
            for row in sourcing["items"] if (row.get("to_buy") or 0) > 0],
                "shopping_lines": shopping_lines(sourcing["items"]),
                "to_confirm": [c["basis"] for c in checklist(active, record) if "采购" in c["name"]
                               and (c["workshop"] or {}).get("outcome") != "pass"],
                "source_bom": active["artifacts"].get("source_bom")}
    step = next((s for s in active["steps"] if s["id"] not in record["completed"]), None)
    bookmark = {}
    status = "next_step" if step else "reported_complete"
    if record.get("manual_bookmark") and active["artifacts"].get("manual"):
        manual, step = position(project, record, active)
        if manual["mode"] != "unmarked":
            status = "next_step" if manual["resume_page"] else "manual_end"
        bookmark = {"manual": manual, "delivery": str(project / record["delivery"])}
    workshop = checklist(active, record)
    return {"status": status, "step": step, **bookmark,
            "revision": record["revision"], "pending": record["pending"],
            "checks_to_confirm": [c["name"] for c in workshop if (c["workshop"] or {}).get("outcome") != "pass"],
            "reported_problems": [c["workshop"] for c in workshop if (c["workshop"] or {}).get("outcome") == "fail"]}


def expect_revision(record, revision):
    if revision is not None and record["revision"] != revision:
        raise ValueError(f"当前是 R{record['revision']}，操作来自 R{revision}。请打开最新版本再记录。")


def manual_page(project, record, mode, page):
    active = current(project, record)
    if not active:
        raise ValueError("请先生成带官方装配手册的工程。")
    manual, _ = position(project, record, active, mode, page)
    if mode != "show":
        write_json(project / ".zhizao/state.json", record)
    return {"status": "manual_bookmark" if mode == "show" else "manual_bookmark_saved",
            "revision": record["revision"], "delivery": str(project / record["delivery"]), "manual": manual}


def observe(project, record, measurement):
    entry = record_observation(current(project, record), record, **measurement, timestamp=now())
    write_json(project / ".zhizao/state.json", record)
    return {"status": "observation_saved", "observation": entry}


def progress(project, record, ids, note):
    active = current(project, record)
    valid = {s["id"] for s in active.get("steps", [])}
    invalid = set(ids).difference(valid)
    if invalid or not ids:
        raise ValueError(f"请指定当前版本的步骤 ID。可选：{', '.join(sorted(valid))}")
    for ident in ids:
        record["completed"][ident] = {"revision": record["revision"], "time": now(), "note": note}
    write_json(project / ".zhizao/state.json", record)
    return {"status": "progress_saved", **summary(project)}


def files(folder, checked=None):
    cached = checked or {}
    result = {}
    for p in sorted(folder.rglob("*")):
        if p.is_file() and p != folder / "manifest.json":
            rel = p.relative_to(folder).as_posix()
            result[rel] = cached.get(rel) or file_hash(p)
    return result


def verify(project, checked=None):
    stage("integrity")
    record = state(project)
    if record.get("manifest_sha256"):
        path = manifest_path(project, record)
        if not path.is_file() or file_hash(path) != record["manifest_sha256"]:
            return {"status": "changed", "revision": record["revision"], "changed_files": ["manifest.json"]}
    active = current(project, record)
    if not active:
        raise ValueError("还没有交付版本。")
    actual = files(project / record["delivery"], checked)
    changed = sorted(k for k in actual.keys() | active["hashes"].keys() if actual.get(k) != active["hashes"].get(k))
    return {"status": "changed" if changed else "verified", "revision": record["revision"],
            "file_count": len(actual), "changed_files": changed}


def inventory_rows(rows, old_inventory, updates):
    inventory = dict(old_inventory)
    aliases = {}
    reported = set()
    for row in rows:
        for key in ("id", "name", "label", "model"):
            if row.get(key):
                aliases.setdefault(str(row[key]).casefold(), set()).add(row["id"])
    for item in updates:
        candidates = aliases.get(str(item["item"]).casefold(), set())
        if len(candidates) != 1:
            raise ValueError("库存项无法唯一匹配：" + str(item["item"]) + "。可用零件 ID：" + ", ".join(r["id"] for r in rows))
        q = item["qty"]
        if type(q) is not int or q < 0:
            raise ValueError("已有数量须为非负整数。")
        part = candidates.pop()
        inventory[part] = q
        reported.add(part)
    for row in rows:
        if row["id"] in reported:
            row.pop("material_stock_review", None)
        row["owned_qty"] = inventory.get(row["id"], 0)
        row["remaining_qty"] = max(0, row["qty"] - row["owned_qty"])
    return inventory


def carry_inventory(old, rows, new_parts=None, staging=None, recipe=None, requirements=None):
    from .materials import print_stock_review
    previous = {r["id"]: r for r in old.get("bom", [])}
    old_parts = physical_parts(old.get("params", {})) if recipe else {}
    new_shapes = physical_parts(recipe) if recipe else {}
    kept = {}
    for row in rows:
        key = row["id"]
        row.pop("fit_review", None)
        row.pop("material_stock_review", None)
        if key not in old.get("inventory", {}) or key not in previous:
            continue
        before = previous[key]
        if row.get("action") == before.get("action") == "print":
            review = print_stock_review(old,before,row,requirements or {})
            if review:
                kept[key] = 0
                row["material_stock_review"] = review
                continue
        if row.get("action") == "print" and old["inventory"][key]:
            old_stl = old.get("artifacts", {}).get("parts", {}).get(key, {}).get("stl")
            new_stl = (new_parts or {}).get(key, {}).get("stl")
            if not old_stl or not new_stl or old.get("hashes", {}).get(old_stl) != file_hash(staging / new_stl):
                continue
        # A stable purchased SKU keeps its count. A new model, unbranded
        # specification, or changed printable geometry requires re-confirmation.
        same_model = row.get("model") and row.get("model") == before.get("model")
        same_spec = row.get("spec") == before.get("spec")
        if key in old_parts and old_parts[key] != new_shapes.get(key):
            continue
        if same_model and key in new_shapes and old_parts.get(key) == new_shapes[key] and old["inventory"][key]:
            kept[key] = old["inventory"][key]
            if not same_spec:
                row["fit_review"] = f"{row['name']} 已有 {kept[key]} 件。建模外形、接口与声明电气参数一致，规格说明有改动，请与手中实物核对。"
            elif before.get("fit_review"):
                row["fit_review"] = before["fit_review"]
            continue
        if row.get("action") == before.get("action") and (same_spec and row.get("model") == before.get("model")
                or same_model and row.get("action") == "buy" and row.get("source") and row.get("source") == before.get("source")):
            kept[key] = old["inventory"][key]
    return kept


def build_revision(project, record, decision, request, metrics, live=False, progress_changed=False):
    from .sourcing import canonical_offer, source_bom
    from .materials import material_inputs, material_state, reuse_study, write_materials
    try:
        active = current(project, record)
    except (ValueError, FileNotFoundError):
        if metrics.get("route") != "specification" or not decision.get("kind"):
            raise
        # A complete, newly supplied specification can rebuild without trusting the damaged manifest.
        active = {}
        metrics["recovered_from_manifest"] = record["revision"]
    kind = decision["kind"] or active.get("kind")
    same_kind = kind == active.get("kind")
    params = dict(active["params"]) if same_kind else {}
    params.update({item["name"]: item["value"] for item in decision["changes"]})
    material_updates=material_inputs(decision)
    try:
        if decision.get("recipe_json"):
            if kind != "recipe":
                raise ValueError("仅自定义装配接受 recipe_json。")
            params = json.loads(decision["recipe_json"])
            material_updates=material_inputs(decision,params)
        params = normalize(kind, params)
    except ValueError as error:
        if kind == "recipe":
            raise InvalidAssembly(str(error)) from error
        raise
    signature = tool_signature(kind)
    requirements,options=material_state(active if same_kind else {},material_updates)
    material_only=bool(material_updates and same_kind and active.get("params")==params)
    if material_only:
        # A workshop assessment is about the actual released solids, including older engine releases.
        signature=active.get("geometry_signature")
    previous = project / record["delivery"] if active else None
    planning_sources = decision.get("planning_sources")
    if planning_sources is None and previous and same_kind and active.get("research_fingerprint"):
        old_sources = previous / "research.json"
        if old_sources.is_file() and file_hash(old_sources) == active["hashes"].get("research.json"):
            planning_sources = read_json(old_sources)
    research_fingerprint = digest(planning_sources) if planning_sources else None
    draft = record.get("draft_inputs", [])
    use_draft = bool(draft and request and (not same_kind or params != active.get("params") or
                     not any(decision.get(k) for k in ("owned", "offer", "material_options", "material_requirements"))))
    checked = {}
    reuse = bool(previous and reusable_geometry(previous, active, kind, params, signature, checked))
    rewire = False
    if same_kind and kind == "recipe" and not reuse:
        from .recipe import only_circuit_changed
        if only_circuit_changed(active["params"], params):
            rewire = reusable_geometry(previous, active, kind, active["params"], signature, checked)
    if material_only and not reuse:
        raise ValueError("当前版本的 CAD 文件无法通过摘要核对。请先运行 verify，恢复基线后再做材料研究。")
    slice_receipts={}
    from .inspections import saved_slices
    for (part,material),(receipt,_) in saved_slices(project,record,active).items():
        slice_receipts.setdefault(part,{})[material]=receipt
    material_rules=file_hash(Path(__file__).with_name("materials.py"))
    def material_key(requirements):
        return digest([requirements,options,{k:digest(v) for k,v in slice_receipts.items()},material_rules])
    material_fingerprint=material_key(requirements)
    survey = None
    if previous:
        source = previous / "procurement.json"
        if source.is_file():
            checked["procurement.json"] = file_hash(source)
            if checked["procurement.json"] == active.get("hashes", {}).get("procurement.json"):
                survey = read_json(source)
    offer = decision.get("offer")
    repeated_check = None
    refresh = bool(decision.get("refresh"))
    if reuse and offer and not refresh and survey:
        target = canonical_offer(offer)
        observed = next((r for r in survey["items"] if r["id"] == offer["item"]), {})
        matching = [c for c in observed.get("offer_checks", []) if target.get("url") and
                    (c.get("url"), c.get("variant")) == (target["url"], target["variant"]) and
                    (not live or c.get("observed_at"))]
        if matching:
            repeated_check = matching
    if reuse and ((not live and not offer) or repeated_check):
        preview_rows = [dict(r) for r in active["bom"]]
        preview_inventory = inventory_rows(preview_rows, active["inventory"], decision.get("owned", []))
        if (preview_inventory == active["inventory"] and active.get("harness_version") == __version__
                and all(a.get("material_stock_review")==b.get("material_stock_review") for a,b in zip(preview_rows,active["bom"]))
                and not use_draft
                and research_fingerprint == active.get("research_fingerprint")
                and material_fingerprint == active.get("material_fingerprint")
                and verify(project, checked)["status"] == "verified"):
            if record.get("pending") or progress_changed:
                record["pending"] = None
                write_json(project / ".zhizao/state.json", record)
            metrics.update(cad_reused=True, unchanged=True, cad_s=0, procurement_s=0)
            return {"status": "delivery_reused", **summary(project), "metrics": metrics,
                    **({"offer_checks": repeated_check} if repeated_check else {})}
    started = monotonic()
    work = project / ".zhizao"
    with tempfile.TemporaryDirectory(dir=work, prefix="build-") as temp:
        staging = Path(temp) / "delivery"
        staging.mkdir()
        cad_start = monotonic()
        stage("geometry_reuse" if reuse or rewire else "geometry")
        if reuse:
            cad = copy_geometry(previous, staging, active)
        else:
            try:
                if rewire:
                    from .recipe import rewire_recipe
                    cad = rewire_recipe(params, previous, staging, active["cad_files"])
                else:
                    cad = build(kind, params, staging)
            except ValueError as error:
                if kind == "recipe":
                    raise InvalidAssembly(str(error)) from error
                raise
            if kind == "recipe":
                write_json(staging / "recipe.json", params)
                cad["artifacts"]["recipe"] = "recipe.json"
        failures = []
        for c in cad["checks"]:
            if c.get("status") == "fail":
                measured = f" {c['value']} {c.get('unit', '')}" if c.get("value") is not None else ""
                failures.append(f"{c['name']}{measured}。{c.get('basis', '')}")
        if failures:
            error_type = InvalidAssembly if kind == "recipe" else ValueError
            raise error_type("几何检查失败：" + "；".join(failures))
        cad_files = sorted(f.relative_to(staging).as_posix() for f in staging.rglob("*") if f.is_file())
        metrics["cad_s"] = round(monotonic() - cad_start, 3)
        metrics["cad_reused"] = bool(reuse or rewire)
        if rewire:
            metrics["cad_reuse_scope"] = "mechanical"
        carried = carry_inventory(active, cad["bom"], cad["artifacts"].get("parts"), staging,
                                  params if kind == "recipe" else None, requirements) if same_kind else {}
        inventory = inventory_rows(cad["bom"], carried, decision.get("owned", []))
        for row in cad["bom"]:
            if not row["owned_qty"]:
                row.pop("fit_review", None)
        old_rows = {r["id"]: r for r in active.get("bom", [])} if same_kind else {}
        for row in cad["bom"]:
            old = old_rows.get(row["id"], {})
            if all(old.get(k) == row.get(k) for k in ("spec", "name", "model")) and old.get("offers"):
                row["offers"] = list(old["offers"])
        if offer:
            row = next((r for r in cad["bom"] if r["id"] == offer["item"] and r["action"] == "buy"), None)
            if row is None:
                raise ValueError("该零件不是当前版本中的采购项。请在购物清单中选择零件 ID。")
            value = canonical_offer(offer)
            if not value.get("url"):
                raise ValueError("请使用淘宝、天猫、京东或亚马逊的完整商品详情链接。")
            selected = {"url": value["url"], "variant": value["variant"]}
            if selected not in row.setdefault("offers", []):
                row["offers"].append(selected)
        src_start = monotonic()
        stage("procurement")
        sourced = source_bom(cad["bom"], staging, live=live,
                             live_query_limit=0 if offer else None, force_refresh=refresh,
                             previous=survey)
        metrics["procurement_s"] = round(monotonic() - src_start, 3)
        metrics["source_metrics"] = sourced.get("metrics", {})
        steps = [dict(s, id=str(s.get("id") or f"step-{n:02}")) for n, s in enumerate(cad["steps"], 1)]
        if not steps:
            raise RuntimeError("交付不完整：缺少文件或装配步骤。")
        rev = record["revision"] + 1
        target = Path("deliveries") / f"r{rev:03}-{kind}-{uuid4().hex[:6]}"
        manifest = {**cad, "harness_version": __version__, "kind": kind, "params": params, "revision": rev, "time": now(), "request": request,
                    "note": decision.get("note", ""), "inventory": inventory, "steps": steps,
                    "procurement_artifacts": sourced.get("artifacts", []), "metrics": metrics,
                    "previous_delivery": record["delivery"], "previous_progress": record["completed"]}
        manifest["geometry_signature"] = signature
        inputs = list(active.get("design_inputs", [])) if same_kind else []
        if same_kind and not inputs and isinstance(active.get("request"), str) and active["request"]:
            inputs.append(active["request"])
        pending = record.get("pending") or {}
        if request and (not same_kind or params != active.get("params") or use_draft or pending.get("type") == "clarify"):
            for turn in [*({"request":s} for s in draft), *pending.get("earlier_turns", []), pending, {"request":request}]:
                message = turn.get("request")
                if isinstance(message, str) and message and message not in inputs:
                    inputs.append(message)
        if inputs:
            manifest["design_inputs"] = inputs
        manifest["cad_files"] = cad_files
        accepted_ids={r["id"] for r in cad["bom"]}|{"*"}
        explicit_req=material_updates.get("material_requirements",{})
        requirements={k:v for k,v in requirements.items() if k in accepted_ids or k in explicit_req}
        if not reuse:
            for part,profiles in list(slice_receipts.items()):
                rel=cad["artifacts"].get("parts",{}).get(part,{}).get("stl")
                if not rel or file_hash(staging/rel)!=next(iter(profiles.values()))["stl_sha256"]:
                    del slice_receipts[part]
        manifest.update(material_requirements=requirements,material_options=options,
                        material_fingerprint=material_key(requirements),slice_evidence=slice_receipts)
        stage("materials")
        material_start=monotonic()
        study_cache=reuse_study(previous,active,staging,manifest) if reuse else None
        manifest["artifacts"].update(write_materials(manifest,staging,study_cache=study_cache))
        metrics.update(materials_s=round(monotonic()-material_start,3),material_study_reused=bool(study_cache))
        manifest.pop("slice_evidence")
        if planning_sources:
            write_json(staging / "research.json", planning_sources)
            manifest["artifacts"]["research"] = "research.json"
            manifest["research_fingerprint"] = research_fingerprint
        manifest["hashes"] = files(staging)
        manifest["impact"] = impact(active, manifest, record["completed"])
        old_requirements=active.get("material_requirements",{})
        affected={r["id"] for r in cad["bom"] if
                  {**(old_requirements.get("*",{}) if r["action"]=="print" else {}),**old_requirements.get(r["id"],{})} !=
                  {**(requirements.get("*",{}) if r["action"]=="print" else {}),**requirements.get(r["id"],{})}}
        if affected:
            manifest["impact"]["material_review_parts"]=sorted(affected)
            for step in steps:
                ident=step["id"]
                if affected.intersection(step.get("parts",[])) and ident in manifest["impact"]["carried"]:
                    manifest["impact"]["review"][ident]=manifest["impact"]["carried"].pop(ident)
        render(staging, manifest, sourced)
        stage("publication")
        manifest["artifacts"]["entry"] = "index.html"
        manifest["hashes"]["index.html"] = file_hash(staging / "index.html")
        metrics["build_s"] = round(monotonic() - started, 3)
        write_json(staging / "manifest.json", manifest)
        (project / target.parent).mkdir(exist_ok=True)
        receipts.publishing_delivery(project,target,write_json)
        staging.rename(project / target)
    if use_draft:
        record.pop("draft_inputs", None)
    carry_bookmark(project / target, manifest, record)
    record.update(revision=rev, delivery=target.as_posix(), manifest_sha256=file_hash(project / target / "manifest.json"),
                  pending=record.get("pending") if draft and not use_draft else None, completed=manifest["impact"]["carried"])
    write_json(work / "state.json", record)
    return {"status": "delivery_created", **summary(project), "metrics": metrics,
            "checks": cad["checks"], "impact": manifest["impact"],
            **({"offer_checks": next(r["offer_checks"] for r in sourced["items"] if r["id"] == offer["item"])} if offer else {})}


def native_decision(request, ctx, active, materials):
    from .inspections import estimate_intent, only_slice
    from .materials import material_intent
    from .offers import product_intent
    decision = (manual_intent(request, active) or material_intent(request,active,ctx.get("pending")) or local_intent(request, ctx)
                or product_intent(request, active, ctx.get("pending")))
    if decision:
        return decision
    estimate = estimate_intent(request, active) if active else None
    if estimate:
        return estimate
    if active and materials and only_slice(request, active["artifacts"].get("parts", {})):
        return {"action": "slice"}
    measurement = observation_intent(request)
    if measurement:
        return {"action": "observe", "measurement": measurement}
    pages = find_pages(active, request)
    if pages:
        return {"action": "answer", "note": "\n".join(s["instruction"] for s in pages), "page_links": pages}
    return None


def researched_decision(request, ctx, active, live, work, metrics):
    from .research import answer_spec_question, collect
    planner_context(ctx, active, request)
    if active and any(word in request for word in ("切片", "耗料", "打印时间", "余料")):
        from .inspections import saved_slices
        ctx["print_estimates"] = [{"part":p, "material":m, **data["slicing"]["estimates"],
                                   "layer_mm": data["settings"]["layer_height"]}
                                  for (p,m),(data,_) in saved_slices(work.parent, state(work.parent), active).items()]
    stage("research")
    evidence = collect(request, live=live)
    metrics["research"] = evidence.pop("metrics")
    if any(evidence.values()):
        ctx["research"] = evidence
    lookup = answer_spec_question(request, evidence)
    if lookup:
        metrics["route"] = "catalog_fact"
        return lookup, None
    contract = [file_hash(ROOT / path) for path in ("prompts/system.md", "AGENTS.md", "prompts/recipe.md")]
    options = catalog()
    from .codex_backend import configured_model, REASONING_EFFORT
    key = digest({"request": request, "context": ctx, "catalog": options, "version": __version__,
                  "instructions": contract, "schema": digest(SCHEMA),
                  "planner": os.environ.get("ZHIZAO_PLANNER_BACKEND", "auto"), "model": configured_model(),
                  "effort": REASONING_EFFORT})
    memo = work / "plans" / (key + ".json")
    if memo.is_file():
        try:
            saved = read_json(memo)
        except (ValueError, UnicodeError):
            saved = None
        if isinstance(saved, dict) and saved.get("action") in SCHEMA["properties"]["action"]["enum"]:
            metrics["route"] = "cached_plan"
            return saved, memo
    stage("planning")
    decision, cost = plan(request, ctx, options)
    write_json(memo, decision)
    metrics.update(cost, route="codex")
    return decision, memo


def run(project, request=None, spec=None, live=False, expected_revision=None, request_id=None, request_payload=None):
    started = monotonic()
    with locked(project, wait_seconds=150 if request_id is not None else 0) as work:
        record = state(project)

        def operate():
            return _run_locked(project, work, record, request, spec, live, expected_revision, started)

        if request_id is None:
            return operate()
        payload = request_payload if request_payload is not None else {"operation":"run","request":request,"spec":spec,"live":live}
        return receipts.execute(work,request_id,{"input":payload,"expected_revision":expected_revision},record,write_json,operate)


def _run_locked(project, work, record, request, spec, live, expected_revision, started):
    expect_revision(record, expected_revision)
    metrics = {"calls": 0}
    action = None
    memo = None
    from .inspections import requested_slice, inspect_request
    requested_materials = requested_slice(request)
    try:
        if spec is None:
            active = current(project, record)
            snapshot = summary(project, record, active)
            ctx = {k: snapshot[k] for k in ("kind", "params", "steps", "inventory", "completed", "revision",
                   "pending", "observations", "draft_inputs") if k in snapshot}
            if active.get("material_requirements"):
                ctx["material_requirements"] = active["material_requirements"]
            ctx["parts"] = [{k: r[k] for k in ("id", "name", "model", "qty", "spec", "source", "fit_review")
                             if k in r and r[k] not in ("",None)} for r in active.get("bom", [])]
            decision = native_decision(request, ctx, active, requested_materials)
            if decision is None and active and not live:
                from .field_progress import previous_field
                decision = previous_field(work, request, record)
            if decision is None:
                decision, memo = researched_decision(request, ctx, active, live, work, metrics)
            else:
                metrics["route"] = "field_replay" if decision.get("field_replay") else "local"
                if decision.get("offer"):
                    from .research import URL
                    request = URL.sub(lambda _: decision["offer"]["url"], request)
                    live = bool(decision["offer"].get("item")) or live
        else:
            metrics["route"] = "specification"
            decision = {"action": "design", "kind": spec.get("kind", ""), "note": spec.get("note", ""),
                        "changes": [{"name": k, "value": v} for k, v in spec.get("params", {}).items()],
                        "owned": spec.get("owned", [])}
            if "recipe" in spec:
                decision["recipe_json"] = json.dumps(spec["recipe"], ensure_ascii=False)
            for key in ("material_requirements","material_options"):
                if key in spec:
                    decision[key]=spec[key]
            if "planning_sources" in spec:
                decision["planning_sources"] = spec["planning_sources"]
            if "offer" in spec:
                decision["offer"] = spec["offer"]
                decision["refresh"] = spec.get("refresh", False)
        action = decision["action"]
        if spec is None and action == "design" and ctx.get("research"):
            decision["planning_sources"] = ctx["research"]
        inventory_change = None
        reported = []
        if spec is None and active and action in ("shopping", "next", "status", "answer", "progress"):
            from .field_progress import asks_next, confirmed_steps
            reported = (decision["step_ids"] if metrics.get("route") == "local" and action == "progress"
                        else confirmed_steps(request, active["steps"]))
            # Materialize explicit operator facts together. If inventory validation
            # fails, the caller's completion map still describes the old release.
            additions = {ident: {"revision": record["revision"], "time": now(), "note": request}
                         for ident in reported if ident not in record["completed"]}
            staged = {**record, "completed": {**record["completed"], **additions}}
            if decision.get("owned"):
                update = {"action": "design", "kind": active["kind"], "changes": [],
                          "owned": decision["owned"], "note": "按用户报告更新已有物料。"}
                inventory_change = build_revision(project, staged, update, request, metrics,
                                                  progress_changed=bool(additions))
                record.update(staged)
            elif additions:
                write_json(work / "state.json", staged)
                record.update(staged)
            if action in ("next", "answer", "progress") and (reported or decision.get("owned") or action == "progress") and asks_next(request):
                action = "next"
            elif action == "progress" and not reported:
                action = "answer"
                decision = {**decision, "note": "请明确告诉我已经完成的步骤编号或标题。"}
        if action == "design":
            try:
                result = build_revision(project, record, decision, request, metrics, live)
            except InvalidAssembly as error:
                if spec is not None or memo is None:
                    raise
                repair_context = {**ctx, "rejected_recipe": decision.get("recipe_json"), "geometry_error": str(error)}
                stage("plan_repair")
                corrected, cost = plan(request, repair_context, catalog())
                metrics["repair"] = {"reason": str(error), **cost}
                metrics["calls"] += cost["calls"]
                decision, action = corrected, corrected["action"]
                if ctx.get("research"):
                    decision["planning_sources"] = ctx["research"]
                if action == "design" and corrected["kind"] == "recipe":
                    write_json(memo, decision)
                    try:
                        result = build_revision(project, record, decision, request, metrics, live)
                    except InvalidAssembly:
                        memo.unlink(missing_ok=True)
                        raise
                elif action not in ("clarify", "unsupported"):
                    memo.unlink(missing_ok=True)
                    raise InvalidAssembly("自动修订未能保持原工程范围。" + str(error)) from error
                else:
                    write_json(memo, decision)
        if action == "progress":
            if not reported:
                raise ValueError("当前没有可确认的工程步骤。")
            result = {"status": "progress_saved", **summary(project)}
        elif action == "manual_page":
            result = manual_page(project, record, decision["mode"], decision["page"])
        elif action == "pack":
            from .delivery_zip import pack_current
            result = pack_current(project, record)
        elif action == "estimate":
            from .inspections import estimate_print
            result = estimate_print(project, record, active, **decision["options"])
        elif action == "slice":
            result = inspect_request(project, record, active, request, requested_materials or ["PETG"])
        elif action == "observe":
            result = observe(project, record, decision["measurement"])
        elif action == "status":
            result = {"status": "project_status", **summary(project)}
        elif action in ("next", "shopping"):
            result = assistance(project, record, action)
        elif action == "answer":
            result = {"status": "answer", "revision": record["revision"], "message": decision["note"]}
            capture = not record["revision"] or bool(re.search(r"(?:请|先|帮我)记(?:录|住|下)|留给下(?:次|一版)|下版(?:用|采用)", request or ""))
            if capture and memo is not None and request and request not in record.get("draft_inputs", []):
                record.setdefault("draft_inputs", []).append(request)
                write_json(work / "state.json", record)
            if "page_links" in decision:
                result["page_links"] = decision["page_links"]
                result["delivery"] = str(project / record["delivery"])
        elif action in ("clarify", "unsupported"):
            record["pending"] = pending_turn(record.get("pending"), request, decision["note"], action)
            if request and request not in record.get("draft_inputs", []):
                record.setdefault("draft_inputs", []).append(request)
            if decision.get("offer"):
                record["pending"]["offer"] = decision["offer"]
            write_json(work / "state.json", record)
            result = {"status": action, "message": decision["note"], "revision": record["revision"]}
        elif action != "design":
            raise ValueError("无法执行的规划动作：" + str(action))
        if action == "design" and requested_materials:
            try:
                result["slicing"] = inspect_request(project, record, current(project, record), request, requested_materials)
            except (ValueError, OSError, RuntimeError) as error:
                result["slicing"] = {"status":"unavailable", "message":str(error)}
        if inventory_change:
            result["inventory_update"] = {k: inventory_change[k] for k in ("status", "revision", "inventory")}
            result["metrics"] = metrics
        if reported:
            result["reported_steps"] = reported
        if action == "next" and reported and inventory_change and not live:
            from .field_progress import remember_field
            remember_field(work, request, record, active, reported, decision["owned"], write_json)
        if decision.get("field_replay"):
            result["inventory_update"] = {"status": "already_recorded", "revision": record["revision"], "inventory": active["inventory"]}
            result["metrics"] = metrics
    except Exception as error:
        if isinstance(error, ValueError) and not isinstance(error, ManualPageError) and action != "pack" and (request or spec is not None):
            record["pending"] = pending_turn(record.get("pending"), request if request else spec, str(error), "correction")
            write_json(work / "state.json", record)
        append_event(project, {"status": "failed", "revision": record["revision"], "error": str(error)[:800],
                               "metrics": metrics, "elapsed_s": round(monotonic() - started, 3)})
        raise
    append_event(project, {"status": result["status"], "revision": record["revision"], "metrics": metrics,
                           "elapsed_s": round(monotonic() - started, 3)})
    return result
