"""Head-side support on named solids reloaded from disposable STEP files."""
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import unittest

import cadquery as cq

from test_m6_fasteners import fixture
from zhizao import kinematics, m1_geometry, m1_integration, m2_mates, m6_fasteners


class HeadSeat(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage=Path(tmp.name)

    def evaluate(self,report):
        checks=[]
        work={"source_items":[{"name":"连接件","quantity":"1套"}]}
        self.result=m6_fasteners.evaluate(self.stage,report,work,checks)
        self.guide="\n".join(m6_fasteners.guide(self.result))
        self.blocker=m6_fasteners.seat_blocker(self.result)
        self.assertEqual(checks[0]["status"],self.result["status"])
        return self.result["groups"][0]["holes"][0]

    def cut_plate(self,cut):
        report=fixture(self.stage)
        path=self.stage/"assembly.step"
        _,world=m1_geometry._inspect(path,cq)
        assembly=cq.Assembly()
        assembly.add(world["plate"].cut(cut),name="plate")
        assembly.add(world["receiver"],name="receiver")
        assembly.export(str(path))
        measured,world=m1_geometry._inspect(path,cq)
        report.update(measurements=measured,checks=m2_mates.verify(report["design"],measured),
                      motion=kinematics.review(self.stage,report["design"]["motion"],world,cq))
        return report

    def test_local_notch_overhang_is_not_a_thread_or_tool_failure(self):
        # The global plate box still extends 8 mm from the hole in X.
        report=self.cut_plate(cq.Solid.makeBox(8,6,6,(2.3,-3,-1)))
        h=self.evaluate(report)
        s=h["head_seat"]
        self.assertEqual((s["reason"],h["status"],h["errors"]),("overhang","pending",[]))
        self.assertEqual((s["edge_distance_mm"],s["edge_land_mm"],s["edge_margin_mm"]),(2.3,1.2,-.2))
        self.assertEqual((h["clamp_mm"],h["projection_mm"]),(6,.4))
        self.assertTrue(all(h["tools"].values()))
        ring=math.pi*(2.5**2-1.1**2)
        cap=2.5**2*math.acos(2.3/2.5)-2.3*math.sqrt(2.5**2-2.3**2)
        self.assertAlmostEqual(s["contact_area_mm2"],ring-cap,places=5)
        self.assertIn("不可直接试制",self.blocker)
        self.assertIn("超出承面外边 0.2 mm",self.guide)
        report["systems"]={"fasteners":self.result}
        group=self.result["groups"][0]
        self.result["groups"].append({**group,"a":"cover","mate":4,"holes":[],"count":3})
        tasks=m1_integration.design_tasks(report)
        task,=[t for t in tasks if t["id"].startswith("head_seat/")]
        self.assertIn("cover",task["parts"])
        self.assertIn("3 孔",task["action"])
        self.assertIn("0.2 mm",task["summary"])

    def test_previous_trial_advice_is_no_proof_and_a_smaller_head_requires_bill_review(self):
        fixture_row=dict(kind="self_tap",line=1,name="连接件",head_diameter_mm=4,head_height_mm=1.6)
        item=dict(name="连接件",quantity="1套",detail="开盖先装。小盘头，按头径4.4mm、高1.6mm试配，头下计长。")
        def bill():
            return m6_fasteners._bom({0:fixture_row},[dict(count=1)],dict(source_items=[item]))[0]
        bom=bill()
        self.assertIn("4.4 mm",bom["head_conflicts"][0])
        self.assertFalse(bom["nominals"])
        group=dict(mate=0,bom=bom,a="cover",b="body",count=1,head_tool="起子",note="先装",**fixture_row)
        task,=m1_integration.design_tasks(dict(systems=dict(fasteners=dict(groups=[group]))))
        self.assertEqual(task["id"],"head_bill/0")
        for text in ("旧版按头径4.4mm试配。","厂家按头径4.4mm试配。","请勿按头径4.4mm试配。","产品名 4.4mm","按头径4mm试配。"):
            item["detail"]=text
            self.assertNotIn("head_conflicts",bill())
        item["specs"]=[dict(basis="user",value="头部直径4.4mm")]
        self.assertTrue(bill()["errors"])

    def test_undersize_head_is_not_a_solution(self):
        report=fixture(self.stage)
        report["design"]["systems"]["fasteners"][0]["head_diameter_mm"]=2
        h=self.evaluate(report)
        self.assertEqual(h["head_seat"]["reason"],"undersize")
        report["systems"]={"fasteners":self.result}
        task,=[t for t in m1_integration.design_tasks(report) if t["id"].startswith("head_seat/")]
        self.assertIn("不能覆盖",task["summary"])

    def test_neighbor_is_not_the_outside_edge(self):
        report=self.cut_plate(cq.Solid.makeCylinder(.6,6,(2.7,0,-1)))
        s=self.evaluate(report)["head_seat"]
        self.assertEqual((s["reason"],s["edge_distance_mm"],s["neighbor_margin_mm"]),("neighbor",6,-.4))
        self.assertIn("相邻开口",self.guide)
        self.assertIn("不可直接试制",self.blocker)

    def test_counterbore_uses_recessed_land_not_outer_plate(self):
        h=self.evaluate(fixture(self.stage,tapped=True))
        s=h["head_seat"]
        self.assertEqual(h["status"],"pass",self.guide)
        self.assertEqual((s["center_mm"],s["edge_distance_mm"],s["edge_margin_mm"]),([0,0,3],3,.5))
        self.assertAlmostEqual(s["contact_area_mm2"],math.pi*(2.5**2-1.5**2),places=5)
        self.assertIsNone(self.blocker)
        self.assertFalse([t for t in m1_integration.design_tasks({"systems":{"fasteners":self.result}})
                          if t["id"].startswith("head_seat/")])

    def test_conical_mouth_does_not_inherit_the_nearby_top_plane(self):
        report=self.cut_plate(cq.Solid.makeCone(1.1,1.9,1,(0,0,3)))
        h=self.evaluate(report)
        self.assertEqual((h["status"],h["head_seat"]["reason"]),("pending","unresolved"))
        self.assertNotIn("contact_area_mm2",h["head_seat"])
        self.assertIsNone(self.blocker)

    def test_unknown_washer_or_unbound_evidence_cannot_establish_support(self):
        for case in ("washer","digest","mate"):
            with self.subTest(case=case):
                report=fixture(self.stage)
                if case=="washer":
                    report["design"]["systems"]["fasteners"][0]["washer_mm"]=.1
                elif case=="digest":
                    report["motion"]["source_sha256"]="stale"
                else:
                    report["checks"]=[]
                h=self.evaluate(report)
                self.assertEqual(h["status"],"pending")
                self.assertEqual(h["head_seat"]["method"],"unverified")
                self.assertNotIn("contact_area_mm2",h["head_seat"])
                self.assertIsNone(self.blocker)


if __name__=="__main__":
    unittest.main()
