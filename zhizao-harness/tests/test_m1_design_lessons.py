"""Scoped evidence from past digital checks survives repeated routine builds."""
from copy import deepcopy
import unittest

from zhizao import m1_completion as completion, m1_integration as sync


def project():
    return dict(project="rig",revision=3,attempt=1,requests=["让摆臂活动"],layout=dict(
        slots=[],strategy="parallel",reason="外壳固定，重排装入顺序"),
        draft=dict(parts=[dict(id=p,code="box") for p in ("arm","case")],
                   motion=dict(insertions=[dict(part="arm",against=["case"],**{"from":[0,0,10]})])))


def check(status="fail",**kw):
    return {**dict(id="motion/sequence",name="装配顺序",parts=["arm","case"],status=status,
                   detail="相互依赖，无法按既有方向装入"),**kw}


def record(w,*checks):
    sync.observe(w,dict(checks=checks,integration=dict(project="rig",revision=4,gaps=[])))
    return w["layout_history"][-1]


class Lessons(unittest.TestCase):
    def test_changed_approach_resolves_cycle_and_survives_routine_builds(self):
        w=project()
        record(w,check())
        w["attempt"]=2
        w["draft"]["motion"]["insertions"][0]["from"]=[0,10,0]
        report=dict(design=w["draft"],project="rig",revision=4,checks=[check("pass")],
                    measurements=dict(parts={},pairs=[]))
        before=deepcopy(w)
        release=sync.review(w,report)
        self.assertEqual(before,w)
        self.assertEqual(release["lessons"][0]["result"],"resolved")
        final=record(w,check("pass"))
        self.assertEqual(final["changed_parts"],[])
        self.assertEqual(final["resolved"],["motion/sequence"])
        self.assertEqual(w["lessons"],release["lessons"])
        for i in range(3,34):
            w["attempt"]=i
            record(w,check("pass"))
        follow=dict(project="rig",revision=4,requests=["调整 arm"])
        sync.inherit(follow,dict(project="rig",design=w["draft"],integration=dict(
            layout=w["layout"],decisions=w["layout_history"],lessons=w["lessons"])),None)
        recalled=sync.context(follow)["lessons"]
        self.assertEqual(len(recalled),1)
        self.assertEqual(recalled[0]["changes"],["装配路径"])
        self.assertEqual(recalled[0]["resolved_at"],dict(revision=4,base=3,attempt=2))
        self.assertEqual(recalled[0]["path_changes"][0]["before"]["from"],[0,0,10])
        self.assertEqual(recalled[0]["path_changes"][0]["after"]["from"],[0,10,0])
        self.assertIn("相互依赖",recalled[0]["cause"])
        self.assertNotIn("inputs",recalled[0])
        self.assertNotIn("key",recalled[0])
        self.assertIn("复查",recalled[0]["scope"])

    def test_same_ordinal_new_part_criterion_or_evidence_never_auto_closes(self):
        for other in ("parts","criterion","pin","pending","subject"):
            with self.subTest(other=other):
                w=project()
                record(w,check())
                p=check("pass")
                if other=="parts":
                    p["parts"]=["base"]
                elif other=="criterion":
                    p["criterion"]={"size":3}
                elif other=="pin":
                    w["decision_pins"]={"arm":{"version":"replaced"}}
                elif other=="pending":
                    p["status"]="pending"
                else:
                    w["draft"]["motion"]["insertions"][0]["part"]="case"
                self.assertEqual(record(w,p)["resolved"],[])
                row=sync.context(w)["lessons"][0]
                self.assertEqual(row["result"],"failed")
                if other=="pin":
                    self.assertIn("接口依据已变",row["scope"])

    def test_project_boundary_and_only_relevant_bounded_context(self):
        w=project()
        record(w,*[check(id=f"appearance/{i}",criterion={"z":i},parts=[f"part{i}"]) for i in range(24)])
        self.assertEqual(len(w["lessons"]),16)
        w["requests"]=["复查 part9"]
        self.assertEqual(len(sync.context(w)["lessons"]),4)
        self.assertEqual(sync.context(w)["lessons"][0]["parts"],["part9"])
        foreign=dict(project="other",revision=3,layout=w["layout"],lessons=w["lessons"])
        self.assertEqual(sync.context(foreign)["lessons"],[])
        before=deepcopy(foreign)
        sync.inherit(foreign,dict(project="rig",integration=dict(layout={},lessons=w["lessons"])),None)
        sync.observe(foreign,dict(integration=dict(project="rig"),checks=[check()]))
        self.assertEqual(foreign,before)

    def test_motion_path_reordering_keeps_only_identical_predicates(self):
        w=project()
        path=w["draft"]["motion"]["insertions"][0]
        check0=check(id="motion/insert0")
        key=completion.comparison_key(check0,w["draft"])
        w["draft"]["motion"]["insertions"].insert(0,dict(path,**{"from":[10,0,0]}))
        self.assertNotEqual(key,completion.comparison_key(check0,w["draft"]))
        self.assertEqual(key,completion.comparison_key(check(id="motion/insert1"),w["draft"]))
        record(w,check0)
        event=record(w,check("pass",id="motion/insert1"))
        self.assertEqual(event["resolved"],[])

    def test_hole_group_or_fastener_substitution_not_a_fix(self):
        w=project()
        w["draft"]["mates"]=[dict(kind="hole_pattern",a="arm",b="case",axis="z",count=4)]
        w["draft"]["systems"]=dict(fasteners=[dict(mate=0,head="arm",kind="bolt_nut")])
        issue=check(id="system/fasteners/0")
        record(w,issue)
        w["draft"]["systems"]["fasteners"][0]["kind"]="self_tap"
        self.assertEqual(record(w,dict(issue,status="pass"))["resolved"],[])


if __name__=="__main__":
    unittest.main()
