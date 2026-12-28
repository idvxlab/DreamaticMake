"""An operator reviews each proposal on the actual window. No OS interaction in these tests."""
from contextlib import redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
from pathlib import Path
from threading import Thread
from unittest import TestCase
from unittest.mock import Mock

from test_m2_visual_agent import FRAME, REQUEST, SCOPE, VARIANT, LINES, choice
from zhizao.m2_visual_agent import VisualTask

spec=spec_from_file_location("visual_review",Path(__file__).resolve().parents[1]/"tools"/"visual-review.py")
live=module_from_spec(spec)
spec.loader.exec_module(live)


def screen(serial):
    return dict(serial=serial,public=True,**{k:FRAME[k] for k in ("width","height","png")})


class ReviewTest(TestCase):
    def start(self,*answers,limit=10):
        self.decide=Mock(side_effect=[(a,{"usage":{"input_tokens":200}}) for a in answers])
        task=VisualTask(scope=SCOPE,query=REQUEST,constraints=["供电 5 V"],limit=limit,decide=self.decide)
        self.runner=live.Review(task,timeout=1)
        self.runner.outbox=live.Queue(maxsize=1)
        self.logs=StringIO()
        self.logctx=redirect_stdout(self.logs)
        self.logctx.__enter__()
        self.addCleanup(self.logctx.__exit__,None,None,None)
        worker=Thread(target=self.runner.run,daemon=True)
        worker.start()
        self.addCleanup(worker.join,2)
        self.send=self.runner.accept

    def test_only_reviewed_public_frames_and_acknowledged_actions(self):
        self.start(choice("input_query",x=48,y=29),choice("click",x=89,y=12))
        for invalid in [dict(screen(0),public=False),dict(screen(0),url="unsafe"),dict(screen(0),serial=True)]:
            with self.assertRaises(ValueError):
                self.send(invalid)
        first=self.send(screen(0))
        self.assertEqual(first["command"]["query"],REQUEST)
        version=first["command"]["version"]
        for bad in (screen(0),screen(1),dict(serial=1,version="other",result="applied"),
                    dict(serial=1,version=version,result="unknown")):
            with self.assertRaises(ValueError):
                self.send(bad)
        self.assertNotIn("applied",self.logs.getvalue())
        self.assertEqual(self.send(dict(serial=1,version=version,result="stale"))["status"],"observed")
        second=self.send(screen(1))
        self.assertNotIn("query",second["command"])
        self.assertEqual(self.decide.call_args.args[0]["previous"][0]["result"],"stale")
        self.send(dict(serial=2,version=second["command"]["version"],result="applied"))
        out=self.send(dict(serial=2,gate="sign_in_requested"))
        self.assertEqual(out["status"],"waiting_user")
        self.assertEqual(out["turns"],2)
        self.assertNotIn(FRAME["png"],self.logs.getvalue())
        self.assertNotIn(version,self.logs.getvalue())

    def test_cannot_acquire_credentials_or_record_unbound_evidence(self):
        self.start(choice("read",variant=VARIANT,quotes=LINES),choice("click","loading"),choice("handoff","verification"))
        self.assertEqual(self.send(screen(0))["reason"],"not_grounded")
        self.assertEqual(self.send(screen(1))["reason"],"held_loading")
        self.assertEqual(self.send(screen(2))["status"],"waiting_user")
        self.assertNotIn(VARIANT,self.logs.getvalue())

    def test_challenge_is_a_metadata_only_handoff(self):
        self.start()
        with self.assertRaises(ValueError):
            self.send(dict(screen(0),gate="site_challenge"))
        self.assertEqual(self.send(dict(serial=0,gate="site_challenge"))["status"],"waiting_user")
        self.decide.assert_not_called()

    def test_last_receipt_reports_final_status(self):
        self.start(choice("click"),limit=1)
        command=self.send(screen(0))["command"]
        out=self.send(dict(serial=1,version=command["version"],result="denied"))
        self.assertEqual(out["reason"],"action_limit")
        self.assertEqual(out["tokens"]["input_tokens"],200)

    def test_grouped_capture_requires_matching_second_observation(self):
        from copy import deepcopy
        label="微型 12V 直流电机"
        table=dict(link="https://item.jd.com/12345678901.html",title="两款可选 "+label,
                   options=[label,"微型 24V 直流电机"],selected=label,
                   sections=[dict(heading=h,lines=["工作电压："+h,"电流：300mA"]) for h in ("12V","24V")])
        pick=choice("read_section",variant="12V")
        self.start(pick,pick)
        self.runner.task._source=dict(environment="JD",simulated=False)
        def read(index):
            reply=self.send(dict(screen(index),table=table))
            self.assertEqual(reply["status"],"proposal",reply)
            self.assertEqual(reply["command"]["heading"],"12V")
            self.assertNotIn("微型",str(self.decide.call_args))
            self.assertTrue(self.decide.call_args.args[0]["section_read"])
            return dict(serial=index+1,version=reply["command"]["version"],result="applied")
        first=read(0)
        with self.assertRaises(ValueError):
            self.send(first)
        changed=deepcopy(table)
        changed["sections"][0]["lines"][1]="电流：500mA"
        self.assertEqual(self.send(dict(first,table=changed))["reason"],"stale")
        out=self.send(dict(read(1),table=table))
        self.assertEqual(out["status"],"candidate")
        self.assertEqual(out["evidence"]["quotes"],table["sections"][0]["lines"])
        self.assertEqual(out["evidence"]["variant"],label)
        self.assertNotIn("24V",str(out["evidence"]))

    def test_section_cannot_contain_model_generated_quotes(self):
        self.start(choice("read_section",variant="12V",quotes=["电流：200mA"]))
        self.assertEqual(self.send(screen(0))["status"],"invalid_action")

    def test_one_format_error_can_be_corrected_with_a_fresh_frame_and_new_receipt(self):
        from test_visual_loopback import table_for_read
        table=table_for_read()
        wrong=choice("read",variant="12V",quotes=["工作电压：12V","电流：901mA"])
        self.start(wrong,choice("read_section",variant="12V"))
        self.runner.task._source=dict(environment="JD")
        rejected=self.send(dict(screen(0),table=table))
        self.assertEqual((rejected["status"],rejected["reason"]),("observe_again","not_grounded"))
        again=self.send(dict(screen(1),table=table))
        self.assertEqual(again["command"]["action"],"read_section")
        request=self.decide.call_args.args[0]
        self.assertEqual(request["capture_mode"],"section")
        self.assertTrue(request["same_public_image"])
        self.assertEqual(request["previous"][0]["result"],"not_grounded")
        receipt=self.send(dict(serial=2,version=again["command"]["version"],result="applied",table=table))
        self.assertEqual(receipt["evidence"]["quotes"],table["sections"][0]["lines"])
        self.assertNotIn("901mA",str([receipt["evidence"],request["previous"]]))

    def test_only_a_single_format_correction(self):
        from test_visual_loopback import table_for_read
        wrong=choice("read_section",variant="12V",quotes=["电压：12V"])
        self.start(wrong,wrong)
        self.runner.task._source=dict(environment="JD")
        for i,status in enumerate(("observe_again","invalid_action")):
            self.assertEqual(self.send(dict(screen(i),table=table_for_read()))["status"],status)

    def test_new_gate_after_format_error_preempts_recovery_without_pixels(self):
        from test_visual_loopback import table_for_read
        self.start(choice("read",variant="12V",quotes=["工作电压：12V"]))
        self.runner.task._source=dict(environment="JD")
        self.assertEqual(self.send(dict(screen(0),table=table_for_read()))["status"],"observe_again")
        self.assertEqual(self.send(dict(serial=1,gate="site_challenge"))["status"],"waiting_user")
        self.decide.assert_called_once()

    def test_no_table_disallows_all_read_actions_and_no_retry_for_sensitive_text(self):
        from test_visual_loopback import table_for_read
        self.start(choice("scroll_down"),choice("read",variant="12V",quotes=["密码 123456"]))
        self.runner.task._source=dict(environment="JD")
        first=self.send(screen(0))
        self.assertEqual(self.decide.call_args.args[0]["capture_mode"],"none")
        self.send(dict(serial=1,version=first["command"]["version"],result="applied"))
        self.assertEqual(self.send(dict(screen(1),table=table_for_read()))["status"],"invalid_action")
        self.assertNotIn("123456",self.logs.getvalue())

    def test_model_schema_exposes_only_available_capture_modes(self):
        from unittest.mock import patch
        from zhizao import m2_visual_agent as agent
        with patch.object(agent.shutil,"which",return_value="fake"),patch.object(agent.codex_backend,"plan_json") as submit:
            for mode,allowed in (("none",set()),("section",{"read_section"}),(None,{"read","read_section"})):
                agent.model(dict(capture_mode=mode),b"")
                choices=submit.call_args.args[3]["properties"]["action"]["enum"]
                self.assertIn("wait",choices)
                self.assertEqual(set(choices)&{"read","read_section"},allowed)
