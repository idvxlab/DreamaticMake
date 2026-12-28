"""Real STEP trials, retained straight clearances, and the release boundary."""
from copy import deepcopy
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cadquery as cq

from zhizao import m1, m1_passage as retained, m2_candidate_fit as fit, m2_interfaces
from zhizao.m1_store import Store


def part(pid,xyz):
    return dict(id=pid,name=pid,offset=xyz,color="#408487",code="result=cq.Workplane().box(4,4,4)")


REQUEST="按刚才的参考件，改到 2×1.5 毫米的插头可以直插，离线修改。"


class Passage(unittest.TestCase):
    def test_reference_and_explicit_section_are_both_required(self):
        for text in (REQUEST,"沿用上次的 2mm x 1.5mm 包胶，保留直插通道"):
            self.assertEqual(retained.requested(text),[2,1.5])
        for text in ("按刚才的 2×1.5 毫米螺丝重新布置插头通道","按 2×1.5mm 的插头修改为直插",
                     "按上次的 2×1.5 毫米的插头能直插吗？","不要按刚才的 2×1.5mm 的插头改成直插",
                     "按刚才的 2×1.5×4 mm 包胶通道改","按刚才的 2×1.5 和 3×4 毫米插头设计直插通道"):
            self.assertIsNone(retained.requested(text),text)
        item=dict(section_mm=[2,1.5])
        for text in ("请取消原来的 2×1.5 毫米插头通道约束", "不再保留 2×1.5mm 插头通道要求"):
            self.assertIs(retained._released(text,[item]),item)
            self.assertIsNone(retained._released(text,[item,item]))
        for text in ("不取消 2×1.5 的插头通道约束","取消 2×1.5 的插头通道约束？",
                     "取消 2×3 的插头通道约束","换个外观"):
            self.assertIsNone(retained._released(text,[item]))

    def test_coplanar_segments_and_nonmatching_poses(self):
        trial=dict(part="socket",project="unit",revision=3,contacts=["socket"],candidate_mm=dict(
            min=[-2]*3,max=[2]*3),assembly_sha256="1"*64,candidate="a"*64,candidate_sha256="2"*64,
            reference_only=True,offset=[0]*3,rotation=[0]*3,probe=[2,-1,-.75,14,1,.75],
            receipt="f"*32,result_sha256="0"*64)
        active=dict(design=dict(parts=[part("socket",[0]*3)]))
        short=dict(trial,probe=[2,-1,-.75,3,1,.75])
        detached=dict(trial,contacts=[],probe=[3,-1,-.75,14,1,.75])
        dims=[2,1.5]
        kept=retained.adopt(active,[short,trial,detached],dims)
        self.assertEqual(kept["probe"],trial["probe"])
        self.assertIsNone(retained.adopt(active,[detached],dims))
        self.assertIsNone(retained.adopt(active,[trial,dict(trial,offset=[0,0,1])],dims))
        self.assertIsNone(retained.adopt(active,[trial],[1,1]))
        changed=deepcopy(kept)
        changed["section_mm"][1]=1.2
        with self.assertRaisesRegex(ValueError,"通道"):
            retained.configure({},dict(passages=[changed]),{})

    def test_oblique_sweep_extends_and_retains_local_cross_section(self):
        from types import SimpleNamespace
        world=SimpleNamespace(pieces={"wall":(None,{"min":[-8]*3,"max":[20]*3})})
        change=cq.Location(6,3,2,0,0,45)
        box,frame=fit._sweep(cq,world,change,[2,-1,-.75,3,1,.75],
            dict(axis=1,width=1,section_mm=[2,1.5]))
        self.assertGreater(frame["travel_mm"],19)
        self.assertAlmostEqual(box.Volume(),3*frame["travel_mm"],places=6)
        self.assertAlmostEqual(frame["start_mm"][0],6+math.sqrt(2))
        self.assertAlmostEqual(frame["start_mm"][1],3+math.sqrt(2))
        self.assertAlmostEqual(frame["direction"][0],math.sqrt(.5))
        self.assertAlmostEqual(frame["width_axis"][0],-math.sqrt(.5))
        with self.assertRaisesRegex(ValueError,"截面"):
            fit._sweep(cq,world,change,[2,-1,-.75,3,1,.75],dict(axis=1,width=1,section_mm=[2,2]))


class RoundTrip(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ,ZHIZAO_LIBRARY=str(self.root/"isolated")))
        self.store=Store(self.root/"unit")
        self.start=dict(action="build",message="装配",title="试件",
                        parts=[part("socket",[0,0,0]),part("stop",[12,0,0])])
        self.done=dict(action="publish",message="已检查")
        result=self.run_task("制作一对试件",self.start,self.done)
        self.assertEqual(result["status"],"published",result["message"])
        f=self.root/"candidate.step"
        cq.Workplane().box(4,4,4).val().exportStep(str(f))
        item=m2_interfaces.import_file(self.store,f,name="对照件")["asset"]
        self.asset=item["id"]
        args=dict(a="socket",candidate=self.asset,rotation=[0]*3,offset=[0]*3,probe=[2,-1,-.75,18,1,.75])
        trial=dict(action="tools",message="试排",calls=[dict(name="measure",arguments=json.dumps(args))])
        result=self.run_task("只查本地，直插有无干涉？",trial,dict(action="answer",message="有遮挡。"))
        self.assertEqual(result["status"],"answer",result["message"])
        self.assertEqual(self.store.read()["revision"],1)
        self.assertNotIn("passages",m1.current(self.store,self.store.read())["design"])

    def run_task(self,text,*actions,max_builds=None):
        self.seen=[]
        it=iter(actions)
        def planner(ctx):
            self.seen.append(deepcopy(ctx))
            return deepcopy(next(it)),{}
        return m1.execute(self.store.base,"ask",text,planner=planner,max_builds=max_builds)

    def test_limit_preserves_release_and_reports_exact_blocker(self):
        before=self.store.read()
        result=self.run_task(REQUEST,self.start,max_builds=1)
        self.assertEqual(result["status"],"blocked",result["message"])
        self.assertIn("与 stop 相交",result["message"])
        after=self.store.read()
        self.assertEqual(before["history"],after["history"])
        self.assertEqual(after["work"]["observations"][-1]["passage_checks"][0]["blockers"],["stop"])
        self.assertFalse(after["work"].get("ready"))

    def test_repair_replay_and_rotated_carrier_do_not_forget_inspection(self):
        revised=deepcopy(self.start)
        revised["parts"][0].update(rotation=[0,0,90],offset=[1,1,0])
        r=self.run_task(REQUEST,self.start,revised,self.done)
        self.assertEqual(r["status"],"published",r["message"])
        self.assertEqual(r["metrics"]["builds"],2)
        self.assertEqual(len(self.seen[0]["prior_trials"]),1)
        self.assertEqual(len(self.seen[0]["straight_passages"]),1)
        self.assertEqual(self.seen[1]["observations"][-1]["passage_checks"][0]["status"],"fail")
        state=self.store.read()
        report=m1.current(self.store,state)
        row=report["passage_checks"][0]
        self.assertEqual(row["status"],"pass")
        self.assertAlmostEqual(row["start_mm"][0],1.)
        self.assertAlmostEqual(row["start_mm"][1],3.)
        self.assertAlmostEqual(row["direction"][1],1.)
        self.assertAlmostEqual(row["nearest_other_mm"],math.sqrt(65))
        self.assertTrue(row["target_contact"])
        self.assertIn("passage/"+row["id"],[c["id"] for c in report["impact"]["checks"] if "验收条件变化" in c["reason"]])
        published=self.store.folder(state)
        self.assertTrue((published/"passage-models"/self.asset[:24]/"model.step").is_file())
        # Separate project, no library, no previous tools, no access to the original private model.
        result=m1.execute(self.root/"replay","rebuild",str(published/"design.json"))
        self.assertEqual(result["status"],"published",result["message"])
        rebuilt=Store(self.root/"replay")
        follow=m1.current(rebuilt,rebuilt.read())
        self.assertEqual(follow["passage_checks"][0]["status"],"pass")
        self.assertEqual(follow["passage_checks"][0]["criterion_sha256"],row["criterion_sha256"])
        self.assertNotIn("socket",follow["interfaces"])
        # No reference in this new instruction. A colliding revision must still be rejected.
        reset=deepcopy(self.start)
        reset["parts"][0]["rotation"]=[0,0,0]
        r=self.run_task("调整位置，重新验证",reset,max_builds=1)
        self.assertEqual(r["status"],"blocked",r["message"])
        self.assertEqual(self.store.read()["revision"],2)
        self.assertEqual(self.store.read()["work"]["observations"][-1]["passage_checks"][0]["status"],"fail")
