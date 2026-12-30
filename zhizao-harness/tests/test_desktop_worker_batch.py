"""Offline desktop worker protocol, task bindings and dedicated-tab guards.

All Windows calls, browser launches and model calls are replaced at the boundary.
"""
from contextlib import contextmanager
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

TOOLS=Path(__file__).resolve().parents[1]/"tools"
spec=spec_from_file_location("desktop_batch_child",TOOLS/"desktop-select.py")
worker=module_from_spec(spec)
with patch.object(sys,"path",list(sys.path)):
    spec.loader.exec_module(worker)
    import desktop_window as native
    from desktop_native import Hold,Node


class Protocol(TestCase):
    def test_entry_recheck_survives_workbench_focus_without_navigating(self):
        for stop in ("ready","verification","account_abnormal","edge_scope","cancelled","timeout"):
            with self.subTest(stop=stop),patch.dict(worker.os.environ,{"ZHIZAO_DESKTOP_NO_HANDOFF":"0"}),patch.object(worker,"emit") as events:
                ctrl=worker.Control(True)
                w=Mock(location_refusal="editing")
                now=[0]
                def delay(dt):
                    now[0]+=dt if stop!="timeout" else 60
                    if stop=="cancelled":
                        ctrl.receive(dict(command="cancel"))
                    else:
                        ctrl.receive(dict(command="resume"))
                w.bind_store_search.side_effect=[Hold("location_unconfirmed"),Hold("focus_changed"),False,
                                                 Hold("input_busy"),True if stop=="ready" else Hold(stop)]
                if stop=="ready":
                    self.assertTrue(worker.ready_storefront(w,ctrl,clock=lambda:now[0],delay=delay))
                    self.assertFalse(ctrl.resume.is_set())
                    self.assertEqual([c.args[0]["stage"] for c in events.call_args_list],["location_unconfirmed","resumed"])
                else:
                    with self.assertRaisesRegex(Hold,"location_unconfirmed" if stop=="timeout" else stop):
                        worker.ready_storefront(w,ctrl,clock=lambda:now[0],delay=delay)
                    self.assertEqual(events.call_count,1)
                w.restore_storefront.assert_not_called()
                w.deliver.assert_not_called()

    def test_entry_recheck_never_replays_a_navigation_or_displaced_entry(self):
        for reason in ("focus_changed","location_unconfirmed","edge_scope","field_changed"):
            w=Mock(location_refusal="destination")
            w.bind_store_search.side_effect=Hold(reason)
            with self.assertRaisesRegex(Hold,reason):
                worker.ready_storefront(w,worker.Control(True),delay=Mock(side_effect=AssertionError))
            w.bind_store_search.assert_called_once()

    def test_jsonl_chunk_boundaries_resume_next_and_finish(self):
        ctrl=worker.Control(True)
        ctrl.receive({"command":"resume"})
        self.assertTrue(ctrl.resume.is_set())
        ctrl.prepare()
        self.assertFalse(ctrl.resume.is_set())
        # Use a split UTF-8 codepoint, as happens with anonymous pipes.
        payload=json.dumps(dict(command="next",part="灯",row_index=1),ensure_ascii=False).encode()+b"\n"
        where=payload.index("灯".encode())+1
        def read(*_):
            if pieces:
                return pieces.pop(0)
            self.assertEqual(ctrl.next_item(),("灯",None))
            ctrl.prepare()
            return b'{"command":"finish"}\n'
        pieces=[payload[:where],payload[where:]]
        with patch.object(worker.sys,"stdin",Mock()),patch.object(worker.os,"read",side_effect=read):
            ctrl.listen()
        self.assertEqual(ctrl.next_item(),())
        self.assertIsNone(ctrl.reason)

    def test_no_prequeue_overrides_or_input_payloads(self):
        for msg in (dict(command="next",row_index=True),dict(command="next",row_index=-1),
                    dict(command="next",part=7,row_index=0),dict(command="next"),
                    dict(command="next",part="a",query="anything"),dict(command="next",part="b",platform="JD"),
                    dict(command="next",part="b",sheet="x"),dict(command="next",part="b",url="https://www.jd.com/")):
            with self.subTest(msg=msg):
                ctrl=worker.Control(True)
                ctrl.prepare()
                self.assertFalse(ctrl.receive(msg))
                with self.assertRaises(Hold):
                    ctrl.next_item()
        ctrl=worker.Control(True)
        self.assertFalse(ctrl.receive(dict(command="next",part="foo")))
        self.assertEqual(ctrl.reason,"cancelled")

    def test_stops_override_pending_work_and_eof_fails_closed(self):
        for action,stage in (("cancel","cancelled"),("account_abnormal","account_abnormal")):
            ctrl=worker.Control(True)
            ctrl.prepare()
            self.assertTrue(ctrl.receive(dict(command="next",part="a")))
            self.assertFalse(ctrl.receive(dict(command=action)))
            self.assertFalse(ctrl.receive(dict(command="resume")))
            with self.assertRaisesRegex(Hold,stage):
                ctrl.next_item()
        for stream in (b"",b'{"command"',b'not a request\n'):
            ctrl=worker.Control(True)
            with patch.object(worker.sys,"stdin",Mock()),patch.object(worker.os,"read",side_effect=[stream,b""]):
                ctrl.listen()
            self.assertEqual(ctrl.reason,"cancelled")


class Batch(TestCase):
    def execute(self,outcomes,commands=(),*,batch=True,changed=False,late=None,browser=None,attach_error=None,
                submitted=False,release_error=None):
        ctrl=worker.Control(batch)
        args=SimpleNamespace(part="lamp",row_index=None,project=TOOLS,revision=8,sheet="sheet",platform="JD")
        if browser:
            args.browser=browser
        window=Mock()
        if release_error:
            def release(check):
                if release_error=="late_cancel":
                    ctrl.receive(dict(command="cancel"))
                    raise Hold("edge_scope")
                if release_error=="late_stale":
                    raise worker._StaleScope()
                raise Hold(release_error)
            window.release_home.side_effect=release
        if late:
            window.confirm_line.side_effect=Hold(late)
        self.bindings=[]
        self.hints=[]
        self.events=[]
        self.actions=[]
        self.results=[]
        self.window=window
        self.open=0
        replies=iter(commands)
        outcomes=iter(outcomes)
        @contextmanager
        def exclusive():
            self.open+=1
            self.actions.append("lock")
            try:
                yield
            finally:
                self.open-=1
                self.actions.append("unlock")
        def bind(store,**options):
            self.assertEqual(self.open,1)
            self.assertEqual((options["revision"],options["sheet_id"],options["environment"],options["retain"]),
                             (8,"sheet","JD",False))
            selector=(options["part"],options["row_index"])
            self.bindings.append(selector)
            def check():
                options["check"]()
                if changed and self.results and selector==("lamp",None):
                    raise worker._StaleScope()
            if options["part"]=="removed":
                raise ValueError("unavailable")
            task=SimpleNamespace(goal={"query":"历史型号 ZX-900"},_fit_context=True,
                                 _specified=options["part"]=="fixed",check=check)
            if options["part"]!="unplanned":
                task._desktop_queries=("螺母","secret") if options["part"]=="unsafe" else ("螺母",)
            return task
        def select(task,active,emit,controller):
            self.assertIs(active,window)
            self.assertIs(ctrl,controller)
            self.hints.append(task._desktop_recent)
            outcome=next(outcomes)
            self.actions.append(outcome)
            def run():
                if outcome=="reviewed":
                    return dict(type="result",status="candidate",stage="assessed",message="仅供试排。",
                                reviewed=[dict(variant="原款")],usage={"model_calls":2})
                if outcome!="candidate":
                    raise Hold(outcome)
                return dict(type="result",status="candidate",stage="assessed",usage={"model_calls":1})
            return SimpleNamespace(usage={"model_calls":2},run=run,wait=Mock(return_value=HOME),submitted=submitted)
        def emit(row):
            self.events.append(row)
            if row["type"]=="result":
                self.results.append(row)
                cmd=next(replies,None)
                if cmd:
                    ctrl.receive(cmd)
                elif ctrl._waiting:
                    ctrl.receive(dict(command="finish"))
        with patch.object(worker,"exclusive",exclusive),patch.object(worker,"emit",emit), \
             patch.object(worker.m1,"Store",Mock()),patch.object(worker.VisualTask,"from_purchase",side_effect=bind), \
             patch.object(worker.Window,"attach",return_value=window,side_effect=attach_error) as attach, \
             patch.object(worker.Window,"launch",return_value=window) as launch,patch.object(worker,"Selection",select):
            self.assertEqual(worker.run(args,ctrl),0)
        self.assertEqual(self.open,0)
        self.assertEqual(self.actions.count("lock"),1)
        self.assertEqual(self.actions[-1],"unlock")
        self.assertEqual(launch.call_count,int(browser not in ("edge","chrome")))
        self.assertEqual(attach.call_count,int(browser in ("edge","chrome")))
        return [r["stage"] for r in self.results]

    def test_edge_attaches_once_for_batch_never_falls_back_on_error(self):
        self.assertEqual(self.execute(["no_match","candidate"],[dict(command="next",part="bar")],
                                      browser="edge"),["no_match","assessed"])
        self.assertEqual(self.window.next_line.call_count,1)
        self.assertEqual([r["stage"] for r in self.events if r["type"]=="progress"],
                         ["launch","attached","back"])
        for batch in (False,True):
            self.assertEqual(self.execute([],browser="edge",batch=batch,attach_error=Hold("edge_not_ready")),
                             ["edge_not_ready"])
            self.window.next_line.assert_not_called()
            self.assertEqual(self.execute(["candidate"],browser="edge",batch=batch),["assessed"])

    def test_one_lock_fresh_jobs_and_a_single_window(self):
        cmds=[dict(command="next",part="bearing",row_index=1),dict(command="next",part="",row_index=2),
              dict(command="next",part="fixed"),dict(command="next",part="unsafe"),
              dict(command="next",part="rail"),dict(command="finish")]
        self.assertEqual(self.execute(["no_match","candidate","unconfirmed","candidate"],cmds),
                         ["no_match","assessed","unconfirmed","not_supported","query","assessed"])
        self.assertEqual(self.bindings,[("lamp",None),("bearing",None),(None,2),("fixed",None),
                                        ("unsafe",None),("rail",None)])
        self.assertEqual(self.window.next_line.call_count,3)
        self.window.bind_dedicated_home.assert_called_once_with(HOME)
        self.assertEqual(self.window.confirm_line.call_count,4)
        self.assertNotIn("secret",str(self.events))
        self.assertNotIn("ZX-900",str(self.events))
        self.assertEqual([r.get("usage") for r in self.results],
            [{"model_calls":2},{"model_calls":1},{"model_calls":2},{},{},{"model_calls":1}])

    def test_each_row_fetches_its_own_prior_hints_without_replacing_the_query(self):
        for browser in ("chrome","edge","dedicated"):
            for batch in (True,False):
                with self.subTest(browser=browser,batch=batch),patch(
                        "zhizao.m2_desktop_proof.recent_unresolved",return_value=(("公开标题","旧商品"),)) as history:
                    self.execute(["candidate"],browser=browser,batch=batch)
                    self.assertEqual(self.hints,[(("公开标题","旧商品"),)])
                    history.assert_called_once()
                    self.assertEqual(history.call_args.args[1]._desktop_queries,("螺母",))
                    self.assertNotIn("旧商品",repr(self.events))

    def test_one_line_still_exits_without_waiting_for_a_command(self):
        self.assertEqual(self.execute(["no_match"],batch=False),["no_match"])
        self.assertEqual([e["query"] for e in self.events if e.get("stage")=="launch"],["螺母"])
        self.window.next_line.assert_not_called()
        self.window.confirm_line.assert_not_called()

    def test_normal_batch_end_releases_one_bound_entry_in_both_modes(self):
        for browser in ("dedicated","edge"):
            with self.subTest(browser=browser):
                commands=[dict(command="next",part="b"),dict(command="return_home")]
                self.assertEqual(self.execute(["candidate","no_match"],commands,browser=browser),
                                 ["assessed","no_match"])
                self.window.next_line.assert_called_once()
                self.window.release_home.assert_called_once()
                self.assertEqual(self.events[-1]["type"],"returned")
                self.assertEqual(self.window.bind_dedicated_home.call_count,int(browser=="dedicated"))

    def test_completed_single_search_returns_and_rechecks_before_next_button(self):
        for browser in ("dedicated","edge"):
            for outcome in ("candidate","no_match"):
                self.execute([outcome],batch=False,browser=browser,submitted=True)
                self.window.confirm_line.assert_called_once()
                self.window.release_home.assert_called_once()
                self.assertEqual(self.events[-2]["stage"],"home_ready")
            self.assertEqual(self.execute(["candidate"],batch=False,browser=browser,submitted=True,
                                          late="verification"),["verification"])
            self.window.release_home.assert_not_called()

    def test_only_final_navigation_failure_preserves_previously_reviewed_candidate(self):
        for reason in ("edge_scope","return_unconfirmed","location_unconfirmed"):
            with self.subTest(reason=reason):
                stages=self.execute(["reviewed"],browser="chrome",batch=False,submitted=True,release_error=reason)
                self.assertEqual(stages,["assessed"])
                self.assertEqual(self.events[-2]["stage"],"return_unconfirmed")
                self.assertEqual(self.results[0]["reviewed"],[dict(variant="原款")])
                self.assertIn("已停止浏览",self.results[0]["message"])
                self.window.release_home.assert_called_once()
        for reason in ("verification","signin","restricted","account_abnormal","user_input",
                       "late_cancel","late_stale","different_variant"):
            with self.subTest(reason=reason):
                self.execute(["reviewed"],browser="chrome",batch=False,submitted=True,release_error=reason)
                self.assertNotEqual(self.results[0]["status"],"candidate")
                self.assertFalse(self.results[0].get("reviewed"))
        for outcome in ("candidate","no_match"):
            self.assertEqual(self.execute([outcome],browser="chrome",batch=False,submitted=True,
                                          release_error="edge_scope"),["edge_scope"])
        self.assertEqual(self.execute(["reviewed"],browser="chrome",batch=False,submitted=True,
                                      late="edge_scope"),["edge_scope"])
        self.window.release_home.assert_not_called()

    def test_missing_routes_do_not_send_old_receipts_for_the_next_line(self):
        self.assertEqual(self.execute(["candidate"],[dict(command="next",part="unplanned")]),
                         ["assessed","query"])
        self.assertNotIn("ZX-900",str(self.events))
        self.window.next_line.assert_not_called()

    def test_duplicate_changed_and_removed_scope_stop_before_a_second_action(self):
        for part,changed in (("lamp",False),("other",True),("removed",False)):
            with self.subTest(part=part):
                self.assertEqual(self.execute(["candidate"],[dict(command="next",part=part)],changed=changed),
                                 ["assessed","scope_changed"])
                self.window.next_line.assert_not_called()

    def test_hard_stops_do_not_consume_another_line(self):
        for stage in ("account_abnormal","restricted","focus_changed","target_changed","window_gone","cancelled"):
            with self.subTest(stage=stage):
                self.assertEqual(self.execute([stage]),[stage])
                self.window.next_line.assert_not_called()
        self.assertEqual(self.execute(["no_match"],late="account_abnormal"),["account_abnormal"])
        self.assertEqual(self.execute(["candidate"],[dict(command="cancel")]),["assessed","cancelled"])


BOX=(0,70,1200,880)
FIELD=Node(50004,"搜索",(100,140,430,185),True,"")
BUTTON=Node(50000,"搜索",(436,140,515,185),False,"")
HOME=(BOX,"https://www.jd.com/",[FIELD,BUTTON])
RESULTS=(BOX,"https://search.jd.com/Search?keyword=abc",[FIELD])
DETAIL=(BOX,"https://item.jd.com/12345.html",[FIELD])
def warning(text):
    return (BOX,DETAIL[1],[Node(50020,text,(10,100,400,160),False,"")])


class OriginalWindow(TestCase):
    def window(self):
        w=object.__new__(native.Window)
        w.site="JD"
        w.h,w.pid=17,18
        w.guard=Mock()
        w.last=DETAIL
        w.line_tab=(2,)
        w.home=((1,),HOME[1],"abc")
        w.before=None
        w.previous_query=""
        w.observe=Mock(return_value=DETAIL)
        w._batch_tabs=Mock(return_value=([((2,),True,None)],(2,)))
        return w

    @patch.object(native,"sleep",lambda _:None)
    def test_original_home_has_priority_and_does_not_refresh(self):
        w=self.window()
        target=Mock()
        w._batch_tabs.side_effect=[([((1,),False,target),((2,),True,None)],(2,)),([], (1,))]
        w.observe.side_effect=[DETAIL,HOME]
        with patch.object(native.subprocess,"Popen") as launch:
            w.next_line(Mock())
            launch.assert_not_called()
        target.Select.assert_called_once()
        self.assertEqual(w.previous_query,"abc")

    @patch.object(native,"sleep",lambda _:None)
    def test_consumed_unscoped_tab_does_not_launch_another(self):
        w=self.window()
        w.last=RESULTS
        w.home=((2,),HOME[1],"abc")
        w.observe.return_value=RESULTS
        with patch.object(native.subprocess,"Popen") as launch,self.assertRaisesRegex(Hold,"return_unconfirmed"):
            w.next_line(Mock())
        launch.assert_not_called()
        self.assertEqual(w.previous_query,"")

    def test_dedicated_home_is_bound_only_after_two_matching_checks(self):
        for final in (HOME,DETAIL,warning("账号异常")):
            w=self.window()
            w.reader=Mock()
            w.home=None
            w._tabs=Mock(return_value=[((1,),True,None),((2,),False,None)])
            w.observe.side_effect=[HOME,final]
            if final==HOME:
                w.bind_dedicated_home(HOME)
                self.assertTrue(w.attached)
                self.assertEqual(w.edge.borrowed,frozenset({(1,),(2,)}))
                self.assertEqual(w.edge.start,((1,),HOME[1]))
                self.assertEqual(w.reader.authorize,w.authorize)
                self.assertTrue(w.reader.single_document)
            else:
                with self.assertRaises(Hold):
                    w.bind_dedicated_home(HOME)

    def test_do_not_navigate_away_from_a_barrier_or_other_tab(self):
        for view,reason in ((warning("账号异常"),"account_abnormal"),(warning("访问频繁"),"restricted"),
                           (warning("安全验证"),"verification"),(RESULTS,"target_changed")):
            with self.subTest(reason=reason):
                w=self.window()
                w.observe.return_value=view
                with patch.object(native.subprocess,"Popen") as launch,self.assertRaisesRegex(Hold,reason):
                    w.next_line(Mock())
                launch.assert_not_called()
        w=self.window()
        w._batch_tabs.return_value=([],(3,))
        with self.assertRaisesRegex(Hold,"target_changed"):
            w.next_line(Mock())
        w=self.window()
        w.guard.side_effect=Hold("focus_changed")
        with self.assertRaisesRegex(Hold,"focus_changed"):
            w.next_line(Mock())
        w.observe.assert_not_called()

    @patch.object(native,"sleep",lambda _:None)
    def test_recheck_after_configuration_and_after_switch(self):
        w=self.window()
        w.observe.side_effect=[DETAIL,warning("账号异常")]
        with patch.object(native,"configuration",return_value={}),patch.object(native,"dedicated_pids",return_value=[18]), \
             patch.object(native.subprocess,"Popen") as launch,self.assertRaisesRegex(Hold,"account_abnormal"):
            w.next_line(Mock())
        launch.assert_not_called()
        w=self.window()
        tab=Mock()
        w._batch_tabs.side_effect=[([((1,),False,tab)],(2,)),([], (1,))]
        w.observe.side_effect=[DETAIL,warning("滑动验证")]
        with patch.object(native.subprocess,"Popen") as launch,self.assertRaisesRegex(Hold,"verification"):
            w.next_line(Mock())
        tab.Select.assert_called_once()
        launch.assert_not_called()

    def test_only_exact_previous_text_is_replaced_and_user_input_is_preserved(self):
        for initial,expected in (("abc","replace_previous"),("","input"),("用户输入",None)):
            with self.subTest(initial=initial):
                w=self.window()
                w.observe.return_value=HOME
                w.hit=Mock(return_value=True)
                w.focused=Mock(return_value=(FIELD.box,initial))
                w.previous_query="abc"
                actions=[]
                def deliver(view,operation,**kw):
                    actions.append(operation)
                    if operation in ("input","replace_previous"):
                        self.assertEqual(kw["edit"],(FIELD.box,initial))
                        w.focused.return_value=(FIELD.box,kw["text"])
                w.deliver=deliver
                task=SimpleNamespace(goal={"query":"轴承"},_source={"environment":"JD"},check=Mock())
                job=worker.Selection(task,w,Mock(),worker.Control(True),delay=lambda _:None)
                if expected:
                    job.search()
                    self.assertEqual(actions,["click",expected,"click"])
                    self.assertEqual(w.home,((2,),HOME[1],"轴承"))
                else:
                    with self.assertRaisesRegex(Hold,"unknown_input"):
                        job.search()
                    self.assertEqual(actions,["click"])

    def test_focus_loss_during_normal_wait_is_terminal_for_batch(self):
        w=self.window()
        w.observe.side_effect=Hold("focus_changed")
        task=SimpleNamespace(goal={"query":"轴承"},_source={"environment":"JD"},check=Mock())
        job=worker.Selection(task,w,Mock(),worker.Control(True),delay=Mock(side_effect=AssertionError))
        with self.assertRaisesRegex(Hold,"focus_changed"):
            job.search()
        w.observe.assert_called_once()

    def test_replacement_is_bound_to_browser_tab_field_value_and_focus(self):
        api_type=SimpleNamespace(UIA_ValuePatternId=10002,IUIAutomationValuePattern=object())
        com=SimpleNamespace(GetModule=lambda _:api_type)
        for change in ("none","wrong_text","read_only","focus","wrong_tab","changed_field"):
            with self.subTest(change=change),patch.dict(sys.modules,{"comtypes.client":com}):
                w=self.window()
                w.previous_query="abc"
                w._batch_tabs.return_value=([],(1,) if change!="wrong_tab" else (5,))
                w.reader=Mock()
                api=w.reader.a
                api.CompareElements.return_value=change!="focus"
                value=api.GetFocusedElement().GetCurrentPattern().QueryInterface()
                value.CurrentIsReadOnly=change=="read_only"
                value.CurrentValue="abc" if change!="wrong_text" else "manual"
                edit=(FIELD.box if change!="changed_field" else BUTTON.box,"abc")
                if change=="none":
                    w._replace_previous(HOME,edit,"螺母")
                    value.SetValue.assert_called_once_with("螺母")
                else:
                    with self.assertRaises(Hold):
                        w._replace_previous(HOME,edit,"螺母")
                    value.SetValue.assert_not_called()

    def test_verification_hands_off_in_place_and_does_not_resubmit(self):
        w=self.window()
        challenge=(BOX,HOME[1],warning("安全验证")[2])
        w.observe.side_effect=[challenge,Hold("user_input"),HOME,HOME]
        task=SimpleNamespace(goal={"query":"轴承"},_source={"environment":"JD"},check=Mock())
        events=[]
        job=worker.Selection(task,w,events.append,worker.Control(True),delay=lambda _:None)
        real=job.wait("home")
        self.assertEqual(real,HOME)
        self.assertEqual([(r["type"],r["stage"]) for r in events],
                         [("handoff","verification"),("progress","resumed")])

    def test_workbench_focus_during_handoff_resets_stability_without_reactivation(self):
        for outcome in ("restored","account","gone","displaced"):
            with self.subTest(outcome=outcome):
                w=self.window()
                challenge=(BOX,HOME[1],warning("安全验证")[2])
                problem={"account":"account_abnormal","gone":"window_gone","displaced":"target_changed"}.get(outcome)
                w.deliver=Mock()
                w.observe.side_effect=[challenge,HOME,Hold("focus_changed"),Hold("input_busy"),
                                       HOME,Hold(problem) if problem else HOME]
                task=SimpleNamespace(goal={"query":"轴承"},_source={"environment":"JD"},check=Mock())
                events=[]
                control=worker.Control(True)
                def paused(_):
                    if w.observe.call_count==3:
                        control.receive({"command":"resume"})
                job=worker.Selection(task,w,events.append,control,delay=paused)
                if problem:
                    with self.assertRaisesRegex(Hold,"^"+problem+"$"):
                        job.wait("home")
                else:
                    self.assertEqual(job.wait("home"),HOME)
                    self.assertFalse(control.resume.is_set())
                self.assertEqual(w.observe.call_count,6)
                self.assertEqual(sum(e["stage"]=="resumed" for e in events),int(not problem))
                w.deliver.assert_not_called()
