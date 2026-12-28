"""An incomplete design can be previewed, but cannot become a trial release."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zhizao import m1, m1_completion, m1_integration, m6_fasteners, m6_wire_plan
from zhizao.m1_store import Store

if __package__:
    from .test_integrated_build import ASK, proposal
else:
    from test_integrated_build import ASK, proposal


def assembly():
    draft = proposal()
    draft["systems"]["prints"] = [
        dict(part=part, material="PLA", up="+Z") for part in ("base", "arm")
    ]
    return draft


class DesignTaskLoop(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "rig"
        self.store = Store(self.root)

    def test_missing_disconnect_defers_publish_then_rechecks_repaired_design(self):
        incomplete = assembly()
        incomplete["systems"].pop("isolation")
        publish = dict(action="publish", message="申请发布")
        decisions = iter([incomplete, publish, assembly(), publish])
        seen = []

        def planner(context):
            seen.append(context)
            return next(decisions), {}

        result = m1.execute(self.root, "ask", ASK, planner=planner, max_builds=2)
        self.assertEqual(result["status"], "published", result["message"])
        self.assertEqual(result["revision"], 1)
        self.assertEqual(result["metrics"]["builds"], 2)
        self.assertEqual(len(seen), 4)
        for context in seen[1:3]:
            self.assertNotIn("publish", context["operations"])
            self.assertEqual(context["published"]["revision"], 0)
            review = context["engineering_review"]
            self.assertEqual((review["state"], review["failed"]), ("repair", 0))
            self.assertEqual(review["design_tasks"], context["coordination"]["design_tasks"])
            self.assertEqual([row["id"] for row in review["design_tasks"]], ["disconnect"])
            self.assertEqual(set(review["design_tasks"][0]["parts"]), {"cpu", "drive"})
        self.assertFalse(seen[1]["observations"][-1]["trial"]["available"])
        self.assertTrue(seen[2]["observations"][-1]["notice"])
        self.assertIn("publish", seen[3]["operations"])
        self.assertFalse(seen[3]["coordination"]["gaps"])
        self.assertFalse(result["integration"]["design_tasks"])
        # The design chooses disconnect locations without inventing hardware pin labels.
        iso = result["systems"]["circuit"]["isolation"]
        self.assertFalse(iso["missing"])
        self.assertEqual(iso["status"], "pending")
        self.assertTrue(self.store.verify(self.store.read())["ok"])

    def test_last_build_keeps_only_an_unpublished_reference_and_no_trial(self):
        draft = assembly()
        draft["systems"].pop("isolation")
        result = m1.execute(self.root, "ask", ASK, planner=lambda ctx: (draft, {}), max_builds=1)
        self.assertEqual(result["status"], "blocked", result["message"])
        self.assertEqual(result["completion"]["state"], "limit")
        self.assertEqual(result["completion"]["remaining_builds"], 0)
        self.assertFalse(result["completion"]["checked_candidate"])
        self.assertEqual(result["revision"], 0)
        self.assertFalse(result["history"])
        state = self.store.read()
        with self.assertRaises(ValueError):
            m1.checked_candidate(self.store, state)
        stage, report = m1.checked_candidate(self.store, state, allow_reference=True)
        preview = m1.execute(self.root, "status")["work"]["candidate"]
        self.assertTrue(preview["previous"])
        self.assertEqual(preview["id"], stage.name)
        self.assertEqual(preview["preview_sha256"], sha256((stage / "preview.html").read_bytes()).hexdigest())
        self.assertEqual(preview["integration"]["design_tasks"][0]["id"], "disconnect")
        self.assertFalse(preview["trial"]["available"])
        self.assertFalse(report["trial"]["available"])
        self.assertFalse((stage / "trial.zip").exists())

    def test_repair_cannot_drop_the_existing_disconnect_to_cover_a_different_one(self):
        first, replacement = assembly(), assembly()
        first["systems"]["isolation"].pop(1)
        replacement["systems"]["isolation"].pop(0)
        original = m1.execute(self.root, "ask", ASK, planner=lambda ctx: (first, {}), max_builds=1)
        before = original["work"]["candidate"]
        self.assertEqual(before["integration"]["design_tasks"][0]["parts"], ["drive"])
        result = m1.execute(self.root, "resume", planner=lambda ctx: (replacement, {}), max_builds=2)
        self.assertEqual(result["status"], "blocked", result["message"])
        self.assertEqual(result["revision"], 0)
        self.assertEqual(result["work"]["candidate"]["id"], before["id"])
        self.assertEqual(result["completion"]["attempt"], 2)
        self.assertIn("cpu.pos", result["completion"]["error"])
        self.assertIn("cpu.neg", result["completion"]["error"])
        self.assertFalse(self.store.read()["work"].get("ready"))


class DesignTaskClassification(unittest.TestCase):
    def test_unknown_location_is_not_an_actionable_disconnect_plan(self):
        point=dict(part="board",pins=dict(pos="待核",neg="待核"),location="待定")
        circuit=dict(isolation=dict(points=[point],missing=[]))
        report=dict(systems=dict(circuit=circuit),design=dict(parts=[dict(id="board",name="主控板")]))
        task,=m1_integration.design_tasks(report)
        self.assertIn("主控板",task["summary"])
        self.assertEqual(task["terminals"],["board.pos","board.neg"])
        point["location"]="开盖后左侧两芯插头"
        self.assertFalse(m1_integration.design_tasks(report))

    def test_tap_decision_is_distinct_from_physical_verification(self):
        for side in (None, "device", "supply"):
            with self.subTest(side=side):
                cap = dict(role="polarized_capacitor", parallel_to="motor")
                if side:
                    cap["tap_side"] = side
                circuit = dict(components={"filter": cap}, wire_lengths=[],
                               isolation=dict(required=["motor.pos", "motor.neg"]))
                checks = []
                circuit["wire_plan"] = m6_wire_plan.plan(circuit, checks)
                self.assertEqual([(c["id"], c["status"]) for c in checks],
                                 [("system/wire/tap/filter", "pending")])
                tasks = m1_integration.design_tasks(dict(systems=dict(circuit=circuit), checks=checks))
                self.assertEqual([t["id"] for t in tasks], [] if side else ["tap/filter"])

    def test_declared_non_fastening_hole_is_not_a_missing_fastener(self):
        mate = dict(kind="hole_pattern", a="face", b="lid", axis="z", count=1,
                    diameter_a=12, diameter_b=12)
        for row, expected in [
            (None, ["fastening/0"]),
            (dict(mate=0, kind="other", note="按钮穿过两层面板，锁母固定按钮。"), []),
            (dict(mate=0, kind="bolt_nut", head="lid", head_tool="六角起子", note="从盖侧穿入"),
             ["fastening/0"]),
        ]:
            with self.subTest(declaration=row):
                design = dict(mates=[mate], systems=dict(fasteners=[row] if row else []))
                report = dict(design=design, checks=[])
                fasteners = m6_fasteners.evaluate(None, report, {}, report["checks"])
                report["systems"] = dict(fasteners=fasteners)
                tasks = m1_integration.design_tasks(report)
                self.assertEqual([t["id"] for t in tasks], expected)
                if row and row["kind"] == "bolt_nut":
                    self.assertIn("反扭工具", tasks[0]["action"])

    def test_design_progress_survives_errors_and_repeated_omissions_stall(self):
        work = {"attempt": 0}

        def review(*names, error=None):
            work["attempt"] += 1
            if error:
                return m1_completion.assess(work, {"error": error})
            tasks = [dict(id=name, name=name, parts=["drive"]) for name in names]
            return m1_completion.assess(work, dict(checks=[dict(id="system/isolation", status="pending")],
                                                   integration=dict(design_tasks=tasks)))

        self.assertEqual(review("disconnect", "tap/filter")["state"], "repair")
        review(error="无效配线")
        improved = review("tap/filter")
        self.assertIn("design/remaining", improved["improved"])
        self.assertEqual(improved["stagnant"], 0)
        for _ in range(m1_completion.MAX_STAGNANT):
            repeated = review("tap/filter")
        self.assertEqual(repeated["state"], "stalled")


if __name__ == "__main__":
    unittest.main()
