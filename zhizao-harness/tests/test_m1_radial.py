"""An explicit request may adjust one scoped pair in an immutable offline release."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from test_m1_located import mounted
from zhizao import m1, m1_radial as radial, m2_interfaces
from zhizao.m1_store import Store


class Literal(TestCase):
    def edits(self,source):
        return radial._literals(source,dict(old_mm=4,new_mm=4.4))

    def test_only_single_numeric_token_in_a_supported_argument(self):
        for arg in ("circle(2)","circle(radius=2)","cylinder(4,2)","cylinder(4,radius=2)","hole(diameter=4)","hole(4)"):
            code='result=cq.Workplane("XY").'+arg+' # 2'
            new,=self.edits(code)
            self.assertEqual(new,code.replace("2)","2.2)") if "2)" in arg else code.replace("4)","4.4)"))
        source='r=2 # 2\nresult=cq.Workplane("XY").circle(r).extrude(2)'
        self.assertEqual(self.edits(source),[source.replace("r=2","r=2.2")])

    def test_never_guess_shared_expression_or_an_external_asset(self):
        for code in ('r=2\nresult=cq.Workplane().circle(r).extrude(r)',
                     'r=2\nr=2\nresult=cq.Workplane().circle(r).extrude(3)',
                     'result=cq.Workplane().circle(1+1).extrude(2)',
                     'result=cq.Workplane().circle(2.01).extrude(2)', 'asset:catalog', 'form:test'):
            self.assertEqual(self.edits(code),[])
        with self.assertRaises(ValueError):
            self.edits('import os\nresult=cq.Workplane().circle(2)')

    def test_same_diameter_two_holes_are_disambiguated_by_actual_step_difference(self):
        import cadquery as cq
        code=('p=cq.Workplane("XY").box(30,15,4)\n'
              'p=p.cut(cq.Workplane("XY",origin=(0,0,-3)).center(-7,0).circle(2).extrude(6))\n'
              'result=p.cut(cq.Workplane("XY",origin=(0,0,-3)).center(7,0).circle(2).extrude(6))')
        spec=dict(old_mm=4,new_mm=4.4,axis="z",center=[7,0,0],length=4,part="plate",internal=True,band=False)
        target=dict(spec=spec,codes=self.edits(code),offset=[0]*3,rotation=[0]*3)
        with TemporaryDirectory() as d:
            cq.exporters.export(radial.geometry._evaluate(code,cq),str(Path(d)/"plate.step"))
            index,=radial._run(Path(d),[target])
            self.assertIn("center(7,0).circle(2.2)",target["codes"][index])
            target["codes"]=[target["codes"][index]]*2
            with self.assertRaisesRegex(ValueError,"没有唯一"):
                radial._run(Path(d),[target])
            # A bilateral sweep can leave two independent axial faces. Never
            # accept a full-depth edit based on a single shorter face.
            split=code.replace(",origin=(0,0,-3)","").replace("extrude(6)","extrude(5,both=True)")
            cq.exporters.export(radial.geometry._evaluate(split,cq),str(Path(d)/"plate.step"))
            target.update(codes=self.edits(split),spec=dict(spec,center=[7,0,1],length=2))
            with self.assertRaisesRegex(ValueError,"没有唯一"):
                radial._run(Path(d),[target])


class Preview(TestCase):
    def setUp(self):
        self.store=Store(Path(self.enterContext(TemporaryDirectory()))/"qa")
        state=self.store.read()
        stage=self.store.stage()
        data=self.active=mounted()
        data["integration"].update(layout=dict(slots=[dict(part="motor")]),bill_hash="bill")
        data.update(trial=dict(available=True),facts=state["facts"])
        for part in data["design"]["parts"]:
            part["code"]='result=cq.Workplane().circle('+("5.9" if part["id"]=="motor" else "6.5")+').extrude(2)'
        (stage/"engineering.json").write_text(json.dumps(data),encoding="utf8")
        self.store.publish(state,stage,0)
        self.state=self.store.read()
        self.state["purchase"]=dict(revision=1)
        self.values=dict(part="motor",operator="private",text="两段轴",previous="",readings={},
                         release=self.state["history"][-1]["sha256"],
                         locations=[dict(key="shaft_diameter",peer=p,axis="y",value=v)
                                    for p,v in (("base","12.00"),("hub","4.800"))])
        self.pin=m2_interfaces.measure(self.store,self.values,1)["interface"]
        self.request=json.dumps(dict(part="motor",binding=self.pin["binding"],release=self.values["release"]))
        self.enterContext(patch.object(radial.m2_order,"can_reissue",return_value=True))

    def offer(self):
        return radial.offer(self.store,self.state,self.active)

    def test_single_dynamic_change_preserves_independent_mate_and_immutable_source(self):
        before=deepcopy(self.active)
        plan=radial.require(self.store,self.state,self.active,self.request)
        self.assertEqual(plan,self.offer())
        self.assertEqual((plan["measured_mm"],plan["printed_target_mm"]),(12,13.2))
        self.state["work"]=dict(fit_preview=plan,decision_pins={"motor":self.pin},order_id="order")
        with patch.object(radial.m2_order,"identity",return_value="order"):
            draft=radial.revise(self.store,self.state,self.active)
        self.assertEqual(before,self.active)
        self.assertEqual(draft["mates"][1:],before["design"]["mates"][1:])
        self.assertEqual(draft["mates"][0],dict(before["design"]["mates"][0],diameter_a=12,diameter_b=13.2))
        self.assertIn("circle(6.0)",draft["parts"][0]["code"])
        self.assertIn("circle(6.6)",draft["parts"][1]["code"])
        self.assertEqual(draft["parts"][2],before["design"]["parts"][2])
        self.assertIsNone(self.offer())

    def test_missing_receipt_untrusted_parameters_and_wrong_scope_cannot_start(self):
        self.assertTrue(self.offer())
        for bad in (dict(release="0"*64),dict(part="hub"),dict(binding="a"*32),dict(code="bad"),dict(new_mm=14)):
            with self.assertRaisesRegex(ValueError,"刷新"):
                radial.require(self.store,self.state,self.active,json.dumps({**json.loads(self.request),**bad}))
        path=self.store.meta/"binding-history"/(self.pin["binding"]+".json")
        receipt=json.loads(path.read_bytes())
        receipt["measurement"]["revision"]=0
        path.write_text(json.dumps(receipt),encoding="utf8")
        self.assertIsNone(self.offer())
        path.unlink()
        self.assertIsNone(self.offer())

    def test_live_receipt_replacement_invalidates_prior_offer_and_two_changes_need_planning(self):
        old=self.offer()
        self.assertTrue(old)
        self.values["locations"][1]["value"]="4.85"
        m2_interfaces.measure(self.store,dict(self.values,previous=self.pin["binding"]),1)
        self.assertIsNone(self.offer())
        with self.assertRaises(ValueError):
            radial.require(self.store,self.state,self.active,self.request)
        self.state["work"]=dict(fit_preview=old,decision_pins={"motor":self.pin})
        with self.assertRaisesRegex(ValueError,"依据已变化"):
            radial.revise(self.store,self.state,self.active)

    def test_wrong_project_active_job_changed_facts_and_nonprintable_peer_are_ineligible(self):
        self.assertTrue(self.offer())
        for update in (dict(project="other"),dict(facts=["new"]),dict(revision=2),dict(trial={}),
                       dict(design=dict(self.active["design"],systems={"prints":[]}))):
            self.assertIsNone(radial.offer(self.store,self.state,dict(self.active,**update)))
        self.state["purchase_job"]=dict(status="running")
        self.assertIsNone(self.offer())

    def test_resume_never_turns_preview_into_a_publish_or_planner_call(self):
        self.state["work"]=dict(status="waiting",fit_preview=self.offer())
        self.store.save(self.state)
        with self.assertRaisesRegex(ValueError,"预览仅执行一次"):
            m1.execute(self.store.base,"resume",planner=lambda *args:self.fail("planner called"))
        self.assertEqual(self.store.read(),self.state)
