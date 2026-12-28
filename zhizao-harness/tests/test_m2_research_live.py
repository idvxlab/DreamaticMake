"""Optional real-source smoke test. Nothing here is loaded by the planner.

Run with ZHIZAO_LIVE_RESEARCH=1. Uses a clean temporary library, no part
numbers, and the first two readable spec sheets with the requested fields.
Downstream CAD import and physical fit are separate tests.
"""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zhizao import m2_research as research


@unittest.skipUnless(os.environ.get("ZHIZAO_LIVE_RESEARCH") == "1", "opt-in live engineering sources")
class LiveResearch(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def documents(self, phrase, provider=None):
        search = research.search(self.root, phrase)
        self.assertEqual("ok", search["status"], search.get("errors"))
        self.assertFalse(search["cached"])
        self.assertTrue(research.search(self.root, phrase)["cached"])
        for lead in search["results"]:
            if provider and lead["publisher"] != provider:
                continue
            self.assertEqual("lead", lead["kind"])
            doc = research.read(self.root, lead["url"])
            print(json.dumps({"phrase": phrase, "url": lead["url"], "status": doc["status"],
                              "version": doc.get("version"), "reason": doc.get("reason")}))
            if doc["status"] == "ok":
                yield doc

    def test_unmodelled_category_and_comparison(self):
        docs = []
        for doc in self.documents("USB fan"):
            index = {f["label"]: f for f in doc["fields"] if not f.get("conflict")}
            dims = index.get("Dimensions", {})
            if dims.get("unit") == "mm" and len(dims["values"]) == 3 and "Mounting hole diameter" in index:
                docs.append(doc)
            if len(docs) == 2:
                break
        self.assertEqual(2, len(docs), "fewer than two documented candidates")
        self.assertNotEqual(docs[0]["model"], docs[1]["model"])
        rows = research.compare(self.root, [d["version"] for d in docs],
                                [{"label": "Dimensions", "unit": "mm", "index": 0, "op": "max", "value": 50}])["rows"]
        for row in rows:
            check = row["checks"][0]
            self.assertEqual("pass" if check["actual"] <= 50 else "fail", row["status"])
            print(row["model"], check["actual"], check["unit"], row["status"])
        first = docs[0]
        self.assertTrue(research.read(self.root, first["url"])["cached"])
        again = research.read(self.root, first["url"], refresh=True)
        self.assertEqual("ok", again["status"])
        self.assertFalse(again["cached"])
        self.assertEqual(first["fields"], research.load(self.root, first["version"])["fields"])

    def test_public_process_knowledge(self):
        doc = next(self.documents("PETG", "Prusa Research"))
        field = next(f for f in doc["fields"] if f["unit"] == "°C")
        saved = research.save(self.root, doc["version"], field["locator"], "process")
        self.assertEqual(saved["excerpt"], research.lookup(self.root, "PETG")[0]["saved"][0]["excerpt"])

    def test_supplier_step_search_and_download(self):
        for doc in self.documents("mounting hub", "Pololu"):
            for link in doc["links"]:
                if link["kind"] == "step":
                    path = research.download_step(self.root, link["url"])
                    print(link["url"], path.name, path.stat().st_size)
                    self.assertGreater(path.stat().st_size, 1024)
                    return
        self.fail("no STEP associated with the returned models")
