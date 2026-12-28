"""Run the JD transport in memory. No server, browser, product pages or model."""
from base64 import b64encode
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

from test_m2_visual_agent import LINES, VARIANT, Surface, choice
from test_supervised_visual import live, screen
from test_visual_loopback import table_for_read, task_for
from tools.visual_loopback import Session, ROUTES, _start_page


class Unavailable(TestCase):
    def start(self,*decisions,batch=False):
        self.log=self.enterContext(patch.object(live,"log"))
        self.decide=Mock(side_effect=[(action,{}) for action in decisions])
        self.task=task_for(self.decide)
        self.review=live.Review(self.task,timeout=2)
        self.confirm=Mock(return_value=True)
        queue=SimpleNamespace(position=1,queries=[self.task.goal["query"],"下一行"]) if batch else None
        self.session=Session(self.task,self.review,wait=.3,confirm=self.confirm,batch=queue)
        self.addCleanup(self.session.close)
        code,grant=self.session.dispatch("/pair",None,dict(nonce=self.session.nonce))
        self.assertEqual(code,200)
        self.auth="Bearer "+grant["key"]

    def send(self,packet,code=200,path="/step"):
        status,reply=self.session.dispatch(path,self.auth,packet)
        self.assertEqual(status,code,(path,reply))
        while reply.get("status")=="pending":
            status,reply=self.session.dispatch("/poll",self.auth,{})
            self.assertEqual(status,200)
        return reply

    def hold(self,reason,code=200):
        return self.send({"reason":reason},code,"/hold")

    def propose(self,index,**extra):
        reply=self.send(dict(screen(index),**extra))
        self.assertEqual(reply["status"],"proposal",reply)
        return dict(version=reply["command"]["version"],serial=index+1,result="item_unavailable")

    def recovery(self,ack,status="return_once"):
        record=dict(serial=ack["serial"],version=ack["version"])
        packet=dict(record,reason="item_unavailable")
        self.assertEqual(self.send(packet,path="/recover"),dict(record,status=status))
        self.send(packet,409,path="/recover")
        return packet

    def test_automatic_recovery_has_distinct_grant_no_hold_no_renewal_and_no_other_data(self):
        self.assertIn("/recover",ROUTES)
        self.assertIn("自动返回同一搜索词的列表一次",_start_page("nonce","query"))
        self.start(choice("click",x=19),choice("click",x=113),choice("stop"))
        ack=self.propose(0)
        before=(self.session.last,self.session.end,self.session.hold_epoch,self.task.budget_used)
        self.session.report=Mock()
        packet=self.recovery(ack)
        self.session.report.assert_called_once_with(waiting="item_unavailable_return")
        self.assertFalse(self.session.held)
        self.assertEqual(before,(self.session.last,self.session.end,self.session.hold_epoch,self.task.budget_used))
        self.assertEqual(self.session.dispatch("/recover","wrong",packet)[0],403)
        self.send(dict(ack,result="applied"),409)
        self.send(dict(ack,result="unchanged"),409)
        self.assertEqual(self.send(ack)["result"],"item_unavailable")
        self.assertIsNone(self.session.return_mode)
        self.assertIsNone(self.session.unavailable_click)
        self.assertIsNone(self.session.readback)
        self.confirm.assert_not_called()
        other=self.propose(1)
        self.send(packet,409,path="/recover")
        self.send(ack,409)
        self.assertEqual(self.send(dict(other,result="applied"))["result"],"applied")
        self.assertEqual(self.send(screen(2))["status"],"incomplete")
        self.assertNotIn(ack["version"],str(self.log.call_args_list))
        self.assertFalse(self.session.retained)

    def test_blank_detail_never_becomes_a_delisting_and_preserves_current_query(self):
        point=choice("click",x=23,y=15)
        self.start(point,point,choice("click",x=95,y=40),choice("read_section",variant="12V"))
        ack=dict(self.propose(0),result="detail_not_loaded")
        route=dict(serial=1,version=ack["version"],reason=ack["result"])
        self.session.report=Mock()
        self.send({"reason":"detail_wait"},path="/waiting")
        self.session.report.assert_called_once_with(waiting="detail_wait")
        self.send(ack,409)
        self.send(dict(route,url="https://item.jd.com/1.html"),400,path="/recover")
        self.assertEqual(self.send(route,path="/recover")["status"],"return_once")
        self.session.report.assert_called_with(waiting="detail_not_loaded_return")
        self.send(dict(route,reason="item_unavailable"),409,path="/recover")
        self.hold("item_unavailable",409)
        self.send(dict(ack,result="item_unavailable"),409)
        self.assertEqual(self.send(ack)["result"],"detail_not_loaded")
        self.send(ack,409)
        self.assertIsNone(self.session.readback)
        self.confirm.assert_not_called()
        self.assertEqual(self.send(screen(1))["reason"],"repeat_unloaded")
        request=self.decide.call_args.args[0]
        self.assertEqual(request["unloaded_feedback"],dict(count=1,prior_clicks_on_identical_frame=[dict(x=23,y=15)]))
        self.assertNotIn("unavailable_feedback",request)
        self.assertNotIn("x",request["previous"][0])
        second=self.propose(2)
        self.send(dict(second,result="applied"))
        table=table_for_read()
        read=self.propose(3,table=table)
        self.send(dict(route,serial=4,version=read["version"]),409,path="/recover")
        challenge=self.send(dict(read,result="applied",table=table))
        self.assertEqual(challenge.pop("status"),"confirm")
        self.confirm.assert_not_called()
        self.assertTrue(self.send(dict(challenge,table=table),path="/confirm")["retained"])
        self.confirm.assert_called_once_with()

    def test_blank_detail_cannot_bypass_a_challenge_or_confirm_empty(self):
        self.start(choice("input_query"),choice("click",x=41),choice("click",x=91),choice("stop",state="empty"),batch=True)
        for i in range(2):
            self.send(dict(self.propose(i),result="applied"))
        ack=dict(self.propose(2),result="detail_not_loaded")
        grant=dict(serial=3,version=ack["version"],reason=ack["result"])
        self.hold("site_challenge")
        self.send(grant,409,path="/recover")
        self.hold("resumed")
        self.assertEqual(self.send(grant,path="/recover")["status"],"manual")
        self.send(ack,409)
        self.hold("detail_not_loaded")
        self.send(ack,409)
        self.hold("resumed")
        self.assertEqual(self.send(ack)["result"],"detail_not_loaded")
        self.assertEqual(self.send(screen(3))["status"],"incomplete")
        self.assertIsNone(self.session.empty_check)
        self.confirm.assert_not_called()

    def test_invalid_recovery_does_not_permit_failure_ack_or_accept_a_url(self):
        self.start(choice("input_query"),choice("click",x=83),choice("stop"))
        first=self.propose(0)
        self.send(dict(serial=1,version=first["version"],reason="item_unavailable"),409,path="/recover")
        self.send(dict(first,result="applied"))
        ack=self.propose(1)
        packet=dict(serial=2,version=ack["version"],reason="item_unavailable")
        for bad in (dict(serial=True),dict(reason="site_challenge"),dict(reason="site_throttled"),
                    dict(reason="site_page_error"),dict(reason="sign_in_requested"),
                    dict(url="https://invalid.example/"),dict(query="another search"),dict(heading="bad")):
            self.send(dict(packet,**bad),400,path="/recover")
        self.send(dict(packet,serial=1),409,path="/recover")
        self.send(dict(packet,version="stale"),409,path="/recover")
        self.send(dict(reason="item_unavailable_return"),400,path="/waiting")
        self.send(ack,409)
        self.assertIsNone(self.session.unavailable_click)
        self.assertIsNone(self.session.return_mode)
        self.send(dict(ack,result="denied"))
        self.send(screen(2))
        self.confirm.assert_not_called()

    def test_human_gate_during_click_forces_a_new_manual_return_without_automatic_grant(self):
        self.start(choice("click",x=53),choice("stop"))
        ack=self.propose(0)
        packet=dict(serial=1,version=ack["version"],reason="item_unavailable")
        for reason in ("site_throttled","sign_in_requested","site_challenge","focus"):
            self.hold(reason)
            self.send(packet,409,path="/recover")
            self.hold("resumed")
        self.session.report=Mock()
        self.recovery(ack,"manual")
        self.session.report.assert_not_called()
        self.send(ack,409)
        self.hold("resumed")
        self.send(ack,409)
        self.hold("item_unavailable")
        self.send(ack,409)
        self.hold("resumed")
        self.assertEqual(self.send(ack)["result"],"item_unavailable")
        self.send(screen(1))

    def test_grant_interrupted_by_verification_pauses_and_never_reissues_navigation(self):
        self.start(choice("click",x=35),choice("stop"))
        ack=self.propose(0)
        packet=self.recovery(ack)
        self.hold("site_challenge")
        self.send(ack,409)
        self.send(packet,409,path="/recover")
        self.hold("resumed")
        self.send(packet,409,path="/recover")
        self.hold("item_unavailable")
        self.send(ack,409)
        self.hold("resumed")
        self.assertEqual(self.send(ack)["result"],"item_unavailable")
        self.send(screen(1))
        self.confirm.assert_not_called()

    def test_only_one_grant_per_listing_and_new_click_cannot_claim_the_previous_one(self):
        self.start(choice("click",x=40),choice("click",x=53),choice("stop"))
        for i in range(2):
            ack=self.propose(i)
            packet=self.recovery(ack)
            self.send(ack)
            self.send(packet,409,path="/recover")
        self.send(screen(2))
        self.assertEqual(self.decide.call_args.args[0]["unavailable_feedback"]["count"],2)
        self.confirm.assert_not_called()

    def test_expired_or_changed_scope_cannot_authorize_return(self):
        self.start(choice("click",x=98))
        ack=self.propose(0)
        packet=dict(serial=1,version=ack["version"],reason="item_unavailable")
        deadline=self.session.end
        self.session.end=0
        self.send(packet,400,path="/recover")
        self.session.end=deadline
        self.task.check=lambda:setattr(self.session,"end",0)
        self.send(packet,409,path="/recover")
        self.assertIsNone(self.session.unavailable_click)
        self.session.end=deadline
        self.task.check=Mock(side_effect=ValueError("changed"))
        self.send(packet,409,path="/recover")
        self.assertIsNone(self.session.unavailable_click)
        self.assertTrue(self.session.finished)
        self.confirm.assert_not_called()

    def test_only_the_actual_unavailable_click_can_resume_and_new_section_must_be_checked_twice(self):
        click=choice("click",x=20,y=35)
        self.start(click,click,choice("click",x=95,y=40),choice("read_section",variant="12V"))
        self.hold("item_unavailable",409)
        ack=self.propose(0)
        self.send(ack,409)
        self.hold("site_page_error")
        self.hold("item_unavailable",409)
        self.hold("resumed")
        self.send(ack,409)
        self.hold("item_unavailable")
        self.send(ack,409)
        for pause in ("site_challenge","site_throttled","focus","sign_in_requested"):
            self.hold(pause)
            self.send(ack,409)
        self.hold("resumed")
        for wrong in [dict(ack,result="applied"),dict(ack,serial=2),dict(ack,version="old")]:
            self.send(wrong,409)
        self.send(dict(ack,table=table_for_read()),400)
        self.send(dict(ack,detail="untrusted"),400)
        self.assertEqual(self.send(ack),dict(serial=1,status="observed",result="item_unavailable"))
        self.assertIsNone(self.session.unavailable_click)
        self.assertIsNone(self.review.checked_table)
        self.assertIsNone(self.session.readback)
        self.assertFalse(self.session.retained)
        self.send(ack,409)
        self.confirm.assert_not_called()
        self.assertEqual(self.send(screen(1)),dict(serial=2,status="observe_again",reason="repeat_unavailable"))
        request=self.decide.call_args.args[0]
        self.assertEqual(request["unavailable_feedback"],dict(count=1,prior_clicks_on_identical_frame=[dict(x=20,y=35)]))
        self.assertNotIn("selection_feedback",request)
        self.assertEqual(request["previous"],[dict(action="click",state="ready",result="item_unavailable")])
        self.assertNotIn(ack["version"],str(request))
        self.assertNotIn("untrusted",str(self.log.call_args_list))
        second=self.propose(2)
        self.send(second,409)
        self.send(dict(second,result="applied"))
        table=table_for_read()
        read=self.propose(3,table=table)
        self.hold("item_unavailable",409)
        self.send(read,409)
        challenge=self.send(dict(read,result="applied",table=table))
        self.assertEqual(challenge.pop("status"),"confirm")
        self.confirm.assert_not_called()
        saved=self.send(dict(challenge,table=table),path="/confirm")
        self.assertEqual(saved,dict(status="candidate",serial=4,retained=True))
        self.confirm.assert_called_once_with()

    def test_repainted_frame_does_not_inherit_the_previous_card_location(self):
        click=choice("click",x=20,y=35)
        self.start(click,click,choice("stop"))
        first=self.propose(0)
        self.hold("item_unavailable")
        self.hold("resumed")
        self.send(first)
        raw=BytesIO()
        Image.new("RGB",(160,80),"white").save(raw,format="PNG")
        second=self.propose(1,png=b64encode(raw.getvalue()).decode())
        request=self.decide.call_args.args[0]
        self.assertEqual(request["unavailable_feedback"],{"count":1})
        self.assertNotIn("x",request["previous"][0])
        self.assertNotIn("y",request["previous"][0])
        self.send(dict(second,result="applied"))
        self.assertEqual(self.send(screen(2))["status"],"incomplete")
        self.confirm.assert_not_called()

    def test_no_product_or_batch_evidence_from_one_removed_listing(self):
        self.start(choice("input_query"),choice("click",x=10),choice("click",x=33),choice("stop","empty"),batch=True)
        for index in (0,1):
            ack=self.propose(index)
            if index==0:
                self.hold("item_unavailable",409)
                self.send(ack,409)
            self.send(dict(ack,result="applied"))
        ack=self.propose(2)
        self.hold("item_unavailable")
        self.hold("resumed")
        self.send(ack)
        result=self.send(screen(3))
        self.assertEqual(result["status"],"incomplete")
        self.assertNotIn("evidence",result)
        self.assertFalse(self.session.empty_check or self.session.handoff or self.session.retained)
        self.assertFalse(self.task.screening.skipped)
        self.assertIsNone(self.task.screening.last_click)
        self.confirm.assert_not_called()

    def test_click_on_an_existing_option_is_not_a_new_product(self):
        self.start(choice("click",x=15),choice("stop"))
        ack=self.propose(0,table=table_for_read())
        self.hold("item_unavailable",409)
        with self.assertRaises(ValueError):
            self.review.submit(ack)
        self.send(dict(ack,result="denied"))
        self.assertEqual(self.send(screen(1))["status"],"incomplete")
        self.confirm.assert_not_called()

    def test_other_channels_reads_and_unbound_outcomes_cannot_create_skip_memory(self):
        for action,environment,simulated in [
                (choice("read",variant=VARIANT,quotes=LINES),"JD",False),
                (choice("wait"),"JD",False),(choice("back"),"JD",False),
                (choice("click"),"Taobao",False),(choice("click"),"JD",True)]:
            with self.subTest(action=action["action"],environment=environment,simulated=simulated):
                task=task_for(lambda *_:(action,{}))
                task._source.update(environment=environment,simulated=simulated)
                out=task.run(Surface(["item_unavailable"]))
                self.assertEqual(out["status"],"interrupted")
                self.assertFalse(task._unavailable_clicks)
                self.assertNotIn("evidence",out)

    def test_identity_lock_survives_unavailable_and_excludes_a_different_product(self):
        self.start(choice("click",x=10),choice("read_section",variant="12V"),choice("stop"))
        self.task._specified="Pinned48"
        self.task.goal.update(identity_locked=True,locked_identity="Pinned48")
        ack=self.propose(0)
        self.hold("item_unavailable")
        self.hold("resumed")
        self.send(ack)
        response=self.send(dict(screen(1),table=table_for_read()))
        self.assertEqual(response["reason"],"different_identity")
        self.assertEqual(self.decide.call_args.args[0]["locked_identity"],"Pinned48")
        self.assertEqual(self.send(screen(2))["status"],"incomplete")
        self.confirm.assert_not_called()

    def test_changed_scope_preempts_the_return_before_the_next_frame(self):
        self.start(choice("click",x=15))
        ack=self.propose(0)
        self.hold("item_unavailable")
        self.hold("resumed")
        self.task.check=Mock(side_effect=ValueError("changed"))
        self.assertEqual(self.send(ack)["status"],"stale_scope")
        self.assertTrue(self.session.finished)
        self.decide.assert_called_once()
        self.confirm.assert_not_called()
