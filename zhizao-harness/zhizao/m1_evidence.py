"""Lossless planner projections relative to one explicit, unmodified release."""
import json


def _encoded(value):
    # Python equality conflates False, 0 and 0.0. Compare what the planner sees.
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def _index(checks):
    if not isinstance(checks, list):
        return None
    result = {}
    for check in checks:
        key = check.get("id") if isinstance(check, dict) else None
        if not isinstance(key, str) or not key or key in result:
            return None
        result[key] = check
    return result


def _checks(base, checks):
    target = _index(checks)
    if not base or target is None:
        return None
    removed = [key for key in base if key not in target]
    added = [key for key in target if key not in base]
    changed, retained = [], []
    for key, check in target.items():
        if key not in base:
            retained.append(check)
        elif _encoded(base[key]) != _encoded(check):
            retained.append(check)
            changed.append(key)
        elif check.get("status") in ("pass", "pending"):
            # Preserve the order and every verdict in ordinary checks lists.
            retained.append({"id": key, "status": check["status"]})
        else:
            # Always surface failures and unfamiliar verdicts in full.
            retained.append(check)
    return retained, dict(base="published.checks", removed=removed, added=added, changed=changed)


def _measurements(base, values):
    if not isinstance(base, dict) or not base or not isinstance(values, dict):
        return None
    # Never infer unchanged geometry from the design, part IDs or a digest.
    # In particular, keep the readback revision even if every dimension agrees.
    retained = {key: value for key, value in values.items()
                if key == "readback_from_revision" or key not in base or _encoded(value) != _encoded(base[key])}
    return retained, dict(base="published.measurements", removed=[k for k in base if k not in values])


def project(published, observations, history):
    """Every reference resolves inside this payload. No chaining between attempts."""
    from .m2_resources import compact

    base_checks = _index(published.get("checks"))
    base_measurements = published.get("measurements", {})
    # m1 already paginates the prior candidate when it is handed to a new run.
    prior_page = compact(base_measurements)
    rows = []
    for source, observation in zip(history, observations, strict=True):
        row = dict(observation)
        # The short activity view keeps only older failures. A delta must instead
        # use the complete check list, or it would falsely report removed checks.
        if row.get("prior_readback"):
            for key in ("checks", "measurements"):
                if key in source:
                    row[key] = source[key]
        for prefix in ("", "previous_"):
            for field in ("checks", "measurements"):
                key = prefix + field
                meta = key + "_delta"
                if key not in row or meta in row:
                    continue
                value = row[key]
                if field == "checks":
                    patch = _checks(base_checks, value)
                else:
                    # Compare current raw readbacks before pagination: a change
                    # on a later page must not be called an identical readback.
                    patch = _measurements(prior_page if prefix else base_measurements, value)
                if not patch:
                    continue
                replacement = {key: patch[0], meta: patch[1]}
                if len(_encoded(replacement)) < len(_encoded({key: value})):
                    row.update(replacement)
        rows.append(row)
    return rows
