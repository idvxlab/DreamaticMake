"""Bore coupons should retain the next connected wall without inventing a closure."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import cadquery as cq

from zhizao import m1_geometry, m6_fit_samples as fit, m6_print, m6_trial
from zhizao import m6_sample_backing as backing, m6_sample_walls as walls
from zhizao.m6_types import file_hash


class Recess(TestCase):
    @classmethod
    def setUpClass(cls):
        temp=TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        stage=cls.stage=Path(temp.name)
        support=cq.Solid.makeBox(40,35,9).cut(cq.Solid.makeBox(4.5,37,4,(17.75,-1,2.5)))
        support=support.cut(cq.Solid.makeCylinder(1.35,4,(20,14,6)))
        tab=cq.Solid.makeBox(15,12,2,(12.5,8,9)).cut(cq.Solid.makeCylinder(1.5,4,(20,14,8)))
        asm=cq.Assembly()
        asm.add(support,name="clip")
        asm.add(tab,name="tab")
        asm.export(str(stage/"assembly.step"))
        support.exportStl(str(stage/"clip.stl"),relative=False)
        parts=[dict(id=p,offset=[0,0,0]) for p in ("clip","tab")]
        mate=dict(kind="hole_pattern",a="clip",b="tab",axis="z",diameter_a=2.7,diameter_b=3,count=1)
        report=cls.report=dict(design=dict(parts=parts,mates=[mate],systems={}),integration={"layout":{"slots":[]}},
            measurements=m1_geometry.inspect_step(stage/"assembly.step"),
            checks=[dict(id="mate/0/hole_pattern/clip/tab",status="pass")])
        outputs=m6_print.build(stage,[dict(part="clip",material="PLA",up="-Y")],report,report["checks"],[])
        report["systems"]={"prints":outputs}
        cls.source=outputs["clip"]
        cls.request=fit.select(report,stage)[0][1]
        fit.apply(stage,report)
        cls.book=dict(assembly_sha256=file_hash(stage/"assembly.step"),fit_samples=report["fit_samples"])

    def test_same_axial_gap_on_both_oriented_meshes_and_untested_in_guide(self):
        row=self.book["fit_samples"]["rows"][0]
        self.assertEqual(row["backing"],dict(axis="z",side=-1,gap_mm=4.,wall_mm=2.5,extent_mm=6.6))
        output={}
        m6_trial._samples(self.stage,self.report,self.book,output.__setitem__)
        mesh=walls.oriented_mesh(output[row["file"]],self.source,self.request)
        self.assertAlmostEqual(float(mesh[:,:,2].min()),0.)
        self.assertAlmostEqual(float(mesh[:,:,2].max()),9.)
        test=next(fit.bench_rows(self.book["fit_samples"]))
        self.assertEqual(test["status"],"untested")
        self.assertIn("孔口至背壁约 4 mm",test["criterion"])
        self.assertIn("总装 −Z","".join(fit.guide(self.book["fit_samples"])))

    def test_direction_and_wall_cannot_be_forged_even_when_guide_matches(self):
        for change in (dict(gap_mm=4.2),dict(side=1),dict(axis="y"),dict(wall_mm=4)):
            report=deepcopy(self.report)
            report["fit_samples"]["rows"][0]["backing"].update(change)
            with self.assertRaisesRegex(ValueError,"背壁"):
                m6_trial._samples(self.stage,report,dict(self.book,fit_samples=report["fit_samples"]),lambda *_:None)

    def test_only_nearby_planar_backing_survives_and_reversed_axis_is_supported(self):
        world=walls._world_mesh(self.stage,self.source,self.request)
        request=deepcopy(self.request)
        z=request["bands"][0]["center"][2]
        world[:,:,2]=2*z-world[:,:,2]
        world=world[:,::-1,:]
        self.assertEqual(backing.detect(world,request)["side"],1)
        outside=world[:,:,2]>z+4
        world[:,:,2][outside]+=14
        self.assertIsNone(backing.detect(world,request))
        world[:,:,2][outside]-=14
        world[:,:,2][outside]+=.3*(world[:,:,0][outside]-20)
        self.assertIsNone(backing.detect(world,request))

    def test_mesh_or_different_pose_loses_backing_evidence(self):
        self.assertIsNone(backing.probe(self.stage,dict(self.source,stl_sha256="0"*64),self.request))
        self.assertIsNone(backing.probe(self.stage,self.source,dict(self.request,offset=[80,0,0])))
