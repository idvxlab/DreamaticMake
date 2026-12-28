from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import project
from zhizao.reuse import file_hash


def indicator_spec():
    return {
        "name": "指示灯座",
        "parts": [{"id": "base", "name": "底板", "mode": "print", "shape": "box",
                   "size": [25, 20, 3], "offset": [0, 0, 0], "spec": "测试夹具"}],
        "materials": [{"id": "supply", "name": "电源", "qty": 1, "spec": "5 V / 1 A"},
                      {"id": "lamp", "name": "灯", "qty": 1, "spec": "5 V / 0.2 A"}],
        "steps": [{"title": "打印底板", "instruction": "用底面打印。", "parts": ["base"]},
                  {"title": "装灯", "instruction": "固定灯后核对铭牌和端子。", "parts": ["lamp", "supply"]}],
        "circuit": {
            "components": [
                {"part_id": "supply", "role": "supply", "terminals": {"pos": "+", "neg": "-"},
                 "voltage_v": 5, "current_a": 1, "basis": "测试铭牌"},
                {"part_id": "lamp", "role": "load", "terminals": {"pos": "+", "neg": "-"},
                 "voltage_v": 5, "current_a": 0.2, "source": "https://example.com/rating-a"}],
            "wires": [["supply.pos", "lamp.pos"], ["supply.neg", "lamp.neg"]], "reserve_pct": 20},
    }


class RecipeElectricalRevisions(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.spec = indicator_spec()

    def build(self, folder=None):
        folder = folder or self.folder
        result = project.run(folder, spec={"kind": "recipe", "recipe": self.spec})
        return result, folder / result["delivery"]

    def test_changed_circuit_matches_a_fresh_delivery_without_cad_work(self):
        _, original = self.build()
        old_files = project.files(original)
        self.spec["circuit"]["components"][1].update(current_a=0.35, source="https://example.com/rating-b")
        self.spec["materials"][1]["spec"] = "5 V / 0.35 A"
        with patch.object(project, "build", side_effect=AssertionError("unexpected CAD work")):
            updated, delivery = self.build()
            unchanged, _ = self.build()
        self.assertEqual(unchanged["status"], "delivery_reused")
        self.assertEqual(updated["metrics"]["cad_reuse_scope"], "mechanical")
        self.assertTrue(updated["metrics"]["cad_reused"])
        self.assertEqual(project.verify(self.folder)["status"], "verified")
        for rel in ("base.stl", "base.step", "assembly.step", "assembly.html"):
            self.assertEqual(old_files[rel], file_hash(delivery / rel), rel)
        needed = json.loads((delivery / "wiring.json").read_text("utf-8"))["summary"]["required_capacity_a"]
        self.assertAlmostEqual(0.42, needed)
        self.assertEqual(project.files(original), old_files)
        # Both paths must produce the same recipe documents, sources, checks and quotas.
        fresh, direct = self.build(self.folder / "fresh")
        self.assertFalse(fresh["metrics"]["cad_reused"])
        for rel in ("cad-result.json", "wiring.json", "recipe.json", "guide.md", "wiring.html"):
            self.assertEqual((delivery / rel).read_bytes(), (direct / rel).read_bytes(), rel)
        for rel in ("cad-result.json", "recipe.json", "guide.md", "index.html", "wiring.html"):
            self.assertNotIn("example.com/rating-a", (delivery / rel).read_text("utf-8"), rel)
        self.assertIn("0.35 A", (delivery / "procurement.json").read_text("utf-8"))

    def test_add_remove_and_invalid_circuit_preserve_original_artifacts(self):
        circuit = self.spec.pop("circuit")
        base, plain = self.build()
        base_files = project.files(plain)
        with patch.object(project, "build", side_effect=AssertionError("unexpected CAD work")):
            self.spec["circuit"] = circuit
            added, wired = self.build()
            before_failure = project.state(self.folder)
            wired_hashes = project.files(wired)
            self.spec["circuit"] = deepcopy(circuit)
            self.spec["circuit"]["components"][0]["current_a"] = 0.01
            with self.assertRaisesRegex(project.InvalidAssembly, "电气"):
                self.build()
            after_failure = project.state(self.folder)
            for key in ("revision", "delivery", "manifest_sha256", "completed"):
                self.assertEqual(after_failure[key], before_failure[key], key)
            self.assertEqual(project.files(wired), wired_hashes)
            self.assertEqual(project.verify(self.folder)["status"], "verified")
            self.spec.pop("circuit")
            removed, delivery = self.build()
        self.assertEqual(removed["revision"], base["revision"] + 2)
        self.assertEqual(added["metrics"]["cad_reuse_scope"], "mechanical")
        self.assertEqual(removed["metrics"]["cad_reuse_scope"], "mechanical")
        for rel in ("wiring.html", "wiring.json"):
            self.assertFalse((delivery / rel).exists())
            self.assertNotIn(rel, (delivery / "index.html").read_text("utf-8"))
        for rel in ("guide.md", "cad-result.json", "recipe.json", "base.stl", "assembly.html"):
            self.assertEqual(file_hash(delivery / rel), base_files[rel], rel)
        self.assertEqual(project.files(plain), base_files)
        self.assertEqual(project.verify(self.folder)["status"], "verified")

    def test_geometry_or_prior_file_damage_requires_rebuilding(self):
        _, original = self.build()
        (original / "base.stl").write_bytes(b"incomplete")
        self.spec["circuit"]["reserve_pct"] = 25
        result, repaired = self.build()
        self.assertFalse(result["metrics"]["cad_reused"])
        self.assertGreater((repaired / "base.stl").stat().st_size, 100)
        self.spec["circuit"]["reserve_pct"] = 30
        self.spec["parts"][0]["size"][0] += 1
        result, resized = self.build()
        self.assertFalse(result["metrics"]["cad_reused"])
        self.assertNotEqual(file_hash(repaired / "base.stl"), file_hash(resized / "base.stl"))
        self.assertEqual(project.verify(self.folder)["status"], "verified")


if __name__ == "__main__":
    unittest.main()
