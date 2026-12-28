"""A per-pair feature link must not certify a second cylindrical interface."""
from copy import deepcopy
from unittest import TestCase

from test_m1_mounting_targets import drive, panel, face, pair, report
from zhizao import m1_mounting as mounting, m2_fit


def link(pid="motor",peer="hub",axis="y",key="shaft_diameter"):
    return dict(part=pid,feature_links=mounting.links({key:dict(peer=peer,axis=axis)},pid))


def reference(value=4.8,key="shaft_diameter"):
    return {key:dict(mm=value,source="本件实测")}


class Coverage(TestCase):
    def test_the_selected_part_is_still_blocked_when_every_other_check_passes(self):
        data=drive()
        data["measurements"]["parts"]["motor"].update(local_size=[10,12,14],size=[10,12,14])
        slot=dict(link(),size=[10,12,14],mount="base")
        data["design"]["layout"]=dict(slots=[slot])
        item=dict(name="驱动件",part="motor",quantity="1个",specs=[dict(value="工作电压5V",basis="design")])
        url="https://item.taobao.com/item.htm?id=314"
        facts=dict(product_url=url,variant="A",voltage_V=5,length_mm=10,width_mm=12,height_mm=14,
                   pitch_mm=5,hole_diameter_mm=2.9,shaft_diameter_mm=4.8)
        pin=dict(kind="operator",source="操作者实测",version="v1",binding="pin",facts=facts)
        ctx=m2_fit.context(item,dict(items=[item],design=data["design"],checks=data["checks"],
                           interfaces={"motor":pin},readback=data["measurements"],requests=[]))
        choice=dict(url=url,title="驱动件",detail=dict(selected="A",options=["A"],version="a"*64,
                    verdict="candidate",fields=[],unknown=[]))
        result=m2_fit._assess(choice,ctx,[],False)
        self.assertEqual(result["status"],"blocked")
        self.assertTrue(all(c["status"]=="pass" for c in result["checks"] if c["hard"]))
        self.assertEqual(result["features"]["shaft_diameter"]["mm"],4.8)
        only,=result["gaps"]
        self.assertIn("11.8 mm",only)
        self.assertIn("base",only)
        self.assertNotIn("mounting_conflicts",result)

    def test_local_comparison_is_preserved_but_missing_other_surface_is_named(self):
        data=drive()
        for peer,value,missing,diameter in (("hub",4.8,"base",11.8),("base",11.8,"hub",4.8)):
            slot,features=link(peer=peer),reference(value)
            before=deepcopy((data,slot,features))
            existing=[]
            comparison,=mounting.compare(slot,features,data,existing)
            self.assertEqual((comparison["peer"],comparison["status"],existing),(peer,"pass",[]))
            gap,=mounting.coverage_gaps(slot,features,data)
            self.assertIn(missing,gap)
            self.assertIn(f"{diameter:g} mm",gap)
            self.assertIn("同款",gap)
            self.assertNotIn(peer,gap)
            self.assertEqual((data,slot,features),before)

    def test_one_shaft_through_multiple_plates_needs_one_reading(self):
        data=panel()
        for peer in ("cover","wall","nut"):
            slot=link("switch",peer)
            self.assertEqual(mounting.coverage_gaps(slot,reference(12),data),[])
            row,=mounting.compare(slot,reference(12),data,[])
            self.assertEqual(row["status"],"pass")
            self.assertEqual(len(row["mates"]),3)

    def test_other_section_grouping_survives_mate_order(self):
        data=drive()
        bodies={p:b["cylinders"] for p,b in data["measurements"]["parts"].items()}
        bodies["plate"]=[face(12.3,.4,length=.5)]
        mates=[*data["design"]["mates"],pair("motor","plate",11.8,12.3)]
        for order in (mates,mates[::-1]):
            current=report(order,bodies)
            gap,=mounting.coverage_gaps(link(),reference(),current)
            self.assertIn("plate",gap)
            self.assertIn("base",gap)
            self.assertEqual(gap.count("11.8"),1)
            other,=mounting.coverage_gaps(link(peer="plate"),reference(11.8),current)
            self.assertIn("4.8",other)
            self.assertNotIn("base",other)

    def test_unselected_missing_or_stale_receipt_cannot_disappear(self):
        for change in ("failed","removed","shift","bad_length"):
            data=drive()
            if change=="failed":
                data["checks"][0]["status"]="fail"
            elif change=="removed":
                data["checks"].pop(0)
            elif change=="shift":
                data["measurements"]["parts"]["base"]["cylinders"][0]["center"][0]=.3
            else:
                data["measurements"]["parts"]["base"]["cylinders"][0]["length"]=0
            gap,=mounting.coverage_gaps(link(),reference(),data)
            self.assertIn("完整配合证据",gap)
            self.assertNotIn("11.8",gap)

    def test_bore_coverage_groups_by_the_purchased_side(self):
        slot=link("sleeve","shaft",key="bore")
        parts=dict(sleeve=[face(6,0),face(5,2)],
                   shaft=[face(5.9,0,internal=False)],pin=[face(4.9,2,internal=False)])
        data=report([pair("shaft","sleeve",5.9,6),pair("pin","sleeve",4.9,5)],parts)
        gap,=mounting.coverage_gaps(slot,reference(6,"bore"),data)
        self.assertIn("pin",gap)
        self.assertIn("5 mm",gap)
        self.assertIn("配合内径",gap)

    def test_no_repeated_error_for_an_unlinked_ambiguous_measurement(self):
        data=drive()
        slot=dict(part="motor")
        pending=[]
        row,=mounting.compare(slot,reference(),data,pending)
        self.assertEqual(row["status"],"pending")
        self.assertEqual(len(pending),1)
        self.assertEqual(mounting.coverage_gaps(slot,reference(),data),[])
        self.assertEqual(mounting.coverage_gaps(link(),{},data),[])
