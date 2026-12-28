"""Single-model, public manufacturer evidence. No seller or browser session."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import m2_panasonic as panasonic, m2_research as research
from zhizao import m2_sources as sources, m2_sources_fields as fields


CODE = "EEUFR1C471"
OTHER = "EEUFR1H471"
URL = "https://industrial.panasonic.com/ww/products/pt/aluminum-cap-lead/models/" + CODE
PAIR = "<tr><td>Rated voltage (V)</td><td>16.00</td></tr>"


def sample(code=CODE):
    path = panasonic.PATH + code
    return (f'<link rel="canonical" href="https://industrial.panasonic.com{path.lower()}">'
            f'<h1 class="page-header">{code} : Aluminum Electrolytic Capacitors (Radial Lead Type)</h1>'
            f'<form id="model-detail-form" action="{path}">'
            '<h2 data-drupal-selector="edit-product-number"><div>Parts no</div>'
            f'<div>{code}<span class="icon-spacer"></span></div></h2>'
            '<div id="edit-characteristic-values-table--content"><div class="table-responsive">'
            '<table id="preformance-characteristics-data"><thead><tr><th>Item</th>'
            '<th>Performance characteristics</th></tr></thead><tbody>'
            '<tr><td>Body shape</td><td>Radial lead type</td></tr>'
            '<tr><td>Polarity type</td><td>Polar</td></tr>' + PAIR +
            '<tr><td>Capacitance (&micro;F)</td><td>470.00</td></tr>'
            '<tr><td>Tolerance on capacitance (%)</td><td>-20 - 20</td></tr>'
            '<tr><td>Body diameter (mm)</td><td>8.0</td></tr>'
            '<tr><td>Body length (mm)</td><td>11.5</td></tr>'
            '<tr><td>Lead (terminal) pitch (mm)</td><td>3.5</td></tr></tbody></table></div></div></form>')


class Panasonic(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_exact_local_lead_does_not_send_a_query_or_guess_a_spec(self):
        with patch.object(sources, "fetch", side_effect=AssertionError("unexpected network")):
            for query in (CODE.lower(), "松下 " + CODE, "Panasonic " + CODE):
                lead, = research.search(self.root, query, publisher="Panasonic")["results"]
                self.assertEqual((lead["kind"], lead["catalog_model"], lead["url"]), ("lead", CODE, URL))
                self.assertNotIn("fields", lead)
            for query in ("470uF 16V", "panasonic", "Aluminum Capacitors", CODE + " " + OTHER,
                          "EEUFR", "EEUFR1C", "EEU-FR1C471", "X" + CODE):
                self.assertEqual(research.search(self.root, query, publisher="Panasonic")["results"], [])
        with patch.object(sources, "discover", return_value=[]) as discover:
            sources.search_all("radial capacitors", None)
            self.assertNotIn("Panasonic", [call.args[0] for call in discover.call_args_list])
        for code in ("EEUFC2A5R6", "EEUFC1E221B", "ECA1HM101", OTHER):
            self.assertEqual(panasonic.model_url(code), panasonic.PREFIX + code)
            self.assertEqual(sources.publisher(panasonic.model_url(code)), "Panasonic")

    def test_not_a_generic_fetch_prefix(self):
        for bad in (URL.lower(), URL + "?q=x", URL + "#stock", URL + "/other", URL + ".pdf",
                    URL.replace(".com/", ".com.invalid/"), URL.replace("/ww/", "/jp/"),
                    panasonic.PREFIX + "custom", panasonic.PREFIX + "../" + CODE,
                    panasonic.PREFIX + CODE + "%2f", panasonic.PREFIX + CODE + "-" + OTHER):
            with self.subTest(url=bad), patch.object(sources, "build_opener") as opener:
                self.assertIsNone(sources.publisher(bad))
                with self.assertRaisesRegex(ValueError, "unapproved_url"):
                    sources.fetch(bad)
                opener.assert_not_called()

    def test_exact_snapshot_replays_original_units_and_locations(self):
        html = sample() + '<aside><table>' + PAIR.replace("16.00", "50") + '</table></aside>'
        with patch.object(sources, "fetch", return_value=html.encode()) as fetch:
            doc = research.read(self.root, URL)
            self.assertEqual(doc["status"], "ok", doc.get("reason"))
            self.assertTrue(research.read(self.root, URL)["cached"])
            fetch.assert_called_once_with(URL)
        research.verify_snapshot(doc)
        self.assertEqual(doc["manufacturer"], "Panasonic")
        self.assertEqual(doc["model"], CODE)
        self.assertEqual(doc["variant"], CODE)
        self.assertEqual(doc["scope"], "manufacturer_specification")
        self.assertEqual([(f["label"], f["values"], f["unit"]) for f in doc["fields"]], [
            ("Rated voltage", [16.0], "V"), ("Capacitance", [470.0], "μF"),
            ("Body diameter", [8.0], "mm"), ("Body length", [11.5], "mm")])
        voltage, capacitance = doc["fields"][:2]
        self.assertEqual(voltage["locator"], "specifications row 3")
        self.assertEqual(voltage["excerpt"], "Rated voltage (V) | 16.00")
        self.assertEqual(capacitance["source_unit"], "µF")
        self.assertEqual(capacitance["excerpt"], "Capacitance (µF) | 470.00")
        self.assertEqual(len({f["id"] for f in doc["fields"]}), 4)
        self.assertEqual(fields.manufacturer_ratings(doc), [])
        research.save(self.root, doc["version"], capacitance["locator"])
        self.assertEqual(research.lookup(self.root, CODE)[0]["publisher"], "Panasonic")
        with patch.object(sources, "fetch", return_value=sample(OTHER).encode()):
            stale = research.read(self.root, URL, refresh=True)
        self.assertEqual((stale["status"], stale["fields"], stale["previous_version"]),
                         ("stale", [], doc["version"]))
        self.assertEqual(research.load(self.root, doc["version"])["fields"], doc["fields"])

    def test_reject_mixed_models_units_hidden_or_malformed_tables(self):
        for before, after in (
            (CODE.lower(), OTHER.lower()), (f">{CODE} :", f">{OTHER} :"), (f">{CODE}<span", f">{OTHER}<span"),
            (panasonic.PATH + CODE, panasonic.PATH + OTHER),
            ("Radial lead type", "Surface mount type"), ("preformance-characteristics-data", "comparison"),
            (PAIR, PAIR + PAIR.replace("16.00", "50.00")), (PAIR, '<tr hidden>' + PAIR[4:]),
            (PAIR, '<tr><td>Part no</td><td>' + OTHER + '</td></tr>' + PAIR),
            ("16.00", "16 - 50"), ("16.00", "0.00"), ("16.00", "16</td><td>50"),
            ("16.00", "16<span style='display:none'>50</span>"), ("(V)", "(mV)"),
            ("&micro;F", "nF"), ("Body length", "Lead length"), ("</table>", ""),
            ("<tbody>", '<tbody><tr><td colspan="2">Several models</td></tr>'),
        ):
            with self.subTest(mutation=after), self.assertRaises(ValueError):
                fields.parse(URL, sample().replace(before, after).encode())

    @unittest.skipUnless(os.environ.get("ZHIZAO_LIVE_RESEARCH") == "1", "opt-in public manufacturer pages")
    def test_live_same_capacity_different_ratings_and_bodies(self):
        for code, expected in ((CODE, [16, 470, 8, 11.5]), (OTHER, [50, 470, 12.5, 20])):
            lead, = research.search(self.root, code, publisher="Panasonic")["results"]
            with sources.slow_retry():
                doc = research.read(self.root, lead["url"])
            self.assertEqual(doc["status"], "ok", doc.get("reason"))
            research.verify_snapshot(doc)
            self.assertEqual(doc["model"], code)
            self.assertEqual([f["values"][0] for f in doc["fields"]], expected)
            self.assertTrue(research.read(self.root, lead["url"])["cached"])
