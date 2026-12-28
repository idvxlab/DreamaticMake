"""Offline contract and fault-injection coverage for the public evidence boundary."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from zhizao import m2_research as research
from zhizao import m2_sources as sources
from zhizao.m2_sources_fields import parse


URL = "https://www.adafruit.com/product/900001"
SECOND = "https://www.adafruit.com/product/900002"
STEP = "https://www.pololu.com/file/0J123/demo.step"
ZIP = "https://www.gobilda.com/content/step_files/test.zip"
STEP_CONTENT = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;"
LEADS = b'<a href="/product/900001" data-name="Linear slide 44mm">linear</a><a href="/product/900002" data-name="Linear slide 57mm">linear</a>'


def page(width="2.5 cm", sku="900001", extra="", title="Linear slide 44mm", banner=""):
    return (f"<h1>{title}</h1><div>Product ID: <span>{sku}</span></div>{banner}"
            '<section id="technical-details"><h2>Technical Details</h2>'
            f"<li>Width: {width}</li><li>Dimensions: 10 x 20 x 6 mm</li><li>Current: 500 mA</li>"
            '<li style="display: none">Width: 100mm</li><script>Width: 999mm</script>'
            f"{extra}</section><aside><li>Width: 88mm</li></aside>").encode()


class Research(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def observe(self, data, url=URL, refresh=False):
        with patch.object(sources, "fetch", return_value=data):
            return research.read(self.root, url, refresh=refresh)

    def test_no_model_search_is_only_a_lead_and_reuses_queries(self):
        def mock_fetch(url):
            if "www.adafruit.com/search?" in url:
                return LEADS
            raise ValueError("network_unavailable")
        with patch.object(sources, "fetch", side_effect=mock_fetch) as net:
            first = research.search(self.root, "Linear slide")
            self.assertFalse(first["cached"])
            self.assertTrue(first["errors"])
            self.assertEqual([URL, SECOND], [row["url"] for row in first["results"]])
            self.assertTrue(all(row["kind"] == "lead" and "fields" not in row for row in first["results"]))
            self.assertFalse(research.lookup(self.root, "slide"))
            calls = net.call_count
            self.assertTrue(research.search(self.root, "linear  slide")["cached"])
            self.assertEqual(calls, net.call_count)
            self.assertFalse(research.search(self.root, "linear slide 57mm")["cached"])
            self.assertFalse(research.search(self.root, "linear slide", refresh=True)["cached"])
        with patch.object(sources, "fetch", side_effect=ValueError("network_unavailable")):
            no_match = research.search(self.root, "another category")
            self.assertEqual(no_match["status"], "incomplete")
            self.assertEqual([], no_match["results"])

    def test_critical_changes_and_pinned_replay(self):
        first = self.observe(page())
        self.assertEqual("supplier_specification", first["scope"])
        self.assertEqual([25.0], first["fields"][0]["values"])
        self.assertEqual("cm", first["fields"][0]["source_unit"])
        self.assertEqual("mm", first["fields"][0]["unit"])
        self.assertEqual([10, 20, 6], first["fields"][1]["values"])
        self.assertEqual(3, len(first["fields"]))
        self.assertEqual("Width: 2.5 cm", first["fields"][0]["excerpt"])
        with patch.object(sources, "fetch", side_effect=AssertionError("cache hit must be offline")):
            self.assertTrue(research.read(self.root, URL)["cached"])
        ad_changed = self.observe(page(banner="<p>checkout offer</p>"), refresh=True)
        self.assertEqual(first["version"], ad_changed["version"])
        self.assertNotEqual(first["source_sha256"], ad_changed["source_sha256"])
        self.assertEqual([], ad_changed["changes"])
        changed = self.observe(page("30 mm"), refresh=True)
        self.assertNotEqual(changed["version"], first["version"])
        self.assertEqual(["Width"], [d["label"] for d in changed["changes"]])
        self.assertEqual(first["fields"], research.load(self.root, first["version"])["fields"])
        self.assertEqual(changed["version"], research.get_latest(self.root, URL))
        new_variant = self.observe(page("30 mm", title="Linear slide variant B"), refresh=True)
        self.assertEqual("variant", new_variant["changes"][0]["label"])

    def test_no_usable_data_in_titles_or_variant_mismatch(self):
        self.assertEqual("unavailable", self.observe(page(sku="900002"))["status"])
        self.assertIsNone(research.get_latest(self.root, URL))
        body = b'<h1>Width: 77 mm</h1>Product ID: <span>900001</span><section id="technical-details"><p>See details below</p></section>'
        self.assertEqual([], self.observe(body)["fields"])
        line = "<li>Input voltage: 3-6V</li><li>Height: 8 ±0.5mm</li><li>Pitch: about 2.5mm</li>"
        mixed = self.observe(page("1 in", extra=line))
        self.assertEqual(3, len(mixed["fields"]))
        self.assertEqual([25.4], mixed["fields"][0]["values"])
        self.assertEqual(3, len(mixed["snippets"]))

    def test_hidden_and_ambiguous_sections_are_not_evidence(self):
        hidden = page().replace(b'id="technical-details"', b'id="technical-details" hidden')
        self.assertFalse(self.observe(hidden)["fields"])
        self.assertFalse(self.observe(page() + page())["fields"])
        fake = b'<script><section id="technical-details"><li>Width: 1mm</li></section></script>'
        self.assertEqual([25], self.observe(fake + page())["fields"][0]["values"])

    def test_failure_and_expiry_preserve_prior_snapshot(self):
        first = self.observe(page())
        self.assertEqual("fresh", research.freshness(self.root, URL))
        with patch.object(research, "SPEC_TTL", 0), patch.object(sources, "fetch", side_effect=OSError()):
            self.assertEqual("stale", research.freshness(self.root, URL))
            blocked = research.read(self.root, URL)
            self.assertEqual("stale", blocked["status"])
            self.assertEqual(first["version"], blocked["previous_version"])
            self.assertEqual([], blocked["fields"])
            self.assertTrue(research.lookup(self.root, "slide")[0]["stale"])
        self.assertEqual(first["version"], research.get_latest(self.root, URL))
        self.assertEqual(first["fields"], research.load(self.root, first["version"])["fields"])
        self.assertEqual("stale", research.freshness(self.root, URL))
        self.assertTrue(research.lookup(self.root, "slide")[0]["stale"])
        self.assertFalse(self.observe(page())["cached"])
        self.assertEqual("fresh", research.freshness(self.root, URL))

    def test_cross_project_knowledge_contains_only_scoped_public_text(self):
        first = self.observe(page(extra="<li>Material: brushed aluminium</li>"))
        locator = first["snippets"][0]["locator"]
        for _ in range(2):
            saved = research.save(self.root, first["version"], locator, "material")
        self.assertEqual("Material: brushed aluminium", saved["excerpt"])
        self.assertEqual(1, len(research.lookup(self.root, "brushed aluminium")[0]["saved"]))
        for params in [(locator, "personal-project"), ("operator note", "material")]:
            with self.assertRaises(ValueError):
                research.save(self.root, first["version"], *params)
        self.observe(page("30mm"), refresh=True)
        matches = research.lookup(self.root, "slide")
        self.assertFalse(matches[0]["superseded"])
        self.assertFalse(matches[0]["saved"])
        self.assertTrue(matches[1]["superseded"])

    def test_comparison_rejects_conflicts_units_and_missing_indices(self):
        first = self.observe(page("22mm", extra="<li>Width: 23mm</li>"))
        second = self.observe(page("20mm", "900002"), SECOND)
        self.assertEqual(["width"], first["conflicts"])
        expected = {"label": "Width", "unit": "mm", "index": 0, "op": "max", "value": 21}
        compare = research.compare(self.root, [first["version"], second["version"]], [expected])
        self.assertEqual(["unknown", "pass"], [r["status"] for r in compare["rows"]])
        for change, status in [({"unit": "cm"}, "unknown"), ({"label": "Length"}, "unknown"),
                               ({"index": 2}, "unknown"), ({"value": 17}, "fail"),
                               ({"label": "Dimensions", "index": 1, "op": "eq", "value": 20}, "pass")]:
            row = research.compare(self.root, [second["version"]], [{**expected, **change}])["rows"][0]
            self.assertEqual(status, row["status"])
        with self.assertRaises(ValueError):
            research.compare(self.root, [second["version"]], [{**expected, "value": True}])

    def test_stale_concurrent_response_cannot_replace_a_newer_observation(self):
        waiting = threading.Event()
        release = threading.Event()
        def fetch(_):
            if not waiting.is_set():
                waiting.set()
                self.assertTrue(release.wait(5))
                return page("10mm")
            return page("30mm")
        with patch.object(sources, "fetch", side_effect=fetch), ThreadPoolExecutor(max_workers=2) as pool:
            old = pool.submit(research.read, self.root, URL, True)
            self.assertTrue(waiting.wait(5))
            new = research.read(self.root, URL, True)
            release.set()
            stale = old.result()
        self.assertEqual("stale", stale["status"])
        self.assertEqual([], stale["fields"])
        self.assertEqual(new["version"], research.get_latest(self.root, URL))

    def test_integrity_and_invalid_id(self):
        version = self.observe(page())["version"]
        doc = research.load(self.root, version)
        self.assertIs(doc, research.verify_snapshot(doc, version))
        with self.assertRaises(ValueError):
            research.verify_snapshot(doc, "f" * 64)
        with self.assertRaises(ValueError):
            research.verify_snapshot({**doc, "model": "wrong variant"}, version)
        with self.assertRaises(ValueError):
            research.verify_snapshot({**doc, "fields": [{**f, "id": "0" * 16} for f in doc["fields"]]}, version)
        doc["fields"][0]["values"] = [999]
        with self.assertRaises(ValueError):
            research.verify_snapshot(doc, version)
        with sqlite3.connect(self.root / "evidence.sqlite3") as db:
            db.execute("UPDATE docs SET data='{}'")
        db.close()
        for key in (version, "../file"):
            with self.assertRaises(ValueError):
                research.load(self.root, key)

    def test_url_and_search_restrictions(self):
        forbidden = ["http://www.adafruit.com/product/1", URL+"?cookie=bad", URL+"#foo",
                     "https://www.adafruit.com@127.0.0.1/product/2", "https://127.0.0.1/",
                     "https://www.pololu.com:443/product/1", "https://item.jd.com/123.html",
                     "https://www.pololu.com/file/0J5/../a.step", "https://raw.githubusercontent.com/other/docs/a.pdf",
                     "https://www.adafruit.com/product/1\n", "https://www.adafruit.com/account",
                     "https://www.adafruit.com/product/%2e%2e/account"]
        with patch.object(sources, "fetch", side_effect=AssertionError("must not fetch")):
            for url in forbidden:
                self.assertEqual("blocked", research.read(self.root, url)["status"])
                with self.assertRaises(ValueError):
                    research.download_step(self.root, url)
            for q in ("api-key xyz", "password 123", "bill@example.com", "https://private/path", "user 1234567890123"):
                with self.assertRaises(ValueError):
                    research.search(self.root, q)
        with self.assertRaises(ValueError):
            sources._NoRedirect().redirect_request(None, None, 302, "", {}, URL)

    def test_step_and_zip_are_bounded_and_never_use_archive_paths(self):
        def packaged(name, content=STEP_CONTENT):
            data = BytesIO()
            with ZipFile(data, "w") as archive:
                archive.writestr(name, content)
            return data.getvalue()
        with patch.object(sources, "fetch", return_value=STEP_CONTENT):
            path = research.download_step(self.root, STEP)
            self.assertEqual(STEP_CONTENT, path.read_bytes())
        with patch.object(sources, "fetch", return_value=packaged("model.stp")):
            self.assertEqual(path, research.download_step(self.root, ZIP))
        for url, data in [(ZIP, packaged("../move.step")), (ZIP, packaged("model.step", b"error")),
                          (STEP, b"<html>login</html>"), (STEP, STEP_CONTENT.replace(b"DATA;", b"REFERENCE;"))]:
            with patch.object(sources, "fetch", return_value=data), self.assertRaises(ValueError):
                research.download_step(self.root, url)

    def test_distinct_manufacturer_technical_sections(self):
        html = b"""<h1>Widget</h1>Pololu item #:</span><span>987</span>
        Brand:</span><span>Pololu</span><div class="tab_page"><h2>Dimensions</h2>
        <table><tr><th>Shaft diameter:</th><td>0.5 in<sup>1</sup></td></tr></table>
        <div id="small_related_items"><li>Thickness: 8 mm</li></div>"""
        result = parse("https://www.pololu.com/product/987/specs", html)
        self.assertEqual("manufacturer_specification", result["scope"])
        self.assertEqual([12.7], result["fields"][0]["values"])
        self.assertEqual(1, len(result["fields"]))
        text = b"""<h1>Part</h1><script>{"sku":"98327","brand":{"name":"Waveshare"}}</script>
        <div>Specifications</div><table><tr><th>Width</th><td>33 mm</td>
        <th>Operating voltage</th><td>5 V</td></tr></table>"""
        result = parse("https://www.waveshare.com/part.htm", text)
        self.assertEqual(["Width", "Operating voltage"], [f["label"] for f in result["fields"]])
        with self.assertRaises(ValueError):
            parse("https://www.waveshare.com/part.htm", text + b'{"sku":"98765"}')

    def test_material_guide_excludes_user_comments(self):
        url = "https://help.prusa3d.com/article/material_901"
        data = """<h1>New material</h1><div data-sentry-component="ParsedContent">
            <p>Recommended bed temperature: 55 °C for the first layer, 50 °C for the other layers</p>
            </div>Was this article helpful?<p>Speed: 1234mm</p>""".encode()
        result = self.observe(data, url)
        self.assertEqual("publisher_guidance", result["scope"])
        self.assertEqual([[55], [50]], [f["values"] for f in result["fields"]])
        self.assertNotIn("1234", json.dumps(result))
