"""Offline power graph checks. Each fixture uses an isolated, temporary revision."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from zhizao import m6_systems


def plan():
    return {
        "components":[
            {"part":"dc","name":"直流源","role":"supply","v":12,"a":2,"peak_a":3},
            {"part":"contact","name":"开关","role":"switch","v":24,"a":2,"peak_a":2},
            {"part":"lamp","name":"灯组","role":"load","v":12,"a":0.8,"peak_a":1.1},
            {"part":"filter","role":"polarized_capacitor","parallel_to":"lamp",
             "max_v":35,"capacitance_uf":220}],
        "wires":[["dc.pos","contact.a"],["contact.b","lamp.pos"],["dc.neg","lamp.neg"],
                 ["filter.pos","lamp.pos"],["filter.neg","dc.neg"]],
        "reserve_pct":25,"solder":True,"can_solder":True}


class WiringCoverage(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.stage=Path(folder.name)

    def check_plan(self, spec, interfaces=None):
        report={"revision":4,"project":"lighting","checks":[],"interfaces":interfaces or {},
                "design":{"parts":[{"id":"filter","name":"滤波电解电容"}],"systems":spec},
                "measurements":{"parts":{}}}
        data=m6_systems.apply(self.stage,report)
        self.states={r["id"]:r["status"] for r in data["checks"]}
        return data

    def test_parallel_device_is_wired_but_not_a_steady_load(self):
        result=self.check_plan(plan())
        summary=result["circuit"]["summary"]
        self.assertEqual(summary["switched_loads"],{"contact":["lamp"]})
        self.assertEqual(summary["unknown_load_currents"],[])
        self.assertAlmostEqual(summary["required_capacity_a"],1.0)
        for key in ("dc/parallel.filter","dc/polarity.filter","dc/voltage.filter","coverage/power"):
            self.assertEqual(self.states["system/"+key],"pass")
        for key in ("peak/dc","peak/contact"):
            self.assertEqual(self.states["system/"+key],"pending")
        self.assertEqual(self.states["system/transient/filter"],"pending")
        record=json.loads((self.stage/"wiring.json").read_bytes())
        self.assertEqual(record["revision"],4)
        self.assertEqual(record["components"]["filter"]["parallel_to"],"lamp")
        self.assertEqual(record["coverage"],{"unwired_terminals":[],"review_parts":[]})
        self.assertEqual(len(record["wires"]),5)
        guide=(self.stage/"build-guide.md").read_text(encoding="utf-8")
        for text in ("耐压 35 V","220 μF","并联 lamp","filter.正极","filter.负极","残压"):
            self.assertIn(text,guide)

    def test_missing_terminal_and_reversed_polarity(self):
        s=plan()
        s["wires"].pop()
        data=self.check_plan(s)
        self.assertEqual(data["circuit"]["coverage"]["unwired_terminals"],["filter.neg"])
        self.assertEqual(self.states["system/coverage/power"],"fail")
        self.assertEqual(self.states["system/dc/polarity.filter"],"fail")
        s["wires"][-1:]=[["filter.neg","lamp.pos"],["filter.pos","dc.neg"]]
        self.assertEqual(self.check_plan(s)["status"],"fail")
        self.assertEqual(self.states["system/coverage/power"],"pass")
        self.assertEqual(self.states["system/dc/polarity.filter"],"fail")

    def test_workshop_and_power_off_review_follow_the_same_circuit(self):
        from zhizao import m6_workshop
        data=self.check_plan(plan())
        lines=[]
        m6_workshop._wire(lines,data)
        guide="\n".join(lines)
        for text in ("耐压 35 V","220 μF","并联 lamp","filter.正极","filter.负极","残压"):
            self.assertIn(text,guide)
        report={"design":{"parts":[]},"systems":data}
        bench={r["id"]:r["parts"] for r in m6_workshop._bench(report)}
        self.assertIn("filter",bench["power_off"])
        self.assertIn("filter",bench["unloaded"])

    def test_connection_instructions_survive_all_peak_checks_and_exports(self):
        from zhizao import m6_workshop
        text="从负载侧引出回路线，导线压入分线夹并绝缘。"*20+"上电前先检查开关的两侧。"
        s=plan()
        s["connection"]=text
        data=self.check_plan(s)
        peaks=[c for c in data["checks"] if c["id"].startswith("system/peak/")]
        self.assertEqual(len(peaks),2)
        self.assertTrue(all("充电浪涌" in row["detail"] for row in peaks))
        self.assertEqual(data["circuit"]["connection"],text)
        self.assertEqual(json.loads((self.stage/"wiring.json").read_bytes())["connection"],text)
        self.assertEqual(json.loads((self.stage/"systems.json").read_bytes())["circuit"]["connection"],text)
        self.assertIn(text,(self.stage/"build-guide.md").read_text(encoding="utf-8"))
        lines=[]
        m6_workshop._wire(lines,data)
        self.assertIn(text,lines)
        self.assertNotIn(peaks[-1]["detail"],lines)

    def test_correct_rails_on_wrong_side_of_switch(self):
        s=plan()
        s["wires"][-2]=["filter.pos","dc.pos"]
        self.assertEqual(self.check_plan(s)["status"],"fail")
        self.assertEqual(self.states["system/dc/polarity.filter"],"pass")
        self.assertEqual(self.states["system/dc/parallel.filter"],"fail")
        s["components"][-1]["parallel_to"]="dc"
        self.assertEqual(self.check_plan(s)["status"],"pending")
        self.assertEqual(self.states["system/dc/parallel.filter"],"pass")
        self.assertEqual(self.states["system/peak/contact"],"pass")
        self.assertEqual(self.states["system/peak/dc"],"pending")

    def test_peak_overload_is_not_hidden_by_unknown_inrush(self):
        s=plan()
        s["components"][2]["peak_a"]=2.5
        self.assertEqual(self.check_plan(s)["status"],"fail")
        self.assertEqual(self.states["system/peak/contact"],"fail")
        self.assertEqual(self.states["system/peak/dc"],"pending")

    def test_inline_switch_and_custom_lead_labels(self):
        s=plan()
        s["components"][1]["role"]="inline_switch"
        s["components"][-1]["terminals"]={"pos":"1","neg":"2"}
        s["wires"]=[["dc.pos","contact.in_pos"],["contact.out_pos","lamp.pos"],
                    ["dc.neg","contact.in_neg"],["contact.out_neg","lamp.neg"],
                    ["filter.pos","contact.out_pos"],["filter.neg","dc.neg"]]
        data=self.check_plan(s)
        self.assertEqual(data["status"],"pending")
        self.assertEqual(self.states["system/dc/parallel.filter"],"pass")
        self.assertIn("正极 (+) 1",(self.stage/"build-guide.md").read_text(encoding="utf-8"))

    def test_voltage_limits_and_versioned_evidence(self):
        s=plan()
        s["components"][-1]["max_v"]=10
        self.assertEqual(self.check_plan(s)["status"],"fail")
        self.assertEqual(self.states["system/dc/voltage.filter"],"fail")
        del s["components"][-1]["max_v"]
        self.check_plan(s)
        self.assertEqual(self.states["system/dc/voltage.filter"],"pending")
        evidence={"filter":{"version":"v7","facts":{"rated_voltage_v":6.3,"capacitance_uf":100}}}
        self.check_plan(s,evidence)
        self.assertEqual(self.states["system/dc/voltage.filter"],"fail")
        self.assertEqual(self.states["system/binding/filter/capacitance_uf"],"fail")
        self.check_plan(plan(),evidence)
        self.assertEqual(self.states["system/binding/filter/rated_voltage_v"],"fail")

    def test_omitted_device_is_a_review_request_not_a_guessed_rating(self):
        s=plan()
        s["components"].pop()
        del s["wires"][-2:]
        data=self.check_plan(s)
        self.assertEqual(self.states["system/coverage/review/filter"],"pending")
        self.assertNotIn("filter",data["circuit"]["components"])
        self.assertEqual(data["circuit"]["coverage"]["review_parts"],["filter"])
        for name in ("电容式触摸开关","电容固定座","板载电容","capacitor holder"):
            self.assertFalse(m6_systems.capacitor_candidate(name))

    def test_unmodeled_part_only_in_prose_is_flagged_for_review(self):
        s=plan()
        s["components"].pop()
        del s["wires"][-2:]
        s["connection"]="另外将电解电容接灯组两端。"
        checks=[]
        data=m6_systems._power(s,{"design":{"parts":[]},"measurements":{"parts":{}}},checks)
        self.assertTrue(any(c["id"]=="system/coverage/description" and c["status"]=="pending" for c in checks))
        self.assertEqual(len(data["components"]),3)

    def test_invalid_device_does_not_generate_firmware(self):
        s=plan()
        s["components"][-1]["max_v"]=6.3
        s["components"].append({"part":"logic","name":"控制器","role":"controller",
                                "v":12,"a":.05,"peak_a":.1,"logic_v":3.3})
        s["wires"].extend([["logic.pos","dc.pos"],["logic.neg","dc.neg"]])
        s["control"]={"controller":"logic","available_pins":[8],
                      "outputs":[{"part":"lamp","port":"enable","pin":8,"kind":"digital",
                                  "period_ms":500,"duty_pct":50}]}
        data=self.check_plan(s)
        self.assertEqual(self.states["system/dc/voltage.filter"],"fail")
        self.assertFalse(data["firmware"]["generated"])
        self.assertFalse((self.stage/"main.py").exists())

    def test_role_misuse_is_rejected(self):
        for changes in ({"parallel_to":"filter"},{"parallel_to":"contact"},{"parallel_to":"absent"},
                        {"a":0.1},{"v":12},{"capacitance_uf":False},{"max_v":-1},
                        {"terminals":{"pos":"-","neg":"+"}}):
            with self.subTest(changes=changes):
                s=plan()
                s["components"][-1].update(changes)
                with self.assertRaises(ValueError):
                    self.check_plan(s)
        s=plan()
        s["components"][0]["capacitance_uf"]=1
        with self.assertRaises(ValueError):
            self.check_plan(s)


if __name__=="__main__":
    unittest.main()
