"""A clarification may use this release's live study without browsing again."""
from copy import deepcopy
import os
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import test_m1_recheck as offline
import test_m2_study as marketplace
from test_integrated_build import proposal
from zhizao import m1, m2_browser, m2_interfaces, m2_study, m2_study_vision
from zhizao.m1_store import Store


class LocalSelection(TestCase):
    @classmethod
    def setUpClass(cls):
        # Reuse the integration suite's isolated four-part release and JSONL
        # helper. No Chrome profile, real account or project is accessed.
        class Seed(offline.Regenerate):
            pass
        cls.addClassCleanup(Seed.doClassCleanups)
        Seed.setUpClass()
        cls.initial=Seed.root
        store=Store(cls.initial)
        start=m1.view(store,store.read())
        cls.calls=[]
        with patch.object(m2_browser,"_start",side_effect=marketplace.fake),patch.object(
                m2_study_vision,"decide",side_effect=lambda *a:marketplace.StudyHost.review(cls,*a)),patch.dict(
                os.environ,ZHIZAO_TAOBAO_MODE="cua"):
            result=m1.execute(cls.initial,"purchase_study",start["purchase"]["id"]+":Taobao",
                              expected=1,request_id="select")
        if result["procurement"]["study"]["read"]!=4:
            raise AssertionError("incomplete mock study")
        m2_interfaces.bind(store,"cpu",expected=1,description=dict(name="控制器",source="操作者实测",
            scope="控制器尺寸",facts=dict(product_url="https://item.taobao.com/item.htm?id=54",
                                   variant="加长款",length_mm=5.5,width_mm=5,height_mm=4)))

    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"product"
        copytree(self.initial,self.root)
        self.store=Store(self.root)
        self.batch=self.store.read()["purchase"]["batch"]
        self.browser=self.enterContext(patch.object(m2_browser,"_start",side_effect=AssertionError("unexpected browse")))
        self.seen=[]
        result=m1.execute(self.root,"ask","按选型继续",planner=self.clarify)
        self.assertEqual(result["status"],"waiting")
        self.assertBound(self.seen[-1])

    def tearDown(self):
        self.browser.assert_not_called()

    @staticmethod
    def plan(status):
        return [dict(id="choice",task="确认外观",after=[],status=status,detail="确认外观约束")]

    def clarify(self,ctx):
        self.seen.append(deepcopy(ctx))
        return dict(action="clarify",message="确认外观约束",plan=self.plan("user")),{}

    def assertBound(self,ctx):
        self.assertTrue(ctx["offline"])
        self.assertEqual(ctx["shopping_platforms"],["Taobao"])
        self.assertEqual(len(ctx["sourcing"]),4)
        ref=ctx["coordination"]["sizing"]["cpu"]
        self.assertEqual((ref["selected"],ref["dimensions"]["length"]["mm"]),("加长款",5.5))
        self.assertEqual(ctx["sourcing"]["part:cpu"]["study"]["order"],self.batch)

    def test_clarification_reuses_the_same_receipts_and_checks_the_new_step(self):
        def revise(ctx):
            self.assertBound(ctx)
            self.seen.append(ctx)
            if len(self.seen)==2:
                build=proposal()
                build["systems"].update(connection="先断开运行电源再接下载线。",prints=[
                    dict(part=pid,material="PLA",up="+Z") for pid in ("base","arm")])
                length=ctx["coordination"]["sizing"]["cpu"]["dimensions"]["length"]["mm"]
                cpu=next(p for p in build["parts"] if p["id"]=="cpu")
                cpu["code"]=f"result=cq.Workplane('XY').box({length},5,4)"
                return dict(build,plan=self.plan("done")),{}
            self.assertEqual(len(self.seen),3)
            return dict(action="publish",message="完成",plan=self.plan("done")),{}

        result=m1.execute(self.root,"ask","控制板按刚才的选型改版",planner=revise)
        self.assertEqual(result["status"],"published",result["message"])
        state=self.store.read()
        active=m1.current(self.store,state)
        self.assertEqual((state["revision"],state["purchase"]["batch"]),(2,self.batch))
        self.assertEqual(active["measurements"]["parts"]["cpu"]["local_size"],[5.5,5,4])
        self.assertEqual(active["resources"]["fit_rechecks"]["part:cpu"]["status"],"blocked")
        self.assertFalse(result["purchase"]["items"][0]["study"]["verified"])
        self.assertTrue(self.store.verify(state,1)["ok"] and self.store.verify(state,2)["ok"])

    def test_pause_resume_then_clarification_rechecks_expiry(self):
        m1.execute(self.root,"pause")
        m1.execute(self.root,"resume",planner=self.clarify)
        self.assertBound(self.seen[-1])
        with patch.object(m2_study,"_aged",return_value=True):
            m1.execute(self.root,"ask","保留当前外观",planner=self.clarify)
        self.assertTrue(self.seen[-1]["offline"])
        self.assertNotIn("cpu",self.seen[-1]["coordination"]["sizing"])
        self.assertFalse(self.seen[-1]["sourcing"]["part:cpu"]["study"]["verified"])

    def test_platform_replacement_does_not_inherit_the_previous_study(self):
        m1.execute(self.root,"ask","改用京东的候选，保持离线",planner=self.clarify)
        ctx=self.seen[-1]
        self.assertTrue(ctx["offline"])
        self.assertFalse(ctx["sourcing"])
        self.assertNotIn("cpu",ctx["coordination"]["sizing"])

    def test_resume_cannot_use_compact_selection_to_overwrite_a_new_order(self):
        m1.execute(self.root,"pause")
        before=self.store.read()
        for change in ("replacement","different_need","different_channel"):
            with self.subTest(change=change):
                state=self.store.read()
                order=state["purchase"]=deepcopy(before["purchase"])
                if change=="replacement":
                    order["batch"]="other"
                elif change=="different_need":
                    order["items"][0]["quantity"]="3件"
                else:
                    order["platforms"]=["JD"]
                self.store.save(state)
                result=m1.execute(self.root,"resume",planner=lambda _:self.fail("stale order ran"))
                self.assertEqual(result["status"],"stale_order")
                self.assertEqual(self.store.read(),state)

    def test_changed_order_and_cancelled_design_are_not_resumed(self):
        state=self.store.read()
        state["purchase"]["batch"]="other"
        self.store.save(state)
        m1.execute(self.root,"ask","确定继续",planner=self.clarify)
        self.assertFalse(self.seen[-1]["sourcing"])
        self.assertNotIn("cpu",self.seen[-1]["coordination"]["sizing"])
        m1.execute(self.root,"cancel")
        self.assertEqual(m1.execute(self.root,"resume",planner=self.clarify)["status"],"idle")
        self.assertIsNone(self.store.read()["work"])
