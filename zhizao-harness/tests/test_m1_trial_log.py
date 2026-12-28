"""An operator's scoped observation must never mutate a release or count as full acceptance."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from zhizao import m1
from zhizao.m1_store import Store


class TrialLog(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)/"testcase"
        self.store=Store(self.folder)
        self.release()

    def release(self,criterion="检查限位"):
        s=self.store.read()
        stage=self.store.stage()
        step=b"test only"
        (stage/"assembly.step").write_bytes(step)
        rev=s["revision"]+1
        tests=[dict(id="fit",parts=["base","axis"],criterion=criterion),
               dict(id="size",parts=["axis"],criterion="核对直径")]
        book=dict(revision=rev,project=self.folder.name,tests=tests,assembly_sha256=sha256(step).hexdigest())
        (stage/"workshop.json").write_text(json.dumps(book))
        (stage/"engineering.json").write_text(json.dumps(dict(revision=rev,design={"title":"fixture"})))
        return self.store.publish(s,stage,s["revision"])

    def record(self,uid="abc-001",rev=1,**change):
        state=self.store.read()
        row=dict(revision=rev,release=state["history"][rev-1]["sha256"],
                 operator="测试员",text="  手动试装\n仍有卡顿  ",outcome="fail",test_id="fit")
        row.update(change)
        return m1.execute(self.folder,"trial_record",json.dumps(row,ensure_ascii=False),
                          expected=state["revision"],request_id=uid)

    def test_scope_replay_and_explicit_retest(self):
        a=self.record()
        f=a["trial_results"]["fit"]
        self.assertEqual(f["text"],"  手动试装\n仍有卡顿  ")
        self.assertEqual(f["parts"],["axis","base"])
        self.assertEqual(len(a["physical_review"]),1)
        self.assertTrue(self.record()["replayed"])
        b=self.record("abc-002",outcome="pass",text="同版另一次通过")
        self.assertEqual(b["trial_results"]["fit"]["outcome"],"fail")
        c=self.record("abc-003",outcome="pass",text="复核卡顿",supersedes=f["fact_id"])
        self.assertEqual(c["physical_review"],[])
        self.assertEqual(len(c["facts"]),3)
        self.assertEqual(c["revision"],1)
        self.assertTrue(self.store.verify(self.store.read())["ok"])
        with self.assertRaises(ValueError):
            self.record("abc-004",outcome="pass",supersedes=f["fact_id"])

    def test_late_record_is_bound_to_actual_release(self):
        self.release(criterion="改版试验条件")
        a=self.record()
        self.assertEqual(a["trial_results"],{})
        self.assertEqual(a["facts"][0]["revision"],1)
        self.assertEqual(a["facts"][0]["release"],a["history"][0]["sha256"])
        with self.assertRaises(ValueError):
            self.record("abc-002",2,outcome="pass",supersedes=a["facts"][0]["fact_id"])

    def test_single_weighing_never_overrides_whole_fit_conclusion(self):
        from zhizao import m1_trial_log
        for outcome in ("pass","fail"):
            fit=dict(test_id="fit",fact_id="first",outcome=outcome,revision=1)
            mass=dict(fit,fact_id="new",outcome="observed",weighing=dict(part="arm",mass_g=1))
            self.assertEqual(m1_trial_log.summary(dict(revision=1,facts=[fit,mass]))["fit"],fit)

    def test_reject_unsupported_or_fabricated_scope(self):
        for changes in (dict(test_id="unknown"),dict(release="abc"),dict(operator=" "),
                        dict(parts=["fake"]),dict(outcome="accepted"),dict(text=""),dict(text="a"*2001)):
            with self.subTest(changes=list(changes)),self.assertRaises(ValueError):
                self.record(**changes)
        self.assertEqual(self.store.read()["facts"],[])

    def test_modified_old_release_rejected(self):
        old=self.store.folder(self.store.read())
        self.release()
        (old/"workshop.json").write_text("{}")
        with self.assertRaises(ValueError):
            self.record()
        self.assertEqual(self.store.read()["facts"],[])
