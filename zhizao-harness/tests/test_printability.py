from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zhizao import printability as p


class PrintabilityTests(unittest.TestCase):
    def test_two_mass_totals_and_extrusion_roles_are_required(self):
        from copy import deepcopy
        commands = """G21
G90
M83
;LAYER_CHANGE
;Z:0.2
;TYPE:Perimeter
G1 E-2
G1 X2 Y2
G1 E2
G1 X3 E70
;TYPE:Support material interface
G1 Y3 E20
;TYPE:Bridge infill
G1 X5 E10
G1 E-2
; filament used [mm] = 100.00
; filament used [g] = 0.30
"""
        settings=p._profile("PLA")
        with TemporaryDirectory() as directory:
            path=Path(directory)/"internal.txt"
            path.write_text(commands,encoding="utf-8")
            stats=p._statistics(path,settings)
            parts=p.extrusion_mass(stats,settings)
            self.assertEqual(stats["support_layers"],1)
            self.assertAlmostEqual(parts["object_g"],4*parts["support_g"])
            self.assertEqual(stats["estimates"]["filament_g"],.30)
            for old,new in [("G21","G20"),("G90","G91"),("M83","M82"),("G1 E2","G1 E4"),
                            ("Perimeter","Skirt/Brim"),("G1 X3","G2 X3"),("G1 X5","G1 X5 Z.25"),
                            ("100.00","100.02"),("0.30","0.31"),("[mm]","[in]")]:
                with self.subTest(mutation=(old,new)):
                    path.write_text(commands.replace(old,new),encoding="utf-8")
                    self.assertIsNone(p.extrusion_mass(p._statistics(path,settings),settings))
            for field,value in [("object_g",True),("support_g",0),("reported_mm",99),("by_role_mm",{})]:
                broken=deepcopy(stats)
                broken["extrusion_mass"][field]=value
                self.assertIsNone(p.extrusion_mass(broken,settings))

    def test_counts_extruded_paths_and_tracks_support_separately(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/"internal.txt"
            path.write_text("""M83
;LAYER_CHANGE
;Z:0.2
;TYPE:External perimeter
G1 X0 Y0
G1 X0 Y10 E0.2
G1 X0.4 Y10
;TYPE:Gap fill
G1 X0.4 Y0 E0.1
;TYPE:Support material interface
G1 X6 Y8
G1 X7 Y8 E-0.2
;LAYER_CHANGE
;Z:0.4
G1 X8 Y9 E0.1
""",encoding="utf-8")
            r=p._statistics(path)
            self.assertEqual(r["layer_count"],2)
            self.assertEqual(r["support_layers"],1)
            band,=r["mid_layer_probe"]["bands"]
            self.assertEqual((band["paths"],band["outer"],band["gap_fill"]),(1,1,1))

    def test_actual_toolpath_for_part_requiring_support(self):
        try:
            executable=p._executable(None)
        except FileNotFoundError:
            self.skipTest("可选 PrusaSlicer 工具未安装")
        import cadquery as cq
        with TemporaryDirectory() as directory:
            root=Path(directory)
            stem=cq.Workplane("XY").box(4,4,10,centered=(True,True,False))
            cap=cq.Workplane("XY").workplane(offset=10).box(28,22,2,centered=(True,True,False))
            stl=root/"ledge.stl"
            cq.exporters.export(stem.union(cap),str(stl))
            out=root/"report"
            result=p.preflight_stl(stl,out,executable=executable)
            self.assertEqual(result["version"],p.VERSION)
            self.assertEqual(result["slicing"]["object_layers"],60)
            self.assertGreaterEqual(result["slicing"]["layer_count"],60)
            self.assertGreater(result["slicing"]["support_layers"],0)
            split=p.extrusion_mass(result["slicing"],result["settings"])
            self.assertGreater(split["support_g"],0)
            self.assertGreater(split["object_g"],0)
            self.assertAlmostEqual(split["object_g"]+split["support_g"],
                                   result["slicing"]["estimates"]["filament_g"],delta=.005001)
            self.assertTrue(result["manifold"])
            self.assertAlmostEqual(result["mesh_overhang"]["max_downward_degrees_from_vertical"],90)
            self.assertEqual([path.name for path in out.iterdir()],["print-preflight.json"])
