import csv
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import sourcing
from zhizao.report import purchasing_table


class PackageEstimateTests(unittest.TestCase):
    def setUp(self):
        self.record = json.loads((sourcing.ROOT / "evaluations/jd-standard-part.json").read_text("utf-8-sig"))
        detail = self.record["detail"]
        self.offer = {**sourcing.canonical_offer({"url": detail["requestedUrl"], "variant": detail["variant"]}),
                      **{k: detail[k] for k in ("title", "modelMention", "status", "selectedSkuVerified")},
                      "observed_at": detail["evidence"]["observedAt"]}
        self.item = {"to_buy": self.record["required_qty"], "unit": "件"}

    def test_replays_saved_jd_detail_through_inventory_report_and_csv(self):
        row = {"id": "lock_nut", "name": "M4 尼龙锁紧螺母", "qty": 2, "action": "buy",
               "offers": [{"url": self.offer["url"], "variant": "M4"}]}
        with TemporaryDirectory() as temp, patch.dict(os.environ, {"ZHIZAO_SOURCING_CACHE": str(Path(temp) / "cache")}), \
             patch.object(sourcing, "_run_probe", side_effect=AssertionError("unexpected browser")):
            out = Path(temp) / "delivery"
            old = sourcing.source_bom([row], out)
            self.assertNotIn("package_estimates", old["items"][0])
            old["items"][0]["offer_checks"] = [self.offer]
            current = sourcing.source_bom([row], out, previous=old)
            estimate = current["items"][0]["package_estimates"][0]
            self.assertEqual([estimate[k] for k in ("units_per_pack", "packs_needed", "surplus_units")], [50, 1, 48])
            self.assertFalse(estimate["selected_sku_verified"])
            self.assertEqual(estimate["source_title"], self.record["detail"]["title"])
            self.assertEqual(current["metrics"]["new_direct_checks"], 0)
            self.assertIsNone(current["items"][0]["price"])
            self.assertIsNone(current["items"][0]["stock"])
            page = purchasing_table({"bom": [row]}, current)
            self.assertIn(estimate["note"], page)
            self.assertIn(estimate["url"], page)
            self.assertIn("SKU 待核实", page)
            self.assertIn("若所选规格", current["items"][0]["selection_note"])
            with (out / "采购清单.csv").open(encoding="utf-8-sig", newline="") as file:
                self.assertIn(estimate["note"], next(csv.DictReader(file))["按欠料量估算包装"])
            revised = sourcing.source_bom([{**row, "qty": 64, "owned_qty": 13}], out, previous=current)
            changed = revised["items"][0]["package_estimates"][0]
            self.assertEqual((changed["shortage"], changed["packs_needed"], changed["surplus_units"]), (51, 2, 49))
            self.assertEqual(estimate["surplus_units"], 48)

    def test_ambiguous_or_search_only_evidence_never_yields_an_order_quantity(self):
        titles = ["M3 M4 50支/袋", "M4 20、50支/袋", "M4 20-50支/袋", "M4 20,50支/袋",
                  "M4 50支/袋 或 20支/袋", "M4 50支/袋 × 2", "M4 50支/袋 2袋",
                  "M4 螺丝螺母组合 50支/袋", "M4 M5 多规格，每袋50支", "M3-5 螺母 50支/袋",
                  "5V 12V 灯 50只/盒", "M4 黑色 白色 50支/袋", "M4 螺母 50克/袋",
                  "M4 螺母 A款 B款 50支/袋", "M3M4M5 50支/袋", "M4 螺母 50对/袋",
                  "M4 螺母 50支", "M4 螺母 50支/袋 " + "x" * 150]
        for title in titles:
            with self.subTest(title=title):
                self.assertIsNone(sourcing.package_estimate(self.item, {**self.offer, "title": title}))
        for data in ({"status": "search_result"}, {"status": "product_page_model_observed"},
                     {"status": "site_challenge"}, {"status": "selected_option_conflicts_with_model"},
                     {"modelMention": False}, {"observed_at": ""}, {"variant": "M4 20支/袋"},
                     {"title": "", "variant": "50支/袋"}):
            self.assertIsNone(sourcing.package_estimate(self.item, {**self.offer, **data}))
        for change in ({"unit": "米"}, {"unit": "套"}, {"unit": "袋"}, {"to_buy": 0}, {"to_buy": 2.5}):
            self.assertIsNone(sourcing.package_estimate({**self.item, **change}, self.offer))
        changed = {**self.offer, "title": "M4 螺母 每盒装１０只"}
        self.assertEqual(sourcing.package_estimate({"to_buy": 20, "unit": "件"}, changed)["surplus_units"], 0)
