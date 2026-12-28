"""M6 printing checks use a temporary real CAD model and never a project fixture."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from zhizao import m1_geometry, m6_print, m6_systems, printability
from zhizao.m6_types import file_hash


class Printing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import cadquery as cq
        except ImportError:
            raise unittest.SkipTest("需要本机 CAD 环境")
        cls.cq=cq

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage=Path(tmp.name)
        self.print={"part":"plate","material":"PETG","up":"+X","min_hole_mm":3.8,
                    "min_wall_mm":1.2,"ambient_c":35,"load_n":20,"area_mm2":10,"allow_mpa":4}
        self.report={"revision":1,"project":"unit","checks":[],
                     "measurements":{"parts":{}},
                     "design":{"parts":[{"id":"plate","name":"孔板"}],"systems":{"prints":[self.print]}}}
        self.export(self.cq.Workplane("XY").box(36,20,6).faces(">Z").workplane().hole(4).val())

    def export(self,shape):
        step=str(self.stage/"plate.step")
        shape.exportStep(step)
        shape.exportStl(str(self.stage/"plate.stl"),tolerance=.03,angularTolerance=.15,relative=False,parallel=False)
        actual=self.cq.importers.importStep(step).val()
        self.report["measurements"]["parts"]["plate"]=m1_geometry._features(actual,self.cq)

    def run_spec(self):
        data=m6_systems.apply(self.stage,self.report)
        status={c["id"].removeprefix("system/"):c["status"] for c in data["checks"]}
        return data["prints"]["plate"],status

    def test_physical_mesh_rotated_and_sliced(self):
        try:
            printability._executable(None)
        except FileNotFoundError:
            self.skipTest("PrusaSlicer 未安装")
        row,states=self.run_spec()
        self.assertEqual(states["slice/plate"],"pass")
        self.assertEqual(states["mesh/plate"],"pass")
        self.assertEqual(states["stress/plate"],"pass")
        self.assertEqual(states["heat/plate"],"pending")
        self.assertEqual(states["trial/plate"],"pending")
        self.assertEqual(row["nominal_stress_mpa"],2)
        self.assertEqual(row["dimensions_mm"],[20.0,6.0,36.0])
        self.assertEqual(row["wall_sample"]["minimum_mm"],6)
        self.assertEqual(row["hole_candidates_mm"],[4])
        self.assertGreater(row["object_layers"],0)
        self.assertGreater(row["estimates"]["filament_g"],0)
        self.assertTrue(row["estimates"]["duration"])
        self.assertEqual(row["source_sha256"],file_hash(self.stage/"plate.stl"))
        self.assertNotEqual(row["source_sha256"],row["stl_sha256"])
        self.assertEqual(row["stl_sha256"],file_hash(self.stage/row["print_stl"]))
        self.assertEqual(row["report_sha256"],file_hash(self.stage/row["report"]))
        receipt=json.loads((self.stage/row["report"]).read_bytes())
        self.assertEqual(receipt["settings"]["filament_type"],"PETG")
        self.assertEqual(receipt["dimensions_mm"],row["dimensions_mm"])
        self.assertEqual(receipt["stl_sha256"],row["stl_sha256"])
        self.assertEqual(list(self.stage.rglob("*.gcode")),[])

    def test_each_build_orientation_preserves_winding(self):
        for axis,dimensions in (("X",[20,6,36]),("Y",[6,36,20]),("Z",[36,20,6])):
            for sign in "+-":
                with self.subTest(up=sign+axis), patch.object(printability,"preflight_stl",side_effect=TimeoutError):
                    self.print["up"]=sign+axis
                    row,states=self.run_spec()
                    self.assertEqual(states["mesh/plate"],"pass")
                    self.assertEqual(row["dimensions_mm"],dimensions)
                    self.assertEqual(row["slice_status"],"pending")
                    self.assertEqual(states["slice/plate"],"pending")
                    self.assertNotIn("estimates",row)

    def test_hdt_is_not_service_rating(self):
        self.print["grade"]=m6_print.materials.PETG["grade"]
        with patch.object(printability,"preflight_stl",side_effect=FileNotFoundError):
            row,states=self.run_spec()
            self.assertEqual(states["heat/plate"],"pending")
            self.assertIsNone(row["material_reference"]["continuous_service_c"])
            self.print["material"]="ABS"
            with self.assertRaisesRegex(ValueError,"牌号"):
                self.run_spec()

    def test_overheat_stress_and_geometry_conditions_fail(self):
        self.print.update(allow_mpa=1,max_service_c=30,min_hole_mm=4.2,min_wall_mm=7)
        with patch.object(printability,"preflight_stl",side_effect=FileNotFoundError):
            row,states=self.run_spec()
        for key in ("heat","stress","holes","wall"):
            self.assertEqual(states[key+"/plate"],"fail")
        self.assertEqual(row["slice_status"],"pending")
        self.assertEqual(self.report["systems"]["status"],"fail")

    def test_wrong_mesh_never_reaches_slicer(self):
        self.cq.Workplane("XY").box(2,2,2).val().exportStl(str(self.stage/"plate.stl"))
        with patch.object(printability,"preflight_stl") as slicer:
            row,states=self.run_spec()
            self.assertEqual(states["mesh/plate"],"fail")
            self.assertEqual(row["slice_status"],"skipped")
            slicer.assert_not_called()

    def test_bad_receipt_rejected(self):
        def different_material(stl,out,material):
            return {"settings":{"filament_type":"ABS"},"stl_sha256":file_hash(stl),"source_stl":stl.name}
        with patch.object(printability,"preflight_stl",side_effect=different_material):
            with self.assertRaisesRegex(ValueError,"材料"):
                self.run_spec()
        self.assertNotIn("systems",self.report)

    def test_over_bed_size_not_sent_to_slicer(self):
        self.export(self.cq.Workplane("XY").box(202,20,6).val())
        with patch.object(printability,"preflight_stl") as slicer:
            row,states=self.run_spec()
            self.assertEqual(states["bed/plate"],"fail")
            self.assertEqual(row["slice_status"],"skipped")
            slicer.assert_not_called()

    def test_no_mesh_or_wrong_id_rejected(self):
        for field,value in (("part","other"),("up","BAD"),("material","wood"),("load_n",-1)):
            previous=self.print[field]
            self.print[field]=value
            with self.assertRaises(ValueError):
                self.run_spec()
            self.print[field]=previous
        self.report["design"]["parts"][0]["code"]="asset:sample"
        with self.assertRaisesRegex(ValueError,"外部组件"):
            self.run_spec()
        self.report["design"]["parts"][0].pop("code")
        (self.stage/"plate.stl").write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError,"STL"):
            self.run_spec()
