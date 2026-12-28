"""A component revision can replace the full proven mating set, never a subset."""
from copy import deepcopy
from unittest import TestCase

from test_m1_mounting_targets import panel,face
from zhizao import m1_integration, m1_mounting as mounting, m2_mates


def ref(pid,key,mm):
    version="v_"+pid
    binding="pin_"+pid
    return dict(status="measured",binding=binding,version=version,dimensions={},
                features={key:dict(source="离线测试",version=version,binding=binding,mm=mm)})


class SharedRevision(TestCase):
    def setUp(self):
        self.report=panel()
        self.report.update(project="trial",revision=3)
        self.design=self.report["design"]
        self.design["systems"]=dict(prints=[dict(part="cover"),dict(part="wall")])
        self.layout=dict(slots=[dict(part="switch"),dict(part="nut",included_with="switch")])
        self.refs={"switch":ref("switch","shaft_diameter",13),"nut":ref("nut","bore",13.2)}
        self.next=[dict(m,diameter_a=13,diameter_b=m["diameter_b"]+1) for m in self.design["mates"]]

    def baseline(self,report=None):
        return mounting.revised_baseline(self.design,self.next,self.refs,self.layout,
                 report=self.report if report is None else report)

    def test_new_set_replaces_old_checks_with_same_clearances_in_any_order(self):
        original=deepcopy(self.report)
        self.next.reverse()
        plan,=mounting.shared_fits(self.report,self.refs,self.layout)
        self.assertEqual([p["bore_mm"] for p in plan["peers"]],[13.6,13.6,13.2])
        self.assertTrue(plan["ready"])
        baseline=self.baseline()
        self.assertEqual(baseline["mates"],list(reversed(self.next)))
        final=m2_mates.inherit(self.design["parts"],baseline,self.design,self.next,"按录入的尺寸继续")
        self.assertEqual(len(final),3)
        # A proposal alone cannot pass inspection against the original STEP.
        model=dict(self.design,mates=final)
        measured=deepcopy(self.report["measurements"])
        self.assertTrue(any(c["status"]=="fail" for c in m2_mates.verify(model,measured)))
        for body in measured["parts"].values():
            body["cylinders"][0]["diameter"]+=1
        self.assertTrue(all(c["status"]=="pass" for c in m2_mates.verify(model,measured)))
        self.assertEqual(original,self.report)

    def test_missing_or_conflicting_companion_never_estimated_from_housing(self):
        for bad in [None,ref("nut","bore",13.3),ref("nut","bore",13.1),
                    dict(self.refs["nut"],binding="other"),dict(self.refs["nut"],status="pending")]:
            with self.subTest(bad=bad):
                self.refs["nut"]=bad or {}
                plan,=mounting.shared_fits(self.report,self.refs,self.layout)
                self.assertFalse(plan["ready"])
                self.assertNotIn("bore_mm",plan["peers"][-1])
                self.assertEqual(self.baseline(),self.design)

    def test_no_partial_changes_even_with_explicit_link(self):
        self.layout["slots"][0]["feature_links"]={"shaft_diameter":dict(axis="y",peer="cover")}
        saved=deepcopy(self.next)
        for case in ("partial","duplicate","moved","missing","looser","wrong_side","count","wrong_diameter"):
            self.next=deepcopy(saved)
            if case=="partial": self.next[1]=self.design["mates"][1]
            if case=="duplicate": self.next.append(self.next[0])
            if case=="moved": self.next[2]["axis"]="x"
            if case=="missing": self.next.pop()
            if case=="looser": self.next[0]["diameter_b"]+=.2
            if case=="wrong_side": self.next[1].update(a="wall",b="switch")
            if case=="count": self.next[2]["count"]=2
            if case=="wrong_diameter": self.next[2]["diameter_a"]=13.1
            with self.subTest(case=case):
                self.assertEqual(self.baseline(),self.design)
        self.next=deepcopy(saved)
        self.assertEqual(self.baseline()["mates"],self.next)

    def test_cross_revision_ambiguous_geometry_or_incomplete_prior_check(self):
        work=dict(project="trial",revision=3)
        self.assertIs(m1_integration.mounting_baseline(work,self.report),self.report)
        self.assertIsNone(m1_integration.mounting_baseline(dict(work,revision=2),self.report))
        self.assertIsNone(m1_integration.mounting_baseline(dict(work,project="other"),self.report))
        for issue in ("stale","missing","ambiguous","failed","offset"):
            old=deepcopy(self.report)
            if issue=="stale": old["design"]["title"]="other"
            if issue=="missing": del old["measurements"]["parts"]["wall"]
            if issue=="ambiguous": old["measurements"]["parts"]["switch"]["cylinders"].append(face(12,30,internal=False))
            if issue=="failed": old["checks"][1]["status"]="fail"
            if issue=="offset": old["measurements"]["parts"]["cover"]["cylinders"][0]["center"][0]=.7
            with self.subTest(issue=issue):
                self.assertEqual(self.baseline(old),self.design)

    def test_purchased_or_imported_peer_cannot_be_treated_as_printed(self):
        self.design["parts"][1]["code"]="asset:vendor"
        self.assertEqual(self.baseline(),self.design)
        self.design["parts"][1]["code"]="fixture"
        self.layout["slots"].append(dict(part="cover"))
        self.assertEqual(self.baseline(),self.design)

    def test_cannot_promote_unsigned_readback_to_authority(self):
        self.refs["switch"]["features"]["shaft_diameter"].pop("version")
        self.assertEqual(self.baseline(),self.design)
        self.assertEqual(mounting.shared_fits(self.report,self.refs,self.layout),[])
