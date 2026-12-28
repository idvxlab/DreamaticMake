"""Confirmed empty JD screens affect only the order of an authorized retry."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import test_visual_batch as batch_fixture
from test_supervised_visual import live
from test_visual_loopback import table_for_read
from zhizao import m1, m2_purchase, m2_visual_receipt as receipt
from zhizao.m1_rules import digest


class ConfirmedEmpty(TestCase):
    def test_last_remaining_batch_item_can_only_finish_without_a_handoff(self):
        for terminal, code in ((True, 200), (False, 409)):
            session = batch_fixture.Sequential()
            self.addCleanup(session.doCleanups)
            session.setUp()
            with patch.object(session, "plan", return_value=session.plan([0])):
                challenge = session.empty_screen()
            self.assertEqual(challenge.pop("status"), "empty_final_check")
            self.assertIs(challenge["terminal"], True)
            if not terminal:
                del challenge["terminal"]
            response = session.req("/empty", challenge, code=code)
            if terminal:
                self.assertEqual(response, dict(status="empty_final", serial=challenge["serial"]))
            self.assertTrue(session.session.finished)
            self.assertIsNone(session.session.handoff)
            self.assertEqual(session.batch.empty, [0] if terminal else [])
            self.assertFalse(session.batch.versions)
            self.assertEqual("visual_empty" in session.sheet()["items"][0], terminal)
            session.req("/next", dict(nonce=challenge["nonce"]), code=400)
            self.assertEqual(session.store.path.read_bytes(), session.initial)

    def test_terminal_flag_cannot_end_the_first_row_of_a_longer_batch(self):
        session = batch_fixture.Sequential()
        self.addCleanup(session.doCleanups)
        session.setUp()
        challenge = session.empty_screen()
        self.assertEqual(challenge.pop("status"), "empty_check")
        session.req("/empty", dict(challenge, terminal=True), code=409)
        self.assertFalse(session.batch.empty)
        self.assertFalse((session.store.meta/"visual-empty").exists())

    def test_only_confirmed_empty_survives_interruption_without_a_product_or_receipt(self):
        session = batch_fixture.Sequential()
        self.addCleanup(session.doCleanups)
        session.setUp()
        check = session.empty_screen()
        self.assertEqual(check.pop("status"), "empty_check")
        self.assertNotIn("visual_empty", session.sheet()["items"][0])
        self.assertEqual(session.req("/empty", check)["status"], "empty")
        session.req("/stop", {})
        sheet = session.sheet()
        self.assertEqual(sheet["id"], session.sheet_id)
        self.assertEqual(set(sheet["items"][0]["visual_empty"]), {"observed_at", "expires_at"})
        self.assertEqual(sheet["next_expiry"], sheet["items"][0]["visual_empty"]["expires_at"])
        self.assertNotIn("visual_review", sheet["items"][0])
        self.assertNotIn("visual_empty", sheet["items"][1])
        self.assertEqual([row[0] for row in session.plan().rows], [1, 0])
        self.assertEqual(session.store.path.read_bytes(), session.initial)
        self.assertIsNone(receipt._receipt(session.store, 0))
        self.assertEqual(session.store.read()["purchase"]["receipts"], [])
        data = json.loads((session.store.meta/"visual-empty"/"1.json").read_bytes())
        self.assertEqual(set(data), {"line", "binding", "digest", "observed_at"})
        for value in ("binding", "digest"):
            self.assertRegex(data[value], "^[0-9a-f]{64}$")

    def test_unconfirmed_or_wrong_challenge_creates_no_hint(self):
        session = batch_fixture.Sequential()
        self.addCleanup(session.doCleanups)
        session.setUp()
        check = session.empty_screen()
        check.pop("status")
        session.req("/empty", dict(check, serial=99), code=409)
        self.assertFalse((session.store.meta/"visual-empty").exists())
        self.assertEqual([row[0] for row in session.plan().rows], [0, 1])


class Scheduling(TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.store = m1.Store(self.tmp/"fixture")
        self.at = datetime(2026, 12, 1, 9, 30, 15, tzinfo=timezone.utc)
        self.now = self.enterContext(patch.object(receipt, "_now", return_value=self.at))
        self.enterContext(patch.object(live, "log"))
        items = [dict(name="微型电机", part="", detail="", quantity=str(i+1)+"个", urls=[],
                      query="微型电机 12V", specified="", specs=[dict(value="工作电压 12V", basis="design")])
                 for i in range(5)]
        state = self.store.read()
        state["purchase"] = dict(revision=0, source_revision=0, entry=0, batch="a"*32, platforms=["JD"],
                                 items=items, notes=[], receipts=[])
        self.store.save(state)
        self.sheet_id = self.sheet()["id"]
        self.before = self.store.path.read_bytes()
        self.folder = self.store.meta/"visual-empty"

    def sheet(self, state=None):
        return m2_purchase.view(self.store, state or self.store.read(), {})[1]

    def plan(self, *indices):
        return live.Batch(self.store, 0, self.sheet_id, list(indices), 1,
                          lambda *_: self.fail("unexpected decision"), None)

    def order(self, *indices):
        return [row[0] for row in self.plan(*indices).rows]

    def mark(self, index):
        batch = self.plan(index)
        batch.next_row()
        # The existing HTTP confirmation gate is exercised separately above.
        batch.note_empty()
        with self.assertRaises(ValueError):
            batch.note_empty()

    def candidate(self, index, *, conflict, age=0):
        task, _, _ = self.plan(index).next_row()
        table = table_for_read()
        if conflict:
            table["sections"][0]["lines"][0] = "工作电压：5V"
        data = dict(target=task._visual_target, scope=task.scope, frame_sha256="c"*64, table=table,
                    table_digest=digest(table), heading="12V", observed_at=(self.at-timedelta(seconds=age)).isoformat())
        data["version"] = digest(data)
        path = self.store.meta/"visual-candidates"/f"{index+1}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(json.dumps(data).encode())
        return path

    def test_unseen_retryable_conflicts_empty_oldest_first_history_separate(self):
        self.candidate(1, conflict=True)
        self.candidate(4, conflict=False, age=1200)
        self.mark(3)
        self.now.return_value = self.at+timedelta(minutes=1)
        self.mark(0)
        self.assertEqual(self.order(0, 1, 2, 3, 4), [2, 1, 3, 0])
        self.assertEqual(self.order(0, 3, 4), [3, 0])
        self.assertEqual(self.order(4), [4])
        self.assertEqual(self.order(0), [0])
        self.assertEqual(self.order(1, 0), [1, 0])
        self.assertEqual(self.store.path.read_bytes(), self.before)

    def test_marker_bound_to_preexisting_candidate_and_not_a_new_confirmation(self):
        path = self.candidate(0, conflict=True)
        before = path.read_bytes()
        self.mark(0)
        self.assertEqual(path.read_bytes(), before)
        row = self.sheet()["items"][0]
        self.assertIn("visual_empty", row)
        self.assertEqual(row["visual_review"]["review"]["status"], "mismatch")
        self.assertEqual(self.order(0, 1), [1, 0])
        old = json.loads(before)
        old["frame_sha256"] = "f"*64
        old["version"] = digest({k: v for k, v in old.items() if k != "version"})
        path.write_bytes(json.dumps(old).encode())
        row = self.sheet()["items"][0]
        self.assertNotIn("visual_empty", row)
        self.assertEqual(row["visual_review"]["version"], old["version"])
        path.unlink()
        self.assertEqual(self.order(0, 1), [0, 1])

    def test_clock_and_exact_expiry(self):
        self.mark(0)
        current = self.sheet()["items"][0]["visual_empty"]
        self.assertEqual(current["expires_at"], (self.at+timedelta(hours=24)).isoformat())
        for offset, expected in ((-1, [0, 1]), (0, [1, 0]), (86399, [1, 0]), (86400, [0, 1])):
            self.now.return_value = self.at+timedelta(seconds=offset)
            self.assertEqual(self.order(0, 1), expected)

    def test_binding_rejects_cross_row_order_revision_query_interface_and_copied_project(self):
        self.mark(0)
        raw = (self.folder/"1.json").read_bytes()
        (self.folder/"2.json").write_bytes(raw)
        self.assertNotIn("visual_empty", self.sheet()["items"][1])
        state = self.store.read()
        for key in ("batch", "revision", "query", "quantity", "offline", "platform"):
            saved = deepcopy(state)
            order = saved["purchase"]
            if key == "batch":
                order[key] = "d"*32
            elif key == "revision":
                saved[key] = order[key] = 1
            elif key in ("query", "quantity"):
                order["items"][0][key] = "不同需求"
            elif key == "offline":
                order[key] = True
            else:
                order["platforms"] = ["Taobao"]
            with self.subTest(key=key):
                self.assertNotIn("visual_empty", self.sheet(saved)["items"][0])
        with patch.object(receipt.m2_interfaces, "pins", return_value={"other": "changed"}):
            self.assertNotIn("visual_empty", self.sheet()["items"][0])
        other = m1.Store(self.tmp/"copy"/"fixture")
        same_order = other.read()
        same_order["purchase"] = deepcopy(state["purchase"])
        other.save(same_order)
        (other.meta/"visual-empty").mkdir()
        (other.meta/"visual-empty"/"1.json").write_bytes(raw)
        self.assertNotIn("visual_empty", m2_purchase.view(other, other.read(), {})[1]["items"][0])

    def test_corrupt_marker_and_concurrent_change_do_not_hide_real_work(self):
        self.mark(0)
        path = self.folder/"1.json"
        original = json.loads(path.read_bytes())
        for invalid in (b"{", b"0"*1025, json.dumps(dict(original, observed_at="no")).encode(),
                        json.dumps(dict(original, notes="untrusted")).encode()):
            path.write_bytes(invalid)
            self.assertEqual(self.order(0, 1), [0, 1])
        batch = self.plan(1)
        batch.next_row()
        self.candidate(1, conflict=True)
        batch.note_empty()
        self.assertFalse((self.folder/"2.json").exists())
        self.assertEqual(self.store.path.read_bytes(), self.before)
