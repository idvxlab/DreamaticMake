"""Network and marketplace instruction boundaries. No service or browser is used."""
import unittest

from zhizao import m1_integration, m2_loop, m2_order, m2_purchase as buying, m2_sourcing


class MarketScope(unittest.TestCase):
    def test_bans_apply_before_and_after_mentions(self):
        for text in ("只用淘宝，不使用京东","只允许淘宝，不准京东","只在淘宝，不访问京东",
                     "只用淘宝，不能去京东","仅限淘宝，禁用京东","先去天猫，京东不要搜",
                     "只要淘宝不要京东","禁止再上 JD，请去淘宝","不需要再查京东，去淘宝",
                     "京东就别再去了，淘宝就行","用天猫、淘宝，排除京东"):
            with self.subTest(text=text):
                self.assertEqual(buying.platforms(text),["Taobao"])
                self.assertEqual(m2_sourcing.channels(dict(requests=[text])),["Taobao"])
        self.assertEqual(buying.platforms("不使用淘宝和天猫，仅查京东"),["JD"])
        self.assertEqual(buying.platforms("只用京东，淘宝、天猫都别查"),["JD"])
        self.assertEqual(buying.platforms("不要去淘宝以外的平台"),["Taobao"])
        self.assertEqual(buying.platforms("禁止访问淘宝和京东之外的网站"),["JD","Taobao"])
        self.assertEqual(buying.platforms("请找国内商品，京东除外"),["Taobao"])

    def test_ban_a_list_or_all_sites(self):
        for text in ("不要去京东和淘宝","淘宝和京东都别去","不用淘宝、京东","禁止访问淘宝或京东",
                     "淘宝、京东都不要再搜","JD 和天猫均禁止使用","拒绝采购，不允许访问任何电商平台",
                     "禁止查京东/淘宝/亚马逊","别再去电商找货","只查厂家技术资料"):
            self.assertEqual(buying.platforms(text),[],text)

    def test_followup_exclusions_never_authorize_another_site(self):
        self.assertEqual(buying.scope(["只用淘宝","不要亚马逊","再改小一点"]),["Taobao"])
        self.assertEqual(buying.scope(["只查京东","京东也别搜了"]),[])
        self.assertEqual(buying.scope(["禁止使用京东"],["JD"]),[])
        self.assertEqual(buying.scope(["只查淘宝","不用淘宝，改查京东"]),["JD"])
        self.assertEqual(buying.scope(["不需要采购","改用天猫找货"]),["Taobao"])
        self.assertEqual(buying.scope(["仅在淘宝采购","不要再联网"]),["Taobao"])

    def test_positive_lists_preference_and_quantity_controls(self):
        for text in ("在淘宝或京东都行","请查京东、淘宝","淘宝和京东一起查","只在JD和淘宝购买"):
            self.assertEqual(buying.platforms(text),["JD","Taobao"],text)
        self.assertEqual(buying.platforms("优先淘宝"),["Taobao","JD"])
        self.assertEqual(buying.platforms("首选京东，淘宝禁止使用"),["JD"])
        self.assertEqual(buying.platforms("淘宝不要超过50元"),["Taobao"])
        self.assertEqual(buying.platforms("仅在天猫查询"),["Taobao"])
        self.assertEqual(buying.platforms("只查亚马逊"),["Amazon"])

    def test_offline_bill_buttons_and_order_launch_apply_the_same_ban(self):
        items=[dict(part="axle",name="轴",query="轴",quantity="1",specs=[],urls=[])]
        state=dict(revision=2,work=None,purchase=dict(revision=2,entry=4,batch="a"*32,
                   offline=True,items=items,platforms=["Taobao","JD"]))
        active=dict(revision=2,requirements=[dict(text="只用淘宝，不使用京东"),dict(text="只改结构")],
                    integration=dict(revision=2,offline=True,bill_hash=m1_integration._bill_hash(items)))
        sheet=dict(id="f"*32,revision=2)
        self.assertEqual(m2_order.study_channels(state,active,sheet),["Taobao"])
        with self.assertRaises(ValueError):
            m2_order.start_online_study(state,active,sheet,"JD")
        self.assertTrue(state["purchase"]["offline"])
        active["requirements"].append(dict(text="淘宝也不要搜"))
        self.assertEqual(m2_order.study_channels(state,active,sheet),[])

    def test_network_is_separate_from_local_market_receipts(self):
        for text in ("使用淘宝选型结果修改安装支架，不要再联网。","请别再上网","暂时无需重新访问网络",
                     "不需要再联网","禁止继续联网","仅用本地记录","不要使用外部资料，不能自行联网",
                     "不要再在线检索","不允许再访问外网","不准再使用互联网","别再网搜","no network","offline"):
            self.assertTrue(m2_loop.offline(text),text)
        for text in ("去淘宝看看","可以继续联网","不使用京东","网络接口的位置不对"):
            self.assertFalse(m2_loop.offline(text),text)
