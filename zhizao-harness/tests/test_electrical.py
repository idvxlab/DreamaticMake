"""Offline DC design reviews using a drawer fan, inline switch and enclosed USB pack."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zhizao.electrical import build_circuit, normalize_circuit


def drawer_fan():
    return {"reserve_pct":20,"components":[
        {"part_id":"pack","role":"supply","terminals":{"pos":"USB-A 母座 VBUS","neg":"USB-A 母座 GND"},
         "voltage_v":5,"current_a":1,"source":"https://www.adafruit.com/product/1959","basis":"Adafruit #1959 移动电源输出"},
        {"part_id":"switch","role":"inline_switch",
         "terminals":{"in_pos":"公头 VBUS","in_neg":"公头 GND","out_pos":"母座 VBUS","out_neg":"母座 GND"},
         "voltage_v":5,"current_a":2,"source":"https://www.adafruit.com/product/1620","basis":"Adafruit #1620，仅在正极串联开关"},
        {"part_id":"fan","role":"load","terminals":{"pos":"风扇 USB-A 公头 VBUS","neg":"风扇 USB-A 公头 GND"},
         "voltage_v":5,"current_a":0.2,"source":"https://www.adafruit.com/product/6099","basis":"Adafruit #6099，官网给出标称工作电流；启动峰值待测"},
    ],"wires":[["pack.pos","switch.in_pos"],["pack.neg","switch.in_neg"],
               ["switch.out_pos","fan.pos"],["switch.out_neg","fan.neg"]]}


class ElectricalTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.spec=drawer_fan()
        self.ids={"pack","switch","fan","indicator"}

    def run_review(self):
        result=build_circuit(self.spec,self.ids,self.folder)
        return result,{c["id"]:c for c in result["checks"]}

    def test_drawer_fan_links_specs_and_saves_point_to_point_diagram(self):
        report,checks=self.run_review()
        self.assertEqual(report["summary"]["status"],"pass")
        self.assertEqual(report["summary"]["switched_loads"],{"switch":["fan"]})
        self.assertAlmostEqual(checks["supply_reserve"]["value"],0.24)
        self.assertEqual(checks["physical"]["status"],"pending")
        self.assertEqual(len(report["sources"]),3)
        stored=json.loads((self.folder/"wiring.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["circuit"],self.spec)
        html=(self.folder/"wiring.html").read_text(encoding="utf-8")
        self.assertIn("W04",html)
        self.assertIn("母座 VBUS",html)
        self.assertIn("启动峰值",html)

    def test_ratings_and_reversal_fail_independently(self):
        self.spec["components"][0].update(voltage_v=12,current_a=0.15)
        self.spec["wires"][2][1],self.spec["wires"][3][1]="fan.neg","fan.pos"
        report,checks=self.run_review()
        self.assertEqual(report["summary"]["status"],"fail")
        for key in ("voltage.fan","voltage.switch","polarity.fan","supply_current"):
            self.assertEqual(checks[key]["status"],"fail",key)
        self.assertEqual(checks["series.switch"]["status"],"pass")
        self.assertEqual(checks["current.switch"]["status"],"pending")

    def test_unknown_input_current_and_unknown_voltage(self):
        sensor={"part_id":"indicator","role":"input","terminals":{"pos":"IN+","neg":"IN-"},
                "basis":"无源检测输入，输入阻抗与允许电压待查"}
        self.spec["components"].append(sensor)
        self.spec["wires"] += [["switch.out_pos","indicator.pos"],["switch.out_neg","indicator.neg"]]
        result,checks=self.run_review()
        self.assertEqual(result["summary"]["unknown_load_currents"],["indicator"])
        for key in ("voltage.indicator","supply_current","current.switch"):
            self.assertEqual(checks[key]["status"],"pending")
        self.assertIsNone(checks["supply_current"]["value"])
        self.spec["components"][0]["current_a"]=0.1
        _,checks=self.run_review()
        self.assertEqual(checks["supply_current"]["status"],"fail")

    def test_budget_of_a_branch_and_design_margin(self):
        self.spec["components"].append({"part_id":"indicator","role":"load","terminals":{"pos":"+","neg":"−"},
                                       "min_v":4.5,"max_v":5.5,"current_a":0.7,"basis":"示例设计输入"})
        self.spec["wires"] += [["pack.pos","indicator.pos"],["pack.neg","indicator.neg"]]
        _,checks=self.run_review()
        self.assertAlmostEqual(checks["supply_current"]["value"],0.9)
        self.assertEqual(checks["supply_current"]["status"],"pass")
        self.assertEqual(checks["supply_reserve"]["status"],"fail")
        self.assertAlmostEqual(checks["current.switch"]["value"],0.2)
        self.spec["components"][1]["current_a"]=0.1
        _,checks=self.run_review()
        self.assertEqual(checks["current.switch"]["status"],"fail")

    def test_switch_bypass_short_open_return_and_no_power_source(self):
        self.spec["wires"].append(["pack.pos","fan.pos"])
        _,checks=self.run_review()
        self.assertEqual(checks["series.switch"]["status"],"fail")
        self.spec["wires"][-1]=["pack.pos","fan.neg"]
        _,checks=self.run_review()
        self.assertEqual(checks["short"]["status"],"fail")
        self.spec["wires"]=self.spec["wires"][:3]
        _,checks=self.run_review()
        self.assertEqual(checks["polarity.fan"]["status"],"fail")
        self.spec["components"][0]["role"]="input"
        _,checks=self.run_review()
        self.assertEqual(checks["supply"]["status"],"fail")

    def test_dry_contacts_have_no_intrinsic_polarity(self):
        self.spec["components"][1].update(role="switch",terminals={"a":"1","b":"2"})
        self.spec["wires"]=[["pack.pos","switch.b"],["switch.a","fan.pos"],["pack.neg","fan.neg"]]
        result,checks=self.run_review()
        self.assertEqual(result["summary"]["status"],"pass")
        self.assertEqual(checks["series.switch"]["status"],"pass")

    def test_multiple_fans_on_shared_bom_line_are_counted(self):
        bom=[{"id":"pack","qty":1},{"id":"switch","qty":1},{"id":"fan","qty":6}]
        result=build_circuit(self.spec,bom,self.folder)
        self.assertAlmostEqual(result["summary"]["declared_load_a"],1.2)
        self.assertEqual(result["summary"]["status"],"fail")
        self.spec["components"][2]["count"]=3
        reduced=build_circuit(self.spec,bom,self.folder)
        self.assertAlmostEqual(reduced["summary"]["declared_load_a"],0.6)
        self.assertAlmostEqual(reduced["summary"]["headroom_after_reserve_a"],0.28)
        self.spec["components"][2]["count"]=7
        with self.assertRaises(ValueError):
            normalize_circuit(self.spec,bom)

    def test_bom_identity_pin_reference_unknown_ratings_and_validation(self):
        raw=deepcopy(self.spec)
        with self.assertRaises(ValueError):
            normalize_circuit(raw,{"pack","switch"})
        raw["wires"][0][1]="switch.typo"
        with self.assertRaises(ValueError):
            normalize_circuit(raw,self.ids)
        raw=deepcopy(self.spec)
        raw["components"][0]["current_a"]=float("nan")
        with self.assertRaises(ValueError):
            normalize_circuit(raw,self.ids)
        del self.spec["components"][0]["current_a"]
        _,checks=self.run_review()
        self.assertEqual(checks["supply_current"]["status"],"pending")
