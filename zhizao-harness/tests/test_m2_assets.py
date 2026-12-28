"""Asset intake, whole-body STEP placement and independent candidate replay."""
from hashlib import sha256
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import m1_geometry as geometry
from zhizao import m2_assets as assets


META = dict(name="测试组件", version="r1", source="测试夹具", evidence="合成尺寸，仅数字验证",
            applicability="单元测试", simplifications="省略螺纹及表面处理")
CODE = """body = cq.Workplane('XY').box(22,14,4)
result = body.faces('>Z').workplane().pushPoints([(-7,3),(4,3),(-7,-3),(4,-3)]).hole(2)"""


class AssetTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "library"

    def test_short_embedded_path_still_checks_full_id_step_and_program(self):
        asset=assets.create_asset(self.root,CODE,**META)
        ident=asset["id"]
        original,files=assets._packet(self.root,ident)
        root=self.base/"embedded"
        self.assertEqual(assets._put(root,original,files,compact=True),asset)
        self.assertEqual(assets._packet(root,ident,compact=True),(asset,files))
        same_prefix=ident[:-1]+("a" if ident[-1]!="a" else "b")
        with self.assertRaises(ValueError):
            assets._packet(root,same_prefix,compact=True)
        for name in ("model.step","source.cq","asset.json"):
            path=root/ident[:24]/name
            path.write_bytes(files[name]+b"\n" if name!="asset.json" else b"{}")
            with self.assertRaises(ValueError):
                assets._packet(root,ident,compact=True)
            path.write_bytes(files[name])

    def test_multibody_step_preserves_position_holes_and_all_bodies_on_replay(self):
        import cadquery as cq
        src = self.base / "供应商 夹具.STP"
        board = cq.Workplane().box(22, 14, 4).faces(">Z").workplane().pushPoints(
            [(-7, 3), (4, 3), (-7, -3), (4, -3)]).hole(2).val()
        # A second detached body with an off-center location. A reader using
        # the first solid only would get the envelope AND clearance wrong.
        cap = cq.Workplane().box(2, 4, 2).translate((8, 0, 5)).val()
        cq.Compound.makeCompound([board, cap]).exportStep(str(src))
        asset = assets.import_step(self.root, src, **META)
        self.assertEqual(asset["source_sha256"], sha256(src.read_bytes()).hexdigest())
        self.assertEqual(asset["measurement"]["solids"], 2)
        self.assertEqual(asset["measurement"]["size"], [22, 14, 8])
        self.assertEqual(asset["code"], "asset:" + asset["id"])
        self.assertEqual(assets.search_assets(self.root, "组件 R1"), [assets.summary(asset)])
        self.assertEqual(assets.search_assets(self.root, "r2"), [])
        part = dict(id="board", code=asset["code"], offset=[10, 20, 30], rotation=[0, 0, 90])
        mate = dict(id="stop", code="result = cq.Workplane().box(2,2,2)", offset=[10, 28, 37.25])
        design = {"parts": [part, mate]}
        first, second, third = [self.base / name for name in ("first", "second", "third")]
        assets.stage_assets(self.root, design, first)
        report = geometry.build(first, design)
        placed = report["parts"]["board"]
        self.assertEqual(placed["solids"], 2)
        self.assertEqual(placed["body_centroids_verified"], 2)
        self.assertEqual([round(x, 5) for x in placed["size"]], [14, 22, 8])
        self.assertEqual({tuple(round(x, 5) for x in c["center"]) for c in placed["cylinders"]},
                         {(x, y, 30) for x in (7, 13) for y in (13, 24)})
        self.assertTrue(all(c["internal"] and c["axis"] == "z" for c in placed["cylinders"]))
        self.assertTrue(any(p["axis"] == "z" and p["normal"][2] > .999 and
                            abs(p["center"][2] - 36) < 1e-7 for p in placed["planes"]))
        self.assertAlmostEqual(report["pairs"][0]["clearance"], .25)
        self.assertEqual((first / "board.step").read_bytes(), src.read_bytes())
        self.assertEqual(geometry.inspect_step(first / "assembly.step")["parts"]["board"]["solids"], 2)
        self.root.rename(self.base / "detached")
        src.unlink()
        assets.stage_assets(None, design, second, previous=first)
        replay = geometry.build(second, design)
        self.assertAlmostEqual(replay["pairs"][0]["clearance"], .25)
        mate["offset"][2] -= 1
        assets.stage_assets(None, design, third, previous=second)
        conflict = geometry.build(third, design, second)
        self.assertTrue(conflict["parts"]["board"]["reused"])
        self.assertAlmostEqual(conflict["pairs"][0]["overlap"], 3)
        self.assertEqual(conflict["pairs"][0]["clearance"], 0)

    def test_program_asset_and_oblique_world_axes(self):
        record = assets.create_asset(self.root, CODE, **META)
        with patch.object(geometry, "_run_worker", side_effect=AssertionError("CAD invoked twice")):
            self.assertEqual(assets.create_asset(self.root, CODE, **META), record)
        model = self.root / record["id"]
        self.assertEqual((model / "source.cq").read_text(encoding="utf-8"), CODE)
        self.assertEqual(record["source_sha256"], sha256(CODE.encode()).hexdigest())
        self.assertEqual(len(record["measurement"]["cylinders"]), 4)
        design = {"parts": [dict(id="plate", code=record["code"], rotation=[30, 0, 90],
                                 offset=[10, 20, 30])]}
        candidate = self.base / "placed"
        assets.stage_assets(self.root, design, candidate)
        actual = geometry.build(candidate, design)["parts"]["plate"]
        for c in actual["cylinders"]:
            self.assertEqual(c["axis"], "oblique")
            self.assertLess(math.dist(c["direction"], [.5, 0, math.sqrt(3) / 2]), 1e-7)
        self.assertTrue(any(math.dist(c["center"], [10-3*math.sqrt(3)/2, 13, 31.5]) < 1e-6
                            for c in actual["cylinders"]))
        # An already-issued asset cannot be altered by mutating its CQ text,
        # original STEP bytes or recorded applicability.
        for name, replacement in [("source.cq", CODE.replace("22", "25").encode()),
                                  ("model.step", (model / "model.step").read_bytes().replace(
                                      b"Open CASCADE", b"Open CASCAMX")),
                                  ("asset.json", json.dumps(record | {"version": "r2"}).encode())]:
            target = model / name
            original = target.read_bytes()
            target.write_bytes(replacement)
            with self.assertRaisesRegex(ValueError, "摘要"):
                assets.get_asset(self.root, record["id"])
            with self.assertWarns(RuntimeWarning):
                self.assertEqual(assets.search_assets(self.root), [])
            target.write_bytes(original)
        # A bad replay snapshot is a hard error, not a fallback to good library bytes.
        (candidate / "assets" / record["id"] / "model.step").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            assets.stage_assets(self.root, design, self.base / "again", previous=candidate)

    def test_full_split_walls_only_and_units(self):
        import cadquery as cq
        half = cq.Solid.makeCylinder(3, 5, angleDegrees=180)
        self.assertEqual(geometry._cylinders(half, cq), [])
        pin = half.fuse(half.rotate((0, 0, 0), (0, 0, 1), 180))
        part = cq.Workplane().box(25.4, 12, 3).val().cut(pin.translate((0, 0, -2)))
        self.assertEqual(len([f for f in part.Faces() if f.geomType() == "CYLINDER"]), 2)
        path = self.base / "inch.step"
        part.exportStep(str(path), outputUnit="INCH")
        measured = assets.import_step(self.root, path, **META)["measurement"]
        self.assertAlmostEqual(measured["size"][0], 25.4, places=6)
        self.assertEqual(len(measured["cylinders"]), 1)
        self.assertAlmostEqual(measured["cylinders"][0]["diameter"], 6, places=6)
        self.assertTrue(measured["cylinders"][0]["internal"])

    def test_wrong_internal_position_is_detected_even_with_same_overall_size_and_volume(self):
        import cadquery as cq
        left = cq.Workplane().box(1, 2, 3).translate((-8, 0, 0)).val()
        right = left.translate((16, 0, 0))
        middle = cq.Workplane().box(1, 1, 1).val()
        correct = cq.Compound.makeCompound([left, right, middle])
        wrong = cq.Compound.makeCompound([right, middle.translate((1, 0, 0)), left])
        self.assertEqual(geometry._measure(correct)["size"], geometry._measure(wrong)["size"])
        self.assertAlmostEqual(correct.Volume(), wrong.Volume())
        with self.assertRaisesRegex(ValueError, "质心"):
            geometry._check_bodies("fixture", geometry._bodies(correct), wrong)

    def test_reject_paths_files_and_programs_before_cad(self):
        with patch.object(geometry, "_run_worker", side_effect=AssertionError("CAD invoked")):
            for code in ("asset:../file", "asset:/secret", "asset:" + "A" * 64):
                with self.assertRaises(ValueError):
                    assets.stage_assets(self.root, {"parts": [{"code": code}]}, self.base / "candidate")
            for name, data in [("payload.py", b""),
                               ("bad.STEP", b"ISO-10303-21;\nDATA;"),
                               ("external.stp", b"ISO-10303-21;\nREFERENCE;\nEND-ISO-10303-21;")]:
                path = self.base / name
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    assets.import_step(self.root, path, **META)
            with self.assertRaises(ValueError):
                assets.create_asset(self.root, "result = open('file')", **META)
            with self.assertRaises(ValueError):
                assets.create_asset(self.root, CODE, **(META | {"evidence": ""}))
            for angles in ([1, 2], [False, 2, 3], [0, 0, float("inf")]):
                with self.assertRaises(ValueError):
                    geometry.build(self.base / "broken", {"parts": [dict(id="a", rotation=angles, code=CODE)]})
        self.assertFalse(self.root.exists())

    @unittest.skipUnless(os.environ.get("ZHIZAO_TEST_STEP"), "optional supplied multi-body vendor STEP")
    def test_vendor_step(self):
        """Run with ZHIZAO_TEST_STEP set to a local supplier's multi-body model."""
        path = Path(os.environ["ZHIZAO_TEST_STEP"])
        asset = assets.import_step(self.root, path, **(META | {"source": path.name, "evidence": "原始 STEP"}))
        measured = asset["measurement"]
        self.assertGreater(measured["solids"], 1)
        x, y, _ = (sum(pair)/2 for pair in zip(measured["min"], measured["max"]))
        design = {"parts": [dict(id="unit", rotation=[0, 0, 90], code=asset["code"],
                                offset=[y, -x, -measured["min"][2]]),
                            dict(id="plate", offset=[0, 0, -2.25],
                                 code=f"result = cq.Workplane().box({measured['size'][1]+5},{measured['size'][0]+5},4)")]}
        stage = self.base / "vendor"
        assets.stage_assets(self.root, design, stage)
        report = geometry.build(stage, design)
        self.assertEqual(report["parts"]["unit"]["solids"], measured["solids"])
        self.assertEqual(report["parts"]["unit"]["body_centroids_verified"], measured["solids"])
        self.assertAlmostEqual(report["parts"]["unit"]["size"][0], measured["size"][1], places=4)
        self.assertAlmostEqual(report["pairs"][0]["clearance"], .25, places=4)
        self.assertEqual(report["pairs"][0]["overlap"], 0)
