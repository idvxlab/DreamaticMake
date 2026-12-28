"""Carry a consultation's static probe assumptions, never an approval or a binding."""
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re

from . import m2_assets, m2_candidate_fit as fit, m2_resources as resources
from .m1_reserve_solids import _vector
from .m1_rules import digest
from .m1_store import _check


def _require(valid):
    if not valid:
        raise ValueError("试排记录不完整或来源已变更")


def _asset(store, ident):
    # Same precedence as asset_folder, without creating either library on a read.
    private = store.meta / "private-assets"
    if private.exists():
        _check(private, directory=True)
        if (private / ident).exists():
            return m2_assets.get_asset(private, ident)
    root = Path(os.environ.get("ZHIZAO_LIBRARY") or resources.ROOT / ".runs/resources")
    return m2_assets.get_asset(root, ident)


def _receipts(store, traces):
    """Do not silently fall back to an older probe if a later one is damaged."""
    folder = store.meta / "operations"
    seen = set()
    for trace in traces:
        if trace["name"] != "measure":
            continue
        ident = trace["id"]
        _require(re.fullmatch("[0-9a-f]{32}", ident) and ident not in seen)
        seen.add(ident)
        _check(folder, directory=True)
        path = folder / (ident + ".json")
        _check(path)
        _require(path.stat().st_size <= 8 * 1024 * 1024)
        op = json.loads(path.read_bytes())
        _require(digest(op["trace"]) == digest(trace))
        args, result = op["input"], op["result"]
        if trace["status"] == "ok":
            _require(digest(result) == trace["result_sha256"])
        poses = result.get("trial", {}).get("poses", [])
        if "probe" not in args and not any("probe" in p for p in poses):
            continue
        _require(trace["origin"] == "agent" and trace["status"] == "ok"
                 and trace["permission"] == "local" and trace["group"] == "geometry")
        resources.checked(resources.CATALOG["measure"]["input"], args)
        _require(not args.get("draft") and "draft" not in result and "published" not in result)
        _require(len(poses) == 1 and result["trial"]["automatic"] is False)
        _require(digest(fit._arguments(args)) == digest(poses[0]["pose"])
                 and digest(fit._bounds(args["probe"])) == digest(poses[0]["probe"]["bounds_mm"]))
        yield trace, args, result


def _bounds(measured):
    lo, hi, size = (_vector(measured[k]) for k in ("min", "max", "size"))
    _require(all(s > 0 and math.isclose(b-a, s, abs_tol=1e-6) for a,b,s in zip(lo,hi,size)))
    volume, count = measured["volume"], measured["solids"]
    _require(type(volume) in (int, float) and math.isfinite(volume) and volume > 0
             and type(count) is int and count > 0)
    return dict(min=lo, max=hi, size=size, volume=volume, solids=count)


def _row(trace, args, result, project, revision, assembly, parts, asset):
    trial = result["trial"]
    pose = trial["poses"][0]
    comparison, probe = pose["comparison"], pose["probe"]
    part = args["a"]
    _require(all(v["project"] == project for v in (trace, trial))
             and all(type(v["revision"]) is int and v["revision"] == revision for v in (trace, result, trial))
             and part in parts and part == result["part"] == trial["part"] == comparison["part"]
             and assembly == trial["assembly_sha256"] == comparison["assembly_sha256"])
    _require(args["candidate"] == trial["candidate"] == asset["id"]
             and trial["candidate_sha256"] == asset["step_sha256"]
             and trial["reference_only"] is m2_assets.reference_only(asset))
    _require(comparison["complete"] is True and probe["complete"] is True
             and probe["assumption"] is True and probe["checked_parts"] == len(parts))
    contacts, blockers = probe["contacts"], probe["blockers"]
    pairs = probe["pairs"]
    checked = {p["part"] for p in pairs}
    _require(part in checked and checked <= parts and len(checked) == len(pairs)
             and all(p["status"] in ("clear", "contact", "interference") for p in pairs)
             and contacts == [p["part"] for p in pairs if p["status"] == "contact"]
             and blockers == [p["part"] for p in pairs if p["status"] == "interference"]
             and probe["status"] == ("interference" if blockers else "contact" if contacts else "clear"))
    return dict(receipt=trace["id"], result_sha256=trace["result_sha256"], project=project,
                revision=revision, part=part, assembly_sha256=assembly, candidate=args["candidate"],
                candidate_sha256=asset["step_sha256"], reference_only=trial["reference_only"],
                rotation=args["rotation"], offset=args["offset"], probe=args["probe"],
                candidate_mm=_bounds(comparison["candidate_mm"]), contacts=contacts, blockers=blockers,
                status=probe["status"], assumption=True)


def _collect(store, state, active, traces, start=0):
    try:
        revision, project = state["revision"], store.base.name
        if (not revision or active.get("revision") != revision or active.get("project") != project
                or not isinstance(traces, list) or type(start) is not int or not 0 <= start < len(traces)):
            return []
        inputs = list(_receipts(store, traces[start:]))
        if not 1 <= len(inputs) <= 8:
            return []
        path = store.folder(state) / "assembly.step"
        _check(path)
        assembly = sha256(path.read_bytes()).hexdigest()
        _require((active.get("motion") or {}).get("source_sha256", assembly) == assembly)
        parts = {p["id"] for p in active["design"]["parts"]}
        _require(len(parts) == len(active["design"]["parts"]) and parts == set(active["measurements"]["parts"]))
        assets, rows = {}, []
        for trace, args, result in inputs:
            key = args["candidate"]
            if key not in assets:
                assets[key] = _asset(store, key)
            rows.append(_row(trace, args, result, project, revision, assembly, parts, assets[key]))
        return rows
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError):
        return []


def recent(store, state, active):
    """Project only the last completed answer against the current verified release, all or none."""
    run = state.get("last_run")
    if (not isinstance(run, dict) or state.get("last_status") != "answer" or run.get("readonly", True) is not True
            or run.get("evidence_scope") != "none" or run.get("base_revision") != state.get("revision")
            or run.get("evidence_revision") is not None or not isinstance(run.get("actions", []), list)
            or "build" in run.get("actions", [])):
        return []
    return _collect(store, state, active, run.get("tools"))


def current(store, state, active, work):
    """Use the current turn's published-baseline probes only, never an older answer or draft."""
    if (not isinstance(work, dict) or work.get("revision") != state.get("revision")
            or work.get("project", store.base.name) != store.base.name):
        return []
    return _collect(store, state, active, work.get("tool_history"), work.get("tool_start", 0))
