"""Only the verified, bounded set of probes from the last answer is reusable."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import m1_prior_trials as trials, m2_assets as assets, m2_resources as resources
from zhizao.m1_rules import digest
from zhizao.m1_store import Store


class PriorTrials(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.lib = root / "library"
        env = patch.dict(os.environ, ZHIZAO_LIBRARY=str(self.lib))
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(root / "machine")
        self.state = self.store.read()
        stage = self.store.stage()
        (stage / "assembly.step").write_bytes(b"verified assembly")
        self.assembly = sha256((stage / "assembly.step").read_bytes()).hexdigest()
        self.active = dict(project="machine", revision=1, design=dict(parts=[dict(id="plug"), dict(id="wall")]),
                           measurements=dict(parts={"plug": {}, "wall": {}}), motion=dict(source_sha256=self.assembly))
        (stage / "engineering.json").write_text(json.dumps(self.active), encoding="utf8")
        self.release = self.store.publish(self.state, stage, 0)
        self.tools = []
        self.run = dict(tools=self.tools, evidence_scope="none", base_revision=1, actions=["tools", "answer"])
        self.state.update(last_run=self.run, last_status="answer")
        self.box = dict(min=[0,0,0], max=[2,3,4], size=[2,3,4], volume=24, solids=1)
        # Stub only the geometric computation. Use the real asset and operation digests.
        model = b"ISO-10303-21;\nEND-ISO-10303-21;"
        metadata = dict(name="Reference", version="A", source="Local", applicability="Family",
                        evidence=json.dumps(dict(scope="family_candidate")), simplifications="None")
        with patch.object(assets.geometry, "_run_worker", return_value=self.box), patch.object(assets, "version", return_value="stub"):
            self.asset = assets._register(self.lib, metadata, step=model)
        self.first = self.add(True)
        self.last = self.add(False)

    def add(self, blocked):
        ident = self.asset["id"]
        args = dict(a="plug", candidate=ident, rotation=[90,0,0], offset=[1,2,3],
                    probe=[-5,1,2,0,4,5 if blocked else 4])
        pairs = [dict(part="plug", status="contact"), dict(part="wall", status="interference" if blocked else "clear")]
        probe = dict(assumption=True, complete=True, bounds_mm=args["probe"], checked_parts=2, pairs=pairs,
                     status="interference" if blocked else "contact", contacts=["plug"], blockers=["wall"] if blocked else [])
        pose = dict(pose=trials.fit._arguments(args), probe=probe, note="static",
                    comparison=dict(complete=True, part="plug", assembly_sha256=self.assembly, candidate_mm=self.box))
        trial = dict(project="machine", revision=1, part="plug", candidate=ident, candidate_sha256=self.asset["step_sha256"],
                     assembly_sha256=self.assembly, automatic=False, reference_only=True, planned=1, poses=[pose])
        return self.invoke(args, dict(revision=1, part="plug", trial=trial))

    def invoke(self, args, result):
        with patch.object(resources, "_run", return_value=result):
            resources.invoke(self.store, dict(revision=1, tool_history=self.tools, readonly=True), "measure", args)
        return self.store.meta / "operations" / (self.tools[-1]["id"] + ".json")

    def recent(self):
        return trials.recent(self.store, self.state, self.active)

    def test_retains_distinct_controls_no_write_and_no_binding(self):
        self.tools.insert(0, dict(name="discover"))
        self.invoke(dict(a="plug"), dict(revision=1, part="plug", **self.box))
        before = deepcopy(self.state)
        rows = self.recent()
        self.assertEqual([r["status"] for r in rows], ["interference", "contact"])
        self.assertEqual([r["blockers"] for r in rows], [["wall"], []])
        self.assertEqual([r["probe"][-1] for r in rows], [5, 4])
        for i, row in enumerate(rows, 1):
            self.assertEqual(row["receipt"], self.tools[i]["id"])
            self.assertEqual(row["result_sha256"], self.tools[i]["result_sha256"])
            self.assertEqual(row["candidate_mm"], self.box)
            self.assertEqual(row["contacts"], ["plug"])
            self.assertTrue(row["reference_only"] and row["assumption"])
            self.assertNotIn("pairs", row)
        self.assertEqual(before, self.state)
        self.assertFalse((self.store.meta / "private-assets").exists())

    def test_rejects_wrong_project_revision_run_and_assembly(self):
        for obj, changes in [(self.active, dict(project="other")), (self.active, dict(revision=2)),
                             (self.run, dict(base_revision=2)), (self.run, dict(evidence_scope="draft")),
                             (self.run, dict(actions=["build","answer"])), (self.run, dict(readonly=False)),
                             (self.state, dict(last_status="waiting"))]:
            with self.subTest(changes=changes), patch.dict(obj, changes):
                self.assertEqual(self.recent(), [])
        (self.release / "assembly.step").write_bytes(b"another assembly")
        self.assertEqual(self.recent(), [])

    def test_missing_latest_or_malformed_never_returns_older_probe(self):
        op = json.loads(self.last.read_bytes())
        op["result"]["trial"]["poses"][0]["probe"]["status"] = "clear"
        self.last.write_text(json.dumps(op), encoding="utf8")
        self.assertEqual(self.recent(), [])
        self.last.write_bytes(b"{")
        self.assertEqual(self.recent(), [])
        self.last.unlink()
        self.assertEqual(self.recent(), [])

    def test_changed_invariants_even_when_receipt_digest_matches(self):
        original = json.loads(self.last.read_bytes())
        for path, value in [
            ("trace.project", "elsewhere"), ("trace.origin", "standalone"), ("trace.revision", 2),
            ("input.probe", [0,0,0,1,1,1]), ("input.rotation", [90,False,0]), ("input.offset", [1,2,4]),
            ("input.a", "wall"), ("input.candidate", "0"*64), ("input.draft", True), ("result.draft", "prior"),
            ("result.trial.project", "other"), ("result.trial.reference_only", False),
            ("result.trial.candidate_sha256", "0"*64), ("result.trial.assembly_sha256", "0"*64),
            ("result.trial.poses.0.comparison.complete", False), ("result.trial.poses.0.probe.complete", False),
            ("result.trial.poses.0.probe.assumption", False), ("result.trial.poses.0.probe.checked_parts", 1),
            ("result.trial.poses.0.probe.contacts", ["other"]), ("result.trial.poses.0.probe.status", "clear"),
        ]:
            with self.subTest(path=path):
                op = deepcopy(original)
                target = op
                *keys, key = path.split(".")
                for k in keys:
                    target = target[int(k) if k.isdigit() else k]
                target[key] = value
                op["trace"]["result_sha256"] = digest(op["result"])
                self.tools[-1] = op["trace"]
                self.last.write_text(json.dumps(op), encoding="utf8")
                self.assertEqual(self.recent(), [])

    def test_unreadable_or_changed_asset_and_trace_mismatch(self):
        with patch.dict(self.tools[-1], at="later"):
            self.assertEqual(self.recent(), [])
        step = self.lib / self.asset["id"] / "model.step"
        step.write_bytes(b"ISO-10303-21;changed;END-ISO-10303-21;")
        self.assertEqual(self.recent(), [])
        step.unlink()
        self.assertEqual(self.recent(), [])

    def test_cap_counts_actual_probes_and_never_drops_controls(self):
        for _ in range(6):
            self.add(True)
        self.assertEqual(len(self.recent()), 8)
        self.add(False)
        self.assertEqual(self.recent(), [])

    def test_current_uses_only_new_tools_and_never_falls_back_to_last_answer(self):
        work = dict(revision=1, project="machine", tool_history=deepcopy(self.tools), tool_start=2)
        current = lambda: trials.current(self.store, self.state, self.active, work)
        self.assertEqual(current(), [])
        self.assertEqual(len(self.recent()), 2)
        self.tools = work["tool_history"]
        self.add(False)
        rows = current()
        self.assertEqual([r["receipt"] for r in rows], [self.tools[2]["id"]])
        self.assertEqual(rows[0]["status"], "contact")
        for changes in (dict(project="other"), dict(revision=2), dict(tool_start=-1), dict(tool_start=True)):
            with patch.dict(work, changes):
                self.assertEqual(current(), [])
        damaged = self.add(True)
        damaged.unlink()
        self.assertEqual(current(), [])
        self.assertEqual(len(self.recent()), 2)

    def test_current_never_projects_a_draft_or_an_unbound_probe(self):
        work = dict(revision=1, tool_history=self.tools)
        self.assertEqual(trials.current(self.store, self.state, self.active, work), self.recent())
        op = json.loads(self.last.read_bytes())
        op["input"]["draft"] = True
        op["result"].update(draft="checked", published=False)
        op["trace"]["result_sha256"] = digest(op["result"])
        self.tools[-1] = op["trace"]
        self.last.write_text(json.dumps(op), encoding="utf8")
        self.assertEqual(trials.current(self.store, self.state, self.active, work), [])
        self.assertEqual(self.recent(), [])


if __name__ == "__main__":
    unittest.main()
