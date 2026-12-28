"""Reusing failed proposal inputs must not reuse authority or a CAD result."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from test_m1_completion import build,final
from zhizao import m1,m1_retry
from zhizao.m1_store import Store


class Retry(TestCase):
    def test_same_decision_may_repair_layout_and_proposal_together(self):
        path=Path(self.enterContext(TemporaryDirectory()))/"joint"
        def layout(width):
            return dict(strategy="parallel",reason="调整安装方向",adjustable="托架",
                        slots=[dict(part="moving",role="other",size=[width,4,4],mount="fixed",access="右侧插入")])
        seen=[]
        def decide(ctx):
            seen.append(ctx)
            if len(seen)==1:
                return dict(build(4),layout=layout(5),appearance='{"wall":1}'),{}
            if len(seen)==2:
                return dict(action="build",message="同步修改布局与外观",retry_of=ctx["rejected_input"]["id"],
                            parts=[],layout=layout(6),appearance='{"intent":"托面保持平整"}'),{}
            self.assertEqual(ctx["engineering_review"]["attempt"],2)
            self.assertEqual(ctx["coordination"]["last_readback"][0]["size"],[6,4,4])
            self.assertEqual(ctx["coordination"]["last_readback"][0]["step_mm"],[4,4,4])
            self.assertNotIn("rejected_input",ctx)
            return final("clarify"),{}
        result=m1.execute(path,"ask","离线设计两个装配件",planner=decide,max_builds=2)
        self.assertEqual(result["metrics"]["builds"],2)
        self.assertNotEqual(result["status"],"published")

    def test_real_repair_only_sends_appearance_then_builds_the_complete_step(self):
        path=Path(self.enterContext(TemporaryDirectory()))/"two"
        first=build(4)
        first["appearance"]='{"wall":1}'
        seen=[]
        def decide(ctx):
            seen.append(ctx)
            if len(seen)==1:
                return first,{}
            if len(seen)==2:
                self.assertNotIn("publish",ctx["operations"])
                self.assertEqual(ctx["current_design"]["parts"],[])
                saved=ctx["rejected_input"]
                self.assertIn("shell",saved["error"])
                self.assertEqual(saved["proposal"]["parts"],first["parts"])
                self.assertNotIn("plan",saved["proposal"])
                return dict(action="build",message="改正外观规则",parts=[],rules=[],pending=[],title="",
                            retry_of=saved["id"],appearance='{"intent":"两个独立实心件"}'),{}
            self.assertEqual(len(seen),3)
            self.assertNotIn("rejected_input",ctx)
            self.assertIn("publish",ctx["operations"])
            self.assertTrue(ctx["checked_draft"])
            return final(),{}
        result=m1.execute(path,"ask","离线设计两个装配件",planner=decide,max_builds=2)
        self.assertEqual(result["status"],"published",result["message"])
        self.assertEqual(result["metrics"]["builds"],2)
        store=Store(path)
        state=store.read()
        self.assertTrue(store.verify(state)["ok"])
        report=json.loads((store.folder(state)/"engineering.json").read_bytes())
        self.assertEqual(report["design"]["parts"],first["parts"])
        self.assertEqual(report["design"]["pending"],first["pending"])
        self.assertEqual(set(report["measurements"]["parts"]),{"fixed","moving"})
        self.assertNotIn("rejected_input",report)

    def test_scope_or_proposal_changes_invalidate_the_reference(self):
        state=dict(revision=1,active="r1",facts=[])
        work=dict(project="a",requests=["按原要求"],attempt=1,decision_pins={})
        bad=dict(build(4),appearance='{"wall":1}',calls=["never"],tasks=["never"],purchases=["never"])
        m1_retry.remember(state,work,bad,ValueError("shell"))
        record=m1_retry.context(state,work)["rejected_input"]
        fix=dict(action="build",message="修正",retry_of=record["id"],appearance='{"intent":"壳体"}',parts=[])
        merged=m1_retry.merge(state,work,fix)
        for key in ("calls","tasks","purchases","plan"):
            self.assertNotIn(key,merged)
        with self.assertRaises(ValueError):
            m1_retry.merge(state,work,dict(fix,appearance=""))
        for changes in (dict(attempt=2),dict(project="b"),dict(requests=["新要求"]),dict(layout={"slots":[]}),
                        dict(decision_pins={"drive":"other"}),dict(source_items=[dict(name="螺钉",query="螺钉")])):
            with self.assertRaises(ValueError):
                m1_retry.merge(state,{**work,**changes},fix)
        for changes in (dict(revision=2),dict(active="r2"),dict(facts=[dict(text="已测")])):
            self.assertFalse(m1_retry.context({**state,**changes},work))
        mutated=deepcopy(work)
        mutated["rejected_input"]["proposal"]["parts"][0]["code"]="result=None"
        with self.assertRaises(ValueError):
            m1_retry.merge(state,mutated,fix)
