"""Local JSONL helper only. These tests never launch Chrome or visit a site."""
import json
import subprocess
import sys
from threading import Event
import unittest
from unittest.mock import Mock, patch

from zhizao import m2_browser as browser, m2_discovery as discovery


PNG = "iVBORw0KGgoAAAANSUhEUgAAAAQAAAACCAIAAADwyuo0AAAAEElEQVR4nGP8z4AATEhsBgAZNQEDGy9LEgAAAABJRU5ErkJggg=="
CLICK = {"action":"click","x":3,"y":1}

FAKE = "png = " + repr(PNG) + """
import json,sys
for line in sys.stdin:
    row = json.loads(line)
    site, q = row["platform"], row["query"]
    if q == "exit":
        break
    if q.startswith("home "):
        if q in ("home after submit","home retry submit"):
            print(json.dumps(dict(event='vision',platform=site,stage='submit',width=4,height=2,png=png)),flush=True)
            assert json.loads(sys.stdin.readline())['action']=='click'
            if q=="home retry submit":
                print(json.dumps(dict(event='retry',platform=site,attempt=1)),flush=True)
        if q!="home early":
            for _ in range(2 if q=="home duplicate" else 1):
                print(json.dumps(dict(event='progress',platform=site,stage='waiting_home')),flush=True)
        for _ in range(3 if q=="home excess" else 1):
            print(json.dumps(dict(event='observe',platform=site,stage='home_wait',width=4,height=2,png=png)),flush=True)
            raw=sys.stdin.readline()
            if not raw: sys.exit(0)
            assert json.loads(raw)==dict(event='observation',state='loading')
    if q.startswith("observe "):
        if q!="observe early":
            print(json.dumps(dict(event="progress",platform=site,stage="waiting_product")),flush=True)
        frame = dict(event="observe",platform=site,stage="detail_wait",width=4,height=2,png=png)
        if q=="observe invalid":
            frame["url"]="private"
        if q=="observe wrong stage":
            frame["stage"]="list_wait"
        for j in range(3 if q=="observe replay" else 1):
            print(json.dumps(frame),flush=True)
            raw=sys.stdin.readline()
            if not raw: sys.exit(0)
            reply=json.loads(raw)
            assert reply==dict(event="observation",state="unknown" if q=="observe malformed" else "loading")
    if q.startswith("listing "):
        progress=dict(event="progress",platform=site,stage="waiting_listings")
        if q=="listing timeout":
            print(json.dumps(dict(event="gate",platform=site,reason="listing_timeout")),flush=True)
        else:
            if q=="listing extra":
                progress["url"]="private"
            for _ in range(2 if q=="listing duplicate" else 1):
                print(json.dumps(progress),flush=True)
    if q.startswith('retries'):
        for attempt in ([1,2,3,4] if q=='retries excess' else [2] if q=='retries missing' else [1,2,3]):
            print(json.dumps(dict(event='retry',platform=site,attempt=attempt)),flush=True)
        if q=='retries':
            print(json.dumps(dict(event='gate',platform=site,reason='cua_handoff')),flush=True)
        if q=='retries images':
            for step in range(5):
                print(json.dumps(dict(event='vision',platform=site,stage='focus',width=4,height=2,png=png)),flush=True)
                answer=sys.stdin.readline()
                if not answer: sys.exit(0)
                assert json.loads(answer)['action']=='click'
    if q=='handoff':
        print(json.dumps(dict(event='gate',platform=site,reason='cua_handoff')),flush=True)
    if q=='blank crop':
        for attempt in range(2):
            print(json.dumps(dict(event='vision',platform=site,stage='focus',width=4,height=2,png=png)),flush=True)
            answer=json.loads(sys.stdin.readline())
            if attempt==0:
                assert answer==dict(event='action',action='recapture',x=0,y=0)
                print(json.dumps(dict(event='retry',platform=site,attempt=1)),flush=True)
            else:
                assert answer==dict(event='action',action='click',x=3,y=1)
    if q.startswith('assist'):
        if q!='assist unsolicited':
            stage='submit' if q=='assist submit' else 'focus'
            print(json.dumps(dict(event='vision',platform=site,stage=stage,width=4,height=2,png=png)),flush=True)
            answer=json.loads(sys.stdin.readline())
            assert answer==dict(event='action',action='stop',x=0,y=0,handoff=True)
        gate='cua_visual_help' if q in ('assist submit','assist mismatched') else 'cua_focus_help'
        print(json.dumps(dict(event='gate',platform=site,reason=gate)),flush=True)
        if q in ('assist focus','assist replay'):
            stage='focus' if q=='assist replay' else 'submit'
            print(json.dumps(dict(event='vision',platform=site,stage=stage,width=4,height=2,png=png)),flush=True)
            assert json.loads(sys.stdin.readline())==dict(event='action',action='click',x=3,y=1)
    if q.startswith("visual"):
        stages = ["focus","submit"] if q == "visual search" else ["focus"]
        if q == "visual product":
            stages = ["product"]
        if q == "visual loop":
            stages *= 5
        for stage in stages:
            frame = dict(event="vision", platform=site, stage=stage, width=4, height=2, png=png)
            if q == "visual large":
                from base64 import b64encode
                from io import BytesIO
                from PIL import Image
                image = BytesIO()
                Image.new("RGB",(800,150)).save(image,format="PNG",compress_level=0)
                frame.update(width=800,height=150,png=b64encode(image.getvalue()).decode())
            frame.update({"visual png":{"png":"bad!"}, "visual dimensions":{"width":3},
                          "visual oversized":{"png":"A"*1398108},
                          "visual login":{"stage":"login"}, "visual platform":{"platform":"Taobao" if site=="JD" else "JD"},
                          "visual metadata":{"account":"private"}}.get(q,{}))
            print(json.dumps(frame),flush=True)
            answer = sys.stdin.readline()
            if not answer:
                sys.exit(0)
            action = json.loads(answer)
            if action == dict(event="action",action="stop",x=0,y=0):
                break
            assert action == dict(event="action",action="click",x=3,y=1)
            assert q in ("visual search","visual loop","visual product","visual changed","visual large")
    if q in ("jd error", "jd restored"):
        print(json.dumps(dict(event="gate",platform=site,reason="site_page_error")),flush=True)
    if q in ("旋钮 6V", "wait", "gate"):
        print(json.dumps(dict(event="gate", platform=site, reason="site_challenge" if q=="wait" else "sign_in_requested",
                              account="private")), flush=True)
        if q == "wait":
            continue
    url = "https://item.jd.com/123.html" if site == "JD" else "https://item.taobao.com/item.htm?id=88"
    hit = dict(title=q, url=url+"&tracking=private" if site=="Taobao" else url+"?tracking=private",
               account="private", selectedSkuVerified=True, options=["红色"])
    result = dict(platform=site, query="other" if q=="mixed" else q, candidates=[hit],
                  status="sign_in_requested" if q=="gate" else "results_observed", cookie="private")
    if q == "visual changed":
        result["status"] = "cua_target_changed"
    if q == "jd error":
        result["status"] = "site_page_error"
    print("private" if q=="invalid" else json.dumps(dict(event="result",result=result)), flush=True)
"""


def launch():
    return subprocess.Popen([sys.executable, "-X", "utf8", "-c", FAKE], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


class ModeTest(unittest.TestCase):
    @patch.object(browser.shutil, "which", return_value="node")
    @patch.object(browser.subprocess, "Popen")
    def test_cua_is_default_unless_explicitly_disabled(self, popen, _):
        cases = (("", "cua"), ("typo", "cua"), ("direct", "direct"))
        for jd, jd_mode in cases:
            for tb, tb_mode in cases:
                env = {"ZHIZAO_JD_MODE":jd, "ZHIZAO_TAOBAO_MODE":tb}
                with self.subTest(env=env), patch.dict("os.environ",env):
                    self.assertEqual(browser.jd_mode(), jd_mode)
                    self.assertEqual(browser.taobao_mode(), tb_mode)
                    self.assertTrue(browser.wait_for_user("JD"))
                    self.assertEqual(browser.wait_for_user("Taobao"), tb_mode=="cua")
                    browser._start()
                    expected = ["--session","--" + jd_mode]
                    if tb_mode=="direct":
                        expected.append("--taobao-direct")
                    self.assertEqual(popen.call_args.args[0][2:], expected)


class BrowserTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"ZHIZAO_JD_MODE":"cua","ZHIZAO_TAOBAO_MODE":"cua"}))
        self.start = self.enterContext(patch.object(browser, "_start", side_effect=launch))
        self.gate = Mock()
        self.vision = Mock()
        self.decide = self.enterContext(patch("zhizao.m2_cua.decide", return_value=(CLICK,{})))

    def test_jd_page_error_is_a_specific_pause_and_can_recover(self):
        for query,status in (("jd error","blocked"),("jd restored","ok")):
            with self.subTest(query=query), browser.session(check=Mock(),on_gate=self.gate,on_vision=self.vision):
                self.gate.reset_mock()
                result=discovery.market("JD",query)
                self.assertEqual(result["status"],status)
                self.gate.assert_called_once()
                self.assertEqual(self.gate.call_args.args[1],"site_page_error")
                if status=="blocked":
                    self.assertEqual(result["reason"],"site_page_error")
                    self.assertEqual(result["results"],[])
                else:
                    self.assertEqual(result["results"][0]["url"],"https://item.jd.com/123.html")
                self.vision.assert_not_called()

    def test_home_wait_only_in_pre_submission_readonly_window(self):
        def attempt(what,**extra):
            with browser.session(check=Mock(),on_gate=self.gate,on_vision=self.vision) as current:
                return current.probe(dict(query="home "+what,platform="Taobao",discovery=True,**extra))
        with patch("zhizao.m2_cua.observe",return_value=("loading",{"seconds":2})) as fn:
            for what in ("early","duplicate","after submit"):
                self.assertEqual(attempt(what)["status"],"unexpected_response")
            self.assertEqual(attempt("detail",url="https://item.taobao.com/item.htm?id=88")["status"],"unexpected_response")
            fn.assert_not_called()
            self.assertEqual(attempt("waiting")["status"],"results_observed")
            self.assertEqual(self.vision.call_args.args[1:],("home_wait",{"seconds":2,"observation":"loading"}))
            self.assertEqual(attempt("retry submit")["status"],"results_observed")
            self.assertEqual(attempt("excess")["status"],"unexpected_response")
            self.assertEqual(fn.call_count,4)

    def test_wait_observation_is_bounded_and_independent_of_clicks(self):
        def attempt(what):
            with browser.session(check=Mock(),on_gate=self.gate,on_vision=self.vision) as current:
                return current.probe(dict(query="observe "+what,platform="Taobao",discovery=True,
                    url="https://item.taobao.com/item.htm?id=88"))
        with patch("zhizao.m2_cua.observe",return_value=("loading",{"png":PNG,"seconds":2,"private":"xx"})) as fn:
            for what in ("invalid","wrong stage","early"):
                self.assertEqual(attempt(what)["status"],"unexpected_response")
            fn.assert_not_called()
            self.assertEqual(attempt("loading")["status"],"results_observed")
            self.assertEqual(self.vision.call_args.args[1:],("detail_wait",{"seconds":2,"observation":"loading"}))
            self.assertEqual(attempt("replay")["status"],"unexpected_response")
            self.assertEqual(fn.call_count,3)
            fn.return_value=({"action":"click","x":1,"y":1},{})
            self.assertEqual(attempt("malformed")["status"],"results_observed")
            fn.side_effect=browser.QuotaUnavailable("floor")
            self.assertEqual(attempt("quota")["status"],"cua_unavailable")
            self.decide.assert_not_called()

    def test_detail_observations_stay_with_the_current_read_not_the_next_item(self):
        from zhizao.m2_study import Capture
        row=dict(query="observe loading",platform="Taobao",discovery=True,
                 url="https://item.taobao.com/item.htm?id=88")
        with browser.session(check=Mock(),on_gate=self.gate,on_vision=self.vision) as current:
            current.study=Capture(dict(revision=2),dict(name="轴"))
            current.study.stages.append("variant")
            with patch("zhizao.m2_cua.observe",return_value=("loading",{"png":PNG,"private":"secret"})):
                self.assertEqual(current.probe(row)["status"],"results_observed")
            current.study.observed_detail("loading")
            current.study.observed_detail("secret")
            self.assertEqual(current.study.observations,[dict(state="loading",action="observe",
                reason="详情区当时仍在加载，随后重新检查原页。")])
            self.assertEqual(Capture(dict(revision=2),dict(name="轴")).observations,[])

    def test_detail_observation_after_variant_only_until_evidence_submitted(self):
        def attempt(stages,query="observe loading"):
            with browser.session(check=Mock(),on_gate=self.gate,on_vision=self.vision) as current:
                current.study=Mock(stages=stages,card_screen=False)
                return current.probe(dict(query=query,platform="Taobao",discovery=True,
                    url="https://item.taobao.com/item.htm?id=88"))["status"]
        with patch("zhizao.m2_cua.observe",return_value=("loading",{})) as fn:
            for past in (["detail"],["variant","detail"],["variant","detail","supplement"],["screen","variant"]):
                self.assertEqual(attempt(past),"unexpected_response")
            self.assertEqual(attempt(["variant"],"observe early"),"unexpected_response")
            fn.assert_not_called()
            self.assertEqual(attempt(["sku","variant"]),"results_observed")
            self.assertEqual(attempt(["variant"],"observe replay"),"unexpected_response")
            self.assertEqual(fn.call_count,3)
            self.decide.assert_not_called()

    def test_only_a_search_in_study_mode_may_report_listing_progress_once(self):
        for q,active,detail in [("listing ordinary",False,False),("listing extra",True,False),
                                ("listing duplicate",True,False),("listing detail",True,True),
                                ("listing timeout",True,False)]:
            with self.subTest(q=q),browser.session(check=Mock(),on_gate=self.gate) as session:
                self.gate.reset_mock()
                session.study=Mock(stages=[]) if active else None
                row={"platform":"Taobao","query":q,"discovery":True}
                if detail:
                    row["url"]="https://item.taobao.com/item.htm?id=123"
                self.assertEqual(session.probe(row),{"status":"unexpected_response"})
                self.assertEqual(self.gate.call_count,int(q=="listing duplicate"))

    def test_visual_decisions_and_usage_only(self):
        self.decide.return_value = CLICK, {"usage":{"input_tokens":3,"private":89},"png":PNG,"seconds":1.3,"effort":"high"}
        with browser.session(check=Mock(), on_gate=self.gate, on_vision=self.vision):
            found = discovery.market("JD","visual search")
            self.assertEqual(found["status"],"ok")
            detail = discovery.market("JD","visual product",url=found["results"][0]["url"])
            self.assertEqual(detail["results"][0]["options"],["红色"])
            changed = discovery.market("JD","visual changed")
            self.assertEqual(changed["reason"],"cua_target_changed")
            self.assertFalse(changed["results"])
        self.start.assert_called_once()
        stages = ("focus","submit","product","focus")
        self.assertEqual([call.args for call in self.decide.call_args_list],[(s,PNG,4,2) for s in stages])
        calls = [call.args[1:] for call in self.vision.call_args_list]
        self.assertEqual(calls,[(s,m) for s in stages for m in (None,{"usage":{"input_tokens":3},"seconds":1.3,"effort":"high"})])
        self.assertNotIn(PNG,repr([self.vision.call_args_list,found,detail,changed]))

    def test_malformed_frames_never_reach_model_or_yield_candidates(self):
        with browser.session(check=Mock(), on_gate=self.gate):
            for kind in ("png","oversized","dimensions","login","product","metadata"):
                result = discovery.market("JD","visual "+kind)
                self.assertEqual(result["reason"],"cua_stopped")
                self.assertFalse(result["results"])
            self.assertEqual(discovery.market("Taobao","电机")["status"],"ok")
        self.decide.assert_not_called()

    def test_taobao_visual_search_and_detail_independent_of_jd(self):
        with patch.dict("os.environ",{"ZHIZAO_JD_MODE":"direct"}), browser.session(
                check=Mock(),on_gate=self.gate,on_vision=self.vision):
            with patch.dict("os.environ",{"ZHIZAO_TAOBAO_MODE":"direct"}):
                self.assertEqual(browser.taobao_mode(),"cua")
                found = discovery.market("Taobao","visual search")
                item = found["results"][0]["url"]
                self.assertEqual(item,"https://item.taobao.com/item.htm?id=88")
                self.assertEqual(discovery.market("Taobao","visual product",url=item)["status"],"ok")
            self.assertEqual(discovery.market("JD","visual search")["reason"],"unexpected_response")
        self.start.assert_called_once()
        self.assertEqual([(c.args[0]["platform"],c.args[1]) for c in self.vision.call_args_list
                          if c.args[2] is None],[("Taobao","focus"),("Taobao","submit"),("Taobao","product")])
        self.assertEqual(self.decide.call_count,3)

    def test_large_crop_is_delivered_in_one_message(self):
        with browser.session(check=Mock(), on_gate=self.gate):
            self.assertEqual(discovery.market("JD","visual large")["status"],"ok")
        self.assertGreater(len(self.decide.call_args.args[1]),128*1024)
        self.assertEqual(self.decide.call_args.args[2:],(800,150))

    def test_unexpected_visual_requests_close_session(self):
        for mode, site, query in (("direct","JD","visual search"), ("cua","JD","visual platform"),
                                  ("direct","Taobao","visual search"), ("cua","Taobao","visual platform")):
            env = {"ZHIZAO_JD_MODE" if site=="JD" else "ZHIZAO_TAOBAO_MODE":mode}
            with patch.dict("os.environ",env), browser.session(check=Mock(), on_gate=self.gate):
                self.assertEqual(discovery.market(site,query)["reason"],"unexpected_response")
        self.decide.assert_not_called()

    def test_unsafe_decisions_and_backend_exception_stop_without_fallback(self):
        with browser.session(check=Mock(), on_gate=self.gate, on_vision=self.vision):
            for decision, reason in ((dict(CLICK,x=4),"cua_target_changed"),(dict(CLICK,y=True),"cua_target_changed"),
                                     (dict(CLICK,action="stop"),"cua_stopped"),(dict(CLICK,text="x"),"cua_target_changed")):
                self.decide.return_value = decision,{}
                result = discovery.market("JD","visual invalid")
                self.assertEqual(result["reason"],reason)
                self.assertFalse(result["results"])
            self.decide.side_effect = RuntimeError("private")
            self.assertEqual(discovery.market("JD","visual invalid")["reason"],"cua_unavailable")
            self.assertNotIn("private",repr(self.vision.call_args_list))
        self.start.assert_called_once()

    def test_action_limit_applies_to_each_query(self):
        with browser.session(check=Mock(), on_gate=self.gate):
            self.assertEqual(discovery.market("JD","visual loop")["reason"],"cua_stopped")
            self.assertEqual(self.decide.call_count,4)
            self.assertEqual(discovery.market("JD","visual search")["status"],"ok")

    def test_focus_help_can_only_continue_with_submit(self):
        stop=({"action":"stop","x":0,"y":0},{"declined":True})
        self.decide.side_effect=[stop,(CLICK,{}),stop]
        with browser.session(check=Mock(),on_gate=self.gate,on_vision=self.vision):
            for query in ("assist focus","assist submit"):
                self.assertEqual(discovery.market("Taobao",query)["status"],"ok")
        self.assertEqual([c.args[1] for c in self.gate.call_args_list],["cua_focus_help","cua_visual_help"])
        self.assertEqual([c.args[0] for c in self.decide.call_args_list],["focus","submit","submit"])

    def test_blank_crop_retries_only_the_observation(self):
        from zhizao.m2_cua import EmptyControlCrop
        self.decide.side_effect=[EmptyControlCrop(),(CLICK,{})]
        with browser.session(check=Mock(),on_gate=self.gate,on_vision=self.vision):
            self.assertEqual(discovery.market("Taobao","blank crop")["status"],"ok")
        self.assertEqual(self.gate.call_args.args[1],"cua_retry_1")
        self.assertEqual(self.vision.call_args_list[1].args[2]["status"],"empty_control_crop")

    def test_unsolicited_assistance_and_duplicate_focus_are_rejected(self):
        self.decide.return_value={"action":"stop","x":0,"y":0},{"declined":True}
        for query in ("assist unsolicited","assist mismatched","assist replay"):
            with browser.session(check=Mock(),on_gate=self.gate,on_vision=self.vision):
                self.assertEqual(discovery.market("Taobao",query)["reason"],"unexpected_response")
        self.assertEqual(self.decide.call_count,2)

    def test_three_ordered_retry_events_bounded_allowance_and_human_wait(self):
        clock = [0]
        def progress(row,reason):
            if reason=="cua_handoff":
                clock[0] += browser._TIMEOUT + 1
        with patch.object(browser,"monotonic",side_effect=lambda:clock[0]), \
                browser.session(check=Mock(),on_gate=self.gate):
            self.gate.side_effect=progress
            self.assertEqual(discovery.market("Taobao","retries")["status"],"ok")
            self.assertEqual([call.args[1] for call in self.gate.call_args_list],
                             ["cua_retry_1","cua_retry_2","cua_retry_3","cua_handoff"])
            self.decide.assert_not_called()
            self.assertEqual(discovery.market("JD","retries images")["status"],"ok")
            self.assertEqual(self.decide.call_count,5)
            self.assertEqual(discovery.market("JD","visual loop")["reason"],"cua_stopped")
            self.assertEqual(self.decide.call_count,9)

    def test_retry_and_handoff_cannot_be_forged_or_bypass_limits(self):
        for query in ("retries missing","retries excess","handoff"):
            with self.subTest(query=query),browser.session(check=Mock(),on_gate=self.gate):
                self.assertEqual(discovery.market("JD",query)["reason"],"unexpected_response")
        with patch.dict("os.environ",{"ZHIZAO_TAOBAO_MODE":"direct"}), \
                browser.session(check=Mock(),on_gate=self.gate):
            self.assertEqual(discovery.market("Taobao","retries")["reason"],"unexpected_response")
        self.decide.assert_not_called()

    def test_quota_disables_visual_decisions_across_platforms(self):
        for response in (browser.QuotaUnavailable("private"),(CLICK,{"quota_before":30})):
            self.decide.reset_mock()
            self.decide.side_effect = [response]
            with browser.session(check=Mock(), on_gate=self.gate, on_vision=self.vision):
                for site in ("Taobao","JD","Taobao"):
                    self.assertEqual(discovery.market(site,"visual quota")["reason"],"cua_unavailable")
                self.assertEqual(self.vision.call_args.args[2]["status"],"quota_unavailable")
            self.decide.assert_called_once()

    def test_cancel_during_decision_closes_before_any_click(self):
        entered, release = Event(), Event()
        def wait_for_cancel(*_):
            entered.set()
            release.wait(3)
            return CLICK,{}
        def check():
            if entered.is_set():
                raise InterruptedError
        self.decide.side_effect = wait_for_cancel
        try:
            with self.assertRaises(InterruptedError), browser.session(check=check, on_gate=self.gate) as session:
                discovery.market("JD","visual cancel")
        finally:
            release.set()
        self.assertEqual(session.process.poll(),0)
        self.assertIsNone(browser.current())

    def test_lazy_reuse_manual_gate_and_product_read(self):
        with browser.session(check=Mock(), on_gate=self.gate) as session:
            self.assertIs(browser.current(), session)
            self.start.assert_not_called()
            first = discovery.market("JD", "旋钮 6V")
            self.gate.assert_called_once_with({"platform":"JD","query":"旋钮 6V","discovery":True},
                                              "sign_in_requested")
            self.assertEqual(first["status"], "ok")
            self.assertFalse(first["results"][0]["selectedSkuVerified"])
            second = discovery.market("Taobao", "轴套")
            url = "https://item.taobao.com/item.htm?id=88"
            self.assertEqual(second["results"][0]["url"], url)
            detail = discovery.market("Taobao", url=url)
            self.assertEqual(detail["results"][0]["options"], ["红色"])
            self.assertNotIn("private", json.dumps([first, second, detail]))
            self.start.assert_called_once()
        self.assertIsNone(browser.current())
        self.assertEqual(session.process.poll(), 0)
        self.assertFalse(session.reader.is_alive())

    def test_cancel_while_waiting_closes_helper_and_resets_context(self):
        class Cancel(Exception):
            pass
        def check():
            if self.gate.called:
                raise Cancel
        with self.assertRaises(Cancel):
            with browser.session(check=check, on_gate=self.gate) as session:
                discovery.market("JD", "wait")
        self.assertEqual(self.gate.call_args.args[1], "site_challenge")
        self.assertIsNone(browser.current())
        self.assertEqual(session.process.poll(), 0)
        self.assertFalse(session.reader.is_alive())

    def test_unresolved_gate_never_supplies_candidates(self):
        with browser.session(check=Mock(), on_gate=self.gate):
            result = discovery.market("JD", "gate")
            self.assertEqual(result, {"status":"blocked", "reason":"sign_in_requested","results":[]})
            self.assertEqual(discovery.market("Taobao", "齿轮")["status"], "ok")
            self.start.assert_called_once()

    def test_taobao_cua_waits_past_normal_deadline_only_after_handoff(self):
        for mode,expected in (("cua","sign_in_requested"),("direct","timeout")):
            clock = [0]
            def handoff(row,reason):
                self.assertEqual(reason,"sign_in_requested")
                clock[0] += browser._TIMEOUT + 1
            with self.subTest(mode=mode), patch.dict("os.environ",{"ZHIZAO_TAOBAO_MODE":mode}), \
                    patch.object(browser,"monotonic",side_effect=lambda:clock[0]), \
                    browser.session(check=Mock(),on_gate=handoff):
                result = discovery.market("Taobao","gate")
                self.assertEqual(result["reason"],expected)
                self.assertFalse(result["results"])
        self.decide.assert_not_called()

    def test_malformed_cross_query_and_dead_child_fail_closed(self):
        for query, reason in (("invalid","unexpected_response"), ("mixed","unexpected_response"),
                              ("exit","browser_unavailable")):
            with self.subTest(query=query), browser.session(check=Mock(),on_gate=self.gate):
                result = discovery.market("JD", query)
                self.assertEqual(result["reason"], reason)
                self.assertFalse(result["results"])
                self.assertEqual(discovery.market("JD", "轴套")["reason"], "browser_unavailable")
        self.assertEqual(self.start.call_count, 3)

    def test_timeout_and_no_node(self):
        with patch.object(browser, "_TIMEOUT", 0), browser.session(check=Mock(),on_gate=self.gate):
            self.assertEqual(discovery.market("JD", "wait")["reason"], "timeout")
        self.start.side_effect = FileNotFoundError
        with browser.session(check=Mock(),on_gate=self.gate):
            self.assertEqual(discovery.market("JD", "端子")["reason"], "browser_unavailable")

    @patch.object(discovery.shutil, "which", return_value="node")
    @patch.object(discovery.subprocess, "run")
    def test_amazon_one_shot_standalone_domestic_uses_session(self, run, _):
        run.return_value.stdout = b'[{"platform":"Amazon","status":"no_results"}]'
        with browser.session(check=Mock(), on_gate=self.gate):
            self.assertEqual(discovery.market("Amazon", "washer")["status"], "no_match")
        self.assertEqual(discovery.market("JD", "垫圈")["status"], "ok")
        self.assertEqual(discovery.market("Taobao", "visual search")["status"], "ok")
        self.assertEqual(run.call_count, 1)
        self.assertEqual(self.start.call_count,2)
        self.assertEqual(self.decide.call_count,2)
        self.assertIsNone(browser.current())


if __name__ == "__main__":
    unittest.main()
