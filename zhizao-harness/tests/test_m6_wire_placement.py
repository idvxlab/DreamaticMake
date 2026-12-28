"""Conditional lengths for a removable preassembly, loose part and routed leads."""
from copy import deepcopy
import unittest

from zhizao import kinematics, m6_trial, m6_wire_lengths as leads, m6_workshop


def move(part,offset,*against):
    return {"part":part,"from":offset,"against":list(against)}


def checked(boxes,moves):
    paths=[dict(p,id="insert"+str(i),obstructed_by=[]) for i,p in enumerate(moves)]
    sequence=kinematics._assembly_order(list(boxes),paths)
    sequence["paths"]=deepcopy(paths)
    return {"design":{"parts":[{"id":part} for part in boxes],"motion":{"insertions":moves}},
            "measurements":{"parts":boxes},
            "motion":{"checks":[{"id":"motion/"+key,"status":"pass"}
                                for key in ["sequence",*(p["id"] for p in paths)]],
                      "spec":{"insertions":moves},"sequence":sequence}}


class WirePlacement(unittest.TestCase):
    def setUp(self):
        self.boxes={p:{"min":[x,y,0],"max":[x+5,y+5,5]} for p,x,y in
                    [("frame",0,8),("reader",0,0),("jack",12,0),("tray",8,-11),("key",8,-9)]}
        self.moves=[move("reader",[0,0,350],"frame"),move("key",[80,0,0],"tray"),
                    move("tray",[0,-31,0],"frame","reader","jack"),
                    move("key",[0,-31,0],"frame","reader","jack")]
        self.r=checked(self.boxes,self.moves)
        self.c={"wires":[],"isolation":{"terminal_map":{"reader.neg":"GND"},
                "points":[{"bound":True,"line":2,"name":"成对引线","part":"reader","pins":{"neg":"GND"}}]}}
        self.signals=[["key.NO","reader.GPIO8"],["reader.neg","key.COM"]]
        self.buy=[{"part":p,"line":i,"name":name,"decision":"待核","platforms":[],"needed":"1套",
                   "status":"pending","variant":None,"requirements":[],"criteria":[]}
                  for i,(p,name) in enumerate([("key","触发器"),("","成对引线"),("","通用备线")],1)]
        self.buy[0].update(requirements=[{"basis":"user","value":"免焊带线"}],
                           selection_note="建议使用 70 mm 引线")

    def evaluate(self,routes=None):
        self.checks=[]
        rows=leads.evaluate(self.r,self.c,self.signals,routes or [],self.checks)
        self.c["wire_lengths"]=rows
        return rows

    def test_rigid_group_has_traceable_direction_and_conditional_span(self):
        # At rest the two AABBs have 3 mm X and 4 mm Y separation.
        # At common insertion start the Y separation is 35 mm, not 35 + 80 or 35 + 350.
        for row in self.evaluate():
            self.assertEqual(row["closed_lower_bound_mm"],5)
            self.assertAlmostEqual(row["prewired_lower_bound_mm"],(3**2+35**2)**.5)
            p=row["placement"]
            self.assertEqual((p["group_root"],p["moving_part"],p["fixed_part"]),("tray","key","reader"))
            self.assertEqual(p["moving_parts"],["key","tray"])
            self.assertEqual(p["offset_mm"],[0,-31,0])
            self.assertEqual(p["path_ids"],["insert2","insert3"])
            self.assertEqual(p["start_lower_bound_mm"],p["lower_bound_mm"])
            self.assertEqual(row["status"],"needs_length")
        self.assertEqual([c["status"] for c in self.checks],["pending","pending"])
        self.assertIn("未给线长",self.checks[0]["detail"])
        self.assertEqual(leads.placement_notes(self.c,["insert0","insert1"]),[])
        self.assertEqual(leads.placement_notes(self.c,[]),[])
        notes=leads.placement_notes(self.c,"insert2")
        self.assertEqual(notes,leads.placement_notes(self.c,["insert3"]))
        self.assertEqual(len(notes),1)
        for value in ("预接","key 随 tray","35.2 mm","reader.GND","key.NO","每根","弯折"):
            self.assertIn(value,notes[0])

    def test_unchecked_or_incoherent_group_is_not_evidence(self):
        original=self.r
        for defect in ("missing_local","missing_group","wrong_prior","offset","unverified"):
            with self.subTest(defect=defect):
                self.r=deepcopy(original)
                receipt=self.r["motion"]
                seq=receipt["sequence"]
                if defect=="missing_local":
                    receipt["checks"][2]["status"]="pending"
                elif defect=="missing_group":
                    seq.pop("subassemblies")
                elif defect=="wrong_prior":
                    seq["steps"][-1]["installed"].append("key")
                elif defect=="offset":
                    seq["paths"][2]["from"]=[0,12,0]
                else:
                    receipt["checks"][-1]["status"]="fail"
                row=self.evaluate()[0]
                self.assertEqual(row["closed_lower_bound_mm"],5)
                self.assertIsNone(row["prewired_lower_bound_mm"])
                self.assertNotIn("placement",row)
                self.assertFalse(leads.placement_notes(self.c))

    def test_purchase_and_csv_keep_design_advice_separate_from_calculated_span(self):
        self.evaluate()
        leads.annotate_purchase(self.c,self.buy)
        one,two,other=self.buy
        self.assertIn("35.2 mm",m6_workshop.buy_criteria(one))
        self.assertIn("reader.GND",m6_workshop.buy_criteria(two))
        self.assertNotIn("key.NO",m6_workshop.buy_criteria(two))
        self.assertNotIn("wire_notes",other)
        self.assertEqual(one["criteria"],[])
        self.assertEqual(one["status"],"pending")
        self.assertIn("不代表单件引线长度",m6_trial._bill(self.buy).decode("utf-8-sig"))
        out=[]
        m6_workshop._materials(out,{"inventory":[],"buy":self.buy,"budget":{"status":"pass"}})
        self.assertTrue(any("70 mm" in text and "35.2 mm" in text for text in out))
        one["requirements"]=[]
        two["name"]="替换品"
        leads.annotate_purchase(self.c,self.buy)
        self.assertFalse(any(r.get("wire_notes") for r in self.buy))

    def test_standalone_move_and_anchor_closer_than_installed_position(self):
        self.r=checked(self.boxes,[move("key",[-3,4,0],"reader")])
        row=self.evaluate()[0]
        self.assertIsNone(row["placement"]["group_root"])
        self.assertEqual(row["placement"]["start_lower_bound_mm"],0)
        self.assertEqual(row["prewired_lower_bound_mm"],5)
        self.assertFalse(leads.placement_notes(self.c))
        self.r=checked(self.boxes,[move("key",[0,-31,0],"reader")])
        self.evaluate([{"from":"key.NO","to":"reader.GPIO8","length_mm":10}])
        self.assertEqual(self.c["wire_lengths"][0]["status"],"prewire_short")
        self.assertEqual(self.checks[0]["status"],"pending")
        self.assertIn("分步插接",leads.placement_notes(self.c)[0])
        self.evaluate([{"from":"key.NO","to":"reader.GPIO8","length_mm":4}])
        self.assertEqual(self.checks[0]["status"],"fail")
        self.assertIn("连合盖净距也不够",leads.placement_notes(self.c)[0])

    def test_midpoint_is_not_treated_as_a_single_purchased_lead(self):
        self.signals=[["reader.neg","key.COM"]]
        self.evaluate([{"from":"reader.neg","to":"key.COM","via":["jack"]}])
        leads.annotate_purchase(self.c,self.buy)
        self.assertIn("jack → key.COM",m6_workshop.buy_criteria(self.buy[0]))
        self.assertNotIn("reader.GND",m6_workshop.buy_criteria(self.buy[0]))
        self.assertNotIn("jack → key.COM",m6_workshop.buy_criteria(self.buy[1]))
        for row in self.c["wire_lengths"]:
            row.pop("placement",None)
        self.assertEqual(leads.placement_notes(self.c),[])


if __name__=="__main__":
    unittest.main()
