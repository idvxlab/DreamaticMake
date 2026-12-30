"""Logged-in storefront transitions replayed offline. No browser or accounts."""
from collections import deque
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import quote

import test_desktop_selection as shop
import test_desktop_return as route
from desktop_native import Hold
from desktop_edge import Scope
from desktop_window import Window
import desktop_return as nav


class ListReuse(TestCase):
    def setUp(self):
        self.enterContext(patch.object(nav,"sleep",lambda _:None))
        self.enterContext(patch("desktop_window.sleep",lambda _:None))
        f=self.f=shop.Script("Taobao")
        f.batch=True
        self.home=(route.A,f.home)
        self.origin=(route.B,f.results)
        self.query="直线导轨"
        self.url="https://s.taobao.com/search?q="+quote(self.query)
        self.new=replace(f.card,name="直线导轨滑块 标准型 长款",product=f.product+"8")
        self.old=shop.BOX,f.results,[f.field,f.submit,f.card]
        self.fresh=shop.BOX,self.url,[f.field,f.submit,self.new]
        w=self.w=route.FakeWindow([self.home],f.site)
        w.home=(*self.home,shop.QUERY)
        w.edge=Scope(w.site,w._batch_tabs()[0],f.home)
        w._tabs=lambda:w._batch_tabs()[0]
        w.edge.expect("results",shop.QUERY)
        w.selected=w.line_tab=route.B
        w.last=w.pages[route.B]=self.old
        w.return_path.append(w.edge.confirm(w._tabs(),f.results))
        w.allow_return=lambda *p:w.edge.allow_return(p,w.return_path)
        w.finish_return=lambda *p:w.edge.finish_return(w._tabs(),p)
        w.record_page=lambda s:Window.record_page(w,s)
        w.pin_home=lambda s,q:Window.pin_home(w,s,q)
        w.hit=f.hit
        w.focused=f.focused
        f.value=shop.QUERY
        self.frames=deque()
        def observe():
            if self.frames:
                w.pages[w.selected]=self.frames.popleft()
            w.edge.check(w._tabs(),w.pages[w.selected][1])
        w.interrupt=observe
        def deliver(view,action,*,target=None,edit=None,text=None,**extras):
            if action=="replace_previous":
                self.assertEqual(edit,(f.field.box,f.value))
                self.assertEqual(f.value,w.edge.list_query)
                f.value=text
            elif action=="click" and target==f.field:
                action="focus"
            elif action=="click" and target==f.submit:
                self.assertEqual(edit,(f.field.box,f.value))
                action="submit"
            else:
                self.fail(action)
            w.actions.append(action)
        w.deliver=deliver

    def next_job(self,query=None):
        Window.next_line(self.w,self.f.check)
        self.f.task.goal["query"]=query or self.query
        return shop.Selection(self.f.task,self.w,self.f.events.append,self.f,
                              delay=self.f.advance,clock=lambda:self.f.now)

    def test_whole_card_sales_label_can_reuse_owned_list_but_waits_for_new_product(self):
        f,w=self.f,self.w
        def page(url,card):
            return shop.BOX,url,[f.field,f.submit,replace(card,name=card.name+" ¥ 28 100+人付款")]
        original=page(f.results,f.card)
        w.last=w.pages[route.B]=original
        self.assertFalse(shop.views.result_titles(original[0],original[2]))
        job=self.next_job()
        job.search()
        self.assertEqual(w.actions,["focus","replace_previous","submit"])
        stale=page(self.url,f.card)
        current=page(self.url,self.new)
        self.frames.extend([original,stale,stale,current,current,current])
        self.assertEqual(job.result_page(previous="home"),current)
        self.assertEqual(w.edge.list_query,self.query)

    def test_only_the_exact_bound_query_can_explain_autofocus(self):
        from types import SimpleNamespace
        edit=self.f.field.box
        for value in [(edit,shop.QUERY),(edit,""),(edit,"其他内容"),((5,6,89,90),shop.QUERY)]:
            fake=SimpleNamespace(site="Taobao",reader=SimpleNamespace(focused_edit=lambda box:value))
            self.assertEqual(Window._focused_result_query(fake,self.old,shop.QUERY),value==(edit,shop.QUERY))
            self.assertFalse(Window._focused_result_query(fake,self.old,self.query))
            self.assertFalse(Window._focused_result_query(fake,self.fresh,shop.QUERY))

    def test_detail_to_list_then_lagging_url_and_stale_cards(self):
        w=self.w
        w.edge.expect("detail")
        w.selected=w.line_tab=route.C
        w.pages[route.C]=w.last=route.page(self.f.product)
        w.return_path.append(w.edge.confirm(w._tabs(),self.f.product))
        job=self.next_job()
        job.search()
        self.assertEqual(w.actions,[("select",route.B),"focus","replace_previous","submit"])
        # Even a moved card and a changed search field are still the old product.
        moved=replace(self.f.card,box=(115,340,440,400))
        stale=shop.BOX,self.url,[self.f.field,self.f.submit,moved]
        self.frames.extend([self.old,self.old,stale,stale,self.fresh,self.fresh])
        self.assertEqual(job.result_page(previous="home"),self.fresh)
        self.assertFalse(self.frames)
        self.assertEqual(w.home,(*self.home,shop.QUERY))
        self.assertEqual(w.return_path,[self.home,(route.B,self.url)])
        self.assertEqual(w.edge.list_query,self.query)
        self.assertEqual(w.edge.children[route.B],self.home)
        self.assertEqual(w.actions.count("submit"),1)
        self.assertIsNone(w.reuse_form)
        Window.confirm_line(w)
        Window.next_line(w,self.f.check,reuse=False)
        self.assertEqual(w.previous_query,shop.QUERY)
        self.assertEqual(w.return_path,[self.home])

    def test_same_term_reexamined_without_input_or_submission(self):
        job=self.next_job(shop.QUERY)
        job.search()
        self.assertEqual(job.result_page(previous="home"),self.old)
        self.assertFalse(self.w.actions)
        self.assertIsNone(self.w.edge.transition)

    def test_unrecognised_input_is_not_replaced(self):
        job=self.next_job()
        self.f.value="原来的私人输入"
        with self.assertRaisesRegex(Hold,"^unknown_input$"):
            job.search()
        self.assertEqual(self.w.actions,["focus"])

    def test_changed_tab_wrong_term_and_gate_do_not_replay(self):
        job=self.next_job()
        job.search()
        w=self.w
        extra=[(k,False,None) for k,_,_ in w._tabs()]+[(route.C,True,None)]
        with self.assertRaisesRegex(Hold,"edge_scope"):
            w.edge.check(extra,self.url)
        with self.assertRaisesRegex(Hold,"edge_scope"):
            w.edge.check(w._tabs(),self.url+"abc")
        self.frames.append((shop.BOX,self.url,[shop.row("账号异常")]))
        with self.assertRaisesRegex(Hold,"account|restricted"):
            job.result_page(previous="home")
        self.assertEqual(w.actions.count("submit"),1)
        self.assertEqual(w.return_path,[self.home,self.origin])

    def test_missing_form_returns_to_store_before_input(self):
        self.w.pages[route.B]=shop.BOX,self.f.results,[self.f.card]
        self.next_job()
        self.assertEqual(self.w.actions,[("select",route.A)])
        self.assertIsNone(self.w.reuse_form)

    def test_no_new_cards_and_old_url_both_time_out_without_replaying(self):
        job=self.next_job()
        job.search()
        for url in (self.f.results,self.url):
            with self.subTest(url=url):
                # A late change in URL still cannot validate the old grid.
                self.w.pages[route.B]=shop.BOX,url,self.old[2]
                with self.assertRaisesRegex(Hold,"^results_unreadable$"):
                    job.result_page(previous="home")
                self.assertEqual(self.w.actions.count("submit"),1)
                self.assertEqual(self.w.return_path,[self.home,self.origin])

    def test_new_empty_message_must_outlast_the_previous_grid(self):
        job=self.next_job()
        job.search()
        message=shop.row("没有找到相关商品")
        empty=shop.BOX,self.url,[message]
        mixed=shop.BOX,self.url,[self.f.card,message]
        self.frames.extend([mixed,mixed,empty,empty,empty])
        self.assertEqual(job.result_page(previous="home"),empty)
        self.assertEqual(self.w.return_path,[self.home,(route.B,self.url)])
        self.assertEqual(self.w.actions.count("submit"),1)

    def test_empty_list_with_search_form_falls_back_before_changing_words(self):
        self.w.pages[route.B]=shop.BOX,self.f.results,[self.f.field,self.f.submit,shop.row("没有找到相关商品")]
        self.next_job()
        self.assertEqual(self.w.actions,[("select",route.A)])
        self.assertIsNone(self.w.reuse_form)

    def test_user_provided_list_is_never_a_replaceable_form(self):
        e=Scope(self.f.site,self.w._tabs(),self.f.results,resume_query=shop.QUERY)
        self.assertFalse(e.owns_list([e.start]))
        with self.assertRaisesRegex(Hold,"edge_scope"):
            e.expect_refresh([e.start],self.query)
