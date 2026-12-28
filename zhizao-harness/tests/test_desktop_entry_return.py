"""Offline boundary tests for entering a batch from a public item.

Window, Reader.location_matches, Scope, dispatch guards and the return-path
controller are real. Fake only the OS/UIA boundary and virtual clock: no
browser, application, network, desktop input, screenshot or model is used.
"""
from pathlib import Path
from threading import Event
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import quote
import sys

TOOLS=str(Path(__file__).resolve().parents[1]/"tools")
if TOOLS not in sys.path:
    sys.path.insert(0,TOOLS)

import desktop_native as native
import desktop_return
import desktop_window
from desktop_edge import Scope
from desktop_native import Hold, Node
from desktop_selection import Selection
from desktop_window import HOMES, Window


BOX=(0,90,1440,990)
ITEM={"Taobao":"https://item.taobao.com/item.htm?id=581","JD":"https://item.jd.com/582.html"}
RESULT={"Taobao":"https://s.taobao.com/search?q=","JD":"https://search.jd.com/Search?keyword="}
QUERY="导轨"
KEY=(120,)
TABS=[(KEY,True,None),((121,),False,None)]


def node(name,box=(100,235,460,275),role=50020):
    return Node(role,name,box,False,"","")


class Store:
    def __init__(self,site="JD",search=False):
        self.now=0
        self.actions=[]
        self.site=site
        self.tabs=list(TABS)
        self.url=self.origin=ITEM[site]
        self.destination=HOMES[site]
        self.has_search=search
        self.rows=[node("商品详情")]
        self.field=node("搜索",(140,150,540,190),50004)
        self.submit=node("搜索",(542,150,622,190),50000)
        self.value=""
        self.focus=None
        self.location=""
        self.on_action={}
        self.root=NS(CurrentControlType=50032)
        self.address=NS(CurrentName="地址和搜索栏",CurrentControlType=50004,CurrentHasKeyboardFocus=True,
                        CurrentIsPassword=False,CurrentIsOffscreen=False,CurrentBoundingRectangle=NS(bottom=72),
                        GetCurrentPropertyValue=lambda prop:self.location)
        self.edit=NS(CurrentControlType=50004,CurrentHasKeyboardFocus=True)
        self.edit.CurrentBoundingRectangle=NS(**dict(zip(("left","top","right","bottom"),self.field.box)))
        self.parent=self.root
        # Keep all address and tab checks live while replacing system I/O.
        w=self.w=object.__new__(Window)
        w.site,w.h,w.pid,w.attached=site,100,300,True
        w.check=lambda:None
        w._tabs=lambda:self.tabs
        w._batch_tabs=lambda:(self.tabs,next(k for k,active,_ in self.tabs if active))
        w.edge=Scope(site,self.tabs,self.url,allow_detail=True)
        w.entry_detail=True
        w.return_path=[]
        w.previous_query=""
        w.last=w.before=w.home=w.line_tab=None
        reader=w.reader=object.__new__(native.Reader)
        reader.h=w.h
        reader.a=NS(GetFocusedElement=lambda:self.focus,ElementFromHandle=lambda h:self.root,
                    CompareElements=lambda left,right:left is right,
                    ControlViewWalker=NS(GetParentElement=lambda element:self.parent))
        reader.document=self.document
        reader.snapshot=self.snapshot
        reader.hits_node=lambda target,point:target.contains(*point)
        reader.focused_edit=lambda box:(self.field.box,self.value)
        w.driver=NS(focus_location=lambda:self.action("focus_location"),
                    accept_location=lambda:self.action("accept"),type_text=self.type_text,
                    back=lambda:self.action("back"),click=self.click)
        self.events=[]
        task=NS(goal=dict(query=QUERY),_source=dict(environment=site),check=w.check)
        self.runner=Selection(task,w,self.events.append,NS(batch=True,check=w.check,resume=Event()),delay=self.advance,
                              clock=lambda:self.now,model=lambda *a:(_ for _ in ()).throw(AssertionError("model")))

    def advance(self,seconds):
        self.now+=seconds
        if self.now>100:
            raise AssertionError("unbounded wait")

    def document(self):
        self.w.authorize(self.url)
        return None,BOX,self.url

    def snapshot(self):
        _,box,url=self.document()
        rows=list(self.rows)
        if url==self.destination or url==self.origin and self.has_search:
            rows.extend([self.field,self.submit])
        if url.startswith(RESULT[self.site]):
            rows=[node("没有找到相关商品")]
        return box,url,rows

    def click(self,x,y):
        self.action("focus_search" if self.field.contains(x,y) else "search")

    def type_text(self,text):
        self.action("type_address" if self.focus is self.address else "type_search",text)

    def action(self,name,text=""):
        self.w.guard()
        self.actions.append((name,text))
        if name=="focus_location":
            self.focus=self.address
            self.location=self.origin
        elif name=="type_address":
            self.location=text
        elif name=="accept":
            self.focus=None
            self.url=self.location
        elif name=="focus_search":
            self.focus=self.edit
        elif name=="type_search":
            self.value=text
        elif name=="search":
            self.url=RESULT[self.site]+quote(self.value)
        elif name=="back":
            self.url=self.w.return_path[-2][1]
        if callback:=self.on_action.pop(name,None):
            callback()

    @property
    def operations(self):
        return [name for name,_ in self.actions]


class EntryReturn(TestCase):
    def setUp(self):
        # None of the imported desktop helpers may touch real devices.
        for module,name,value in ((native,"front",lambda *a:None),(native,"hit",lambda *a:None),
                (desktop_window,"sleep",lambda dt:self.store.advance(dt)),
                (desktop_return,"sleep",lambda dt:self.store.advance(dt)),
                (desktop_window,"monotonic",lambda:self.store.now),
                (desktop_return,"monotonic",lambda:self.store.now)):
            p=patch.object(module,name,value)
            p.start()
            self.addCleanup(p.stop)

    def make(self,*args,**kwargs):
        self.store=Store(*args,**kwargs)
        return self.store

    def test_detail_entry_is_opt_in_and_never_allows_other_tabs_or_sites(self):
        for site in ("JD","Taobao"):
            with self.assertRaisesRegex(Hold,"^edge_not_ready$"):
                Scope(site,TABS,ITEM[site])
            for url in (RESULT[site]+quote(QUERY),ITEM["JD" if site=="Taobao" else "Taobao"],
                        "https://example.org/","https://item.jd.com/123.html?buyNow=1"):
                with self.assertRaisesRegex(Hold,"^edge_not_ready$"):
                    Scope(site,TABS,url,allow_detail=True)
            s=self.make(site)
            s.w.edge.returning_home=True
            self.assertEqual(s.w.edge.check(TABS,s.origin),(KEY,s.origin))
            self.assertEqual(s.w.edge.check(TABS,s.destination),(KEY,s.destination))
            for tabs,url in ((TABS,RESULT[site]+quote(QUERY)),(TABS,s.origin.replace("58","59")),
                             ([(k,not current,n) for k,current,n in TABS],s.destination),
                             (TABS+[((122,),False,None)],s.destination)):
                with self.assertRaisesRegex(Hold,"^edge_scope$"):
                    s.w.edge.check(tabs,url)

    def test_only_one_fixed_home_navigation_without_history_and_reset_before_search(self):
        for site in ("JD","Taobao"):
            s=self.make(site)
            w=s.w
            w.restore_storefront()
            self.assertEqual(s.actions,[("focus_location",""),("type_address",HOMES[site]),("accept","")])
            self.assertEqual(w.edge.start,(KEY,HOMES[site]))
            self.assertEqual(w.edge.current,w.edge.start)
            self.assertFalse(w.entry_detail)
            self.assertFalse(w.edge.returning_home)
            self.assertEqual(w.return_path,[])
            self.assertIsNone(w.home)
            self.assertIsNone(w.before)
            with self.assertRaisesRegex(Hold,"^edge_scope$"):
                w.restore_storefront()
            self.assertEqual(len(s.actions),3)

    def test_search_and_return_never_traverse_history_before_the_actual_entry(self):
        for initial_field in (True,False):
            for site in ("JD","Taobao"):
                with self.subTest(field=initial_field,site=site):
                    s=self.make(site,search=initial_field)
                    s.runner.search()
                    s.runner.result_page(previous="home")
                    w=s.w
                    entry=s.origin if initial_field else HOMES[site]
                    expected=(KEY,entry)
                    self.assertEqual(w.home,(*expected,QUERY))
                    self.assertEqual(w.return_path,[expected,(KEY,RESULT[site]+quote(QUERY))])
                    self.assertEqual(s.operations.count("accept"),0 if initial_field else 1)
                    self.assertEqual(s.operations.count("search"),1)
                    self.assertEqual(s.operations.count("type_search"),1)
                    w.confirm_line()
                    w.next_line(w.check)
                    self.assertEqual(w.previous_query,QUERY)
                    self.assertEqual(w.edge.current,expected)
                    self.assertEqual(w.return_path,[expected])
                    self.assertEqual(s.operations.count("back"),1)

    def test_rotating_field_label_preserves_actual_input_and_unique_hit_check(self):
        from dataclasses import replace
        for value in ("","已有内容",QUERY):
            with self.subTest(filled=bool(value)):
                s=self.make(search=True)
                s.value=value
                calls=[]
                def snapshot():
                    calls.append(1)
                    s.field=replace(s.field,name="推荐词"+str(len(calls)))
                    return s.snapshot()
                s.w.reader.snapshot=snapshot
                def hit(n,point):
                    if n.role==50004:
                        self.assertEqual(n.name,s.field.name)
                    return n.contains(*point)
                s.w.reader.hits_node=hit
                if value:
                    with self.assertRaisesRegex(Hold,"unknown_input"):
                        s.runner.search()
                    self.assertEqual(s.operations,["focus_search"])
                    self.assertEqual(s.value,value)
                else:
                    s.runner.search()
                    self.assertEqual(s.operations,["focus_search","type_search","search"])
                    self.assertEqual(s.value,QUERY)
                    self.assertTrue(any(e.get("stage")=="search_label_changed" for e in s.events))
                self.assertNotIn("推荐词",repr(s.events))

    def test_changed_search_control_pair_is_not_a_rotating_label(self):
        from dataclasses import replace
        for mode in ("field","button","second","role"):
            s=self.make(search=True)
            view=s.w.observe()
            original=s.field
            if mode=="field":
                s.field=replace(s.field,box=(141,150,541,190))
            elif mode=="button":
                s.submit=replace(s.submit,box=(550,150,630,190))
            elif mode=="second":
                s.rows.append(replace(s.field,name="另一个输入框"))
            else:
                s.field=replace(s.field,role=50003)
            with self.assertRaisesRegex(Hold,"field_changed"):
                s.w.deliver(view,"click",target=original,point=original.center)
            self.assertFalse(s.operations)

    def test_transient_suggestion_is_only_observed_then_rechecked(self):
        for after_type in (False,True):
            s=self.make(search=True)
            focused=s.w.focused
            readings=[]
            def read():
                rect,value=focused()
                if bool(value)==after_type and len(readings)<2:
                    readings.append(list(s.operations))
                    return rect,"推荐补全内容"
                return rect,value
            s.w.focused=read
            s.runner.search()
            self.assertEqual(len(readings),2)
            self.assertEqual(readings[0],readings[1])
            self.assertEqual(s.runner.tried,[QUERY])
            self.assertEqual(sum(e.get("stage")=="search_settling" for e in s.events),1)
            self.assertNotIn("推荐补全内容",repr(s.events))

    def test_undetermined_edit_is_neither_an_overlay_nor_an_operator_action(self):
        for reason in ("not_search_field","field_focus_changed","input_unreadable"):
            s=self.make(search=True)
            def refused():
                raise Hold(reason)
            s.w.focused=refused
            with self.assertRaisesRegex(Hold,"input_unreadable" if reason=="input_unreadable" else "field_focus_changed"):
                s.runner.search()
            self.assertEqual(s.operations,["focus_search"])
            self.assertFalse(any(e["type"]=="handoff" or e["stage"] in ("user_input","search_sent")
                                 for e in s.events))

    def test_resume_matching_list_without_submission_or_prior_history(self):
        for site in ("JD","Taobao"):
            for inspect in (False,True):
                s=self.make(site)
                w=s.w
                s.url=s.origin=RESULT[site]+quote(QUERY)
                w.entry_detail=False
                w.edge=Scope(site,s.tabs,s.url,resume_query=QUERY)
                s.runner.search()
                s.runner.result_page(previous="home")
                self.assertEqual(s.operations,[])
                self.assertEqual(w.return_path,[w.edge.start])
                if inspect:
                    w.edge.expect("detail")
                    s.url=ITEM[site]
                    w.record_page(w.observe())
                    w.return_results(KEY,w.last)
                    self.assertEqual(s.operations,["back"])
                w.confirm_line()
                w.next_line(w.check)
                self.assertEqual(w.edge.start,(KEY,HOMES[site]))
                self.assertFalse(w.previous_query)
                self.assertEqual(s.operations.count("back"),int(inspect))
                self.assertEqual(s.operations[-3:],["focus_location","type_address","accept"])
                for invalid in ("","别的检索"):
                    with self.assertRaisesRegex(Hold,"^edge_not_ready$"):
                        Scope(site,s.tabs,s.origin,resume_query=invalid)

    def test_resumed_list_discards_changed_sku_then_returns_only_to_its_list(self):
        for same in (False,True):
            s=self.make()
            w=s.w
            s.url=s.origin=RESULT[s.site]+quote(QUERY)
            w.entry_detail=False
            w.edge=Scope(s.site,s.tabs,s.url,resume_query=QUERY)
            s.runner.search()
            s.runner.result_page(previous="home")
            w.edge.expect("detail")
            s.url=ITEM["JD"]
            w.record_page(w.observe())
            s.runner.product=s.url
            s.runner.switched=True
            s.runner.results_pin=KEY
            w.edge.expect("variant")
            if not same:
                s.url="https://item.jd.com/583.html"
                w.observe()
            self.assertTrue(s.runner._discard_failed_switch("different_variant"))
            self.assertEqual(w.return_path,[w.edge.start])
            self.assertEqual(s.operations,["back"]*(1 if same else 2))
            self.assertFalse(s.runner.reviewed)
            self.assertFalse(w.edge.retreat)
            self.assertEqual(w.last[1],s.origin)

    def test_wait_for_unique_document_only_after_a_known_navigation(self):
        for case in ("once","continuous","account","displaced","idle"):
            with self.subTest(case=case):
                s=self.make(search=True)
                w=s.w
                if case!="idle":
                    w.edge.expect("results",QUERY)
                    s.url=RESULT[s.site]+quote(QUERY)
                calls=[]
                def snapshot():
                    calls.append(1)
                    if case=="continuous" or len(calls)==1:
                        if case=="displaced":
                            s.tabs=[(k,not active,c) for k,active,c in TABS]
                        raise Hold("edge_ambiguous")
                    if case=="account":
                        raise Hold("account_abnormal")
                    return s.snapshot()
                w.reader.snapshot=snapshot
                if case=="once":
                    self.assertEqual(w.observe()[1],s.url)
                else:
                    code={"account":"account_abnormal","displaced":"edge_scope"}.get(case,"edge_ambiguous")
                    with self.assertRaisesRegex(Hold,"^"+code+"$"):
                        w.observe()
                self.assertEqual(len(calls),{"continuous":4,"idle":1,"displaced":1}.get(case,2))
                self.assertFalse(s.operations)

    def test_campaign_is_a_one_way_exit_only_with_public_store_signs(self):
        for mode in ("public","unknown","login","verification","changed"):
            with self.subTest(mode=mode):
                s=self.make("Taobao")
                w=s.w
                s.url=s.origin="https://www.taobao.com/wow/shop/topic/home"
                w.entry_detail=False
                with self.assertRaisesRegex(Hold,"edge_not_ready"):
                    Scope(s.site,s.tabs,s.url)
                w.edge=Scope(s.site,s.tabs,s.url,allow_campaign=True)
                with self.assertRaisesRegex(Hold,"edge_scope"):
                    w.edge.expect("results",QUERY)
                if mode!="unknown":
                    s.rows=[node("天猫"),node("淘宝首页")]
                if mode=="login":
                    s.rows.append(node("请先登录"))
                if mode=="verification":
                    s.rows.append(node("请完成安全验证"))
                if mode=="changed":
                    s.on_action["focus_location"]=lambda:setattr(s,"url",s.origin+"/more")
                if mode=="public":
                    self.assertTrue(w.restore_storefront())
                    self.assertEqual(s.operations,["focus_location","type_address","accept"])
                    self.assertFalse(w.edge.campaign)
                    self.assertEqual(w.edge.start,(KEY,HOMES[s.site]))
                else:
                    with self.assertRaises(Hold) as exc:
                        w.restore_storefront()
                    self.assertIn(str(exc.exception),{"signin","verification","edge_scope",
                                                      "unknown_origin","campaign_unconfirmed"})
                    self.assertNotIn("type_address",s.operations)
        for path in ("wow/mytaobao/orders","markets/login","wow/private/buy","wow/page?redirect=other",
                     "member/home","wow/auth/token","wow/user/home","wow/../cart","wow/shop#payment"):
            with self.assertRaisesRegex(Hold,"edge_not_ready"):
                Scope("Taobao",TABS,"https://www.taobao.com/"+path,allow_campaign=True)

    def test_public_taobao_search_is_reused_only_when_uniquely_identified(self):
        for mode in ("normal","gate","mismatch","duplicate","input","unexpected_click","private"):
            with self.subTest(mode=mode):
                s=self.make("Taobao",search=True)
                w=s.w
                s.url=s.origin="https://www.taobao.com/wow/site/storefront/index"
                w.entry_detail=False
                w.edge=Scope(s.site,s.tabs,s.url,allow_campaign=True)
                if mode=="gate":
                    s.rows=[node("请通过验证")]
                    with self.assertRaisesRegex(Hold,"verification"):
                        w.bind_store_search()
                elif mode=="duplicate":
                    s.rows.append(s.field)
                    self.assertFalse(w.bind_store_search())
                elif mode=="private":
                    s.focus=s.address
                    s.location="用户未提交的文字"
                    with self.assertRaisesRegex(Hold,"location_unconfirmed"):
                        w.bind_store_search()
                else:
                    self.assertTrue(w.bind_store_search())
                    if mode=="unexpected_click":
                        buy=node("立即购买",(840,745,956,795),50000)
                        s.rows=[buy]
                        with self.assertRaisesRegex(Hold,"edge_scope"):
                            w.deliver(w.observe(),"click",target=buy,point=buy.center)
                    elif mode=="input":
                        s.value="已有内容"
                        with self.assertRaisesRegex(Hold,"unknown_input"):
                            s.runner.search()
                        self.assertEqual(s.value,"已有内容")
                    else:
                        s.runner.search()
                        if mode=="mismatch":
                            s.url=RESULT[s.site]+quote("另一件")
                            with self.assertRaisesRegex(Hold,"edge_scope"):
                                w.observe()
                        else:
                            s.runner.result_page(previous="home")
                            w.confirm_line()
                            w.next_line(w.check)
                            self.assertEqual(s.operations,["focus_search","type_search","search","back"])
                            self.assertEqual(w.last[1],s.origin)
                self.assertNotIn("type_address",s.operations)

    def test_store_button_offset_is_verified_again_and_only_a_known_address_can_be_blurred(self):
        for mode in ("home","origin","bare","text","other","blocked","second","postbind","submit","edit","hidden"):
            with self.subTest(mode=mode):
                s=self.make("Taobao",search=True)
                w=s.w
                s.url=s.origin="https://www.taobao.com/wow/site/storefront/index"
                w.entry_detail=False
                w.edge=Scope(s.site,s.tabs,s.url,allow_campaign=True)
                s.focus=s.address
                s.location={"origin":s.origin,"bare":"www.taobao.com","text":"私有文字",
                            "other":"https://www.taobao.com/?other=1"}.get(mode,HOMES[s.site])
                hits=[]
                def hit(n,p):
                    if n.role==50004 and (mode=="hidden" or mode=="edit" and p==n.center):
                        return False
                    if n.role==50000:
                        hits.append((s.now,p))
                        if (mode=="blocked" or mode=="second" and s.now>0
                                or mode=="submit" and s.value or p==n.center):
                            return False
                    return n.contains(*p)
                s.w.reader.hits_node=hit
                s.w.reader.store_hit_kind=lambda n:"其他控件"
                if mode in ("blocked","second","text","other","hidden"):
                    reason="store_button_obscured" if mode in ("blocked","second") else "location_unconfirmed"
                    if mode=="hidden":
                        reason="store_field_obscured"
                    with self.assertRaisesRegex(Hold,reason):
                        w.bind_store_search()
                    self.assertEqual(s.operations,[])
                    self.assertFalse(w.edge.store_search)
                    continue
                self.assertTrue(w.bind_store_search())
                self.assertEqual(len(set(t for t,p in hits)),2)
                if mode=="postbind":
                    s.location="私有文字"
                    with self.assertRaisesRegex(Hold,"location_unconfirmed"):
                        s.runner.search()
                    self.assertFalse(s.operations)
                elif mode=="submit":
                    with self.assertRaisesRegex(Hold,"store_button_obscured"):
                        s.runner.search()
                    self.assertEqual(s.operations,["focus_search","type_search"])
                    self.assertFalse(any(e["stage"]=="search_sent" for e in s.events))
                else:
                    s.runner.search()
                    self.assertEqual(s.operations,["focus_search","type_search","search"])
                    self.assertNotEqual(hits[-1][1],s.submit.center)
                self.assertNotIn("私有文字",repr(s.events))

    def test_unknown_or_equal_user_text_is_not_replaced_or_submitted(self):
        for text in ("另一条查询",QUERY):
            s=self.make(search=True)
            s.value=text
            with self.assertRaisesRegex(Hold,"^unknown_input$"):
                s.runner.search()
            self.assertEqual(s.value,text)
            self.assertEqual(s.operations,["focus_search"])
            self.assertFalse(s.w.return_path)

    def test_release_only_clears_the_bound_query_after_verified_return(self):
        # Simulate UIA ValuePattern without loading any system COM client.
        module=NS(UIA_ValuePatternId=1,IUIAutomationValuePattern=object())
        client=NS(GetModule=lambda name:module)
        for value in (QUERY,"","不属于本轮的词"):
            with self.subTest(value=value),patch.dict(sys.modules,{"comtypes.client":client}):
                s=self.make(search=True)
                w=s.w
                s.runner.search()
                s.runner.result_page(previous="home")
                w.confirm_line()
                s.on_action["back"]=lambda:setattr(s,"value",value)
                written=[]
                def set_value(text):
                    written.append(text)
                    s.value=text
                pattern=NS(CurrentValue=value,CurrentIsReadOnly=False,SetValue=set_value)
                s.edit.GetCurrentPattern=lambda i:NS(QueryInterface=lambda q:pattern)
                if value not in ("",QUERY):
                    with self.assertRaisesRegex(Hold,"^unknown_input$"):
                        w.release_home(w.check)
                    self.assertEqual(s.value,value)
                else:
                    w.release_home(w.check)
                    self.assertEqual((s.value,w.previous_query),("",""))
                self.assertEqual(written,[""] if value==QUERY else [])
                self.assertEqual(w.return_path,[(KEY,s.origin)])
                self.assertEqual(s.operations.count("back"),1)
                self.assertEqual(s.operations.count("search"),1)

    def test_focus_or_input_interruption_across_the_location_guard_never_replays(self):
        for reason in ("focus_changed","user_input","cancelled","input_not_delivered"):
            s=self.make()
            def interrupt():
                def refusal():
                    raise Hold(reason)
                s.w.check=refusal
            s.on_action["type_address"]=interrupt
            with self.assertRaisesRegex(Hold,"^"+reason+"$"):
                s.w.restore_storefront()
            self.assertEqual(s.operations,["focus_location","type_address"])
            self.assertIsNone(s.w.before)
            self.assertFalse(s.w.edge.returning_home)

    def test_second_line_replaces_only_the_exact_previous_query_on_its_own_entry(self):
        module=NS(UIA_ValuePatternId=1,IUIAutomationValuePattern=object())
        client=NS(GetModule=lambda name:module)
        for redirected in (False,True):
            with self.subTest(redirected=redirected),patch.dict(sys.modules,{"comtypes.client":client}):
                s=self.make(search=not redirected)
                s.runner.search()
                s.runner.result_page(previous="home")
                w=s.w
                w.confirm_line()
                w.next_line(w.check)
                step="轴承"
                task=NS(goal=dict(query=step),_source=dict(environment=s.site),check=w.check)
                runner=Selection(task,w,s.events.append,s.runner.control,delay=s.advance,
                                 clock=lambda:s.now,model=s.runner.model)
                pattern=NS(CurrentValue=QUERY,CurrentIsReadOnly=False,SetValue=lambda text:setattr(s,"value",text))
                s.edit.GetCurrentPattern=lambda i:NS(QueryInterface=lambda q:pattern)
                runner.search()
                runner.result_page(previous="home")
                origin=HOMES[s.site] if redirected else s.origin
                self.assertEqual(w.home,(KEY,origin,step))
                self.assertEqual(w.return_path,[(KEY,origin),(KEY,RESULT[s.site]+quote(step))])
                self.assertEqual(s.operations.count("type_search"),1)
                self.assertEqual(s.operations.count("search"),2)
                self.assertEqual(s.operations.count("accept"),int(redirected))
                self.assertEqual(s.operations.count("back"),1)

    def test_existing_focus_warning_or_unowned_path_prevents_address_bar_input(self):
        for mode,code in (("focus","entry_input_focused"),("account","account_abnormal"),
                          ("verify","verification"),("path","edge_scope"),("home","edge_scope"),
                          ("changed","edge_scope"),("transition","edge_scope"),("retreat","edge_scope")):
            with self.subTest(mode=mode):
                s=self.make()
                w=s.w
                if mode=="focus":
                    s.focus=s.edit
                elif mode in ("account","verify"):
                    s.rows=[node("账号异常" if mode=="account" else "请完成验证")]
                elif mode=="path":
                    w.return_path=[w.edge.current]
                elif mode=="home":
                    w.home=(*w.edge.current,QUERY)
                elif mode=="changed":
                    s.url="https://item.jd.com/654.html"
                elif mode=="transition":
                    w.edge.expect("results",QUERY)
                else:
                    w.edge.retreat=True
                with self.assertRaisesRegex(Hold,"^"+code+"$"):
                    w.restore_storefront()
                self.assertFalse(s.actions)
                self.assertIsNone(w.before)

    def test_toolbar_may_hide_only_the_root_slash_and_https_scheme(self):
        s=self.make("Taobao")
        s.focus=s.address
        for value in ("www.taobao.com","https://www.taobao.com","www.taobao.com/","https://www.taobao.com/"):
            s.location=value
            self.assertTrue(s.w.reader.location_matches(s.destination,90))
        for value in ("http://www.taobao.com/","www.taobao.com.example/","www.taobao.com/other","www.taobao.com/?q=test"):
            s.location=value
            self.assertFalse(s.w.reader.location_matches(s.destination,90))

    def test_toolbar_failures_do_not_assert_editing_or_reveal_text(self):
        for state in ("label","control","outside","empty","unreadable","different","changed","matched"):
            with self.subTest(state=state):
                s=self.make("Taobao")
                s.focus=s.address
                value={"empty":"","unreadable":None,"different":"私有内容"}.get(state,s.origin)
                reads=[]
                s.address.GetCurrentPropertyValue=lambda k:reads.append(k) or value
                if state=="label":
                    s.address.CurrentName="未知私人控件"
                elif state=="control":
                    s.address.CurrentIsPassword=True
                elif state=="outside":
                    s.parent=NS(CurrentControlType=50030)
                result=s.w.reader.location_status((s.origin,s.destination),90,
                            focus=s.edit if state=="changed" else s.address)
                self.assertEqual(result,state)
                self.assertEqual(len(reads),int(state in ("empty","unreadable","different","matched")))

    def test_only_browser_address_field_can_receive_fixed_url_and_only_exact_value_can_submit(self):
        for mode in ("wrong_control","inside_document","obscured","name","password","old","new","focus"):
            with self.subTest(mode=mode):
                s=self.make()
                if mode=="wrong_control":
                    s.address.CurrentControlType=50003
                elif mode=="inside_document":
                    s.parent=NS(CurrentControlType=50030)
                elif mode=="obscured":
                    s.address.CurrentBoundingRectangle.bottom=BOX[1]+1
                elif mode=="name":
                    s.address.CurrentName="网址搜索"
                elif mode=="password":
                    s.address.CurrentIsPassword=True
                elif mode=="focus":
                    s.on_action["focus_location"]=lambda:setattr(s,"focus",None)
                else:
                    which="focus_location" if mode=="old" else "type_address"
                    s.on_action[which]=lambda:setattr(s,"location","https://www.jd.com/account")
                with self.assertRaisesRegex(Hold,"^location_unconfirmed$"):
                    s.w.restore_storefront()
                self.assertEqual(s.operations,["focus_location"]+(["type_address"] if mode=="new" else []))
                self.assertIsNone(s.w.before)

    def test_verification_between_steps_prevents_further_dispatch(self):
        for i,step in enumerate(("focus_location","type_address","accept"),1):
            s=self.make()
            s.on_action[step]=lambda:setattr(s,"rows",[node("请完成验证")])
            with self.assertRaisesRegex(Hold,"^verification$"):
                s.w.restore_storefront()
            self.assertEqual(len(s.actions),i)
            self.assertIsNone(s.w.before)
            self.assertFalse(s.w.return_path)

    def test_gate_displayed_on_the_old_address_beats_a_navigation_timeout(self):
        for message,code in (("请完成验证","verification"),("账号异常","account_abnormal")):
            s=self.make()
            old=s.w.edge
            def notice():
                s.url=s.origin
                s.rows=[node(message)]
            s.on_action["accept"]=notice
            with self.assertRaisesRegex(Hold,"^"+code+"$"):
                s.w.restore_storefront()
            self.assertFalse(old.returning_home)
            self.assertIs(s.w.edge,old)
            self.assertLess(s.now,6)
            self.assertEqual(s.operations,["focus_location","type_address","accept"])

    def test_late_navigation_needs_no_second_location_input(self):
        s=self.make()
        document=s.document
        state=iter([s.origin,s.origin,"about:blank","",s.destination])
        def transition():
            s.url=next(state,s.destination)
            return document()
        s.on_action["accept"]=lambda:setattr(s.w.reader,"document",transition)
        s.w.restore_storefront()
        self.assertEqual(s.w.edge.current,(KEY,s.destination))
        self.assertFalse(s.w.entry_detail)
        self.assertEqual(s.operations,["focus_location","type_address","accept"])
        self.assertGreater(s.now,4)

    def test_banner_loading_last_moment_entry_search_uses_the_same_tab_without_navigation(self):
        for value in ("","商家推荐以外的输入"):
            s=self.make()
            s.value=value
            original=s.w.restore_storefront
            def loaded():
                s.has_search=True
                return original()
            s.w.restore_storefront=loaded
            if value:
                with self.assertRaisesRegex(Hold,"^unknown_input$"):
                    s.runner.search()
                self.assertEqual(s.operations,["focus_search"])
                self.assertEqual(s.value,value)
            else:
                s.runner.search()
                self.assertEqual(s.operations,["focus_search","type_search","search"])
                self.assertEqual(s.w.home,(KEY,s.origin,QUERY))
            self.assertTrue(s.w.entry_detail)
            self.assertIn("entry_search_ready",[e["stage"] for e in s.events])
            self.assertNotIn("home_ready",[e["stage"] for e in s.events])

    def test_empty_frame_or_lost_document_never_confirms_a_home_page_by_url_alone(self):
        for mode in ("delayed","blank","warning","displaced","lost","replaced","changed"):
            with self.subTest(mode=mode):
                s=self.make()
                old=s.w.edge
                seen=[]
                def snapshot():
                    box,url,rows=s.snapshot()
                    if url!=s.destination:
                        return box,url,rows
                    self.assertIs(old,s.w.edge)
                    self.assertTrue(s.w.entry_detail)
                    seen.append(url)
                    if mode=="displaced" and len(seen)==2:
                        s.tabs=[(k,not current,n) for k,current,n in TABS]
                    if mode=="warning" and len(seen)==2:
                        return box,url,[node("账号异常")]
                    if mode=="lost" and len(seen)==2:
                        raise Hold("no_document")
                    if mode=="replaced" and len(seen)==2:
                        raise native.DocumentReplaced("target_changed")
                    if mode=="changed" and len(seen)==2:
                        raise Hold("target_changed")
                    if mode=="blank" or mode=="delayed" and len(seen)<=2:
                        return box,url,[]
                    return box,url,rows
                s.w.reader.snapshot=snapshot
                errors={"blank":"return_unconfirmed","warning":"account_abnormal","displaced":"edge_scope",
                        "changed":"target_changed"}
                if mode in errors:
                    with self.assertRaisesRegex(Hold,"^"+errors[mode]+"$"):
                        s.w.restore_storefront()
                    self.assertTrue(s.w.entry_detail)
                    self.assertIs(s.w.edge,old)
                else:
                    self.assertTrue(s.w.restore_storefront())
                    self.assertIsNot(s.w.edge,old)
                    self.assertEqual(s.w.edge.current,(KEY,s.destination))
                    self.assertGreaterEqual(len(seen),4)
                self.assertFalse(old.returning_home)
                self.assertEqual(s.operations,["focus_location","type_address","accept"])

    def test_no_second_navigation_when_entry_state_is_incomplete(self):
        for field,value in (("returns",{(KEY,HOMES["JD"])}),("retreat",True),("at_entry",False),
                            ("landing",(KEY,ITEM["JD"])),("returning_home",True)):
            s=self.make()
            setattr(s.w.edge,field,value)
            with self.assertRaisesRegex(Hold,"^edge_scope$"):
                s.w.restore_storefront()
            self.assertFalse(s.actions)

    def test_unconfirmed_location_or_wrong_tab_does_not_retry_or_return_by_history(self):
        for mode in ("stalled","other","another_tab","login"):
            with self.subTest(mode=mode):
                s=self.make()
                def arrived():
                    if mode=="another_tab":
                        s.tabs=[(k,not current,n) for k,current,n in TABS]
                    else:
                        s.url=dict(stalled=s.origin,other="https://item.jd.com/459.html",
                                   login="https://passport.jd.com/new/login.aspx")[mode]
                s.on_action["accept"]=arrived
                error=dict(stalled="return_unconfirmed",login="signin").get(mode,"edge_scope")
                with self.assertRaisesRegex(Hold,"^"+error+"$"):
                    s.w.restore_storefront()
                self.assertEqual(s.operations,["focus_location","type_address","accept"])
                self.assertFalse(s.w.return_path)
                self.assertFalse(s.w.edge.returning_home)
                self.assertIsNone(s.w.before)

    def test_revisiting_entry_item_as_a_candidate_preserves_the_intermediate_list(self):
        for stop_at_list in (True,False):
            with self.subTest(stop_at_list=stop_at_list):
                s=self.make(search=True)
                w=s.w
                s.runner.search()
                s.runner.result_page(previous="home")
                original=list(w.return_path)
                # A => list => A => C. The same address A appears twice in
                # this one tab. The first Back must never consume both A's.
                w.edge.expect("detail")
                s.url=s.origin
                w.record_page(w.observe())
                self.assertFalse(w.entry_page(s.origin,"detail"))
                w.edge.expect("variant")
                s.url="https://item.jd.com/589.html"
                w.record_page(w.observe())
                if stop_at_list:
                    self.assertTrue(w.return_results(KEY,w.last))
                    self.assertEqual(s.operations.count("back"),2)
                    self.assertEqual(w.return_path,original)
                    self.assertFalse(w.edge.at_entry)
                w.confirm_line()
                w.next_line(w.check)
                self.assertEqual(s.operations.count("back"),3)
                self.assertEqual(w.return_path,[original[0]])
                self.assertTrue(w.entry_page(s.origin,"detail"))
                self.assertEqual(w.previous_query,QUERY)

    def test_tampered_detail_entry_stops_before_back(self):
        s=self.make(search=True)
        w=s.w
        s.runner.search()
        s.runner.result_page(previous="home")
        w.confirm_line()
        w.home=(KEY,"https://item.jd.com/776.html",QUERY)
        w.return_path[0]=w.home[:2]
        with self.assertRaisesRegex(Hold,"^return_unconfirmed$"):
            w.next_line(w.check)
        self.assertNotIn("back",s.operations)
