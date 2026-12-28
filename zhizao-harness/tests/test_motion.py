import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cadquery as cq
from zhizao.recipe import build_recipe,normalize_recipe


def part(key,offset,size,**fields):
    return dict(id=key,name=key,offset=offset,size=size,shape="box",mode="print",spec="几何验证件",**fields)


def case(obstacle):
    return dict(name="角位检查",parts=[part("pivot",obstacle,[.2,.2,1]),part("arm",[20,0,0],[.2,.2,1])],
                joint=dict(type="revolute",fixed="pivot",moving="arm",origin=[0,0,0],axis=[0,0,3],min_deg=0,max_deg=10),
                steps=[dict(title="放置",instruction="就位",parts=["pivot","arm"])])


class JointTests(unittest.TestCase):
    def test_zero_pose_and_descendant_group(self):
        fixture=Path(__file__).resolve().parents[1]/"evaluations/hinged-pointer.json"
        spec=json.loads(fixture.read_text(encoding="utf-8"))["recipe"]
        spec["parts"].append(part("marker",[27,2,3],[2,2,1],parent="arm"))
        spec["steps"][-1]["parts"].append("marker")
        with TemporaryDirectory() as temp:
            d=Path(temp)
            result=build_recipe(spec,d)
            data=json.loads((d/result["artifacts"]["joint_motion"]).read_text("utf-8"))
            self.assertEqual(data["moving_ids"],["arm","marker"])
            self.assertEqual(data["fixed_ids"],["base","pin"])
            pairs={(r["moving"],r["fixed"]):r for r in data["pairs"]}
            self.assertEqual(pairs["arm","base"]["method"],"axial_projection")
            self.assertAlmostEqual(pairs["arm","pin"]["lower_bound_mm"],.25)
            self.assertEqual(pairs["arm","pin"]["method"],"coaxial_cylinder")
            self.assertFalse(any(c["status"]=="fail" for c in result["checks"]))
            self.assertEqual(set(p["id"] for p in result["assembly_parts"] if p["moving"]),{"arm","marker"})
            self.assertTrue((d/"assembly.step").exists())
            self.assertIn("关节转角",(d/"assembly.html").read_text("utf-8"))

    def test_intermediate_obstacle_sampled_only_and_certified(self):
        def position(deg):
            a=math.radians(deg)
            return [20.1*math.cos(a)-.1*math.sin(a)-.1,20.1*math.sin(a)+.1*math.cos(a)-.1,0]
        with TemporaryDirectory() as tmp:
            d=Path(tmp)
            def check(where):
                result=build_recipe(case(where),d)
                return json.loads((d/"joint-motion.json").read_text("utf-8"))["pairs"][0],result["checks"]
            hit,records=check(position(10))
            self.assertEqual(hit["method"],"sampled_collision")
            self.assertEqual(hit["angle_deg"],10)
            self.assertTrue(any(r["status"]=="fail" and "转角干涉" in r["name"] for r in records))
            near,records=check(position(5))
            self.assertEqual(near["method"],"sampled_only")
            self.assertTrue(any(r["status"]=="pending" and "相邻转角" in r["name"] for r in records))
            arm=cq.Solid.makeBox(.2,.2,1,(20,0,0)).rotate((0,0,0),(0,0,1),5)
            middle=cq.Solid.makeBox(.2,.2,1,position(5))
            self.assertGreater(arm.intersect(middle).Volume(),.03)
            far,_=check([40,0,0])
            self.assertEqual(far["method"],"chord_bound")
            self.assertGreater(far["lower_bound_mm"],0)

    def test_axis_contract(self):
        for fields in [dict(fixed="arm"),dict(moving="unknown"),dict(axis=[0,0,0]),
                       dict(max_deg=0),dict(min_deg=-360,max_deg=15)]:
            spec=case([40,0,0])
            spec["joint"].update(fields)
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                normalize_recipe(spec)
        spec=case([40,0,0])
        for extra in [dict(travel=5),{}]:
            spec.update(extra)
            with self.assertRaises(ValueError):
                normalize_recipe(spec)
            spec["travel"]=0
            spec["parts"][0]["moving"]=True
