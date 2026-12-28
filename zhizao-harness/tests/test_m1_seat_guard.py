"""Regression tests use a single synthetic, disposable named STEP assembly."""
from copy import deepcopy
import json
import unittest

import cadquery as cq

import test_m6_head_seat as samples
from test_m6_fasteners import fixture
from zhizao import m1_seat_guard as guard, m6_fasteners


class SeatGuard(unittest.TestCase):
    def setUp(self):
        sample=samples.HeadSeat()
        sample.setUp()
        self.addCleanup(sample.doCleanups)
        self.stage=sample.stage
        self.original=sample.cut_plate(cq.Solid.makeBox(8,6,6,(2.3,-3,-1)))
        self.item=dict(name="连接件",quantity="1套",specs=[])
        self.work=dict(project="shared",revision=7,source_items=[self.item])
        self.first=self.check()
        self.tasks=guard.review(self.work,self.first)
        self.assertEqual(self.tasks[0]["metric"]["value"],.2)

    def check(self,source=None,**updates):
        r=deepcopy(source or self.original)
        r.update(project="shared",base=7,revision=8)
        r["design"]["systems"]["fasteners"][0].update(updates)
        result=m6_fasteners.evaluate(self.stage,r,self.work,r["checks"])
        r["systems"]={"fasteners":result}
        return r

    def test_washer_unmatched_row_weak_assumption_and_ordinal_do_not_clear(self):
        for update in ({"washer_mm":.01},{"name":"另一连接件","head_diameter_mm":4.4},
                       {"head_diameter_mm":4.4}):
            with self.subTest(update=update):
                self.item["specs"]=[dict(basis="assumption",value="头部直径4.4mm")]
                r=self.check(**update)
                r["systems"]["fasteners"]["groups"][0]["mate"]=11
                t,=guard.review(self.work,r)
                self.assertNotIn("metric",t)
                self.assertIn("不可直接试制",t["summary"])
        self.assertEqual(self.tasks[0]["metric"]["key"],guard.review(self.work,self.check())[0]["metric"]["key"])

    def test_repaired_plate_and_live_final_bill(self):
        fixed=self.check(fixture(self.stage))
        self.assertEqual(guard.review(self.work,fixed),[])
        before=deepcopy(self.work)
        self.assertEqual(guard.pending(self.work,fixed,items=[dict(self.item,price=99)]),[])
        self.assertTrue(guard.pending(self.work,fixed,items=[dict(self.item,quantity="2套")]))
        self.assertEqual(before,self.work)
        fixed["systems"]["fasteners"]["groups"]=[]
        self.assertTrue(guard.pending(self.work,fixed))
        self.assertTrue(guard.review(self.work,fixed))

    def test_bound_reselection_is_checkable_but_cannot_be_replaced_afterwards(self):
        self.item["specs"]=[dict(basis="design",value="头部直径4.4mm")]
        revised=self.check(head_diameter_mm=4.4)
        self.assertEqual(guard.review(self.work,revised),[])
        self.assertFalse(guard.pending(self.work,json.loads(json.dumps(revised))))
        self.assertTrue(guard.pending(dict(self.work,seat_guard={}),revised))
        self.item["specs"]=[]
        self.assertTrue(guard.pending(self.work,revised))
        self.assertTrue(guard.review(self.work,revised))
        self.assertTrue(guard.review(self.work,self.check(head_diameter_mm=4.4)))

    def test_finish_range_covers_the_bore_at_minimum_and_seat_at_maximum(self):
        for text,nominal,ok in (("加工后头径4.3至4.4mm",4.4,True),("加工后头径4.3至4.5mm",4.4,False),
                                ("加工后头径2.2至4.4mm",4.4,False),("毛坯头径4.4mm",4.4,False),
                                ("加工后头径4.3至4.8mm",4.8,False)):
            with self.subTest(text=text):
                self.item["specs"]=[dict(basis="design",value=text)]
                self.assertEqual(not guard.review(self.work,self.check(head_diameter_mm=nominal)),ok)

    def test_first_build_checks_both_endpoints_before_any_repair_history(self):
        for text,nominal,status,fragment in (("加工后头径4.3至4.4mm",4.4,"pass","两端数字检查通过"),
                                            ("加工后头径4.3至4.5mm",4.4,"fail","须改用上限"),
                                            ("定径后头径2.2至4.4mm",4.4,"fail","下限 2.2 mm 不能覆盖"),
                                            ("加工后头径4.3至4.8mm",4.8,"pending","两端待核")):
            with self.subTest(text=text):
                self.item["specs"]=[dict(basis="design",value=text)]
                r=self.check(head_diameter_mm=nominal)
                group=r["systems"]["fasteners"]["groups"][0]
                finish=group["head_processing"]
                self.assertEqual((finish["status"],group["status"],r["checks"][-1]["status"]),(status,)*3)
                guide="\n".join(m6_fasteners.guide(r["systems"]["fasteners"]))
                self.assertIn(fragment,guide)
                self.assertIn("毛坯尺寸不能代替成品尺寸",guide)
                self.assertEqual(bool(group["errors"]),status=="fail")
                if status=="pass":
                    self.assertEqual(finish["holes"][0]["radial_cover_mm"],1.05)
                initial=dict(project="shared",revision=7,source_items=[self.item])
                self.assertEqual(bool(guard.review(initial,r)),status!="pass")

    def test_labelled_detail_is_a_warning_never_a_design_requirement(self):
        self.item.update(detail="头部直径4.8mm，高1mm。")
        g=self.check(head_diameter_mm=4.4)["systems"]["fasteners"]["groups"][0]
        self.assertTrue(g["bom"]["head_conflicts"])
        self.assertFalse(g["bom"]["nominals"])
        self.item.update(detail="毛坯头部直径4.8mm。")
        g=self.check(head_diameter_mm=4.4)["systems"]["fasteners"]["groups"][0]
        self.assertNotIn("head_conflicts",g["bom"])

    def test_conflicting_finish_callouts_are_not_resolved_by_a_nominal(self):
        self.item["specs"]=[dict(basis="design",value=v) for v in
                            ("头径4.4mm","加工后头径4.3至4.4mm","加工后头径4.2至4.5mm")]
        r=self.check(head_diameter_mm=4.4)
        g=r["systems"]["fasteners"]["groups"][0]
        self.assertEqual(g["status"],"pending")
        self.assertIn("唯一",g["bom"]["head_conflicts"][0])
        self.assertTrue(guard.review(self.work,r))

    def test_prior_and_legacy_report_are_version_bound(self):
        for project,rev,expected in (("shared",7,True),("another",7,False),("shared",8,False)):
            work=dict(project=project,revision=rev,source_items=[self.item])
            guard.inherit(work,self.work)
            self.assertEqual(bool(work.get("seat_guard")),expected)
        legacy=deepcopy(self.first)
        legacy.pop("seat_guard")
        legacy.update(revision=7,base=6)
        work=dict(project="shared",revision=7,source_items=[self.item])
        self.assertTrue(guard.review(work,self.check(washer_mm=.01),active=legacy))
        self.assertEqual(work["seat_guard"],self.work["seat_guard"])

    def test_missing_peer_and_duplicate_center_do_not_substitute_for_another_hole(self):
        initial=deepcopy(self.first)
        rows=initial["systems"]["fasteners"]["groups"]
        peer=deepcopy(rows[0])
        peer.update(head="other",mate=1,a="other",other="receiver")
        rows.append(peer)
        guard.remember(self.work,initial)
        self.item["specs"]=[dict(basis="design",value="头径4.4mm")]
        revised=self.check(head_diameter_mm=4.4)
        t,=guard.review(self.work,revised)
        self.assertIn("other",t["parts"])
        groups=revised["systems"]["fasteners"]["groups"]
        groups.append(deepcopy(groups[0]))
        self.assertEqual(len(guard.review(self.work,revised)),2)

    def test_no_metric_from_partial_or_unknown_evidence(self):
        multi=deepcopy(self.first)
        g=multi["systems"]["fasteners"]["groups"][0]
        g["count"]=2
        g["holes"].append(dict(center=[3,0,0],head_seat=dict(method="unverified",reason="washer")))
        other=dict(project="shared",revision=7,source_items=[self.item])
        t,=guard.review(other,multi)
        self.assertNotIn("metric",t)


if __name__=="__main__":
    unittest.main()
