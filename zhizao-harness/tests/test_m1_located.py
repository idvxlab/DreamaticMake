"""Scoped readings must never turn a second mating surface into an assumption."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from test_m1_mounting_targets import drive, panel, report, face, pair
from zhizao import m1,m1_located as loc,m1_mounting as mounting,m1_integration as integration
from zhizao import m2_interfaces as interfaces,m2_fit as fit,m2_mates,m2_variant_review
from zhizao import m1_completion
from zhizao.m1_store import Store


def mounted():
    data=drive()
    data.update(project="qa",revision=1)
    for p in data["design"]["parts"]:
        p.update(name=p["id"],offset=[0,0,0])
    data["design"]["systems"]=dict(prints=[dict(part="base")])
    data["integration"]=dict(slots=[dict(part="motor",fit_references=[dict(key="shaft_diameter",mm=4.8)])])
    data["measurements"]["parts"]["motor"].update(size=[10,12,14],local_size=[10,12,14])
    return data


def reading(peer,mm):
    return dict(key="shaft_diameter",axis="y",peer=peer,mm=mm)


def pin(entries):
    return dict(kind="operator",binding="pin",version="doc",source="操作者实测",scope="fixture",
                facts=dict(mounting_locations=entries))


def work(entries):
    return dict(project="qa",revision=1,layout=dict(slots=[dict(part="motor")]),
                integration=dict(slots=[dict(part="motor",local_mm=[10,12,14])]),decision_pins={"motor":pin(entries)})


def check_offer(entries,extra=None,variant="A"):
    data=mounted()
    data["design"]["layout"]=dict(slots=[dict(part="motor",size=[10,12,14],mount="base")])
    url="https://item.taobao.com/item.htm?id=314"
    measured=pin(entries)
    measured["facts"].update(product_url=url,variant=variant,voltage_V=5,length_mm=10,width_mm=12,height_mm=14,
                             pitch_mm=5,hole_diameter_mm=2.9)
    measured["facts"].update(extra or {})
    item=dict(name="驱动件",part="motor",quantity="1个",specs=[dict(value="工作电压5V",basis="design")])
    ctx=fit.context(item,dict(items=[item],design=data["design"],checks=data["checks"],
                    readback=data["measurements"],interfaces={"motor":measured},requests=[]))
    detail=dict(selected="A",options=["A"],version="a"*64,verdict="candidate",fields=[],unknown=[])
    choice=dict(url=url,title="驱动件",detail=detail)
    return fit._assess(choice,ctx,[],False),ctx


class ReadingForm(TestCase):
    def setUp(self):
        self.store=Store(Path(self.enterContext(TemporaryDirectory()))/"qa")
        state=self.store.read()
        stage=self.store.stage()
        (stage/"engineering.json").write_text(json.dumps(mounted()),encoding="utf8")
        self.store.publish(state,stage,0)
        self.rows=[dict(key="shaft_diameter",axis="y",peer=p,value=v) for p,v in (("hub","4.800"),("base","11.80"))]
        self.data=dict(part="motor",operator="operator-private",release=state["history"][0]["sha256"],
                       readings={},locations=self.rows,text="样件的两个轴段",previous="")

    def test_separate_readings_release_preserved_and_each_mandatory_on_replacement(self):
        state=self.store.read()
        result=interfaces.measure(self.store,self.data,1)["interface"]
        self.assertEqual(result["facts"]["mounting_locations"],[reading("base",11.8),reading("hub",4.8)])
        self.assertEqual(json.loads(result["scope"])["locations"],self.rows)
        self.assertNotIn("operator-private",str(result))
        self.assertEqual(self.store.read(),state)
        self.assertTrue(self.store.verify(state)["ok"])
        for replacements in ([],self.rows[:1],self.rows[1:]):
            with self.assertRaises(ValueError):
                interfaces.measure(self.store,dict(self.data,previous=result["binding"],locations=replacements),1)
        self.assertEqual(interfaces.pins(self.store)["motor"],result)
        update=interfaces.measure(self.store,dict(self.data,previous=result["binding"],locations=self.rows[::-1]),1)
        self.assertNotEqual(update["interface"]["binding"],result["binding"])

    def test_unknown_swapped_or_unbound_positions_do_not_change_state(self):
        for edit in (dict(peer="other"),dict(peer="motor"),dict(axis="x"),dict(axis="Q"),dict(key="bore"),
                     dict(value="3mm"),dict(value="0"),dict(value=True),dict(note="extra"),dict(key=None)):
            with self.subTest(edit=edit),self.assertRaises(ValueError):
                interfaces.measure(self.store,dict(self.data,locations=[dict(self.rows[0],**edit)]),1)
        for changes in (dict(readings={"shaft_diameter":"4.8"}),dict(locations=self.rows*2),dict(release="stale"),
                        dict(locations="input"),dict(locations=[{}])):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                interfaces.measure(self.store,dict(self.data,**changes),1)
        self.assertFalse(interfaces.pins(self.store))

    def test_legacy_display_projects_all_positions_without_touching_artifact(self):
        data=mounted()
        old=deepcopy(data)
        slot,=m1._engineering_view(data)["integration"]["slots"]
        axes=[r for r in slot["fit_references"] if r["key"]=="shaft_diameter"]
        self.assertEqual([(r["peers"],r["mm"]) for r in axes],[(["base"],11.8),(["hub"],4.8)])
        self.assertTrue(all(r["locatable"] for r in axes))
        self.assertEqual(old,data)

    def test_shared_physical_surface_is_not_two_readings(self):
        locations=[reading("cover",12),reading("wall",12)]
        with self.assertRaises(ValueError):
            loc.parse(locations,"switch",report=panel())
        self.assertEqual(len(loc.references("switch",panel())),1)

    def test_same_peer_and_axis_with_several_steps_requires_another_datum(self):
        data=report([pair("axle","sleeve",4,4.1),pair("axle","sleeve",5,5.1)],dict(
            axle=[face(4,0,internal=False),face(5,4,internal=False)],sleeve=[face(4.1,0),face(5.1,4)]))
        targets=loc.references("axle",data)
        self.assertEqual(len(targets),2)
        self.assertTrue(all(not r["locatable"] for r in targets))
        with self.assertRaises(ValueError):
            loc.parse([reading("sleeve",4)],"axle",report=data)


class LocatedReview(TestCase):
    def test_verified_receipt_controls_repair_and_regression_budget_per_target(self):
        w=work([reading("base",12),reading("hub",4.8)])
        data=mounted()
        w.update(draft=data["design"],attempt=1)
        ref=integration.sizing(w)["motor"]
        def assess(d,version="doc"):
            data["measurements"]["parts"]["motor"]["cylinders"][0]["diameter"]=d
            data["design"]["mates"][0]["diameter_a"]=d
            data["checks"]=m2_mates.verify(data["design"],data["measurements"])
            self.assertTrue(all(c["status"]=="pass" for c in data["checks"]))
            rows=loc.compare("motor",ref["locations"],data,[],[])
            tasks=loc.repair_tasks(dict(part="motor",reference=dict(ref,version=version),mounting=rows),[])
            return m1_completion.assess(w,dict(checks=data["checks"],integration=dict(design_tasks=tasks)))
        first=assess(11.8)
        self.assertEqual(first["state"],"repair")
        issue,=first["design_tasks"]
        self.assertEqual((issue["parts"],issue["metric"]["value"]),(["motor","base"],.2))
        self.assertIn(issue["id"],assess(11.9)["improved"])
        self.assertNotIn(issue["id"],assess(11.95,"replaced")["improved"])
        self.assertEqual(assess(12)["state"],"review")

    def test_matching_product_requires_all_surfaces_and_selected_offer(self):
        entries=[reading("base",11.8),reading("hub",4.8)]
        result,ctx=check_offer(entries)
        self.assertEqual(result["status"],"verified",result)
        self.assertEqual([r["peer"] for r in result["locations"]],["base","hub"])
        self.assertNotIn("shaft_diameter",result["features"])
        note=" ".join(m2_variant_review.reference(ctx))
        self.assertIn("11.8、4.8 mm",note)
        self.assertNotIn("base",note)
        partial,_=check_offer(entries[1:])
        self.assertEqual(partial["status"],"blocked")
        self.assertIn("base",partial["gaps"][0])
        for extra,variant in (({},"B"),({"product_url":"different"},"A"),({"shaft_diameter_mm":4.8},"A")):
            with self.subTest(variant=variant,extra=extra):
                stale,_=check_offer(entries,extra,variant)
                self.assertNotIn("locations",stale)
                self.assertNotEqual(stale["status"],"verified")

    def test_first_failure_is_not_masked_by_second_pass_or_reordered_mates(self):
        entries=[reading("base",12),reading("hub",4.8)]
        result,_=check_offer(entries)
        self.assertEqual(result["status"],"blocked")
        self.assertEqual([r["peer"] for r in result["mounting_conflicts"]],["base"])
        w=work(entries)
        slot=w["integration"]["slots"][0]
        slot["reference"]=prior=integration.sizing(w)["motor"]
        data=mounted()
        data["design"]["mates"].reverse()
        data["checks"]=m2_mates.verify(data["design"],data["measurements"])
        gaps=[]
        slot["mounting"]=loc.compare("motor",prior["locations"],data,gaps,[])
        self.assertEqual([r["status"] for r in slot["mounting"]],["fail","pass"])
        self.assertIn("base",gaps[0])
        self.assertEqual(integration.resize_targets(w),{"motor":[10,12,14]})

    def test_no_scalar_link_redirect_and_no_unproven_companion_resize(self):
        w=work([reading("base",12),reading("hub",5)])
        w["layout"]["slots"][0]["feature_links"]={"shaft_diameter":dict(peer="hub",axis="y")}
        refs=integration.sizing(w)
        data=mounted()
        printed,purchased=loc.plans(data,refs,w["layout"])
        self.assertEqual(printed["printed_target_mm"],13.2)
        self.assertNotIn("printed_target_mm",purchased)
        proposed=deepcopy(data["design"]["mates"])
        proposed[0].update(diameter_a=12,diameter_b=13.2)
        proposed[1].update(diameter_a=5,diameter_b=5.1)
        def result():
            return mounting.revised_baseline(data["design"],proposed,refs,w["layout"],report=data)["mates"]
        self.assertEqual(result()[0],proposed[0])
        self.assertEqual(result()[1],data["design"]["mates"][1])
        refs["motor"]["locations"][0]["binding"]="other"
        self.assertEqual(result(),data["design"]["mates"])

    def test_change_of_reach_length_or_unmeasured_diameter_requires_review(self):
        w=work([reading("base",12)])
        ref=integration.sizing(w)["motor"]
        data=mounted()
        for change in ("shorter","offset","reduced_overlap","diameter","missing","common_translation"):
            after=deepcopy(data)
            bodies=after["measurements"]["parts"]
            if change=="shorter":
                bodies["motor"]["cylinders"][1]["length"]=1.8
            if change=="offset":
                for part,i in (("motor",1),("hub",0)):
                    bodies[part]["cylinders"][i]["center"][0]+=.1
            if change=="reduced_overlap":
                bodies["hub"]["cylinders"][0]["center"][1]+=.2
            if change=="diameter":
                bodies["motor"]["cylinders"][1]["diameter"]=4.7
                after["design"]["mates"][1]["diameter_a"]=4.7
            if change=="missing":
                after["checks"].pop(1)
            if change=="common_translation":
                for part in after["design"]["parts"]:
                    part["offset"][2]+=4
                    for c in bodies[part["id"]]["cylinders"]:
                        c["center"][2]+=4
            gaps=[]
            loc.preserve(data,after,"motor",ref,gaps)
            self.assertEqual(bool(gaps),change!="common_translation",(change,gaps))
