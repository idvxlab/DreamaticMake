"""No network calls. Catalog results are public leads, not engineering evidence."""
from html import escape
from unittest import TestCase
from unittest.mock import Mock, patch

from zhizao import m2_dfrobot_search as catalog, m2_sources


def card(number,sku,name):
    href=f"/product-{number}.html"
    return (f'<div class="product-item appearance_3"><div><a href="{href}"></a></div>'
            f'<div><p class="sku">SKU: {sku}</p></div>'
            f'<a href="{href}" class="name">{name}</a>'
            '<button class="cart">Buy</button></div>')


def page(query,*cards,count=None):
    n=len(cards) if count is None else count
    return (f'<div class="search-types"><p>{n} item(s) found for &quot;{escape(query)}&quot;</p></div>'
            '<div class="search-result"><ul class="product-list grid-product-list">'+
            ''.join(cards)+'</ul></div>').encode()


FIRST=card(255,"SER0006","9g 180° Micro Servo")
SECOND=card(1579,"SER0043","DFRobot DF9GMS 360 Degree Micro Servo")
CAMERA=card(2899,"DFR1154","ESP32-S3 <b>AI Camera</b> &amp; More")


class DFRobotSearch(TestCase):
    def test_fixed_lowercase_request_and_canonical_outbound_allowlist(self):
        for q,expected in (("  MiCro    Servo ","micro%20servo"),("DF9GMS","df9gms"),
                           ("机器人","%E6%9C%BA%E5%99%A8%E4%BA%BA"),("C++","c%2B%2B")):
            url="https://www.dfrobot.com/search-"+expected+".html"
            self.assertEqual(catalog.search_url(q),url)
            self.assertTrue(catalog.is_search_url(url))
            self.assertIsNone(m2_sources.publisher(url))
        for suffix in ("", ".html", "ABC.html", "a.html?x", "a.html#x", "%2f.html", "a%2Fb.html",
                       "a%252fb.html", "a..b.html", "a%23b.html", "a%00b.html", "a%3Ab.html",
                       "a%20.html", "%FF.html","foo+bar.html","token.html","12345678901.html"):
            self.assertFalse(catalog.is_search_url(catalog.PREFIX+suffix),suffix)
        for wrong in (None,[],1,"http://www.dfrobot.com/search-a.html",
                      "https://www.dfrobot.com.evil.example/search-abc.html"):
            self.assertFalse(catalog.is_search_url(wrong))
        fetch=Mock()
        for phrase in ("","../products","bad?next=abc","password", "a/b","a#x", "bad\nurl:"):
            with self.assertRaises(ValueError):
                catalog.search(phrase,fetch)
        fetch.assert_not_called()

    def test_shared_ranker_preserves_card_sku_and_exact_sku_drops_accessories(self):
        with patch.object(m2_sources,"fetch",return_value=page("ser0006",FIRST,card(
                1271,"FIT0415","Mount for SER0006"))) as fetch:
            found=m2_sources.discover("DFRobot","SER0006",None)
            fetch.assert_called_once_with(catalog.PREFIX+"ser0006.html")
        self.assertEqual([row for _,row in found],[dict(
            title="SER0006 · 9g 180° Micro Servo",url="https://www.dfrobot.com/product-255.html",
            publisher="DFRobot",kind="lead",catalog_model="SER0006")])

    def test_general_terms_keep_variants_separate_without_inventing_products(self):
        fetch=Mock(return_value=page("micro servo",SECOND,FIRST))
        self.assertEqual(catalog.search("Micro Servo",fetch),[
            ("https://www.dfrobot.com/product-1579.html","SER0043 · DFRobot DF9GMS 360 Degree Micro Servo"),
            ("https://www.dfrobot.com/product-255.html","SER0006 · 9g 180° Micro Servo")])
        fetch.assert_called_once_with(catalog.PREFIX+"micro%20servo.html")
        self.assertEqual(catalog.search("DF9GMS",lambda _:page("df9gms",SECOND))[0][1].split()[0],"SER0043")

    def test_other_category_ignores_scripts_templates_navigation_and_hidden_cards(self):
        fake=page("wrong",FIRST).decode()
        padding='<nav>'+fake+'</nav><template>'+fake+'</template><script>'+fake+'</script>'+SECOND
        body=padding.encode()+page("dfr1154",CAMERA,'<div hidden>'+FIRST+'</div>')
        self.assertEqual(catalog.search("DFR1154",lambda _:body),[
            ("https://www.dfrobot.com/product-2899.html","DFR1154 · ESP32-S3 AI Camera & More")])

    def test_broken_and_conflicting_cards_cannot_cross_bind_title_or_sku(self):
        for malformed in (FIRST.replace('class="name"','class="other"'),
                          FIRST.replace('/product-255.html','/product-256.html',1),
                          FIRST.replace('class="sku"','class="other"'),
                          FIRST.replace('class="sku"','hidden class="sku"'),
                          FIRST.replace('class="name"','class="name" href="/product-43.html"'),
                          FIRST.replace('class="name"','style="display:none" class="name"'),
                          FIRST.replace('/product-255.html','/product-255.html?sku=42'),
                          FIRST.replace('/product-255.html','https://evil.example/product-255.html'),
                          FIRST.replace('SKU: SER0006','SKU: SER0006<script></script></p><p class="sku">SKU: OTHER')):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                catalog.search("servo",lambda _:page("servo",malformed))
        for other in (card(255,"ANY45","Other Servo"),card(455,"SER0006","Other Servo")):
            with self.assertRaisesRegex(ValueError,"ambiguous_catalog_identity"):
                catalog.search("servo",lambda _:page("servo",FIRST,other))

    def test_explicit_empty_distinct_from_failed_or_wrong_query(self):
        self.assertEqual(catalog.search("new",lambda _:page("new")),[])
        for body in (b"<h1>Sign in</h1>",b"\xff",page("old",FIRST),page("new",count=5),
                     page("new",FIRST,count=0),page("new",FIRST)[:-11],page("new")+page("new")):
            with self.assertRaises(ValueError):
                catalog.search("new",lambda _:body)
        with self.assertRaisesRegex(ValueError,"network_unavailable"):
            catalog.search("new",Mock(side_effect=ValueError("network_unavailable")))
