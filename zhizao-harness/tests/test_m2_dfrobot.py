"""Offline publisher fixtures. No listing search, site request, or user browser."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from zhizao import m2_dfrobot, m2_research, m2_sources, m2_sources_fields


URL = "https://www.dfrobot.com/product-255.html"
NAME = "9g 180° Micro Servo for Arduino (1.3kg)"
ROWS = [
    "Operating Voltage: 4.8V~6V",
    "Stall Current: ≤1000mA (6V), ≤8000mA (4.8V)",
    "Operating Angle: 180°±5°",
    "Wire Length: 250±5mm",
    "Product Size: 22.9*12.2*30mm",
    "Weight: 9±1g",
]


def fixture(url=URL, title=NAME, sku="SER0006", rows=ROWS, **updates):
    product = dict(name=title,sku=sku,brand={"@type":"Brand","name":"DFRobot"},
                   offers={"@type":"Offer","url":url})
    product["@type"]="Product"
    product.update(updates)
    items="".join("<li>"+value+"</li>" for value in rows)
    return (
        '<head><link rel="canonical" href="'+url+'">'
        '<script type="application/ld+json">{"@type":"Organization"}</script>'
        '<script type="application/ld+json">'+json.dumps(product)+'</script></head>'
        '<body><div class="product-choose"><h1 class="product-name">'+title+' </h1>'
        '<section><div class="product-sku">SKU: '+sku+'</div></section></div>'
        '<div class="product-introduction-content product-introduction-container">'
        '<div class="content Introduction"><ul><li>Length: 888 mm</li></ul></div>'
        '<div id="-Specification" class="content Specification"><h4> Specification</h4>'
        '<div><p></p><ul>'+items+'</ul></div></div>'
        '<div class="content ShippingList"><li>Weight: 555 g</li></div></div>'
        '<aside><div class="product-choose"><div class="product-sku">SKU: SER0043</div></div>'
        '<div id="Specification" class="content Specification"><li>Height: 99 mm</li></div></aside>'
        '<script>const text = "<li>Length: 100 mm</li>"</script></body>')


class DFRobotSource(TestCase):
    def test_only_selected_official_specification_and_no_collapsed_limits(self):
        d = m2_sources_fields.parse(URL,fixture().encode())
        self.assertEqual((d["publisher"],d["manufacturer"],d["scope"]),
                         ("DFRobot","DFRobot","manufacturer_specification"))
        self.assertEqual((d["title"],d["variant"],d["model"]),(NAME,NAME,"SER0006"))
        self.assertEqual(d["fields"],[dict(label="Product Size",values=[22.9,12.2,30],unit="mm",
            source_unit="mm",locator="specifications line 5",excerpt=ROWS[4])])
        self.assertEqual([v["excerpt"] for v in d["snippets"]],ROWS[:4]+ROWS[5:])
        self.assertEqual(m2_sources_fields.manufacturer_ratings(d),[dict(kind="operating_range",
            key="voltage",value=[4.8,6],unit="V",locator="specifications line 1",excerpt=ROWS[0])])
        self.assertNotIn("SER0043",str(d))
        self.assertFalse(d["limited"])

    def test_independent_document_missing_dimension_unit_preserves_text_only(self):
        url="https://www.dfrobot.com/product-1579.html"
        rows=["Operating Voltage: 4.8V~6V","Operating Angle: 360° continuous rotation",
              "Stall Current: ≤1000mA (6V), ≤800mA (4.8V)","Product Size: 22.6*12.2*27.3"]
        html=fixture(url,"DFRobot 360 Degree Micro Servo","SER0043",rows)
        html=html.replace('<p></p><ul>','</p>').replace('</ul></div></div>','</div></div>')
        d=m2_dfrobot.parse(url,html)
        self.assertEqual(d["model"],"SER0043")
        self.assertEqual(d["fields"],[])
        self.assertEqual([s["excerpt"] for s in d["snippets"]],rows)
        self.assertNotIn("8000mA",str(d))
        self.assertNotIn("position_control",str(d))

    def test_different_product_no_shipping_or_related_measurements(self):
        url="https://www.dfrobot.com/product-1790.html"
        html=fixture(url,"Robot &amp; Driver","ROB0147",
            ["Net Dimension：200*150*100 mm","Package Dimension：250*130*150 mm",
             "Solderless: yes","Weight: 1250g","Recommended accessories: 10 mm"])
        d=m2_dfrobot.parse(url,html)
        self.assertEqual(d["title"],"Robot & Driver")
        self.assertEqual([f["values"] for f in d["fields"]],[[200,150,100],[1250]])
        self.assertEqual(d["ratings"][0]["key"],"solderless")
        self.assertEqual([row["excerpt"] for row in d["snippets"]],["Solderless: yes"])
        self.assertNotIn("250*130",str(d))

    def test_ambiguous_brand_identity_or_alternative_metadata_are_rejected(self):
        html=fixture()
        for page in (fixture(brand={"name":"Another vendor"}),fixture(manufacturer={"name":"Other"}),
                     fixture(offers=[{"url":URL}]),fixture(isVariantOf={"name":"Another version"}),
                     fixture(offers={"@type":"Offer","url":URL+"?variant=1"}),
                     html.replace("SKU: SER0006","SKU: SER0043"),html.replace('class="product-name">','class="product-name">B'),
                     html.replace('rel="canonical"','rel="alternate"'),
                     html.replace('class="product-sku"','class="other"'),
                     html.replace('"sku":','"sku":"SER0043","sku":'),
                     html.replace('class="content Specification"','class="content Comparison"'),
                     html.replace('</head>','<script type="application/ld+json">{"@type":"Product"}</script></head>')):
            with self.subTest(page=page[:200]),self.assertRaises(ValueError):
                m2_dfrobot.parse(URL,page)

    def test_disallow_embedded_untrusted_alternative_and_unfinished_tables(self):
        for row in ("<span hidden>Width: 17mm</span>Width: 13mm","Version: B","Contains SER0043: 12mm",
                    "Alternative: 200mm","Brand: Other","<a href='/'>Height: 30mm</a>",
                    "Length: 8mm</li></ul><h5>Next version</h5><ul><li>Length: 4 mm",
                    "Length: 8mm</li></ul>Variant B<ul><li>Length: 4 mm",
                    "<table><tr><td>Width</td><td>8mm</td></tr></table>"):
            with self.subTest(row=row),self.assertRaises(ValueError):
                m2_dfrobot.parse(URL,fixture(rows=[ROWS[0],row]))
        with self.assertRaises(ValueError):
            m2_dfrobot.parse(URL,fixture().split("Weight: 9")[0])

    def test_canonical_public_url_only(self):
        for bad in (URL+"?sku=4",URL+"#specs",URL.replace("255","２５５"),URL.replace("255","0"),
                    URL.replace("https:","http:"),URL.replace("www.",""),URL.replace("com/","com.invalid/"),
                    URL.replace("www.","example.org@www."),URL.replace("255",".."),None):
            with self.subTest(url=bad),self.assertRaises(ValueError):
                m2_dfrobot.parse(bad,fixture())

    def test_conflicting_table_never_promotes_a_winning_rating(self):
        d=m2_dfrobot.parse(URL,fixture(rows=ROWS+["Product Size: 1*2*3mm","Operating Voltage: 18~35V"]))
        self.assertEqual(d["conflicts"],["operating voltage","product size"])
        self.assertTrue(all(f["conflict"] for f in d["fields"]))
        self.assertEqual(m2_sources_fields.manufacturer_ratings(d),[])

    def test_read_cache_change_and_invalid_refresh_do_not_reuse_old_evidence(self):
        html=fixture()
        with TemporaryDirectory() as directory, patch.object(m2_sources,"fetch",side_effect=[
                html.encode(),html.replace("8000mA","800mA").encode(),fixture(brand={"name":"Other"}).encode()]) as fetch:
            root=Path(directory)
            d=m2_research.read(root,URL)
            m2_research.verify_snapshot(d)
            self.assertTrue(m2_research.read(root,URL)["cached"])
            self.assertEqual(fetch.call_count,1)
            new=m2_research.read(root,URL,refresh=True)
            self.assertNotEqual(d["version"],new["version"])
            m2_research.verify_snapshot(new)
            stale=m2_research.read(root,URL,refresh=True)
            self.assertEqual(stale["status"],"stale")
            self.assertEqual(stale["fields"],[])
            self.assertEqual(stale["previous_version"],new["version"])
