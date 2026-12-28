import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import project


class ProjectFlow(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def make(self, **fields):
        return project.run(self.folder, spec=fields)

    def test_two_turn_clarification_and_failed_edit_keep_published_version(self):
        first = self.make(kind="plate", params={"pitch_y": 30})
        with patch.object(project, "plan", side_effect=AssertionError("unneeded inference")):
            question = project.run(self.folder, "我量了一下，孔距改成40毫米。")
            self.assertEqual("clarify", question["status"])
            self.assertEqual(first["revision"], question["revision"])
            changed = project.run(self.folder, "哦，是左右方向40毫米，前后的不动。")
            self.assertEqual(40, changed["params"]["pitch_x"])
            self.assertEqual(30, changed["params"]["pitch_y"])
            with self.assertRaises(ValueError):
                self.make(kind="plate", params={"width": 15})
            self.assertEqual(changed["revision"], project.state(self.folder)["revision"])
            self.assertEqual("verified", project.verify(self.folder)["status"])

    def test_repair_once_after_invalid_generated_recipe(self):
        shape = {"name": "试块", "parts": [{"id": "block", "mode": "print", "name": "方块", "spec": "10 mm",
                 "shape": "box", "offset": [0, 0, 0], "size": [10, 10, 10]}],
                 "steps": [{"title": "打印试块", "instruction": "平面朝下打印。", "parts": ["block"]}]}
        def output(recipe):
            return ({"action": "design", "kind": "recipe", "recipe_json": json.dumps(recipe),
                     "changes": [], "owned": [], "note": ""}, {"calls": 1})
        with patch.object(project, "plan", side_effect=[output({**shape, "steps": []}), output(shape)]) as invoke:
            result = project.run(self.folder, "打印一个试块")
        self.assertEqual(invoke.call_count, 2)
        self.assertEqual("delivery_created", result["status"])
        self.assertIn("geometry_error", invoke.call_args.args[1])
        self.assertEqual(2, result["metrics"]["calls"])

    def test_changed_print_geometry_is_rebuilt_after_corruption(self):
        first = self.make(kind="plate")
        rev = self.folder / first["delivery"]
        file = rev / first["artifacts"]["parts"]["plate"]["stl"]
        file.write_bytes(b"incomplete")
        self.assertEqual("changed", project.verify(self.folder)["status"])
        rebuilt = self.make(kind="plate")
        self.assertFalse(rebuilt["metrics"]["cad_reused"])
        self.assertGreater(rebuilt["revision"], first["revision"])
        self.assertEqual("verified", project.verify(self.folder)["status"])

    def test_resume_after_geometry_worker_interruption_reuses_durable_plan(self):
        planned = {"action":"design", "kind":"plate", "changes":[{"name":"pitch_y","value":30}],
                   "owned":[], "note":"test"}
        message = "做一片小工作台能用的测试样件，按我这次的描述出图"
        with patch.object(project, "plan", return_value=(planned, {"calls":1})) as planner:
            with patch.object(project, "build", side_effect=OSError("worker stopped before export")):
                with self.assertRaises(OSError):
                    project.run(self.folder, message)
            self.assertEqual(0, project.state(self.folder)["revision"])
            result = project.run(self.folder, message)
        self.assertEqual(1, planner.call_count)
        self.assertEqual("cached_plan", result["metrics"]["route"])
        self.assertEqual(0, result["metrics"]["calls"])
        self.assertEqual("verified", project.verify(self.folder)["status"])

    def test_owned_print_is_not_transferred_to_revised_hole_location(self):
        p = {"id":"jig","name":"定位块","size":[32,24,5],"shape":"box","mode":"print",
             "offset":[0,0,0],"spec":"定位试样","holes":[{"axis":"z","at":[12,12],"diameter":3}]}
        recipe = {"name":"开孔样件","parts":[p],"steps":[{"title":"打印","instruction":"测量孔距","parts":["jig"]}]}
        first = self.make(kind="recipe", recipe=recipe, owned=[{"item":"jig","qty":1}])
        self.assertEqual(1, first["inventory"]["jig"])
        p["holes"][0]["at"] = [16,12]
        second = self.make(kind="recipe", recipe=recipe)
        self.assertEqual(0, second["inventory"].get("jig",0))
        self.assertEqual(["jig"], second["impact"]["changed_parts"])

    def test_count_is_specific_to_model_and_spec(self):
        old = {"bom": [{"id":"motor", "model":"A", "action":"buy", "spec":"5V"}], "inventory":{"motor":1}}
        new = [{"id":"motor", "model":"B", "action":"buy", "spec":"12V"}]
        self.assertEqual({}, project.carry_inventory(old, new))
        self.assertEqual({"motor":1}, project.carry_inventory(old, old["bom"]))

    def test_three_turn_clarification_preserves_original_spec_after_restart(self):
        q1 = {"action":"clarify","note":"设备外形多大？"}
        q2 = {"action":"clarify","note":"孔距是多少？"}
        design = {"action":"design","kind":"plate","changes":[],"owned":[],"note":"按三轮输入交付"}
        messages = ["给电控板准备一块可拆的底板", "外形已经量好，是70×50。", "我又量了，孔距56×36。"]
        with patch.object(project,"plan",side_effect=[(v,{"calls":1}) for v in (q1,q2,design)]) as invoke:
            for text in messages:
                result = project.run(self.folder,text)
        prior = invoke.call_args.args[1]["pending"]
        self.assertEqual(messages[0],prior["earlier_turns"][0]["request"])
        self.assertEqual(messages[1],prior["request"])
        manifest = project.current(self.folder,project.state(self.folder))
        self.assertEqual(messages,manifest["design_inputs"])
        self.assertIn(messages[0],Path(result["entry"]).read_text("utf-8"))

    def test_operator_measurements_reference_actual_revision(self):
        first = self.make(kind="plate")
        record = project.state(self.folder)
        c = project.checklist(project.current(self.folder, record), record)[0]
        note = {"name": c["id"], "outcome": "pass", "note": "测试夹具记录"}
        saved = project.observe(self.folder, record, note)["observation"]
        self.assertEqual("operator", saved["source"])
        self.assertEqual(saved, project.observe(self.folder, record, note)["observation"])
        self.assertEqual(1, len(record["observations"]))
        self.make(kind="plate", params={"thickness": 5})
        changed = project.state(self.folder)
        self.assertEqual(first["revision"], changed["observations"][0]["revision"])
        self.assertIsNone(project.checklist(project.current(self.folder, changed), changed)[0]["workshop"])
        with self.assertRaises(ValueError):
            project.expect_revision(changed, first["revision"])

    def test_manifest_damage_detected_and_supplied_spec_can_recover(self):
        first = self.make(kind="plate")
        old = self.folder / first["delivery"] / "manifest.json"
        old.write_text("{}", encoding="utf-8")
        self.assertEqual(["manifest.json"], project.verify(self.folder)["changed_files"])
        rebuilt = self.make(kind="plate", params={"thickness": 5})
        self.assertEqual(first["revision"] + 1, rebuilt["revision"])
        self.assertEqual(first["revision"], rebuilt["metrics"]["recovered_from_manifest"])
        self.assertEqual("verified", project.verify(self.folder)["status"])

    def test_shopping_request_that_also_reports_owned_kit(self):
        self.make(kind="fan_duct")
        saved = project.run(self.folder, "我完成了第1步")
        response = {"action":"shopping", "kind":"fan_duct", "changes":[], "note":"",
                    "owned":[{"item":"fan","qty":1}], "step_ids":[]}
        with patch.object(project, "plan", return_value=(response, {"calls":1})):
            updated = project.run(self.folder, "我手头那套整机风扇不用再买，扣掉后给我新清单")
        self.assertEqual("shopping", updated["status"])
        self.assertEqual(1, updated["inventory_update"]["inventory"]["fan"])
        self.assertFalse(any(item["id"] == "fan" for item in updated["items"]))
        self.assertEqual(saved["completed"], project.state(self.folder)["completed"])


if __name__ == "__main__":
    unittest.main()
