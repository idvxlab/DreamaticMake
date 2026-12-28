"""Offline reconstruction of the planner's published and candidate evidence."""
from copy import deepcopy
import json
import unittest

from zhizao import m1_agent, m2_resources


def document(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def checks():
    return [dict(id=f"fit/{i}", name="装配间隙", parts=["frame", "pin"], value=i,
                 detail="保留此项独有的读回依据，包括孔位、承面与装入方向。" + str(i),
                 status="pending" if i == 1 else "fail" if i == 2 else "pass")
            for i in range(20)]


def measurements():
    return dict(parts={"frame": {"planes": [{"area": i, "z": i} for i in range(20)]}},
                pairs=[dict(a="frame", b="pin", clearance=1, overlap=0)],
                readback_from_revision=6, old_field=True)


def planner(history, base):
    state = dict(revision=7, facts=[], events=[])
    work = dict(requests=["离线复核"], remaining=2, observations=history)
    return m2_resources.compact(m1_agent.context(state, work, base))


def restore(payload, row, key):
    """Use only the wire payload, with no access to the saved project."""
    delta = row.get(key + "_delta")
    if delta is None:
        return row[key]
    parent, field = delta["base"].split(".")
    base = payload[parent][field]
    if field == "checks":
        by_id = {c["id"]: c for c in base}
        explicit = set(delta["added"] + delta["changed"])
        return [c if c["id"] in explicit else by_id[c["id"]] for c in row[key]]
    result = {k: v for k, v in base.items() if k not in delta["removed"]}
    result.update(row[key])
    return result


class PlannerEvidence(unittest.TestCase):
    def test_three_reports_restore_independently_and_do_not_mutate_the_source(self):
        base = dict(checks=checks(), measurements=measurements())
        prior, old, latest = (deepcopy(base) for _ in range(3))
        prior["checks"][0].update(status="pending", detail="承面不足")
        prior["measurements"]["readback_from_revision"] = 7
        old["checks"].pop(5)
        old["checks"].insert(3, dict(id="old_only", status="pass", detail="仅在该轮出现"))
        old["measurements"].pop("old_field")
        latest["checks"].reverse()
        latest["checks"][0]["value"] = 19.0
        latest["checks"][-1]["value"] = False
        latest["checks"].append(dict(id="new_only", status="fail", detail="仅此稿失败"))
        latest["measurements"]["pairs"][0]["clearance"] = 0
        latest["measurements"]["new_field"] = 4
        first = {"previous_checks": prior["checks"],
                 "previous_measurements": m2_resources.compact(prior["measurements"])}
        history = [{"notice": "更早一轮"}, first, old, latest]
        before = document([base, history])
        payload = json.loads(document(planner(history, base)))
        self.assertEqual(before, document([base, history]))
        self.assertIn("evidence_rule", payload)
        self.assertEqual(payload["published"]["checks"], base["checks"])
        earlier, middle, last = payload["observations"]
        self.assertEqual(earlier["previous_checks_delta"]["changed"], ["fit/0"])
        self.assertEqual(earlier["previous_checks"][0], prior["checks"][0])
        self.assertTrue(middle["prior_readback"])
        self.assertEqual(middle["checks_delta"]["removed"], ["fit/5"])
        self.assertEqual(middle["checks_delta"]["added"], ["old_only"])
        self.assertEqual(middle["checks"][3], old["checks"][3])
        self.assertEqual(middle["measurements_delta"]["removed"], ["old_field"])
        self.assertEqual(last["checks_delta"]["changed"], ["fit/19", "fit/0"])
        self.assertEqual(last["checks_delta"]["added"], ["new_only"])
        self.assertEqual(last["checks"][-1], latest["checks"][-1])
        self.assertEqual(last["checks"][-4], base["checks"][2])  # Unchanged failure stays explicit.
        self.assertEqual(last["checks"][-3], {"id": "fit/1", "status": "pending"})
        for original, row in zip(history[1:], payload["observations"], strict=True):
            for key, expected in original.items():
                self.assertEqual(document(restore(payload, row, key)), document(m2_resources.compact(expected)))
        self.assertLess(len(document(payload["observations"])), len(document(history[1:])) // 2)

    def test_duplicate_missing_or_unknown_ids_never_alias_other_evidence(self):
        for key in (None, "", "fit/1"):
            for side in ("published", "candidate"):
                base, candidate = checks(), checks()
                (base if side == "published" else candidate)[0]["id"] = key
                payload = planner([{"checks": candidate}], {"checks": base})
                self.assertEqual(payload["observations"], [{"checks": candidate}])
                self.assertNotIn("evidence_rule", payload)
        payload = planner([{"checks": checks()}], {})
        self.assertEqual(payload["observations"], [{"checks": checks()}])

    def test_different_later_page_is_not_claimed_identical(self):
        new = measurements()
        new["parts"]["frame"]["planes"][0]["z"] = 4
        payload = planner([{"measurements": new}], {"measurements": measurements()})
        self.assertIn("parts", payload["observations"][0]["measurements"])

    def test_failure_then_notice_cannot_relabel_an_older_result(self):
        history = [dict(checks=checks()), {"error": "中断"}, {"notice": "尚未复核"}]
        payload = planner(history, {"checks": checks()})
        self.assertEqual(payload["observations"][1:], history[1:])
        self.assertEqual(restore(payload, payload["observations"][0], "checks"), checks())
