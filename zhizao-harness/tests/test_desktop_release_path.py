"""Exercise final Taobao release with simulated native tabs only."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import test_desktop_return as route
import test_desktop_selection as shop
from desktop_edge import Scope
from desktop_native import Hold
from desktop_window import Window
import desktop_return as nav


class TaobaoRelease(TestCase):
    def setUp(self):
        self.enterContext(patch.object(nav,"sleep",lambda _:None))
        self.enterContext(patch("desktop_window.sleep",lambda _:None))

    def attached(self,*,unrelated=True):
        f=shop.Script("Taobao")
        start=route.A,f.home
        w=route.FakeWindow([start],f.site)
        if not unrelated:
            del w.pages[route.OTHER]
        w.home=(*start,shop.QUERY)
        w.pages[route.A]=(shop.BOX,f.home,[f.field,f.submit])
        native_tabs=w._batch_tabs
        w._tabs=lambda:native_tabs()[0]
        w.edge=Scope(f.site,w._tabs(),f.home)
        def guarded_tabs():
            w.edge.check_tab(w._tabs())
            return native_tabs()
        w._batch_tabs=guarded_tabs
        w.reader=SimpleNamespace(a=SimpleNamespace(GetFocusedElement=lambda:None))
        w.return_report=Mock()
        w.allow_return=lambda *p:w.edge.allow_return(p,w.return_path)
        w.finish_return=lambda *p:Window.finish_return(w,*p)
        w.close_child=lambda *a:Window.close_child(w,*a)
        w.next_line=lambda check,*,reuse:Window.next_line(w,check,reuse=reuse)
        w.hit=f.hit
        w.store_hit_point=lambda n:Window.store_hit_point(w,n)
        w.check_store_focus=lambda *a:Window.check_store_focus(w,*a)
        w.focused=f.focused
        f.value=shop.QUERY
        def input_at_home(view,action,**kwargs):
            self.assertEqual((w.selected,view[1]),start)
            self.assertEqual(w.edge.current,start)
            if action=="clear_previous":
                self.assertEqual(kwargs["edit"],(f.field.box,shop.QUERY))
                f.value=""
            else:
                self.assertEqual((action,kwargs["target"]),("click",f.field))
            w.actions.append(action)
        w.deliver=input_at_home
        def observe():
            w.edge.check_tab(w._tabs())
            self.assertNotEqual(w.selected,route.OTHER)
            w.edge.check(w._tabs(),w.pages[w.selected][1])
        w.interrupt=observe
        def close_command(key):
            def invoke():
                self.assertEqual(key,w.selected)
                self.assertNotIn(key,w.edge.borrowed)
                w.actions.append(("close",key))
                del w.pages[key]
                # A browser can activate a neighbouring tab instead of the
                # opener. This must never authorize inspection of that tab.
                w.selected=route.OTHER if key==route.B and unrelated else w.edge.children[key][0]
            return invoke
        w._tab_close_command=Mock(side_effect=close_command)
        w.edge.expect("results",shop.QUERY)
        w.selected=w.line_tab=route.B
        w.pages[route.B]=w.last=(shop.BOX,f.results,[f.field,f.submit,f.card])
        w.return_path.append(w.edge.confirm(w._tabs(),f.results))
        return w

    def visit(self,w,i,*,switch=False):
        w.edge.expect("detail")
        url="https://item.taobao.com/item.htm?id="+str(7100+i)
        w.selected=route.C
        w.pages[route.C]=w.last=route.page(url)
        w.return_path.append(w.edge.confirm(w._tabs(),url))
        if switch:
            w.edge.expect("variant")
            url+="&skuId=445"
            w.pages[route.C]=w.last=route.page(url)
            w.return_path.append(w.edge.confirm(w._tabs(),url))
        Window.confirm_line(w)

    def test_three_visits_then_release_selects_only_confirmed_home(self):
        w=self.attached()
        for i in range(3):
            self.visit(w,i,switch=i<2)
            if i<2:
                nav.return_results(w,route.B,w.last)
        Window.release_home(w,Mock())
        self.assertEqual(w.actions,[("close",route.C)]*3+[("select",route.A),"click","clear_previous"])
        self.assertEqual(w.edge.current,w.home[:2])
        self.assertFalse(w._releasing_home)
        self.assertEqual(w.return_path,[w.edge.start])
        self.assertEqual(w.edge.known,{route.A,route.OTHER,route.B})
        self.assertEqual(w._tab_close_command.call_count,3)
        self.assertEqual([call.args[0] for call in w.return_report.call_args_list],
                         ["tab_closed"]*3+["kept_tab"])

    def test_only_one_possible_destination_remains_disposable(self):
        w=self.attached(unrelated=False)
        self.visit(w,1)
        Window.release_home(w,Mock())
        self.assertEqual(w.actions,[("close",route.C),("close",route.B),"click","clear_previous"])
        self.assertEqual(w.edge.known,{route.A})

    def test_reuse_between_materials_keeps_one_list_without_visiting_home(self):
        w=self.attached()
        for i in range(5):
            self.visit(w,i,switch=True)
            Window.next_line(w,Mock(),reuse=True)
            self.assertEqual(w.reuse_form,w.edge.current)
            self.assertEqual(w.edge.current[0],route.B)
            self.assertEqual(w.edge.known,{route.A,route.OTHER,route.B})
        self.assertEqual(w.actions,[("close",route.C)]*5)
        self.assertNotIn("kept_tab",[call.args[0] for call in w.return_report.call_args_list])
        Window.confirm_line(w)
        Window.release_home(w,Mock())
        self.assertEqual(w.actions[-3:],[("select",route.A),"click","clear_previous"])
        self.assertEqual([call.args[0] for call in w.return_report.call_args_list].count("kept_tab"),1)

    def test_unrecognized_edit_prevents_the_final_switch(self):
        w=self.attached()
        w.reader.a.GetFocusedElement=lambda:SimpleNamespace(CurrentHasKeyboardFocus=True,CurrentControlType=50004)
        w.reader.focused_edit=lambda expected:(expected,"个人输入")
        with self.assertRaisesRegex(Hold,"^entry_input_focused$"):
            Window.release_home(w,Mock())
        self.assertFalse(w.actions)
        self.assertFalse(w._releasing_home)
        w._tab_close_command.assert_not_called()

    def test_original_tab_interruption_cannot_authorize_another_action(self):
        for reason in ("changed","verification","unrelated","extra"):
            w=self.attached()
            original=w.select
            def select(key):
                original(key)
                if reason=="changed":
                    w.pages[key]=route.page("https://www.taobao.com/?x=1")
                elif reason=="verification":
                    w.pages[key]=route.page(w.home[1],"请完成安全验证")
                elif reason=="unrelated":
                    w.selected=route.OTHER
                else:
                    w.pages[(98,)]=route.page(w.home[1])
            w.select=select
            with self.subTest(reason=reason),self.assertRaises(Hold):
                Window.release_home(w,Mock())
            self.assertEqual(w.actions,[("select",route.A)])
            self.assertFalse(w._releasing_home)
            w._tab_close_command.assert_not_called()
