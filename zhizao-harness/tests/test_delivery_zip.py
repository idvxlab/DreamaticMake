import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from zhizao import project
from zhizao.delivery_zip import pack, verify_zip
from zhizao.intents import local_intent
from zhizao.reuse import file_hash


class DeliveryZipTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        created = project.run(self.base, spec={"kind": "plate"})
        self.delivery = self.base / created["delivery"]

    def test_same_revision_gif_manifest_and_reuse(self):
        inspection = self.base / ".zhizao/inspection"
        inspection.mkdir()
        (inspection / "r0-assembly.gif").write_bytes(b"earlier revision")
        (inspection / "private.json").write_text("private-only")
        first = pack(self.base, 1)
        self.assertIsNone(first["preview"])
        gif = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==")
        (inspection / "r1-assembly.gif").write_bytes(gif)
        result = pack(self.base, 1)
        path = Path(result["path"])
        self.assertNotEqual(result["path"], first["path"])
        with ZipFile(path) as archive:
            published = json.loads((self.delivery / "manifest.json").read_text("utf-8"))
            public = json.loads(archive.read("manifest.json"))
            self.assertEqual(set(archive.namelist()), set(published["hashes"]) | {"assembly-preview.gif", "manifest.json"})
            self.assertEqual(archive.read("assembly-preview.gif"), gif)
            self.assertEqual(archive.read("index.html"), (self.delivery / "index.html").read_bytes())
            self.assertEqual(public["published_manifest_sha256"], file_hash(self.delivery / "manifest.json"))
            self.assertFalse({"request", "metrics", "previous_progress", "previous_delivery"} & public.keys())
            self.assertFalse(any(n.startswith(".") or "private" in n for n in archive.namelist()))
        verify_zip(path, {**public["hashes"], "manifest.json": file_hash_from_zip(path, "manifest.json")})
        modified = path.stat().st_mtime_ns
        repeated = pack(self.base)
        self.assertTrue(repeated["reused"])
        self.assertEqual(repeated["sha256"], result["sha256"])
        self.assertEqual(modified, path.stat().st_mtime_ns)
        with self.assertRaises(ValueError):
            pack(self.base, 8)

    def test_refuses_damaged_deliveries_and_tampered_exports(self):
        original = pack(self.base)
        path = Path(original["path"])
        with ZipFile(path, "a") as archive:
            archive.writestr("private.txt", "unexpected")
        with self.assertRaisesRegex(ValueError, "ZIP"):
            pack(self.base)
        (self.delivery / "plate.stl").write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "plate.stl"):
            pack(self.base)
        self.assertEqual(len(list((self.base / "exports").glob("*.zip"))), 1)

    def test_operator_can_request_current_offline_archive_and_reuse_it(self):
        state = self.base / ".zhizao/state.json"
        previous = state.read_bytes()
        with patch.object(project, "plan", side_effect=AssertionError("unexpected model call")):
            result = project.run(self.base, "把当前版本打成 ZIP 给我，我带到工作台的离线电脑打开。")
            same = project.run(self.base, "帮我导出离线包")
            self.assertEqual((result["path"], result["sha256"]), (same["path"], same["sha256"]))
            self.assertEqual("packed", same["status"])
            self.assertTrue(same["reused"])
            with self.assertRaisesRegex(ValueError, "R0"):
                project.run(self.base, "打包当前版本", expected_revision=0)
            (self.delivery / "plate.stl").write_bytes(b"broken")
            with self.assertRaisesRegex(ValueError, "plate.stl"):
                project.run(self.base, "请把当前版打包给我")
        self.assertEqual(previous, state.read_bytes())

    def test_export_questions_negations_and_edits_do_not_match_write_intent(self):
        for text in ("打包？", "不要打包当前版本", "能打包吗？", "如何导出离线包？", "ZIP 有多大？",
                     "把板厚加到5毫米，再打包当前版本", "先打包，再改一下孔径"):
            self.assertNotEqual("pack", (local_intent(text, {}) or {}).get("action"), text)


def file_hash_from_zip(path, name):
    from hashlib import sha256
    with ZipFile(path) as archive:
        return sha256(archive.read(name)).hexdigest()
