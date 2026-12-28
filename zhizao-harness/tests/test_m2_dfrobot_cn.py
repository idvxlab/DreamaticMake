"""Manufacturer identity from a named regional option. Static offline inputs only."""
from unittest import TestCase
from zhizao import m2_dfrobot_cn as cn, m2_sources, m2_sources_fields

URL=cn.ORIGIN+"goods-214.html"
NAME="DFRobot DF9GMS 180° 微型舵机"


def index():
    def card(number,title):
        return (f'<div class="goodsItemh productBlock"><a class="goodImg" href="goods-{number}.html"></a>'
                f'<a class="name xiaoFont" href="goods-{number}.html">{title}</a></div>')
    return ('<div class="resultFrame">搜索“DF9GMS”获得了<span>2</span>个结果</div>'
            '<form name="compareForm" class="mainCon">'+card(1375,"DF9GMS 360度微型舵机")+card(214,NAME)+'</form>')


def product():
    return (f'<div id="container" data-gid="214"><div class="conMes"><div class="goodsTitle">{NAME}</div>'
            '<div class="goodsDetial"><div class="clearfix"><div class="name">品牌</div>'
            '<div class="content2"><a>DFROBOT</a></div><div class="name">货号</div>'
            '<div class="content2">SER0006</div></div><div class="spec clearfix">'
            '<span data-gid="214" data-sgid="214"><a href="goods-214.html">180°</a></span>'
            '<span data-gid="1375" data-sgid="214"><a href="goods-1375.html">360°</a></span>'
            '</div></div></div><div style="display:none">产品尺寸：17*10*31mm</div>'
            '<a href="https://example.com/model.zip">3D Model</a></div>')


class ChineseCatalog(TestCase):
    def test_search_scope_and_current_product(self):
        self.assertTrue(cn.allowed(cn.search_url("小型舵机")))
        for url in (cn.PREFIX+"DF9GMS&more=1", cn.PREFIX+"a+b", cn.PREFIX+"%ZZ",cn.PREFIX+"%0a",cn.ORIGIN+"other"):
            self.assertFalse(cn.allowed(url))
        self.assertEqual(cn.search("DF9GMS",lambda u:index().encode())[-1],(URL,NAME))
        doc=m2_sources_fields.parse(URL,product().encode())
        self.assertEqual((doc["model"],doc["variant"],doc["scope"]),("SER0006","180°","manufacturer_catalog"))
        self.assertTrue(all(not doc[k] for k in ("links","fields","ratings","snippets")))
        self.assertNotIn("17*10",str(doc))
        self.assertTrue(cn.same_title(NAME,"DF9GMS 180° 微型舵机"))
        self.assertFalse(cn.same_title(NAME,"DF9GMS 180° 微型舵机 套装"))
        self.assertEqual(m2_sources.publisher(URL),"DFRobot")
        for url in (URL+"?v=1",URL.replace(".cn/",".cn.invalid/"),cn.ORIGIN+"product-214.html"):
            self.assertIsNone(m2_sources.publisher(url))

    def test_wrong_search_echo_or_disagreeing_card_destinations(self):
        for html in (index().replace("搜索“DF9GMS","搜索“ABC"),index().replace("goods-214","goods-77",1),
                     index().replace("goodImg","not-an-image"),index()+index()):
            with self.assertRaises(ValueError):
                cn.search("DF9GMS",lambda u:html.encode())

    def test_mismatched_or_ambiguous_details_never_identify_a_model(self):
        for old,new in (("DFROBOT","Dealer"),("SER0006","SER0006 / SER0043"),('data-sgid="214"','data-sgid="1375"'),
                        ('goods-214.html','goods-1375.html'),("180° 微型","360° 微型"),("goodsTitle","hiddenTitle"),
                        ('class="goodsTitle"','class="goodsTitle" hidden'),('id="container" data-gid="214"','id="container" data-gid="7"')):
            with self.subTest(old=old),self.assertRaises(ValueError):
                cn.parse(URL,product().replace(old,new))
        with self.assertRaises(ValueError):
            cn.parse(URL,product()+product())
