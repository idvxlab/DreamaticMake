"""All browsing is mocked. Exercise the host, actual operation receipts and persisted queue."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from zhizao import m1, m2_browser, m2_discovery, m2_leads, m2_resources
from zhizao.m1_store import Store


def decision(action,items=()):
    return {"action":action,"message":"核实采购条件","purchases":list(items)}


class ContinueOrder(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)/"moving-figure"
        self.store = Store(self.base)
        self.items = [dict(name=name,part=f"p{i}",quantity="1 件",detail="待核实",line=0,
                           specs=[],specified="",urls=[]) for i,name in enumerate(
                           ("控制板","位置舵机","按钮","电源","数据线","导线","装配螺钉"))]
        self.queries = []
        self.block = {2}
        self.on_visit = None
        probe = patch.object(m2_discovery,"_probe",side_effect=self.probe)
        probe.start()
        self.addCleanup(probe.stop)

    def probe(self,row):
        self.assertEqual(row["platform"],"Taobao")
        self.queries.append(row["query"])
        seq = len(self.queries)
        if self.on_visit:
            self.on_visit(row,seq)
        if seq in self.block:
            return {"status":"cua_target_changed"}
        return {"status":"results_observed","candidates":[
            {"title":row["query"],"url":f"https://item.taobao.com/item.htm?id={700+seq}"}]}

    def start(self,text="设计一台自动装置，只在淘宝找外购件",terminal="clarify"):
        steps = iter([decision("source",self.items),decision(terminal,self.items)])
        return m1.execute(self.base,"ask",text,planner=lambda ctx:(next(steps),{}),max_builds=3)

    def resume(self,report,**kw):
        return m1.execute(self.base,"purchase_resume",report["purchase"]["id"],expected=0,
                          planner=lambda ctx:self.fail("采购不应启动设计模型"),**kw)

    def test_bounded_budget_is_for_explicit_comparison_queue_only(self):
        import os
        with patch.dict(os.environ,ZHIZAO_STUDY_TOOL_LIMIT=""):
            job=dict(study_lines=list(range(1,15)),study_mode=True,readonly=True,run_id="host")
            self.assertEqual(m2_resources.tools_left(job),56)
            self.assertEqual(m2_resources.tools_left(dict(job,tool_history=[{}]*42)),14)
            self.assertEqual(m2_resources.tools_left(dict(job,study_lines=list(range(100)))),72)
            for field,value in (("study_mode",False),("readonly",False),("run_id",None),("study_lines",[1])):
                self.assertEqual(m2_resources.tools_left({**job,field:value}),24)
            with patch.dict(os.environ,ZHIZAO_STUDY_TOOL_LIMIT="8"):
                self.assertEqual(m2_resources.tools_left(job),8)
            with patch.dict(os.environ,ZHIZAO_STUDY_TOOL_LIMIT="73"):
                with self.assertRaises(ValueError):
                    m2_resources.tool_limit(job)

    def test_restore_only_unfinished_and_feed_results_to_original_plan(self):
        start = self.start()
        self.assertEqual(self.queries,["控制板","位置舵机"])
        self.assertEqual(start["procurement"]["pending"],6)
        prior = self.store.read()
        with patch.dict(m2_leads.TTL,market_search=0):
            report = self.resume(start,request_id="once")
            self.assertEqual(report["procurement"]["status"],"complete")
            self.assertTrue(report["purchase"]["items"][0]["channels"][0]["stale"])
            self.assertEqual(report["purchase"]["items"][0]["channels"][0]["candidates"][0]["url"],
                             "https://item.taobao.com/item.htm?id=701")
            self.assertTrue(self.resume(start,request_id="once")["replayed"])
            self.assertEqual(self.resume(start)["status"],"stale_order")
        self.assertEqual(self.queries[2:],[i["name"] for i in self.items[1:]])
        after = self.store.read()
        for k in ("work","history","active","revision","entries","facts","last_run"):
            self.assertEqual(prior.get(k),after.get(k))
        self.assertEqual(after["purchase_job"]["metrics"]["builds"],0)
        payloads = []
        def planner(ctx):
            payloads.append(ctx)
            return decision("clarify",self.items),{}
        result = m1.execute(self.base,"resume",planner=planner)
        self.assertEqual(len(self.queries),8)
        self.assertEqual(len(payloads[0]["sourcing"]),7)
        self.assertEqual(payloads[0]["sourcing"]["part:p1"]["attempts"][0]["status"],"ok")
        self.assertEqual(result["procurement"]["completed"],7)
        self.assertEqual(result["completion"]["remaining_builds"],3)

    def test_old_unfinished_bill_uses_hard_limits_without_losing_its_original_binding(self):
        self.start()
        state=self.store.read()
        state["purchase"]["items"][1]["detail"]="宽度不超过20mm"
        self.store.save(state)
        start=m1.execute(self.base,"status")
        result=self.resume(start)
        self.assertEqual(self.queries[2],"位置舵机")
        self.assertEqual(result["procurement"]["pending"],0)
        row=result["purchase"]["items"][1]
        self.assertIn("宽度≤20 mm",row["criteria"])
        self.assertEqual(row["channels"][0]["candidates"][0]["title"],self.queries[2])
        self.assertEqual(row["query"],"位置舵机")

    def test_continuing_old_layout_order_does_not_resend_trial_dimensions(self):
        self.start()
        state=self.store.read()
        state["work"]["layout"]={"slots":[dict(part="p1",size=[14,32,34])]}
        line=state["purchase"]["items"][1]
        line.update(query="位置舵机 5V 14×32×34mm 长度12.4mm 孔距28mm",
                    detail="试排外形12.4×32×32mm，安装孔距28mm，轴径4.8mm。",
                    specs=[dict(value="5V",basis="design"),dict(value="14×32×34mm",basis="assumption")])
        self.store.save(state)
        result=self.resume(m1.execute(self.base,"status"))
        self.assertEqual(self.queries[2],"舵机")
        self.assertEqual(result["procurement"]["pending"],0)
        row=result["purchase"]["items"][1]
        self.assertEqual(row["query"],line["query"])
        self.assertIn("工作电压=5 V",row["criteria"])
        self.assertEqual(row["next_query"],self.queries[2])
        self.assertNotIn("previous_query",row)
        self.assertEqual(row["channels"][0]["candidates"][0]["title"],self.queries[2])

    def test_pause_in_second_attempt_saves_cursor_and_preserves_design(self):
        initial = self.start()
        original = self.store.read()["work"]
        def pause(row,seq):
            if seq==4:
                active = m1.execute(self.base,"status")["procurement"]
                self.assertEqual(active["status"],"running")
                ignored = m1.execute(self.base,"purchase_cancel","0"*32)
                self.assertEqual(ignored["procurement"]["status"],"running")
                self.assertEqual(self.resume(initial)["status"],"busy")
                reply = m1.execute(self.base,"purchase_pause",active["run_id"])
                self.assertEqual(reply["procurement"]["status"],"paused")
        self.on_visit = pause
        paused = self.resume(initial)
        self.assertEqual(self.store.read()["work"],original)
        self.assertEqual(paused["procurement"]["pending"],5)
        self.assertEqual(self.resume(paused)["procurement"]["completed"],7)
        self.assertEqual(self.queries[4],"按钮")
        m1.execute(self.base,"purchase_cancel")
        self.assertEqual(self.store.read()["work"],original)

    def test_partial_again_and_stale_sheet_do_not_start_from_zero(self):
        self.block.add(4)
        first = self.start()
        second = self.resume(first)
        self.assertEqual(second["procurement"]["pending"],5)
        self.assertEqual(self.resume(first)["status"],"stale_order")
        self.assertEqual(self.resume(second)["procurement"]["status"],"complete")
        self.assertEqual(self.queries,["控制板","位置舵机","位置舵机","按钮","按钮","电源","数据线","导线","装配螺钉"])

    def test_profile_handoff_progress_and_shared_retry_budget_are_recorded(self):
        steps = []
        def retries(row,n):
            if n in (2,3):
                for reason in ("cua_retry_1","cua_retry_2","cua_retry_3","cua_handoff"):
                    m2_browser.current().on_gate(row,reason)
                    state = self.store.read()
                    steps.append((state.get("purchase_job") or state["work"])["step"])
        self.on_visit = retries
        result = self.resume(self.start())
        self.assertEqual(result["procurement"]["status"],"complete")
        self.assertEqual(8,len(steps))
        for offset in (0,4):
            self.assertIn("1/3",steps[offset])
            self.assertIn("稍后再查",steps[offset+3])
        self.assertEqual(len([t for t in self.store.read()["purchase_job"]["trace"] if t["action"]=="cua"]),4)

    def test_limited_batch_can_continue_without_original_draft(self):
        self.block.clear()
        with patch.object(m2_resources,"MAX_TOOLS",2):
            result = self.start("只在淘宝找货",terminal="answer")
            self.assertIsNone(result["work"])
            for left in (3,1,0):
                result = self.resume(result)
                self.assertEqual(result["procurement"]["pending"],left)
                self.assertIsNone(result["work"])
        self.assertEqual([i["name"] for i in self.items],self.queries)

    def test_explicit_full_refresh_keeps_the_requested_scope_and_restarts(self):
        self.start()
        items = [dict(i,line=n) for n,i in enumerate(self.items,1)]
        steps = iter([decision("source",items),decision("answer",items)])
        result = m1.execute(self.base,"ask","只查整张采购清单，仅在淘宝重新检索所有物料，不修改设计。",
                            planner=lambda ctx:(next(steps),{}))
        self.assertEqual(self.queries[2:],[i["name"] for i in self.items])
        self.assertEqual(result["procurement"]["completed"],7)

    def test_refresh_stopped_at_line_two_does_not_count_earlier_round_as_refreshed(self):
        self.resume(self.start())
        self.block.add(10)
        items = [dict(i,line=n) for n,i in enumerate(self.items,1)]
        steps = iter([decision("source",items),decision("answer",items)])
        result = m1.execute(self.base,"ask","只查整张采购清单，仅在淘宝重新检索所有物料，不修改设计。",
                            planner=lambda ctx:(next(steps),{}))
        self.assertEqual(len(self.queries),10)
        self.assertEqual(result["procurement"]["pending"],6)
        self.assertIn("6 项",result["procurement"]["step"])
        self.assertEqual(result["purchase"]["items"][2]["channels"][0]["last_status"],"deferred")
        self.assertEqual(self.resume(result)["procurement"]["completed"],7)
        self.assertEqual(self.queries[10:],[i["name"] for i in self.items[1:]])

    def test_different_consultation_cannot_replace_design_order_when_resuming(self):
        complete = self.resume(self.start())
        other = dict(self.items[0],name="滚珠轴承",part="bearing")
        steps = iter([decision("source",[other]),decision("answer",[other])])
        result = m1.execute(self.base,"ask","只查淘宝，单独给我一个轴承的购买链接，不修改设计。",
                            planner=lambda ctx:(next(steps),{}))
        self.assertEqual(len(result["purchase"]["items"]),1)
        back = m1.execute(self.base,"resume",planner=lambda ctx:(decision("clarify"),{}))
        self.assertEqual(back["purchase"]["items"],complete["purchase"]["items"])
        self.assertEqual(back["procurement"]["completed"],7)
        self.assertEqual(len(self.queries),9)

    def test_explicit_followup_repeats_retained_queries_only_if_requested(self):
        self.start()
        steps = iter([decision("source",self.items),decision("clarify",self.items)])
        result = m1.execute(self.base,"ask","继续设计，重新检索所有物料，仍然只在淘宝找货。",
                            planner=lambda ctx:(next(steps),{}))
        self.assertEqual(self.queries[2:],[i["name"] for i in self.items])
        self.assertEqual(result["procurement"]["completed"],7)

    def test_continue_design_does_not_revert_newer_selection(self):
        self.items[0]["urls"]=["https://item.taobao.com/item.htm?id=701"]
        self.resume(self.start())
        replacement = [dict(i,line=n,urls=[]) for n,i in enumerate(self.items,1)]
        replacement[0]["urls"]=["https://item.taobao.com/item.htm?id=709"]
        steps = iter([decision("source",replacement),decision("answer",replacement)])
        update = m1.execute(self.base,"ask","只查当前版本整张采购清单，仅在淘宝重新检索所有物料，不修改设计。",
                            planner=lambda ctx:(next(steps),{}))
        design = m1.execute(self.base,"resume",planner=lambda ctx:(decision("clarify"),{}))
        for data in (update,design):
            hits = data["purchase"]["items"][0]["channels"][0]["candidates"]
            self.assertEqual(hits[0]["url"],replacement[0]["urls"][0])
            self.assertFalse(hits[0].get("stale"))
            self.assertTrue(any(h["url"].endswith("701") and h.get("stale") for h in hits))

    def test_changed_sheet_or_offline_never_issues_an_order(self):
        start = self.start()
        for bad in ("bogus","f"*32):
            self.assertEqual(m1.execute(self.base,"purchase_resume",bad)["status"],"stale_order")
        self.assertEqual(len(self.queries),2)
        self.assertEqual(m1.execute(self.base,"purchase_resume",start["purchase"]["id"],expected=4)["status"],"stale_order")
        result = self.start("仅在淘宝找货，当前离线",terminal="answer")
        self.assertIsNone(result["procurement"])
        self.assertEqual(self.resume(result)["status"],"stale_order")
        self.assertEqual(len(self.queries),2)
