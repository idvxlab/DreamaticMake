"""Physical feedback belongs to the release on which it was observed."""
from copy import deepcopy
import unittest

from zhizao.m1_rules import graph, physical_context


def history(n):
    return [dict(revision=i,sha256=str(i)*64) for i in range(1,n+1)]


def trial(rev=1, **fields):
    return {**dict(fact_id="a"*32,release=str(rev)*64,revision=rev,parts=["arm","hub"],
                   test_id="clearance",criterion_sha256="0"*64,at="2026-11-19",operator="person",
                   outcome="fail",source="实物观察",text="现场原话"),**fields}


def current(facts,previous=(),rev=1):
    state=dict(facts=facts,revision=rev,history=history(rev))
    report=dict(revision=rev,design={"parts":[{"id":"arm"}]},impact=dict(physical_review=previous))
    return physical_context(state,report)


def revise(facts,previous=(),rev=1,changed=()):
    design=dict(parts=[dict(id=pid,code="box",color="#000000",offset=[0,0,0],name=pid)
                       for pid in ("arm","hub","base")],rules=[])
    measured=dict(parts={p["id"]:{} for p in design["parts"]})
    return graph(design,measured,[],design,facts,changed,previous_review=previous,
                 history=history(rev))["physical_review"]


class PhysicalHistory(unittest.TestCase):
    def test_carry_legacy_free_text_across_repeated_edits(self):
        old=dict(revision=1,release="1"*64,text="清理后仍卡住")
        facts=[old,deepcopy(old)]
        before=deepcopy(facts)
        pending=revise(facts,changed=["arm"])
        for rev in (2,3,4):
            pending=revise(facts,pending,rev)
            self.assertEqual(len(pending),1)
            self.assertEqual(pending[0]["text"],old["text"])
            self.assertEqual(pending[0]["revision"],1)
            self.assertEqual(pending[0]["parts"],["arm","base","hub"])
        self.assertEqual(facts,before)
        self.assertEqual(current(facts+[trial(5,outcome="pass",supersedes=pending[0]["fact_id"])],pending,5),pending)
        self.assertEqual(current([],pending,5),[])

    def test_matching_explicit_retest_same_revision_only_after_the_failure(self):
        old=trial()
        new=trial(fact_id="b"*32,supersedes=old["fact_id"],outcome="pass",parts=["hub","arm"])
        self.assertEqual(current([old,new]),[])
        self.assertEqual(len(current([new,old])),1)
        for change in [dict(test_id="other"),dict(parts=["arm"]),dict(outcome="observed"),
                       dict(supersedes=None),dict(operator=""),dict(release="9"*64),
                       dict(criterion_sha256="b"*64),dict(fact_id="bad"),dict(fact_id=old["fact_id"])]:
            with self.subTest(change=change):
                self.assertEqual(len(current([old,{**new,**change}])),1)

    def test_replacement_or_backfill_does_not_close_a_new_review(self):
        old=trial(outcome="pass")
        pending=revise([old],changed=["hub"])
        self.assertEqual(pending[0]["review_from_revision"],2)
        stale=trial(fact_id="b"*32,outcome="pass",supersedes=old["fact_id"])
        self.assertEqual(current([old,stale],pending,2),pending)
        passed=trial(2,fact_id="c"*32,outcome="pass",supersedes=old["fact_id"])
        self.assertEqual(current([old,passed],pending,2),[])
        self.assertEqual(revise([old,passed],pending,2),[])
        again=revise([old,passed],pending,2,changed=["hub"])
        self.assertEqual([p["fact_id"] for p in again],[passed["fact_id"]])
        self.assertEqual(current([old,passed],again,3),again)

    def test_empty_or_unpublished_state(self):
        self.assertEqual(physical_context({},None),[])
        self.assertEqual(physical_context(dict(revision=1,facts=[trial()]),{}),[])
        self.assertEqual(physical_context(dict(revision=1,facts=[trial()]),dict(revision=2,design=dict(parts=[]))),[])
        self.assertEqual(physical_context(dict(revision=1,facts=[trial()],history=history(1)),
                                          dict(revision=1,design=dict(parts=[]))),[])


if __name__=="__main__":
    unittest.main()
