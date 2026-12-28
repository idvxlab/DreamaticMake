from pathlib import Path
import tempfile
import unittest

import cadquery as cq
from zhizao.cad import build
from zhizao.design import normalize


class CADRegressionTests(unittest.TestCase):
    def test_stepper_slide_render_and_shopping_match_mechanical_revision(self):
        from urllib.parse import urlsplit
        from zhizao.sourcing import source_bom
        from zhizao.report import purchasing_table
        result = build("stepper_slide", {"travel":32}, self.out)
        self.assert_artifacts(result)
        self.assertFalse(any(c["status"] == "fail" for c in result["checks"]))
        self.assertEqual(set(result["artifacts"]["parts"]), {"base","crank","slider","tray"})
        sketch = (self.out/result["artifacts"]["firmware"]).read_text(encoding="utf-8")
        self.assertIn("{8, 9, 10, 11}", sketch)
        self.assertNotIn("__STEP_LIMIT__", sketch)
        sourced = source_bom(result["bom"], self.out)
        purchases = sourced["shopping_lines"]
        self.assertEqual(len(purchases), 9)
        self.assertTrue(all(urlsplit(x["url"]).hostname in {"item.jd.com","ic-item.jd.com"} for x in purchases))
        self.assertEqual(len({x["jd_sku"] for x in purchases}), 9)
        table = purchasing_table(result, sourced)
        self.assertEqual(table.count("data:image/png;base64,"), 9)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name)

    def assert_artifacts(self, result):
        ids = {r["id"] for r in result["bom"]}
        for step in result["steps"]:
            self.assertTrue(set(step["parts"]) <= ids)
        self.assertTrue(all(item["bom_id"] in ids for item in result["assembly_parts"]))
        a = result["artifacts"]
        assembly = cq.importers.importStep(str(self.out/a["assembly"]))
        self.assertGreaterEqual(assembly.solids().size(),len(result["assembly_parts"]))
        self.assertIn("requestAnimationFrame", (self.out/a["viewer"]).read_text(encoding="utf-8"))
        for paths in a["parts"].values():
            self.assertGreater((self.out/paths["stl"]).stat().st_size,84)
            solid = cq.importers.importStep(str(self.out/paths["step"])).val()
            self.assertTrue(solid.isValid())
            self.assertGreater(solid.Volume(),0)
            self.assertAlmostEqual(solid.BoundingBox().zmin,0,places=4)

    def test_plate_has_real_holes_and_updates(self):
        p = dict(width=81, height=55, pitch_x=63, pitch_y=34, hole_d=4.2)
        r = build("plate",p,self.out)
        self.assert_artifacts(r)
        plate = cq.importers.importStep(str(self.out/"plate.step")).val()
        # Per-part CAD is translated onto the print bed, origin at its minimum corner.
        self.assertFalse(plate.isInside(((81-63)/2,(55-34)/2,2)))
        self.assertTrue(plate.isInside((81/2,55/2,2)))
        for params in ({"width":40},{"pitch_x":True},{"pitch_x":float("nan")},{"radius":3}):
            with self.assertRaises(ValueError):
                normalize("plate",params)

    def test_fan_replacement_does_not_reuse_verified_sku(self):
        default = build("fan_duct",{},self.out)
        self.assert_artifacts(default)
        modified = build("fan_duct",{"fan_pitch":30,"offset":-6},self.out)
        self.assert_artifacts(modified)
        fan = next(b for b in modified["bom"] if b["id"]=="fan")
        self.assertFalse(fan["source"])
        self.assertTrue(any(c["status"]=="pending" and "替代" in c["name"] for c in modified["checks"]))

    def test_full_stroke_and_dead_travel(self):
        r = build("linear_axis",{"travel":46,"clearance":0.15},self.out)
        self.assert_artifacts(r)
        self.assertTrue(all(c["status"] in {"pass","pending"} for c in r["checks"]))
        self.assertEqual(next(c["value"] for c in r["checks"] if c["name"]=="可用行程与端部余量"),2)
        checks = {c["name"]:c for c in r["checks"]}
        for name in ("轴销紧固工具入口", "底座锁紧工具入口"):
            self.assertLess(checks[name]["value"], 1e-4)
        bom = {row["id"]:row for row in r["bom"]}
        self.assertEqual(bom["mount_bolts"]["qty"],2)
        self.assertIn("M4×40",bom["rear_pin"]["name"])
        board = cq.importers.importStep(str(self.out/"base.step")).val()
        # Export is translated by +37 mm in Y. The mounting plate is 4 mm thick.
        for x in (12,172):
            self.assertFalse(board.isInside((x,8,2)))
            self.assertTrue(board.isInside((x+4,8,2)))
        # A flat-sided M2 nut at depth 1 mm, not a free-spinning round nut pocket.
        x,y=23.54,66.54
        self.assertFalse(board.isInside((x+2.34,y,1)))
        self.assertTrue(board.isInside((x,y+2.34,1)))
        guide = (self.out / "guide.md").read_text(encoding="utf-8")
        self.assertIn("150 mm 的终点 B",guide)
        self.assertIn("Play Sequence",guide)
        self.assertIn("至少该段运动时间的四倍",guide)
        with self.assertRaises(ValueError):
            normalize("linear_axis",{"travel":51})


if __name__ == "__main__":
    unittest.main()
