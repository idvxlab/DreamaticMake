import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import manual, project
from zhizao.reuse import file_hash


class ManualBookmarks(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.record = {"revision": 3, "delivery": "deliveries/R3", "pending": None, "completed": {}}
        self.folder = self.root / self.record["delivery"]
        self.folder.mkdir(parents=True)
        self.pdf = self.folder / "the manual.pdf"
        self.pdf.write_bytes(b"locked PDF fixture")
        self.index = {"variant": "A", "metrics": {"manual_pages": 253},
                      "files": [{"path": self.pdf.name, "bytes": self.pdf.stat().st_size, "git_blob": "old"}]}
        self.index_path = self.folder / "index.json"
        self.manifest = {"kind": "reference_printer", "params": {}, "bom": [],
                         "artifacts": {"manual": self.pdf.name, "inventory": self.index_path.name},
                         "steps": [{"id": "drive", "title": "驱动", "manual_pages": [68, 90]},
                                   {"id": "bed", "title": "床架", "manual_pages": [91, 113]}],
                         "hashes": {self.pdf.name: file_hash(self.pdf)}}
        self.publish_fixture()
        project.write_json(self.root / ".zhizao/state.json", self.record)

    def publish_fixture(self):
        project.write_json(self.index_path, self.index)
        self.manifest["hashes"][self.index_path.name] = file_hash(self.index_path)
        project.write_json(self.folder / "manifest.json", self.manifest)

    def test_physical_page_done_and_reading_are_distinct_and_survive_reopen(self):
        with patch.object(project, "plan", side_effect=AssertionError("unexpected inference")):
            saved = project.run(self.root, "我刚完成官方手册第72页，明天从哪继续")
            self.assertEqual((73, "驱动"), (saved["manual"]["resume_page"], saved["manual"]["chapter"]))
            answer = project.run(self.root, "明天从哪继续？")
            self.assertEqual("the%20manual.pdf#page=73", answer["manual"]["link"])
            saved = project.run(self.root, "我正看到第72页")
            self.assertEqual(72, saved["manual"]["resume_page"])
            with self.assertRaisesRegex(ValueError, "R2"):
                project.run(self.root, "我正看到第15页", expected_revision=2)
            with self.assertRaisesRegex(manual.ManualPageError, "253"):
                project.run(self.root, "我正看到第254页")
        record = project.state(self.root)
        self.assertIsNone(record["pending"])
        self.assertEqual({}, record["completed"])
        reopened = project.assistance(self.root, record, "next")
        self.assertEqual(72, reopened["manual"]["resume_page"])
        events = (self.root / ".zhizao/events.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertTrue(all(json.loads(e)["metrics"]["calls"] == 0 for e in events))

    def test_chapter_boundary_unmapped_end_and_input_validation(self):
        def save(mode, page):
            return project.manual_page(self.root, self.record, mode, page)["manual"]
        self.assertEqual("床架", save("done", 90)["chapter"])
        self.assertEqual("驱动", save("reading", 90)["chapter"])
        self.assertIsNone(save("reading", 1)["step_id"])
        self.assertIsNone(save("done", 253)["resume_page"])
        result = project.assistance(self.root, self.record, "next")
        self.assertEqual("manual_end", result["status"])
        self.assertIsNone(result["step"])
        self.assertEqual({}, self.record["completed"])
        for mode, page in (("done", 0), ("reading", 254), ("done", None), ("show", 5)):
            with self.assertRaises(manual.ManualPageError):
                save(mode, page)

    def test_identity_retains_inventory_revision_but_rejects_changed_options_or_pdf(self):
        project.manual_page(self.root, self.record, "done", 72)
        original = self.record["manual_bookmark"].copy()
        self.record["revision"] += 1
        self.manifest["inventory"] = {"screws": 3}
        manual.carry_bookmark(self.folder, self.manifest, self.record)
        self.assertEqual(original, self.record["manual_bookmark"])
        for change in ("options", "hash", "source variant", "kind"):
            with self.subTest(change=change):
                self.manifest["params"] = {"toolhead": "other"} if change == "options" else {}
                self.manifest["hashes"][self.pdf.name] = "changed" if change == "hash" else file_hash(self.pdf)
                self.index["variant"] = "B" if change == "source variant" else "A"
                self.manifest["kind"] = "different" if change == "kind" else "reference_printer"
                self.publish_fixture()
                self.record["manual_bookmark"] = original
                self.assertEqual("unmarked", manual.position(self.root, self.record, self.manifest)[0]["mode"])
                manual.carry_bookmark(self.folder, self.manifest, self.record)
                self.assertNotIn("manual_bookmark", self.record)

    def test_questions_do_not_set_bookmarks_and_index_integrity_is_checked(self):
        for message in ("怎么完成第72页？", "如果我完成第72页呢", "我没完成第72页", "第72页要求什么？", "完成第72页？",
                        "我正看到第72页，还想把热床换成别的"):
            self.assertIsNone(manual.manual_intent(message, self.manifest))
        self.index_path.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(manual.ManualPageError, "摘要"):
            project.manual_page(self.root, self.record, "done", 72)
        self.assertNotIn("manual_bookmark", project.state(self.root))
