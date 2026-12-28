"""Read-only boundaries. These tests never open an application or website."""
from unittest import TestCase
from unittest.mock import Mock
from evaluations.desktop_market import (Watch,cards,classify,item_id,matches_query,
                                        public_summary,search_pair,HOME,Hold,visible_titles,
                                        title_point,goal_digest)
from desktop_native import Node
from desktop_procurement import read_section

BOX=(10,80,1710,1180)
def row(name,role=50020,box=(150,150,590,185),product=""):
    return Node(role,name,box,False,"",product)


class PurchaseBoundary(TestCase):
    def test_linkless_product_grid_needs_prices_and_siblings(self):
        first=row("微型测试电机 5 V 低速版 电机可选",box=(60,490,340,630))
        second=row("微型测试电机 6 V 低速版 底座可选",box=(370,490,620,620))
        prices=[row("¥",box=(60,610,78,640)),row("¥",box=(369,610,388,640))]
        rows=[first,second]+prices
        self.assertEqual(visible_titles(BOX,rows,"测试电机"),[first,second])
        self.assertFalse(visible_titles(BOX,[first]+prices,"测试电机"))
        self.assertFalse(visible_titles(BOX,[first,second],"测试电机"))
        self.assertFalse(visible_titles(BOX,rows,"直线轴承"))
        self.assertLess(title_point(first)[1],prices[0].box[1])

    def test_visible_title_is_not_an_item_number(self):
        a=row("微型测试电机 5 V 低速版 电机可选",box=(60,490,340,630))
        b=row("加入购物车 微型测试电机 6 V 低速版",box=(370,490,620,620))
        rows=[a,b,row("¥",box=(60,610,78,640)),row("¥",box=(369,610,388,640))]
        self.assertFalse(cards(BOX,rows))
        self.assertFalse(visible_titles(BOX,rows,"测试电机"))

    def test_goal_digest_includes_sheet_part_revision_and_constraints(self):
        ticket=dict(sheet="abc",part="bearing",revision=3,requirements=["内径 4 mm"])
        for field,value in (("sheet","def"),("part","motor"),("revision",4),("requirements",[])):
            self.assertNotEqual(goal_digest(ticket),goal_digest(dict(ticket,**{field:value})))

    def test_challenge_preempts_click_before_driver_creation(self):
        w=Watch.__new__(Watch)
        w.snapshot=Mock(return_value=(BOX,HOME,[row("拖动滑块，完成安全验证")]))
        dispatch=Mock()
        self.assertRaisesRegex(Hold,"verification",w.act,"native","focus","home",Mock(),dispatch)
        dispatch.assert_not_called()

    def test_confirmation_is_distinct_from_page_access(self):
        for message,expected in [("扫码登录","signin"),("请完成安全验证","verification"),
                ("当前页面异常","page_error"),("京东","home")]:
            self.assertEqual(classify(HOME,[row(message)]),expected)
        self.assertEqual(classify("https://passport.jd.com/",[]),"signin")
        self.assertEqual(classify("https://www.jd.com.example.org/",[]),"unknown_origin")
        self.assertEqual(classify("https://item.jd.com/12345678.html",[row("请完成验证")]),"verification")

    def test_summary_hides_private_text_and_does_not_infer_login(self):
        public=public_summary(BOX,HOME,[row("用户ABC"),row("私人地址",50004),row("你好，请登录")])
        self.assertEqual(public["page"],"home")
        self.assertNotIn("ABC",str(public))
        self.assertNotIn("私人",str(public))
        self.assertNotIn("用户",str(public_summary(BOX,HOME,[row("用户ABC"),row("扫码登录")])))

    def test_product_id_requires_canonical_host_and_path(self):
        self.assertEqual(item_id("https://item.jd.com/12345678.html?source=a"),"12345678")
        for link in ("http://item.jd.com/12345678.html","https://item.jd.com@evil.test/12345678.html",
                     "https://item.jd.com/12345678.html/more","https://example.org/?item.jd.com/12345678.html"):
            self.assertFalse(item_id(link))

    def test_no_submission_when_unverified_or_duplicate_targets(self):
        field,btn=row("",50004),row("搜索",50000,(590,147,660,185))
        self.assertEqual(search_pair(BOX,[field,btn]),(field,btn))
        for nodes in ([field],[btn],[field,btn,btn],[field,field,btn],
                      [field,row("搜索",50000,(590,450,660,500))]):
            self.assertRaises(Hold,search_pair,BOX,nodes)
        w=Watch.__new__(Watch)
        w.session=dict(attempted=True)
        w.act=Mock()
        self.assertRaises(Hold,w.search)
        w.act.assert_not_called()

    def test_query_must_match_one_value(self):
        self.assertTrue(matches_query("https://search.jd.com/Search?keyword=abc+1","abc 1"))
        self.assertFalse(matches_query("https://search.jd.com/Search?keyword=a&keyword=b","a"))

    def test_verified_links_only_and_one_per_item(self):
        link=row("微型直流电机 3 V",50005,product="10000333")
        ignored=[row("加购这个微型直流电机",50005,product="11111111"),
                 row("微型直流电机 5 V",50005),row("微型直流电机 6 V",50020,product="11111112")]
        self.assertEqual(cards(BOX,ignored+[link,link]),[link])

    def test_wrong_product_or_variant_cannot_receive_parameters(self):
        table=[row("12345678"),row("M2 · 规格参数"),row("宽度",50029),row("10 mm",50029,(590,150,800,185))]
        self.assertEqual(read_section(table,"12345678","M2")["parameters"],{"宽度":"10 mm"})
        for evidence,product,variant in ((table,"00000000","M2"),(table,"12345678","M"),
                                          (table[:-1],"12345678","M2"),(table+table[-2:],"12345678","M2")):
            self.assertRaises(Hold,read_section,evidence,product,variant)
