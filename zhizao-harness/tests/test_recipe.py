from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cadquery as cq
from zhizao.recipe import build_recipe, normalize_recipe


def block(key, offset=(0, 0, 0), size=(4, 4, 3), **fields):
    return {"id": key, "name": key, "shape": "box", "mode": "print",
            "offset": list(offset), "size": list(size), "spec": "几何测试件", **fields}


def recipe(parts, **fields):
    return {"name": "装配试件", "parts": parts, "steps": [
        {"title": p["name"], "instruction": "放入并就位", "parts": [p["id"]]} for p in parts], **fields}


class RecipeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)

    def build(self, spec):
        return build_recipe(spec, self.out)

    def test_fan_controller_case_and_artifacts(self):
        case = Path(__file__).resolve().parents[1] / "evaluations/desktop-fan-controller.json"
        result = self.build(json.loads(case.read_text(encoding="utf-8"))["recipe"])
        self.assertFalse([c for c in result["checks"] if c["status"] == "fail"])
        self.assertEqual({"tray", "guard"}, set(result["artifacts"]["parts"]))
        self.assertEqual(len(result["bom"]), 8)
        self.assertTrue(all((self.out / name).stat().st_size > 84 for name in ("tray.stl", "guard.stl")))
        self.assertEqual(cq.importers.importStep(str(self.out/"assembly.step")).solids().size(), 4)
        tray = cq.importers.importStep(str(self.out/"tray.step")).val()
        self.assertFalse(tray.isInside((3, 3, 12)))
        self.assertFalse(tray.isInside((10, 2, 8)))
        self.assertTrue(tray.isInside((10, 2, 2)))
        viewer = (self.out/"assembly.html").read_text(encoding="utf-8")
        self.assertIn("Noctua NA-FC1", viewer)
        self.assertIn("requestAnimationFrame", viewer)

    def test_parent_poses_and_inherited_motion(self):
        root = block("fixed", size=(5, 5, 3))
        carriage = block("slide", (6, 0, 0), (5, 5, 3), parent="fixed", moving=True)
        cap = block("cap", (1, 1, 3), (2, 2, 4), parent="slide", shape="cylinder")
        spec = recipe([root, carriage, cap], travel=6)
        spec["parts"].reverse()  # Geometry graph may be listed in any order.
        result = self.build(spec)
        self.assertFalse([c for c in result["checks"] if c["status"] == "fail"])
        self.assertEqual({p["id"] for p in result["assembly_parts"] if p["moving"]}, {"slide", "cap"})
        assembly = cq.importers.importStep(str(self.out/"assembly.step")).val()
        self.assertTrue(assembly.isInside((8, 2, 5)))
        self.assertFalse(assembly.isInside((2, 2, 5)))

    def test_collision_along_travel_between_clear_endpoints(self):
        moving = block("slide", (0, 0, 0), (1, 3, 3), moving=True)
        barrier = block("barrier", (2.12, 0, 0), (0.15, 3, 3))
        result = self.build(recipe([moving, barrier], travel=100))
        self.assertTrue(any(c["status"] == "fail" and "工作行程" in c["name"] for c in result["checks"]))
        barrier["mode"] = "buy"
        checks = self.build(recipe([moving, barrier], travel=100))["checks"]
        self.assertTrue(any(c["status"] == "pending" and "工作行程采购包络" in c["name"] for c in checks))

    def test_closed_and_open_insertion_routes(self):
        wall = block("case", size=(10, 10, 10), cuts=[{"shape":"box","size":[8,8,8],"offset":[1,1,1]}])
        insert = block("insert", (2, 2, 2), (2, 2, 2))
        r = self.build(recipe([wall, insert]))
        self.assertTrue(any(c["status"] == "fail" and "装入路径" in c["name"] for c in r["checks"]))
        wall["cuts"][0]["size"][2] = 10
        self.assertFalse(any(c["status"] == "fail" for c in self.build(recipe([wall, insert]))["checks"]))

    def test_cylindrical_pin_axial_clearance_and_off_axis_controls(self):
        guide=block("guide",size=(22,18,12),holes=[dict(axis="z",at=[11,9],diameter=8.5)])
        pin=block("pin",offset=(7,5,4),size=(8,8,22),shape="cylinder",approach=[0,0,10])
        def insertion(guide, pin):
            result=self.build(recipe([guide,pin]))
            return next(c for c in result["checks"] if "装入路径" in c["name"])
        aligned=insertion(guide,pin)
        self.assertEqual(aligned["status"],"pass")
        self.assertAlmostEqual(aligned["value"],.25,places=4)
        self.assertEqual(insertion(guide,dict(pin,offset=[7.3,5,4]))["status"],"fail")
        # A slight diagonal tilt of the path is outside the constant-section axial proof.
        self.assertEqual(insertion(guide,dict(pin,approach=[.01,0,10]))["status"],"pending")

    def test_thin_obstruction_between_sampled_positions_blocks_a_passing_pin(self):
        from zhizao.recipe import _path, _prismatic_sweep
        # The blind-pocket floor is only 0.2 mm high; both pin end positions are clear.
        outer=cq.Solid.makeBox(14,14,75,(0,0,20))
        low_bore=cq.Solid.makeCylinder(4.25,37.1,(7,7,19))
        high_bore=cq.Solid.makeCylinder(4.25,40,(7,7,56.3))
        carrier=outer.cut(low_bore,high_bore).clean()
        pin=cq.Solid.makeCylinder(4,.3,(7,7,0))
        self.assertIsNone(_prismatic_sweep(carrier,(0,0,-100)))
        self.assertAlmostEqual(pin.intersect(carrier).Volume(),0)
        self.assertAlmostEqual(pin.translate((0,0,100)).intersect(carrier).Volume(),0)
        self.assertEqual(_path(pin,carrier,(0,0,100))[0],"collision")
        self.assertEqual(_path(carrier,pin,(0,0,-100))[0],"collision")

    def test_wall_thickness_noop_and_split_cuts(self):
        pocket = block("slim", size=(10,10,10),
                       cuts=[{"shape":"box","size":[8,6,12],"offset":[0.3,2,2]}])
        checks = self.build(recipe([pocket], min_wall=0.8))["checks"]
        self.assertTrue(any(c["status"] == "fail" and abs(c["value"]-0.3) < 1e-5 for c in checks))
        for pos in ([0, 0, 20], [4, -1, -1], [-1, -1, -1]):
            bad = block("cut", size=(10,10,10), cuts=[{"shape":"box", "size":[15,15,15] if pos[0] < 0
                         else [2,15,15],"offset":pos}])
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                self.build(recipe([bad]))

    def test_xyz_through_holes(self):
        p = block("block", size=(10,10,10), holes=[
            {"axis":"x","at":[2,3],"diameter":1},
            {"axis":"y","at":[6,7],"diameter":1},
            {"axis":"z","at":[4,5],"diameter":1}])
        self.build(recipe([p]))
        solid = cq.importers.importStep(str(self.out/"block.step")).val()
        for point in ((5,2,3), (6,5,7), (4,5,5)):
            self.assertFalse(solid.isInside(point))
        self.assertTrue(solid.isInside((5,5,5)))

    def test_multisection_offset_shell_round_corners_and_drilled_flange(self):
        path = Path(__file__).resolve().parents[1] / "evaluations/eccentric-transition.json"
        result = self.build(json.loads(path.read_text(encoding="utf-8"))["recipe"])
        self.assertFalse([c for c in result["checks"] if c["status"]=="fail"])
        solid = cq.importers.importStep(str(self.out/"adapter.step")).val()
        self.assertEqual(len(solid.Solids()),1)
        self.assertTrue(solid.isValid())
        self.assertGreater((self.out/"adapter.stl").stat().st_size, 1000)
        for xy,z in [((24,24),.2),((28,24),18),((33,24),43.8)]:
            self.assertFalse(solid.isInside((*xy,z)))
        for xy in [(8,8),(8,40),(40,8),(40,40)]:
            self.assertFalse(solid.isInside((*xy,1.5)))
        self.assertTrue(solid.isInside((11,8,1.5)))
        self.assertTrue(solid.isInside((33,32,43.8)))
        self.assertFalse(solid.isInside((48.85,32.85,43.8)))
        check = next(c for c in result["checks"] if c["name"].startswith("放样主体侧壁"))
        self.assertGreater(check["value"],1.6)
        self.assertLess(check["value"],2.2)
        self.assertTrue(any(c["status"]=="pending" and "连接处" in c["name"] for c in result["checks"]))

    def test_actual_sidewall_and_solid_loft(self):
        ring = dict(profile="circle",z=0,center=[10,10],width=20,height=20)
        p = block("duct",size=(30,20,10),shape="loft",sections=[ring,dict(ring,z=10,center=[20,10])],wall=2)
        result = self.build(recipe([p],min_wall=1.8))
        check = next(c for c in result["checks"] if c["name"].startswith("放样主体侧壁"))
        self.assertEqual(check["status"],"fail")
        self.assertAlmostEqual(check["value"],2/(2**.5),places=3)
        del p["wall"]
        p["sections"][1] = dict(profile="ellipse",z=10,center=[20,10],width=10,height=18)
        self.build(recipe([p]))
        solid=cq.importers.importStep(str(self.out/"duct.step")).val()
        self.assertTrue(solid.isInside((15,10,5)))

    def test_loft_profiles_domain_and_closed_vocabulary(self):
        circle=dict(profile="circle", z=0, center=[12,12], width=20,height=20)
        p=block("duct",size=(24,24,20),shape="loft",sections=[circle,dict(circle,z=20)],wall=2)
        for change in [
            {"sections": [circle]}, {"sections": [dict(circle,z=1),dict(circle,z=20)]},
            {"sections": [circle,dict(circle,z=3),dict(circle,z=2),dict(circle,z=20)]},
            {"sections": [circle,dict(circle,z=20,width=18)]},
            {"sections": [circle,dict(circle,z=20,profile="rounded_rect",radius=1)]},
            {"sections": [circle,dict(circle,z=20,radius=1)]},
            {"sections": [circle,dict(circle,z=20,center=[1,12])]}, {"wall":10},
            {"shape":"box"},{"flange":{"width":26,"height":24,"thickness":3,"radius":2}},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                normalize_recipe(recipe([dict(p,**change)]))

    def test_graph_ids_limits_and_closed_vocabulary(self):
        p = block("part")
        bad = [recipe([dict(p,parent="missing")]), recipe([dict(p,parent="part")]),
               recipe([p, deepcopy(p)]), recipe([dict(p,id="../step")]),
               recipe([dict(p,expression="print(123)")]), recipe([dict(p,id="aux")]),
               recipe([dict(p,size=[1,2,float("nan")])]), recipe([dict(p,size=[True,2,3])]),
               recipe([dict(p,shape="cylinder",size=[3,4,3])]),
               recipe([dict(p,holes=[{"axis":"z","at":[0,1],"diameter":1}])]),
               recipe([dict(p,source="file:///x")]), recipe([dict(p,moving=True)]),
               recipe([dict(p,id=f"part{n}") for n in range(17)])]
        for item in bad:
            with self.subTest(item=item), self.assertRaises(ValueError):
                normalize_recipe(item)


if __name__ == "__main__":
    unittest.main()
