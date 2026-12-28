"""Sourcing scope only. Never visit a marketplace or read user browser data."""
import unittest

from zhizao import m2_purchase as buying, m2_sourcing, m2_leads


class MainlandScope(unittest.TestCase):
    def test_reference_is_not_a_market_instruction(self):
        for text in (
            "想做一个抽屉提示器，搜弹簧电磁推杆",
            "类似亚马逊上这个，给我找个国内能买的替代",
            "这个东西亚马逊上有，帮我找大陆能买到的",
            "参考美国 Amazon 的照片，在中国大陆采购",
            "之前在亚马逊买的，只要国内能买到的同功能配件",
            "Amazon 只作参考，找常开磁簧开关",
            "例子来自 https://www.amazon.com/dp/B012345678 ，看看国内有无同类",
            "找一下 AmazonBasics 的同类配件",
            "在亚马逊看到的这款，有没有大陆能买到的？",
            "我在亚马逊看到了一款，国内怎么买？",
            "在 Amazon 找到这个开关，给我找国内替代",
            "找亚马逊的同款，国内买",
            "只在中国大陆采购，亚马逊的图纸是参考资料",
            "中国大陆能买到就行，京东和淘宝都可以",
        ):
            with self.subTest(text=text):
                self.assertEqual(buying.platforms(text),["JD","Taobao"])
                self.assertEqual(m2_sourcing.channels({"requests":[text]}),["JD","Taobao"])

    def test_region_and_examples_do_not_widen_an_existing_order(self):
        for text in ("大陆能买到即可","国内为主","参考亚马逊的参数，找国内替代","以前在京东买过，看看国内的",
                     "优先淘宝，之前在 Amazon 上买的只是参考","先按大陆规格选，京东除外"):
            self.assertEqual(buying.scope(["只查天猫",text]),["Taobao"],text)
        self.assertEqual(buying.scope(["仅查京东","类似亚马逊的，找国内能买的"]),["JD"])
        self.assertEqual(buying.scope(["只用淘宝","只买大陆能买到的，淘宝也别用了"]),[])
        self.assertEqual(buying.scope(["不上电商","国内有类似亚马逊那款的吗"]),[])
        self.assertEqual(buying.scope(["只查亚马逊","改到国内找，京东除外"]),["Taobao"])
        self.assertEqual(buying.scope(["只查亚马逊","只看中国大陆的商品"]),["JD","Taobao"])
        self.assertEqual(buying.scope(["只查亚马逊","别用海外渠道了"]),[])
        self.assertEqual(buying.scope(["只查淘宝","亚马逊上有，帮我找大陆能买到的"]),["Taobao"])

    def test_a_specific_request_can_change_the_market(self):
        for text in ("只查亚马逊","去 Amazon 搜电磁铁","请在亚马逊上查电磁铁","改用美国亚马逊",
                     "亚马逊也可以","请搜索 Amazon","亚马逊美国站查一下","Search Amazon for a switch",
                     "不要去亚马逊以外的平台","国内没货，改查亚马逊","能不能在亚马逊上搜一下"):
            self.assertEqual(buying.platforms(text),["Amazon"],text)
        self.assertEqual(buying.platforms("淘宝和亚马逊都搜"),["Taobao","Amazon"])
        self.assertEqual(buying.scope(["只在京东找","改到亚马逊搜"]),["Amazon"])
        self.assertEqual(buying.scope(["只查亚马逊","找个国产替代，只看天猫"]),["Taobao"])
        self.assertEqual(buying.platforms("国内优先，也可以查亚马逊"),["JD","Taobao","Amazon"])
        self.assertEqual(buying.platforms("查亚马逊资料，配件在国内采购"),["JD","Taobao","Amazon"])
        self.assertEqual(buying.platforms("不要在国内采购，改用亚马逊"),["Amazon"])

    def test_exclusion_and_deferred_fallback_are_respected(self):
        for text in ("禁止亚马逊，去淘宝","只在淘宝，不上亚马逊","不用京东，参考亚马逊找国内替代",
                     "只在国内购买，京东和亚马逊都别查","去天猫搜，若没货再查亚马逊"):
            self.assertEqual(buying.platforms(text),["Taobao"],text)
        for text in ("只考虑大陆商品，也看看亚马逊","不要海外渠道，亚马逊只作参考",
                     "先在国内找，必要时再去亚马逊买","国内优先，实在找不到，再去亚马逊",
                     "不要改用亚马逊","不允许切换到亚马逊","Do not search Amazon"):
            self.assertEqual(buying.platforms(text),["JD","Taobao"],text)
        self.assertEqual(buying.platforms("不查任何电商，亚马逊只作参考"),[])
        self.assertEqual(buying.platforms("京东淘宝都不查，参考亚马逊尺寸"),[])
        self.assertEqual(buying.scope(["只查亚马逊","不查亚马逊了"]),[])

    def test_foreign_search_and_product_link_are_blocked_before_cache_or_browser(self):
        work={"requests":["参考亚马逊那张尺寸图，国内找类似的电磁铁"]}
        for name,args in (("market_search",dict(platform="Amazon",query="solenoid")),
                          ("market_read",dict(url="https://www.amazon.com/dp/B012345678"))):
            result=m2_leads.run(None,work,name,args)
            self.assertEqual(result["reason"],"platform_not_allowed")
