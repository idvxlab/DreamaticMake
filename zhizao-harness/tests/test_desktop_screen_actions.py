"""Offline viewport decisions with a single native link per listing."""
from dataclasses import replace
import unittest

from test_desktop_screen import fixture
from test_desktop_selection import BOX, TITLE, Hold, row
from desktop_screen import screen_step, screen_scroll_targets, verified_screen_scroll


def cards(actions, site="Taobao"):
    f = fixture(actions, site)
    f.card = row(TITLE+" ¥48 200+人付款", (330,350,596,708), 50005, product=f.product)
    f.raw = [f.card]
    return f


def step(f):
    return screen_step(f.runner, f.observe(), lambda n:True)


class WholeTileActions(unittest.TestCase):
    def test_preview_checks_all_targets_and_masks_both_ends_of_capture(self):
        from desktop_screen import _capture
        from unittest.mock import patch
        f=cards([])
        f.color="black"
        tick=row("08",(715,430,742,457))
        f.raw.append(tick)
        def preview(window,area,verify):
            verify(window.observe())
            image=window.picture(area)
            window.raw[1]=replace(tick,name="地址")
            verify(window.observe())
            return image
        with patch.object(type(f),"listing_preview",preview,create=True):
            image,_,options,area=_capture(f.runner,f.observe(),lambda n:True)
            self.assertEqual(len(options),1)
            x=int((725-area[0])*image.width/(area[2]-area[0]))
            y=int((442-area[1])*image.height/(area[3]-area[1]))
            self.assertEqual(image.getpixel((x,y)),(255,255,255))
        def swapped(window,area,verify):
            window.raw[0]=replace(f.card,product=f.product+"7")
            verify(window.observe())
            raise AssertionError("changed target was not rejected")
        with patch.object(type(f),"listing_preview",swapped,create=True), self.assertRaisesRegex(Hold,"changes"):
            _capture(f.runner,f.observe(),lambda n:True)

    def test_hover_cannot_turn_a_click_into_a_promoted_link(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        import desktop_window as native
        from zhizao.m2_desktop_views import result_titles
        self.enterContext(patch.object(native.win,"front"))
        self.enterContext(patch.object(native,"sleep"))
        f=cards([])
        link=replace(f.card,product="",name="微型滑块和导轨组合")
        ad=replace(link,browse_only=True)
        nested=replace(link,box=(353,510,552,550),product=f.product)
        self.assertFalse(result_titles(BOX,[ad,nested]))
        w=object.__new__(native.Window)
        w.site,w.attached,w.edge=f.site,True,SimpleNamespace(retreat=False)
        w.h,w.pid,w.driver,w.reader,w.check=123,456,Mock(),Mock(),Mock()
        sent=[]
        def click(*args):
            w.before()
            w.before()
            sent.append(args)
        w.driver.click.side_effect=click
        w.reader.snapshot.side_effect=[(BOX,f.results,[link]),(BOX,f.results,[ad])]
        w.reader.hits_node.return_value=True
        with self.assertRaisesRegex(Hold,"obscured"):
            w.deliver((BOX,f.results,[link]),"click",target=link,point=link.center)
        self.assertFalse(sent)

    def test_promoted_cards_are_scroll_only_even_when_no_direct_links_are_visible(self):
        import desktop_native as native
        from desktop_window import Window
        f=cards(["scroll"])
        ad=replace(f.card,product="",browse_only=True)
        f.raw=[ad]
        self.assertEqual(step(f),("scroll",None))
        context=f.decisions[0][0]
        self.assertEqual(context["scroll_only"],1)
        self.assertFalse(context["options"])
        self.assertNotIn("open",context["allowed"])
        self.assertEqual(f.actions,["scroll"])
        w=object.__new__(Window)
        with self.assertRaisesRegex(Hold,"target_changed"):
            w.deliver(f.observe(),"click",target=ad,point=ad.center)
        hot=replace(ad,name=ad.name+" 搜同款 收藏",box=(*ad.box[:3],ad.box[3]+32))
        self.assertEqual(verified_screen_scroll(BOX,[ad],[hot],ad,ad.center,"Taobao"),hot)
        for broken in (replace(ad, name="危险商品 ¥5 2人付款 加入购物车"),replace(ad,browse_only=False),
                       replace(ad,name=ad.name.replace("R8","R7")),replace(ad,focused=True)):
            self.assertIsNone(verified_screen_scroll(BOX,[ad],[broken],ad,ad.center,"Taobao"))
        prefix="https://click.simba.taobao.com/cc_im?"
        self.assertTrue(native.promoted_surface(prefix+"example", "Taobao"))
        for url in (prefix.replace(".com/",".com.invalid/"),prefix.replace("https","http"),
                    prefix.replace("cc_im","other"),prefix.replace(".com/",".com@other/")):
            self.assertFalse(native.promoted_surface(url,"Taobao"))
        self.assertFalse(native.promoted_surface(prefix,"JD"))

    def test_only_confirmed_hover_refusal_can_replan_on_another_link(self):
        for cause in ("guard","unconfirmed","account"):
            f=cards(["open","open"])
            other=replace(f.card,box=(660,350,926,708),
                          name="机电配件 小滑块 ¥10 5人付款",product=f.product+"6")
            f.raw.append(other)
            attempts=[]
            def deliver(view,action,*,target,point):
                attempts.append(target.product)
                if len(attempts)==1:
                    if cause!="unconfirmed":
                        f.listing_refusal="悬停后未命中同一商品"
                    if cause=="account":
                        f.raw.append(row("账号存在异常"))
                    raise Hold("obscured")
                self.assertEqual(target,other)
                f.actions.append("open")
            f.deliver=deliver
            if cause=="guard":
                self.assertEqual(f.runner.shortlist().product,other.product)
                self.assertEqual(attempts,[f.product,other.product])
                self.assertEqual(f.actions,["open","detail"])
                self.assertEqual(f.decisions[1][0]["previous"],"hover_refused")
                self.assertEqual(len(f.decisions[1][0]["options"]),1)
                self.assertNotIn(f.product,f.runner.seen_products)
                self.assertFalse(f.runner.navigation.outcomes)
            else:
                with self.assertRaisesRegex(Hold,"obscured" if cause=="unconfirmed" else "account_abnormal"):
                    f.runner.shortlist()
                self.assertEqual(attempts,[f.product])
                self.assertFalse(f.actions)

    def test_native_wheel_verifies_the_hovered_tile_and_fails_closed_on_overlay(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        import desktop_window as native
        self.enterContext(patch.object(native.win, "front"))
        self.enterContext(patch.object(native, "sleep"))
        f = cards([])
        n = f.card
        w = object.__new__(native.Window)
        w.site,w.attached,w.edge = f.site,True,SimpleNamespace(retreat=False)
        w.h,w.pid,w.driver,w.reader,w.check = 123,456,Mock(),Mock(),Mock()
        sent = []
        def wheel(*args):
            w.before()
            w.before()
            sent.append(args)
        w.driver.scroll.side_effect = wheel
        hot = replace(n,box=(323,342,604,774),name=n.name+" 搜同款 收藏")
        blocked = row("确认付款",(430,490,530,590),50000)
        w.reader.snapshot.side_effect = [f.observe(), (BOX,f.results,[hot])]
        w.reader.hits_node.return_value = True
        w.deliver(f.observe(),"scroll",target=n,point=n.center,dy=350)
        self.assertEqual(sent,[(*n.center,350)])
        w.reader.hits_node.assert_called_with(hot,n.center)
        for rows in ([hot,blocked],[replace(hot,product=n.product+"7")],
                     [hot,row("完成安全验证",role=50000)]):
            w.reader.snapshot.side_effect = [f.observe(), (BOX,f.results,rows)]
            with self.assertRaises(Hold):
                w.deliver(f.observe(),"scroll",target=n,point=n.center,dy=350)
            self.assertEqual(sent,[(*n.center,350)])
            self.assertIsNone(w.before)
        w.driver.click.assert_not_called()

    def test_no_text_nodes_wheel_is_available_even_when_a_video_advances(self):
        def animate(f):
            f.color = "blue"
            return "scroll"
        for site in ("Taobao","JD"):
            f = cards([animate, "scroll"], site)
            self.assertEqual(step(f), ("scroll",None))
            self.assertIn("scroll", f.decisions[0][0]["allowed"])
            self.assertEqual(f.actions, ["scroll"])
            with self.assertRaisesRegex(Hold,"unconfirmed"):
                step(f)
            self.assertEqual(f.actions, ["scroll"])

    def test_approved_scroll_rechecks_actual_link_even_after_hover(self):
        f = cards([])
        n = f.card
        hot = replace(n, box=(323,342,604,774), name=n.name+" 搜同款 收藏 不感兴趣关闭图标")
        def check(rows, point=n.center):
            return verified_screen_scroll(BOX,f.raw,rows,n,point,f.site)
        self.assertEqual(check([hot]),hot)
        self.assertIsNone(check([hot], (n.center[0]+3,n.center[1])))
        for item in (replace(hot, product=n.product+"3"),replace(hot, focused=True),
                     replace(hot, name=hot.name+" 立即付款"),replace(hot, box=(294,340,566,718))):
            self.assertIsNone(check([item]))
        for overlay in (row("跳转",(400,470,570,615),50005),row("收藏",(400,470,570,615),50000),
                        row("打开",role=50032),row("输入",role=50004,props="expanded=true")):
            self.assertIsNone(check([hot,overlay]))

    def test_no_trial_on_unverified_link_or_covered_point(self):
        f = cards([])
        n = f.card
        for rows in ([replace(n,product="")],[replace(n,product="https://other.invalid/")],
                     [replace(n,name=n.name+" 购物车")],[replace(n,box=(5,101,175,412))],
                     [n,row("操作",(320,320,630,720),50000)],
                     [row("机电配件",(390,444,540,480)),replace(n,product="")]):
            self.assertFalse(list(screen_scroll_targets(BOX,rows,"Taobao")))
        self.assertFalse(list(screen_scroll_targets(BOX,[n],"JD")))

    def test_wheel_refused_before_dispatch_does_not_consume_action(self):
        f = cards(["scroll"])
        def deliver(*args,**kwargs):
            raise Hold("changes")
        f.deliver = deliver
        with self.assertRaisesRegex(Hold,"changes"):
            step(f)
        self.assertFalse(f.runner.navigation.scrolled)
        self.assertFalse(f.actions)

    def test_open_keeps_original_number_and_does_not_require_other_cards_to_stand_still(self):
        def change(f):
            f.raw[1] = replace(f.raw[1],name="机电配件 小滑块 ¥10 5人付款")
            return "open"
        f = cards([change])
        f.raw.append(replace(f.card, box=(660,350,926,708),
                             name="机电配件 小滑块 ¥10 4人付款", product=f.product+"6"))
        self.assertEqual(step(f)[1].product,f.product)
        self.assertEqual(f.actions,["open","detail"])

    def test_reject_changed_target_or_new_overlay_and_never_mark_seen_on_refusal(self):
        def change(f):
            f.raw[0] = replace(f.card,product=f.product+"9")
            return "open"
        def overlay(f):
            f.raw.append(row("立即购买", f.card.box, 50000))
            return "open"
        for decision in (change,overlay):
            f = cards([decision])
            with self.assertRaisesRegex(Hold, "changes"):
                step(f)
            self.assertFalse(f.actions or f.runner.seen_titles)
        f = cards(["open"])
        f.deliver = lambda *a,**kw: (_ for _ in ()).throw(Hold("obscured"))
        with self.assertRaisesRegex(Hold,"obscured"):
            step(f)
        self.assertFalse(f.runner.seen_titles)
        self.assertEqual(f.runner.navigation.previous,"start")
