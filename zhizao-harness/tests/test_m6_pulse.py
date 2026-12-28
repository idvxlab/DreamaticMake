from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from importlib.util import find_spec

from zhizao import kinematics, m1_completion, m1_rules, m2_mates, m6_make_buy, m6_systems, m6_virtual_io


def candidate():
    spec = {
        "components":[dict(part="psu",role="supply",name="电源",v=5,a=2),
                      dict(part="logic",role="controller",name="控制板",v=5,a=.1,logic_v=3.3),
                      dict(part="driver",role="driver",name="驱动板",min_v=3,max_v=12,a=.02,logic_v=3.3),
                      dict(part="coil",role="actuator",name="线圈",v=5,a=1.1)],
        "low_side":[dict(driver="driver",load="coil",max_a=1.5,flyback=True)],
        "wires":[["psu.pos","logic.pos"],["psu.neg","logic.neg"],["psu.pos","driver.pos"],
                 ["psu.neg","driver.neg"],["driver.out_pos","coil.pos"],["driver.out_neg","coil.neg"]],
        "control":dict(controller="logic",available_pins=[4,5],
                       outputs=[dict(part="driver",port="IN",pin=4,kind="pulse",period_ms=2000,pulse_ms=100,joint=0)],
                       enable=dict(part="reed",port="NO",pin=5,mode="once_low",dry_contact=True,cycles=1)),
    }
    parts=[dict(id="rod",name="带帽杆",code=""),dict(id="lever",name="摆杆",code="")]
    motion=kinematics.normalize(dict(period_s=2,samples=9,joints=[
        dict(kind="slide",axis=[0,0,1],range=[0,3],parts=["rod"]),
        dict(kind="rotate",axis=[0,-1,0],origin=[0,0,0],range=[0,10],parts=["lever"])],
        contacts=[dict(driver="rod",follower="lever",max_gap_mm=.1)]),parts)
    return dict(revision=1,project="unit",checks=[],measurements=dict(parts={}),
                design=dict(systems=spec,parts=parts,motion=motion,rules=[],mates=[]))


class Pulse(TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.stage=Path(folder.name)
        self.report=candidate()
        self.spec=self.report["design"]["systems"]
        self.out=self.spec["control"]["outputs"][0]

    def run_spec(self):
        return m6_systems.apply(self.stage,self.report)

    def test_switching_and_sensor(self):
        result=self.run_spec()
        fw=result["firmware"]
        self.assertTrue(fw["generated"],result["checks"])
        self.assertEqual(fw["outputs"][0]["joint_evidence"]["range_mm"],[0,3])
        self.assertEqual(fw["virtual_io"]["status"],"pass",fw["virtual_io"])
        self.assertEqual([r["bursts"] for r in fw["virtual_io"]["stages"]],[0,0,1,0,1,1])
        self.assertEqual(fw["virtual_io"]["physical_status"],"pending")
        self.assertAlmostEqual(result["circuit"]["summary"]["required_capacity_a"],1.22)
        self.assertEqual(result["circuit"]["wires"][-1]["from"],"driver.out_neg")
        self.assertIn(["reed.NO","logic.GPIO5"],fw["signals"])
        self.assertNotIn("起点指令保持",(self.stage/"build-guide.md").read_text(encoding="utf8"))
        source=(self.stage/"main.py").read_bytes()
        self.assertEqual(m6_virtual_io.evaluate(fw,source),fw["virtual_io"])
        tamper=source.replace(b"elapsed < 100",b"elapsed < 1900")
        fw["source_sha256"]=sha256(tamper).hexdigest()
        self.assertEqual(m6_virtual_io.evaluate(fw,tamper)["status"],"fail")

    def test_no_reversed_bypassed_or_undersized_branch(self):
        self.spec["wires"][-1][0]="psu.neg"
        with self.assertRaisesRegex(ValueError,"独占"):
            self.run_spec()
        self.spec["wires"][-1][0]="driver.out_neg"
        self.spec["low_side"][0]["max_a"]=1.0
        self.assertFalse(self.run_spec()["firmware"]["generated"])

    def test_incorrect_window_and_gate_are_rejected(self):
        self.out["period_ms"]=2010
        self.assertFalse(self.run_spec()["firmware"]["generated"])
        self.out["period_ms"]=2000
        self.out["pulse_ms"]=1980
        with self.assertRaises(ValueError):
            self.run_spec()
        self.out["pulse_ms"]=100
        self.spec["control"]["enable"]["cycles"]=2
        with self.assertRaises(ValueError):
            self.run_spec()

    def test_contacts_must_span_groups(self):
        design=self.report["design"]
        design["motion"]["contacts"][0]["follower"]="rod"
        with self.assertRaisesRegex(ValueError,"运动组"):
            kinematics.normalize(design["motion"],design["parts"])

    def test_repair_must_keep_contact(self):
        from copy import deepcopy
        base=self.report["design"]
        after=deepcopy(base)
        after["motion"]["contacts"][0]["max_gap_mm"]=1.0
        with self.assertRaisesRegex(ValueError,"随动接触"):
            m1_completion.protect_repair(base,after)
        del after["motion"]["contacts"]
        with self.assertRaisesRegex(ValueError,"随动接触"):
            m1_completion.protect_repair(base,after)

    def test_one_pin_must_engage_every_separate_ear(self):
        mate=dict(kind="shaft_fit",axis="y",diameter_a=4,diameter_b=4.3,count=2)
        def valid(centers,length=20):
            pin=dict(internal=False,axis="y",diameter=4,length=length,center=[0,0,0])
            holes=[dict(internal=True,axis="y",diameter=4.3,length=5,center=c) for c in centers]
            return m2_mates._align(dict(cylinders=[pin]),dict(cylinders=holes),mate)[0]
        self.assertTrue(valid([[0,-7,0],[0,7,0]]))
        self.assertFalse(valid([[0,-7,0],[0,7,.1]]))
        self.assertFalse(valid([[0,-7,0],[0,7,0]],length=8))
        self.assertFalse(valid([[0,-7,0],[0,-7,0]]))
        self.assertFalse(valid([[0,7,0],[0,-7,0],[0,0,0]]))

    def test_explicit_max_gap_cannot_turn_into_minimum(self):
        parts=self.report["design"]["parts"]
        for request in ("容许示意间隙0.1mm以内","间隙不得超过 0.1 毫米","净距 ≤ 0.01 cm","最大间隙0.1mm"):
            self.assertEqual(m1_rules.gap_values(request),[])
            rules=m1_rules.normalize_rules(parts,[],[],request,1)
            self.assertEqual([(r["op"],r["value"]) for r in rules],[("max",.1)])
            self.assertEqual(m1_rules.normalize_rules(parts+[dict(id="base")],[],rules,request,1),rules)
        rules=m1_rules.normalize_rules(parts,[],[],"间隙至少0.1mm，间隙0.3mm以内",1)
        self.assertEqual([(r["op"],r["value"]) for r in rules],[("min",.1),("max",.3)])
        self.assertEqual(m1_rules.gap_values("实测间隙0.1mm以内","max"),[])

    @skipUnless(find_spec("cadquery"),"requires CAD environment")
    def test_make_buy_detects_bore_change_when_extents_are_unchanged(self):
        import cadquery as cq
        original=cq.Solid.makeBox(10,10,10)
        drilled=original.cut(cq.Solid.makeCylinder(1,10,(5,5,0)))
        first={"part":original,"base":original}
        self.assertEqual(m6_make_buy._comparison(first,first,"part")["changed"],[])
        second=dict(first,part=drilled)
        result=m6_make_buy._comparison(first,second,"part")
        self.assertEqual(result["changed"],["part"])
        self.assertAlmostEqual(result["symmetric_difference_mm3"]["part"],31.4159265359)

    @skipUnless(find_spec("cadquery"),"requires CAD environment")
    def test_gap_fails_without_intersection(self):
        import cadquery as cq
        part=cq.Solid.makeBox(2,2,2)
        world=dict(rod=part,lever=part.translate((0,0,10)))
        (self.stage/"assembly.step").write_bytes(b"fixture")
        result=kinematics.review(self.stage,self.report["design"]["motion"],world,cq)
        status={c["id"]:c["status"] for c in result["checks"]}
        self.assertEqual(status["motion/travel"],"pass")
        self.assertEqual(status["motion/contact0"],"fail")
        self.assertEqual(len(result["contacts"][0]["gap_mm"]),len(result["timeline"]))
