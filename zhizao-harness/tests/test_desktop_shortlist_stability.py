"""Offline injected changes between the result snapshot and the public crop."""
from dataclasses import replace
from unittest import TestCase

import test_desktop_selection as fixture
from desktop_native import Hold


class ShortlistStability(TestCase):
    def shop(self,mode="settle",refusals=1):
        f=fixture.DesktopSelection.attached_script()
        f.batch=True
        f.runner.search()
        original,capture,deliver=f.observe,f.picture,f.deliver
        f.initial=f.card
        f.updated=replace(f.card,name="滚针直线轴承 加长版 R9",box=(192,437,477,495),
                          product="https://item.jd.com/572.html")
        f.snaps=f.refusals=0
        f.requests=[]
        f.clicked=[]
        def observe():
            if f.refusals and f.view=="results":
                f.snaps+=1
                if mode=="drift" or mode=="settle" and f.snaps==1:
                    f.card=replace(f.updated,box=(192,437+f.snaps,477,495+f.snaps))
                else:
                    f.card=f.updated
            box,url,rows=original()
            if f.view!="results":
                return box,url,rows
            if not f.refusals:
                for i in range(5):
                    left=110+330*(i%3)
                    top=520+120*(i//3)
                    rows.append(fixture.row(f"直线轴承 导向座 旧款{i}",(left,top,left+290,top+50),50005,
                                            product=f"https://item.jd.com/{400+i}.html"))
            elif mode=="private":
                rows.append(fixture.row("收货地址",f.card.box,50004))
            elif mode=="resize":
                box=(0,80,1380,980)
            elif mode=="no_match":
                rows[:]=[fixture.row("没有找到相关商品")]
            elif mode=="protected":
                rows.append(fixture.row("收货地址",(104,300,441,353),50004))
                rows.append(fixture.row("直线轴承 不可展示",(109,300,430,351),50005,
                                        product="https://item.jd.com/950.html"))
            elif mode=="defer":
                rows.append(f.initial)
            f.last=box,url,rows
            return f.last
        def picture(area):
            if f.refusals<refusals:
                f.refusals+=1
                if mode in ("signin","account_abnormal","verification","restricted","cancelled","focus_changed",
                            "user_input","target_changed","window_gone","scope_changed","input_not_delivered"):
                    f.gates["results"].append(Hold(mode))
                if mode=="query":
                    f.results+="&keyword=other"
                if mode=="tab":
                    f._tabs=lambda:[((7,),False,None),((8,),True,None)]
                if mode=="notice":
                    f.gates["results"].append("账号异常")
                if mode=="loading":
                    f.gates["results"].append(Hold("no_document"))
                if mode=="unsafe":
                    raise Hold("private")
                raise Hold("changes")
            return capture(area)
        def choose(kind,data,picture):
            self.assertEqual(kind,"shortlist")
            f.requests.append(data["options"])
            if mode=="model":
                raise Hold("changes")
            return dict(index=1),{}
        def send(view,action,**kwargs):
            f.clicked.append(kwargs["target"])
            if mode=="dispatch":
                raise Hold("input_not_delivered")
            deliver(view,action,**kwargs)
        f.observe=observe
        f.picture=picture
        f.runner.model=choose
        f.deliver=send
        if mode=="defer":
            f.runner.recent=((f.initial.name,f.initial.product),)
        return f

    def test_six_old_cards_are_dropped_before_the_model_and_only_new_target_is_clicked(self):
        for mode in ("settle","loading","protected","defer"):
            with self.subTest(mode=mode):
                f=self.shop(mode)
                chosen=f.runner.shortlist()
                self.assertEqual(chosen,f.updated)
                self.assertEqual(f.requests,[[f.updated.name]])
                self.assertEqual(f.clicked,[f.updated])
                self.assertEqual(f.actions,["focus","type","submit","open"])
                self.assertEqual(f.runner.steps,1)
                self.assertEqual(f.runner.usage["model_calls"],1)
                self.assertEqual(f.stages.count("reobserve_titles"),1)
                self.assertEqual([e["count"] for e in f.events if e["stage"]=="shortlist"],[1])
                self.assertEqual([e["count"] for e in f.events if e["stage"]=="reading_titles"][0],6 if mode!="defer" else 5)
                self.assertEqual(len(f.captures),1)
                self.assertEqual(f.captures[0][1],f.updated.box)
                self.assertNotIn("不可展示",repr(f.events))
                self.assertNotIn("收货地址",repr(f.events))
                self.assertEqual(f.edge.transition,("detail",""))

    def test_repeated_refused_crops_have_one_bounded_recovery_budget(self):
        for attempts in (2,3):
            f=self.shop("settle",attempts)
            if attempts==2:
                self.assertEqual(f.runner.shortlist(),f.updated)
                self.assertEqual(f.clicked,[f.updated])
            else:
                with self.assertRaisesRegex(Hold,"^changes$"):
                    f.runner.shortlist()
                self.assertFalse(f.requests)
                self.assertFalse(f.clicked)
                self.assertIn("unstable_titles",f.stages)
            self.assertEqual(f.refusals,attempts)
            self.assertEqual(f.stages.count("reobserve_titles"),2)
            self.assertEqual(f.actions.count("submit"),1)
            self.assertNotIn("scroll",f.actions)

    def test_continuous_drift_and_overlapping_private_fields_never_reach_capture(self):
        for mode in ("drift","private"):
            f=self.shop(mode)
            with self.assertRaisesRegex(Hold,"^changes$"):
                f.runner.shortlist()
            self.assertEqual(f.snaps,4)
            self.assertEqual(f.refusals,1)
            self.assertEqual(f.stages[-1],"unstable_titles")
            self.assertNotIn("shortlist",f.stages)
            self.assertEqual(f.actions,["focus","type","submit"])
            self.assertFalse(f.runner.seen_titles)
            self.assertFalse(f.captures)
            self.assertFalse(f.requests)

    def test_interruptions_remain_authoritative_and_do_not_cause_refocus_or_resubmission(self):
        cases=dict(resize="target_changed",tab="edge_scope",query="edge_scope",notice="account_abnormal",
                   unsafe="private",no_match="no_match")
        for code in ("account_abnormal","verification","restricted","signin","cancelled","focus_changed",
                     "user_input","target_changed","window_gone","scope_changed","input_not_delivered"):
            cases[code]=code
        for trigger,reason in cases.items():
            with self.subTest(trigger=trigger):
                f=self.shop(trigger)
                with self.assertRaisesRegex(Hold,"^"+reason+"$"):
                    f.runner.shortlist()
                self.assertEqual(f.actions,["focus","type","submit"])
                self.assertFalse(f.requests)
                self.assertFalse(f.clicked)
                self.assertFalse(f.captures)
                self.assertFalse(f.runner.seen_titles)
                self.assertNotIn("unstable_titles",f.stages)
                if trigger=="unsafe":
                    self.assertNotIn("reobserve_titles",f.stages)

    def test_a_failure_at_model_or_dispatch_is_outside_the_recovery_loop(self):
        for mode,error in (("model","changes"),("dispatch","input_not_delivered")):
            f=self.shop(mode)
            with self.assertRaisesRegex(Hold,"^"+error+"$"):
                f.runner.shortlist()
            self.assertEqual(f.stages.count("reobserve_titles"),1)
            self.assertEqual(f.requests,[[f.updated.name]])
            self.assertEqual(f.clicked,[f.updated] if mode=="dispatch" else [])
            self.assertEqual(f.actions,["focus","type","submit"])
