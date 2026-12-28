import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import project
from zhizao.field_progress import confirmed_steps, previous_field, remember_field


class FieldProgress(unittest.TestCase):
    steps = [{"id": "s1", "title": "打印握把"}, {"id": "s2", "title": "安装护网"}]

    def test_evidence_binds_completed_step_to_actual_clause(self):
        for message in ("第一步握把已经打好了，接下来第二步怎么做？", "我刚打完了握把", "s1 已完成"):
            self.assertEqual(["s1"], confirmed_steps(message, self.steps))
        for message in ("第一步没打好。", "我计划明天把第一步装好", "第一步是不是已经完成了？",
                        "第二步装好了再做第一步", "第一步做好了，但别记进度", "如果第一步已经做完了"):
            self.assertEqual([], confirmed_steps(message, self.steps))
        self.assertEqual([], confirmed_steps("第一步做好了，不对，第一步没完成", self.steps))

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        project.run(self.root, spec={"kind": "plate"})

    def planned(self, message, action, owned, steps):
        model = {"action": action, "kind": "plate", "note": "下一步", "changes": [],
                 "owned": owned, "step_ids": steps}
        with patch.object(project, "researched_decision", return_value=(model, None)):
            return project.run(self.root, message)

    def test_repeated_inventory_and_first_time_progress_publish_together(self):
        owned = [{"item": "plate", "qty": 1}]
        project.run(self.root, spec={"owned": owned})
        statement = "第一步已经完成了，安装板我有一件。接下来该做什么？"
        first = self.planned(statement, "answer", owned, ["step-01"])
        record = project.state(self.root)
        self.assertEqual(("next_step", 2, "step-02"), (first["status"], record["revision"], first["step"]["id"]))
        self.assertEqual(statement, record["completed"]["step-01"]["note"])
        self.assertEqual("delivery_reused", first["inventory_update"]["status"])
        self.planned(statement, "answer", owned, ["step-01"])
        self.assertEqual(record, project.state(self.root))

    def test_bad_inventory_or_invalid_report_publishes_neither_fact(self):
        with self.assertRaisesRegex(ValueError, "无法唯一匹配"):
            self.planned("第一步完成了，我还有一件物料，下一步怎么做？", "next", [{"item": "missing", "qty": 1}], ["step-01"])
        with self.assertRaisesRegex(ValueError, "超出范围"):
            self.planned("第三十步完成了，我已有板子，下一步怎么做？", "next", [{"item": "plate", "qty": 1}], ["step-30"])
        with patch("zhizao.sourcing.source_bom", side_effect=RuntimeError("interrupted after validation")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.planned("第一步已经完成了，安装板有一个，下一步怎么做？", "next", [{"item": "plate", "qty": 1}], ["step-01"])
        record = project.state(self.root)
        self.assertEqual((1, {}, {}), (record["revision"], record["completed"], project.current(self.root, record)["inventory"]))
        self.assertEqual(1, len(list((self.root / "deliveries").iterdir())))

    def test_incorrect_model_step_ids_cannot_turn_a_question_or_plan_into_progress(self):
        for question in ("第一步还没有完成，接下来先做什么？", "我打算明天完成第一步。"):
            self.planned(question, "progress", [], ["step-01"])
            self.assertEqual({}, project.state(self.root)["completed"])
        result = self.planned("第一步已经完成了，第二步怎么做？", "answer", [], ["step-02"])
        self.assertEqual(["step-01"], result["reported_steps"])
        self.assertEqual(["step-01"], list(project.state(self.root)["completed"]))

    def test_normal_read_only_requests_preserve_state(self):
        before = (self.root / ".zhizao/state.json").read_bytes()
        with patch.object(project, "plan", side_effect=AssertionError("unneeded model")):
            for request in ("下一步", "购物清单", "查看进度"):
                project.run(self.root, request)
        self.assertEqual(before, (self.root / ".zhizao/state.json").read_bytes())
        events = (self.root / ".zhizao/events.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertTrue(all(json.loads(line)["metrics"]["calls"] == 0 for line in events))

    def test_replay_requires_same_text_state_and_only_absolute_supported_facts(self):
        record = project.state(self.root)
        active = project.current(self.root, record)
        work = self.root / ".zhizao"
        message = "第一步安装板已经打好了，四孔安装板我有一件了，不用买。接下来该做什么？"
        owned = [{"item": "plate", "qty": 1}]
        for excluded in (message + "顺便把板厚增加1毫米", message.replace("有一件", "又多一件"),
                         message.replace("一件", "两件"), message.replace("不用买", "换个颜色")):
            remember_field(work, excluded, record, active, ["step-01"], owned, project.write_json)
            self.assertIsNone(previous_field(work, excluded, record))
        remember_field(work, message, record, active, ["step-01"], owned, project.write_json)
        self.assertTrue(previous_field(work, message, record)["field_replay"])
        self.assertIsNone(previous_field(work, message + " ", record))
        self.assertIsNone(previous_field(work, message, {**record, "revision": 5}))
        self.assertIsNone(previous_field(work, message, {**record, "observations": [{"note": "碰擦"}]}))
