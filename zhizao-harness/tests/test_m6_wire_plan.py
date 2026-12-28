"""Closed-circuit nets must not turn into extra wires or fictitious tap locations."""
from io import BytesIO
import json
from unittest import TestCase
from zipfile import ZipFile

from zhizao import m6_trial, m6_wire_lengths, m6_wire_plan
if __package__:
    from . import test_m6_isolation as iso
else:
    import test_m6_isolation as iso


class WirePlan(TestCase):
    def setUp(self):
        f=self.f=iso.Isolation()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.cap=dict(part="filter",role="polarized_capacitor",name="滤波电容",
                      max_v=10,capacitance_uf=470,parallel_to="drive")
        f.spec["components"].append(self.cap)
        f.spec["wires"].extend([["filter.pos","drive.pos"],["drive.neg","filter.neg"]])

    def test_unknown_side_keeps_circuit_but_blocks_wiring(self):
        f=self.f
        f.spec["connection"]+=" 在电源侧分支。"
        isolation=f.build()
        manual=f.manual()
        c=f.report["systems"]["circuit"]
        warning=m6_wire_plan.blocker(c)
        self.assertIn(warning,manual)
        for text in (manual,(f.stage/"build-guide.md").read_text(encoding="utf-8")):
            self.assertIn(m6_wire_plan.LOGICAL,text)
            self.assertIn("分段接线与断开点",text)
            self.assertIn("清单第 2 行",text)
            self.assertIn("仅为逻辑并联",text)
            self.assertIn("接头分支侧待定",text)
        with ZipFile(BytesIO(m6_trial._pack(f.stage,f.report)[0])) as z:
            wire=json.loads(z.read("wiring.json"))
            handoff=json.loads(z.read("workshop.json"))
        self.assertIn(warning,handoff["blockers"])
        self.assertEqual(wire["isolation"],isolation)
        self.assertEqual(wire["wires"],c["wires"])
        self.assertEqual(wire["wire_plan"],c["wire_plan"])
        self.assertEqual(wire["wire_plan"]["capacitor_branches"],
                         [dict(part="filter",target="drive",side="unknown")])
        paths=[r for r in wire["wire_plan"]["segments"] if "branch" in r]
        self.assertEqual([r["disconnects"] for r in paths],
                         [{"drive."+pin:dict(point=2,line=2)} for pin in ("pos","neg")])

    def test_unlocated_tap_cannot_use_load_box_even_with_given_length(self):
        f=self.f
        f.build()
        c=f.report["systems"]["circuit"]
        c["wires"][-1]["length_mm"]=2
        f.report["measurements"]["parts"]={
            "filter":{"min":[0,0,0],"max":[5,5,5]},
            "drive":{"min":[50,0,0],"max":[55,5,5]}}
        checks=[]
        rows=m6_wire_lengths.evaluate(f.report,c,[],[],checks)
        for r in rows[-2:]:
            self.assertEqual(r["status"],"branch_unlocated")
            self.assertIsNone(r["closed_lower_bound_mm"])
            self.assertIsNone(r["prewired_lower_bound_mm"])
        self.assertEqual(rows[-1]["length_mm"],2)
        self.assertFalse(any(r["status"]=="fail" for r in checks))

    def test_declared_side_is_preserved_as_design_only(self):
        f=self.f
        for side,expected in (("supply","仍接外电支路"),("device","仍接负载")):
            with self.subTest(side=side):
                self.cap["tap_side"]=side
                f.build()
                manual=f.manual()
                self.assertIn(expected,manual)
                marked="接头电源侧" if side=="supply" else "接头负载侧"
                for text in (manual,(f.stage/"build-guide.md").read_text(encoding="utf-8")):
                    self.assertGreaterEqual(text.count(marked),6)
                for i in (5,6):
                    self.assertIn(marked,next(row for row in manual.splitlines() if row.startswith(f"|电源 {i}|")))
                c=f.report["systems"]["circuit"]
                self.assertIsNone(m6_wire_plan.blocker(c))
                self.assertEqual(c["wire_plan"]["status"],"pending")
                self.assertEqual(c["isolation"]["physical_status"],"pending")
                with ZipFile(BytesIO(m6_trial._pack(f.stage,f.report)[0])) as z:
                    wire=json.loads(z.read("wiring.json"))
                self.assertEqual(wire["components"]["filter"]["tap_side"],side)
                self.assertEqual(wire["wire_plan"]["capacitor_branches"][0]["side"],side)
                self.assertEqual(wire["wire_lengths"][4]["status"],"branch_unlocated")

    def test_relay_keeps_known_span_but_not_the_unknown_tap_leg_in_either_direction(self):
        f=self.f
        self.cap["tap_side"]="supply"
        f.build()
        c=f.report["systems"]["circuit"]
        f.report["design"]["parts"]=[dict(id="block")]
        f.report["measurements"]["parts"]={p:{"min":[x,0,0],"max":[x+5,5,5]}
                                           for p,x in (("filter",0),("block",20),("drive",90))}
        routes=[{"from":w["from"],"to":w["to"],"via":["block"],"segment_lengths_mm":[16,16]}
                for w in c["wires"][-2:]]
        checks=[]
        c["wire_lengths"]=m6_wire_lengths.evaluate(f.report,c,[],routes,checks)
        spans=c["wire_lengths"][-4:]
        self.assertEqual([r["closed_lower_bound_mm"] for r in spans],[15,None,None,15])
        self.assertEqual([r["segments"] for r in spans],[2]*4)
        self.assertEqual([r["branch"]["side"] for r in spans if "branch" in r],["supply","supply"])
        self.assertFalse(any(r["status"]=="fail" for r in checks))
        self.assertEqual(len([r for r in m6_wire_plan.plan(c)["segments"] if r.get("branch")]),2)

    def test_invented_or_inapplicable_side_rejected(self):
        self.cap["tap_side"]="automatic"
        with self.assertRaisesRegex(ValueError,"tap_side"):
            self.f.build()
        del self.cap["tap_side"]
        self.f.spec["components"][1]["tap_side"]="supply"
        with self.assertRaisesRegex(ValueError,"tap_side"):
            self.f.build()

    def test_stale_matching_copies_cannot_change_tap_side(self):
        f=self.f
        f.build()
        f.manual()
        c=f.report["systems"]["circuit"]
        c["wire_plan"]["capacitor_branches"][0]["side"]="supply"
        path=f.stage/"wiring.json"
        path.write_text(json.dumps({**json.loads(path.read_bytes()),**c}),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"分段接线"):
            m6_trial._pack(f.stage,f.report)

    def test_shared_endpoints_group_paths_without_merging_unrelated_contacts(self):
        f=self.f
        f.build()
        c=f.report["systems"]["circuit"]
        f.report["design"]["parts"]=[dict(id=p) for p in ("block","strip")]
        routes=[{"from":w["from"],"to":w["to"],"via":["block","strip"]}
                for w in c["wires"][:4] if w["from"]=="power.pos"]
        c["wire_lengths"]=m6_wire_lengths.evaluate(f.report,c,[],routes,[])
        checks=[]
        plan=m6_wire_plan.plan(c,checks)
        common=[s for s in plan["segments"] if len(s["refs"])>1]
        self.assertEqual([(s["from"],s["to"]) for s in common],[("power.pos","block")])
        self.assertEqual([r["index"] for r in common[0]["refs"]],[0,2])
        self.assertEqual(len([s for s in plan["segments"] if s["from"]=="block"]),2)
        self.assertEqual(next(r["status"] for r in checks if r["id"]=="system/wire/common"),"pending")
