import unittest
from unittest.mock import patch

from zhizao import research


class ResearchTests(unittest.TestCase):
    def test_chosen_50_mm_fan_resolves_hole_spacing_offline(self):
        with patch.object(research.sourcing, "discover", side_effect=AssertionError("unexpected search")):
            result = research.collect("要做手持风扇，选 50 mm USB 风扇，5 V，打印框按孔距定位。", live=True)
        self.assertEqual(len(result["records"]), 1)
        fan = result["records"][0]
        self.assertEqual(fan["id"], "adafruit-6099")
        self.assertEqual(fan["match"], "specified_dimensions")
        self.assertIn("40 × 40 mm", fan["facts"]["安装孔"])
        self.assertIn("总厚", fan["pending_confirmation"][0])
        self.assertEqual(result["metrics"]["new_search_fetches"], 0)

    def test_mounting_pitch_is_distinct_from_frame_and_voltage(self):
        pitch = research.collect("请选择孔距 40 mm 的 5V 风扇")
        self.assertEqual([r["id"] for r in pitch["records"]], ["adafruit-6099"])
        frame = research.collect("我要 40 mm 风扇")
        self.assertEqual([r["id"] for r in frame["records"]], ["noctua-nf-a4x10-5v"])
        for req in ("请选择 40 mm 风扇，孔距 40 mm", "选 50 mm 风扇，15V", "选 50 mm 风扇，5.5V"):
            self.assertFalse(research.collect(req)["records"])

    def test_exact_source_and_electrical_variants(self):
        data = research.collect("安装Adafruit #6099风扇，接 https://www.adafruit.com/product/1620?tag=abc")
        self.assertEqual({r["id"] for r in data["records"]}, {"adafruit-6099","adafruit-1620"})
        self.assertTrue(all(r["match"] == "exact_model" for r in data["records"]))
        other = research.collect("请选择Noctua NF-A4x10 5V PWM风扇")
        self.assertFalse(other["records"])
        self.assertIn("NF-A4x10 5V PWM", other["unreviewed_models"])

    def test_only_explicit_unknown_part_numbers_search_and_never_open_supplied_url(self):
        observed = {"status":"results_observed", "observed_at":"2026-12-02", "results":[
            {"title":"TMP117AIDRVR datasheet", "url":"https://www.ti.com/product/TMP117AIDRVR?tracking=abc"},
            {"title":"Other component", "url":"https://example.test/wrong"},
        ]}
        with patch.object(research.sourcing, "discover", return_value=(observed, True)) as fetch:
            dormant = research.collect("装完 TMP117AIDRVR 了", live=True)
            offline = research.collect("请选择 TMP117AIDRVR，见 https://parts.example/a?token=hidden")
            result = research.collect("请查 TMP117AIDRVR 的尺寸，见 https://parts.example/a?token=hidden", live=True)
        fetch.assert_called_once_with('"TMP117AIDRVR" datasheet dimensions')
        self.assertEqual(dormant["metrics"]["new_search_fetches"], 0)
        self.assertFalse(offline["records"])
        self.assertEqual(result["metrics"]["cached_queries"], 1)
        self.assertEqual(result["leads"][0], {"url":"https://parts.example/a", "status":"user_link_unverified"})
        self.assertEqual(result["leads"][1]["status"], "search_leads_only")
        self.assertEqual(result["leads"][1]["results"],
                         [{"title":"TMP117AIDRVR datasheet", "url":"https://www.ti.com/product/TMP117AIDRVR"}])
        self.assertNotIn("hidden", str(result))

    def test_unavailable_and_unrelated_results_have_no_facts(self):
        results = {"ALPHA123": {"status":"network_unavailable"},
                   "BETA456": {"status":"results_observed","results":[{"title":"some part","url":"https://example.test/a"}]}}
        with patch.object(research.sourcing, "discover", side_effect=lambda q:(results[q.split('"')[1]],False)) as fetch:
            result = research.collect("比较并选型 ALPHA123 BETA456 GAMMA789", live=True)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual([l["status"] for l in result["leads"]], ["network_unavailable","no_model_match"])
        self.assertFalse(result["records"])
        self.assertEqual(result["metrics"]["new_search_fetches"], 2)

    def test_domain_and_access_boundaries(self):
        observed = {"status":"results_observed", "results":[
            {"title":"ESP32-S3-DevKitC-1", "url":"https://docs.espressif.com/example"},
            {"title":"ESP32-S3-DevKitC-1", "url":"https://docs.espressif.com.distributor.test/board"},
        ]}
        msg = "请查 ESP32-S3-DevKitC-1 的安装图，参考 https://[::1]/SECRET42"
        with patch.object(research.sourcing, "discover", return_value=(observed,False)) as fetch:
            outcome = research.collect(msg, live=True)
        fetch.assert_called_once_with('"ESP32-S3-DevKitC-1" site:docs.espressif.com')
        self.assertEqual(len(outcome["leads"]), 1)
        self.assertEqual(outcome["leads"][0]["results"], observed["results"][:1])
        self.assertNotIn("SECRET42", str(outcome))
        with patch.object(research.sourcing, "discover", side_effect=OSError("cache unavailable")):
            failure = research.collect(msg, live=True)
        self.assertEqual(failure["metrics"]["discovery_errors"], 1)
        self.assertEqual(failure["leads"][0]["status"], "search_unavailable")
