"""Input changes, visible obstruction and end-of-round return (no live browser)."""
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch
import sys

sys.path.append(str(Path(__file__).resolve().parents[1]/"tools"))
import desktop_native as win
from desktop_native import Node,Hold
from desktop_window import Window
from desktop_selection import Selection


FIELD=Node(50004,"搜索",(120,121,510,164),True,"")
BUTTON=Node(50000,"搜索",(515,120,590,165),False,"")
AD=Node(50000,"关闭广告",(540,130,568,161),False,"")
HOME=((0,80,1600,960),"https://www.jd.com/",[FIELD,BUTTON])
def job(view):
    s=object.__new__(Selection)
    s.attached=True
    s.dismissed=False
    s.window=Mock()
    s.window.observe.return_value=view
    s.window.hit.return_value=True
    s.site="JD"
    s.sleep=s.note=Mock()
    return s


class BlockerTests(TestCase):
    def test_standard_home_paths_still_block_credentials_and_redirects(self):
        from zhizao.m2_desktop_guard import classify
        for root in ("index.php","index.html","index.htm"):
            url="https://www.taobao.com/"+root
            self.assertEqual(classify(url+"?spm=abc",[],"Taobao"),"home")
            for unsafe in ("?redirecturl=https://example.org","/other","#checkout","?action=buy"):
                self.assertNotEqual(classify(url+unsafe,[],"Taobao"),"home")
            self.assertNotEqual(classify(url,[],"JD"),"home")
        self.assertNotEqual(classify("https://www.jd.com/index.php",[],"JD"),"home")

    def test_dismiss_only_one_stable_explicit_ad_control(self):
        view=(*HOME[:2],[*HOME[2],AD])
        j=job(view)
        self.assertTrue(j.dismiss_banner("home",view))
        j.window.deliver.assert_called_once_with(view,"click",target=AD,point=AD.center)
        self.assertFalse(j.dismiss_banner("home",view))
        self.assertEqual(j.window.deliver.call_count,1)

    def test_never_uses_generic_close_or_clicks_after_page_change(self):
        for text in ("关闭","×","确认","关闭验证","立即领取","登录","关闭广告并购买","允许"):
            view=(*HOME[:2],[*HOME[2],Node(50000,text,AD.box,False,"")])
            j=job(view)
            self.assertFalse(j.dismiss_banner("home",view))
            j.window.deliver.assert_not_called()
        view=(*HOME[:2],[*HOME[2],AD])
        for second in (HOME,(*HOME[:2],[*view[2],AD]),(*HOME[:2],[*view[2],Node(50020,"账号异常",AD.box,False,"")])):
            j=job(second)
            try:
                self.assertFalse(j.dismiss_banner("home",view))
            except Hold as e:
                self.assertEqual(str(e),"account_abnormal")
            j.window.deliver.assert_not_called()


class InputTests(TestCase):
    def test_parameter_alignment_refuses_changed_frames_even_at_same_coordinates(self):
        from dataclasses import replace
        tab=Node(50000,"商品参数",(130,460,260,492),False,"selected=true")
        sku=Node(50000,"尺寸 A",(980,200,1100,240),False,"pressed=true")
        detail=(HOME[0],"https://item.jd.com/123456789.html",[tab,sku])
        for mode in ("same","variant","overlay","focus","gate","miss"):
            with self.subTest(mode=mode),patch.object(win,"front"),patch("desktop_window.sleep"):
                w=Mock(attached=True,site="JD",edge=SimpleNamespace(retreat=False))
                current=list(detail[2])
                if mode=="variant":
                    current[1]=replace(sku,props="pressed=false")
                elif mode=="focus":
                    current.append(replace(FIELD,focused=True))
                elif mode=="overlay":
                    current.append(AD)
                elif mode=="gate":
                    current.append(replace(AD,name="请完成验证"))
                w.reader.snapshot.return_value=(*detail[:2],current)
                w.reader.hits_node.return_value=mode!="miss"
                sent=[]
                def scroll(*args):
                    w.before()
                    sent.append(args)
                w.driver.scroll.side_effect=scroll
                def align():
                    Window.deliver(w,detail,"scroll",target=tab,point=tab.center,dy=220)
                if mode=="same":
                    align()
                else:
                    with self.assertRaisesRegex(Hold,{"gate":"verification","miss":"obscured"}.get(mode,"changes")):
                        align()
                self.assertEqual(len(sent),int(mode=="same"))
                self.assertIsNone(w.before)
                w.driver.click.assert_not_called()

    def test_unreadable_value_and_focus_change_during_value_read_are_distinct(self):
        for mode in ("empty","text","missing","changed"):
            with self.subTest(mode=mode):
                reader=object.__new__(win.Reader)
                reader.authorize=Mock()
                doc=SimpleNamespace(CurrentControlType=50030)
                reader.document=lambda:(doc,HOME[0],HOME[1])
                edit=SimpleNamespace(CurrentControlType=50004,CurrentIsPassword=False,CurrentHasKeyboardFocus=True,
                     CurrentBoundingRectangle=SimpleNamespace(**dict(zip(("left","top","right","bottom"),FIELD.box))))
                api=reader.a=Mock()
                api.GetFocusedElement.return_value=edit
                api.CompareElements.side_effect=lambda left,right:left is right
                api.ControlViewWalker.GetParentElement.return_value=doc
                def read(_):
                    if mode=="changed":
                        api.GetFocusedElement.return_value=Mock()
                    return {"empty":"","text":"推荐文字","missing":None,"changed":"不稳定的值"}[mode]
                edit.GetCurrentPropertyValue=read
                if mode in ("empty","text"):
                    self.assertEqual(reader.focused_edit(FIELD.box),(FIELD.box,read(0)))
                else:
                    with self.assertRaisesRegex(Hold,"input_unreadable" if mode=="missing" else "field_focus_changed"):
                        reader.focused_edit(FIELD.box)

    def test_manual_gate_timeout_keeps_exact_cause_and_never_dispatches(self):
        from threading import Event
        for gate in ("signin","verification"):
            j=object.__new__(Selection)
            j.window=Mock()
            j.window.observe.side_effect=Hold(gate)
            j.control=SimpleNamespace(batch=True,resume=Event())
            j.site="JD"
            j.check=Mock()
            j.note=Mock()
            j.sleep=Mock()
            j.clock=Mock(side_effect=[0,1,481])
            with self.assertRaisesRegex(Hold,"^"+gate+"_timeout$"):
                j.wait("detail")
            j.window.deliver.assert_not_called()

    def test_input_guard_never_attributes_a_dom_change_to_a_person(self):
        for edit,reason in (((FIELD.box,"推荐填词"),"query_changed"),((BUTTON.box,""),"field_changed")):
            w=Mock(attached=True,site="JD",edge=SimpleNamespace(retreat=False))
            w.reader.snapshot.return_value=HOME
            w.focused.return_value=edit
            w.driver.type_text.side_effect=lambda _:w.before()
            with patch.object(win,"front"),patch("desktop_window.sleep"),self.assertRaisesRegex(Hold,reason):
                Window.deliver(w,HOME,"input",text="测试词",edit=(FIELD.box,""))
            self.assertIsNone(w.before)

    def test_transient_focus_rebind_rechecks_without_typing(self):
        w=Mock(attached=True,last=HOME)
        w.reader.focused_edit.side_effect=[Hold("field_focus_changed"),(FIELD.box,"")]
        with patch.object(win,"front"),patch("desktop_window.sleep"):
            self.assertEqual(Window.focused(w),(FIELD.box,""))
        self.assertEqual(w.reader.focused_edit.call_count,2)
        w.deliver.assert_not_called()

    def test_return_only_clears_proven_previous_text(self):
        for value in ("本轮检索词","","个人输入"):
            w=Mock(attached=True,home=((1,),HOME[1],"本轮检索词"),previous_query="本轮检索词",line_tab=(1,))
            w._public_view.return_value=(HOME,"home")
            w.focused.side_effect=[(FIELD.box,value),(FIELD.box,"")]
            if value=="个人输入":
                with self.assertRaisesRegex(Hold,"unknown_input"):
                    Window.release_home(w,Mock())
            else:
                Window.release_home(w,Mock())
            self.assertEqual([c.args[1] for c in w.deliver.call_args_list],
                             ["click","clear_previous"] if value=="本轮检索词" else ["click"])
