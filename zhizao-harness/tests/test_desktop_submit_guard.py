"""Native search submission replay. No browser, desktop input or model."""
from dataclasses import replace
import os
from unittest import TestCase
from unittest.mock import patch

import test_desktop_selection as shop
from desktop_native import Hold


class SubmitGuard(TestCase):
    def fixture(self,site="Taobao",reason="obscured"):
        f=shop.DesktopSelection.attached_script(site)
        f.probes=[]
        f.attempts=[]
        observe,deliver=f.observe,f.deliver
        def read():
            if f.attempts and f.view=="home":
                f.probes.append(f.now)
                f.check()
                f.guard()
                return f.last
            return observe()
        def guarded(view,action,**kwargs):
            if action=="click" and kwargs.get("target")==f.submit:
                f.attempts.append((kwargs["point"],kwargs["edit"]))
                if len(f.attempts)==1:
                    raise Hold(reason)
            return deliver(view,action,**kwargs)
        f.observe=read
        f.deliver=guarded
        return f

    def test_only_two_consecutive_hits_resume_without_handoff_or_retyping(self):
        for site in ("JD","Taobao"):
            with self.subTest(site=site),patch.dict(os.environ,ZHIZAO_DESKTOP_NO_HANDOFF="1"):
                f=self.fixture(site)
                hit=f.hit
                def probe(node,point):
                    if node==f.submit and len(f.probes)==1:
                        raise Hold("obscured")
                    return hit(node,point)
                f.hit=probe
                f.runner.search()
                self.assertEqual(len(f.probes),3)
                self.assertLess(f.probes[-1]-f.probes[0],.5)
                self.assertEqual(f.actions,["focus","type","submit"])
                self.assertEqual(f.attempts,[(f.submit.center,(f.field.box,shop.QUERY))]*2)
                self.assertEqual(f.stages[-3:],["submit","submit_settling","search_sent"])
                self.assertEqual(f.runner.tried,[shop.QUERY])
                self.assertFalse(any(e["type"]=="handoff" for e in f.events))

    def test_persistent_or_flickering_cover_preserves_the_original_handoff(self):
        for intermittent in (True,False):
            with self.subTest(intermittent=intermittent),patch.dict(os.environ,ZHIZAO_DESKTOP_NO_HANDOFF="0"):
                f=self.fixture()
                hit=f.hit
                f.hit=lambda node,point: (intermittent and len(f.probes)%2==1
                                            if node==f.submit else hit(node,point))
                def emit(event):
                    f.events.append(event)
                    if event["type"]=="handoff":
                        f.cancel=True
                f.runner.emit=emit
                with self.assertRaisesRegex(Hold,"^cancelled$"):
                    f.runner.search()
                self.assertEqual(f.stages[-2:],["submit_settling","obscured"])
                self.assertEqual(f.events[-1]["type"],"handoff")
                self.assertEqual(len(f.probes),3)
                self.assertEqual(len(f.attempts),1)
                self.assertEqual(f.actions,["focus","type"])

    def test_no_recheck_after_uncertain_dispatch(self):
        for reason in ("input_not_delivered","pointer_moved","pointer_changed","query_changed"):
            with self.subTest(reason=reason):
                f=self.fixture(reason=reason)
                with self.assertRaisesRegex(Hold,"^"+reason+"$"):
                    f.runner.search()
                self.assertEqual(len(f.attempts),1)
                self.assertFalse(f.probes)
                self.assertNotIn("submit_settling",f.stages)

    def test_changed_pair_value_and_platform_or_operator_warning_prevent_submit(self):
        for reason in ("field_changed","field_focus_changed","query_changed","user_input",
                       "focus_changed","cancelled","account_abnormal","verification","signin"):
            with self.subTest(reason=reason),patch.dict(os.environ,ZHIZAO_DESKTOP_NO_HANDOFF="1"):
                f=self.fixture()
                read=f.observe
                def altered():
                    frame=read()
                    if len(f.probes)!=2:
                        return frame
                    box,url,rows=frame
                    if reason=="field_changed":
                        return box,url,[f.field,replace(f.submit,box=(570,180,653,224))]
                    if reason=="field_focus_changed":
                        f.focused=lambda:((10,15,322,52),shop.QUERY)
                    elif reason=="query_changed":
                        f.value="其他检索词"
                    elif reason=="account_abnormal":
                        return box,url,[*rows,shop.row("账号异常")]
                    elif reason=="verification":
                        return box,url,[*rows,shop.row("请完成安全验证")]
                    elif reason=="signin":
                        return box,"https://login.taobao.com/member/login.jhtml",[shop.row("请登录")]
                    else:
                        raise Hold(reason)
                    return frame
                f.observe=altered
                with self.assertRaisesRegex(Hold,"^"+reason+"$"):
                    f.runner.search()
                self.assertEqual(len(f.attempts),1)
                self.assertEqual(f.actions,["focus","type"])
                self.assertFalse(f.runner.submitted)
                self.assertFalse(f.runner.tried)
