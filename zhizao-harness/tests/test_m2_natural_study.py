"""Offline regressions for sourcing as one action of a design turn."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from zhizao import m1, m2_browser, m2_resources, m2_sourcing, m2_study_sources, m2_study_vision
from zhizao.m1_store import Store
import test_m2_study as fixture


REQUEST = "设计一台手动送料机构，整单只在淘宝选型，逐项核对参数。"


def bill(n):
    return [dict(name="联轴器",part=f"shaft{i}",quantity="1 件",detail="核对孔径",
                 line=0,specs=[dict(basis="design",value="3mm")],specified="",urls=[]) for i in range(n)]


class DesignStudy(TestCase):
    def design(self,cap=""):
        self.calls=[]
        contexts=[]
        def planner(ctx):
            contexts.append(ctx)
            if len(contexts)==1:
                return dict(action="source",message="整单核对",purchases=bill(10)),{}
            self.assertEqual(len(contexts),2)
            return dict(action="clarify",message="核对用户尺寸"),{}
        with TemporaryDirectory() as tmp, patch.object(m2_browser,"_start",side_effect=fixture.fake), \
                patch.object(m2_study_vision,"decide",side_effect=lambda *args:fixture.StudyHost.review(self,*args)), \
                patch.object(m2_study_sources,"research",return_value={}), \
                patch.dict(os.environ,ZHIZAO_TAOBAO_MODE="cua",ZHIZAO_STUDY_TOOL_LIMIT=cap):
            project=Path(tmp)/"natural-order"
            result=m1.execute(project,"ask",REQUEST,planner=planner)
            work=Store(project).read()["work"]
        self.assertEqual(len(contexts),2,result.get("message"))
        self.assertFalse(work["readonly"])
        return work,contexts[-1]

    def test_design_returns_all_rows_to_planner_without_extending_agent_calls(self):
        work,ctx=self.design()
        self.assertEqual(work["metrics"]["resource_limit"],40)
        self.assertEqual(work["metrics"]["tool_calls"],30)
        self.assertEqual(ctx["remaining_tools"],0)
        self.assertEqual(len(ctx["sourcing"]),10)
        for row in ctx["sourcing"].values():
            self.assertEqual(row["attempts"][0]["platform"],"Taobao")
            self.assertEqual(row["study"]["stage"],"read")
            self.assertEqual(len(row["study"]["choices"]),2)

    def test_limited_order_reserves_later_rows_and_keeps_comparison_incomplete(self):
        work,ctx=self.design("20")
        self.assertEqual(work["metrics"]["resource_limit"],20)
        self.assertEqual(work["metrics"]["tool_calls"],20)
        self.assertEqual(len(ctx["sourcing"]),10)
        for row in ctx["sourcing"].values():
            self.assertEqual(row["study"]["stage"],"screened")
            self.assertEqual(sum("detail" in c for c in row["study"]["choices"]),1)

    def test_grant_scoped_to_host_and_current_user_request(self):
        def limit(text=REQUEST,items=None,**changes):
            items=bill(14) if items is None else items
            work=dict(requests=[text],order_id="session",source_items=items,readonly=False)
            work.update(changes)
            with patch.object(m2_sourcing,"_run",side_effect=lambda *args:m2_resources.tools_left(work)):
                return m2_sourcing.run(None,{"work":work},items)
        with patch.dict(os.environ,ZHIZAO_STUDY_TOOL_LIMIT=""):
            self.assertEqual(limit(),56)
            self.assertEqual(limit("设计一台多轴机构，联网完成整单选型。"),56)
            self.assertEqual(limit(items=bill(48)),72)
            self.assertEqual(limit(tool_history=[{}]*30,tool_start=1),27)
            self.assertEqual(limit(items=bill(1)),24)
            self.assertEqual(limit(items=bill(1)*14),24)
            self.assertEqual(limit(offline=True),24)
            self.assertEqual(limit(readonly=True),24)
            self.assertEqual(limit(order_id=None),24)
            self.assertEqual(limit("设计一个机构，附物料清单。"),24)
            self.assertEqual(limit("设计送料机构，淘宝只搜索，不用选型。"),24)
            self.assertEqual(limit("设计送料机构，不要在淘宝选型。"),24)
            with patch.dict(os.environ,ZHIZAO_STUDY_TOOL_LIMIT="7"):
                self.assertEqual(limit(),7)
                self.assertEqual(limit(items=bill(1)),24)
            with patch.dict(os.environ,ZHIZAO_STUDY_TOOL_LIMIT="73"),self.assertRaises(ValueError):
                limit()

    def test_pause_does_not_leak_or_reset_the_host_budget(self):
        items=bill(10)
        work=dict(requests=[REQUEST],order_id="a",source_items=items,tool_history=[{}]*28)
        def pause(*args):
            self.assertEqual(m2_resources.tools_left(work),12)
            self.assertEqual(m2_resources.tools_left(dict(work)),0)
            raise InterruptedError
        with patch.dict(os.environ,ZHIZAO_STUDY_TOOL_LIMIT=""), \
                patch.object(m2_sourcing,"_run",side_effect=pause):
            with self.assertRaises(InterruptedError):
                m2_sourcing.run(None,{"work":work},items)
            self.assertEqual(m2_resources.tools_left(work),0)
            self.assertNotIn("study_mode",work)
            self.assertNotIn("study_lines",work)
