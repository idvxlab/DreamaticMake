"""Exercise the real localhost transport. No browser, user project or remote model."""
from base64 import b64decode
from copy import deepcopy
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import re
from threading import Event, Thread
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import Mock, patch

from test_m2_visual_agent import FRAME, REQUEST, SCOPE, choice
from test_supervised_visual import live, screen
from tools import visual_loopback as bridge
from zhizao.m2_visual_agent import VisualTask


def task_for(decide):
    task = VisualTask(scope=SCOPE, query=REQUEST, constraints=["供电 5 V"], decide=decide)
    task._source = dict(environment="JD", simulated=False, part="actuator", revision=1)
    return task


def table_for_read():
    label = "微型 12V 直流电机"
    return dict(link="https://item.jd.com/12345678901.html", title="两款可选 " + label,
                options=[label,"微型 24V 直流电机"], selected=label,
                sections=[dict(heading=h, lines=["工作电压："+h, "电流：300mA"]) for h in ("12V","24V")])


class Transport:
    def req(self, path, body=None, *, method="POST", code=200, **headers):
        client = HTTPConnection("127.0.0.1", self.port, timeout=3)
        if method != "GET":
            headers = {"Origin":bridge.ORIGIN, "Content-Type":"application/json", **headers}
        if self.key and path != "/pair":
            headers.setdefault("Authorization", "Bearer " + self.key)
        try:
            client.request(method, path, body=body if isinstance(body, bytes) or body is None else json.dumps(body),
                           headers={k:v for k,v in headers.items() if v is not None})
            r = client.getresponse()
            data = r.read().decode()
            self.assertEqual(r.status, code, path)
            self.assertEqual(r.getheader("Cache-Control"), "no-store")
            self.assertEqual(r.getheader("X-Frame-Options"), "DENY")
            self.assertIn("default-src 'none'", r.getheader("Content-Security-Policy"))
            return data if method == "GET" else json.loads(data)
        finally:
            client.close()

    def nonce(self):
        start = self.req("/start", method="GET")
        self.assertNotIn("<script", start)
        self.assertIn("智造 · 只读选型", start)
        self.assertIn("visual-extension", start)
        found = re.findall('<meta name="zhizao-pair" content="([A-Za-z0-9_-]{43})">', start)
        self.assertEqual(len(found), 1)
        return found[0]

    def pair(self, nonce=None):
        reply = self.req("/pair", {"nonce":nonce or self.nonce()})
        self.assertEqual(set(reply), {"key","query"})
        self.assertEqual(reply["query"], REQUEST)
        self.key = reply["key"]
        self.assertRegex(self.key, "^[a-zA-Z0-9_-]{43}$")

    def finish(self, result):
        until = monotonic() + 2
        while result.get("status") == "pending" and monotonic() < until:
            sleep(.01)
            result = self.req("/poll", {})
        self.assertNotEqual(result["status"], "pending")
        return result

    def read_section(self, table):
        proposal=self.finish(self.req("/step",dict(screen(0),table=table)))
        self.assertEqual(proposal["status"],"proposal")
        self.assertEqual(proposal["command"]["action"],"read_section")
        return dict(serial=1,version=proposal["command"]["version"],result="applied",table=table)

    def challenge(self):
        table=table_for_read()
        ack=self.read_section(table)
        response=self.finish(self.req("/step",ack))
        self.assertEqual(response.pop("status"),"confirm")
        self.assertEqual(response["serial"],1)
        self.assertEqual(response["version"],ack["version"])
        self.assertRegex(response["nonce"],"^[a-zA-Z0-9_-]{43}$")
        self.assertRegex(response["frame_sha256"],"^[a-f0-9]{64}$")
        self.assertNotIn(response["nonce"],str(self.logs.call_args_list))
        return dict(response,table=table)


class ExtensionHTTP(Transport, TestCase):
    def setUp(self):
        self.key = None
        self.decide = Mock(return_value=(choice("click", x=33, y=14), {}))
        self.task = task_for(self.decide)
        self.review = live.Review(self.task, timeout=3)
        self.logs = self.enterContext(patch.object(live, "log"))
        self.server = self.enterContext(bridge.Loopback(("127.0.0.1",0), bridge.Handler))
        self.port = self.server.server_port
        self.session = self.server.session = bridge.Session(self.task, self.review, wait=.02)
        thread = Thread(target=self.server.serve_forever, args=(.01,), daemon=True)
        thread.start()
        self.addCleanup(self.session.close)
        self.addCleanup(thread.join, 1)
        self.addCleanup(self.server.shutdown)

    def test_pause_reports_only_bounded_reasons_without_consuming_a_step(self):
        self.pair()
        deadline=self.session.last
        self.assertEqual(self.req("/check",{}),{"status":"active"})
        self.assertEqual(deadline,self.session.last)
        self.session.report=Mock()
        for reason in ("site_challenge","focus","site_page_error","site_throttled","loading_timeout",
                       "unsupported_layout","action_pending","resumed"):
            self.assertEqual(self.req("/hold",{"reason":reason}),{"status":"noted"})
            self.session.report.assert_called_with(hold=reason)
        for packet in ({"reason":"用户输入的文字"},{"reason":"focus","extra":"hidden"},{"reason":[]},{}):
            self.assertEqual(self.session.dispatch("/hold","Bearer "+self.key,packet)[0],400)
        self.assertEqual(self.session.report.call_count,8)
        self.assertEqual(self.review.serial,0)
        self.decide.assert_not_called()

    def test_waiting_is_read_only_bounded_progress_and_cannot_undo_a_hold(self):
        self.pair()
        self.session.report=Mock()
        deadline=self.session.last
        for reason in ("loading","layout","unknown","ready"):
            self.assertEqual(self.req("/waiting",dict(reason=reason)),{"status":"noted"})
            self.session.report.assert_called_with(waiting=reason)
        for packet in ({"reason":"输入框内容"},{"reason":"unknown","query":"other"},{"reason":[]}):
            self.req("/waiting",packet,code=400)
        self.assertEqual(self.session.hold_epoch,0)
        self.req("/hold",dict(reason="site_throttled"))
        self.req("/waiting",dict(reason="ready"))
        self.session.report.assert_called_with(hold="site_throttled")
        self.assertEqual(self.session.report.call_count,5)
        self.assertEqual(self.session.last,deadline)
        self.assertTrue(self.session.held)
        self.assertEqual(self.review.serial,0)
        self.decide.assert_not_called()

    def test_model_wait_is_distinct_from_lost_polls_and_never_resubmits(self):
        self.pair()
        self.session.report=Mock()
        self.decide.side_effect=lambda *_: (sleep(.12), (choice("click",x=33,y=14),{}))[1]
        packet=self.req("/step",screen(0))
        self.assertEqual(packet["status"],"pending")
        self.session.report.assert_called_once_with(waiting="deciding")
        self.session.check_polling()
        self.assertEqual(self.session.report.call_count,1)
        self.session.last-=21
        deadline=self.session.last
        self.session.check_polling()
        self.session.check_polling()
        self.assertEqual(self.session.last,deadline)
        self.session.report.assert_called_with(waiting="poll_gap")
        self.assertEqual(self.session.report.call_count,2)
        self.req("/step",screen(0),code=409)
        self.req("/waiting",dict(reason="poll_restored"),code=400)
        self.assertTrue(self.session.poll_gap)
        self.assertEqual(self.finish(packet)["status"],"proposal")
        self.session.report.assert_called_with(waiting="poll_restored")
        self.assertEqual(self.session.report.call_count,3)
        self.assertFalse(self.session.poll_gap)
        self.decide.assert_called_once()

    def test_only_navigated_start_and_single_bound_extension_pair(self):
        for headers in ({"Origin":"https://example.org"}, {"Host":"evil.test"},
                        {"Sec-Fetch-Site":"cross-site"}, {"Sec-Fetch-Dest":"iframe"}):
            self.req("/start", method="GET", code=403, **headers)
        self.req("/start?ticket=abc", method="GET", code=403)
        nonce = self.nonce()
        for headers in ({"Origin":None}, {"Origin":"null"}, {"Origin":"chrome-extension://different"},
                        {"Content-Type":"text/plain"}, {"Host":"127.0.0.1:1"}, {"Authorization":"Bearer a"}):
            self.req("/pair", {"nonce":nonce}, code=403, **headers)
        self.req("/pair", {"nonce":nonce + "a"}, code=403)
        self.req("/pair", {"nonce":nonce, "query":"different"}, code=403)
        self.req("/pair", {"nonce":"非 ASCII"}, code=403)
        self.req("/pair", b'{"nonce":"A","nonce":"B"}', code=400)
        self.req("/pair", method="OPTIONS", **{"Access-Control-Request-Method":"POST"})
        self.req("/pair", method="OPTIONS", Origin="https://example.org", code=403,
                 **{"Access-Control-Request-Method":"POST"})
        self.req("/step", screen(0), code=403)
        self.pair(nonce)
        self.assertNotEqual(nonce, self.key)
        self.req("/pair", {"nonce":nonce}, code=403)
        self.req("/start", method="GET", code=403)
        for path in ("/step", "/poll", "/stop"):
            for headers in ({"Authorization":None}, {"Authorization":"Bearer wrong"}, {"Origin":None},
                            {"Origin":"https://example.org"}):
                self.req(path, {}, code=403, **headers)
        self.assertFalse(self.review.cancelled.is_set())
        self.decide.assert_not_called()
        self.assertNotIn(nonce, str(self.logs.call_args_list))
        self.assertNotIn(self.key, str(self.logs.call_args_list))

    def test_observation_receipt_and_gate_use_original_protocol(self):
        self.pair()
        self.req("/poll", {}, code=409)
        self.req("/step", dict(screen(0), public=False), code=400)
        self.req("/step", dict(screen(0), serial=True), code=400)
        self.req("/step", dict(screen(0), query="other"), code=400)
        proposal = self.finish(self.req("/step", screen(0)))
        self.assertEqual((proposal["status"], proposal["serial"]), ("proposal",1))
        self.assertEqual(proposal["command"]["x"], 33)
        self.req("/step", screen(0), code=400)
        ack = {"serial":1,"version":proposal["command"]["version"],"result":"applied"}
        self.req("/step", dict(ack, version="wrong"), code=400)
        self.assertEqual(self.finish(self.req("/step", ack)),
                         {"status":"observed","result":"applied","serial":1})
        self.req("/step", ack, code=400)
        self.req("/step", {"gate":"private","serial":1,"png":FRAME["png"]}, code=400)
        handoff = self.finish(self.req("/step", {"gate":"private","serial":1}))
        self.assertEqual((handoff["status"], handoff["serial"]), ("waiting_user",2))
        self.assertTrue(self.session.finished)
        self.decide.assert_called_once()
        self.assertNotIn(FRAME["png"], str(self.logs.call_args_list))
        self.assertNotIn(ack["version"], str(self.logs.call_args_list))

    def start_capture(self):
        self.decide.return_value=choice("read_section",variant="12V"),{}
        self.confirm=Mock(return_value=True)
        self.session.confirm=self.confirm
        self.assertIn("供工程复查",self.req("/start",method="GET"))
        self.pair()

    def test_capture_is_opt_in_and_a_bearer_alone_cannot_commit(self):
        self.decide.return_value=choice("read_section",variant="12V"),{}
        self.assertIn("不写入采购单",self.req("/start",method="GET"))
        self.pair()
        self.req("/confirm",{},code=409)
        ack=self.read_section(table_for_read())
        self.assertEqual(self.finish(self.req("/step",ack))["status"],"candidate")
        self.assertFalse(self.session.retained)

    def test_confirm_one_use_only_after_successful_readback(self):
        self.start_capture()
        self.req("/confirm",{},code=409)
        packet=self.challenge()
        self.req("/confirm",packet,code=403,Authorization="Bearer wrong")
        self.req("/step",screen(1),code=409)
        self.req("/poll",{},code=409)
        self.confirm.assert_not_called()
        self.assertIsNone(self.session.delivered)
        self.assertEqual(self.req("/confirm",packet),dict(status="candidate",serial=1,retained=True))
        self.req("/confirm",packet,code=400)
        self.confirm.assert_called_once_with()
        self.assertEqual(self.session.delivered,packet["frame_sha256"])
        self.assertTrue(self.session.retained)

    def test_confirmation_rejects_changes_even_to_an_unselected_row(self):
        self.start_capture()
        packet=self.challenge()
        changed=deepcopy(packet)
        changed["table"]["sections"][1]["lines"][1]="电流：200mA"
        self.req("/confirm",changed,code=409)
        self.req("/confirm",packet,code=400)
        self.confirm.assert_not_called()

    def test_hold_before_confirm_including_resume_revokes_old_result(self):
        self.start_capture()
        ack=self.read_section(table_for_read())
        self.req("/hold",dict(reason="focus"))
        self.req("/hold",dict(reason="resumed"))
        self.assertEqual(self.finish(self.req("/step",ack))["status"],"stale_scope")
        self.confirm.assert_not_called()
        self.assertIsNone(self.session.delivered)

    def test_hold_after_challenge_rejects_confirmation(self):
        self.start_capture()
        packet=self.challenge()
        self.req("/hold",dict(reason="site_challenge"))
        self.req("/confirm",packet,code=400)
        self.confirm.assert_not_called()

    def test_stopped_confirmation_cannot_publish(self):
        self.start_capture()
        packet=self.challenge()
        self.req("/stop",{})
        self.req("/confirm",packet,code=400)
        self.confirm.assert_not_called()

    def test_confirmation_has_separate_short_deadline(self):
        self.start_capture()
        packet=self.challenge()
        self.assertLessEqual(self.session.end-monotonic(),15)
        self.session.end=monotonic()-1
        self.req("/confirm",packet,code=400)
        self.confirm.assert_not_called()

    def test_confirmation_revalidates_project(self):
        self.start_capture()
        packet=self.challenge()
        self.task.check=Mock(side_effect=ValueError("draft changed"))
        self.req("/confirm",packet,code=409)
        self.task.check.assert_called_once()
        self.confirm.assert_not_called()

    def test_terminal_confirmation_is_bound_to_session_serial_and_observation(self):
        # Each malformed confirmation consumes the authorization; reset the
        # test session for each example without creating a second HTTP listener.
        for change in (dict(serial=True),dict(serial=2),dict(nonce="n"*43),dict(version="old"),
                       dict(frame_sha256="z"*64),dict(external="other"),dict(table=None)):
            with self.subTest(key=next(iter(change))):
                self.session.close()
                self.key=None
                self.task=task_for(self.decide)
                self.review=live.Review(self.task,timeout=3)
                self.session=self.server.session=bridge.Session(self.task,self.review,wait=.02)
                self.addCleanup(self.session.close)
                self.start_capture()
                packet=self.challenge()
                self.req("/confirm",dict(packet,**change),code=409)
                self.req("/confirm",packet,code=400)
                self.confirm.assert_not_called()
                self.assertFalse(self.session.retained)

    def slow(self):
        self.release = Event()
        self.addCleanup(self.release.set)
        def delayed(request, png):
            self.release.wait(timeout=3)
            return choice("input_query", x=12, y=8), {}
        self.decide.side_effect = delayed
        self.pair()
        self.assertEqual(self.req("/step", screen(0)), {"status":"pending"})

    def test_slow_step_is_never_reissued_or_replayed(self):
        self.slow()
        self.req("/step", screen(0), code=409)
        self.req("/poll", screen(0), code=400)
        self.assertEqual(self.req("/poll", {}), {"status":"pending"})
        self.release.set()
        proposal = self.finish(self.req("/poll", {}))
        self.assertEqual(proposal["command"]["query"], REQUEST)
        self.req("/poll", {}, code=409)
        self.decide.assert_called_once()

    def test_large_misrouted_control_body_is_discarded_before_reply(self):
        self.pair()
        for route in ("/poll","/waiting","/stop"):
            self.req(route,b" "*65536,code=400)
        self.assertEqual(self.req("/check",{}),{"status":"active"})
        self.assertEqual(self.review.serial,0)
        self.decide.assert_not_called()

    def test_cancellation_while_model_runs_releases_no_command(self):
        self.slow()
        self.req("/stop", {"some":"input"}, code=400)
        self.assertEqual(self.req("/stop", {}), {"status":"stopped"})
        self.release.set()
        self.session.worker.join(timeout=1)
        self.assertFalse(self.session.worker.is_alive())
        self.req("/poll", {}, code=400)
        self.assertNotIn("command", self.review.outcome)
        self.assertEqual(self.review.outcome["status"], "interrupted")

    def test_scope_is_rechecked_when_queued_command_leaves(self):
        self.slow()
        self.release.set()
        deadline = monotonic() + 1
        while self.review.outbox.empty() and monotonic() < deadline:
            sleep(.005)
        self.assertFalse(self.review.outbox.empty())
        self.task.check = Mock(side_effect=ValueError("draft changed"))
        self.assertEqual(self.req("/poll", {}), {"status":"stale_scope", "serial":1})
        self.assertTrue(self.session.finished)

    def test_fresh_observation_on_stale_scope_aborts_before_model(self):
        self.pair()
        self.task.check = Mock(side_effect=ValueError("sheet changed"))
        self.assertEqual(self.req("/step", screen(0)), {"status":"stale_scope", "serial":1})
        self.decide.assert_not_called()

    def test_a_proposal_cannot_cross_the_absolute_deadline(self):
        self.slow()
        self.release.set()
        deadline = monotonic() + 1
        while self.review.outbox.empty() and monotonic() < deadline:
            sleep(.005)
        self.assertFalse(self.review.outbox.empty())
        def expire():
            self.session.end = monotonic() - 1
        self.task.check = expire
        self.assertEqual(self.req("/poll", {}), {"status":"interrupted", "serial":1, "reason":"expired"})
        self.assertTrue(self.session.finished)

    def test_expiry_and_non_jd_tasks(self):
        self.task._source["environment"] = "Taobao"
        with self.assertRaises(ValueError):
            bridge.Session(self.task, self.review)
        self.task._source.update(environment="JD", simulated=True)
        with self.assertRaises(ValueError):
            bridge.Session(self.task, self.review)
        self.session.last = monotonic() - 361
        self.assertTrue(self.session.expired())
        self.session.last = monotonic()
        self.session.end = self.session.last - 1
        self.req("/start", method="GET", code=403)
        self.req("/pair", {"nonce":self.session.nonce}, code=400)
        self.decide.assert_not_called()


class ExtensionLifecycle(Transport, TestCase):
    def test_only_true_callback_logs_retention_even_when_generation_advanced(self):
        for kept in (False, True):
            with self.subTest(kept=kept):
                started=Event()
                self.key=None
                def launch(port):
                    self.port=port
                    started.set()
                task=task_for(lambda *_:(choice("read_section",variant="12V"),{}))
                def confirm():
                    if kept:
                        task.check=Mock(side_effect=ValueError("generation advanced by write"))
                    return kept
                self.logs=Mock()
                with patch.object(bridge,"_launch",side_effect=launch),patch.object(live,"log",self.logs):
                    server=Thread(target=bridge.serve_extension,args=(task,live.Review(task),self.logs),
                                  kwargs={"confirm":confirm},daemon=True)
                    server.start()
                    self.assertTrue(started.wait(1))
                    self.pair()
                    packet=self.challenge()
                    self.assertIs(self.req("/confirm",packet)["retained"],kept)
                    server.join(timeout=1)
                    self.assertFalse(server.is_alive())
                events=[c.kwargs for c in self.logs.call_args_list if c.kwargs.get("extension")]
                self.assertEqual([e["extension"] for e in events],["delivered"]+(["retained"] if kept else []))
                self.assertTrue(all(e["frame_sha256"]==packet["frame_sha256"] for e in events))
                self.assertNotIn(packet["nonce"],str(self.logs.call_args_list))

    def test_packaged_extension_is_the_single_authorized_origin(self):
        path = Path(__file__).resolve().parents[1]/"tools"/"visual-extension"/"manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        key = b64decode(manifest["key"], validate=True)
        suffix = "".join("abcdefghijklmnop"[int(n,16)] for n in sha256(key).hexdigest()[:32])
        self.assertEqual(bridge.ORIGIN, "chrome-extension://" + suffix)

    def test_launcher_uses_dedicated_policy_without_passing_pair_credentials(self):
        with patch.object(bridge.subprocess, "run") as run:
            bridge._launch(40321)
        args, = run.call_args.args
        self.assertEqual(args[:2], ["node","-e"])
        self.assertIn("openVisualStart", args[2])
        self.assertNotIn("http", args[2])
        self.assertEqual(args[3:], ["40321"])
        self.assertFalse(run.call_args.kwargs.get("shell"))

    def test_final_result_is_polled_even_after_model_exits(self):
        started, release = Event(), Event()
        self.key = None
        def launch(port):
            self.port = port
            started.set()
        def decide(request, image):
            release.wait(timeout=3)
            return choice("stop"), {}
        task = task_for(decide)
        review = live.Review(task, timeout=2)
        logs = self.enterContext(patch.object(live,"log"))
        self.enterContext(patch.object(bridge,"_launch",side_effect=launch))
        server = Thread(target=bridge.serve_extension, args=(task, review, logs), daemon=True)
        server.start()
        self.addCleanup(release.set)
        self.assertTrue(started.wait(1))
        self.pair()
        self.assertEqual(self.req("/step", screen(0)), {"status":"pending"})
        release.set()
        until = monotonic() + 1
        while not review.done and monotonic() < until:
            sleep(.005)
        self.assertTrue(review.done)
        self.assertTrue(server.is_alive())
        self.assertEqual(self.req("/poll", {})["status"], "incomplete")
        server.join(timeout=1)
        self.assertFalse(server.is_alive())
        self.assertNotIn(self.key, str(logs.call_args_list))
        self.assertNotIn(FRAME["png"], str(logs.call_args_list))
