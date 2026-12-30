"""A bad listing cannot contaminate a separate assessment or mask a gate."""
from dataclasses import replace
import unittest

from test_desktop_navigation import runner, TITLE, Hold


def conflicting_store(bad, gate=None):
    f = runner(["open", "open", "finish"], details=["review", "review"])
    f.runner.model_budget = 13
    back, assess = f.return_results, f.runner.assess
    first = f.url

    def another(pin, view):
        ok = back(pin, view)
        f.url = "https://item.jd.com/581.html"
        name = TITLE + " 组合二"
        f.card = replace(f.card, name=name, product=f.url)
        f.header = replace(f.header, name=name)
        return ok

    def inspect():
        if f.actions.count("open") in bad:
            f.runner.page_rows = [{"unexpected": "conflicting observation"}]
            f.runner.option_reference = "conflicting observation"
            if gate:
                f.gates[f.view].extend([Hold(gate)] * 500)
            raise Hold("contradiction")
        return assess()

    f.return_results, f.runner.assess = another, inspect
    return f, first


class SeparateConflicts(unittest.TestCase):
    def test_model_can_choose_after_a_conflict(self):
        f, first = conflicting_store({2})
        f.runner.model_budget = 30
        result = f.runner.run()
        self.assertEqual([r["url"] for r in result["reviewed"]], [first])
        self.assertEqual(f.actions.count("back"), 2)
        screens = [data for stage, data in f.decisions if stage == "navigate_results"]
        self.assertEqual(screens[-1]["progress"]["last_visit"], "conflicting_specs")

    def test_return_interruption_preserves_history_only_and_never_masks_a_gate(self):
        from test_desktop_worker_batch import worker
        from zhizao.m2_desktop_proof import eligible
        for reason in ("return_unconfirmed", "edge_scope", "account_abnormal", "cancelled"):
            with self.subTest(reason=reason):
                f, first = conflicting_store({2})
                f.runner.model_budget = 30
                back = f.return_results

                def once(pin, view):
                    if f.actions.count("open") == 2:
                        raise Hold(reason)
                    return back(pin, view)

                f.return_results = once
                historical = reason in ("return_unconfirmed", "edge_scope")
                stage = "comparison_return_unconfirmed" if historical else reason
                with self.assertRaisesRegex(Hold, "^" + stage + "$"):
                    f.runner.run()
                result = worker.stopped(stage, f.runner)
                self.assertEqual([r["url"] for r in result["reviewed"]], [first] if historical else [])
                self.assertFalse(eligible(result))
                self.assertNotIn("decision", result)
                self.assertEqual(f.actions.count("back"), 1)

    def test_keep_only_independent_evidence_in_either_order(self):
        for bad in (1, 2):
            with self.subTest(bad=bad):
                f, first = conflicting_store({bad})
                result = f.runner.run()
                self.assertEqual(result["stage"], "assessed")
                self.assertEqual(result["decision"]["status"], "hold")
                self.assertEqual([r["url"] for r in result["reviewed"]],
                                 [first if bad == 2 else f.url])
                self.assertNotIn("conflicting observation", repr(result))
                self.assertEqual(f.stages.count("conflicting_specs"), 1)
                self.assertEqual(f.actions.count("submit"), 1)

    def test_all_conflicts_never_yield_a_candidate(self):
        f, _ = conflicting_store({1, 2})
        with self.assertRaisesRegex(Hold, "contradiction"):
            f.runner.run()
        self.assertFalse(f.runner.reviewed)
        self.assertEqual(f.stages.count("conflicting_specs"), 2)

    def test_recheck_before_leaving_a_conflicted_listing(self):
        for gate in ("account_abnormal", "verification", "different_variant"):
            with self.subTest(gate=gate):
                f, _ = conflicting_store({2}, gate)
                with self.assertRaisesRegex(Hold, gate):
                    f.runner.run()
                self.assertNotIn("conflicting_specs", f.stages)
                self.assertEqual(f.actions.count("back"), 1)
