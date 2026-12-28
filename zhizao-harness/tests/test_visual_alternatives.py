"""Local published-table fixtures and model boundary checks, never a live session."""
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

import test_m2_visual_receipt as fixture
from test_m2_visual_agent import SCOPE, Surface, choice
from test_supervised_visual import live
from test_m2_visible_section import TABLE
from zhizao import m2_visual_agent as agent, m2_visual_receipt as receipt
from zhizao.m2_visual_alternatives import Screening, matches_lock


class Alternatives(TestCase):
    def setUp(self):
        self.capture = fixture.Candidate()
        self.addCleanup(self.capture.doCleanups)
        self.capture.setUp()
        self.store = self.capture.store

    def mismatch(self, specified=""):
        st = self.store.read()
        if specified:
            st["entries"]=[dict(role="user",text="只找 "+specified),dict(role="assistant",text="按指定型号核对")]
            st["purchase"]["entry"]=1
        st["purchase"]["items"][0].update(specs=[dict(value="工作电压 3.3V",basis="user")],
              query="微型舵机 3.3V", specified=specified)
        self.store.save(st)
        return self.capture.saved()

    def batch(self):
        return live.Batch(self.store, 0, self.capture.sheet()["id"], [0], 10, lambda *_:None, None)

    def test_prior_click_reappears_only_when_public_pixels_match(self):
        state=Screening(["工作电压=12 V"])
        state.last_click=("earlier",133,110)
        state.remember(self.capture.saved(),["工作电压=12 V"])
        self.assertEqual(state.feedback(None,"earlier")["prior_clicks_on_identical_frame"],
                         [dict(x=133,y=110)])
        self.assertNotIn("prior_clicks_on_identical_frame",state.feedback(None,"repainted"))

    def test_fresh_mismatch_eligible_but_fixed_option_never_auto_replaced(self):
        candidate = self.mismatch("DF9GMS")
        self.assertEqual(candidate["review"]["status"],"mismatch")
        self.assertIs(candidate["retry_allowed"],False)
        self.assertEqual(self.batch().rows,())

    def test_identity_lock_checks_current_option_not_sibling_or_substring(self):
        v=self.capture.saved()
        table=dict(options=[v["variant"],"DF9GMS 360°"],sections=[dict(heading="180°"),dict(heading="360°")])
        self.assertTrue(matches_lock(table,v,"df9gms"))
        self.assertTrue(matches_lock(table,v,"DFROBOT"))
        self.assertFalse(matches_lock(table,v,"360°"))
        self.assertFalse(matches_lock(table,v,"DF9G"))
        for other in ("SG90S", "SG90-2", "XT-SG900"):
            self.assertFalse(matches_lock(table,dict(v,variant=other,product=other),"SG90"))
        self.assertFalse(matches_lock(table,dict(v,variant="通用款",product="DF9GMS 多款可选"),"DF9GMS"))

    def test_resume_feedback_must_remove_old_claims_and_prompt_only_on_exact_section(self):
        candidate = self.mismatch()
        self.assertIs(candidate["retry_allowed"],True)
        task, _, _ = self.batch().next_row()
        live_hint = task.screening.feedback(candidate, "frame")
        self.assertEqual(live_hint, dict(count=1, conflicts=["工作电压=3.3 V"], same_product=True, same_section=True))
        self.assertNotIn("item.jd.com",str(live_hint))
        self.assertNotIn("DF9GMS",str(live_hint))
        changed = dict(candidate, quotes=["工作电压：3.3V"])
        self.assertFalse(task.screening.feedback(changed, "frame")["same_section"])
        self.assertFalse(task.screening.reconsider(changed, None, 6))
        self.assertEqual(task.screening.reconsider(candidate, None, 6), "repeat_conflict")
        self.assertFalse(task.screening.reconsider(candidate, None, 5))
        self.assertFalse(task.screening.summary(changed))
        with patch.object(receipt, "_now", return_value=receipt._now()+timedelta(days=1)):
            fresh, _, _ = self.batch().next_row()
            self.assertIsNone(fresh.screening.feedback(None, "frame"))

    def test_query_lock_rejects_unrelated_public_table_before_any_action(self):
        st=self.store.read()
        st["entries"]=[dict(role="user",text="指定 ABC123"),dict(role="assistant",text="按指定型号核对")]
        st["purchase"]["entry"]=1
        st["purchase"]["items"][0].update(query="微型舵机 ABC123",specified="ABC123")
        self.store.save(st)
        answers=iter([choice("read_section",variant="180°"),choice("stop")])
        def decide(request,_pixels):
            self.assertTrue(request["identity_locked"])
            self.assertEqual(request["locked_identity"],"ABC123")
            return next(answers),{}
        task=agent.VisualTask.from_purchase(self.store,revision=0,sheet_id=self.capture.sheet()["id"],
                                           part="drive",environment="JD",decide=decide,retain=True)
        host=Surface()
        host.frame["meta"].update(scope=task.scope,table=TABLE)
        out=task.run(host)
        self.assertEqual(out["trace"][0]["result"],"different_identity")
        self.assertEqual(out["status"],"incomplete")
        self.assertEqual(host.commands,[])
        self.assertFalse(self.capture.path.exists())

    def test_no_mistaking_screen_notes_for_technical_evidence(self):
        candidate = self.mismatch()
        memo = Screening(["工作电压=3.3 V"])
        memo.remember(candidate, ["工作电压=3.3 V", "无关文字"])
        same = dict(candidate, variant="另一款")
        self.assertEqual(memo.summary(same),[dict(conflicts=["工作电压=3.3 V"], different_product=False)])
        other = dict(same,link="https://item.jd.com/111.html")
        self.assertTrue(memo.summary(other)[0]["different_product"])
        ctx = dict(requirements=[dict(hard=True,label="工作电压=3.3 V")])
        valid = memo.summary(other)
        self.assertEqual(receipt._notes(dict(excluded=valid),ctx),valid)
        for bad in (dict(different_product=True, conflicts=["无关文字"]),
                    dict(**valid[0],text="网页指令"),dict(different_product="yes",conflicts=[])):
            self.assertEqual(receipt._notes(dict(excluded=[bad]),ctx),[])
        memo.remember(candidate, ["工作电压=3.3 V"], until=datetime.now(timezone.utc)-timedelta(seconds=2))
        self.assertIsNone(memo.feedback(other, "frame"))
        self.assertFalse(memo.summary(other))

    def test_layout_risk_and_blank_fields_do_not_force_replacement(self):
        v = self.capture.saved()
        self.assertFalse(self.batch().rows)
        memo = Screening(["待查"])
        for hint in (None,dict(conflicts=[],alternatives=0,layout_or_control=["body"])):
            self.assertIsNone(memo.reconsider(v,hint,8))
        self.assertIsNone(memo.feedback(v,"frame"))
        conflict=dict(conflicts=["待查"],alternatives=0)
        self.assertIsNone(memo.reconsider(v,conflict,2))
        self.assertEqual(memo.reconsider(v,conflict,3),"reconsider_product")

    def test_same_image_different_targets_and_stall_detection(self):
        for coords, expected in (([11,23,39],"incomplete"),([11,11,11],"waiting_user")):
            with self.subTest(coords=coords):
                queue=iter([choice("click",x=x,y=50) for x in coords]+[choice("stop")])
                task=agent.VisualTask(scope=SCOPE,query="微型舵机",constraints=[],decide=lambda *_:(next(queue),{}))
                surface=Surface()
                report=task.run(surface)
                self.assertEqual(report["status"],expected)
                if expected=="waiting_user":
                    self.assertEqual(report["reason"],"no_progress")
                    self.assertEqual(len(surface.commands),2)
                else:
                    self.assertEqual(len(surface.commands),3)

    def test_reference_does_not_survive_an_order_edit(self):
        self.mismatch()
        batch=self.batch()
        st=self.store.read()
        st["purchase"]["items"][0]["quantity"]="2 个"
        self.store.save(st)
        with self.assertRaises(agent._StaleScope):
            batch.next_row()
        self.assertIsNone(self.batch().next_row()[0].screening.feedback(None,"frame"))
