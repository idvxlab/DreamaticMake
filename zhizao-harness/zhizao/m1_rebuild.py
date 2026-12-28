"""Rebuild a released, offline assembly without transferring procurement or physical verdicts."""
from copy import deepcopy
import json
from pathlib import Path
import re

from . import m1_integration, m2_interfaces
from .m1_store import Store, _check


def _carry_loads(work, source):
    """Retain attributable design loads, never a previous specimen's scale reading."""
    rows = work["manual"]["systems"].get("moving_masses")
    if not rows:
        return
    from . import m6_drive_load
    declared = m6_drive_load._declared_masses(source)
    receipt = (source.get("systems", {}).get("drive_load") or {}).get("declared_masses")
    if not declared or declared != receipt:
        raise ValueError("原版单件载荷与需求无法相互核验，请在原项目复核质量后再复建。")
    origin = work["rebuild_origin"]
    for i, row in enumerate(rows):
        key = row["part"]
        if row["basis"] == "assumption":
            continue
        grams = declared[key]["mass_g"]
        quote = m6_drive_load.inherited_requirement(key, grams, origin["revision"])
        origin.setdefault("moving_masses", {})[key] = grams
        work["requests"].append(quote)
        rows[i] = dict(part=key, mass_g=grams, basis="inherited", revision=1,
                       quote=quote, origin_revision=origin["revision"])


def original(root,design):
    """A loose design file has no authority to supply a parts list or provenance."""
    match=re.fullmatch(r"r(\d+)-m1-[0-9a-f]{32}",root.name)
    if not match or root.parent.name!="deliveries" or not (root.parent.parent/".m1"/"state.json").is_file():
        return None
    _check(root.parent.parent/".m1",directory=True)
    store=Store(root.parent.parent)
    state=store.read()
    revision=int(match[1])
    if store.at(state,revision)!=root or not store.verify(state,revision)["ok"]:
        raise ValueError("原项目的交付记录已改变。")
    source=json.loads((root/"engineering.json").read_bytes())
    if source["project"]!=store.base.name or source["revision"]!=revision or source["design"]!=design:
        raise ValueError("复建设计与原交付版本不一致。")
    return source,state


def seed(work,store):
    """Import only matching design inputs into a new project, never its old evidence."""
    if not work["manual"].get("systems") or work["revision"]:
        return
    release=original(Path(work["manual_root"]),work["manual"])
    if not release:
        return
    source,state=release
    integration=source.get("integration") or {}
    if not (integration.get("offline") and integration.get("layout") and integration.get("bill_hash")
            and source.get("trial",{}).get("available")):
        return
    order=state.get("purchase") or {}
    revision=source["revision"]
    if (state["revision"]!=revision or order.get("revision")!=revision or not order.get("offline")
            or integration.get("project")!=source["project"] or integration.get("revision")!=revision
            or not order.get("items") or m1_integration._bill_hash(order["items"])!=integration["bill_hash"]):
        raise ValueError("原项目的本版离线清单已变更或缺失，不能据此复建整机。")
    if source.get("interfaces") or m2_interfaces.pins(store) or source.get("facts"):
        raise ValueError("原项目或目标已有专属接口或实测依据，请在原项目复核，不能自动移用。")
    keys=("part","name","quantity","query","detail","specs","specified")
    items=[{**{k:deepcopy(row[k]) for k in keys if k in row},"urls":[]} for row in order["items"]]
    work.update(layout=m1_integration.normalize(deepcopy(integration["layout"])),offline=True,
                prior_cycles=integration.get("expected_cycles"),source_items=items,
                prior_two_sided_return=integration.get("two_sided_return",False),
                rebuild_origin=dict(project=source["project"],revision=revision,
                                    manifest_sha256=state["history"][revision-1]["sha256"],
                                    bill_hash=integration["bill_hash"]))
    _carry_loads(work,source)


def validate(work,report,shopping):
    origin=work["rebuild_origin"]
    if origin.get("moving_masses"):
        data = (report.get("systems", {}).get("drive_load") or {}).get("declared_masses", {})
        if {k:v["mass_g"] for k,v in data.items() if v.get("mass_source")=="inherited"} != origin["moving_masses"]:
            raise ValueError("复建时原版指定载荷已变化，请核对原交付的运动件和质量。")
    checks=report.get("integration",{})
    if (report.get("rebuild_origin")!=origin or not checks.get("offline") or not shopping
            or checks.get("bill_hash")!=origin["bill_hash"]
            or m1_integration._bill_hash(shopping["items"])!=origin["bill_hash"]
            or not report.get("trial",{}).get("available")):
        raise ValueError("复建清单、整机检查或试制包与来源不一致，未发布。")
