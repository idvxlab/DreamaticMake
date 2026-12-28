"""Contradictions between a two-sided return request and an oscillation endpoint."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from test_integrated_build import proposal
from zhizao import m1, m1_integration, m1_motion_intent as intent


class ReturnPath(TestCase):
    def test_two_sides_only_and_later_user_changes(self):
        for text in ("按钮触发，先转向左侧，再向右转，最后回到正中停住",
                     "按一下，先左再右最后回中","先右边、再左边。最后回到中间。",
                     "转头向左看，再向右看。\n最后，回正。",
                     "先向右，再向左，最后回正","上下摆动两次回到中位"):
            self.assertTrue(intent.requested(dict(requests=[text])),text)
        for text in ("按钮向左移，按下后回中","放在左边，右侧按钮按一下后回正",
                     "让头左右摆动。脚上的箭头回到中间。","先左再右。不要回中。",
                     "先往右转，再往右转，然后回中","左右摆动停在一端","左右摆动，不必回中"):
            self.assertFalse(intent.requested(dict(requests=[text])),text)
        self.assertTrue(intent.requested(dict(requests=["外壳改蓝"],prior_two_sided_return=True)))
        self.assertFalse(intent.requested(dict(requests=["左右摆动，不要回中"],prior_two_sided_return=True)))
        work={"requests":["调整造型"],"revision":2}
        before=m1_integration.snapshot(work)
        work["prior_two_sided_return"]=True
        self.assertNotEqual(before,m1_integration.snapshot(work))

    def test_neutral_can_be_off_center_but_never_at_an_extreme(self):
        joint=dict(kind="rotate",parts=["carrier","load"],range=[80,-10],cycles=2,law="sine",phase=.1)
        fw=dict(enable=dict(mode="once_low"),outputs=[dict(kind="servo",joint=0,pin=0)])
        report=dict(design=dict(motion=dict(joints=[joint])),systems=dict(firmware=fw))
        for phase in (-1,-.5,0,.5,1):
            joint["phase"]=phase
            self.assertEqual(intent.check(report)["parts"],joint["parts"])
        for phase in (.1,-.25,.25,.75):
            joint["phase"]=phase
            self.assertIsNone(intent.check(report))
        fw["virtual_io"]=dict(status="pass",channels=[dict(pin=0,min_us=1200,max_us=1800,start_us=1500,home_us=1200)])
        self.assertIn("脉宽",intent.check(report)["summary"])
        fw["virtual_io"]["channels"][0]["home_us"]=1500
        self.assertIsNone(intent.check(report))
        joint["phase"]=0
        report["design"]["motion"]["joints"].append(deepcopy(joint))
        self.assertIsNone(intent.check(report))

    def test_publication_only_flags_direct_substitution_or_controller_code(self):
        for text in ("正式动作请使用前面单独给出的 alternate_center.py 参考源码。",
                     "请烧录 other.mpy。","from machine import PWM\np=PWM(pin)"):
            self.assertTrue(intent.alternative_program(text),text)
        for text in ("请使用 main.py。","请使用 calibration/GPIO14/main.py 校准。",
                     "不要在正式运行时改用 other.py。","可对照旧版本 old.py 了解差异。",
                     "请使用 main.mpy","import machine\nprint(machine.freq())"):
            self.assertFalse(intent.alternative_program(text),text)

    def test_shortcut_is_rejected_then_the_rebuilt_firmware_and_viewer_agree(self):
        root=Path(self.enterContext(TemporaryDirectory()))/"rig"
        first=proposal()
        updated=deepcopy(first)
        updated["motion"]["joints"][0].update(phase=-.25,range=[-10,10])
        done=dict(action="publish",message="复核装配")
        decisions=iter([first,done,updated,dict(action="publish",message="正式动作请使用 backup.py。"),done])
        seen=[]
        def planner(ctx):
            seen.append(ctx["coordination"])
            return next(decisions),{}
        out=m1.execute(root,"ask","离线做个桌面摆件，按一下按钮左右摆动三次再回到中位",planner=planner)
        self.assertIn("two_sided_return",seen[0])
        self.assertIn("motion/two_sided_return",str(seen[1]["design_tasks"]))
        self.assertTrue(any("行程端点" in gap for gap in seen[1]["gaps"]))
        self.assertEqual(out["status"],"published",out["message"])
        self.assertEqual(out["metrics"]["builds"],2)
        self.assertEqual(len(seen),5)
        self.assertNotIn("backup.py",out["message"])
        result=root/out["active"]
        scope=json.loads((result/"integration.json").read_bytes())
        self.assertTrue(scope["two_sided_return"])
        self.assertFalse(scope["gaps"])
        work=json.loads((result/"workshop.json").read_bytes())
        self.assertEqual(work["trigger"]["cycles"],3)
        signal=work["firmware"]["virtual_io"]["channels"][0]
        self.assertEqual(signal["start_us"],signal["home_us"])
        self.assertTrue(signal["min_us"]<signal["home_us"]<signal["max_us"])
