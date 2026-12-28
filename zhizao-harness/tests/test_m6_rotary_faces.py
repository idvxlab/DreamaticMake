"""STEP-level regression for advisory rotary-face checks, no product-specific labels."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import cadquery as cq

from zhizao import m1_geometry, m2_mates, m6_rotary_faces as rotary


def build(*, axis="z", sign=1, moving="hub", stop="stepped", shoulder=5, clearance=0):
    origin = [7,-3,8]
    direction = [0,0,0]
    direction["xyz".index(axis)] = sign

    def cyl(radius, start, end):
        p = [a+start*v for a,v in zip(origin,direction)]
        return cq.Solid.makeCylinder(radius,end-start,tuple(p),tuple(direction))

    pin = cyl(shoulder,-4,0).fuse(cyl(2,0,4)).cut(cyl(.6,-5,5)).clean()
    hub = cyl(3.4,clearance,6).cut(cyl(2.1,-1,7 if stop=="through" else 4.45))
    if stop=="stepped":
        hub = hub.cut(cyl(1,-1,7)).clean()
    parts = [dict(id=k,offset=[0,0,0],code="") for k in ("pin","hub")]
    model = cq.Assembly()
    model.add(pin,name="pin")
    model.add(hub,name="hub")
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/"assembly.step"
        model.export(str(path))
        data = m1_geometry.inspect_step(path)
    mate = dict(kind="shaft_fit",a="pin",b="hub",axis=axis,diameter_a=4,diameter_b=4.2,count=1,value=0)
    joint = dict(kind="rotate",parts=[moving],axis=direction,origin=origin,range=[-10,25],
                 law="sine",cycles=1,phase=0)
    motion = dict(joints=[joint],period_s=4)
    design = dict(parts=parts,mates=[mate],motion=motion)
    return dict(design=design,measurements=data,checks=m2_mates.verify(design,data),
                motion=dict(spec=deepcopy(motion)))


class RotaryFaces(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = build()

    def test_check_flows_into_trial_and_is_rebuilt_before_packing(self):
        from zhizao import m6_workshop, m6_trial
        r=deepcopy(self.report)
        r["checks"].extend(rotary.review(r))
        r["workshop"]={"rotary_face_version":1,"guide_sha256":"ok"}
        row=r["checks"][-1]
        data={"tests":m6_workshop._bench(r)}
        test,=(t for t in data["tests"] if t["id"]==row["id"])
        self.assertEqual(test["status"],"untested")
        self.assertEqual(test["parts"],["pin","hub"])
        guide=m6_workshop._md(row["detail"])
        def verify():
            m6_trial._rotary_instructions(data,r,guide,"ok")
        verify()
        guide="遗漏"
        with self.assertRaisesRegex(ValueError,"试配记录"):
            verify()
        guide=m6_workshop._md(row["detail"])
        test["status"]="pass"
        with self.assertRaisesRegex(ValueError,"试配记录"):
            verify()
        r["checks"].pop()
        with self.assertRaisesRegex(ValueError,"轴孔"):
            verify()

    def test_real_step_stepped_hub_caps_the_tip_without_touching_it(self):
        r = deepcopy(self.report)
        self.assertEqual(r["checks"][0]["status"],"pass")
        row, = rotary.review(r)
        self.assertEqual(row["id"],"rotary_face/0/pin/hub/low")
        self.assertEqual(row["parts"],["pin","hub"])
        self.assertEqual((row["value"],row["unit"],row["status"]),(0.0,"mm","pending"))
        self.assertIn("Z=8 mm",row["detail"])
        self.assertIn("hub 随关节转动",row["detail"])
        self.assertIn("0.45 mm",row["detail"])
        self.assertNotIn("mm²",row["detail"])
        self.assertEqual(r,self.report)

    def test_reversed_and_rotated_shapes_work_with_a_moving_shaft_and_blind_stop(self):
        for axis,sign in (("x",-1),("y",1),("z",-1)):
            with self.subTest(axis=axis,sign=sign):
                r = build(axis=axis,sign=sign,moving="pin",stop="blind")
                row, = rotary.review(r)
                self.assertTrue(row["id"].endswith("/high" if sign==-1 else "/low"))
                self.assertIn("pin 随关节转动",row["detail"])
                self.assertIn("0.45 mm",row["detail"])

    def test_longer_through_hole_does_not_imply_axial_stop(self):
        row, = rotary.review(build(stop="through"))
        self.assertNotIn("台阶",row["detail"])
        self.assertEqual(row["status"],"pending")

    def test_positive_clearance_and_disjoint_radial_ranges(self):
        self.assertFalse(rotary.review(build(clearance=.2)))
        # Even if the pair is touching elsewhere, these annuli cannot meet.
        report = build(shoulder=2.05)
        report["measurements"]["pairs"][0]["clearance"] = 0
        self.assertFalse(rotary.review(report))

    def test_static_co_moving_separate_or_unrelated_rotations_are_not_inferred(self):
        for edit in ("translation","both","neither","multiple","zero","parallel","tilted","stale","no_motion"):
            with self.subTest(edit=edit):
                r = deepcopy(self.report)
                motion = r["design"]["motion"]
                joint = motion["joints"][0]
                if edit=="translation": joint["kind"]="translate"
                if edit=="both": joint["parts"].append("pin")
                if edit=="neither": joint["parts"]=["another"]
                if edit=="multiple": motion["joints"].append(dict(joint,parts=["pin"]))
                if edit=="zero": joint["range"]=[20,20]
                if edit=="parallel": joint["origin"][0]+=.1
                if edit=="tilted": joint["axis"]=[0,1,0]
                if edit=="stale": joint["range"]=[-10,30]
                if edit=="no_motion": r.pop("motion")
                elif edit!="stale": r["motion"]["spec"]=deepcopy(motion)
                self.assertFalse(rotary.review(r))

    def test_incomplete_changed_or_ambiguous_readback_is_not_evidence(self):
        for edit in ("duplicate","skew","pair","overlap","negative","planes","area","band","diameter",
                     "wrong_check","repeated_check","missing","receipt"):
            with self.subTest(edit=edit):
                r = deepcopy(self.report)
                data = r["measurements"]
                hub = data["parts"]["hub"]
                walls = hub["cylinders"]
                bore = next(c for c in walls if c["internal"] and abs(c["diameter"]-4.2)<1e-6)
                if edit=="duplicate": walls.append(deepcopy(bore))
                if edit=="skew": bore["center"][0]+=.5
                if edit=="pair": data.pop("pairs")
                if edit=="overlap": data["pairs"][0]["overlap"]=1
                if edit=="negative": data["pairs"][0]["clearance"]=-1
                if edit=="planes": hub["planes"]=[]
                if edit=="area":
                    for face in hub["planes"]: face["area"]*=.9
                if edit=="band":
                    walls.remove(bore)
                    hub["cylindrical_bands"]=[bore]
                if edit=="diameter": bore["diameter"]=9
                if edit=="wrong_check": r["checks"][0]["status"]="pending"
                if edit=="repeated_check": r["checks"]*=2
                if edit=="missing": r.pop("measurements")
                if edit=="receipt": r["checks"][0]["parts"]=["pin","other"]
                self.assertFalse(rotary.review(r))
