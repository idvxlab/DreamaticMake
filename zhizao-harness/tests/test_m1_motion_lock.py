"""Offline preservation of a user-requested movement through repair and reissue."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import m1, m1_integration, m1_motion_lock as lock, kinematics
from zhizao.m1_store import Store
from test_engineering_flow import part


def motion():
    return dict(period_s=3,samples=13,joints=[dict(parts=["arm"],kind="rotate",law="sine",cycles=3,
                phase=0,axis=[0,1,0],origin=[0,0,0],range=[0,64])])


class MotionInstruction(unittest.TestCase):
    def test_shared_predicate_covers_motion_in_a_list_of_design_properties(self):
        for text in ("保持原设计、采购清单、外形、运动和接线不变，未知质量继续标注待称量。",
                     "请保留外形、运动及接线", "不要改动运动、结构与供电", "外观和运动保持不变",
                     "接线、运动以及布局都保持原样", "只改内部走线，动作与外观不变"):
            self.assertEqual(lock.request([text],3),3,text)
        self.assertEqual(lock.request(["保持 r001 的外形、运动和接线不变"],3),1)
        self.assertEqual(lock.request(["外形和 r002 运动不变"],3),2)
        self.assertEqual(lock.request(["运动和 r002 接线不变"],3),3)
        for text in ("不必保留运动和接线", "不用保持原设计、运动与接线不变",
                     "外形、运动和程序可以修改", "运动和接线无需保持不变", "调整运动和外形"):
            self.assertIs(lock.request([text],3),False,text)
        self.assertIs(lock.request(["保持运动和接线不变，随后允许调整摆幅"],3),False)
        self.assertEqual(lock.request(["调整摆幅，后面还是保持运动和接线不变"],3),3)

    def test_lists_do_not_turn_questions_or_unrelated_words_into_motion_instructions(self):
        for text in ("保持运动和接线不变吗", "能否保持外形、运动和接线不变？", "尽量保留运动与外形",
                     "如果运动、结构、布局不变", "保持运动服和外形不变", "运动和接线",
                     "保留原设计、采购清单、外形和接线不变", "保持运动和健康", "运动风格和接线不变",
                     "保留运动空间和走线", "体育运动和外形不变", "不要调整运动和外形",
                     "要不要保持运动和接线不变", "不必改变运动和接线", "不需要调整运动与供电"):
            self.assertIsNone(lock.request([text],3),text)

    def test_bind_named_single_movement_to_existing_project_only(self):
        active=dict(project="sample",revision=2,design=dict(title="行走的纸偶",motion=motion(),
                    parts=[dict(id="arm",name="摆臂")] ),requirements=[dict(revision=1,text="做一个纸偶，自动迈步。")])
        def run(text):
            return lock._baseline(dict(requests=[text],revision=2,project="sample"),active)
        for text in ("保留原来的外观、迈步动作和供电","保持行走动作","不要改变摆臂的动作"):
            self.assertEqual(run(text),2,text)
        self.assertEqual(run("保留 r001 的迈步动作"),1)
        for text in ("保留挥手动作","如果保留行走动作呢","保留迈步动作风格","保留迈步动作的部分"):
            self.assertIsNone(run(text),text)
        self.assertIs(run("不必保留行走动作"),False)
        self.assertIs(run("调整迈步动作"),False)
        active["design"]["motion"]["joints"]*=2
        self.assertIsNone(run("保留迈步动作"))
        self.assertEqual(run("保留动作"),2)
        active["motion_preservation"]=dict(project="sample",revision=1)
        active["design"]["title"]="新名字"
        self.assertEqual(run("只调整支座"),1)
        self.assertIs(run("调整摆幅"),False)
        active["motion_preservation"]["project"]="other"
        self.assertIsNone(run("只调整支座"))

    def test_old_requirement_survives_rechecks_and_calibration_until_released(self):
        texts = ["制作一个能动的摆件","保留造型和动作","保持外观和原有动作，优化内部机构",
                 "离线复核 r003 原设计并更新试制资料，保留原有清单。",
                 "依据 r004 空载实测，仅修订 motor 的 GPIO15，关节 0° 对应 1220 μs，64° 对应 1850 μs。"]
        active = dict(requirements=[dict(revision=i+1,text=t) for i,t in enumerate(texts)])
        work = dict(revision=5,requests=["离线复核 r005 原设计并更新试制资料，保留原有清单。"])
        self.assertEqual(lock._baseline(work,active),2)
        work["requests"]=["只改内部走线"]
        self.assertEqual(lock._baseline(work,active),2)
        work["requests"]=["保持 r001 原有动作，调整底座"]
        self.assertEqual(lock._baseline(work,active),1)
        for release in ("不用保留原有动作","动作可以改变","调整摆幅","改为挥两次","把行程改为30度"):
            self.assertFalse(lock._baseline(dict(work,requests=["保留动作",release]),active),release)
        active["requirements"].append(dict(revision=5,text="重新设计动作"))
        self.assertFalse(lock._baseline(dict(work,requests=["只改内部"]),active))
        with self.assertRaises(ValueError):
            lock.request(["保留 r010 动作"],5)

    def test_do_not_infer_lock_or_release_from_a_question_or_description(self):
        for text in ("保留外观","保留功能和造型","如果保留动作呢","能否保留动作？","尽量沿用原有动作",
                     "只调整走线，不要缩短行程","还是挥三次","保留动作风格"):
            self.assertIsNone(lock.request([text],3),text)
        for text in ("不要改动作","动作保持原样","保留动作和外观","不修改原有动作"):
            self.assertEqual(lock.request([text],3),3,text)

    def test_equivalent_axis_and_phase_are_not_a_shrink(self):
        old = motion()
        new = deepcopy(old)
        new["joints"][0].update(origin=[0,20,0],axis=[0,-1,0],range=[0,-64])
        self.assertEqual(lock._compare(old,new),([],[]))
        new["joints"][0].update(range=[-64,0],phase=.5)
        self.assertEqual(lock._compare(old,new),([],[]))
        new["joints"][0].update(origin=[0,20,5])
        issues,pending=lock._compare(old,new)
        self.assertFalse(issues)
        self.assertTrue(pending)

    def test_removal_timing_or_direction_conflict(self):
        old = motion()
        for change in (dict(range=[0,.1]),dict(range=[0,-64]),dict(parts=["other"]),
                       dict(cycles=1),dict(phase=.1),dict(law="linear")):
            new=deepcopy(old)
            new["joints"][0].update(change)
            self.assertTrue(lock._compare(old,new)[0],change)
        self.assertTrue(lock._compare(old,dict(old,period_s=6))[0])
        old["joints"][0].update(kind="slide")
        new=deepcopy(old)
        new["joints"][0]["range"]=[0,1]
        self.assertIn("mm",lock._compare(old,new)[0][0])


class Proof(unittest.TestCase):
    def setUp(self):
        self.stage=Path(self.enterContext(TemporaryDirectory()))
        (self.stage/"assembly.step").write_bytes(b"assembly")
        baseline=motion()
        self.work=dict(revision=2,attempt=1,project="unit",layout=dict(slots=[],strategy="parallel"),
            motion_preservation=dict(baseline,revision=1,project="unit",release="verified"))

    def inspect(self,angle=64,*,missing=False,stale=False):
        spec=motion()
        spec["joints"][0]["range"][1]=angle
        frames=[dict(fraction=i/12,values=[kinematics.value(spec["joints"][0],i/12)]) for i in range(13)]
        design=dict(motion=spec,parts=[dict(id="arm")])
        self.work["draft"]=design
        report=dict(project="unit",base=2,revision=3,design=design,checks=[],
                    motion=dict(spec=spec,timeline=[] if missing else frames,
                                source_sha256="old" if stale else sha256(b"assembly").hexdigest()))
        lock.review(self.work,report,self.stage)
        m1_integration.observe(self.work,dict(checks=report["checks"],integration=dict(project="unit",revision=3,gaps=[])))
        return report["motion_preservation"]

    def test_unknown_or_incomplete_cannot_close_a_real_failure(self):
        self.assertEqual(self.inspect(.1)["status"],"fail")
        self.assertEqual(self.inspect(missing=True)["status"],"pending")
        self.assertEqual(self.inspect(stale=True)["status"],"pending")
        self.assertEqual(self.work["lessons"][0]["result"],"failed")
        self.assertEqual(self.inspect()["status"],"pass")
        self.assertEqual(self.work["lessons"][0]["result"],"resolved")
        self.assertIn("运动",self.work["lessons"][0]["changes"])

    def test_unverifiable_baseline_is_pending(self):
        store=Store(self.stage/"unit")
        self.work["requests"]=["保留动作"]
        with patch.object(store,"verify",return_value={"ok":False}):
            lock.inherit(self.work,{},store,dict(revision=2))
        self.assertEqual(self.inspect()["status"],"pending")

    def test_host_rejects_shrunken_trajectory_then_publishes_corrected_build(self):
        project=self.stage/"unit"
        first=dict(action="build",message="检查装配",title="小摆臂",motion=motion(),parts=[
            part("arm",[10,0,0]),part("base",[0,20,0])])
        publish=dict(action="publish",message="提交")
        def execute(text,*steps):
            self.seen=[]
            it=iter(steps)
            def planner(ctx):
                self.seen.append(deepcopy(ctx))
                return next(it),{}
            return m1.execute(project,"ask",text,planner=planner)
        original=execute("制作小摆臂",first,publish)
        self.assertEqual(original["status"],"published",original["message"])
        reduced=deepcopy(first)
        reduced["motion"]["joints"][0]["range"]=[0,.1]
        result=execute("保持原有动作，修改内部设计",reduced,first,publish)
        self.assertEqual(result["status"],"published",result["message"])
        self.assertEqual(self.seen[0]["motion_preservation"]["revision"],1)
        checks={c["id"]:c for c in self.seen[1]["observations"][-1]["checks"]}
        self.assertEqual(checks["motion/travel"]["status"],"pass")
        self.assertEqual(checks["motion/preserve"]["status"],"fail")
        store=Store(project)
        active=m1.current(store,store.read())
        self.assertEqual(active["motion_preservation"]["release"],original["history"][0]["sha256"])
        self.assertEqual(active["motion_preservation"]["status"],"pass")
        result=execute("取消保留原有动作，把行程改为0.1度",reduced,publish)
        self.assertEqual(result["status"],"published",result["message"])
        self.assertNotIn("motion_preservation",self.seen[0])
        self.assertNotIn("motion_preservation",m1.current(store,store.read()))
