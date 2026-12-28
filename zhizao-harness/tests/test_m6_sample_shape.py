"""Isolated test-coupon geometry using temporary, synthetic STEP assemblies."""
from contextlib import chdir
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import cadquery as cq
import numpy as np

from zhizao import m1_geometry, m6_sample_shape as samples
from zhizao.m6_types import MAX_PATTERN_SAMPLES, MAX_SHAFT_SAMPLES


def block(size,origin):
    return cq.Solid.makeBox(*size,origin)


def plate():
    # Stepped blind bore, 3 mm of material behind the pilot before clipping.
    box=block((50,36,12),(4,-11,5))
    return box.cut(cq.Solid.makeCylinder(1,10,(28,6,8))).cut(cq.Solid.makeCylinder(3,8,(28,6,10)))


def mesh(path):
    faces=np.frombuffer(path.read_bytes(),offset=84,
                        dtype=[("coords","<f4",(4,3)),("attribute","<u2")])
    return faces["coords"][:,1:].reshape(-1,3)


class SampleShape(TestCase):
    def setUp(self):
        self.stage=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(chdir(self.stage))

    def prepare(self,shape=None,rotation=(90,0,0)):
        offset=[17,-12,30]
        assembly=cq.Assembly()
        assembly.add(plate() if shape is None else shape,name="part",
                     loc=cq.Location(*offset,*rotation))
        assembly.export(str(self.stage/"assembly.step"))
        measured=m1_geometry.inspect_step(self.stage/"assembly.step")["parts"]["part"]
        return dict(part="part",offset=offset,rotation=list(rotation),
                    bands=[b for b in measured["cylinders"] if b["internal"]])

    def run_samples(self,*rows):
        task={"action":"fit_samples","samples":list(rows)}
        original=deepcopy(task)
        result=samples.worker(task)
        self.assertEqual(task,original)
        self.assertEqual(sorted(result),["samples"])
        self.assertEqual([r["index"] for r in result["samples"]],list(range(len(rows))))
        for r in result["samples"]:
            path=self.stage/f"sample-{r['index']}.stl"
            self.assertEqual(path.exists(),r["ok"],r)
            if not r["ok"]:
                self.assertTrue(0<len(r["reason"])<=100)
        self.assertFalse(list(self.stage.glob("coupon-*")))
        return result["samples"]

    def test_stepped_blind_restored_to_local_space_and_two_mm_floor(self):
        row=self.prepare()
        row["bands"].reverse()
        result=self.run_samples(row)
        self.assertEqual(result,[{"index":0,"ok":True}])
        vertices=mesh(self.stage/"sample-0.stl")
        np.testing.assert_allclose(vertices.min(axis=0),[21.5,-.5,6],atol=1e-5)
        np.testing.assert_allclose(vertices.max(axis=0),[34.5,12.5,17],atol=1e-5)
        radius=np.hypot(vertices[:,0]-28,vertices[:,1]-6)
        for z,r in ((8,1),(10,1),(10,3),(17,3)):
            self.assertGreater(sum(np.isclose(vertices[:,2],z)&np.isclose(radius,r)),30)

    def test_compound_rotation_and_original_tessellation_policy(self):
        row=self.prepare(rotation=(90,36,0))
        actual=cq.Shape.exportStl
        calls=[]
        def capture(s,p,**kwargs):
            calls.append(kwargs)
            return actual(s,p,**kwargs)
        with mock.patch.object(cq.Shape,"exportStl",capture):
            result=self.run_samples(row,dict(row,freeform=True))
        self.assertTrue(all(r["ok"] for r in result),result)
        self.assertEqual(calls,[dict(tolerance=.03,angularTolerance=.15,relative=False,parallel=False),
                                dict(tolerance=.01,angularTolerance=.10,relative=False,parallel=False)])
        for i in range(2):
            points=mesh(self.stage/f"sample-{i}.stl")
            np.testing.assert_allclose((points.min(axis=0)+points.max(axis=0))/2,[28,6,11.5],atol=1e-5)

    def test_reversed_axis_with_no_extra_material_at_open_ends(self):
        thin=block((18,18,2),(-9,-9,-1)).cut(cq.Solid.makeCylinder(1.25,4,(0,0,-2)))
        row=self.prepare(thin,rotation=(0,-90,0))
        row["bands"][0].pop("direction")
        self.assertTrue(self.run_samples(row)[0]["ok"])
        points=mesh(self.stage/"sample-0.stl")
        np.testing.assert_allclose(points.max(axis=0)-points.min(axis=0),[9.5,9.5,2],atol=1e-5)

    def test_invalid_siblings_do_not_rename_or_suppress_a_valid_sample(self):
        row=self.prepare()
        original=(self.stage/"assembly.step").read_bytes()
        wrong=deepcopy(row)
        wrong["bands"][0]["diameter"]+=.02
        result=self.run_samples(dict(row,part="../outside"),wrong,row,dict(row,path="outside.stl"))
        self.assertEqual([r["ok"] for r in result],[False,False,True,False])
        self.assertIn("零件 ID",result[0]["reason"])
        self.assertIn("STEP",result[1]["reason"])
        self.assertIn("未知字段 path",result[3]["reason"])
        self.assertEqual({p.name for p in self.stage.iterdir()},{"assembly.step","sample-2.stl"})
        self.assertEqual((self.stage/"assembly.step").read_bytes(),original)

    def test_combined_sample_limit_checked_before_reading_step(self):
        row=self.prepare()
        limit=MAX_PATTERN_SAMPLES+MAX_SHAFT_SAMPLES
        with mock.patch.object(samples,"_read_world") as read_world:
            with self.assertRaisesRegex(ValueError,rf"试印样件 应为 0 到 {limit} 项"):
                samples.worker({"action":"fit_samples","samples":[row]*(limit+1)})
            read_world.assert_not_called()
        self.assertEqual(list(self.stage.iterdir()),[self.stage/"assembly.step"])
        result=self.run_samples(*([row]*limit))
        self.assertEqual(result,[dict(index=i,ok=True) for i in range(limit)])

    def test_missing_assembly_never_reads_a_model_program(self):
        marker=self.stage/"model.py"
        marker.write_text("raise RuntimeError('must not run')",encoding="utf-8")
        result=self.run_samples({"part":"part"},{"part":"other"})
        self.assertFalse(any(r["ok"] for r in result))
        self.assertTrue(all("STEP" in r["reason"] for r in result))
        self.assertEqual(list(self.stage.iterdir()),[marker])

    def test_missing_band_wrong_station_and_disconnected_bands_rejected(self):
        row=self.prepare()
        shifted=deepcopy(row)
        for b in shifted["bands"]:
            b["center"][0]+=.2
        gap=deepcopy(row)
        gap["bands"][0]["length"]-=.2
        wrong=deepcopy(row)
        wrong["bands"][1]["center"][0]+=.2
        result=self.run_samples(dict(row,bands=row["bands"][:1]),shifted,gap,wrong)
        self.assertFalse(any(r["ok"] for r in result))

    def test_invalid_transform_direction_or_non_finite_inputs(self):
        row=self.prepare()
        external=deepcopy(row)
        external["bands"][0]["internal"]=False
        nonfinite=deepcopy(row)
        nonfinite["bands"][0]["length"]=float("inf")
        result=self.run_samples(dict(row,offset=[0,0,0]),dict(row,rotation=[0,0,0]),external,nonfinite)
        self.assertFalse(any(r["ok"] for r in result))

    def test_multiple_solids_after_cut_not_silently_dropped(self):
        part=block((30,12,4),(-15,-2,0)).cut(cq.Solid.makeCylinder(1,6,(0,0,-1)))
        # A thin adjacent branch is connected to the plate outside the crop.
        shape=part.fuse(block((30,1,4),(-15,-4.3,0))).fuse(block((3,5,4),(11,-4,0))).clean()
        self.assertEqual(len(shape.Solids()),1)
        result=self.run_samples(self.prepare(shape))
        self.assertFalse(result[0]["ok"])
        self.assertIn("连通实体",result[0]["reason"])

    def test_reject_wrong_shape_on_step_reread(self):
        row=self.prepare()
        with mock.patch.object(samples,"_read_component",return_value=block((13,13,12),(21.5,-.5,6))):
            self.assertFalse(self.run_samples(row)[0]["ok"])

    def test_reject_same_size_stl_with_missing_holes(self):
        row=self.prepare()
        original=cq.Shape.exportStl
        def no_bore(s,p,**kwargs):
            return original(block((13,13,11),(21.5,-.5,6)),p,**kwargs)
        with mock.patch.object(cq.Shape,"exportStl",no_bore):
            result=self.run_samples(row)
        self.assertFalse(result[0]["ok"])
        self.assertIn("孔段边缘",result[0]["reason"])

    def test_existing_output_is_never_overwritten(self):
        row=self.prepare()
        target=self.stage/"sample-0.stl"
        target.write_bytes(b"prior")
        self.assertFalse(samples.worker({"samples":[row]})["samples"][0]["ok"])
        self.assertEqual(target.read_bytes(),b"prior")
