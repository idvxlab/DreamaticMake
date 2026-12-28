"""M1 geometry contract: runner isolation, source files, STEP readback and reuse."""

from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from zhizao import m1_geometry as geometry


def part(key, code, offset=(0, 0, 0)):
    return {"id": key, "name": "测试零件", "code": code, "offset": list(offset), "color": "#a08e6a"}


class GeometryTest(unittest.TestCase):
    def test_readback_traces_original_receiver_not_unrelated_cutters(self):
        code="""length = 10
body = cq.Workplane('XY').box(length,8,4)
body = body.edges('>Z').fillet(1)
cutter = cq.Workplane('XY').circle(1).extrude(10)
final = body.cut(cutter)
result = final"""
        stages=geometry._receiver_steps(geometry._program(code))
        self.assertEqual(sorted((k.lineno,v) for k,v in stages.items()),[(2,'box'),(3,'fillet'),(5,'cut')])
        self.assertFalse(geometry._same_volume(14750.8141,14749.9778))
        self.assertFalse(geometry._same_volume(10,10.001))
        self.assertTrue(geometry._same_volume(10,10.00005))
        self.assertIn("容许差",geometry._step_volume_error(dict(id="case",asset=True),30,35,None))

    def test_roundtrip_failure_preserves_gate_and_quantifies_curve_step(self):
        # A non-tangent blend on this profile is valid in the modeling
        # kernel but round-trips poorly with the bundled STEP translator.
        code="""t = 3
plate = cq.Workplane('XZ').moveTo(0,-5.4).threePointArc((-11,-6.4),(-14,0)).threePointArc((-11,6.4),(-6,8)).lineTo(6,8).threePointArc((11,6.4),(14,0)).threePointArc((11,-6.4),(0,-5.4)).close().extrude(t)
result = plate.edges('<Y').fillet(1.1)"""
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            try:
                report=geometry.build(folder,dict(parts=[part("blend",code)]))
            except ValueError as exc:
                self.assertRegex(str(exc),r"blend STEP 反读后的体积与设计不符.*源模型.*总装读回.*容许差.*第 2 行 extrude.*第 3 行 fillet")
                self.assertFalse(list(folder.iterdir()))
            else:
                # A different kernel can repair the translation on export.
                self.assertTrue(geometry._same_volume(1147.36359,report["parts"]["blend"]["volume"]))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def test_readback_separates_clearance_from_overlap_and_reuses_only_local_geometry(self):
        body = part("case_outer", """w = 30
wall = 2
outer = cq.Workplane('XY').box(w,w,64).edges('|Z').fillet(9)
inside = cq.Workplane('XY').box(w-2*wall,w-2*wall,66).edges('|Z').fillet(9-wall)
result = outer.cut(inside)""", (15, 15, 32))
        module = part("inner_block", "result = cq.Workplane('XY').box(24,10,30)", (15, 15, 32))
        design = {"title": "对照试验</script><p>", "parts": [body, module]}
        a, b, c = [self.base / x for x in ("1", "2", "3")]
        original = geometry.build(a, design)
        self.assertEqual(original["size"], [30, 30, 64])
        self.assertEqual(original["parts"]["case_outer"]["cylinders"], [])  # fillets
        self.assertEqual(original["parts"]["inner_block"]["min"], [3, 10, 17])
        self.assertEqual(original["pairs"][0]["overlap"], 0)
        self.assertAlmostEqual(original["pairs"][0]["clearance"], 1, places=6)
        self.assertIn(body["code"], (a / "models/case_outer.py").read_text(encoding="utf-8"))
        html = (a / "preview.html").read_text(encoding="utf-8")
        self.assertIn('"vertices":[[', html)
        self.assertIn("inner_block", html)
        self.assertNotIn(design["title"], html)
        self.assertNotIn("<script src=", html)

        body["code"] = "result = cq.Workplane('XY').cylinder(64,15).cut(cq.Workplane('XY').cylinder(66,13))"
        modified = geometry.build(b, design, a)
        self.assertFalse(modified["parts"]["case_outer"]["reused"])
        self.assertTrue(modified["parts"]["inner_block"]["reused"])
        self.assertEqual((a / "inner_block.stl").read_bytes(), (b / "inner_block.stl").read_bytes())
        self.assertAlmostEqual(modified["pairs"][0]["clearance"], 0, places=6)
        self.assertAlmostEqual(modified["pairs"][0]["overlap"], 0, places=6)

        module["offset"][0] += 1
        moved = geometry.build(c, design, b)
        self.assertTrue(all(p["reused"] for p in moved["parts"].values()))
        self.assertGreater(moved["pairs"][0]["overlap"], 1)
        self.assertEqual(moved["parts"]["inner_block"]["min"][0], 4)
        measured = geometry.inspect_step(a / "assembly.step")
        self.assertAlmostEqual(measured["pairs"][0]["clearance"], 1, places=6)

    def test_capacity_matches_execution_and_separates_node_limit(self):
        tool="x=cq.Workplane('XY')\n"
        report=geometry.capacity([part("plate",tool*95),part("ref","asset:123"),part("bad","(")])
        self.assertEqual(report["remaining_parts"],geometry.MAX_PARTS-3)
        self.assertEqual(list(report["near_limit"]),["plate"])
        self.assertEqual(report["near_limit"]["plate"]["calls"],95)
        with self.assertRaisesRegex(ValueError,"97/96"):
            geometry._program(tool*97)
        with self.assertRaisesRegex(ValueError,"0/96，语法节点 [0-9]{4}/1600"):
            geometry._program("x=1\n"*450)

    def test_program_preserves_local_origin_and_holes(self):
        bracket = part("body", """plate = cq.Workplane("XY").box(42,16,4,centered=(False,False,False))
result = plate.faces(">Z").workplane(centerOption="CenterOfBoundBox").pushPoints([(-12,0),(12,0)]).hole(3)""",
                       (9, -3, 5))
        target = self.base / "new"
        report = geometry.build(target, {"parts": [bracket]})
        measured = report["parts"]["body"]
        self.assertEqual(measured["min"], [9, -3, 5])
        self.assertEqual(measured["max"], [51, 13, 9])
        self.assertAlmostEqual(measured["volume"], 42*16*4 - 2*3.14159265*2.25*4, places=5)
        self.assertEqual(len(measured["cylinders"]), 2)
        self.assertEqual([c["center"] for c in measured["cylinders"]], [[18, 5, 7], [42, 5, 7]])
        self.assertTrue(all(c["internal"] and c["axis"] == "z" for c in measured["cylinders"]))
        self.assertEqual(report["pairs"], [])

    def test_stepped_sleeve_and_missed_cutter(self):
        sleeve = part("sleeve", """flange = cq.Workplane("XY").circle(12).extrude(4)
shaft = cq.Workplane("XY").circle(9).extrude(12)
tool = cq.Workplane("XY").circle(5).extrude(16)
result = flange.union(shaft).cut(tool).rotate((0,0,0),(0,1,0),-90)""", (50, 45, 40))
        blank = part("blank", """base = cq.Workplane("XY").box(12,12,5)
result = base.faces(">Z").workplane().center(50,50).hole(3)""")
        folder = self.base / "sleeve"
        geometry.build(folder, {"parts": [sleeve, blank]})
        measured = geometry.inspect_step(folder / "assembly.step")["parts"]
        self.assertEqual(measured["blank"]["cylinders"], [])
        features = measured["sleeve"]["cylinders"]
        self.assertEqual(len(features), 3)
        for c, (diameter, length, internal, x) in zip(sorted(features, key=lambda f: f["diameter"]),
                                                    [(10, 12, True, 44), (18, 8, False, 42), (24, 4, False, 48)]):
            self.assertEqual(c["axis"], "x")
            self.assertEqual(c["internal"], internal)
            self.assertAlmostEqual(c["diameter"], diameter)
            self.assertAlmostEqual(c["length"], length)
            for value, expected in zip(c["center"], (x, 45, 40)):
                self.assertAlmostEqual(value, expected)

    def test_no_python_import_exec_io_or_unbounded_operations(self):
        for code in ["import os\nresult = 1", "result = cq.__class__", "result = open('file')",
                     "result = __import__('os')", "result = [x for x in (1,2)]", "result = cq.Workplane().export('x')",
                     "result = (3 ** 100)", "result = 1e500", "result = 1\nwhile True: pass",
                     "result = cq.Workplane().box(1,2,3).__reduce__()", "result = f'{3}'",
                     "result = lambda: None", "result = " + "1"*15000, "result = cq.Workplane().box(**args)"]:
            with self.subTest(code=code[:70]):
                with self.assertRaises(ValueError):
                    geometry.validate_program(code)

    def test_paths_counts_and_values_fail_before_cad(self):
        code = "result = cq.Workplane('XY').box(2,2,2)"
        for ps in [[part(key, code)] for key in ("../side", r"bad\name", "assembly", "AUX", "CON", "com2", "")] + [
            [part("a", code), part("A", code)], [], [part("g", code, (0, 0, float("nan")))],
            [part("g", code, (0, 0, 0, 0))], [part("p"+str(i), code) for i in range(17)]
        ]:
            with self.subTest(parts=ps):
                with patch.object(subprocess, "run", side_effect=AssertionError("CAD invoked")):
                    with self.assertRaises(ValueError):
                        geometry.build(self.base / "bad", {"parts": ps})
        self.assertFalse((self.base / "bad").exists())

    def test_timeout_leaves_no_candidate(self):
        d = {"parts": [part("x", "result = cq.Workplane('XY').box(1,1,1)")]}
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired(["python"], 90)):
            with self.assertRaisesRegex(ValueError, "超过"):
                geometry.build(self.base / "timeout", d)
        self.assertFalse((self.base / "timeout").exists())

    def test_invalid_result_never_exports(self):
        code = """one = cq.Workplane('XY').box(1,1,1)
result = one.union(one.translate((5,0,0)))"""
        with self.assertRaisesRegex(ValueError, "实体"):
            geometry.build(self.base / "invalid", {"parts": [part("p", code)]})
        self.assertFalse((self.base / "invalid").exists())
