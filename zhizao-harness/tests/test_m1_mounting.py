"""A matching outer box does not prove a part's interfaces fit."""
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from zhizao import m1_integration as integration, m1_mounting as mounting, m2_fit, m2_interfaces, m2_mates
from zhizao.m1_store import Store


def bore(x,y,z,d,internal=True):
    return dict(center=[x,y,z],axis="y",diameter=d,length=2,internal=internal)


def mate(a,b,da,db,kind="shaft_fit"):
    return dict(a=a,b=b,kind=kind,count=2 if kind=="hole_pattern" else 1,axis="y",
                diameter_a=da,diameter_b=db,value=0)


def assembly():
    mates=[mate("drive","base",3,2.6,"hole_pattern"),mate("drive","base",9,9.6),mate("drive","hub",5,5.1)]
    part=dict(cylinders=[bore(1,8,0,3),bore(4,12,4,3),bore(2,9,2,9,False),bore(2,8,2,5,False)])
    checks=[dict(id=f"mate/{i}/{m['kind']}/{m['a']}/{m['b']}",status="pass") for i,m in enumerate(mates)]
    return dict(design=dict(mates=mates,systems=dict(prints=[dict(part="hub")])),
                measurements=dict(parts={"drive":part}),checks=checks)


class Placement(TestCase):
    def setUp(self):
        self.slot=dict(part="drive")
        self.report=assembly()
        self.gaps=[]

    def test_two_aligned_holes_on_different_depths_must_match_pitch(self):
        fields={k:dict(source="图纸",mm=v) for k,v in dict(pitch=5,hole_diameter=3).items()}
        rows=mounting.compare(self.slot,fields,self.report,self.gaps)
        self.assertEqual([r["actual_mm"] for r in rows],[[5],[3,3]])
        self.assertFalse(self.gaps)
        fields["pitch"]["mm"]=6
        row=mounting.compare(self.slot,fields,self.report,self.gaps)[0]
        self.assertEqual(row["status"],"fail")
        self.assertIn("STEP",self.gaps[0])

    def test_no_inference_from_nearest_diameter_or_failed_pair(self):
        ref={"shaft_diameter":dict(source="图纸",mm=5)}
        self.assertEqual(mounting.compare(self.slot,ref,self.report,self.gaps)[0]["status"],"pending")
        self.slot["feature_links"]=mounting.links({"shaft_diameter":{"axis":"y","peer":"hub"}},"drive")
        self.assertEqual(mounting.compare(self.slot,ref,self.report,[])[0]["status"],"pass")
        self.report["checks"][2]["status"]="fail"
        self.assertEqual(mounting.compare(self.slot,ref,self.report,[])[0]["status"],"pending")

    def test_no_partial_holes_or_generalization_to_rectangle(self):
        ref={"pitch":dict(source="图纸",mm=5)}
        self.report["design"]["mates"][0]["count"]=4
        self.assertEqual(mounting.compare(self.slot,ref,self.report,self.gaps)[0]["status"],"pending")
        for raw in (dict(pitch={"peer":"drive","axis":"x"}),dict(shaft={"peer":"gear","axis":"z"}),
                    dict(pitch={"peer":"gear","axis":"u"})):
            with self.assertRaises(ValueError):
                mounting.links(raw,"drive")

    def test_recorded_shaft_change_preserves_printed_bore_clearance(self):
        prior=self.report["design"]
        self.slot["feature_links"]={"shaft_diameter":dict(peer="hub",axis="y")}
        next_mates=deepcopy(prior["mates"])
        pair=next_mates[2]
        pair.update(diameter_a=5.2,diameter_b=5.3)
        refs=dict(drive=dict(features={"shaft_diameter":dict(mm=5.2)}))
        def baseline():
            return mounting.revised_baseline(prior,next_mates,refs,dict(slots=[self.slot]))
        self.assertEqual(baseline()["mates"],next_mates)
        self.assertEqual(prior["mates"][2]["diameter_a"],5)
        for key,altered in (("diameter_b",5.5),("diameter_a",5.3),("count",2),("axis","z")):
            old=pair[key]
            pair[key]=altered
            self.assertEqual(baseline(),prior)
            pair[key]=old

    def test_variant_binding_and_evidence_scope(self):
        choice={"url":"https://item.taobao.com/item.htm?id=42",
                "detail":{"selected":"A","options":["A","B"],"version":"receipt","fields":[]}}
        measurement=dict(kind="operator",version="v1",binding="b",source="操作者实测",
                         facts=dict(product_url=choice["url"],variant="A",mounting_hole_pitch_cm=2.8))
        ctx=dict(interface=measurement,requirements=[])
        result=m2_fit._assess(choice,ctx,[],False)
        self.assertEqual(result["features"]["pitch"]["mm"],28)
        self.assertEqual(result["features"]["pitch"]["version"],"v1")
        choice["detail"]["fields"]=[dict(name="安装孔距",value=29,unit="mm",variant="A",source="参数表")]
        self.assertNotIn("features",m2_fit._assess(choice,ctx,[],False))
        choice["detail"].update(selected="B")
        self.assertNotIn("features",m2_fit._assess(choice,ctx,[],False))
        choice["detail"].update(selected="A",fields=[],stale=True)
        self.assertNotIn("features",m2_fit._assess(choice,ctx,[],False))

    def test_feature_only_revision_preserves_unmeasured_axes(self):
        w=dict(layout=dict(slots=[self.slot]),integration=dict(slots=[dict(part="drive",local_mm=[20,30,18])]),
               decision_pins=dict(drive=dict(kind="operator",scope="件 A",binding="p1",version="v1",
                                      facts=dict(pitch_mm=29),source="操作者实测")))
        ref=integration.sizing(w)["drive"]
        self.assertEqual(ref["dimensions"],{})
        self.assertNotIn("scope",ref)
        self.assertEqual(integration.resize_targets(w),{"drive":[20,30,18]})
        w["integration"]["slots"][0].update(reference=ref,mounting=[dict(key="pitch",status="pass")])
        self.assertEqual(integration.resize_targets(w),{})
        w["decision_pins"]["drive"]["facts"]["pitch_mm"]=28
        self.assertEqual(integration.resize_targets(w),{"drive":[20,30,18]})


class WorkbenchReading(TestCase):
    def setUp(self):
        self.store=Store(Path(self.enterContext(TemporaryDirectory()))/"qa")
        state=self.store.read()
        stage=self.store.stage()
        report=dict(revision=1,project="qa",design={"parts":[dict(id="drive",name="执行器",code="ref")]},
                    integration=dict(slots=[dict(part="drive")]))
        (stage/"engineering.json").write_text(json.dumps(report))
        self.store.publish(state,stage,0)
        self.data=dict(part="drive",operator="试验者",release=state["history"][0]["sha256"],
                       readings=dict(pitch="29.000"),text="第一组\n两处中心",previous="")

    def test_keep_original_precision_and_release_without_publication(self):
        state=self.store.read()
        pin=m2_interfaces.measure(self.store,self.data,1)["interface"]
        self.assertEqual(json.loads(pin["scope"])["readings"],{"pitch":"29.000"})
        self.assertNotIn(self.data["operator"],json.dumps(pin,ensure_ascii=False))
        log=json.loads((self.store.meta/"binding-history"/(pin["binding"]+".json")).read_bytes())
        self.assertEqual(log["measurement"]["operator"],"试验者")
        self.assertEqual(log["measurement"]["text"],self.data["text"])
        self.assertEqual(log["measurement"]["release"],self.data["release"])
        self.assertEqual(pin["facts"],{"pitch_mm":29})
        self.assertEqual(self.store.read(),state)
        with self.assertRaises(ValueError):
            m2_interfaces.measure(self.store,self.data,1)
        with self.assertRaises(ValueError):
            m2_interfaces.measure(self.store,{**self.data,"previous":pin["binding"],"readings":{"height":"2"}},1)
        self.assertTrue(self.store.verify(state)["ok"])

    def test_unknown_part_forged_release_injected_units_and_bad_numbers_rejected(self):
        for change in (dict(part="unrelated"),dict(release="bad"),dict(operator=""),dict(readings={}),
                       dict(readings={"pitch":"-1"}),dict(readings={"pitch":"NaN"}),dict(readings={"pitch":"28mm"}),
                       dict(readings={"variant":"9"}),dict(readings={"length":17})):
            with self.subTest(key=change),self.assertRaises(ValueError):
                m2_interfaces.measure(self.store,{**self.data,**change},1)
        self.assertFalse(m2_interfaces.pins(self.store))
