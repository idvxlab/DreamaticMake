"""A new assembly route may be useful without establishing a pass for the old one."""
from copy import deepcopy
import unittest

from zhizao import m1_integration as sync


def begin():
    work=dict(project="fixture",revision=0,attempt=1,requests=["设计小摇杆"],
              layout=dict(slots=[],strategy="parallel",reason="调整装配顺序"),
              draft=dict(parts=[dict(id=p,code="box") for p in ("arm","base","motor")],motion=dict(
                  insertions=[{"part":"arm","from":[50,0,0],"against":["motor"]},
                              {"part":"arm","from":[0,0,30],"against":["base"]}],
                  tools=[dict(part="arm",at=[1,0,0],axis=[1,0,0],length=40,radius=2,against=["motor"])])))
    sync.observe(work,dict(checks=[dict(id="motion/sequence",status="fail",parts=["arm","base","motor"],
                                    name="安装顺序",detail="装配顺序成环")],
                            integration=dict(project="fixture",revision=1,gaps=[])))
    work["attempt"]=2
    work["draft"]["motion"]["insertions"]=[{"part":"arm","from":[10,0,0],"against":["motor","base"]}]
    work["draft"]["motion"]["tools"][0]["against"]=["motor","base"]
    return work


def passed():
    return [dict(id="motion/"+key,status="pass",parts=["arm","base","motor"])
            for key in ("sequence","insert0","tool0")]


def active():
    w=begin()
    return dict(project="fixture",revision=3,base=2,interfaces={},design=w["draft"],checks=passed(),
                appearance={"sha256":"assembly"},integration=dict(project="fixture",revision=3,
                    layout=w["layout"],lessons=w["lessons"]),
                motion=dict(sequence={"status":"ordered"},spec=deepcopy(w["draft"]["motion"]),
                            checks=passed(),source_sha256="assembly"))


def next_task(previous):
    work=dict(project="fixture",revision=3,requests=["调整电机位置"])
    sync.inherit(work,previous,None)
    return work


class Alternatives(unittest.TestCase):
    def test_distinct_plan_keeps_failure_but_records_subsequent_checks(self):
        work=begin()
        initial=deepcopy(work["lessons"][0])
        sync.observe(work,dict(checks=passed(),integration=dict(project="fixture",revision=1,gaps=[])))
        self.assertEqual(work["layout_history"][-1]["resolved"],[])
        record=deepcopy(work["lessons"][0])
        alt=record.pop("alternative")
        self.assertEqual(record,initial)
        self.assertEqual(alt["checked_at"],dict(base=0,revision=1,attempt=2))
        self.assertEqual(len(alt["path_changes"]),2)
        change=alt["path_changes"][0]
        self.assertEqual(change["operation"],"装入/arm")
        self.assertEqual([r["from"] for r in change["before"]],[[50,0,0],[0,0,30]])
        self.assertEqual(change["after"][0]["from"],[10,0,0])
        self.assertEqual(alt["path_changes"][1]["after"][0]["obstacles"],2)
        for number in range(3,14):
            work["attempt"]=number
            sync.observe(work,dict(checks=passed(),integration=dict(project="fixture",revision=1,gaps=[])))
        self.assertEqual(work["lessons"][0]["alternative"],alt)

    def test_inherit_a_verified_release_on_first_turn_without_mutating_it(self):
        release=active()
        before=deepcopy(release)
        work=next_task(release)
        row=sync.context(work)["lessons"][0]
        self.assertEqual(row["alternative"]["checked_at"],dict(base=2,revision=3))
        self.assertEqual(row["result"],"failed")
        self.assertIn("替代工序",row["scope"])
        self.assertNotIn("inputs",row["alternative"])
        self.assertNotIn("approaches",row)
        self.assertNotIn("resolved_at",row)
        self.assertEqual(release,before)
        work["decision_pins"]={"motor":{"version":"different"}}
        changed=sync.context(work)["lessons"][0]
        self.assertNotIn("alternative",changed)
        self.assertIn("接口依据已变",changed["scope"])

    def test_do_not_recover_from_foreign_incomplete_or_changed_evidence(self):
        for kind in ("revision","source","interface","check","plan","sequence","old_snapshot","project","subject"):
            with self.subTest(kind=kind):
                release=active()
                if kind=="revision":
                    release["integration"]["revision"]=2
                elif kind=="source":
                    release["motion"]["source_sha256"]="other"
                elif kind=="interface":
                    release["interfaces"]={"motor":{"version":"other"}}
                elif kind=="check":
                    release["checks"].pop()
                elif kind=="plan":
                    release["motion"]["spec"]["tools"][0]["radius"]=1
                elif kind=="sequence":
                    release["motion"]["sequence"]["status"]="fail"
                elif kind=="old_snapshot":
                    release["integration"]["lessons"][0]["approaches"]["装入/arm"].pop()
                elif kind=="subject":
                    release["design"]["motion"]["tools"][0]["part"]="motor"
                    release["motion"]["spec"]=deepcopy(release["design"]["motion"])
                else:
                    release["integration"]["lessons"][0]["project"]="other"
                work=next_task(release)
                if kind=="project":
                    self.assertEqual(work["lessons"],[])
                else:
                    self.assertNotIn("alternative",work["lessons"][0])

    def test_no_alternative_if_any_required_inspection_is_not_verified(self):
        for case in ("missing","duplicate","pending","fail","wrong_part","criterion","different_pin"):
            with self.subTest(case=case):
                work=begin()
                checks=passed()
                if case=="missing":
                    checks.pop()
                elif case=="duplicate":
                    checks.append(deepcopy(checks[1]))
                elif case in ("pending","fail"):
                    checks[1]["status"]=case
                elif case=="wrong_part":
                    checks[-1]["parts"]=["arm","motor"]
                elif case=="criterion":
                    checks[0]["criterion"]="unrelated"
                elif case=="different_pin":
                    work["decision_pins"]={"motor":{"version":"v2"}}
                sync.observe(work,dict(checks=checks,integration=dict(project="fixture",revision=1,gaps=[])))
                self.assertNotIn("alternative",work["lessons"][0])
                self.assertEqual(work["lessons"][0]["result"],"failed")
