"""Offline lead-length checks against measured boxes and checked assembly steps."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from zhizao import kinematics, m6_systems, m6_wire_lengths
from zhizao.m6_types import file_hash


def box(x,z):
    return {"min":[x,0,z],"max":[x+5,5,z+5]}


def path(part,dz,*against):
    return {"part":part,"from":[0,0,dz],"against":list(against)}


def receipt(parts,moves,assembly_hash=None):
    paths=[dict(row,id=f"insert{i}",obstructed_by=[]) for i,row in enumerate(moves)]
    sequence=kinematics._assembly_order(parts,paths)
    sequence["paths"]=paths
    return {"source_sha256":assembly_hash,"spec":{"insertions":moves},
            "checks":[{"id":"motion/"+key,"status":"pass"} for key in
                      ["sequence",*[p["id"] for p in paths]]],
            "sequence":sequence}


def link(a,b,**kwargs):
    return {"from":a,"to":b,**kwargs}


class WireLengths(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.stage=Path(temp.name)
        assembly=self.stage/"assembly.step"
        assembly.write_bytes(b"isolated revision fixture")
        self.boxes={"cpu":box(0,0),"switch":box(0,30),"lid":box(0,31),
                    "terminal":box(0,10),"driver":box(20,0),"base":box(0,-10)}
        self.moves=[path("cpu",175,"base"),path("terminal",10,"base","cpu"),
                    path("switch",38,"lid"),path("lid",90,"base","cpu","terminal"),
                    path("switch",90,"base","cpu","terminal")]
        self.motion=receipt(list(self.boxes),self.moves,file_hash(assembly))
        self.spec={
            "components":[{"part":"external","name":"外电源","role":"supply","v":5,"a":1},
                          {"part":"cpu","role":"controller","v":5,"a":.1,"logic_v":3.3},
                          {"part":"driver","role":"actuator","v":5,"a":.3,"logic_v":3.3}],
            "wires":[["external.pos","cpu.pos"],["external.neg","cpu.neg"],
                     ["cpu.pos","driver.pos"],["cpu.neg","driver.neg"]],
            "control":{"controller":"cpu","available_pins":[7,8],
                       "outputs":[{"part":"driver","pin":8,"port":"sig","kind":"digital",
                                   "period_ms":600,"duty_pct":50}],
                       "enable":{"part":"switch","pin":7,"port":"NO","mode":"while_low","dry_contact":True}}}
        self.report={"revision":4,"project":"leads","checks":[],"motion":self.motion,
                     "measurements":{"parts":self.boxes},
                     "design":{"parts":[{"id":p,"name":p} for p in self.boxes],
                               "motion":deepcopy(self.motion["spec"]),"systems":self.spec}}

    def run_spec(self):
        result=m6_systems.apply(self.stage,self.report)
        self.assertEqual(json.loads((self.stage/"wiring.json").read_bytes())["wire_lengths"],
                         result["circuit"]["wire_lengths"])
        return result

    def test_preconnected_wires_only_compare_to_already_placed_parts(self):
        result=self.run_spec()
        rows=result["circuit"]["wire_lengths"]
        self.assertEqual(len(rows),7)
        self.assertEqual(rows[0]["status"],"missing_geometry")
        self.assertIsNone(rows[0]["closed_lower_bound_mm"])
        self.assertIsNone(rows[0]["prewired_lower_bound_mm"])
        self.assertEqual(rows[2]["closed_lower_bound_mm"],15)
        self.assertEqual(rows[4]["from"],"cpu.GPIO8")
        self.assertEqual(rows[4]["to"],"driver.sig")
        # The switch is not yet in place during the CPU insertion from +175.
        # The switch's +38 local move precedes, and does not add to, the +90 lid move.
        for row in rows[-2:]:
            self.assertEqual(row["closed_lower_bound_mm"],25)
            self.assertEqual(row["prewired_lower_bound_mm"],115)
            self.assertEqual(row["path"],"insert4")
            self.assertEqual(row["status"],"needs_length")
        self.assertIn("switch.NO → cpu.GPIO7",(self.stage/"build-guide.md").read_text(encoding="utf-8"))

    def test_explicit_intermediate_splits_only_that_edge(self):
        self.spec["wire_routes"]=[link("switch.COM","cpu.GND",via=["terminal"],segment_lengths_mm=[60,None])]
        result=self.run_spec()
        first,second=result["circuit"]["wire_lengths"][-2:]
        self.assertEqual((first["segment"],second["segment"],first["segments"]),(0,1,2))
        self.assertEqual((first["from"],first["to"]),("switch.COM","terminal"))
        self.assertEqual((second["from"],second["to"]),("terminal","cpu.GND"))
        self.assertEqual((first["closed_lower_bound_mm"],first["prewired_lower_bound_mm"]),(15,105))
        self.assertEqual((second["closed_lower_bound_mm"],second["prewired_lower_bound_mm"]),(5,15))
        self.assertEqual(first["status"],"prewire_short")
        self.assertEqual(second["status"],"needs_length")
        self.assertEqual(result["status"],"pending")
        self.assertTrue(result["firmware"]["generated"])
        self.assertEqual(result["circuit"]["wire_lengths"][-3]["to"],"cpu.GPIO7")

    def test_short_signal_or_power_lead_blocks_generation(self):
        for row in (link("switch.NO","cpu.GPIO7",length_mm=24),
                    link("cpu.pos","driver.pos",length_mm=14),
                    link("switch.COM","cpu.GND",via=["terminal"],segment_lengths_mm=[14,100])):
            with self.subTest(row=row):
                self.spec["wire_routes"]=[row]
                result=self.run_spec()
                self.assertEqual(result["status"],"fail")
                self.assertFalse(result["firmware"]["generated"])
                self.assertFalse((self.stage/"main.py").exists())
                self.assertTrue(any(r["status"]=="too_short" for r in result["circuit"]["wire_lengths"]))

    def test_common_translation_only_counts_relative_local_motion(self):
        moves=[path("switch",12,"cpu"),path("cpu",90,"base"),path("switch",90,"base")]
        report=deepcopy(self.report)
        report["motion"]=receipt(list(self.boxes),moves)
        rows=m6_wire_lengths.evaluate(report,{"wires":[]},[["switch.COM","cpu.GND"]],[],[])
        self.assertEqual(rows[0]["prewired_lower_bound_mm"],37)
        self.assertEqual(rows[0]["path"],"insert0")
        # Two independent moves of equal displacement are not a preassembly.
        report["motion"]=receipt(list(self.boxes),[path("cpu",90,"base"),path("switch",90,"base")])
        rows=m6_wire_lengths.evaluate(report,{"wires":[]},[["switch.COM","cpu.GND"]],[],[])
        self.assertEqual(rows[0]["prewired_lower_bound_mm"],115)

    def test_unknown_failed_or_unverified_path_does_not_create_a_preconnect_claim(self):
        for cause in ("unchecked","failed","unbound","wrong_path"):
            with self.subTest(cause=cause):
                r=deepcopy(self.report)
                if cause=="unchecked":
                    r["motion"]["checks"]=[]
                if cause=="failed":
                    r["motion"]["sequence"]["status"]="fail"
                if cause=="unbound":
                    r.pop("motion")
                if cause=="wrong_path":
                    r["motion"]["sequence"]["paths"][-1]["from"]=[0,0,500]
                row=m6_wire_lengths.evaluate(r,{"wires":[]},[["switch.NO","cpu.GPIO7"]],[],[])[0]
                self.assertEqual(row["closed_lower_bound_mm"],25)
                self.assertIsNone(row["prewired_lower_bound_mm"])
                self.assertIsNone(row["path"])

    def test_wrong_assembly_cannot_supply_lead_evidence_even_without_control(self):
        self.spec.pop("control")
        self.motion["source_sha256"]="stale"
        with self.assertRaises(ValueError):
            self.run_spec()

    def test_assembled_lower_bound_is_still_required_when_start_is_closer(self):
        self.spec.pop("control")
        self.spec["wires"][2]=link("cpu.pos","driver.pos",length_mm=15)
        moves=[path("driver",100,"cpu")]
        moves[0]["from"]=[-20,0,0]
        self.report["motion"]=receipt(list(self.boxes),moves,self.motion["source_sha256"])
        self.report["design"]["motion"]={"insertions":moves}
        row=self.run_spec()["circuit"]["wire_lengths"][2]
        self.assertEqual(row["prewired_lower_bound_mm"],15)
        self.assertEqual(row["status"],"unverified")

    def test_unknown_branch_or_ambiguous_length_declaration_is_rejected(self):
        pair=("switch.COM","cpu.GND")
        for rows in ([link(*pair,via=["missing"])],[link(*pair,via=["terminal","terminal"])],
                     [link(*pair,via=["cpu"])],[link(*pair,via=["terminal"],length_mm=100)],
                     [link(*pair,via=["terminal"],segment_lengths_mm=[1])],
                     [link(*pair,length_mm=False)],[link(*pair,length_mm=-1)],
                     [link(*pair),link(*pair)],[link("made.up","cpu.GND")]):
            with self.subTest(routes=rows),self.assertRaises(ValueError):
                self.spec["wire_routes"]=rows
                self.run_spec()

    def test_oblique_world_distance_and_invalid_bounds(self):
        self.assertEqual(m6_wire_lengths.distance("a","b",{"a":box(0,0),"b":box(8,9)}),5)
        self.assertIsNone(m6_wire_lengths.distance("a","b",{"a":box(0,0),"b":{"min":[0]*3}}))


if __name__=="__main__":
    unittest.main()
