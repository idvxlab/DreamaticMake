import os
import tempfile
import unittest
from unittest.mock import patch

from zhizao import datasheets as d, research


class DocumentEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env=patch.dict(os.environ,{"ZHIZAO_SOURCING_CACHE":self.tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def test_exact_product_distinct_mm_fields_shell_and_units(self):
        html=b"""<h1>Carrier</h1><p>Pololu item #: 2133</p><input hidden><h2>Dimensions</h2>
        <table><tr><td>Size</td><td>0.6&quot; x 0.8&quot;</td></tr>
        <tr><td>Mounting hole diameter</td><td>2.2 mm</td></tr>
        <tr style="display: none"><td>Mounting hole spacing</td><td>40 mm</td></tr></table>
        <h2>Similar products</h2><p>Mounting hole spacing: 12 mm</p>"""
        u="https://www.pololu.com/product/2133/specs"
        result=d._extract("Pololu #2133",u,html)
        self.assertEqual(result["status"],"fields_observed")
        self.assertEqual([(f["label"],f["values"]) for f in result["fields"]],
                         [("外形尺寸（原文轴序）",[15.24,20.32]),("安装孔直径",[2.2])])
        self.assertFalse(d._extract("Pololu #2134",u,html)["fields"])
        self.assertIsNone(d._field("Hole spacing: 4 mm or 5 mm","x"))
        self.assertIsNone(d._field("Pitch: 2.54 mm","x"))

    def test_single_sku_and_conflict_checks(self):
        u=d.ARDUINO+"/hardware/nano/boards/nano-every/tech-specs.yml"
        y=b"Board:\n  SKU: ABX00028\nDimensions:\n  Width: 18 mm\n  Length: 45 mm\n"
        self.assertEqual(d._extract("ABX00028",u,y)["fields"][0]["locator"],"Dimensions / line 4")
        for form in (y.replace(b"ABX00028",b"ABX00028 / ABX00029"), y.replace(b"ABX00028",b"ABX000280")):
            result=d._extract("ABX00028",u,form)
            self.assertEqual((result["status"],result["fields"]),("family_or_other_model",[]))
        self.assertEqual(d._extract("ABX00028",u,y+b"  Width: 25 mm\n")["status"],"conflicting_rows")

    def test_approved_links_and_unparsed_pdf_never_yield_values(self):
        for u in ("http://www.pololu.com/product/2133","https://www.pololu.com.evil.test/product/2133",
                  "https://raw.githubusercontent.com/someone/docs/main/data.yml",
                  "https://www.pololu.com/product/2133?to=localhost","https://www.pololu.com:8443/product/2133"):
            self.assertFalse(d.allowed(u))
        with patch.object(d.shutil,"which",return_value=None):
            r=d._extract("DEMO123","https://www.pololu.com/file/0J1/demo.pdf",b"%PDF-1 bogus 50 mm")
        self.assertEqual((r["status"],r["fields"]),("pdf_text_reader_unavailable",[]))

    def test_explicit_question_only_and_warm_cache(self):
        spec=d.ARDUINO+"/hardware/nano/boards/nano-every/tech-specs.yml"
        data={d.INDEX:b"nano-every:\n  SKU: ABX00028\n",
              spec:b"Board:\n  Name: Arduino Nano Every\n  SKU: ABX00028\nDimensions:\n  Width: 18 mm\n  Length: 45 mm\n"}
        search={"status":"results_observed","results":[{"url":"https://untrusted.test/ABX00028","title":"ABX00028 80 mm"}]}
        with patch.object(research.sourcing,"discover",return_value=(search,True)), \
             patch.object(d,"_read",side_effect=lambda u:(data[u],"ok",u)) as fetch:
            for text,live in (("请选择 ABX00028",True),("查 ABX00028 的外形尺寸",False)):
                self.assertFalse(research.collect(text,live=live)["documents"])
            first=research.collect("查 ABX00028 的尺寸和孔距",live=True)
            warm=research.collect("查 ABX00028 的尺寸和孔距",live=True)
        self.assertEqual(fetch.call_count,2)
        self.assertEqual(first["metrics"]["new_document_fetches"],2)
        self.assertEqual(warm["metrics"]["document_cache_hits"],2)
        self.assertEqual(first["records"],warm["records"])
        self.assertEqual(first["records"][0]["facts"],{"外形宽度":"18 mm","外形长度":"45 mm"})
        self.assertIn("安装孔中心距",first["records"][0]["pending_confirmation"][0])
        answer=research.answer_spec_question("ABX00028 的孔距和板宽是多少？",first)
        self.assertIn("外形宽度为 18 mm",answer["note"])
        self.assertIn("安装孔中心距在该文档中未核实",answer["note"])

    def test_primary_document_without_search_snippet_facts(self):
        search={"status":"results_observed","results":[{"url":"https://untrusted.test/DEMO555","title":"DEMO555 80 mm"}]}
        with patch.object(research.sourcing,"discover",return_value=(search,True)), \
             patch.object(d,"_read",side_effect=AssertionError("outside allowlist")):
            res=research.collect("我选择 DEMO555，请查安装孔距",live=True)
        self.assertFalse(res["records"])
        self.assertEqual(res["documents"][0]["status"],"no_approved_model_document")
        self.assertIn("next_check",res["documents"][0])

    def test_supplied_exact_official_product_url_resolves_identity(self):
        u="https://www.adafruit.com/product/3367"
        html=b"<h1>Module</h1><p>Product ID: 3367</p><h2>Technical Details</h2><li>Board width: 14 mm</li>"
        with patch.object(research.sourcing,"discover",return_value=({"status":"no_extractable_result"},True)), \
             patch.object(d,"_read",return_value=(html,"ok",u)) as get:
            res=research.collect("请查这个模块的外形尺寸 "+u,live=True)
        get.assert_called_once_with(u)
        self.assertEqual(res["records"][0]["model"],"Adafruit #3367")
