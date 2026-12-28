"""Unit fixtures exercise project-scoped checks without any browser or project state."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from zhizao import kinematics, m6_control, m6_systems
from zhizao.m6_types import file_hash


def circuit():
    return {
        "components":[
            {"part":"source","role":"supply","name":"直流电源","v":5,"a":2,"peak_a":3},
            {"part":"sw","role":"switch","name":"干接点","v":12,"a":2,"peak_a":2},
            {"part":"mcu","role":"controller","name":"可编程模块","v":5,"a":.1,"peak_a":.2,"logic_v":3.3},
            {"part":"drive","role":"actuator","min_v":4.8,"max_v":6,"a":.5,"peak_a":1,"logic_v":3.3}],
        "wires":[["source.pos","sw.a"],["sw.b","drive.pos"],["drive.neg","source.neg"],
                 ["source.pos","mcu.pos"],["source.neg","mcu.neg"]],
        "reserve_pct":20, "solder":False,
        "control":{"controller":"mcu","available_pins":[8,10],
                   "outputs":[{"part":"drive","port":"sig","pin":8,"kind":"servo","period_ms":2000,
                               "low_us":1100,"high_us":1900}]}}


def candidate(spec):
    return {"revision":7,"project":"unit","interfaces":{},"checks":[],
            "measurements":{"parts":{"drive":{"min":[10,0,0],"max":[20,10,10]}}},
            "design":{"parts":[{"id":"drive","name":"独立受电模块"}],"systems":spec}}


def states(data):
    return {c["id"].removeprefix("system/"):c["status"] for c in data["checks"]}


def trajectory(**changes):
    joint={"parts":["drive"],"kind":"rotate","origin":[0,0,0],"axis":[0,1,0],
           "range":[-30,50],"law":"sine","cycles":2,"phase":.125}
    joint.update(changes)
    return kinematics.normalize({"period_s":4,"joints":[joint]},[{"id":"drive"}])


class SystemChecks(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.stage=Path(folder.name)
        self.spec=circuit()
        self.report=candidate(self.spec)

    def run_spec(self):
        return m6_systems.apply(self.stage,self.report)

    def test_passive_enable_is_not_a_powered_module(self):
        self.spec["control"]["enable"]={"dry_contact":True,"part":"trigger","pin":10,"port":"NO","mode":"while_low"}
        fw=self.run_spec()["firmware"]
        self.assertIn(["trigger.COM","mcu.GND"],fw["signals"])
        self.assertIn(["trigger.NO","mcu.GPIO10"],fw["signals"])
        self.assertTrue(fw["generated"])
        self.assertTrue(any(c["id"]=="system/disable" and c["status"]=="pending" for c in self.report["checks"]))
        self.spec["control"]["enable"]["part"]="drive"
        with self.assertRaises(ValueError):
            self.run_spec()

    def test_absent_is_noop(self):
        self.report["design"].pop("systems")
        self.assertIsNone(self.run_spec())
        self.assertEqual(list(self.stage.iterdir()),[])

    def test_current_paths_and_physical_status(self):
        self.spec.pop("control")
        data=self.run_spec()
        summary=data["circuit"]["summary"]
        self.assertEqual(summary["switched_loads"],{"sw":["drive"]})
        self.assertAlmostEqual(summary["required_capacity_a"],.72)
        self.assertEqual(states(data)["dc/series.sw"],"pass")
        self.assertEqual(states(data)["peak/source"],"pass")
        self.assertEqual(states(data)["actual"],"pending")
        self.assertEqual(data["status"],"pending")
        self.assertEqual(self.report["checks"],data["checks"])
        self.assertEqual(json.loads((self.stage/"systems.json").read_bytes()),data)
        self.assertEqual(json.loads((self.stage/"wiring.json").read_bytes())["revision"],7)
        self.assertIn("独立受电模块",(self.stage/"build-guide.md").read_text(encoding="utf-8"))
        self.assertEqual(len(states(data)),len(data["checks"]))

    def test_declared_failures_block_firmware(self):
        for name,edit in (
                ("dc/short",lambda s:s["wires"].append(["source.neg","source.pos"])),
                ("dc/polarity.drive",lambda s:s["wires"].pop(2)),
                ("dc/series.sw",lambda s:s["wires"].append(["source.pos","drive.pos"])),
                ("dc/voltage.drive",lambda s:s["components"][0].update(v=12)),
                ("dc/supply_current",lambda s:s["components"][0].update(a=.5)),
                ("dc/supply_reserve",lambda s:s["components"][0].update(a=.65)),
                ("peak/sw",lambda s:s["components"][3].update(peak_a=2.3)),
                ("peak/source",lambda s:s["components"][3].update(peak_a=3)),
                ("gpio",lambda s:s["control"].update(available_pins=[12])),
                ("logic/8",lambda s:s["components"][2].update(logic_v=5)),
                ("solder",lambda s:s.update(solder=True,can_solder=False))):
            with self.subTest(name=name):
                spec=circuit()
                edit(spec)
                self.report=candidate(spec)
                data=self.run_spec()
                self.assertEqual(states(data)[name],"fail")
                self.assertEqual(data["status"],"fail")
                self.assertFalse(data["firmware"]["generated"])
                self.assertFalse((self.stage/"main.py").exists())

    def test_variant_changed_on_operator_binding(self):
        self.report["interfaces"]["drive"]={"version":"v2","facts":{"voltage_v":12,"logic_v":5}}
        data=self.run_spec()
        self.assertEqual(states(data)["binding/drive/voltage_v"],"fail")
        self.assertEqual(states(data)["binding/drive/logic_v"],"fail")
        self.assertEqual(data["circuit"]["components"]["drive"]["interface_version"],"v2")

    def test_bound_limits_even_if_omitted(self):
        parts=self.spec["components"]
        parts[-1].pop("min_v")
        parts[-1].pop("max_v")
        parts[-1]["v"]=5
        self.report["interfaces"]["drive"]={"version":"v3","facts":{"max_voltage_v":3.6}}
        self.assertEqual(states(self.run_spec())["rail/drive/max_voltage_v"],"fail")

    def test_wire_length_bound_and_open_return(self):
        self.spec.pop("control")
        self.spec["wires"]=[["source.neg","sw.a"],["sw.b","drive.neg"],
                            {"from":"source.pos","to":"drive.pos","length_mm":4},
                            ["source.pos","mcu.pos"],["source.neg","mcu.neg"]]
        self.report["measurements"]["parts"]["source"]={"min":[0,0,0],"max":[4,4,4]}
        data=self.run_spec()
        self.assertEqual(states(data)["dc/return.sw"],"pending")
        self.assertEqual(states(data)["wire/2"],"fail")
        self.assertEqual(data["circuit"]["wires"][2]["distance_lower_bound_mm"],6)

    def test_missing_information_never_becomes_a_pass(self):
        self.spec["components"][3].pop("peak_a")
        self.spec["components"][3].pop("a")
        self.spec["control"].pop("available_pins")
        with patch.object(m6_control,"_compiler",side_effect=FileNotFoundError):
            data=self.run_spec()
        for key in ("peak/source","peak/sw","dc/supply_current","gpio","compile","bench"):
            self.assertEqual(states(data)[key],"pending",key)
        self.assertTrue(data["firmware"]["generated"])
        self.assertFalse((self.stage/"main.mpy").exists())
        self.assertFalse(data["firmware"]["uploaded"])
        self.assertFalse(data["firmware"]["tested_on_board"])

    def test_corrupt_plan_rejected_before_output(self):
        for edit in (
                lambda s:s["components"][0].update(v=48),
                lambda s:s["components"][1].update(v=float("nan")),
                lambda s:s["components"][1].update(name=""),
                lambda s:s["components"][3].update(part="../drive"),
                lambda s:s["components"][3].update(terminals={"neg":"sig"}),
                lambda s:s["wires"].append(["source.neg","mcu.neg"]),
                lambda s:s["wires"].append(["source.neg","foo.neg"]),
                lambda s:s["control"].update(code="print(1)"),
                lambda s:s["control"]["outputs"][0].update(pin=True),
                lambda s:s["control"]["outputs"][0].update(port="GND"),
                lambda s:s["control"]["outputs"][0].update(low_us=2000),
                lambda s:s["control"]["outputs"].append(deepcopy(s["control"]["outputs"][0]))):
            spec=circuit()
            edit(spec)
            self.report=candidate(spec)
            with self.assertRaises(ValueError):
                self.run_spec()
        self.assertEqual(list(self.stage.iterdir()),[])

    def test_compiler_error_is_different_from_missing_compiler(self):
        with patch.object(m6_control,"_compile",side_effect=subprocess.CalledProcessError(1,["mpy-cross"])):
            data=self.run_spec()
        self.assertEqual(states(data)["compile"],"fail")
        self.assertEqual(data["status"],"fail")
        self.assertNotIn("main.mpy",data["artifacts"])

    def test_linked_servo_follows_normalized_time_only(self):
        motion=self.report["design"]["motion"]=trajectory()
        data=self.run_spec()
        channel=data["firmware"]["outputs"][0]
        self.assertEqual(channel["joint"],0)
        self.assertEqual(channel["joint_evidence"]["binding"],"inferred")
        self.assertEqual(channel["joint_evidence"]["expected_period_ms"],2000)
        self.assertEqual(channel["sine_phase"],.125)
        self.assertEqual(states(data)["timing/8"],"pass")
        self.assertEqual(states(data)["travel/8"],"pending")
        self.assertEqual(channel["joint_evidence"]["mechanical_calibration"],"pending")
        # Run only the trusted, purely numeric host-side command function from
        # this test's local fixture. No machine I/O, arbitrary input or run loop.
        import ast
        import math
        code=ast.parse((self.stage/"main.py").read_text(encoding="utf-8"))
        command=next(n for n in code.body if isinstance(n,ast.FunctionDef) and n.name=="command")
        channels=next(n for n in code.body if isinstance(n,ast.Assign) and n.targets[0].id=="CHANNELS")
        generated=ast.literal_eval(channels.value)[0]
        namespace={"cos":math.cos,"pi":math.pi}
        exec(compile(ast.Module([command],type_ignores=[]),"<fixture>","exec"),namespace)
        for elapsed in range(0,4001,125):
            t=elapsed/4000
            fraction=(kinematics.value(motion["joints"][0],t)+30)/80
            expected=1100+800*fraction
            signal=namespace["command"](generated,elapsed%2000)
            self.assertAlmostEqual(signal*20000/65535,expected,delta=.7)

    def test_period_law_conflict_and_wrong_joint_block(self):
        self.spec["control"]["outputs"][0]["joint"]=0
        for motion in (trajectory(cycles=1),trajectory(law="linear",cycles=1,phase=0)):
            self.report["design"]["motion"]=motion
            data=self.run_spec()
            self.assertEqual(states(data)["timing/8"],"fail")
            self.assertFalse(data["firmware"]["generated"])
        self.spec["control"]["outputs"][0]["joint"]=1
        with self.assertRaisesRegex(ValueError,"关节 1"):
            self.run_spec()
        self.spec["control"]["outputs"][0]["joint"]=False
        with self.assertRaisesRegex(ValueError,"关节序号"):
            self.run_spec()

    def test_ambiguous_motion_needs_binding(self):
        motion=self.report["design"]["motion"]=trajectory()
        self.report["design"]["parts"].append({"id":"second","name":"另一关节"})
        motion["joints"].append({**motion["joints"][0],"parts":["second"]})
        with patch.object(m6_control,"_compiler",side_effect=FileNotFoundError):
            data=self.run_spec()
            self.assertEqual(states(data)["timing/8"],"pending")
            self.assertNotIn("joint",data["firmware"]["outputs"][0])
            self.spec["control"]["outputs"][0]["joint"]=1
            data=self.run_spec()
            self.assertEqual(states(data)["timing/8"],"pass")
            self.assertEqual(data["firmware"]["outputs"][0]["joint_evidence"]["binding"],"explicit")
            check=next(c for c in data["checks"] if c["id"]=="system/timing/8")
            self.assertIn("second",check["parts"])
            motion["period_s"]=4.0005
            self.assertEqual(states(self.run_spec())["timing/8"],"pending")

    def test_fixed_pwm_does_not_prove_mechanical_movement(self):
        self.report["design"]["motion"]=trajectory()
        self.spec["control"]["outputs"]=[{"part":"drive","port":"SIG","pin":8,"kind":"pwm",
                                           "joint":0,"period_ms":2000,"duty_pct":50,"freq_hz":400}]
        with patch.object(m6_control,"_compiler",side_effect=FileNotFoundError):
            self.assertEqual(states(self.run_spec())["timing/8"],"pending")

    def test_motion_must_match_current_assembly(self):
        self.report["design"]["motion"]=trajectory()
        self.report["motion"]={"spec":trajectory(),"source_sha256":"different"}
        (self.stage/"assembly.step").write_bytes(b"wrong revision")
        with self.assertRaisesRegex(ValueError,"装配"):
            self.run_spec()

    def test_mixed_signals_compile_for_real_if_available(self):
        try:
            m6_control._compiler()
        except FileNotFoundError:
            self.skipTest("mpy-cross 未安装")
        self.spec["components"].append(
            {"part":"sensor","name":"触发模块","role":"sensor","a":.05,"v":5,"logic_v":3.3})
        self.spec["wires"].extend([["source.pos","sensor.pos"],["source.neg","sensor.neg"]])
        ctrl=self.spec["control"]
        ctrl["available_pins"].extend([11,12])
        ctrl["enable"]={"part":"sensor","port":"OUT","pin":10,"mode":"toggle_low"}
        ctrl["outputs"].extend([
            {"part":"drive","port":"EN","pin":11,"kind":"digital","period_ms":1000,"duty_pct":25},
            {"part":"drive","port":"PWM","pin":12,"kind":"pwm","period_ms":1000,"freq_hz":400,"duty_pct":15}])
        firmware=self.run_spec()["firmware"]
        self.assertEqual(firmware["signals"][-1],["sensor.OUT","mcu.GPIO10"])
        self.assertEqual(firmware["outputs"][1]["drive"],[0,1000,250,0])
        self.assertEqual(firmware["outputs"][2]["drive"],[400,1000,9830,0])
        self.assertEqual(firmware["source_sha256"],file_hash(self.stage/"main.py"))
        compiled=firmware["compile"]
        self.assertEqual(compiled["status"],"pass")
        self.assertEqual(compiled["sha256"],file_hash(self.stage/"main.mpy"))
        self.assertEqual((self.stage/"main.mpy").read_bytes()[0],ord("M"))
        self.assertFalse(firmware["uploaded"] or firmware["tested_on_board"])

    def test_release_drops_stale_print_and_keeps_prior_on_replaced_drive(self):
        """Scripted host integration. No network activity or inference."""
        from zhizao.m1 import execute
        from zhizao.m1_store import Store
        part={"id":"base","name":"板件","color":"#127789","offset":[1,2,3],
              "code":"result = cq.Workplane('XY').box(36,20,6).faces('>Z').workplane().hole(4)"}
        def request(spec):
            motion=trajectory()
            motion["joints"][0]["parts"]=["base"]
            actions=iter([{"action":"build","message":"生成候选","title":"模块回归","parts":[part],
                           "motion":motion,"systems":deepcopy(spec),"rules":[],"pending":[],"assumptions":[]},
                          {"action":"publish","message":"提交"},
                          {"action":"clarify","message":"请核对供电要求"}])
            return execute(self.stage,"ask","生成模块测试设计",
                           planner=lambda p:(next(actions),{"model":"script","usage":{}}))
        self.spec["components"][-1]["name"]="外部模块"
        self.spec.update(prints=[{"part":"base","up":"-Y","material":"PETG","ambient_c":25}])
        first=request(self.spec)
        self.assertEqual(first["status"],"published",first["message"])
        first_stage=self.stage/first["active"]
        self.assertTrue((first_stage/"print"/"base"/"print.stl").is_file())
        self.assertTrue((first_stage/"main.py").is_file())
        fw=json.loads((first_stage/"systems.json").read_bytes())["firmware"]
        self.assertEqual(fw["motion_assembly_sha256"],file_hash(first_stage/"assembly.step"))
        self.assertEqual(fw["outputs"][0]["joint_evidence"]["timing"],"pass")
        self.spec.pop("prints")
        second=request(self.spec)
        self.assertEqual(second["status"],"published",second["message"])
        second_stage=self.stage/second["active"]
        self.assertFalse((second_stage/"print").exists())
        wiring=json.loads((second_stage/"wiring.json").read_bytes())
        self.assertEqual(wiring["revision"],2)
        self.spec["components"][-1]["min_v"]=5.2
        third=request(self.spec)
        self.assertEqual(third["status"],"waiting")
        self.assertEqual(third["revision"],2)
        self.assertIn("drive 电压",third["message"])
        store=Store(self.stage)
        self.assertEqual(store.folder(store.read()),second_stage)
        for revision in (1,2):
            self.assertTrue(store.verify(store.read(),revision)["ok"])
