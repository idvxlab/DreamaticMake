"""Shaft-fit regressions for split circular rims and stepped ends on STEP faces."""
from pathlib import Path
import tempfile
import unittest

from zhizao import m1_geometry as geometry, m2_mates as mates


def _part(key, code):
    return {"id": key, "name": key, "code": code, "offset": [0, 0, 0],
            "rotation": [90, 0, 0], "color": "#456789"}


FIT = dict(a="pin", b="plate", kind="shaft_fit", axis="y", count=1,
           diameter_a=6, diameter_b=6.8, value=0)


class CylindricalBands(unittest.TestCase):
    def test_step_tangent_pin_and_plate_with_partial_lip(self):
        # The base touches the rim at a tangent, splitting it into two arcs.
        pin = _part("pin", """base = cq.Workplane('XY').box(8,9,2).translate((0,-1.5,-3))
rod = cq.Workplane('XY',origin=(0,0,-2)).circle(3).extrude(5)
result = base.union(rod)""")
        # The plate has a 3 mm complete wall and another 2 mm of partial lip.
        plate = _part("plate", """base = cq.Workplane('XY').box(20,20,3).translate((0,0,3.5))
lip = cq.Workplane('XY').box(4,5,2).translate((0,5.7,1))
bore = cq.Workplane('XY',origin=(0,0,-1)).circle(3.4).extrude(7)
result = base.union(lip).cut(bore)""")
        design = {"parts": [pin, plate], "mates": [FIT]}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)/"model"
            geometry.build(folder, design)
            measured = geometry.inspect_step(folder/"assembly.step")
        parts = measured["parts"]
        self.assertEqual(len(parts["pin"]["cylinders"]), 1)
        self.assertAlmostEqual(parts["pin"]["cylinders"][0]["length"], 5)
        self.assertEqual(parts["plate"]["cylinders"], [])
        band, = parts["plate"]["cylindrical_bands"]
        self.assertAlmostEqual(band["length"], 3)
        self.assertAlmostEqual(band["center"][1], -3.5)
        check, = mates.verify(design, measured)
        self.assertEqual(check["status"], "pass", check)
        self.assertIn("重合 1 mm", check["detail"])
        # A shortened shaft would touch only the raised lip. Off-centre,
        # duplicate and reversed-size cases must also fail.
        wall = parts["pin"]["cylinders"][0]
        for change in (dict(center=[0, 1, 0]), dict(center=[0.01, -0.5, 0])):
            match = mates._align({"cylinders":[dict(wall, **change)]}, parts["plate"], FIT)
            self.assertFalse(match[0], match)
        pair = {"cylindrical_bands": [band, band]}
        self.assertFalse(mates._align(parts["pin"], pair, FIT)[0])
        narrow = {"cylindrical_bands": [dict(band, diameter=5.8)]}
        self.assertFalse(mates._align(parts["pin"], narrow, dict(FIT, diameter_b=5.8))[0])
        holes = dict(FIT, kind="hole_pattern", diameter_a=6.8)
        self.assertFalse(mates._align(parts["plate"], parts["plate"], holes)[0])

    def test_open_and_cross_drilled_bores_supply_no_band(self):
        import cadquery as cq
        block = cq.Workplane("XY").box(16,16,8)
        blank = block.cut(cq.Workplane("XY").cylinder(12,3))
        slot = cq.Workplane("XY").box(2,10,12).translate((0,5,0))
        cross = cq.Workplane("XZ").cylinder(24,1)
        for tool in (slot,cross):
            shape = blank.cut(tool).val()
            self.assertTrue(shape.isValid())
            measured = geometry._features(shape,cq)
            self.assertEqual(measured.get("cylindrical_bands",[]),[])
            self.assertEqual(measured["cylinders"],[])


if __name__ == "__main__":
    unittest.main()
