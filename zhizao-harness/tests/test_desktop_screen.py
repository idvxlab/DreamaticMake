"""No real browser. The control boundary and visual prompt are production code."""
from types import SimpleNamespace
import unittest
from test_desktop_selection import Script, row, TITLE, BOX, Hold, views
from test_desktop_navigation import runner
from desktop_screen import screen_step


def fixture(actions, site="Taobao"):
    f = runner([], scope=Script(site))
    f.runner.attached = f.runner.submitted = True
    f.runner.tried = [f.runner.query]
    f.view = "results"
    f.card = row(TITLE,(310,540,609,577))
    f.raw = [f.field, f.submit, f.card]
    f.observe = lambda: (BOX, f.results, list(f.raw))
    f.record_page = lambda s: None
    f.edge = SimpleNamespace(expect=lambda page: f.actions.append(page))
    steps = iter(actions)
    def policy(stage, data, image):
        assert stage == "navigate_screen"
        f.decisions.append((data, image))
        step = next(steps)
        if callable(step):
            step = step(f)
        if isinstance(step, dict):
            return step, {}
        return dict(action=step, index=int(step=="open")), dict(usage=dict(input_tokens=2,output_tokens=1))
    f.runner.model = policy
    return f


class ScreenNavigation(unittest.TestCase):
    def test_unknown_link_cannot_lend_a_text_target(self):
        f=fixture(["open"])
        f.raw.append(row("店铺跳转",(270,512,640,610),50005))
        with self.assertRaisesRegex(Hold,"unconfirmed"):
            f.runner.shortlist()
        self.assertFalse(f.actions)

    def test_blocked_answer_cannot_hide_a_real_account_warning(self):
        def blocked(f):
            f.raw.append(row("账号存在异常"))
            return "blocked"
        f=fixture([blocked])
        with self.assertRaisesRegex(Hold,"account_abnormal"):
            f.runner.shortlist()
        self.assertFalse(f.actions)

    def test_ticker_outside_a_confirmed_listing_does_not_move_the_click(self):
        from PIL import ImageDraw
        f=fixture(["open"])
        f.card=row(TITLE+" ¥ 48 200+人付款",(250,315,544,675),50005,product=f.product)
        f.raw=[f.card]
        original=f.picture
        def picture(area):
            img=original(area)
            if len(f.captures)>1:
                ImageDraw.Draw(img).rectangle((700,30,810,90),fill="black")
            return img
        f.picture=picture
        self.assertEqual(f.runner.shortlist().product,f.product)
        self.assertEqual(f.actions,["open","detail"])

    def test_hover_must_preserve_entire_listing_and_hit_outside_buttons(self):
        from dataclasses import replace
        from desktop_screen import link_after_hover
        f=fixture([])
        original=row(TITLE+" ¥39 100人付款",(200,300,402,640),50005,product=f.product)
        hot=replace(original,name="对比 "+original.name+" 搜同款 收藏",box=(193,291,413,704))
        check=lambda rows,p=(300,465):link_after_hover(original,rows,p,f.site)
        self.assertEqual(check([hot]),hot)
        decorated=replace(hot,name=original.name+" 搜同款 收藏 不感兴趣关闭图标")
        self.assertEqual(check([decorated]),decorated)
        self.assertIsNone(check([replace(decorated,name=decorated.name+" 确认付款")]))
        for other in (replace(hot,product=f.product+"1"),replace(hot,name=hot.name+" 继续付款"),
                      replace(hot,name=hot.name.replace("R8","R7")),replace(hot,box=(190,250,485,720))):
            self.assertIsNone(check([other]))
        self.assertIsNone(check([hot,hot]))
        self.assertIsNone(check([hot,row("立即购买",(250,450,390,490),50000)]))
        self.assertIsNone(check([hot], (300,610)))

    def test_partial_tile_keeps_only_visible_clickable_area(self):
        f=fixture(["open"])
        f.card=row(TITLE+" ¥ 48 200+人付款",(66,239,364,555),50005,product=f.product)
        f.raw=[f.card]
        card=f.runner.shortlist()
        self.assertGreater(card.box[1],f.card.box[1])
        self.assertEqual(views.title_target(card),f.card)
        self.assertEqual(f.actions,["open","detail"])

    def test_native_card_with_public_sales_and_real_link(self):
        f=fixture(["open"])
        f.card=row(TITLE+" ¥ 23 .80 1.2万+人付款 工厂店",(280,380,535,768),50005,product=f.product)
        f.raw=[f.card]
        self.assertFalse(views.public(f.card.name))
        self.assertFalse(views.cards(BOX,f.raw,f.runner.query))
        chosen=f.runner.shortlist()
        self.assertEqual(views.title_target(chosen),f.card)
        self.assertEqual(chosen.product,f.product)
        self.assertEqual(f.decisions[0][0]["options"],[TITLE])
        self.assertEqual(f.actions,["open","detail"])
        self.assertEqual(views.recipient(BOX,[f.header],chosen,f.product,f.site),f.header)
        self.assertIsNone(views.recipient(BOX,[f.header],chosen,f.product+"1",f.site))

    def test_sales_exception_never_includes_payment_or_account_controls(self):
        from desktop_screen import _listing
        f=fixture([])
        for suffix in ("去付款","12人付款 立即付款","12人付款 账号","12人付款 购物车","12人付款 收货地址"):
            self.assertIsNone(_listing(row(TITLE+" ¥20 "+suffix,role=50005,product=f.product), f.site))
        for url in ("","https://example.com/item.htm?id=1","https://item.jd.com/15.html"):
            self.assertIsNone(_listing(row(TITLE+" ¥20 1人付款",role=50005,product=url),f.site))

    def test_no_grid_open_from_masked_viewport(self):
        f = fixture(["open"])
        self.assertFalse(views.result_titles(BOX,f.raw))
        self.assertFalse(views.result_grid(BOX,f.raw))
        f.raw.append(row("配送至 测试地址",(200,630,300,650)))
        card = f.runner.shortlist()
        self.assertEqual(card.name,TITLE)
        self.assertEqual(f.actions,["open","detail"])
        self.assertEqual(f.runner.usage,dict(model_calls=1,input_tokens=2,output_tokens=1))
        data,image = f.decisions[0]
        self.assertEqual(data["options"],[TITLE])
        self.assertNotIn("测试地址",str(data))
        l,t,r,b = f.captures[0][1]
        self.assertGreater(t,f.field.box[3])
        self.assertGreater(image.width,800)
        self.assertEqual(image.getpixel((int((250-l)*image.width/(r-l)),int((640-t)*image.height/(b-t)))),(255,255,255))

    def test_visible_text_split_across_highlight(self):
        f=fixture(["open"])
        f.card=row(" 平稳滑动 导轨用 R8",(330,528,530,558))
        f.raw=[row("微型直",(210,528,270,558)),row("线轴承",(270,528,330,558)),f.card]
        card=f.runner.shortlist()
        self.assertEqual(card.name,TITLE)
        self.assertEqual(views.title_target(card),f.card)
        self.assertEqual(f.actions,["open","detail"])

    def test_loading_without_any_title_asks_model_and_never_resubmits(self):
        def loaded(f):
            f.raw.append(f.card)
            return "wait"
        f=fixture(["wait",loaded,"open"])
        f.raw=[f.field,f.submit,row("正在加载",(350,555,485,580))]
        self.assertEqual(f.runner.shortlist(), f.card)
        self.assertNotIn("open",f.decisions[0][0]["allowed"])
        self.assertEqual(f.actions,["open","detail"])
        self.assertEqual(f.runner.steps,3)

    def test_no_free_click_or_unsigned_destination(self):
        for answer in (dict(action="open",index=0),dict(action="open",index=True),
                       dict(action="open",index=1,x=400),dict(action="purchase",index=0)):
            f=fixture([answer])
            with self.assertRaisesRegex(Hold,"unconfirmed"):
                f.runner.shortlist()
            self.assertFalse(f.actions)
        for node in (row(TITLE,(310,540,609,577),50000),row(TITLE,(310,540,609,577),50005),
                     row(TITLE+"加入购物车",(310,540,609,577))):
            f=fixture(["open"])
            f.raw=[node]
            with self.assertRaisesRegex(Hold,"unconfirmed"):
                f.runner.shortlist()
            self.assertFalse(f.actions)

    def test_changed_pixels_invalidate_decision(self):
        def change(f):
            f.color="red"
            return "open"
        f=fixture([change,"blocked"])
        with self.assertRaisesRegex(Hold,"screen_blocked"):
            f.runner.shortlist()
        self.assertFalse(f.actions)
        self.assertEqual(f.runner.steps,2)

    def test_two_wait_limit_and_scroll_once(self):
        for actions in (["wait","wait","wait"],["scroll","scroll"]):
            f=fixture(actions)
            with self.assertRaisesRegex(Hold,"unconfirmed"):
                f.runner.shortlist()
            self.assertEqual(f.actions,["scroll"] if actions[0]=="scroll" else [])

    def test_guards_before_capture_and_after_reasoning(self):
        for dangerous in (row("请完成安全验证"),row("账号存在异常"),row("对话框",role=50032)):
            f=fixture(["open"])
            f.raw.append(dangerous)
            with self.assertRaises(Hold):
                screen_step(f.runner,f.observe(),lambda n:True)
            self.assertFalse(f.actions or f.captures or f.decisions)
        def challenge(f):
            f.raw.append(row("请完成安全验证"))
            return "open"
        f=fixture([challenge])
        with self.assertRaisesRegex(Hold,"verification"):
            f.runner.shortlist()
        self.assertFalse(f.actions)

    def test_changed_query_and_no_hit(self):
        f=fixture(["open"])
        f.results="https://s.taobao.com/search?q=wrong"
        with self.assertRaisesRegex(Hold,"edge_scope"):
            screen_step(f.runner,f.observe(),lambda n:True)
        self.assertFalse(f.captures)
        f=fixture(["open"])
        f.hit=lambda *a:False
        with self.assertRaisesRegex(Hold,"obscured"):
            f.runner.shortlist()
        self.assertFalse(f.actions)
