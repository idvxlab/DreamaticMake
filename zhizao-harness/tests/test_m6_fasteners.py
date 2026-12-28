"""Synthetic assembly fixtures, independent of all user project files."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cadquery as cq

from zhizao import kinematics, m1_geometry, m2_mates, m6_fasteners


def fixture(stage, *, tapped=False, blocked=False, blind=True, reverse=False,closed_exit=False):
    # Outer plate: 4 mm; opposite plate: 2 mm. Put the tapped version
    # behind a shallow recessed seat. Use the actual exported solids below.
    def block(z,h):
        return cq.Solid.makeBox(16,12,h,(-8,-6,z))

    def bore(r,z,h):
        return cq.Solid.makeCylinder(r,h,(0,0,z))

    front=block(0,4).cut(bore(1.5 if tapped else 1.1,-1,6))
    if tapped:
        front=front.cut(bore(3,3,2))
        rear=block(-8 if blind else -6,8 if blind else 6).cut(bore(1.05,-6,7)).cut(bore(1.4,-1,2))
    else:
        rear=block(-3 if closed_exit else -2,3 if closed_exit else 2).cut(bore(1.1,-2,5))
    assembly=cq.Assembly()
    assembly.add(front,name="plate")
    assembly.add(rear,name="receiver")
    if blocked:
        assembly.add(block(-14.25,3),name="bracket")
    assembly.export(str(stage/"assembly.step"))
    measured,world=m1_geometry._inspect(stage/"assembly.step",cq)
    mate=dict(kind="hole_pattern",a="receiver",b="plate",axis="z",count=1,
              diameter_a=2.8 if tapped else 2.2,diameter_b=3 if tapped else 2.2,value=0)
    tools=[dict(part="plate",against=["receiver"]+(["bracket"] if blocked else []),at=[0,0,4],
                axis=[0,0,1],radius=2.6,length=40)]
    if not tapped and not blocked:
        tools.append(dict(part="receiver",against=["plate"],at=[0,0,-2],axis=[0,0,-1],radius=3,length=30))
    if reverse:
        tools.reverse()
    motion=dict(joints=[],tools=tools,insertions=[],samples=5,period_s=2,assumptions="")
    row=dict(mate=0,kind="self_tap" if tapped else "bolt_nut",head="plate",line=1,name="连接件",
             diameter_mm=2.6 if tapped else 2,length_mm=8,head_diameter_mm=5,head_height_mm=1,
             head_tool="十字 1 号",note="摆正两件后装入，先定位再锁紧")
    if tapped:
        row["min_engagement_mm"]=3
    else:
        row.update(nut_tool="4 mm 套筒",nut_thickness_mm=1.6)
    design={"parts":[{"id":p,"code":""} for p in world],"mates":[mate],"systems":{"fasteners":[row]},"motion":motion}
    return {"design":design,"measurements":measured,"checks":m2_mates.verify(design,measured),
            "motion":kinematics.review(stage,motion,world,cq)}


class Fasteners(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage=Path(tmp.name)
        self.work={"source_items":[{"name":"连接件","quantity":"1套"}]}

    def evaluate(self,report):
        self.checks=[]
        before=deepcopy(report)
        result=m6_fasteners.evaluate(self.stage,report,self.work,self.checks)
        json.dumps(result,allow_nan=False)
        self.assertEqual(report,before)
        self.assertEqual(len(result["groups"]),len(report["design"]["mates"]))
        self.text="\n".join(m6_fasteners.guide(result))
        if self.checks:
            self.assertEqual(result["status"],self.checks[0]["status"])
        return result["groups"][0]

    def test_two_tools_both_verified_on_actual_step(self):
        report=fixture(self.stage,reverse=True)
        g=self.evaluate(report)
        self.assertEqual(g["status"],"pass",self.text)
        h=g["holes"][0]
        self.assertEqual((h["clamp_mm"],h["remaining_mm"],h["projection_mm"]),(6,2,.4))
        self.assertEqual(h["tools"]["plate"]["path"],"tool1")
        self.assertIn("4 mm 套筒",self.text)
        self.assertIn("从 plate 穿向 receiver",self.text)
        self.assertIn("−Z 侧",self.text)

    def test_one_tool_never_covers_nut_and_axis_uses_actual_material(self):
        report=fixture(self.stage,blocked=True)
        g=self.evaluate(report)
        self.assertEqual(g["status"],"pending")
        probe=g["holes"][0]["opposite_probe"]
        self.assertEqual((probe["method"],probe["part"],probe["distance_mm"]),("step_axis","bracket",9.25))
        self.assertIn("单侧",self.text)
        self.assertIn("9.25",self.text)
        # The same obstacle, installed *after* the tool, must not be
        # reported as blocking that operation.
        report["design"]["motion"]["tools"][0]["against"]=["receiver"]
        report["motion"]["sequence"]["paths"][0]["against"]=["receiver"]
        report["motion"]["sequence"]["steps"][-1]["installed"].remove("bracket")
        h=self.evaluate(report)["holes"][0]
        self.assertNotIn("part",h["opposite_probe"])

    def test_old_revision_does_not_guess_from_bom_or_holes(self):
        report=fixture(self.stage,blocked=True)
        report["design"].pop("systems")
        g=self.evaluate(report)
        self.assertEqual(g["status"],"pending")
        self.assertIsNone(g["head"])
        self.assertIsNone(g["line"])
        self.assertNotIn("remaining_mm",g["holes"][0])
        self.assertIn("9.25",self.text)
        report["design"]["systems"]={"fasteners":[{"mate":0,"kind":"other","note":"面板穿孔，配套锁圈固定"}]}
        self.assertEqual(self.evaluate(report)["status"],"none")
        self.assertEqual(self.checks,[])
        self.assertIn("面板穿孔",self.text)

    def test_declared_bolt_too_short_or_too_wide_is_a_conflict(self):
        report=fixture(self.stage)
        row=report["design"]["systems"]["fasteners"][0]
        for change in ({"length_mm":6},{"washer_mm":.5},{"diameter_mm":2.3},{"nut_thickness_mm":2.1}):
            with self.subTest(change=change):
                copy=deepcopy(report)
                copy["design"]["systems"]["fasteners"][0].update(change)
                self.assertEqual(self.evaluate(copy)["status"],"fail")
        row.pop("nut_thickness_mm")
        self.assertEqual(self.evaluate(report)["status"],"pending")

    def test_pilot_entry_and_counterbore_are_not_engagement(self):
        report=fixture(self.stage,tapped=True)
        g=self.evaluate(report)
        self.assertEqual(g["status"],"pass",self.text)
        h=g["holes"][0]
        self.assertEqual((h["recess_mm"],h["clamp_mm"],h["lead_mm"],h["engagement_mm"]),(1,3,1,4))
        row=report["design"]["systems"]["fasteners"][0]
        row["min_engagement_mm"]=4.1
        self.assertEqual(self.evaluate(report)["status"],"fail")
        row.pop("head_diameter_mm")
        g=self.evaluate(report)
        self.assertEqual(g["status"],"pending")
        self.assertNotIn("clamp_mm",g["holes"][0])

    def test_overrun_blind_fails_but_through_is_not_called_bottoming(self):
        for blind in (True,False):
            with self.subTest(blind=blind):
                report=fixture(self.stage,tapped=True,blind=blind)
                report["design"]["systems"]["fasteners"][0]["length_mm"]=10
                g=self.evaluate(report)
                self.assertEqual(g["status"],"fail" if blind else "pending",self.text)
                self.assertEqual(g["holes"][0]["depth_margin_mm"],-1)
                self.assertEqual("抵底冲突" in self.text,blind)

    def test_bom_shared_line_uses_quantity_not_pack_count(self):
        report=fixture(self.stage)
        design=report["design"]
        design["mates"].append(deepcopy(design["mates"][0]))
        design["systems"]["fasteners"].append(dict(design["systems"]["fasteners"][0],mate=1))
        self.work["source_items"][0]["pack_count"]=100
        g=self.evaluate(report)
        self.assertEqual(g["status"],"fail")
        self.assertEqual(g["bom"]["needed"],2)
        self.work["source_items"][0]["quantity"]="2包"
        self.assertEqual(self.evaluate(report)["status"],"pending")
        self.work["source_items"][0].update(name="另一规格",quantity="2套")
        self.assertFalse(self.evaluate(report)["bom"]["bound"])

    def test_bom_numeric_conflict_distinguishes_a_constraint_from_an_assumption(self):
        report=fixture(self.stage)
        item=self.work["source_items"][0]
        item.update(title="长度6mm",query="M2×6mm",detail="螺杆长度 6mm")
        for basis,status in (("user","fail"),("design","fail"),("assumption","pending")):
            with self.subTest(basis=basis):
                item["specs"]=[{"basis":basis,"value":"公称直径2mm、螺杆长度：6 毫米"}]
                g=self.evaluate(report)
                self.assertEqual(g["status"],status)
                self.assertEqual(g["bom"]["nominals"][1]["mm"],6)
                self.assertIn("与声明的 8 mm 不一致",self.text)
        item["specs"]=[{"basis":"assumption","value":"长度8mm"},
                       {"basis":"design","value":"长度不超过10mm"}]
        g=self.evaluate(report)
        self.assertEqual(g["status"],"pass")
        self.assertEqual(len(g["bom"]["nominals"]),1)
        self.assertIn("设计假设 · 长度 8 mm",self.text)
        self.assertNotIn("长度6mm",self.text)
        self.assertIn("都不能证明实物尺寸",self.text)

    def test_blind_exit_of_bolt_not_accepted_by_two_external_tools(self):
        report=fixture(self.stage,closed_exit=True)
        self.assertTrue(all(c["status"]=="pass" for c in report["motion"]["checks"]
                            if c["id"].startswith("motion/tool")))
        self.assertEqual(self.evaluate(report)["status"],"fail",self.text)
        self.assertIn("外侧孔口被自身 STEP 实体封闭",self.text)

    def test_external_links_cannot_be_inserted_into_offline_guide(self):
        report=fixture(self.stage)
        report["design"]["systems"]["fasteners"][0]["note"]="[参考](https://example.invalid/x) ![图](file:x) <script>"
        self.evaluate(report)
        self.assertNotIn("example.invalid",self.text)
        self.assertNotIn("![图]",self.text)
        self.assertNotIn("<script>",self.text)

    def test_stale_motion_failed_approach_and_wrong_axis_are_not_evidence(self):
        report=fixture(self.stage)
        for mode in ("digest","checks","off_axis","missing_part","stale_spec"):
            with self.subTest(mode=mode):
                r=deepcopy(report)
                motion=r["motion"]
                if mode=="digest":
                    motion["source_sha256"]="wrong"
                elif mode=="checks":
                    next(c for c in motion["checks"] if c["id"]=="motion/tool1")["status"]="fail"
                elif mode=="off_axis":
                    motion["spec"]["tools"][1]["at"][0]=.5
                elif mode=="missing_part":
                    motion["sequence"]["steps"][-1]["installed"].remove("plate")
                else:
                    motion["spec"]=dict(motion["spec"],samples=9)
                self.assertEqual(self.evaluate(r)["status"],"pending")

    def test_explicit_thread_start_and_invalid_declarations(self):
        report=fixture(self.stage,tapped=True)
        row=report["design"]["systems"]["fasteners"][0]
        row["kind"]="threaded"
        self.assertEqual(self.evaluate(report)["status"],"pending")
        row["thread_start_mm"]=1.5
        self.assertEqual(self.evaluate(report)["holes"][0]["engagement_mm"],3.5)
        for change in ({"mate":True},{"head":"bogus"},{"length_mm":float("nan")},{"kind":"auto"},
                       {"line":0},{"count":100},{"note":"b\nx"}):
            r=deepcopy(report)
            r["design"]["systems"]["fasteners"][0].update(change)
            with self.assertRaises(ValueError):
                self.evaluate(r)


if __name__=="__main__":
    unittest.main()
