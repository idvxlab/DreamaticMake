"""Closed-loop desktop selection with an offline store and a bounded visual policy."""
from dataclasses import replace
import os
import unittest

from test_desktop_selection import Script, QUERY, TITLE, Selection, Hold
from zhizao import m2_desktop_review as review


def runner(actions, *, scope=None, details=(), queries=(QUERY,)):
    f=scope or Script(selected=2)
    f.task._desktop_queries=queries
    f.task._desktop_navigation=True
    f.task._desktop_survey=True
    f.pin_home=lambda *args: None
    f.pin_results=lambda view:(7,)
    f.decisions=[]
    def back(pin,view):
        assert pin==(7,) and view[1]==f.url
        f.actions.append("back")
        f.view="results"
        return True
    f.return_results=back
    steps=iter(actions)
    panels=iter(details)
    def policy(stage,data,image):
        f.decisions.append((stage,data))
        if stage=="navigate_results":
            answer=next(steps)
            if callable(answer):
                answer=answer(f)
            if isinstance(answer,dict):
                return answer,{}
            return dict(action=answer,index=int(answer=="open")),{}
        if stage=="navigate_specs":
            op=next(panels)
            return dict(action=op(f) if callable(op) else op),{}
        if stage=="locate_specs":
            return dict(pages=[]),{}
        return f.model(stage,data,image)
    f.runner=Selection(f.task,f,f.events.append,f,model=policy,delay=f.advance,clock=lambda:f.now)
    return f


class LiveDecisions(unittest.TestCase):
    @unittest.skipUnless(os.getenv("ZHIZAO_TEST_REAL_VISUAL")=="1" and os.name=="nt",
                         "opt-in real visual planner on synthetic product titles")
    def test_live_model_uses_the_reading_history_not_list_order(self):
        """Only model calls are live. Identical pixels, no browser or merchant."""
        from PIL import Image,ImageDraw,ImageFont
        from test_desktop_selection import row
        labels=[name+" 面板瞬时按钮 12mm 两线 常开 自复位" for name in ("甲款","乙款")]
        nodes=[row(name,(10,10+i*60,650,62+i*60),50005,product=f"https://item.jd.com/{12+i}.html")
               for i,name in enumerate(labels)]
        image=Image.new("RGB",(680,130),"white")
        draw=ImageDraw.Draw(image)
        font=ImageFont.truetype(os.path.join(os.environ["WINDIR"],"Fonts","msyh.ttc"),24)
        for i,name in enumerate(labels):
            draw.text((12,10+i*60),name,font=font,fill="#161616")
        for prior in (0,1,None):
            with self.subTest(previously_missing=prior):
                job=runner([]).runner
                job.model=review.infer
                job.goal=dict(query="面板瞬时按钮",fixed=["开孔 12 mm","按下导通、松开断开","两线"],
                              current_design=[],adjustable=[])
                job.query=job.goal["query"]
                job.queries=(job.query,)
                job.tried=[job.query]
                nav=job.navigation
                frame=nav.frame(job.query,nodes)
                if prior is None:
                    nav.commit(frame,"open")
                    nav.record(dict(status="conditional",constraints=[]),"双线款",has_specs=True)
                    options=[]
                    expected=("finish",0)
                else:
                    job.recent=((nodes[prior].name,nodes[prior].product),)
                    nav.skipped("identity_unclear")
                    options=nodes
                    expected=("open",2-prior)
                self.assertEqual(nav.list_action(job,frame,options,nodes,image,can_scroll=False),expected)

    def test_wait_then_open_read_and_return_before_choosing_to_stop(self):
        f=runner(["wait","open","finish"],details=["wait","review"])
        result=f.runner.run()
        self.assertEqual(result["decision"]["status"],"hold")
        self.assertEqual(f.actions,["focus","type","submit","open","specs","back"])
        self.assertEqual(f.view,"results")
        last=f.decisions[-1][1]
        self.assertEqual(last["reviewed"][0]["variant"],"R8")
        self.assertFalse(last["reviewed"][0]["has_variant_specs"])
        self.assertEqual(last["progress"]["last_visit"],"no_variant_specs")
        self.assertEqual(last["progress"]["waits_on_list"],1)
        self.assertEqual(last["progress"]["remaining_visits"],8)
        self.assertTrue(last["progress"]["same_list"])
        self.assertEqual(f.decisions[0][1]["reviewed"],[])
        self.assertNotIn("open",last["allowed"])
        self.assertNotIn("立即购买",repr(f.decisions))
        self.assertIn("wait_specs",f.stages)
        self.assertEqual(len(f.runner.page_reads),0)
        self.assertEqual(f.stages.count("inspect_specs"),1)

    def test_unconfirmed_choice_returns_a_reason_without_adding_evidence(self):
        f=runner(["open","finish"])
        def unreadable():
            raise Hold("unconfirmed")
        f.runner.select_variant=unreadable
        with self.assertRaisesRegex(Hold,"^unconfirmed$"):
            f.runner.run()
        last=f.decisions[-1][1]
        self.assertEqual(last["progress"]["outcomes"],{"choice_unclear":1})
        self.assertEqual(last["previous"],"returned")
        self.assertEqual(last["reviewed"],[])
        self.assertNotIn(f.product,repr(last))
        self.assertEqual(f.actions.count("open"),1)
        self.assertEqual(f.actions.count("submit"),1)
        self.assertEqual(f.runner.reviewed,[])
        other=runner(["finish"])
        with self.assertRaisesRegex(Hold,"^no_match$"):
            other.runner.run()
        self.assertEqual(other.decisions[0][1]["progress"]["outcomes"],{})

    def test_historical_inconclusive_choices_are_indices_only_and_can_be_rechecked(self):
        f=runner(["open","finish"],details=["review"])
        f.runner.recent=(("previous untrusted heading",f.product),)
        f.runner.run()
        first=f.decisions[0][1]
        self.assertEqual(first["prior_without_specs"],[1])
        self.assertIn("open",first["allowed"])
        self.assertNotIn("previous untrusted heading",repr(f.decisions))
        self.assertNotIn(f.product,repr(first))
        self.assertEqual(f.actions.count("open"),1)

    def test_reranked_list_keeps_wait_and_scroll_limits_but_not_coordinates(self):
        f=runner(["finish"])
        policy=f.runner.navigation
        a,b=f.card,replace(f.card,name="同类部件 8 毫米",product="")
        original=policy.frame(QUERY,[a,b])
        policy.commit(original,"scroll")
        policy.commit(original,"wait")
        policy.commit(original,"wait")
        moved=[replace(b,box=(110,300,400,370)),replace(a,box=(140,470,390,540))]
        reordered=policy.frame(QUERY,moved)
        self.assertEqual(original,reordered)
        policy.list_action(f.runner,reordered,moved,moved,None,can_scroll=True)
        data=f.decisions[-1][1]
        self.assertEqual(data["options"],[b.name,a.name])
        self.assertTrue(data["progress"]["same_list"])
        self.assertNotIn("wait",data["allowed"])
        self.assertNotIn("scroll",data["allowed"])
        self.assertNotEqual(original,policy.frame(QUERY,[a,replace(b,name="新到的商品")]))
        self.assertFalse(policy.progress(policy.frame("其他词",moved))["same_list"])
        self.assertRaises(Hold,policy.skipped,"网页未授权提示")

    def test_stop_does_not_force_a_second_query(self):
        f=runner(["finish"],queries=(QUERY,"线性轴承"))
        with self.assertRaisesRegex(Hold,"^no_match$"):
            f.runner.run()
        self.assertEqual(f.actions,["focus","type","submit"])
        self.assertNotIn("refine",f.stages)

    def test_explicit_refine_changes_only_to_an_approved_route(self):
        f=runner(["refine","finish"],queries=(QUERY,"线性轴承"))
        f.confirm_line=lambda:None
        def next_line(check):
            check()
            f.actions.append("home")
            f.view="home"
            f.value=""
            f.results="https://search.jd.com/Search?keyword=线性轴承"
            f.card=replace(f.card,name="线性轴承 直线运动组件")
        f.next_line=next_line
        deliver=f.deliver
        def send(s,act,**kw):
            if kw.get("target")==f.submit and f.value=="线性轴承":
                f.actions.append("submit")
                f.view="results"
                return
            deliver(s,act,**kw)
        f.deliver=send
        with self.assertRaisesRegex(Hold,"^no_match$"):
            f.runner.run()
        self.assertEqual(f.runner.tried,list(f.task._desktop_queries))
        self.assertEqual(f.actions.count("home"),1)
        self.assertEqual(f.actions.count("submit"),2)
        self.assertTrue(f.decisions[-1][1]["progress"]["changed_query"])
        self.assertFalse(f.decisions[-1][1]["progress"]["same_list"])

    def test_no_unapproved_action_and_no_repeated_scroll_on_unchanged_cards(self):
        for actions in [["scroll","scroll"],["buy"],["refine"],[dict(action="open",index=True)],
                        [dict(action="finish",index=1)],["wait","wait","wait"]]:
            with self.subTest(actions=actions):
                f=runner(actions)
                f.card=replace(f.card,box=(220,310,650,359))
                with self.assertRaisesRegex(Hold,"^unconfirmed$"):
                    f.runner.run()
                self.assertNotIn("open",f.actions)
                self.assertEqual(f.actions.count("scroll"),int(actions[0]=="scroll"))
                self.assertEqual(f.actions.count("submit"),1)

    def test_dynamic_grid_and_details_take_another_step_only_on_fresh_image(self):
        f=runner(["scroll","scroll","open","finish"],details=["scroll","review"])
        f.card=replace(f.card,box=(220,310,650,359))
        deliver=f.deliver
        def send(s,act,**kw):
            deliver(s,act,**kw)
            if act=="scroll" and f.view=="results":
                label=TITLE+" 组合"+str(f.actions.count("scroll"))
                f.card=replace(f.card,name=label)
                f.header=replace(f.header,name=label)
            elif act=="scroll":
                f.color="pink"
        f.deliver=send
        f.runner.run()
        self.assertEqual(f.actions.count("scroll"),3)
        self.assertEqual(f.actions.count("submit"),1)
        self.assertEqual(f.stages.count("observe_results"),4)
        self.assertEqual(f.stages.count("observe_specs"),2)

    def test_comparison_can_reach_a_fourth_distinct_product_without_new_search(self):
        f=runner(["open"]*4+["finish"],details=["review"]*4)
        back=f.return_results
        def switch(pin,view):
            ok=back(pin,view)
            seq=f.actions.count("open")
            f.url="https://item.jd.com/"+str(570+seq)+".html"
            name=TITLE+" 组合"+str(seq)
            f.card=replace(f.card,name=name,product=f.url)
            f.header=replace(f.header,name=name)
            return ok
        f.return_results=switch
        result=f.runner.run()
        self.assertEqual(len(result["reviewed"]),4)
        self.assertEqual(len(set(r["url"] for r in result["reviewed"])),4)
        self.assertEqual(f.actions.count("back"),4)
        self.assertEqual(f.actions.count("submit"),1)
        self.assertEqual(result["decision"]["status"],"hold")

    def test_page_edited_during_inference_discards_proposal(self):
        def redraw(f):
            f.card=replace(f.card,name="直线轴承 新页面的另一种规格")
            return "open"
        for op in ("open","scroll"):
            def change(f):
                redraw(f)
                return op
            f=runner([change,"finish"])
            f.card=replace(f.card,box=(220,310,650,359))
            with self.assertRaisesRegex(Hold,"^no_match$"):
                f.runner.run()
            self.assertIn("reobserve_titles",f.stages)
            self.assertNotIn(op,f.actions)

    def test_warning_between_decision_and_dispatch_never_sends_action(self):
        for at in ("results","specs"):
            def warn(f):
                f.gates[at].append(Hold("account_abnormal"))
                return "open" if at=="results" else "scroll"
            f=runner([warn if at=="results" else "open"],details=[warn])
            with self.assertRaisesRegex(Hold,"^account_abnormal$"):
                f.runner.run()
            self.assertNotIn("scroll",f.actions)
            self.assertNotIn("back",f.actions)
            self.assertEqual(f.actions.count("open"),int(at=="specs"))

    def test_changed_details_drop_old_frame_and_old_wheel_decision(self):
        def changed(f):
            f.color="orange"
            return "scroll"
        f=runner(["open","finish"],details=[changed,"review"])
        f.runner.run()
        self.assertNotIn("scroll",f.actions)
        self.assertEqual(f.stages.count("observe_specs"),2)
        self.assertEqual(f.stages.count("locate_specs"),1)

    def test_no_untrusted_query_coordinates_or_unseen_options(self):
        f=runner([dict(action="open",index=2,url="about:blank")])
        with self.assertRaisesRegex(Hold,"^unconfirmed$"):
            f.runner.run()
        self.assertNotIn("open",f.actions)
        for kind in ("navigate_results","navigate_specs"):
            self.assertFalse(review._TASKS[kind][1]["additionalProperties"])

    def test_exact_option_caption_is_narrow_and_still_requires_two_reads(self):
        def examine(heading,*,others=("R6",),scope="variant",indices=(1,)):
            cell=dict(field="内径",value="8 mm",page=1,scope=scope,heading=heading)
            return review.split_evidence([cell],dict(indices=[1],variant_indices=indices),"R8",others)
        rows,label,_=examine("产品规格表 · R8")
        self.assertEqual((rows,label),([dict(field="内径",value="8 mm")],"R8"))
        for bad in ("产品规格表 · R80","产品规格表 · R8-2","共用参数表 · R8","尺寸图 R8 R6","产品参数表 R8 系列"):
            self.assertFalse(examine(bad)[0])
        self.assertFalse(examine("产品规格表 · R8",indices=())[0])
        self.assertFalse(examine("产品规格表 · R8",scope="listing")[0])
        self.assertFalse(examine("产品规格表 · R8",others=["R8-2"])[0])
