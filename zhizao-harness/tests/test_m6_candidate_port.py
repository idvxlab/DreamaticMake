"""Geometry-only anchors. A tool may also describe free space away from a part."""
import json
from unittest import TestCase

import cadquery as cq

from zhizao import m6_candidate_port as port


def block(x=-5, y=-3, z=-2, depth=10, width=6, height=4):
    return cq.Solid.makeBox(depth,width,height,(x,y,z))


class CandidatePort(TestCase):
    def setUp(self):
        self.original=block()
        self.tool=dict(index=14,at=[-5,0,0],axis=[-1,0,0],radius=2.5,length=12)

    def run_one(self,candidate,**overrides):
        tool=dict(self.tool,**overrides)
        rows=port.evaluate(cq,self.original,candidate,[tool])
        self.assertEqual(json.loads(json.dumps(rows,allow_nan=False)),rows)
        self.assertEqual(len(rows),1)
        self.assertTrue(rows[0]["note"])
        self.assertNotIn("USB",rows[0]["note"])
        return rows[0]

    def test_direct_anchor_and_remote_line_tail_do_not_share_a_verdict(self):
        rows=port.evaluate(cq,self.original,self.original.copy(),[
            self.tool,dict(self.tool,index=18,at=[-8,0,0],axis=[0,1,0])])
        self.assertEqual([(r["index"],r["status"]) for r in rows],[(14,"same"),(18,"unknown")])
        self.assertEqual(rows[0]["axial_delta_mm"],0)
        self.assertNotIn("axial_delta_mm",rows[1])
        self.assertIn("仍待核实",rows[0]["note"])

    def test_signed_local_edge_not_global_box_or_cylinder_clipping_plane(self):
        for shift in (-.3,.2):
            row=self.run_one(self.original.translate((shift,0,0)))
            self.assertEqual(row["status"],"changed")
            self.assertAlmostEqual(row["axial_delta_mm"],-shift)
        # A far-away tab changes the world box only.
        row=self.run_one(cq.Compound.makeCompound([self.original,block(x=-12,y=12)]))
        self.assertEqual(row["status"],"same")
        clipped=self.run_one(block(x=-24,depth=30))
        self.assertEqual(clipped["status"],"changed")
        self.assertNotIn("axial_delta_mm",clipped)

    def test_transverse_offset_equal_area_rotation_and_hollow_center(self):
        row=self.run_one(self.original.translate((0,.5,0)))
        self.assertEqual(row["status"],"changed")
        self.assertAlmostEqual(row["transverse_delta_mm"],.5)
        self.assertAlmostEqual(row["footprint_delta_mm2"],4)
        row=self.run_one(self.original.rotate((0,0,0),(1,0,0),90))
        self.assertEqual(row["status"],"changed")
        self.assertEqual(row["transverse_delta_mm"],0)
        self.assertGreater(row["footprint_delta_mm2"],0)
        row=self.run_one(self.original.cut(cq.Solid.makeCylinder(1.,12,(-6,0,0),(1,0,0))))
        self.assertEqual(row["status"],"changed")
        self.assertIn("不再贴合",row["note"])
        row=self.run_one(self.original.translate((0,12,0)))
        self.assertEqual(row["status"],"changed")
        self.assertIn("没有对应实体",row["note"])

    def test_no_anchor_on_edge_inside_backward_or_oblique_to_normal(self):
        for overrides in (dict(at=[-5,3,2]),dict(at=[-5,3,0]),dict(at=[0,0,0]),
                          dict(axis=[1,0,0]),dict(axis=[-.8,.6,0]),dict(at=[-5.02,0,0])):
            with self.subTest(overrides=overrides):
                self.assertEqual(self.run_one(self.original,**overrides)["status"],"unknown")
        # A second solid inside the original corridor prevents using an inner face.
        self.original=cq.Compound.makeCompound([self.original,block(x=-12,depth=2)])
        self.assertEqual(self.run_one(self.original)["status"],"unknown")

    def test_assembly_frame_can_be_rotated(self):
        self.original=self.original.rotate((0,0,0),(0,0,1),45)
        root=.5**.5
        row=self.run_one(self.original.translate((-.3*root,-.3*root,0)),
                         at=[-5*root,-5*root,0],axis=[-root,-root,0])
        self.assertEqual(row["status"],"changed")
        self.assertAlmostEqual(row["axial_delta_mm"],.3)

    def test_missing_or_malformed_geometry_does_not_assert_fit(self):
        self.assertEqual(port.evaluate(cq,None,None,[]),[])
        for candidate in (None,cq.Face.makePlane(2,3),cq.Compound.makeCompound([])):
            self.assertEqual(self.run_one(candidate)["status"],"unknown")
        for overrides in (dict(index=True),dict(radius=0),dict(axis=[0,0,0]),dict(at=[0,0]),
                          dict(radius=float("nan")),dict(axis=[-1,0,True]),dict(length=-1)):
            self.assertEqual(self.run_one(self.original,**overrides)["status"],"unknown")
