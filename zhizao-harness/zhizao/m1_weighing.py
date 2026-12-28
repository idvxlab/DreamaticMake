"""Net mass of one moving part from a release-bound, unpowered fit observation.

Recalculate once at registration. Opening the workbench never runs CAD and
never mutates a published guide. Only a matching print can carry a weighing
to a new build, and its centre and inertia are always derived from that build.
"""
from .m1_rules import digest
from .m6_types import ident, num


def _parts(report):
    load = (report.get("systems") or {}).get("drive_load") or {}
    if (not load.get("assembly_sha256") or load.get("revision")!=report.get("revision")
            or load["assembly_sha256"]!=(report.get("motion") or {}).get("source_sha256")):
        return set()
    return {p for c in load.get("channels",[]) if c.get("peak_speed_deg_s") for p in c["parts"]}


def _print_key(report, part):
    row = ((report.get("systems") or {}).get("prints") or {}).get(part)
    if (not row or row.get("part")!=part or row.get("slice_status")!="pass"
            or not all(row.get(k) for k in ("source_sha256","stl_sha256","material","process","version"))):
        return None
    return digest([report["project"],part,{k:row.get(k) for k in (
        "source_sha256","stl_sha256","material","grade","filament_color","process","engine","version",
        "up","object_layers","support_layers")}])


def _value(fact):
    row = fact["weighing"]
    return dict(mass_g=num(row["mass_g"],"单件净质量（克）",.001,1e6),
                basis="操作者实测", measured_revision=fact["revision"],fact_id=fact["fact_id"])


def retained(report):
    """Do not infer that a purchased part is the same physical item from a model ID."""
    latest = {}
    for fact in report.get("facts",[]):
        if fact.get("weighing"):
            latest[fact["weighing"]["part"]] = fact
    return {k:_value(f) for k,f in latest.items()
            if f["revision"]<report["revision"] and f["test_id"]=="fit" and f["outcome"]=="observed"
            and f["weighing"].get("print_key") and _print_key(report,k)==f["weighing"]["print_key"]}


def _current(state, report):
    if not report.get("revision") or state.get("revision")!=report["revision"]:
        return {}
    release = state["history"][-1]["sha256"]
    parts = _parts(report)
    return {f["weighing"]["part"]:_value(f) for f in state.get("facts",[])
            if f.get("weighing") and f.get("revision")==report["revision"] and f.get("release")==release
            and f.get("test_id")=="fit" and f.get("outcome")=="observed"
            and f.get("assembly_sha256")==report["motion"]["source_sha256"]
            and f["weighing"]["part"] in parts and f["weighing"]["part"] in f["parts"]}


def _binding(report, values):
    return digest([report["project"],report["revision"],report["motion"]["source_sha256"], values])


def register(state, report, folder, data, fact):
    from . import m6_drive_load
    if (fact["revision"]!=state["revision"] or fact["revision"]!=report["revision"]
            or fact["test_id"]!="fit" or fact["outcome"]!="observed"
            or not isinstance(data,dict) or set(data)!={"part","mass_g"}):
        raise ValueError("请在当前版断电试装的观察记录中填写单件净质量。")
    key = ident(data["part"])
    if (key not in _parts(report) or key not in fact["parts"] or
            fact["assembly_sha256"]!=report["motion"]["source_sha256"]):
        raise ValueError("请单独称量本版可复算负载的运动零件。")
    # The fit checklist covers the whole assembly. Only this specimen was
    # weighed, so an unrelated part change should not invalidate the reading.
    fact["parts"] = [key]
    fact["weighing"] = dict(part=key,mass_g=num(data["mass_g"],"单件净质量（克）",.001,1e6),
                            print_key=_print_key(report,key))
    values = _current(state,report)
    values[key] = _value(fact)
    load = m6_drive_load.assess(folder,report,weighed={**retained(report),**values})
    state["measured_load"] = dict(binding=_binding(report,values),load=load,sha256=digest(load))


def projection(state, report):
    parts = _parts(report)
    if not parts:
        return {}
    values = _current(state,report)
    cache = state.get("measured_load") or {}
    projected = {}
    load = report["systems"]["drive_load"]
    if values and cache.get("binding")==_binding(report,values) and cache.get("sha256")==digest(cache.get("load")):
        load = projected["measured_drive_load"] = cache["load"]
    terms = {t["part"]:t for c in load["channels"] for t in c["included"]}
    rows = []
    for p in report["design"]["parts"]:
        key = p["id"]
        if key in parts:
            term = values.get(key) or terms.get(key) or {}
            basis = ("操作者实测" if term.get("measured_revision")==report["revision"] else
                     f"沿用 r{term['measured_revision']:03d} 称量" if term.get("measured_revision") else
                     term["basis"] if term.get("mass_source") in ("user","inherited","assumption") else
                     "试切估算" if term else "待称量")
            rows.append(dict(part=key,name=p["name"],mass_g=term.get("mass_g"),basis=basis))
    return dict(weighable_parts=rows,**projected)
