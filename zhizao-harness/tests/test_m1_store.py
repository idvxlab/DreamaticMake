"""Storage invariants for the independent M1 project runtime."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from zhizao import m1_store
from zhizao.m1_store import Store


class TestStore(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name) / "零件 01"
        self.store = Store(self.base)
        self.state = self.store.read()

    def test_deep_evidence_filename_is_not_repeated_for_atomic_write(self):
        d=self.store.meta/("a"*50)/("b"*46)
        d.mkdir(parents=True)
        dest=d/("c"*64+".json")
        original=os.replace
        def replace(tmp,target):
            self.assertEqual(tmp.parent,target.parent)
            self.assertLess(len(tmp.name),len(dest.name))
            return original(tmp,target)
        with patch.object(m1_store.os,"replace",side_effect=replace):
            m1_store._write(dest,b"v1")
            m1_store._write(dest,b"v2")
        self.assertEqual(dest.read_bytes(),b"v2")
        self.assertEqual(list(d.iterdir()),[dest])

    def draft(self, text="first"):
        folder = self.store.stage()
        (folder / "models").mkdir()
        (folder / "models" / "bracket.py").write_text(text, encoding="utf-8")
        (folder / "assembly.step").write_text("model " + text, encoding="utf-8")
        return folder

    def test_published_and_pending_work_survive_restart(self):
        self.assertIsNone(self.store.folder(self.state))
        with self.store.lock():
            self.state.update(work={"progress": "候选"}, custom=[1, 2])
            self.store.save(self.state)
            self.assertEqual(Store(self.base).read(), self.state)
            self.state["work"] = None
            first = self.store.publish(self.state, self.draft(), 0)
            self.state["receipts"]["request"] = {"revision": 2}
            second = self.store.publish(self.state, self.draft("second"), 1)
        later = Store(self.base)
        view = later.read()
        self.assertEqual(view, self.state)
        self.assertEqual(later.folder(view), second)
        self.assertEqual(later.at(view, 1), first)
        self.assertEqual((first / "models" / "bracket.py").read_text(), "first")
        self.assertEqual(view["history"][-1]["path"], view["active"])
        self.assertEqual(view["custom"], [1, 2])
        self.assertEqual(later.verify(view), {"ok": True, "changed": []})
        self.assertTrue(later.verify(view, 1)["ok"])

    def test_stale_snapshot_does_not_lose_work_or_publish(self):
        sibling = Store(self.base)
        stale = sibling.read()
        self.state["events"].append("x")
        self.store.save(self.state)
        with self.assertRaises(ValueError):
            sibling.save(stale)
        with self.assertRaises(ValueError):
            sibling.publish(stale, self.draft(), 0)
        snapshot = sibling.read()
        self.store.publish(self.state, self.draft("v1"), 0)
        with self.assertRaises(ValueError):
            sibling.publish(snapshot, self.draft(), 0)
        with self.assertRaises(ValueError):
            self.store.publish(self.state, self.draft(), 0)
        self.assertEqual(self.store.read(), self.state)

    def test_integrity_missing_added_changed_and_manifest(self):
        release = self.store.publish(self.state, self.draft(), 0)
        (release / "models" / "bracket.py").write_bytes(b"edited")
        (release / "assembly.step").unlink()
        (release / "extra").write_bytes(b"unexpected")
        check = self.store.verify(self.state)
        self.assertFalse(check["ok"])
        self.assertEqual(check["changed"], ["assembly.step", "extra", "models/bracket.py"])
        (release / "manifest.json").write_bytes(b"{}")
        self.assertEqual(self.store.verify(self.state), {"ok": False, "changed": ["manifest.json"]})

    def test_empty_manifest_and_external_candidates_are_rejected(self):
        with self.assertRaises(ValueError):
            self.store.publish(self.state, self.store.stage(), 0)
        bad = self.draft()
        (bad / "manifest.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.store.publish(self.state, bad, 0)
        archived = self.store.archive(bad)
        self.assertFalse(bad.exists())
        self.assertTrue(archived.is_dir())
        with self.assertRaises(ValueError):
            self.store.publish(self.state, archived, 0)
        external = Store(self.base.parent / "elsewhere").stage()
        with self.assertRaises(ValueError):
            self.store.archive(external)
        with self.assertRaises(ValueError):
            self.store.publish(self.state, external, 0)
        self.assertEqual(self.store.read()["revision"], 0)

    def test_escape_and_linked_file_rejected(self):
        self.store.publish(self.state, self.draft(), 0)
        self.state["history"][0]["path"] = self.state["active"] = "../elsewhere"
        self.assertFalse(self.store.verify(self.state)["ok"])
        self.state = self.store.read()
        source = self.draft()
        os.link(source / "assembly.step", source / "shared.step")
        with self.assertRaises(ValueError):
            self.store.publish(self.state, source, 1)
        self.assertTrue(self.store.verify(self.state)["ok"])

    def test_directory_redirection_rejected(self):
        source = self.draft()
        target = self.base / "outside"
        target.mkdir()
        link = source / "injected"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.store.publish(self.state, source, 0)

    def test_state_write_failure_retains_last_release_and_receipt(self):
        first = self.store.publish(self.state, self.draft(), 0)
        source = self.draft("second")
        original = self.store.read()
        self.state["receipts"]["uncommitted"] = "never"
        replace = os.replace

        def fail_switch(tmp, target):
            if target == self.store.path:
                raise OSError("disk full")
            return replace(tmp, target)

        with patch.object(os, "replace", fail_switch), self.assertRaisesRegex(OSError, "disk full"):
            self.store.publish(self.state, source, 1)
        self.assertEqual(self.store.read(), original)
        self.assertEqual(self.state["revision"], 1)
        self.assertEqual(self.store.folder(self.state), first)
        self.assertTrue(self.store.verify(original)["ok"])
        self.assertEqual(list(first.parent.iterdir()), [first])
        self.assertTrue(source.is_dir())
        second = self.store.publish(self.state, source, 1)
        self.assertEqual(self.store.folder(self.state), second)

    def test_change_during_publish_is_not_committed(self):
        self.store.publish(self.state, self.draft(), 0)
        prior = self.store.read()
        source = self.draft("second")
        rename = Path.rename

        def mutate_after_rename(folder, target):
            result = rename(folder, target)
            if folder == source:
                (result / "assembly.step").write_bytes(b"changed")
            return result

        with patch.object(Path, "rename", mutate_after_rename):
            with self.assertRaisesRegex(ValueError, "assembly.step"):
                self.store.publish(self.state, source, 1)
        self.assertEqual(self.store.read(), prior)
        self.assertTrue(self.store.verify(prior)["ok"])
        self.assertTrue(source.is_dir())

    def test_stale_process_lock_times_out_and_is_released(self):
        other = Store(self.base)
        with self.store.lock():
            with self.assertRaises(ValueError):
                with other.lock(timeout=0.05):
                    self.fail("two writers")
        with other.lock(timeout=0.05):
            self.assertEqual(other.read()["revision"], 0)

    def test_crash_before_and_after_state_commit(self):
        first = self.store.publish(self.state, self.draft(), 0)
        script = """
import os, sys
from pathlib import Path
from zhizao.m1_store import Store
store = Store(Path(sys.argv[1]))
mode = sys.argv[2]
original = os.replace

def crash(source, target):
    if target == store.path:
        if mode == 'after':
            original(source, target)
        os._exit(33)
    original(source, target)

with store.lock():
    state = store.read()
    stage = store.stage()
    (stage / 'artifact').write_bytes(b'two')
    os.replace = crash
    store.publish(state, stage, 1)
"""
        for mode, expected in (("before", 1), ("after", 2)):
            with self.subTest(mode=mode):
                proc = subprocess.run([sys.executable, "-B", "-c", script, str(self.base), mode],
                                      cwd=Path(m1_store.__file__).resolve().parents[1],
                                      capture_output=True, timeout=15)
                self.assertEqual(proc.returncode, 33, proc.stderr)
                self.assertEqual(self.store.read()["revision"], expected)
                with self.store.lock(timeout=0.5):
                    state = self.store.read()
                    self.assertEqual(state["revision"], expected)
                    self.assertTrue(self.store.verify(state)["ok"])
                    self.assertEqual(len(list(first.parent.iterdir())), expected)
                    self.assertEqual(len(list((self.store.meta / "rejected").iterdir())), 1)
                    self.assertFalse((self.store.meta / "publishing.json").exists())
