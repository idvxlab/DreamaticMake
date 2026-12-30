"""Exercise the production browse/dispatch guards without OS input or a browser."""
from dataclasses import replace
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

sys.path.append(str(Path(__file__).resolve().parents[1]/"tools"))
import desktop_native as win
from desktop_native import Node, Hold
from desktop_selection import Selection
from desktop_window import Window
from zhizao.m2_desktop_views import scroll_targets, title_point


BOX=(0,80,1400,1050)
URL="https://s.taobao.com/search?q=导轨"
CARD=Node(50005,"小型直线滑块导轨",(400,400,610,435),False,"","https://item.taobao.com/item.htm?id=456")
VIEW=(BOX,URL,[CARD])
POINT=title_point(CARD)


class ListScroll(TestCase):
    def setUp(self):
        self.enterContext(patch.object(win,"front"))
        self.enterContext(patch("desktop_window.sleep"))
        w=self.w=object.__new__(Window)
        w.site="Taobao"
        w.attached=True
        w.edge=SimpleNamespace(retreat=False)
        w.h,w.pid=123,456
        w.driver,w.reader,w.check,w.hit=Mock(),Mock(),Mock(),Mock(return_value=True)
        w.reader.snapshot.return_value=VIEW
        w.reader.hits_node.return_value=True
        self.sent=[]
        def wheel(*args):
            w.before()  # before moving to the proposed point
            w.before()  # after hover, immediately before dispatch
            self.sent.append(args)
        w.driver.scroll.side_effect=wheel

    def test_hover_changes_only_the_caption_footer_in_the_native_dispatch_path(self):
        card=replace(CARD,name=CARD.name+" ¥80 200+人付款 深圳",box=(400,350,610,715))
        hot=replace(card,name=card.name+" 搜同款 收藏 不感兴趣关闭图标",box=(390,342,620,783))
        current=BOX,URL,[card]
        w=self.w
        w.driver.click.side_effect=w.driver.scroll.side_effect
        w.reader.snapshot.side_effect=[current,(BOX,URL,[hot])]
        w.deliver(current,"click",target=card,point=card.center)
        self.assertEqual(self.sent,[card.center])
        w.reader.hits_node.assert_called_with(hot,card.center)
        for extra in (replace(hot,product=hot.product+"1"),replace(hot,name=hot.name+" 确认付款")):
            w.reader.snapshot.side_effect=[current,(BOX,URL,[extra])]
            with self.assertRaisesRegex(Hold,"obscured"):
                w.deliver(current,"click",target=card,point=card.center)
            self.assertEqual(self.sent,[card.center])
            self.assertIsNone(w.before)

    def test_browse_more_dispatches_once_on_the_same_verified_title(self):
        job=object.__new__(Selection)
        job.window=self.w
        job.scrolled_view=None
        job.note,job.sleep,job.wait=Mock(),Mock(),Mock()
        job.result_page=Mock(return_value=VIEW)
        job.browse_more(VIEW,snapshot=job._grid_key(VIEW))
        self.assertEqual(self.sent,[(*POINT,550)])
        self.assertEqual(job.scrolled_view,VIEW[:2])
        self.assertEqual(self.w.reader.hits_node.call_count,2)
        self.w.reader.hits_node.assert_called_with(CARD,POINT)
        job.wait.assert_not_called()
        self.w.driver.click.assert_not_called()
        self.assertIsNone(self.w.before)

    def test_changed_frame_or_hit_after_hover_refuses_dispatch(self):
        for reason,second in (("changes",(BOX,URL,[replace(CARD,focused=True)])),
                              ("changes",(BOX,URL,[replace(CARD,product=CARD.product+"7")])),
                              ("changes",(BOX,URL,[CARD,replace(CARD,role=50004,name="搜索")])),
                              ("target_changed",(BOX,URL+"2",[CARD])),
                              ("verification",(BOX,URL,[CARD,Node(50000,"请完成验证",CARD.box,False,"")])),
                              ("obscured",VIEW)):
            with self.subTest(reason=reason,second=second):
                self.w.reader.snapshot.side_effect=[VIEW,second]
                self.w.reader.hits_node.side_effect=[True,reason!="obscured"]
                with self.assertRaisesRegex(Hold,"^"+reason+"$"):
                    self.w.deliver(VIEW,"scroll",target=CARD,point=POINT,dy=400)
                self.assertIsNone(self.w.before)
                self.assertEqual(self.sent,[])

    def test_even_a_successful_hit_cannot_authorize_a_private_or_unbound_target(self):
        for target,point in ((replace(CARD,name="立即购买 加入购物车"),POINT),
                             (replace(CARD,role=50000),POINT),
                             (replace(CARD,role=50004),POINT),
                             (CARD,CARD.center)):
            with self.subTest(target=target,point=point):
                view=BOX,URL,[target]
                self.w.reader.snapshot.return_value=view
                with self.assertRaisesRegex(Hold,"^target_changed$"):
                    self.w.deliver(view,"scroll",target=target,point=point,dy=400)
                self.assertEqual(self.sent,[])
                self.assertIsNone(self.w.before)

    def test_public_price_pair_and_untargeted_scroll_still_work(self):
        price=Node(50020,"¥12",(400,440,490,465),False,"")
        view=BOX,URL,[price,replace(price,box=(720,440,810,465))]
        self.w.reader.snapshot.return_value=view
        target,point=scroll_targets(BOX,view[2])[0]
        self.w.deliver(view,"scroll",target=target,point=point,dy=240)
        self.w.deliver(view,"scroll",point=point,dy=-240)
        self.assertEqual(self.sent,[(*point,240),(*point,-240)])
