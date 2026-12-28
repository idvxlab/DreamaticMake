"""Installed STEP dimensions are design hints, never vendor facts or permission to edit mates."""
from copy import deepcopy
from unittest import TestCase

from zhizao import m1_mounting as mounting, m2_mates


def face(diameter,y,*,internal=True,x=0,z=0,length=2):
    return dict(axis="y",diameter=diameter,length=length,internal=internal,center=[x,y,z])


def pair(a,b,da,db,*,holes=0):
    return dict(kind="hole_pattern" if holes else "shaft_fit",a=a,b=b,axis="y",
                diameter_a=da,diameter_b=db,count=holes or 1,value=0)


def report(mates,bodies):
    design=dict(parts=[dict(id=k,code="fixture") for k in bodies],mates=mates)
    data=dict(parts={k:dict(cylinders=v) for k,v in bodies.items()})
    return dict(design=design,measurements=data,checks=m2_mates.verify(design,data))


def panel():
    return report([pair("switch","cover",12,12.6),pair("switch","wall",12,12.6),pair("switch","nut",12,12.2)],
                  dict(switch=[face(12,0,internal=False,length=15),face(17,-9,internal=False)],
                       cover=[face(12.6,-5)],wall=[face(12.6,-2)],nut=[face(12.2,1)]))


def drive():
    return report([pair("motor","base",11.8,13),pair("motor","hub",4.8,4.9),
                   pair("motor","base",2.9,2.7,holes=2)],
                  dict(motor=[face(11.8,0,internal=False),face(4.8,2,internal=False),
                              face(2.9,5,x=1,z=2),face(2.9,9,x=4,z=6)],
                       base=[face(13,0),face(2.7,2,x=1,z=2),face(2.7,4,x=4,z=6)],
                       hub=[face(4.9,2)]))


def compare(data,slot,key="shaft_diameter",value=12):
    return mounting.compare(slot,{key:dict(mm=value,source="测试对照")},data,[])[0]


class MountingTargets(TestCase):
    def test_same_surface_through_three_peers_is_one_nonbinding_hint(self):
        data=panel()
        original=deepcopy(data)
        slot=dict(part="switch")
        row,=mounting.targets(slot,data)
        self.assertEqual((row["key"],row["mm"],row["axis"]),("shaft_diameter",12,"y"))
        self.assertEqual((row["peers"],row["mates"]),(["cover","wall","nut"],[0,1,2]))
        self.assertFalse(row["ambiguous"] or row["hard"])
        self.assertEqual(compare(data,slot)["status"],"pass")
        self.assertEqual(compare(data,slot,value=12.2)["status"],"fail")
        linked=dict(slot,feature_links=dict(shaft_diameter=dict(peer="nut",axis="y")))
        result=compare(data,linked)
        self.assertEqual((result["peer"],result["mate"],result["mates"]),("nut",2,[2,0,1]))
        bore,=mounting.targets(dict(part="nut"),data)
        self.assertEqual((bore["key"],bore["mm"]),("bore",12.2))
        self.assertEqual(data,original)

    def test_real_passes_are_required_even_when_a_link_names_only_one_plate(self):
        for change in ("missing","failed","duplicate","wrong_parts","offset","removed","no_reach","invalid","reversed",
                       "wrong_design","failed_solids"):
            with self.subTest(change=change):
                data=panel()
                checks=data["checks"]
                parts=data["measurements"]["parts"]
                if change=="missing":
                    checks.pop()
                if change=="failed":
                    checks[-1]["status"]="fail"
                if change=="duplicate":
                    checks.append(deepcopy(checks[-1]))
                if change=="wrong_parts":
                    checks[-1]["parts"]=["switch","wall"]
                if change=="offset":
                    parts["nut"]["cylinders"][0]["center"][0]=.1
                if change=="no_reach":
                    parts["nut"]["cylinders"][0]["center"][1]=20
                if change=="removed":
                    del parts["nut"]
                if change=="invalid":
                    parts["nut"]["cylinders"][0]["diameter"]=float("nan")
                if change=="reversed":
                    parts["nut"]["cylinders"][0]["internal"]=False
                if change=="wrong_design":
                    data["design"]["parts"].pop()
                if change=="failed_solids":
                    checks.append(dict(id="solids",status="fail"))
                slot=dict(part="switch",feature_links={"shaft_diameter":dict(peer="cover",axis="y")})
                self.assertEqual(mounting.targets(slot,data),[])
                self.assertEqual(compare(data,slot)["status"],"pending")

    def test_equal_diameter_on_two_disconnected_faces_is_not_a_unique_surface(self):
        data=panel()
        data["measurements"]["parts"]["switch"]["cylinders"].append(face(12,25,internal=False))
        self.assertEqual(mounting.targets(dict(part="switch"),data),[])
        self.assertEqual(compare(data,dict(part="switch"))["status"],"pending")

    def test_stepped_shaft_keeps_distinct_segments_and_never_selects_by_number(self):
        data=drive()
        slot=dict(part="motor")
        shafts=[r for r in mounting.targets(slot,data) if r["key"]=="shaft_diameter"]
        self.assertEqual([(r["mm"],r["peers"],r["ambiguous"]) for r in shafts],
                         [(11.8,["base"],True),(4.8,["hub"],True)])
        self.assertEqual(compare(data,slot,value=4.8)["status"],"pending")
        slot["feature_links"]={"shaft_diameter":dict(peer="hub",axis="y")}
        chosen,=[r for r in mounting.targets(slot,data) if r["key"]=="shaft_diameter"]
        self.assertFalse(chosen["ambiguous"])
        self.assertEqual((chosen["mm"],chosen["mates"]),(4.8,[1]))
        self.assertEqual(compare(data,slot,value=4.8)["status"],"pass")
        data["checks"][1]["status"]="fail"
        self.assertFalse(any(r["key"]=="shaft_diameter" for r in mounting.targets(slot,data)))
        self.assertEqual(compare(data,slot,value=4.8)["status"],"pending")

    def test_two_hole_centres_use_transverse_projection_and_own_side_only(self):
        data=drive()
        slot=dict(part="motor")
        targets={r["key"]:r for r in mounting.targets(slot,data)}
        self.assertEqual(targets["pitch"]["mm"],5)
        self.assertEqual(targets["hole_diameter"]["actual_mm"],[2.9,2.9])
        self.assertEqual(targets["pitch"]["mates"],[2])
        self.assertEqual(compare(data,slot,"pitch",5)["status"],"pass")
        self.assertEqual(compare(data,slot,"hole_diameter",2.7)["status"],"fail")
        # Even a saved pass cannot rescue a changed or incomplete peer.
        data["measurements"]["parts"]["base"]["cylinders"].pop()
        self.assertFalse(any(r["key"] in ("pitch","hole_diameter") for r in mounting.targets(slot,data)))

    def test_multiple_peers_of_same_two_holes_require_the_entire_group(self):
        data=drive()
        data["design"]["parts"].append(dict(id="plate",code="fixture"))
        data["design"]["mates"].append(pair("plate","motor",3.1,2.9,holes=2))
        data["measurements"]["parts"]["plate"]=dict(cylinders=[face(3.1,1,x=1,z=2),face(3.1,1,x=4,z=6)])
        data["checks"]=m2_mates.verify(data["design"],data["measurements"])
        slot=dict(part="motor")
        pitch,=[r for r in mounting.targets(slot,data) if r["key"]=="pitch"]
        self.assertEqual((pitch["mm"],pitch["mates"],pitch["peers"]),(5,[2,3],["base","plate"]))
        self.assertEqual(compare(data,slot,"pitch",5)["status"],"pass")
        data["checks"][-1]["status"]="pending"
        self.assertEqual(compare(data,slot,"pitch",5)["status"],"pending")

    def test_no_pair_pitch_from_a_larger_pattern_or_partial_plan(self):
        data=report([pair("a","b",2,3,holes=3)],
                    dict(a=[face(2,0,x=i) for i in range(3)],b=[face(3,5,x=i) for i in range(3)]))
        self.assertEqual([r["key"] for r in mounting.targets(dict(part="a"),data)],["hole_diameter"])
        self.assertEqual(mounting.targets(dict(part="a"),dict(design=data["design"],checks=data["checks"])),[])

    def test_shared_surface_readback_does_not_authorize_multi_mate_edits(self):
        design=panel()["design"]
        proposed=[dict(m,diameter_a=11.9) for m in design["mates"]]
        refs={"switch":dict(features={"shaft_diameter":dict(mm=11.9)})}
        baseline=mounting.revised_baseline(design,proposed,refs,dict(slots=[dict(part="switch")]))
        self.assertEqual(baseline,design)
