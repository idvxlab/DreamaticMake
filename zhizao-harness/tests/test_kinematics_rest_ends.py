"""Finite multi-cycle trajectories, using the normalized joint as the only motion input."""
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import cadquery as cq
from zhizao import cad_viewer, kinematics as kin, m1_motion_lock as lock
from zhizao.m1_rules import digest


def joint(**changes):
    data=dict(parts=["arm"],kind="rotate",origin=[0,0,0],axis=[0,0,1],law="sine",cycles=3,
              phase=.25,range=[-30,30],time_law="rest_ends")
    data.update(changes)
    return data


def motion(*joints,samples=13):
    return kin.normalize(dict(joints=list(joints),samples=samples,period_s=3),
                         [dict(id="arm"),dict(id="base"),dict(id="link")])


class RestEnds(TestCase):
    def test_sync_required_and_legacy_unchanged(self):
        old=joint()
        del old["time_law"]
        self.assertNotIn("time_law",motion(old)["joints"][0])
        self.assertEqual(len(kin.sample_times(motion(old))),13)
        self.assertEqual(motion(joint(),joint(parts=["link"],phase=-.25))["joints"][1]["phase"],-.25)
        for args in [(joint(time_law=v),) for v in ("uniform","",False,None,[])] + [
            (joint(law="linear",phase=0,cycles=1),),
            (old,joint(parts=["link"])), (joint(),joint(parts=["link"],cycles=2))]:
            with self.assertRaises(ValueError):
                motion(*args)

    def test_only_run_boundaries_change_no_per_cycle_reset(self):
        j=joint()
        old=joint()
        del old["time_law"]
        self.assertEqual(kin._clock(j,Fraction(1,8)),Fraction(11,128))
        self.assertEqual(kin._clock(j,3-Fraction(1,8)),3-Fraction(11,128))
        for n in range(2,23):
            self.assertEqual(kin.value(j,n/24),kin.value(old,n/24))
        for t in (1/24,23/24):
            self.assertGreater(abs(kin.value(old,t)-kin.value(j,t)),4)
        for t in (0.,1.):
            self.assertAlmostEqual(kin.value(j,t),0,places=11)
        h=1e-5
        # At the two internal cycle boundaries the midstroke velocity is nonzero.
        for t in (1/3,2/3):
            self.assertAlmostEqual((kin.value(j,t+h)-kin.value(j,t-h))/(2*h),180*pi,places=4)
        # Relative to cycle count, both first and second derivatives tend to zero.
        for x in (h,3-h):
            delta=abs(kin._clock(j,x)-round(x))
            self.assertLess(delta/h**2,.002)
        for x in (.25,2.75):
            self.assertAlmostEqual((kin._clock(j,x+h)-kin._clock(j,x-h))/(2*h),1,places=7)
            self.assertLess(abs(kin._clock(j,x+h)+kin._clock(j,x-h)-2*x)/h**2,.002)

    def test_pose_cache_keys_are_exact_and_never_merge_the_edge_with_an_ordinary_cycle(self):
        j=joint(phase=0)
        keys=[kin._pose_key(j,Fraction(i,24)) for i in (1,9,17,23)]
        self.assertEqual(keys,[Fraction(11,128),Fraction(1,8),Fraction(1,8),Fraction(11,128)])
        self.assertNotEqual(keys[0],kin._pose_key(j,Fraction(1,24)+Fraction(1,10**14)))

    def test_inverse_schedule_preserves_all_extrema_for_arbitrary_phase_and_both_edges(self):
        for cycles in (1,3,12):
            for phase in (-1.,-.99999,-.375,-.125,0,.125,.2,.25,.375,.996,1.):
                j=joint(cycles=cycles,phase=phase)
                times=kin.sample_times(motion(j,samples=4*cycles+1))
                actual=[kin._clock(j,t*cycles)+phase for t in times]
                for half in range(-2,2*cycles+3):
                    if 0<=half/2-phase<=cycles:
                        self.assertLess(min(abs(x-half/2) for x in actual),1e-12)
                self.assertIn(1/(8*cycles),times)
                self.assertIn(float(1-Fraction(1,8*cycles)),times)

    def test_reloaded_step_collision_only_at_warped_extremum_and_motion_lock(self):
        with TemporaryDirectory() as tmp:
            stage=Path(tmp)
            self.check_step(stage)

    def check_step(self,stage):
        j=joint(kind="slide",axis=[1,0,0],range=[0,20],phase=-.125,cycles=1)
        spec=motion(j,samples=5)
        target=stage/"assembly.step"
        cq.exporters.export(cq.Compound.makeCompound([
            cq.Solid.makeBox(.04,1,1,(0,0,0)),cq.Solid.makeBox(.04,1,1,(.01,0,0))]),str(target))
        a,b=sorted(cq.importers.importStep(str(target)).solids().vals(),key=lambda s:s.Center().x)
        report=kin.review(stage,spec,dict(arm=a,base=b),cq)
        peak=next(r for r in report["worst"] if r["id"]=="travel")
        self.assertAlmostEqual(peak["volume_mm3"],.03,places=7)
        self.assertGreater(peak["fraction"],.125)
        self.assertLess(peak["fraction"],.25)
        self.assertAlmostEqual(kin.value(j,peak["fraction"]),0,places=10)
        self.assertGreater(kin.value(j,.125),.25)
        data=dict(motion=report,design=dict(motion=spec))
        lock._trajectory(data,stage)
        # Dropping an intervening sample can still leave more than 5 frames.
        report["timeline"]=[r for r in report["timeline"] if r["fraction"]!=peak["fraction"]]
        with self.assertRaises(ValueError):
            lock._trajectory(data,stage)
        return report

    def test_motion_lock_detects_new_or_removed_timing_even_when_grid_values_agree(self):
        smooth=motion(joint())
        old=deepcopy(smooth)
        del old["joints"][0]["time_law"]
        for a,b in ((old,smooth),(smooth,old)):
            self.assertTrue(lock._compare(a,b)[0])
        equivalent=motion(joint(phase=-.25,range=[30,-30]))
        self.assertEqual(lock._compare(smooth,equivalent),([],[]))

    def test_preview_requires_clock_agreement_in_joint_channel_and_virtual_trace(self):
        j=joint()
        spec=motion(j)
        link={k:j[k] for k in ("parts","cycles","phase","law","kind","time_law")}
        link.update(timing="pass",motion_period_s=3,range_deg=j["range"])
        row=dict(joint=0,sine_phase=.25,kind="servo",pin=1,drive=["servo",1000,1200,1800],
                 joint_evidence=link,time_law="rest_ends")
        trace=dict(pin=1,start_us=1500,home_us=1500,stopped=True,time_law="rest_ends")
        source=sha256(b"program").hexdigest()
        assembly=sha256(b"assembly").hexdigest()
        evidence=dict(channels=[trace],button_pin=2,cycles=3,period_ms=1000,motion_ms=3000,home_ms=300,
                      status="pass",source_sha256=source)
        fw=dict(outputs=[row],virtual_io=evidence,enable=dict(mode="once_low",pin=2,cycles=3),
                motion_spec_sha256=digest(spec),motion_assembly_sha256=assembly,source_sha256=source)
        report=dict(design=dict(motion=spec),motion=dict(spec=spec,source_sha256=assembly),
                    systems=dict(firmware=fw))
        timing=lambda:cad_viewer.trigger_timing(report,assembly)
        self.assertEqual(timing()["time_law"],"rest_ends")
        records=(spec["joints"][0],row,link,trace)
        for record in records:
            del record["time_law"]
            fw["motion_spec_sha256"]=digest(spec)
            self.assertIsNone(timing())
            record["time_law"]="rest_ends"
            fw["motion_spec_sha256"]=digest(spec)
        for record in records:
            del record["time_law"]
        fw["motion_spec_sha256"]=digest(spec)
        self.assertNotIn("time_law",timing())
