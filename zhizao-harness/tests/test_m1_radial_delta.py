"""Synthetic, offline tests for the independent STEP radial change proof."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import cadquery as cq

from zhizao import m1_geometry as geometry, m1_radial_delta as radial


def spec(**overrides):
    base=dict(part="support",internal=True,axis="z",center=[0,0,2.5],length=5,
              old_mm=4,new_mm=5,band=False)
    return dict(base,**overrides)


def plate(r):
    block=cq.Solid.makeBox(24,24,5,pnt=(-12,-12,0))
    return block.cut(cq.Solid.makeCylinder(r,7,pnt=(0,0,-1))).clean()


def ribbed(r):
    # The full ring extends from 41.5 to 44. A rib continues the same
    # cylindrical face down to 40 over part of its circumference.
    base=cq.Solid.makeBox(34,34,2.5,pnt=(-17,-17,41.5))
    rib=cq.Solid.makeBox(10,4,1.5,pnt=(-5,6.3,40))
    return base.fuse(rib).cut(cq.Solid.makeCylinder(r,7,pnt=(0,0,39))).clean()


def band_spec(**overrides):
    return spec(**dict(dict(center=[0,0,42.75],length=2.5,old_mm=13,new_mm=13.2,band=True),**overrides))


class RadialDelta(TestCase):
    def prove(self,a,b,description):
        old=deepcopy(description)
        proof=radial.validate(a,b,description,cq)
        self.assertEqual(old,description)
        json.dumps(proof,allow_nan=False)
        self.assertEqual(proof["status"],"pass")
        self.assertLessEqual(proof["outside_mm3"],1e-6)
        self.assertLessEqual(proof["missing_mm3"],1e-6)
        return proof

    def test_hollow_shaft_retains_core_and_preserves_world_axes_in_both_directions(self):
        for k,axis in enumerate("xyz"):
            origin=(11,-2,-37)
            direction=tuple(-int(j==k) for j in range(3))
            center=[v+2.5*n for v,n in zip(origin,direction)]
            def shaft(r):
                return cq.Solid.makeCylinder(r,5,pnt=origin,dir=direction)
            a,b=(shaft(r).cut(shaft(.8)).clean() for r in (2,2.5))
            for old,new,x,y in ((4,5,a,b),(5,4,b,a)):
                with self.subTest(axis=axis,old=old):
                    request=spec(center=center,axis=axis,internal=False,old_mm=old,new_mm=new)
                    proof=self.prove(x,y,request)
                    self.assertEqual(proof["axis_range_mm"],[origin[k]-5,origin[k]])
                    amount="added_mm3" if new>old else "removed_mm3"
                    self.assertAlmostEqual(proof[amount],math.pi*5*(2.5**2-2**2),places=6)
            with self.assertRaises(ValueError):
                radial.validate(a,shaft(2.5),spec(center=center,axis=axis,internal=False),cq)

    def test_blind_bore_keeps_its_own_depth_and_cannot_punch_through(self):
        blank=cq.Solid.makeBox(20,20,8,pnt=(-10,-10,-3))
        def drill(r,start=0):
            return blank.cut(cq.Solid.makeCylinder(r,6-start,pnt=(0,0,start))).clean()
        a,b=drill(2),drill(2.5)
        self.assertAlmostEqual(self.prove(a,b,spec())["removed_mm3"],math.pi*5*2.25)
        self.assertAlmostEqual(self.prove(b,a,spec(old_mm=5,new_mm=4))["added_mm3"],math.pi*5*2.25)
        for start in (-4,-.01,.5):
            with self.subTest(start=start),self.assertRaises(ValueError):
                radial.validate(a,drill(2.5,start),spec(),cq)

    def test_same_net_volume_cannot_hide_moving_a_second_hole_or_extra_removal(self):
        def hole(x):
            return cq.Solid.makeCylinder(.8,7,pnt=(x,5,-1))
        a=plate(2).cut(hole(-7))
        b=plate(2.5).cut(hole(7))
        self.assertAlmostEqual(a.Volume()-b.Volume(),math.pi*5*2.25,places=6)
        with self.assertRaisesRegex(ValueError,"反向"):
            radial.validate(a,b,spec(),cq)
        with self.assertRaisesRegex(ValueError,"范围外"):
            radial.validate(plate(2),b,spec(),cq)

    def test_missing_ring_and_equal_extra_cut_are_not_compensated(self):
        # A buried cavity in the ring balances a new cavity outside it.
        # D- alone has the theoretical volume, D+ is empty, yet the sets differ.
        def pocket(x):
            return cq.Solid.makeCylinder(.2,.5,pnt=(x,0,2))
        a=plate(2).cut(pocket(3))
        b=plate(4).cut(pocket(8))
        self.assertAlmostEqual(a.Volume()-b.Volume(),math.pi*5*12,places=6)
        with self.assertRaisesRegex(ValueError,"范围外"):
            radial.validate(a,b,spec(new_mm=8),cq)
        with self.assertRaisesRegex(ValueError,"缺失"):
            radial.validate(a,plate(4),spec(new_mm=8),cq)

    def test_equal_diameter_neighbor_is_not_in_the_authorized_segment(self):
        def body(r,lower):
            base=cq.Solid.makeCylinder(4,2,pnt=(0,0,-2))
            return base.fuse(cq.Solid.makeCylinder(r,5),cq.Solid.makeCylinder(lower,5,pnt=(0,0,-7))).clean()
        a=body(2,2)
        self.prove(a,body(2.5,2),spec(internal=False))
        with self.assertRaises(ValueError):
            radial.validate(a,body(2.5,2.5),spec(internal=False),cq)

    def test_stepped_rim_uses_entire_trimmed_wall_and_survives_step_and_rotation(self):
        with TemporaryDirectory() as tmp:
            def roundtrip(r):
                path=Path(tmp)/"part.step"
                cq.exporters.export(ribbed(r),str(path))
                return geometry._read_component(path,cq)
            a,b=roundtrip(6.5),roundtrip(6.6)
        self.assertEqual(radial.axis_range(a,band_spec(),cq),(40.,44.))
        proof=self.prove(a,b,band_spec())
        self.assertAlmostEqual(proof["removed_mm3"],10.83253116549,places=6)
        self.assertAlmostEqual(proof["expected_mm3"],proof["removed_mm3"],places=6)
        pose=cq.Location(-38,22,81.5,90,0,0)
        request=band_spec(axis="y",center=[-38,-20.75,81.5])
        world=self.prove(a.moved(pose),b.moved(pose),request)
        self.assertTrue(all(abs(x-y)<=1e-6 for x,y in zip(world["axis_range_mm"],[-22,-18])))
        self.assertAlmostEqual(world["removed_mm3"],proof["removed_mm3"],places=6)

    def test_band_only_cut_or_damage_to_rib_is_not_a_complete_hole(self):
        a,b=ribbed(6.5),ribbed(6.6)
        short=a.cut(cq.Solid.makeCylinder(6.6,2.5,pnt=(0,0,41.5))).clean()
        damaged=b.cut(cq.Solid.makeBox(1,1,1,pnt=(0,8,40))).clean()
        for wrong in (short,damaged,b.translate((.02,0,0))):
            with self.assertRaises(ValueError):
                radial.validate(a,wrong,band_spec(),cq)
        for wrong in (band_spec(band=False),band_spec(internal=False),band_spec(axis="x"),
                      band_spec(center=[0,0,42.7]),band_spec(length=4)):
            with self.assertRaises(ValueError):
                radial.axis_range(a,wrong,cq)
        with self.assertRaises(ValueError):
            radial.validate(b,a,band_spec(old_mm=13.2,new_mm=13),cq)

    def test_invalid_descriptions_and_multiple_solids_are_not_empty_successes(self):
        a,b=plate(2),plate(2.5)
        for invalid in (None,{},spec(length=float("nan")),spec(center=[0,0,True]),
                        spec(axis="oblique"),spec(old_mm=5),spec(new_mm=-3),spec(internal=1),
                        spec(band="false"),spec(part="../model")):
            with self.subTest(spec=invalid),self.assertRaises(ValueError):
                radial.validate(a,b,invalid,cq)
        compound=cq.Compound.makeCompound([b,b.translate((50,0,0))])
        with self.assertRaises(ValueError):
            radial.validate(a,compound,spec(),cq)
