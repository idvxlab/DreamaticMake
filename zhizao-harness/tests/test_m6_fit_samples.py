"""A real pilot-hole trial must stay tied to the source and out of the usable-part count."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import cadquery as cq

from zhizao import m1_geometry, m6_fit_samples as fit, m6_print, m6_trial, m6_workshop
from zhizao.m6_types import file_hash


class PilotTests(TestCase):
    @classmethod
    def setUpClass(cls):
        temp=TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        stage=cls.stage=Path(temp.name)
        shell=cq.Solid.makeBox(52,42,14)
        cover=cq.Solid.makeBox(52,42,3,(0,0,14))
        for x in (12,40):
            shell=shell.cut(cq.Solid.makeCylinder(1,11,(x,20,4)))
            cover=cover.cut(cq.Solid.makeCylinder(1.5,5,(x,20,13)))
        a=cq.Assembly()
        a.add(shell,name="shell")
        a.add(cover,name="cover")
        a.export(str(stage/"assembly.step"))
        shell.exportStl(str(stage/"shell.stl"),relative=False)
        pattern=dict(kind="hole_pattern",a="shell",b="cover",axis="z",diameter_a=2,diameter_b=3,count=2)
        parts=[dict(id=key,offset=[0,0,0]) for key in ("shell","cover")]
        report=cls.report=dict(design=dict(parts=parts,mates=[pattern],systems={}),integration={"layout":{"slots":[]}},
            measurements=m1_geometry.inspect_step(stage/"assembly.step"),
            checks=[dict(id="mate/0/hole_pattern/shell/cover",status="pass")])
        outputs=m6_print.build(stage,[dict(part="shell",material="PLA",up="+X")],report,report["checks"],[])
        report["systems"]={"prints":outputs}
        fit.apply(stage,report)
        if not report.get("fit_samples",{}).get("rows"):
            raise AssertionError((outputs["shell"].get("slice_status"),report.get("fit_samples")))
        cls.book=dict(assembly_sha256=file_hash(stage/"assembly.step"),fit_samples=report["fit_samples"])

    def test_one_oriented_trial_for_two_equivalent_holes(self):
        rows=self.book["fit_samples"]["rows"]
        self.assertEqual(len(rows),1)
        row=rows[0]
        self.assertEqual((row["part"],row["material"],row["up"]),("shell","PLA","+X"))
        self.assertLess(row["estimates"]["filament_g"],self.report["systems"]["prints"]["shell"]["estimates"]["filament_g"])
        self.assertEqual(set(self.report["systems"]["prints"]),{"shell"})
        self.assertEqual(m6_workshop._bench(self.report)[0]["id"],"sample/01")
        output={}
        m6_trial._samples(self.stage,self.report,self.book,output.__setitem__)
        self.assertEqual(list(output),["samples/01/fit.stl"])
        self.assertEqual(file_hash(self.stage/row["file"]),row["stl_sha256"])

    def test_changed_interface_marks_only_affected_trials_and_rejects_forged_causes(self):
        data=self.book["fit_samples"]
        book=dict(self.book,tests=list(fit.bench_rows(data)))
        guide="\n".join(fit.guide(data))
        report=dict(self.report,impact=dict(procurement_recheck={"motor":dict(parts=["shell"])},
                      physical_review=[dict(review_targets={"switch":["shell"],"board":["elsewhere"]})]))
        with self.assertRaises(ValueError):
            m6_trial._sample_instructions(book,guide,report)
        book["tests"][0]["review_sources"]=["motor","switch"]
        m6_trial._sample_instructions(book,guide,report)
        for edit in (dict(review_sources=["switch"]),dict(review_sources=["board","motor","switch"]),
                     dict(status="pass"),dict(parts=["other"]),dict(criterion="沿用旧试验")):
            modified=deepcopy(book)
            modified["tests"][0].update(edit)
            with self.subTest(edit=edit),self.assertRaises(ValueError):
                m6_trial._sample_instructions(modified,guide,report)
        with self.assertRaises(ValueError):
            m6_trial._sample_instructions(book,guide+guide,report)

    def test_invalid_mate_ambiguous_readback_and_missing_budget(self):
        report=deepcopy(self.report)
        del report["fit_samples"]
        report["checks"][0]["status"]="pending"
        self.assertEqual(fit.select(report),[])
        report["checks"][0]["status"]="pass"
        with mock.patch.object(m1_geometry,"_run_worker",side_effect=TimeoutError):
            fit.apply(self.stage,report)
        self.assertEqual(report["fit_samples"]["status"],"pending")
        self.assertEqual(report["fit_samples"]["rows"],[])
        walls=report["measurements"]["parts"]["shell"]["cylinders"]
        walls.append(deepcopy(next(b for b in walls if b["internal"])))
        self.assertEqual(fit.select(report),[])

    def test_deny_mixed_part_profile_version_and_receipt(self):
        for key,value in (("assembly_sha256","stale"),("source_print_sha256","wrong"),("file","../fit.stl"),
                          ("receipt","untrusted.json"),("number","../"),("stl_sha256","corrupt"),
                          ("material","ABS"),("up","-X"),("bands",[]),("receipt_sha256","changed")):
            with self.subTest(field=key):
                report=deepcopy(self.report)
                samples=report["fit_samples"]
                samples["rows"][0][key]=value
                with self.assertRaises(ValueError):
                    m6_trial._samples(self.stage,report,{**self.book,"fit_samples":samples},
                                      lambda *_:self.fail("exported unverified sample"))
