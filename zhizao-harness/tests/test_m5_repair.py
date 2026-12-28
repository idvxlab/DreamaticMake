"""Repair may change shape, never erase its unverified inspection targets."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zhizao import m1_completion as policy, m1_integration as coordination, m5
from test_m5_geometry import case_design, fabricate


class RepairCoverage(unittest.TestCase):
    def test_automatic_repair_keeps_shell_members_sections_and_tolerance(self):
        before=case_design()
        before["rules"]=[]
        before["appearance"]["mesh_tolerance"]=.08
        before["visual"]={"locks":[{"view":"front","min_iou":.98,"revision":1}],
                          "references":[{"view":"side","file":"a"*64+".png"}]}
        for change in ({"shell":"board","inside":[]},{"mesh":[]},{"inside":[]},
                       {"sections":[10,35]},{"mesh_tolerance":.12},{"wall":.5},{"gap":.25}):
            after=deepcopy(before)
            after["appearance"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                policy.protect_repair(before,after)
        for name in ("references","locks"):
            after=deepcopy(before)
            after["visual"].pop(name)
            with self.assertRaises(ValueError):
                policy.protect_repair(before,after)
        after=deepcopy(before)
        after["appearance"].update(mesh=["board","case"],sections=[32,10,15],
                                   wall=2.1,gap=1.1,mesh_tolerance=.04,intent="变更圆角")
        policy.protect_repair(before,after)

    def test_implicit_tolerance_and_shell_cannot_be_removed_by_preserving_intent(self):
        before=case_design()
        before["rules"]=[]
        before["appearance"]={"intent":"保留外观","mesh":["case"],"shell":"case"}
        for change in ({"shell":"","mesh":[]},{"mesh":[]},{"mesh_tolerance":.16}):
            after=deepcopy(before)
            after["appearance"]=m5.normalize(change,before["parts"],before["appearance"])
            with self.assertRaises(ValueError):
                policy.protect_repair(before,after)

    def test_feedback_follows_definition_despite_reordering(self):
        def check(i,part,status="pass",z=11):
            return dict(id=f"appearance/{i}",name="截面壁厚",status=status,unit="mm",value=1.5,
                        parts=[part],criterion={"z_mm":z,"wall_mm":1.2})
        def record(work,checks):
            observation={"checks":checks+[dict(id="wait",name="其他项",status="fail")],
                         "integration":{"gaps":[]}}
            coordination.observe(work,observation)
            return policy.assess(work,observation),work["layout_history"][-1]
        original={"attempt":1,"revision":0,"layout":{"strategy":"parallel"}}
        record(original,[check(1,"shell","fail")])
        for other in [check(1,"tail"),check(1,"shell",z=12),check(1,"shell","pending")]:
            work=deepcopy(original)
            review,event=record(work,[other])
            self.assertEqual(event["resolved"],[])
            self.assertEqual(review["improved"],[])
        review,event=record(original,[check(1,"tail"),check(2,"shell")])
        self.assertEqual(event["resolved"],["appearance/1"])
        self.assertEqual(event["resolved_as"],{"appearance/1":"appearance/2"})
        self.assertEqual(review["improved"],["appearance/2"])

    def test_legacy_history_cannot_assign_an_unknown_ordinal_to_a_different_check(self):
        work={"attempt":3,"revision":1,"layout":{"strategy":"parallel"},
              "layout_history":[{"checked":True,"failures":["appearance/1","motion/sequence"]}]}
        coordination.observe(work,dict(integration=dict(gaps=[]),checks=[
            dict(id="appearance/1",name="曲面与制造网格对照",parts=["tail"],status="pass"),
            dict(id="motion/sequence",status="pass")]))
        self.assertEqual(work["layout_history"][-1]["resolved"],["motion/sequence"])

    def test_real_distinct_sections_have_separate_identities(self):
        data=case_design()
        with TemporaryDirectory() as tmp:
            root=Path(tmp)/"stage"
            report=m5.review(root,data,fabricate(root,data))
        walls=[r for r in report["checks"] if r["name"]=="截面壁厚"]
        self.assertEqual(len(walls),3)
        self.assertEqual(len({policy.comparison_key(c) for c in walls}),3)
        self.assertEqual(policy.comparison_key(walls[0]),
                         policy.comparison_key({**walls[0],"id":"appearance/83","status":"fail","value":0}))
        self.assertNotEqual(policy.comparison_key(walls[0]),
                            policy.comparison_key({**walls[0],"criterion":{"z_mm":10,"wall_mm":.1}}))
