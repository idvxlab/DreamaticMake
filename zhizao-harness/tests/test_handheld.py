import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cadquery as cq
from zhizao.handheld import _grip, build_handheld, normalize_handheld


class HandheldTests(unittest.TestCase):
    def test_export_wiring_guard_stack_and_service(self):
        with TemporaryDirectory() as temp:
            out = Path(temp)
            result = build_handheld({"grip_length": 100,"grip_width": 31},out)
            self.assertTrue(all(c["status"] != "fail" for c in result["checks"]))
            self.assertEqual(len(result["steps"]),7)
            self.assertTrue(all((out/name).is_file() for name in ("grip.stl","grip.step","assembly.step","wiring.md")))
            self.assertIn("1620",(out/"wiring.md").read_text(encoding="utf-8"))
            mesh = cq.importers.importStep(str(out/"grip.step")).val()
            self.assertEqual(len(mesh.Solids()),1)
            bb = mesh.BoundingBox()
            self.assertAlmostEqual(bb.ylen,155,places=4)
            self.assertAlmostEqual(bb.zmin,0,places=4)
            self.assertEqual({p["id"] for p in result["assembly_parts"] if p["printable"]},{"grip"})
            self.assertTrue({"front_guard","rear_guard","wire","fan_core"} <= result["steps"][-1]["withdraw"].keys())
            self.assertTrue({"front_guard","rear_guard","wire","switch"} <= {p["id"] for p in result["assembly_parts"]})
            self.assertIn("实物指护", " ".join(c["name"] for c in result["checks"] if c["status"] == "pending"))
            self.assertEqual(json.loads((out/"cad-result.json").read_text(encoding="utf-8"))["artifacts"]["wiring"],"wiring.md")

    def test_grip_extremes_and_validation(self):
        for length,width in [(85,27),(135,40)]:
            shape = _grip(length,width)
            self.assertEqual(len(shape.Solids()),1)
            self.assertTrue(shape.isValid())
            self.assertFalse(shape.isInside((width/2-8,-44,8)))
            self.assertFalse(shape.isInside((width/2-1,-48,11)))
            self.assertTrue(shape.isInside((0,-55,6)))
        for bad in [{"grip_width":26},{"grip_length":True},{"voltage":12}]:
            with self.assertRaises(ValueError):
                normalize_handheld(bad)


if __name__ == "__main__":
    unittest.main()
