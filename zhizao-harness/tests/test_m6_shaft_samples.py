"""The pilot is linked to both a real wall and its matching shaft."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import cadquery as cq

from zhizao import m1_geometry, m2_mates, m6_fit_samples as fit, m6_print, m6_trial, m6_workshop
from zhizao.m6_types import file_hash


class ShaftPilotTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        stage=cls.stage=Path(tmp.name)
        panel=cq.Solid.makeBox(55,44,3).cut(cq.Solid.makeCylinder(6.25,6,(24,20,-1)))
        switch=cq.Solid.makeCylinder(6,10,(24,20,-2))
        assembly=cq.Assembly()
        assembly.add(panel,name="panel")
        assembly.add(switch,name="switch")
        assembly.export(str(stage/"assembly.step"))
        panel.exportStl(str(stage/"panel.stl"),relative=False)
        parts=[dict(id=key,offset=[0,0,0],code="") for key in ("panel","switch")]
        mate=dict(kind="shaft_fit",a="switch",b="panel",axis="z",diameter_a=12,diameter_b=12.5,count=1,value=0)
        design=dict(parts=parts,mates=[mate],systems={})
        data=m1_geometry.inspect_step(stage/"assembly.step")
        report=cls.report=dict(design=design,measurements=data,checks=m2_mates.verify(design,data),
                               integration={"layout":{"slots":[]}})
        outputs=m6_print.build(stage,[dict(part="panel",material="PLA",up="+Z")],report,report["checks"],[])
        report["systems"]={"prints":outputs}
        fit.apply(stage,report)
        if not report.get("fit_samples",{}).get("rows"):
            raise AssertionError((report["checks"],report.get("fit_samples")))
        cls.book=dict(assembly_sha256=file_hash(stage/"assembly.step"),fit_samples=report["fit_samples"],
                      tests=m6_workshop._bench(report))

    def test_cheap_actual_bore_with_physical_counterpart(self):
        row,=self.book["fit_samples"]["rows"]
        self.assertEqual(row["shaft"],dict(part="switch",diameter=12))
        self.assertEqual(row["bands"][0]["diameter"],12.5)
        self.assertEqual(row["bands"][0]["length"],3)
        self.assertLess(row["estimates"]["filament_g"],self.report["systems"]["prints"]["panel"]["estimates"]["filament_g"])
        test=self.book["tests"][0]
        self.assertEqual((test["id"],test["parts"],test["status"]),("sample/01",["panel","switch"],"untested"))
        self.assertIn("先量实物外径",test["criterion"])
        output={}
        m6_trial._samples(self.stage,self.report,self.book,output.__setitem__)
        self.assertEqual(list(output),["samples/01/fit.stl"])

    def test_stale_and_ambiguous_cylinders_do_not_generate_trials(self):
        for mode in ("stale","band","duplicate","pending","unprinted","no_overlap"):
            with self.subTest(mode=mode):
                r=deepcopy(self.report)
                p=r["measurements"]["parts"]
                wall=p["panel"]["cylinders"][0]
                if mode=="stale":
                    wall["center"][0]+=2
                elif mode=="band":
                    p["panel"]["cylindrical_bands"]=p["panel"].pop("cylinders")
                    p["panel"]["cylinders"]=[]
                elif mode=="duplicate":
                    p["panel"]["cylinders"].append(deepcopy(wall))
                elif mode=="pending":
                    r["checks"][0]["status"]="pending"
                elif mode=="unprinted":
                    r["systems"]["prints"]={}
                else:
                    p["switch"]["cylinders"][0]["center"][2]+=30
                self.assertEqual(fit.select(r),[])

    def test_pack_detects_mismatched_shaft_or_guide(self):
        for peer in (None,dict(part="wrong",diameter=12),dict(part="switch",diameter=11)):
            r=deepcopy(self.report)
            samples=r["fit_samples"]
            samples["rows"][0]["shaft"]=peer
            with self.assertRaises(ValueError):
                m6_trial._samples(self.stage,r,{**self.book,"fit_samples":samples},lambda *_:self.fail())
        guide="\n".join(fit.guide(self.book["fit_samples"]))
        m6_trial._sample_instructions(self.book,guide)
        m6_trial._sample_instructions(self.book,guide.replace("\n","\r\n"))
        with self.assertRaises(ValueError):
            m6_trial._sample_instructions(self.book,guide.replace("switch","other"))
        for key,value in (("parts",["panel"]),("status","pass"),("criterion","ok")):
            book=deepcopy(self.book)
            book["tests"][0][key]=value
            with self.assertRaises(ValueError):
                m6_trial._sample_instructions(book,guide)
