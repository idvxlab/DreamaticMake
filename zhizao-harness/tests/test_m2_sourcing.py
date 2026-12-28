"""Exercise the order queue without using the operator's profile or marketplace."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import m1, m2_browser, m2_discovery, m2_purchase, m2_resources, m2_sourcing
from zhizao.m1_store import Store


def item(name,part="",spec="",**changes):
    row = dict(line=0,name=name,quantity="1 件",detail="试装后确认",part=part,urls=[],specified="",
               specs=[{"value":spec,"basis":"design"}] if spec else [])
    return {**row,**changes}


def take(action,*items):
    return {"action":action,"message":"按用途检索","purchases":list(items)}


def listings(row):
    url = ("https://item.jd.com/999.html" if row["platform"]=="JD"
           else "https://item.taobao.com/item.htm?id=777")
    return {"status":"results_observed","candidates":[{"title":row["query"],"url":url}]}


class Sourcing(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name)/"pump")
        self.a = item("微型水泵","pump","6V")
        self.b = item("软管","tube","内径 3mm")
        self.payloads = []
        mock = patch.object(m2_discovery,"_probe",side_effect=listings)
        self.probe = mock.start()
        self.addCleanup(mock.stop)

    def ask(self,text,*decisions):
        it = iter(decisions)
        def planner(payload):
            self.payloads.append(payload)
            return next(it),{}
        return m1.execute(self.store.base,"ask",text,planner=planner)

    def test_auto_batch_even_if_model_tries_to_finish_first(self):
        reply = take("answer",self.a,self.b)
        result = self.ask("能给我看看要买什么吗",reply,reply)
        self.assertTrue(m1.consultation("能给我看看要买什么吗"))
        self.assertFalse(m1.consultation("做一个底座，告诉我要买什么"))
        self.assertEqual(2,self.probe.call_count)
        self.assertEqual(["微型水泵","软管 内径 3mm"],[c.args[0]["query"] for c in self.probe.call_args_list])
        self.assertEqual(self.store.read()["purchase"]["items"][0]["specs"],self.a["specs"])
        self.assertEqual(2,len(self.payloads[-1]["sourcing"]))
        self.assertEqual("answer",result["status"])
        self.assertEqual(0,result["revision"])
        self.assertTrue(result["purchase"]["items"][0]["channels"][0]["candidates"][0]["unfiltered"])

    def test_layout_restricts_which_size_terms_go_to_the_marketplace(self):
        row=item("控制板","board",specs=[
            dict(value="5V供电",basis="assumption"),dict(value="含插头不超过18×27×9mm",basis="assumption"),
            dict(value="试排孔距22mm",basis="design"),dict(value="厚度不超过2mm",basis="design"),
            dict(value="预留空间宽度不超过30mm",basis="user")])
        work=dict(requests=["只查淘宝"],layout=dict(slots=[dict(part="board",size=[18,27,9])]))
        cleaned=m2_sourcing.need(row,work)
        self.assertEqual(cleaned["query"],"控制板 5V供电 厚度不超过2mm 预留空间宽度不超过30mm")
        self.assertEqual(len(cleaned["specs"]),len(row["specs"]))
        self.assertEqual(cleaned["specs"][2]["basis"],"assumption")
        self.assertEqual(row["specs"][2]["basis"],"design")
        self.assertIn("18×27×9mm",m2_sourcing.need(row,dict(requests=["只查淘宝"]))["query"])

    def test_assumed_identity_does_not_narrow_a_first_or_resumed_query(self):
        work=dict(requests=["只查淘宝"],layout=dict(slots=[dict(part="board",size=[18,27,9])]))
        for identity in ("RP2040","参考 SG90","STM32F103 系列","AX-1234B"):
            row=item("控制板","board",specs=[dict(value=identity,basis="assumption"),
                     dict(value="5V供电",basis="design"),dict(value="IP54",basis="assumption")])
            fresh=m2_sourcing.need(row,work)
            self.assertEqual(fresh["query"],"控制板 5V供电 IP54")
            self.assertEqual(fresh["specs"],row["specs"])
            row["query"]="控制板 "+identity
            values=dict(items=[row],design=dict(layout=work["layout"]),checks=[],
                        requests=work["requests"],interfaces={})
            query,ctx=m2_sourcing.search_plan(row,values,work)
            self.assertEqual(query,"控制板")
            self.assertNotIn(identity,query)
            self.assertEqual(ctx["public_need"]["specs"],row["specs"][1:])
        row.update(specified="RP2040")
        self.assertIn("RP2040",m2_sourcing.need(row,dict(requests=["只找 RP2040"]))["query"])

    def test_generated_slot_limits_are_removed_from_new_search_only_when_adjustable(self):
        from zhizao import m2_fit
        row=item("控制板","board",detail="含接插件暂留24×18.5×18mm，若尺寸不同须重排板托。",specs=[
            dict(value="预焊排针",basis="design"),dict(value="板长不超过24mm",basis="design"),
            dict(value="板宽不超过18.5mm",basis="design"),dict(value="5V 高度18mm",basis="design"),
            dict(value="板厚1.6mm",basis="design"),dict(value="高度不超过18mm",basis="user")])
        work=dict(requests=["只查淘宝"],layout=dict(slots=[dict(part="board",size=[24,18.5,18])]))
        public=m2_sourcing.prepare([row],work,[],False)[0]
        self.assertEqual(public["query"],"控制板 预焊排针 5V 板厚1.6mm 高度不超过18mm")
        self.assertEqual([s["basis"] for s in public["specs"]][1:3],["assumption","assumption"])
        self.assertEqual(row["specs"][1]["basis"],"design")
        ctx=m2_fit.context(public,dict(items=[row],design=dict(layout=work["layout"]),checks=[],
                                     requests=["控制板宽度不超过20mm"],interfaces={}))
        self.assertEqual(m2_fit.query(public,ctx),public["query"]+" 宽度20mm以内")

    def test_slot_cannot_substitute_for_a_mating_feature_range_or_tolerance(self):
        work=dict(requests=["只查淘宝"],layout=dict(slots=[dict(part="drive",size=[24,18.5,18])]))
        for text in ("输出轴长度24mm","高度18mm以上","宽度18.5mm-20mm","宽度18.5mm±1mm","图纸要求长度24mm"):
            with self.subTest(text=text):
                row=item("电机","drive",text,detail="机内空间暂留，必要时可重排。")
                self.assertEqual(m2_sourcing.need(row,work)["query"],"电机 "+text)

    def test_one_session_login_progress_fallback_dedup_and_no_substitution(self):
        sessions = []
        def probe(row):
            browser = m2_browser.current()
            sessions.append(browser)
            if row["platform"]=="JD":
                browser.on_gate(row,"sign_in_requested")
                self.assertIn("登录",self.store.read()["work"]["step"])
                return {"status":"sign_in_requested"}
            return listings(row)
        self.probe.side_effect = probe
        self.ask("制作模型",take("clarify"))
        prior = self.store.read()["work"]
        selected = dict(self.a,urls=["https://item.taobao.com/item.htm?id=777"])
        reply = self.ask("只查采购清单",take("source",self.a,self.b),take("answer",selected,self.b))
        self.assertEqual(["JD","Taobao","Taobao"],[c.args[0]["platform"] for c in self.probe.call_args_list])
        self.assertEqual(1,len(set(sessions)))
        self.assertIsNone(m2_browser.current())
        self.assertEqual(prior,self.store.read()["work"])
        rows = reply["purchase"]["items"]
        self.assertEqual(["sign_in_requested","deferred"],[i["channels"][0]["status"] for i in rows])
        self.assertNotIn("unfiltered",rows[0]["channels"][1]["candidates"][0])
        self.assertFalse(reply["interfaces"])
        self.assertEqual(3,reply["metrics"]["tool_calls"])

    def test_visual_steps_accounted_and_stopped_search_is_not_retried(self):
        def probe(row):
            browser = m2_browser.current()
            browser.on_vision(row,"focus",None)
            self.assertIn("CUA 定位搜索框",self.store.read()["work"]["step"])
            browser.on_vision(row,"focus",{"seconds":0.75,"usage":{"input_tokens":500}})
            return {"status":"cua_target_changed"}
        self.probe.side_effect = probe
        reply = self.ask("仅在京东找货",take("source",self.a,self.b),take("answer",self.a,self.b))
        self.assertEqual(1,self.probe.call_count)
        self.assertEqual("cua_target_changed",reply["purchase"]["items"][0]["channels"][0]["status"])
        self.assertEqual(1,reply["metrics"]["cua_calls"])
        self.assertEqual(0.75,reply["metrics"]["cua_s"])
        self.assertEqual(500,reply["metrics"]["tokens"]["input_tokens"])

    def test_taobao_visual_steps_and_indefinite_login_wait(self):
        def probe(row):
            browser = m2_browser.current()
            self.assertEqual(row["platform"],"Taobao")
            browser.on_vision(row,"focus",None)
            self.assertIn("淘宝 · CUA 定位搜索框",self.store.read()["work"]["step"])
            browser.on_vision(row,"focus",{"seconds":1.25,"usage":{"input_tokens":50}})
            self.assertEqual(self.store.read()["work"]["trace"][-1]["platform"],"Taobao")
            browser.on_gate(row,"sign_in_requested")
            status = self.store.read()["work"]["step"]
            self.assertIn("淘宝",status)
            self.assertIn("关闭该标签可结束等待",status)
            self.assertNotIn("2 分钟",status)
            return listings(row)
        self.probe.side_effect = probe
        with patch.dict("os.environ",{"ZHIZAO_TAOBAO_MODE":"cua"}):
            reply = self.ask("只在淘宝找货",take("source",self.a),take("answer",self.a))
        self.assertEqual("answer",reply["status"])
        self.assertEqual(1,reply["metrics"]["cua_calls"])

    def test_access_limit_pauses_channel_without_prompting_another_login(self):
        def probe(row):
            browser=m2_browser.current()
            browser.on_gate(row,"site_throttled")
            status=self.store.read()["work"]["step"]
            self.assertIn("访问频率",status)
            self.assertNotIn("扫码",status)
            self.assertNotIn("安全验证",status)
            return {"status":"site_throttled","candidates":[]}
        self.probe.side_effect=probe
        reply=self.ask("只在淘宝找货",take("source",self.a,self.b),take("answer",self.a,self.b))
        self.assertEqual(self.probe.call_count,1)
        self.assertEqual([row["channels"][0]["status"] for row in reply["purchase"]["items"]],
                         ["site_throttled","deferred"])

    def test_jd_error_reports_the_message_and_defers_remaining_queries(self):
        def probe(row):
            self.assertEqual(row["platform"],"JD")
            m2_browser.current().on_gate(row,"site_page_error")
            step=self.store.read()["work"]["step"]
            self.assertIn("京东",step)
            self.assertIn("页面异常",step)
            self.assertNotIn("扫码",step)
            return {"status":"site_page_error","candidates":[]}
        self.probe.side_effect=probe
        reply=self.ask("仅在京东找货",take("source",self.a,self.b),take("answer",self.a,self.b))
        self.assertEqual(self.probe.call_count,1)
        self.assertEqual([row["channels"][0]["status"] for row in reply["purchase"]["items"]],
                         ["site_page_error","deferred"])

    def test_visual_quota_pauses_before_next_item_or_planner(self):
        def probe(row):
            m2_browser.current().quota_stopped = True
            return {"status":"cua_unavailable"}
        self.probe.side_effect = probe
        reply = self.ask("查采购清单",take("source",self.a,self.b))
        self.assertEqual("paused",reply["status"])
        self.assertEqual(1,self.probe.call_count)
        self.assertEqual(1,len(self.payloads))

    def test_login_then_return_on_same_site(self):
        def probe(row):
            if row["query"].startswith("微型"):
                m2_browser.current().on_gate(row,"site_challenge")
                self.assertIn("安全验证",self.store.read()["work"]["step"])
            return listings(row)
        self.probe.side_effect = probe
        result = self.ask("仅在京东找货", take("source",self.a,self.b),take("answer",self.a,self.b))
        self.assertEqual(["JD","JD"],[c.args[0]["platform"] for c in self.probe.call_args_list])
        self.assertEqual(["candidates"]*2,[i["channels"][0]["status"] for i in result["purchase"]["items"]])

    def test_reference_rejected_in_batch_and_raw_tool_but_explicit_allowed(self):
        work = {"revision":0,"requests":["查询替代零件"],"technical_models":["OtherMaker #81234"]}
        for q in ("OtherMaker 微型水泵","81234 微型水泵"):
            with self.assertRaises(ValueError):
                m2_sourcing.need(item(q),work)
            result = m2_resources.invoke(self.store,work,"market_search",{"query":q})
            self.assertIn("error",result)
        with self.assertRaises(ValueError):
            m2_sourcing.need(item("水泵",specified="OtherMaker #81234"),work)
        self.probe.assert_not_called()
        work["requests"] = ["请只找 OtherMaker #81234"]
        row=m2_sourcing.need(item("水泵",specified="OtherMaker #81234"),work)
        self.assertEqual("水泵 OtherMaker #81234",row["query"])
        self.assertEqual("ok",m2_resources.invoke(self.store,work,"market_search",{"query":row["query"]})["status"])

    def test_unrequested_pin_is_not_a_search_filter_for_raw_calls(self):
        work={"revision":0,"requests":["找一块控制板"]}
        for term in ("GPIO15","MicroPython","逻辑电平3.3V","PWM输出"):
            result=m2_resources.invoke(self.store,work,"market_search",{"query":"控制板 "+term})
            self.assertIn("error",result)
        self.probe.assert_not_called()
        m2_sourcing.guard("PWM调速器",work)
        m2_sourcing.guard("PWM 调速器",work)
        m2_sourcing.guard("逻辑电平转换模块",work)
        m2_sourcing.guard("GPIO扩展板",work)
        work["requests"]=["我指定用 GPIO15 和 MicroPython"]
        m2_sourcing.guard("控制板 GPIO15 MicroPython",work)
        with self.assertRaises(ValueError):
            m2_sourcing.guard("控制板 GPIO1",work)
        with self.assertRaises(ValueError):
            m2_sourcing.guard("控制板 GPIO15",dict(requests=["不指定 GPIO15，请选合适的板子"]))

    def test_scoped_query_permission_is_exact_and_does_not_escape_the_search(self):
        work={"revision":0,"requests":["重新检索上一版采购单"]}
        query="控制板 MicroPython"
        row=item("控制板",specs=[dict(value="MicroPython",basis="user")])
        for review in (True,False):
            with m2_sourcing._search_scope(work,row,{},query,review):
                m2_sourcing.guard(query,work)
                with self.assertRaises(ValueError):
                    m2_sourcing.guard(query+" GPIO15",work)
            with self.assertRaises(ValueError):
                m2_sourcing.guard(query,work)

    def test_old_reference_and_old_receipt_not_reused_as_new_search(self):
        ref = "OtherMaker #9234"
        active = {"interfaces":{"pump":{"url":"https://example.org/specs"}},
                  "resources":{"tools":[{"name":"read","model":ref,"url":"https://example.org/specs"}]}}
        draft = {"part":"pump","name":ref+" 水泵","query":"OtherMaker 9234 水泵","urls":["https://item.jd.com/1.html"]}
        row = m2_purchase.separate(draft,active["interfaces"],m2_purchase.catalogue(active))
        self.assertEqual(("水泵","水泵",ref,[]),tuple(row[f] for f in ("name","query","reference","urls")))
        self.assertIn("9234",draft["query"])

    def test_recheck_existing_order_uses_same_lines_even_if_reordered(self):
        self.ask("离线看采购清单",take("answer",self.a,self.b))
        self.probe.assert_not_called()
        one,two = dict(self.a,line=1,quantity="100 件"),dict(self.b,line=2)
        data=self.ask("只查当前版本整张采购清单，淘宝重新检索所有物料",
                      take("source",one,two,item("额外的物料")),take("source",two,one),take("answer",one,two))
        self.assertEqual(2,self.probe.call_count)
        self.assertTrue(all(c.args[0]["platform"]=="Taobao" for c in self.probe.call_args_list))
        self.assertEqual(["微型水泵","软管"],[i["name"] for i in data["purchase"]["items"]])
        self.assertEqual("1 件",data["purchase"]["items"][0]["quantity"])

    def test_stops_when_cancelled_while_waiting(self):
        def cancel(row):
            browser=m2_browser.current()
            browser.on_gate(row,"site_challenge")
            m1.execute(self.store.base,"cancel")
            browser.check()
        self.probe.side_effect=cancel
        self.assertEqual("cancelled",self.ask("查采购清单",take("source",self.a,self.b))["status"])
        self.probe.assert_called_once()
        self.assertIsNone(m2_browser.current())

    def test_new_manufacturer_asset_requires_needs_before_design(self):
        work = {"tool_history":[{"asset_code":"asset:x"}],"remaining":4,"requests":["做一个定时浇水器"]}
        decision = {"parts":[{"id":"pump","code":"asset:x"}]}
        self.assertEqual(["pump"],m2_sourcing.before_build(work,decision,{}))
        work["sourcing"]={"part:pump":{"part":"pump","attempts":[{"status":"blocked"}]}}
        self.assertEqual([],m2_sourcing.before_build(work,decision,{}))
        self.assertIn("待核对",decision["pending"][0])
        work["sourcing"]={}
        work["requests"]=["只查厂家资料，不要查电商"]
        self.assertEqual([],m2_sourcing.before_build(work,decision,{}))

    def test_unknown_code_or_example_is_not_an_instruction_to_buy_that_model(self):
        for term in ("AX-1234B","A000005","QZ-X190","X92","81234","Pico","ForeignMaker"):
            for request in ("找个电机","请参考 "+term+" 找替代","买 "+term+"00"):
                with self.subTest(term=term,request=request),self.assertRaises(ValueError):
                    m2_sourcing.guard("电机 "+term,dict(requests=[request]))
            m2_sourcing.guard("电机 "+term,dict(requests=["只找 "+term]))
        m2_sourcing.guard("M3×8 螺钉 SUS304",dict(requests=["找螺钉"]))

    def test_ownership_of_one_part_does_not_waive_another_parts_discovery(self):
        work=dict(tool_history=[dict(asset_code="asset:p"),dict(asset_code="asset:m")],remaining=4)
        decision=dict(parts=[dict(id="pump",name="水泵",code="asset:p"),
                             dict(id="motor",name="电机",code="asset:m")])
        for request in ("我有水泵，需要购买电机","水泵自备，电机另购","我已有水泵还想买电机"):
            self.assertEqual(m2_sourcing.before_build(dict(work,requests=[request]),decision,{}),["motor"])
        self.assertEqual(m2_sourcing.before_build(dict(work,requests=["我有一个想法"]),decision,{}),
                         ["pump","motor"])
        for request in ("全部配件自备","我有水泵和电机","只看厂家资料，不要查电商"):
            self.assertEqual(m2_sourcing.before_build(dict(work,requests=[request]),decision,{}),[])


if __name__=="__main__":
    unittest.main()
