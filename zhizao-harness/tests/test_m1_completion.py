"""Completion policy with scripted decisions, actual STEP work and isolated projects."""
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import m1, m1_completion as policy
from zhizao.m1_store import Store


def plan(status="open", key="fit"):
    return {"id":key,"task":"检查安装","status":status,"after":[],"detail":"按本次读回复核"}


def build(x, items=None):
    parts = [dict(id=k,name=k,code="result=cq.Workplane('XY').box(4,4,4)",color="#13579b",offset=[v,0,0])
             for k,v in (("fixed",0),("moving",x))]
    return dict(action="build",title="装配试件",message="装入",parts=parts,rules=[],plan=items or [plan()],
                pending=["实物试装"])


def final(action="publish", items=None):
    return dict(action=action,plan=items if items is not None else [plan("done")],message="审阅装配")


class Completion(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)/"fit"
        self.store=Store(self.base)
        self.contexts=[]

    def run_steps(self,*steps,op="ask",**kwargs):
        choices=iter(steps)
        def planner(ctx):
            self.contexts.append(ctx)
            step=next(choices,None)
            self.assertIsNotNone(step,str(ctx.get("engineering_review")))
            return step,{"model":"script"}
        return m1.execute(self.base,op,"离线设计两个装配件" if op=="ask" else "",planner=planner,**kwargs)

    def test_six_builds_same_conflict_only_last_can_publish(self):
        with patch.object(m1,"MAX_CALLS",2):
            r=self.run_steps(*(build(x) for x in (0,1,2,3,3.5,4)),final(),max_builds=6)
        self.assertEqual(r["status"],"published",r["message"])
        self.assertEqual(r["completion"]["state"],"published")
        self.assertEqual(r["completion"]["pending"],1)
        self.assertEqual([p["remaining_builds"] for p in self.contexts],[6,5,4,3,2,1,0])
        self.assertEqual([p["remaining_tools"] for p in self.contexts],[24]*7)
        self.assertEqual(r["metrics"]["builds"],6)
        self.assertEqual(r["metrics"]["calls"],7)
        self.assertEqual([c["engineering_review"]["issues"][0]["value"] for c in self.contexts[1:-1]],
                         [64,48,32,16,8])
        self.assertTrue(all(c["engineering_review"]["stagnant"]==0 for c in self.contexts[1:]))
        self.assertEqual(self.contexts[-1]["engineering_review"]["state"],"review")
        self.assertNotIn("build",self.contexts[-1]["operations"])
        self.assertIn("publish",self.contexts[-1]["operations"])
        run=json.loads((self.base/r["active"]/"run.json").read_bytes())
        self.assertEqual(run["completion"],r["completion"])
        self.assertTrue(self.store.verify(self.store.read())["ok"])

    def test_spurious_extra_build_cannot_replace_last_checked_candidate(self):
        reply=self.run_steps(build(5),build(1),final(),max_builds=1)
        self.assertEqual(reply["status"],"published")
        self.assertEqual(reply["metrics"]["builds"],1)
        self.assertEqual(reply["parts"][1]["offset"],[5,0,0])

    def test_prevent_scope_reduction_during_repair(self):
        before=build(3)
        before["motion"]={"insertions":[{"part":"moving","against":["fixed"]}]}
        before["systems"]={"prints":[{"part":"fixed"},{"part":"moving"}]}
        for field in ("motion","systems"):
            after=deepcopy(before)
            if field=="motion":
                after["motion"]["insertions"][0]["against"]=[]
            else:
                after["systems"]["prints"].pop()
            with self.assertRaises(ValueError):
                policy.protect_repair(before,after)

    def test_blocked_search_does_not_end_local_repair(self):
        wait=dict(plan("blocked","buy"),detail="资料无法访问")
        fit=dict(plan("blocked"),after=["buy"])
        items=[wait,fit]
        r=self.run_steps(build(2,items),final("clarify",items),build(5,items),final("clarify",items))
        self.assertEqual(r["status"],"blocked")
        self.assertEqual(r["revision"],0)
        self.assertEqual(r["metrics"]["builds"],2)
        self.assertTrue(r["work"]["candidate"])
        self.assertEqual(r["completion"]["unfinished"],["buy","fit"])
        self.assertIn("engineering_review",self.contexts[2]["observations"][-1]["notice"])

    def test_stalled_oscillation_does_not_reset_best(self):
        r=self.run_steps(build(2),build(1),build(2),build(1),max_builds=9)
        self.assertEqual(r["completion"]["state"],"stalled")
        self.assertEqual(self.contexts[-1]["engineering_review"]["state"],"change")
        self.assertEqual(r["metrics"]["builds"],4)
        self.assertEqual(r["revision"],0)
        self.assertEqual(r["status"],"blocked")
        self.assertIn("未取得",r["message"])
        r=self.run_steps(build(4),final(),op="resume")
        self.assertEqual(r["status"],"published",r["message"])
        self.assertEqual(r["completion"]["max_builds"],9)
        self.assertEqual(r["completion"]["attempt"],5)

    def test_kernel_progress_reaches_readback_then_repairs_conflict(self):
        first,second=build(1),build(1)
        for step,index in ((first,0),(second,1)):
            step["parts"][index]["code"]="result=cq.Workplane('XY').circle(2)"
        result=self.run_steps(first,second,build(1),build(1),build(4),final(),max_builds=5)
        self.assertEqual(result["status"],"published",result["message"])
        reviews=[c["engineering_review"] for c in self.contexts[1:]]
        self.assertIn("fixed（fixed）",reviews[0]["error"])
        self.assertIn("moving（moving）",reviews[1]["error"])
        self.assertEqual(reviews[1]["improved"],["cad/generated/fixed"])
        self.assertEqual(reviews[2]["improved"],["cad/step_readback"])
        self.assertEqual(reviews[2]["failed"],1)
        self.assertEqual([r["stagnant"] for r in reviews],[0,0,0,1,0])
        self.assertEqual(result["metrics"]["builds"],5)

    def test_oscillating_kernel_errors_and_reordering_do_not_reset_progress(self):
        work=dict(attempt=0,draft=build(1))
        def reject(key):
            work["attempt"]+=1
            return policy.assess(work,{"error":f"ValueError: {key}（{key}）：CAD 内核未生成有效形体"})
        self.assertEqual(reject("fixed")["stagnant"],0)
        work["draft"]["parts"].reverse()
        self.assertEqual(reject("fixed")["stagnant"],1)
        work["draft"]["parts"].reverse()
        self.assertEqual(reject("moving")["stagnant"],0)
        self.assertEqual(reject("fixed")["stagnant"],1)
        self.assertEqual(reject("moving")["stagnant"],2)
        self.assertEqual(reject("fixed")["state"],"stalled")

    def test_step_readback_credited_once_and_never_for_partial_evidence(self):
        work=dict(attempt=1,draft=build(1))
        error={"error":"ValueError: moving（moving）：CAD 内核未生成有效形体"}
        check=dict(id="mate/0/shaft_fit/fixed/moving",name="轴配合",status="fail")
        checked={"checks":[check],"measurements":{"parts":{"fixed":{},"moving":{}}}}
        policy.assess(work,error)
        work["attempt"]+=1
        self.assertEqual(policy.assess(work,checked)["improved"],["cad/step_readback"])
        for i,obs in enumerate((error,checked,error),1):
            work["attempt"]+=1
            self.assertEqual(policy.assess(work,obs)["stagnant"],i)
        self.assertEqual(work["review"]["state"],"stalled")
        work=dict(attempt=1,draft=build(1))
        policy.assess(work,error)
        work["attempt"]+=1
        del checked["measurements"]["parts"]["moving"]
        self.assertEqual(policy.assess(work,checked)["stagnant"],1)

    def test_full_readback_then_downstream_failure_does_not_hide_real_progress(self):
        # The first and third attempts fail at STEP, the second reaches
        # electronics, the fourth is the first complete set of predicates.
        original=m1.m1_geometry.build
        attempts=[]
        def generate(*args):
            attempts.append(True)
            if len(attempts) in (1,3):
                key="fixed" if len(attempts)==1 else "moving"
                raise ValueError(f"ValueError: {key} STEP 反读后的体积与设计不符")
            return original(*args)
        actual=m1.m6_systems.apply
        def electrical(*args):
            if len(attempts)==2:
                raise ValueError("接线端口不匹配")
            return actual(*args)
        with patch.object(m1.m1_geometry,"build",side_effect=generate),patch.object(m1.m6_systems,"apply",side_effect=electrical):
            result=self.run_steps(build(1),build(1),build(1),build(1),build(4),final(),max_builds=5)
        self.assertEqual(result["status"],"published",result["message"])
        reviews=[c["engineering_review"] for c in self.contexts[1:]]
        self.assertEqual(reviews[1]["improved"],["cad/step_readback"])
        self.assertIn("尚未完成",reviews[1]["reason"])
        self.assertEqual(reviews[2]["stagnant"],1)
        self.assertEqual(reviews[3]["improved"],["cad/completed_checks"])
        self.assertEqual(reviews[3]["failed"],1)
        self.assertEqual(result["metrics"]["builds"],5)

    def test_step_error_text_and_incomplete_or_stale_markers_cannot_reset_stagnation(self):
        work=dict(attempt=1,draft=build(1))
        msg="ValueError: fixed STEP 反读后的体积与设计不符"
        policy.assess(work,dict(error=msg))
        for i,override in enumerate([dict(attempt=1),dict(parts=["fixed"]),dict(design="changed")],1):
            work["attempt"]+=1
            proof=dict(attempt=work["attempt"],parts=["fixed","moving"],design=policy.digest(work["draft"]))
            proof.update(override)
            observation=dict(error=msg.replace("fixed","moving"),step_readback=proof)
            result=policy.assess(work,observation)
            self.assertEqual(result["stagnant"],i)
            self.assertFalse(result["improved"])
        self.assertEqual(result["state"],"stalled")

    def test_strict_limit_resume_and_request_key(self):
        r=self.run_steps(build(1),max_builds=1,request_id="one")
        self.assertEqual(r["completion"]["state"],"limit")
        self.assertEqual(r["status"],"blocked")
        self.assertEqual(r["completion"]["issues"][0]["value"],48)
        same=self.run_steps(max_builds=1,request_id="one")
        self.assertTrue(same["replayed"])
        with self.assertRaisesRegex(ValueError,"请求内容不同"):
            self.run_steps(max_builds=2,request_id="one")
        r=self.run_steps(op="resume")
        self.assertEqual(r["completion"]["attempt"],1)
        self.assertEqual(len(self.contexts),1)
        r=self.run_steps(build(4),final(),op="resume",max_builds=2)
        self.assertEqual(r["revision"],1,r["message"])
        self.assertEqual(r["metrics"]["builds"],2)

    def test_user_decision_and_release_integrity(self):
        ok=self.run_steps(build(5),final())
        self.assertEqual(ok["metrics"]["builds"],1)
        self.assertEqual(ok["revision"],1)
        r=self.run_steps(build(2),final("clarify",[dict(plan("user"),detail="需要确认安装方向")]))
        self.assertEqual(r["status"],"waiting")
        self.assertEqual(r["revision"],1)
        self.assertEqual(r["completion"]["failed"],1)
        self.assertTrue(self.store.verify(self.store.read())["ok"])

    def test_cannot_drop_part_or_hidden_open_task(self):
        lost=build(4)
        lost["parts"].pop()
        r=self.run_steps(build(1),lost,build(5),final(items=[plan("done","other")]),final())
        self.assertEqual(r["revision"],1,r["message"])
        self.assertIn("删除原装配件",self.contexts[2]["engineering_review"]["error"])
        self.assertIn("保留尚未完成",self.contexts[-1]["observations"][-1]["notice"])
        self.assertEqual(len(r["parts"]),2)

    def test_limits_types_and_environment(self):
        for value in (True,False,0,-5,101,3.5,"2"):
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,"max_builds"):
                self.run_steps(max_builds=value)
        with patch.dict(os.environ,ZHIZAO_MAX_BUILDS="4"):
            self.assertEqual(m1.max_builds_setting(None),4)
            self.assertEqual(m1.max_builds_setting(8),8)
        with patch.dict(os.environ,ZHIZAO_MAX_BUILDS="0"):
            with self.assertRaises(ValueError):
                self.run_steps()
        with self.assertRaises(ValueError):
            m1.execute(self.base,"status",max_builds=1)
        self.assertFalse(self.store.read().get("entries"))

    def test_repair_may_split_plugs_without_losing_isolation(self):
        before=build(2)
        before["systems"]=dict(control=dict(controller="pcb",outputs=[dict(part="drive",port="PWM")]),
                               isolation=[dict(part="drive",pins=dict(pos="+",neg="-",PWM="S",typo="bad"))])
        after=deepcopy(before)
        after["systems"]["isolation"]=[dict(part="drive",pins=dict(pos="+",neg="-")),
                                        dict(part="drive",pins=dict(PWM="signal"))]
        policy.protect_repair(before,after)
        after["systems"]["isolation"].pop()
        with self.assertRaisesRegex(ValueError,"drive.PWM"):
            policy.protect_repair(before,after)

    def test_passive_contact_keeps_its_identity_in_control(self):
        before=build(2)
        before["systems"]={"components":[{"part":"switch"}]}
        after=deepcopy(before)
        after["systems"]={"control":{"enable":{"part":"switch","dry_contact":True}}}
        policy.protect_repair(before,after)
        after["systems"]["control"]["enable"]["part"]="different"
        with self.assertRaisesRegex(ValueError,"switch"):
            policy.protect_repair(before,after)

    def test_clearance_and_size_progress_and_no_external_part_shrinking(self):
        design=build(1)
        design["systems"]={"components":[{"part":"fixed"}]}
        updated=deepcopy(design)
        updated["parts"][0]["code"]="result=cq.Workplane('XY').box(1,1,1)"
        with self.assertRaisesRegex(ValueError,"原始几何"):
            policy.protect_repair(design,updated)
        for metric,op,values in (("clearance","min",[0,.2,.45]),("size_x","max",[6,5,4]),("size_x","eq",[5,-2,2])):
            rule=dict(metric=metric,op=op,value=1,a="fixed",b="moving" if metric=="clearance" else "")
            design["rules"]=[rule]
            work=dict(attempt=1,draft=design)
            for value in values:
                c=dict(id=policy.rule_key(rule),name="量测",status="fail",unit="mm",value=value)
                review=policy.assess(work,{"checks":[c]})
                self.assertEqual(review["stagnant"],0)
                work["attempt"]+=1
