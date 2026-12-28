"""Workshop observations stay attached to the revision actually tested."""
from hashlib import sha256
import re


def check_id(name):
    return "check-" + sha256(name.encode()).hexdigest()[:10]


def checklist(manifest, record):
    latest = {o["check"]: o for o in record.get("observations", []) if o["revision"] == record["revision"]}
    stock = [{"name":"已有采购件复核 " + r["id"], "basis":r["fit_review"], "status":"pending",
              "value":None, "unit":""} for r in manifest.get("bom", []) if r.get("fit_review")]
    return [{**c, "id": check_id(c["name"]), "workshop": latest.get(check_id(c["name"]))}
            for c in [*manifest.get("checks", []), *stock] if c["status"] == "pending"]


def record_observation(manifest, record, name, outcome, note, timestamp):
    checks = checklist(manifest, record)
    selected = next((c for c in checks if name in (c["id"], c["name"])), None)
    if selected is None:
        raise ValueError("请使用本版 checks 中的实物检查名称或 ID。")
    if outcome not in ("observed", "pass", "fail") or not isinstance(note, str) or not note.strip():
        raise ValueError("观察结果需要实测说明，并指定 observed、pass 或 fail。")
    entry = dict(revision=record["revision"], check=selected["id"], name=selected["name"], outcome=outcome,
                 note=note.strip(), at=timestamp, source="operator")
    last = selected["workshop"]
    if last and all(last[k] == entry[k] for k in ("outcome", "note")):
        return last
    record.setdefault("observations", []).append(entry)
    return entry


def observation_intent(text):
    # Only a complete form with an explicit check and outcome is deterministic.
    match = re.fullmatch(r"(?:实测记录|试装记录)[：: ]+(.+?)[，,：: ]+(通过|未通过|观察)[，,：: ]+(.+)", text.strip())
    if not match:
        return None
    return {"name": match[1].strip(), "outcome": {"通过":"pass", "未通过":"fail", "观察":"observed"}[match[2]],
            "note": match[3].strip()}
