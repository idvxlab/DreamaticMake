import csv
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import sourcing


class ProcurementTests(unittest.TestCase):
    def test_jd_public_permalink_is_a_candidate_without_a_numeric_sku(self):
        url="https://item.jd.com/product/8r8l-A5C3u36Tgq83WjyTA.html"
        offer=sourcing.canonical_offer({"url":url+"?utm_source=private&skuId=999","variant":"M4"})
        self.assertEqual(offer,{"url":url,"platform":"JD","sku":"","variant":"M4"})
        self.assertEqual(sourcing.canonical_offer(url.replace("item.jd.com","item.jd.com.other.test")),
                         {"status":"unsupported_product_url"})

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "output"
        env = patch.dict(os.environ, {"ZHIZAO_SOURCING_CACHE": str(self.out.parent / "cache")})
        env.start()
        self.addCleanup(env.stop)

    def test_variant_inventory_and_csv(self):
        rows = [{"id":"fan","name":"风扇","model":"Noctua NF-A4x10 5V PWM","qty":1,"owned_qty":1},
                {"id":"ok","name":"风扇","model":"Noctua NF-A4x10 5V","qty":1},
                {"id":"plate","name":"底板","action":"print","qty":2}]
        result = sourcing.source_bom(rows,self.out)
        fan, exact, plate = result["items"]
        self.assertIsNone(fan["source_id"])
        self.assertFalse(fan["purchase_products"])
        self.assertFalse(plate["purchase_products"])
        self.assertEqual(exact["source_id"],"noctua-nf-a4x10-5v")
        self.assertNotIn("search_links", exact)
        self.assertIsNone(exact["price"])
        with (self.out/"采购清单.csv").open(encoding="utf-8-sig",newline="") as f:
            self.assertEqual(len(list(csv.reader(f))),4)

    def test_checkout_combines_shared_parts_and_invalidates_changed_interfaces(self):
        from zhizao.purchase_links import CATALOG
        rows = [{"id":str(i),"name":entry["name"],"spec":entry["spec"],"qty":2 if entry["name"].startswith("托板固定") else 1}
                for i,entry in enumerate(CATALOG["assemblies"]) if entry["name"].startswith(("托板固定", "M4 平垫圈"))]
        changed = {**rows[0], "id":"changed", "spec":"改用 M6 且垫圈厚度至少 2 mm"}
        result = sourcing.source_bom([*rows,changed],self.out)
        washer = next(line for line in result["shopping_lines"] if line["name"].startswith("WF19 "))
        self.assertEqual((washer["required"],washer["packs_needed"],len(washer["parts"])), (8,1,2))
        self.assertFalse(result["items"][-1]["purchase_products"])
        with (self.out/"购买明细.csv").open(encoding="utf-8-sig",newline="") as f:
            lines=list(csv.DictReader(f))
        self.assertEqual(sum(row["直接购买链接"]==washer["url"] for row in lines),1)
        self.assertEqual(lines[-1]["直接购买链接"],"")
        rows[1]["owned_qty"] = rows[1]["qty"]
        revised=sourcing.source_bom(rows,self.out,previous=result)
        self.assertEqual(next(p["required"] for p in revised["shopping_lines"] if p["url"]==washer["url"]),4)

    def test_hand_fan_supplier_ids_keep_measured_items_separate(self):
        rows = [{"id":"fan", "name":"50 mm 护网风扇", "model":"Adafruit #6099", "qty":1},
                {"id":"switch", "name":"USB 线载开关", "model":"Adafruit #1620", "qty":1},
                {"id":"wrong", "name":"USB 风扇", "model":"Adafruit #60990", "qty":1},
                {"id":"generic", "name":"类似 50 mm 风扇", "model":"其他品牌 6099", "qty":1}]
        report = sourcing.source_bom(rows, self.out)
        self.assertEqual([row["source_id"] for row in report["items"]],
                         ["adafruit-6099","adafruit-1620",None,None])
        fan, switch = report["sources"]
        self.assertEqual(fan["url"], "https://www.adafruit.com/product/6099")
        self.assertIn("40 × 40 mm",fan["facts"]["安装孔"])
        self.assertIn("总厚",fan["pending_confirmation"][0])
        self.assertEqual(switch["facts"]["开关盒"], "60 × 26 × 14 mm")
        self.assertIn("数据线不导通",switch["facts"]["开关"])
        self.assertTrue(switch["drawing"].endswith("/1620-ds.pdf#page=1"))
        self.assertTrue(all(row["price"] is None and row["stock"] is None for row in report["items"]))

    def test_canonical_urls_and_unchecked_offers(self):
        urls = [{"url":"https://detail.tmall.com/item.htm?id=23&skuId=91&spm=private", "variant":"5V 三针"},
                "https://fake.test/item.htm?id=1","https://user@item.jd.com/1.html",
                "https://www.amazon.com/part/dp/B000000000/?tag=private"]
        res=sourcing.source_bom([{"name":"指定型风扇","qty":1,"offers":urls}],self.out)
        checks=res["items"][0]["offer_checks"]
        self.assertEqual([c["status"] for c in checks].count("unsupported_product_url"),2)
        self.assertTrue(all(not c.get("selectedSkuVerified") for c in checks))
        serialized=(self.out/"procurement.json").read_text(encoding="utf-8")
        self.assertNotIn("private",serialized)
        self.assertNotIn("fake.test",serialized)

    def test_revision_skips_previous_survey_and_preserves_timestamp(self):
        rows=[{"name":"控制板","model":"Pololu #1350","qty":1,"id":"board","spec":"已焊排针"}]
        previous=sourcing.source_bom(rows,self.out)
        previous["metrics"]["has_live_history"]=True
        previous["items"][0]["offer_observations"]=[{"platform":"JD","status":"site_challenge","candidates":[],"observed_at":"2026-12-01"}]
        previous["sources"][0]["live_check"]={"status":"fields_observed","observed_at":"2026-12-01"}
        with patch.object(sourcing,"_get_page",side_effect=AssertionError("unexpected network")), \
             patch.object(sourcing,"_run_probe",side_effect=AssertionError("unexpected browser")):
            actual=sourcing.source_bom(rows,self.out,live=True,previous=previous)
        self.assertEqual(actual["metrics"]["carried_rows"],1)
        self.assertEqual(actual["metrics"]["new_market_queries"],0)
        self.assertEqual(actual["items"][0]["offer_observations"],previous["items"][0]["offer_observations"])

    def test_delta_only_checks_new_part(self):
        old = [{"id":"a","name":"开关","qty":1}]
        prev=sourcing.source_bom(old,self.out)
        prev["metrics"]["live"]=True
        prev["items"][0]["offer_observations"]=[{"platform":"JD","status":"results_observed",
            "candidates":[{"status":"product_page_model_observed","url":"https://item.jd.com/123456.html","title":"开关"}]}]
        with patch.object(sourcing,"_get_page",return_value=(None,"network_unavailable")), \
             patch.object(sourcing,"_run_probe",return_value=[]) as probe:
            res=sourcing.source_bom(old+[{"id":"b","name":"连接器","qty":2}],self.out,live=True,previous=prev)
        self.assertEqual(res["metrics"]["new_market_queries"],1)
        self.assertEqual(probe.call_args.args[0][0]["query"],"连接器")
        self.assertEqual(res["metrics"]["carried_rows"],1)

    def test_explicit_sku_check_cache_isolated_by_selected_variant(self):
        sample={"id":"f","name":"风扇","qty":1,"model":"Noctua NF-A4x10 5V",
                "offer_url":"https://item.jd.com/123456.html?tracking=secret","variant":"5V"}
        def page_result(rows):
            return [dict(query=r["query"],requestedUrl=r["direct"]["url"],variant=r["direct"]["variant"],
                         status="model_observed_variant_unconfirmed",selectedSkuVerified=False) for r in rows]
        with patch.object(sourcing,"_get_page",return_value=(None,"network_unavailable")), \
             patch.object(sourcing,"_run_probe",side_effect=page_result) as probe:
            a=sourcing.source_bom([sample],self.out,live=True,live_query_limit=0)
            b=sourcing.source_bom([sample],self.out,live=True,live_query_limit=0)
            c=sourcing.source_bom([dict(sample,variant="12V")],self.out,live=True,live_query_limit=0)
        self.assertEqual([x["metrics"]["new_direct_checks"] for x in (a,b,c)],[1,0,1])
        self.assertEqual(probe.call_count,2)
        self.assertIsNone(c["items"][0]["stock"])

    def test_recorded_offer_survives_cache_expiry_but_refresh_observes_again(self):
        row = {"id": "f", "name": "风扇", "model": "ABC", "qty": 1,
               "offer_url": "https://item.jd.com/123.html", "variant": "三针"}
        old = sourcing.source_bom([row], self.out)
        old["metrics"]["has_live_history"] = True
        offer = old["items"][0]["offer_checks"][0]
        offer.update(status="model_observed_variant_unconfirmed", observed_at="2026-01-01", selectedSkuVerified=False)
        with patch.object(sourcing, "_run_probe", return_value=[]) as probe:
            reused = sourcing.source_bom([row], self.out, previous=old, live=True, live_query_limit=0)
            fresh = sourcing.source_bom([row], self.out, previous=old, live=True, live_query_limit=0, force_refresh=True)
        self.assertEqual(reused["items"][0]["offer_checks"][0], offer)
        self.assertEqual(reused["metrics"]["new_direct_checks"], 0)
        self.assertEqual(fresh["metrics"]["new_direct_checks"], 1)
        self.assertEqual(probe.call_count, 1)
