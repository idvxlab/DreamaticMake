"""Test isolated batch authorization, continuation and row-scoped readbacks over HTTP."""
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from test_m2_visual_agent import choice
from test_m2_visible_section import GRID
from test_supervised_visual import live,screen
from test_visual_loopback import Transport,table_for_read
from tools import visual_loopback as bridge
from zhizao import m1, m2_purchase, m2_visual_receipt as receipt


class Sequential(Transport,TestCase):
    def setUp(self):
        self.store=m1.Store(Path(self.enterContext(TemporaryDirectory()))/"batch")
        a=dict(name="直流电机",part="drive",quantity="1",detail="驱动",specified="",urls=[],query="直流电机 12V",
               specs=[dict(value="工作电压 12V",basis="design")])
        b=dict(a,part="",name="直流减速电机",query="微型减速电机 12V")
        state=self.store.read()
        state["purchase"]=dict(revision=0,source_revision=0,entry=0,batch="e"*32,platforms=["JD"],
                               items=[a,b],notes=[],receipts=[])
        self.store.save(state)
        self.sheet_id=self.sheet()["id"]
        self.initial=self.store.path.read_bytes()
        self.logs=self.enterContext(patch.object(live,"log"))
        self.server=self.enterContext(bridge.Loopback(("127.0.0.1",0),bridge.Handler))
        self.port=self.server.server_port
        self.server.timeout=.3
        thread=Thread(target=self.server.serve_forever,args=(.005,),daemon=True)
        thread.start()
        self.addCleanup(thread.join,1)
        self.addCleanup(self.server.shutdown)

    def sheet(self):
        return m2_purchase.view(self.store,self.store.read(),{})[1]

    def plan(self,indices=None):
        return live.Batch(self.store,0,self.sheet_id,[0,1] if indices is None else indices,1,
                          lambda *_:(choice("read_section",variant="12V"),{}),None)

    def start(self,sequence=None):
        self.batch=self.plan()
        if sequence:
            answers=iter(sequence)
            self.batch.limit=len(sequence)
            self.batch.decide=lambda *_:(next(answers),{})
        task,review,confirm=self.batch.next_row()
        self.session=self.server.session=bridge.Session(task,review,confirm=confirm,batch=self.batch)
        self.addCleanup(self.session.close)
        self.key=None
        start=self.req("/start",method="GET")
        for q in self.batch.queries:
            self.assertIn(q,start)
        first=self.req("/pair",dict(nonce=self.nonce()))
        self.key=first["key"]
        self.assertEqual(first["query"],self.batch.queries[0])
        return first

    def grant(self):
        response=self.req("/confirm",self.challenge())
        self.assertTrue(response["retained"])
        self.assertNotIn(response["next"],str(self.logs.call_args_list))
        return response["next"]

    def grid_step(self,serial,action,table=None,*,result="applied"):
        # The transport supplies the command version. Never derive a claim
        # from the model decision or a coordinate on a prior screen.
        frame=screen(serial)
        if table is not None:
            frame["table"]=table
        proposal=self.finish(self.req("/step",frame))
        self.assertEqual(proposal["status"],"proposal",proposal)
        self.assertEqual(proposal["serial"],serial+1)
        command=proposal["command"]
        self.assertEqual(command["action"],action)
        reply=dict(serial=serial+1,version=command["version"],result=result)
        if action=="read_section":
            reply["table"]=table
        result=self.finish(self.req("/step",reply))
        if action=="read_section":
            self.assertEqual(result.pop("status"),"confirm")
            self.assertEqual((result["serial"],result["version"]),(serial+1,reply["version"]))
            return dict(result,table=table)
        self.assertIn(result["status"],("observed","observe_again"))

    def grid_first(self,*,remaining=3,last=None):
        plan=[choice("input_query",x=12,y=14),choice("click",x=104,y=15),
              choice("click",x=34,y=21),choice("read_section",variant="商品详情")]
        follow=[choice("back"),choice("click",x=48,y=42),last or choice("read_section",variant="12V")]
        self.start(plan+follow[:remaining])
        self.decisions=[]
        decide=self.batch.decide
        def capture(request,png):
            self.decisions.append(request)
            decision,_=decide(request,png)
            return decision,{"usage":{"input_tokens":11}}
        self.batch.decide=capture
        for serial,action in enumerate(("input_query","click","click")):
            self.grid_step(serial,action)
        return self.grid_step(3,"read_section",GRID)

    def grid_offer(self,**kwargs):
        packet=self.grid_first(**kwargs)
        reply=self.req("/confirm",dict(packet,more_products=True))
        self.assertEqual(reply.pop("status"),"excerpt_saved")
        self.assertEqual(set(reply),{"nonce","serial"})
        self.assertEqual(reply["serial"],4)
        self.assertNotEqual(packet["nonce"],reply["nonce"])
        self.assertRegex(reply["nonce"],r"^[\w-]{43}$")
        self.assertNotIn(reply["nonce"],str(self.logs.call_args_list))
        self.assertEqual(self.batch.position,1)
        self.assertEqual(self.batch.excerpts,{0})
        self.assertIsNone(self.session.handoff)
        self.first_excerpt=receipt._receipt(self.store,0,excerpt=True)
        self.assertTrue(self.first_excerpt)
        self.assertIsNone(receipt._receipt(self.store,0))
        return reply

    def assert_first_only(self):
        self.assertEqual(receipt._receipt(self.store,0,excerpt=True),self.first_excerpt)
        self.assertIsNone(receipt._receipt(self.store,0))
        self.assertEqual(self.batch.excerpts,{0})
        self.assertEqual(self.batch.position,1)
        self.assertEqual(self.batch.empty,[])
        self.assertEqual(self.store.path.read_bytes(),self.initial)
        row=self.sheet()["items"][0]
        self.assertEqual(row["visual_excerpt"]["version"],self.batch.versions["0"])
        self.assertNotIn("visual_review",row)

    def test_grid_continue_reuses_row_and_budget_but_rotates_sink_and_rejects_replay(self):
        clock=[10.]
        self.enterContext(patch.object(bridge,"monotonic",side_effect=lambda:clock[0]))
        grant=self.grid_offer()
        session=self.session
        task,review,key,worker=session.task,session.review,self.key,session.worker
        old_sink=review.sink
        deadline=session.row_end
        self.assertEqual(session.end,25.)
        self.assertEqual(task.limit,7)
        self.assertEqual((review.serial,task.budget_used,task.tokens["input_tokens"]),(4,4,44))
        clock[0]=22.
        self.req("/continue",grant,code=403,Authorization="Bearer invalid")
        self.assertEqual(self.req("/check",{}),{"status":"active"})
        self.assertEqual(session.end,25.)
        self.assertEqual(self.req("/continue",grant),dict(status="observed",serial=4))
        self.assertIs(session.task,task)
        self.assertIs(session.review,review)
        self.assertIsNot(session.worker,worker)
        self.assertFalse(worker.is_alive())
        self.assertIsNot(review.sink,old_sink)
        self.assertTrue(old_sink.used and old_sink.excerpt)
        self.assertFalse(review.sink.used)
        self.assertEqual((session.key,session.end,session.row_end,session.deadline),(key,deadline,deadline,deadline))
        self.assertEqual((task._grid_step,task.budget_used,review.serial),(4,4,4))
        self.assertIsNone(review.checked_table)
        self.assertIsNone(task._section_readback)
        self.assertIsNone(session.challenge)
        self.assertIsNone(session.grid_grant)
        self.assertIsNone(session.readback)
        self.assertFalse(session.retained)
        self.req("/continue",grant,code=409)
        self.req("/next",dict(nonce=grant["nonce"]),code=409)
        self.assert_first_only()
        self.grid_step(4,"back",GRID)
        self.grid_step(5,"click")
        second=self.grid_step(6,"read_section",table_for_read())
        self.assertTrue(self.decisions[3]["grid_excerpt"])
        self.assertTrue(self.decisions[4]["excerpt_feedback"]["on_saved_page"])
        self.assertFalse(self.decisions[4].get("section_read"))
        self.assertFalse(self.decisions[4].get("grid_excerpt"))
        self.assertFalse(self.decisions[4].get("single_section"))
        self.assertEqual(self.decisions[5]["excerpt_feedback"],dict(on_saved_page=False,prior_click={"x":34,"y":21}))
        self.assertEqual((task.budget_used,review.serial,task.tokens["input_tokens"]),(7,7,77))
        self.assert_first_only()
        final=self.req("/confirm",second)
        self.assertEqual((final["status"],final["retained"],final["serial"]),("candidate",True,7))
        self.assertNotEqual(final["next"],grant["nonce"])
        self.assertEqual(receipt._receipt(self.store,0,excerpt=True),self.first_excerpt)
        row=self.sheet()["items"][0]
        self.assertEqual(row["visual_excerpt"]["link"],GRID["link"])
        self.assertEqual(row["visual_review"]["link"],table_for_read()["link"])
        self.assertNotEqual(row["visual_excerpt"]["version"],row["visual_review"]["version"])
        self.assertEqual(self.batch.versions["0"],row["visual_review"]["version"])
        self.assertEqual(self.batch.excerpts,set())
        new=self.req("/next",dict(nonce=final["next"]))
        self.assertNotEqual(new["key"],key)
        self.assertEqual(new["batch"]["position"],2)
        self.assertEqual((session.review.serial,session.task.budget_used),(0,0))
        self.assertIsNone(session.task._grid_step)
        self.assertEqual(self.store.path.read_bytes(),self.initial)

    def test_grid_budget_under_three_remaining_retains_only_and_uses_normal_handoff(self):
        for left in (0,1,2):
            with self.subTest(remaining=left):
                confirm=self.grid_first(remaining=left)
                reply=self.req("/confirm",dict(confirm,more_products=True))
                self.assertEqual((reply["status"],reply["retained"]),("candidate",True))
                self.assertIn("next",reply)
                self.assertIsNone(self.session.grid_grant)
                self.assertIsNone(self.session.task._grid_step)
                self.req("/continue",dict(nonce=reply["next"],serial=4),code=409)
                self.assertEqual(self.session.review.serial,4)
                self.assertTrue(receipt._receipt(self.store,0,excerpt=True))
                self.assertIsNone(receipt._receipt(self.store,0))
                self.session.close()

    def test_grid_offer_never_adds_time_to_an_expiring_row(self):
        clock=[41.]
        self.enterContext(patch.object(bridge,"monotonic",side_effect=lambda:clock[0]))
        session_type=bridge.Session
        with patch.object(bridge,"Session",side_effect=lambda *a,**kw:session_type(*a,lifetime=9,**kw)):
            grant=self.grid_offer()
        self.assertEqual(self.session.end,50.)
        clock[0]=49.
        self.assertEqual(self.req("/continue",grant),dict(status="observed",serial=4))
        self.assertEqual(self.session.end,50.)
        clock[0]=50.
        self.req("/step",dict(screen(4),table=GRID),code=400)
        self.assertEqual(self.session.task.budget_used,4)
        self.assert_first_only()

    def test_grid_without_a_prior_click_cannot_authorize_more_products(self):
        self.start([choice("read_section",variant="商品详情"),choice("back"),
                    choice("click",x=57,y=41),choice("read_section",variant="12V")])
        packet=self.grid_step(0,"read_section",GRID)
        ack=self.req("/confirm",dict(packet,more_products=True))
        self.assertTrue(ack["retained"])
        self.assertIn("next",ack)
        self.assertNotIn("nonce",ack)
        self.assertIsNone(self.session.grid_grant)
        self.assertIsNone(self.session.task._grid_step)

    def test_grid_review_cannot_start_with_an_outstanding_frame_or_unverified_source(self):
        for issue in ("pending","waiting","inbox","outbox","unverified"):
            with self.subTest(issue=issue):
                grant=self.grid_offer()
                self.session.worker.join(timeout=.5)
                review=self.session.review
                original=review.sink
                self.assertTrue(review.done)
                if issue=="pending":review.pending="old-command"
                elif issue=="waiting":review.waiting=True
                elif issue=="inbox":review.inbox.put_nowait(screen(4))
                elif issue=="outbox":review.outbox.put_nowait({"status":"pending"})
                else:review.checked_table=table_for_read()
                self.assertEqual(self.req("/continue",grant,code=409),{"status":"stale_scope"})
                self.assertIs(review.sink,original)
                self.assertIsNone(self.session.task._grid_step)
                self.assert_first_only()
                self.session.close()

    def test_grid_concurrent_replacement_after_continuation_blocks_second_commit(self):
        grant=self.grid_offer()
        self.req("/continue",grant)
        self.grid_step(4,"back",GRID)
        self.grid_step(5,"click")
        second=self.grid_step(6,"read_section",table_for_read())
        path=self.store.meta/"visual-candidates"/"1.excerpt.json"
        replaced=self.first_excerpt+b"\n"
        path.write_bytes(replaced)
        self.assertEqual(self.req("/confirm",second),dict(status="candidate",serial=7,retained=False))
        self.assertIsNone(self.session.handoff)
        self.assertEqual(receipt._receipt(self.store,0,excerpt=True),replaced)
        self.assertIsNone(receipt._receipt(self.store,0))
        self.assertEqual(self.batch.excerpts,{0})
        self.assertEqual(self.store.path.read_bytes(),self.initial)

    def test_grid_followup_requires_distinct_numbered_item_and_successful_ordered_navigation(self):
        # Even a well-formed, twice-read variant table does not establish
        # that another product was opened. Exercise the HTTP trust boundary
        # independently of the extension's stricter browser-side guards.
        back=("back","applied")
        click=("click","applied")
        other=table_for_read()["link"]
        for url,steps in [
            (GRID["link"],[back,click]),
            ("https://item.jd.com/0"+GRID["item_number"]+".html",[back,click]),
            ("https://item.jd.com/product/"+"K"*22+".html",[back,click]),
            (other,[]),(other,[click]),(other,[back]),(other,[click,back]),
            (other,[("back","denied"),click]),(other,[back,("click","stale")])
        ]:
            with self.subTest(url=url,steps=steps):
                grant=self.grid_offer()
                self.req("/continue",grant)
                sequence=[choice(action,x=48,y=42) if action=="click" else choice(action) for action,_ in steps]
                answers=iter(sequence+[choice("read_section",variant="12V")])
                self.batch.decide=lambda *_:(next(answers),{})
                for i,(action,result) in enumerate(steps):
                    self.grid_step(4+i,action,GRID if i==0 else None,result=result)
                second=self.grid_step(4+len(steps),"read_section",dict(table_for_read(),link=url))
                reply=self.req("/confirm",second)
                self.assertFalse(reply["retained"])
                self.assertNotIn("next",reply)
                self.assertIsNone(self.session.handoff)
                self.assert_first_only()
                self.session.close()

    def test_grid_second_read_tampered_or_interrupted_never_erases_the_first(self):
        for failure in ("tamper","challenge","stop","empty","stale_scope","same_grid"):
            with self.subTest(failure=failure):
                last={"empty":choice("stop",state="empty"),"same_grid":choice("read_section",variant="商品详情")}.get(failure)
                grant=self.grid_offer(last=last)
                self.req("/continue",grant)
                self.grid_step(4,"back",GRID)
                self.grid_step(5,"click")
                if failure in ("empty","same_grid"):
                    frame=screen(6)
                    if failure=="same_grid":
                        frame["table"]=GRID
                    reply=self.finish(self.req("/step",frame))
                    self.assertIn(reply["status"],("incomplete","waiting_user"))
                    self.assertNotIn("next",reply)
                    self.assertIsNone(self.session.empty_check)
                elif failure=="stop":
                    self.assertEqual(self.req("/stop",{})["status"],"stopped")
                elif failure=="challenge":
                    result=self.finish(self.req("/step",dict(serial=6,gate="site_challenge")))
                    self.assertEqual(result["status"],"waiting_user")
                else:
                    second=self.grid_step(6,"read_section",table_for_read())
                    if failure=="tamper":
                        second["table"]["sections"][0]["lines"][0]="工作电压：10V"
                        self.req("/confirm",second,code=409)
                    else:
                        with patch.object(self.session.task,"check",side_effect=live.visual._StaleScope):
                            self.req("/confirm",second,code=409)
                self.assert_first_only()
                self.assertIsNone(self.session.handoff)
                self.session.close()

    def test_grid_grant_is_single_use_including_invalid_attempts_and_intervening_hold(self):
        for failure in ("serial","boolean","nonce","extra","missing","hold","wrong_route","cancel","expired"):
            with self.subTest(failure=failure):
                grant=self.grid_offer()
                bad=dict(grant)
                if failure=="hold":
                    self.req("/hold",dict(reason="focus"),code=409)
                elif failure=="wrong_route":
                    self.req("/next",dict(nonce=grant["nonce"]),code=409)
                elif failure=="expired":
                    with patch.object(bridge,"monotonic",return_value=self.session.end):
                        self.req("/continue",grant,code=400)
                        self.assert_first_only()
                    self.session.close()
                    continue
                else:
                    if failure=="serial":bad["serial"]-=1
                    elif failure=="boolean":bad["serial"]=True
                    elif failure=="nonce":bad["nonce"]="wrong"
                    elif failure=="extra":bad["query"]="另一行"
                    elif failure=="missing":del bad["serial"]
                    elif failure=="cancel":self.session.review.cancel()
                    self.req("/continue",bad,code=409)
                self.req("/continue",grant,code=400)
                self.assertIsNone(self.session.grid_grant)
                self.assertIsNone(self.session.task._grid_step)
                self.assert_first_only()
                self.session.close()

    def test_grid_only_literal_true_on_a_confirmed_grid_can_offer_more(self):
        for bad in (False,1,"true",None):
            with self.subTest(flag=bad):
                confirm=self.grid_first()
                self.req("/confirm",dict(confirm,more_products=bad),code=409)
                self.req("/confirm",confirm,code=400)
                self.assertIsNone(self.session.grid_grant)
                self.assertIsNone(receipt._receipt(self.store,0,excerpt=True))
                self.session.close()
        self.start()
        self.req("/confirm",dict(self.challenge(),more_products=True),code=409)
        self.assertFalse(self.batch.versions)
        self.assertIsNone(receipt._receipt(self.store,0))

    def test_grid_continue_revalidates_committed_excerpt_and_project_scope(self):
        for failure in ("replaced","project","receipt_expired"):
            with self.subTest(failure=failure):
                grant=self.grid_offer()
                if failure=="project":
                    self.store.save(self.store.read())
                elif failure=="replaced":
                    path=self.store.meta/"visual-candidates"/"1.excerpt.json"
                    path.write_bytes(b"{}")
                if failure=="receipt_expired":
                    with patch.object(receipt,"_now",return_value=receipt._now()+timedelta(days=1)):
                        self.req("/continue",grant,code=409)
                else:
                    self.req("/continue",grant,code=409)
                self.assertTrue(self.session.finished)
                self.assertIsNone(self.session.task._grid_step)
                self.assertIsNone(receipt._receipt(self.store,0))
                if failure=="replaced":
                    self.assertEqual(path.read_bytes(),b"{}")
                    path.write_bytes(self.first_excerpt)
                else:
                    self.assertEqual(receipt._receipt(self.store,0,excerpt=True),self.first_excerpt)
                self.session.close()

    def test_excerpt_can_advance_the_queue_but_does_not_complete_the_line(self):
        self.start([choice("read_section",variant="商品详情")])
        ack=self.read_section(GRID)
        response=self.finish(self.req("/step",ack))
        self.assertEqual(response.pop("status"),"confirm")
        first=self.req("/confirm",dict(response,table=GRID))
        self.assertTrue(first["retained"])
        row=self.sheet()["items"][0]
        self.assertEqual(row["visual_excerpt"]["version"],self.batch.versions["0"])
        self.assertNotIn("visual_review",row)
        self.assertEqual(self.batch.excerpts,{0})
        self.assertEqual(self.req("/next",dict(nonce=first["next"]))["batch"]["position"],2)
        self.assertEqual(self.plan().rows[0][0],0)
        self.assertEqual(self.store.path.read_bytes(),self.initial)

    def test_read_twice_switch_one_key_keep_deadline_and_never_reuse_active_results(self):
        first=self.start()
        self.assertEqual(first["batch"],dict(position=1,count=2))
        end=self.session.end
        self.req("/next",dict(nonce="a"*43),code=409)
        grant=self.grant()
        self.assertEqual(self.req("/check",{}),dict(status="active"))
        second=self.req("/next",dict(nonce=grant))
        self.assertEqual(second["batch"],dict(position=2,count=2))
        self.assertNotEqual(second["key"],self.key)
        self.assertNotEqual(second["query"],first["query"])
        self.assertEqual(self.session.end,end)
        self.req("/check",{},code=403)
        self.req("/next",dict(nonce=grant),code=403)
        self.key=second["key"]
        self.req("/next",dict(nonce=grant),code=409)
        self.assertEqual(self.session.review.serial,0)
        self.assertIsNone(self.session.readback)
        final=self.req("/confirm",self.challenge())
        self.assertEqual(final,dict(status="candidate",serial=1,retained=True))
        self.assertTrue(self.session.finished)
        self.assertEqual(self.store.path.read_bytes(),self.initial)
        rows=self.sheet()["items"]
        self.assertNotEqual(rows[0]["visual_review"]["version"],rows[1]["visual_review"]["version"])
        self.assertEqual(self.plan().rows,())
        self.assertEqual(set(self.batch.versions),{"0","1"})
        self.assertEqual(self.store.read()["purchase"]["receipts"],[])

    def test_continuous_19_rows_one_grant_with_expired_offers_still_historical(self):
        state=self.store.read()
        proto=state["purchase"]["items"][0]
        state["purchase"]["items"]=[dict(proto,part=f"motor{i}") for i in range(19)]
        self.store.save(state)
        original=self.store.path.read_bytes()
        self.sheet_id=self.sheet()["id"]
        sec=[0]
        wall=receipt._now()
        self.enterContext(patch.object(bridge,"monotonic",side_effect=lambda:sec[0]))
        self.enterContext(patch.object(receipt,"_now",side_effect=lambda:wall+timedelta(seconds=sec[0])))
        self.enterContext(patch.object(live,"datetime")).now.side_effect=lambda tz:receipt._now()
        self.batch=self.plan(list(range(19)))
        task,review,confirm=self.batch.next_row()
        self.session=self.server.session=bridge.Session(task,review,confirm=confirm,batch=self.batch,continuous=True)
        self.addCleanup(self.session.close)
        self.key=None
        page=self.req("/start",method="GET")
        self.assertIn('data-minutes="92"',page)
        self.assertIn('整批最长 92 分钟',page)
        self.assertIn('每项最多 20 分钟',page)
        first=self.req("/pair",dict(nonce=self.nonce()))
        self.key=first["key"]
        keys={self.key}
        for i in range(19):
            self.assertEqual(first["batch"],dict(count=19,position=i+1,minutes=92))
            self.assertEqual(self.session.deadline,92*60)
            self.assertEqual(self.session.end,min(92*60,sec[0]+20*60))
            sec[0]+=173
            result=self.req("/confirm",self.challenge())
            self.assertTrue(result["retained"])
            if i<18:
                first=self.req("/next",dict(nonce=result["next"]))
                self.key=first["key"]
                self.assertNotIn(self.key,keys)
                keys.add(self.key)
            else:
                self.assertNotIn("next",result)
        self.assertTrue(self.session.finished)
        self.assertEqual(len(self.batch.versions),19)
        rows=self.sheet()["items"]
        self.assertEqual([i for i,r in enumerate(rows) if r.get("visual_history")],list(range(13)))
        self.assertEqual([i for i,r in enumerate(rows) if r.get("visual_review")],list(range(13,19)))
        self.assertEqual(self.store.path.read_bytes(),original)

    def test_continuous_is_bounded_and_never_a_single_row_grant(self):
        self.assertEqual(bridge._batch_minutes(64),120)
        for count in (1,False,65,2.1):
            with self.assertRaises(ValueError):
                bridge._batch_minutes(count)
        for minutes in (True,20,25,"24"):
            with self.assertRaises(ValueError):
                bridge._start_page("nonce","q",retaining=True,queries=["q","b"],minutes=minutes)
        batch=self.plan([0])
        task,review,confirm=batch.next_row()
        with self.assertRaises(ValueError):
            bridge.Session(task,review,confirm=confirm,batch=batch,continuous=True)
        self.assertNotIn("data-minutes",bridge._start_page("nonce","q",retaining=True,queries=["q","b"]))

    def test_stop_between_rows_and_resume_with_only_unfinished_task(self):
        self.start()
        self.grant()
        self.req("/stop",{})
        self.assertTrue(self.session.finished)
        self.assertEqual(self.store.path.read_bytes(),self.initial)
        with patch.object(receipt,"_now",return_value=receipt._now()+timedelta(hours=1)):
            rows=self.sheet()["items"]
            self.assertIn("visual_refresh_due",rows[0])
            self.assertNotIn("visual_review",rows[0])
            self.assertEqual(rows[0]["visual_history"]["status"],"history")
            self.assertEqual([r[0] for r in self.plan().rows],[1])
            self.assertNotIn("visual_refresh_due",rows[1])
        self.assertNotIn("batch",self.start())
        self.assertEqual([r[0] for r in self.batch.rows],[1])
        self.assertTrue(self.req("/confirm",self.challenge())["retained"])
        self.assertFalse(self.plan().rows)
        with patch.object(receipt,"_now",return_value=receipt._now()+timedelta(days=1)):
            self.assertEqual(len(self.plan().rows),2)

    def empty_screen(self,state="empty"):
        self.start([choice("input_query",x=10,y=20),choice("click",x=100,y=15),choice("stop",state=state),
                    choice("read_section",variant="12V")])
        for serial in range(2):
            first=self.finish(self.req("/step",screen(serial)))
            self.assertEqual(first["status"],"proposal")
            ack=self.finish(self.req("/step",dict(serial=serial+1,version=first["command"]["version"],result="applied")))
            self.assertIn(ack["status"],("observed","observe_again"))
        return self.finish(self.req("/step",screen(2)))

    def test_model_and_host_must_agree_on_empty_no_product_claim_is_written(self):
        result=self.empty_screen()
        self.assertEqual(result.pop("status"),"empty_check")
        self.assertFalse(self.batch.empty)
        grant=self.req("/empty",result)
        self.assertEqual(grant["status"],"empty")
        self.assertFalse(self.batch.versions)
        self.assertEqual(self.batch.empty,[0])
        self.assertIsNone(receipt._receipt(self.store,0))
        second=self.req("/next",dict(nonce=grant["next"]))
        self.key=second["key"]
        self.assertTrue(self.req("/confirm",self.challenge())["retained"])
        self.assertEqual(self.store.path.read_bytes(),self.initial)
        self.assertEqual([r[0] for r in self.plan().rows],[0])

    def test_unknown_page_and_missing_confirmation_never_issue_next(self):
        self.assertEqual(self.empty_screen("unknown")["status"],"incomplete")
        self.assertEqual(self.batch.position,1)
        result=self.empty_screen()
        self.assertEqual(result.pop("status"),"empty_check")
        self.req("/empty",dict(result,serial=9),code=409)
        self.req("/empty",result,code=400)
        self.assertFalse(self.batch.empty)
        self.assertEqual(self.batch.position,1)

    def test_empty_without_search_cannot_advance(self):
        self.start([choice("stop",state="empty")])
        reply=self.finish(self.req("/step",screen(0)))
        self.assertEqual(reply["status"],"incomplete")
        self.assertNotIn("next",reply)
        self.assertTrue(self.session.finished)
        self.assertFalse(self.batch.empty)

    def test_interruption_requires_reauthorization_even_with_valid_old_grant(self):
        self.start()
        grant=self.grant()
        self.req("/hold",dict(reason="focus"),code=409)
        self.req("/next",dict(nonce=grant),code=400)
        self.assertEqual(self.batch.position,1)
        self.assertNotIn("visual_review",self.sheet()["items"][1])

    def test_project_change_between_confirmation_and_next_abandons_queue(self):
        self.start()
        grant=self.grant()
        state=self.store.read()
        state["purchase"]["items"][1]["query"]="另一个需求"
        self.store.save(state)
        self.req("/next",dict(nonce=grant),code=409)
        self.assertTrue(self.session.finished)
        self.assertEqual(self.batch.position,1)
        self.assertTrue(all("visual_review" not in row for row in self.sheet()["items"]))

    def test_replacement_of_queued_receipt_cannot_be_overwritten(self):
        self.start()
        grant=self.grant()
        folder=self.store.meta/"visual-candidates"
        (folder/"2.json").write_bytes((folder/"1.json").read_bytes())
        self.req("/next",dict(nonce=grant),code=409)
        self.assertEqual(self.batch.position,1)
        self.assertTrue(self.session.finished)

    def test_invented_target_rejected_and_wrong_token_consumed(self):
        self.start()
        grant=self.grant()
        self.req("/next",dict(nonce=grant,query="somewhere else"),code=409)
        self.assertTrue(self.session.finished)
        self.req("/next",dict(nonce=grant),code=400)
        self.assertEqual(self.batch.position,1)

    def test_bad_input_or_ambiguous_part_is_never_authorized(self):
        for rows in ([],[-1],[True],[0,2],[0,0],["0"],{},list(range(65))):
            with self.subTest(rows=rows),self.assertRaises(ValueError):
                self.plan(rows)
        state=self.store.read()
        state["purchase"]["items"][1]["part"]="drive"
        self.store.save(state)
        self.sheet_id=self.sheet()["id"]
        with self.assertRaisesRegex(ValueError,"不唯一"):
            self.plan()

    def test_empty_retry_never_opens_new_window(self):
        self.start()
        self.grant()
        self.req("/stop",{})
        result=live.batch_review(self.store,revision=0,sheet_id=self.sheet_id,indices=[0],
                                serve=lambda *_a,**_k:self.fail("unexpected launch"),catalog=False)
        self.assertEqual(result,dict(status="batch",attempted=0,total=0,versions={},reason="complete"))
