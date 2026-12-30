"""A wheel refusal must require a fresh handback, picture and decision."""
from unittest import TestCase

from desktop_navigation import Navigation
from test_desktop_selection import Script, Hold
from zhizao import m2_desktop_views as v


def paused(reason="pointer_moved",reply="review",gate=None):
    f=Script("Taobao",selected=2)
    f.view="specs"
    f.url=f.product+"&skuId=35"
    job=f.runner
    job.attached=True
    job.navigation=Navigation()
    job.header=f.header
    job.variant,job.variants="R8",["R6","R8"]
    job.product,job.sku_key=f.product,v.sku_identity(f.url)
    job.task._desktop_survey=True
    f.resume.set()  # A stale confirmation must not authorize resumption.
    orig=f.deliver
    def deliver(view,op,**kw):
        if op=="scroll" and "refused" not in f.actions:
            f.actions.append("refused")
            raise Hold(reason)
        return orig(view,op,**kw)
    f.deliver=deliver
    def emit(event):
        f.events.append(event)
        if event["stage"]=="user_input":
            assert not f.resume.is_set()
            if gate=="new_sku":
                f.url=f.product+"&skuId=36"
            elif gate=="cancel":
                f.cancel=True
            elif gate:
                f.gates[f.view].append(gate)
            if reply:
                f.resume.set()
    job.emit=emit
    def model(kind,data,image):
        f.calls.append(kind)
        if kind=="navigate_specs":
            return dict(action="scroll" if len(f.calls)==1 else reply),{}
        assert kind=="locate_specs"
        return dict(pages=[]),{}
    job.model=model
    f.survey=lambda:job.survey_specs(lambda s:job._public_specs(s)[0])
    return f


class PointerPause(TestCase):
    def test_no_replay_after_manual_handback(self):
        for reason in ("pointer_moved","pointer_changed"):
            f=paused(reason)
            self.assertEqual(f.survey(),([],""))
            self.assertEqual(f.calls,["navigate_specs","navigate_specs","locate_specs"])
            self.assertEqual(f.actions,["refused"])
            self.assertEqual(f.stages.count("reobserve_specs"),1)
            self.assertEqual(len(f.runner.page_reads),1)

    def test_hold_until_real_handback_or_stop(self):
        for gate,expected in (("new_sku","different_variant"),("账号异常","account_abnormal"),
                              ("cancel","cancelled"),(None,"timeout")):
            f=paused(reply="review" if gate else None,gate=gate)
            with self.assertRaisesRegex(Hold,expected):
                f.survey()
            self.assertEqual(f.actions,["refused"])
            self.assertNotIn("reobserve_specs",f.stages)

    def test_no_recovery_for_unknown_dispatches_or_batch(self):
        for reason,batch in (("input_not_delivered",False),("pointer_changed",True)):
            f=paused(reason)
            f.batch=batch
            with self.assertRaisesRegex(Hold,reason):
                f.survey()
            self.assertEqual(f.actions,["refused"])
            self.assertNotIn("reobserve_specs",f.stages)
