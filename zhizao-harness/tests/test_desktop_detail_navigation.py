"""Navigation uses the public document, never a browser tab or desktop input."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from test_desktop_selection import BOX, FIELDS, Script, row
from desktop_native import Reader, Hold
from desktop_window import Window
from zhizao import m2_desktop_views as views
from zhizao.m2_desktop_guard import classify


TAB = row("参数", (140, 170, 235, 204), 50019)
PEER = row("宝贝评价", (255, 170, 370, 204))
HEADER = row("公开商品名称", (835, 230, 1270, 275))
MEDIA = [row("视频", (468, 121, 510, 145)), row("图集", (530, 121, 572, 145)),
         row("参数", (592, 121, 634, 145))]
INFORMATION = row("参数信息", (172, 183, 258, 209))
DESCRIPTION = row("图文详情", (299, 183, 386, 209))
LOWER = [row("用户评价", (46, 183, 131, 209)), INFORMATION, DESCRIPTION,
         row("本店推荐", (427, 183, 514, 209)), row("看了又看", (554, 183, 644, 209))]


def rect(node):
    return SimpleNamespace(**dict(zip(("left", "top", "right", "bottom"), node.box)))


class DetailBar(TestCase):
    def test_visible_tab_item_and_its_text_have_only_one_native_target(self):
        reader = object.__new__(Reader)
        reader.a, reader.cache, reader.product_link = Mock(), Mock(), None
        doc = Mock()
        reader.document = lambda: (doc, BOX, "https://item.taobao.com/item.htm?id=123")
        text = row("参数", (154, 173, 211, 200))
        entries = [SimpleNamespace(CachedControlType=n.role, CachedName=n.name, CachedIsEnabled=True,
                   CachedIsPassword=False, CachedIsOffscreen=False, CachedBoundingRectangle=rect(n),
                   CachedHasKeyboardFocus=False, CachedAriaProperties=n.props) for n in (TAB, text, PEER)]
        doc.FindAllBuildCache.return_value = SimpleNamespace(Length=len(entries), GetElement=entries.__getitem__)
        rows = reader._snapshot()[2]
        self.assertEqual(views.section_tab(BOX, rows), TAB)
        entries[0].CachedIsEnabled = False
        self.assertIsNone(views.section_tab(BOX, reader._snapshot()[2]))

    def test_final_native_hit_rejects_disabled_or_intervening_control(self):
        reader = object.__new__(Reader)
        reader.a, reader.point_type = Mock(), Mock()
        hit = SimpleNamespace(CurrentIsPassword=False, CurrentName=TAB.name, CurrentControlType=TAB.role,
                              CurrentBoundingRectangle=rect(TAB), CurrentIsEnabled=True)
        reader.a.ElementFromPoint.return_value = hit
        self.assertTrue(reader.hits_node(TAB, TAB.center))
        hit.CurrentIsEnabled = False
        self.assertFalse(reader.hits_node(TAB, TAB.center))
        hit.CurrentIsEnabled = True
        hit.CurrentName = "其他标签"
        self.assertFalse(reader.hits_node(TAB, TAB.center))
        reader.a.ControlViewWalker.GetParentElement.assert_not_called()

    def test_short_labels_require_navigation_and_keep_the_purchase_column_out(self):
        for label, peer in (("参数", "商品评价"), ("宝贝详情", "评价"), ("参数", "宝贝详情")):
            target = replace(TAB, name=label, role=50020)
            rows = [target, replace(PEER, name=peer), row("立即购买", (815, 610, 1070, 670), 50000)]
            with self.subTest(label=label, peer=peer):
                self.assertEqual(views.section_tab(BOX, rows), target)
                area = views.public_column(BOX, rows, HEADER, "Taobao")
                self.assertLess(area[2], 815)
                self.assertGreater(area[1], target.box[3])
                for obstacle in (row("收货地址", (221, 240, 314, 284)),
                                 row("加入购物车", (300, 600, 430, 635), 50000),
                                 row("输入", (300, 610, 320, 635), 50004)):
                    self.assertIsNone(views.public_column(BOX, rows+[obstacle], HEADER, "Taobao"))

    def test_bare_body_text_or_weak_neighbour_is_not_a_link(self):
        text = replace(TAB, role=50020)
        for rows in ([text], [text, replace(PEER, name="评价")], [TAB, replace(PEER, role=50006)],
                     [TAB, replace(PEER, box=(254, 230, 370, 259))],
                     [TAB, replace(PEER, box=(865, 170, 990, 204))],
                     [TAB, replace(PEER, box=(255, 170, 1460, 204))],
                     [replace(TAB, props="disabled=true"), PEER],
                     [replace(TAB, product="https://item.taobao.com/item.htm?id=8", role=50005), PEER],
                     [replace(TAB, role=50005, browse_only=True), PEER],
                     [TAB, PEER, TAB], [TAB, PEER, row("确认", TAB.box, 50000)],
                     [TAB, PEER, row("验证", (400, 210, 500, 380), 50032)],
                     [TAB, PEER, row("付款", (236, 170, 254, 204), 50000)]):
            with self.subTest(rows=rows):
                self.assertIsNone(views.section_tab(BOX, rows))
                self.assertIsNone(views.public_column(BOX, rows, HEADER, "Taobao"))

    def test_selection_required_for_reading_when_the_tab_exposes_state(self):
        for rows in ([replace(TAB, props="selected=false"), PEER],
                     [TAB, replace(PEER, props="selected=true")]):
            self.assertEqual(views.section_tab(BOX, rows), rows[0])
            self.assertIsNone(views.public_column(BOX, rows, HEADER, "Taobao"))

    def test_alias_is_not_login_clearance(self):
        for label in ("参数", "宝贝详情", "参数信息"):
            rows = [row("登录后查看更多评价"), replace(TAB, name=label, role=50020)]
            self.assertEqual(classify("https://item.taobao.com/item.htm?id=123", rows, "Taobao"), "signin")

    def test_gallery_parameter_and_unrelated_headings_are_not_navigation(self):
        same_line = row("商品评价", (670, 121, 755, 145))
        for rows in (MEDIA, MEDIA+[same_line], [INFORMATION],
                     [INFORMATION, replace(DESCRIPTION, name="推荐")],
                     [INFORMATION, replace(DESCRIPTION, name="用户评价", box=(300, 255, 385, 280))]):
            with self.subTest(rows=rows):
                self.assertIsNone(views.section_tab(BOX, rows))
        self.assertIsNone(views.section_witness(BOX, MEDIA+LOWER, MEDIA[-1]))
        self.assertEqual(views.section_tab(BOX, MEDIA+LOWER), INFORMATION)
        self.assertEqual(views.section_tab(BOX, list(reversed(MEDIA+LOWER))), INFORMATION)
        area = views.public_column(BOX, MEDIA+LOWER, HEADER, "Taobao")
        self.assertLessEqual(area[0], LOWER[0].box[0])
        self.assertGreater(area[1], INFORMATION.box[3])
        self.assertLess(area[2], HEADER.box[0])

    def test_selection_reaches_detail_readback_with_each_alias(self):
        for label in ("参数", "宝贝详情"):
            f = Script("Taobao")
            f.tab = replace(TAB, name=label)
            result = f.runner.run()
            self.assertEqual(f.actions.count("specs"), 1)
            self.assertEqual(result["rows"], FIELDS)
            self.assertIn("reviewed", f.stages)


class DetailDispatch(TestCase):
    """Exercise both production guard callbacks with an inert pointer driver."""
    def setUp(self):
        self.enterContext(patch("desktop_window.win.front"))
        self.enterContext(patch("desktop_window.sleep"))
        self.window=w=object.__new__(Window)
        w.site,w.attached,w.h,w.pid="Taobao",True,123,456
        w.edge=SimpleNamespace(retreat=False)
        w.check,w.driver,w.reader=Mock(),Mock(),Mock()
        w.before=None
        self.sent=[]
        def click(*point):
            w.before()
            w.before()
            self.sent.append(point)
        w.driver.click.side_effect=click

    def dispatch(self,target,original,hover,*,hit=True,point=None):
        url="https://item.taobao.com/item.htm?id=123&skuId=8"
        view=(BOX,url,original)
        self.window.reader.snapshot.side_effect=[view,(BOX,url,hover)]
        self.window.reader.hits_node.side_effect=[True,hit]
        self.window.deliver(view,"click",target=target,point=point or target.center)

    def test_native_alias_and_text_alias_keep_one_click_through_redraw_elsewhere(self):
        for target in (TAB,replace(TAB,name="宝贝详情",role=50020)):
            self.dispatch(target,[target,PEER],[PEER,target,row("图片已加载",(300,530,550,570))])
        self.assertEqual(self.sent,[TAB.center,TAB.center])
        self.assertEqual(self.window.reader.hits_node.call_count,4)
        self.assertIsNone(self.window.before)

    def test_bar_disappears_changes_or_is_blocked_during_hover(self):
        for after in ([TAB], [TAB,replace(PEER,name="商品评价")],
                      [TAB,replace(PEER,props="disabled=true")],
                      [TAB,replace(PEER,box=(255,230,370,264))],
                      [replace(TAB,props="disabled=true"),PEER],
                      [TAB,PEER,row("立即购买",TAB.box,50000)],
                      [TAB,PEER,row("其他操作",PEER.box,50000)],
                      [TAB,PEER,row("输入",TAB.box,50004)]):
            with self.subTest(after=after),self.assertRaisesRegex(Hold,"^changes$"):
                self.dispatch(TAB,[TAB,PEER],after)
            self.assertIsNone(self.window.before)
        self.assertFalse(self.sent)

    def test_alternate_tab_must_still_share_the_original_bar(self):
        first=replace(TAB,name="规格参数")
        other=row("商品详情",(410,170,510,204),50000)
        bar=[first,PEER,other]
        self.assertEqual(Script("Taobao").runner._other_section((BOX,"",bar),first),other)
        self.dispatch(other,bar,bar)
        for hover in ([PEER,other],[first,other],
                      [first,PEER,replace(other,props="disabled=true")],
                      [first,PEER,other,row("商品介绍",(540,170,650,204),50000)],
                      [first,PEER,other,row("其他操作",other.box,50000)]):
            with self.subTest(hover=hover),self.assertRaisesRegex(Hold,"^changes$"):
                self.dispatch(other,bar,hover)
        self.assertEqual(self.sent,[other.center])

    def test_two_text_bars_open_information_then_the_same_rows_description(self):
        f=Script("Taobao")
        job=f.runner
        job.attached=True
        job.header,job.product=HEADER,f.product
        job.task._desktop_survey=True
        rows=MEDIA+LOWER+[HEADER]
        f.observe=lambda:(BOX,f.product,rows)
        def deliver(view,action,*,target,point,edit):
            self.assertEqual(action,"click")
            self.assertIsNone(edit)
            self.dispatch(target,view[2],list(reversed(rows)),point=point)
        f.deliver=deliver
        def survey(ready):
            self.assertIsNotNone(ready(f.observe()))
            return (FIELDS,"R8") if len(self.sent)==2 else ([],"")
        job.survey_specs=survey
        self.assertEqual(job.read_specs(),(FIELDS,"R8"))
        self.assertEqual(self.sent,[INFORMATION.center,DESCRIPTION.center])
        self.assertIn("other_specs",f.stages)

    def test_two_bar_hover_cannot_substitute_the_gallery_or_a_checkout_link(self):
        for hover in (MEDIA, MEDIA+LOWER+[row("立即购买",INFORMATION.box,50000)],
                      MEDIA+[replace(n,props="disabled=true") if n==INFORMATION else n for n in LOWER]):
            with self.subTest(hover=hover),self.assertRaisesRegex(Hold,"^changes$"):
                self.dispatch(INFORMATION,MEDIA+LOWER,hover)
        self.assertFalse(self.sent)

    def test_initial_and_final_guards_do_not_grant_a_new_target(self):
        with self.assertRaisesRegex(Hold,"^changes$"):
            self.dispatch(TAB,[TAB],[TAB,PEER])
        with self.assertRaisesRegex(Hold,"^changes$"):
            self.dispatch(TAB,[TAB,PEER],[TAB,PEER],point=(145,172))
        self.window.driver.click.assert_not_called()
        with self.assertRaisesRegex(Hold,"^obscured$"):
            self.dispatch(TAB,[TAB,PEER],[TAB,PEER],hit=False)
        with self.assertRaisesRegex(Hold,"^verification$"):
            self.dispatch(TAB,[TAB,PEER],[TAB,PEER,row("请完成安全验证")])
        self.assertIsNone(self.window.before)
        self.assertFalse(self.sent)
