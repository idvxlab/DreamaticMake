"""Switching back from offline calibration must not require desoldering."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from zhizao import m6_control, m6_systems, m6_trial, m6_workshop
from zhizao.m6_types import file_hash


def compile_stub(source,target):
    target.write_bytes(b"fixture")
    return {"status":"pass","file":"main.mpy","sha256":file_hash(target)}


class Isolation(TestCase):
    def setUp(self):
        self.stage=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(m6_control,"_compile",compile_stub))
        (self.stage/"assembly.step").write_bytes(b"ISO-10303-21;\nENDSEC;\nEND-ISO-10303-21;")
        (self.stage/"preview.html").write_text('<meta charset="utf-8"><script></script>',encoding="utf-8")
        self.rows=[
            dict(part="logic",method="plug",line=1,name="双芯可拔接头",
                 pins={"pos":"VSYS","neg":"GND"},location="开盖后从控制板旁拔出，红接正"),
            dict(part="drive",method="plug",line=2,name="三芯转接线",
                 pins={"pos":"供电正","neg":"GND","signal":"S"},location="从驱动侧拔出，按信号标记复接")]
        self.items=[dict(name="双芯可拔接头",quantity="1套",query="可拔接头",part=""),
                    dict(name="三芯转接线",quantity="1条",query="转接线",part="")]
        self.spec=dict(components=[
            dict(part="power",role="supply",name="电源",v=5,a=2),
            dict(part="logic",role="controller",name="主板",v=5,a=.1,logic_v=3.3,
                 terminals={"pos":"VSYS","neg":"GND"}),
            dict(part="drive",role="actuator",name="驱动",v=5,a=.5,logic_v=3.3)],
            wires=[["power.pos","logic.pos"],["logic.neg","power.neg"],
                   ["power.pos","drive.pos"],["drive.neg","power.neg"]],
            solder=True,connection="断电后先试拔，再接电脑。",
            control=dict(controller="logic",available_pins=[8,9],
                         enable=dict(part="trigger",port="NO",pin=9,mode="while_low",dry_contact=True),
                         outputs=[dict(part="drive",port="signal",pin=8,kind="servo",period_ms=1200,
                                       low_us=1200,high_us=1800)]),
            isolation=self.rows)
        self.work=dict(revision=2,source_items=self.items,sourcing={})

    def build(self):
        self.report={"project":"test","revision":3,"base":2,"checks":[],"interfaces":{},"requirements":[],
                     "design":{"title":"断开位置测试","parts":[],"systems":self.spec},
                     "measurements":{"parts":{}}}
        data=m6_systems.apply(self.stage,self.report,self.work)
        return data["circuit"].get("isolation")

    def manual(self):
        m6_workshop.apply(self.stage,self.report,self.work)
        return (self.stage/"workshop.md").read_text(encoding="utf-8")

    def test_solderless_workshop_uses_preassembled_connections(self):
        self.spec.update(solder=False,can_solder=False,connection="预装排针，无需自行焊接。")
        self.assertEqual(self.build()["status"],"pass")
        for guide in (self.manual(),(self.stage/"build-guide.md").read_text(encoding="utf-8")):
            self.assertIn("预制插接线",guide)
            self.assertNotIn("焊接只固定",guide)
        result=next(c for c in self.report["checks"] if c["id"]=="system/solder")
        self.assertEqual(result["status"],"pass")

    def test_explicit_no_solder_beats_proposal_and_inconsistent_instructions(self):
        for text in ("我有打印机但不会焊接","不允许焊接","我没有电烙铁","全程免焊"):
            requirements=[{"text":text}]
            self.assertTrue(m6_systems._solder_limit(requirements))
            checks=[]
            report=dict(design=dict(parts=[]),measurements=dict(parts={}),requirements=requirements)
            m6_systems._power(dict(self.spec,can_solder=True),report,checks)
            self.assertEqual(next(c["status"] for c in checks if c["id"]=="system/solder"),"fail")
            self.assertFalse(m6_systems._solder_limit(requirements+[{"text":"现在我可以焊接了"}]))
        self.spec.update(solder=False,connection="必须自行焊接排针。")
        self.build()
        self.assertEqual(next(c["status"] for c in self.report["checks"] if c["id"]=="system/solder"),"fail")

    def test_complete_circuit_guide_package_and_inspection_agree(self):
        result=self.build()
        self.assertEqual(result["status"],"pass",result)
        self.assertEqual(result["physical_status"],"pending")
        self.assertEqual(result["required"],["logic.pos","logic.neg","drive.pos","drive.neg","drive.signal"])
        guide=self.manual()
        for file in (guide,(self.stage/"build-guide.md").read_text(encoding="utf-8")):
            self.assertIn("清单第 1 行 双芯可拔接头",file)
            self.assertIn("pos → VSYS",file)
            self.assertIn("从驱动侧拔出",file)
            self.assertIn("单独接电脑 USB",file)
        data=m6_trial._pack(self.stage,self.report)[0]
        with ZipFile(BytesIO(data)) as z:
            self.assertEqual(json.loads(z.read("wiring.json"))["isolation"],result)
            tests=json.loads(z.read("workshop.json"))["tests"]
            test=next(r for r in tests if r["id"]=="isolation")
            self.assertEqual(test["status"],"untested")
            self.assertEqual(test["parts"],["logic","drive"])

    def test_pending_lead_checks_use_the_same_terminal_name_as_the_wire_table(self):
        self.spec.update(solder=False,connection="使用预制线束。",
                         wire_routes=[{"from":"power.pos","to":"drive.pos","length_mm":150}])
        self.build()
        lead=next(c for c in self.report["checks"] if c["id"]=="system/wire/2")
        self.assertIn("drive.供电正",lead["name"])
        guide=self.manual()
        self.assertIn("drive.供电正 走线",guide)
        self.assertNotIn("drive.pos 走线",guide)
        self.assertNotIn("焊接条件和启动峰值",guide)
        self.assertEqual(self.report["systems"]["circuit"]["wire_lengths"][2]["to"],"drive.pos")

    def test_one_press_simulation_follows_the_program_into_the_packet(self):
        self.spec["control"]["enable"].update(mode="once_low",cycles=3)
        self.build()
        guide=self.manual()
        fw=self.report["systems"]["firmware"]
        run=fw["virtual_io"]
        self.assertEqual(run["status"],"pass")
        self.assertEqual(run["physical_status"],"pending")
        self.assertIn(m6_control.virtual_run_note(run),guide)
        with ZipFile(BytesIO(m6_trial._pack(self.stage,self.report)[0])) as z:
            packet=json.loads(z.read("workshop.json"))
            self.assertEqual(packet["virtual_io"],run)
            self.assertEqual(run["source_sha256"],file_hash(self.stage/"main.py"))
            self.assertEqual(packet["physical_status"],"untested")
        fw["virtual_io"]["cycles"]=4
        with self.assertRaisesRegex(ValueError,"模拟指令"):
            m6_trial._pack(self.stage,self.report)

    def test_one_power_sequence_survives_mixed_installation_notes(self):
        # A real design supplied two incompatible ways to power up after USB.
        self.spec["connection"]=(
            "供电线穿后盖6mm孔，留80mm维修余线。外电正经J1第1芯到板VSYS，负极经第2芯到板GND。"
            "GP8经J2的PWM到舵机信号。按钮先锁螺母再焊，NO接GP9，COM只接板GND。白线只穿第二格。"
            "第一次下载：仅接电脑USB，将校准副本保存为main.py。拔电脑USB，断电复接J1、J2，最后接独立外电。"
            "第二次下载：用正式main.py覆盖校准副本，断电复接J1、J2，最后接外电。")
        self.rows[1]["location"]="背视右侧J2。固定半V+接外电正、GND接外电负、PWM接GP8。断电后扶住护套解锁上拔，复接按实际针序及防反键定位。"
        original=deepcopy(self.spec)
        self.build()
        self.report["design"]["assumptions"]=[
            "步骤3｜装机：后盖敞开，先装舵机并锁A1、A2，再装控制板和电容。暂不装舵盘和活动翼。",
            "步骤6｜空载校准：电脑USB已拔、外电未接时，按标记复接J1、J2。最后接独立5V外电。",
            "步骤8｜恢复运行：先复接J1、再复接J2，最后接独立外电。断电后按向外偏离竖直下垂36°安装舵盘，锁C，再装翼及B1、B2，不强扭减速齿轮。"]
        guide=self.manual()
        self.assertEqual(self.spec,original)
        with ZipFile(BytesIO(m6_trial._pack(self.stage,self.report)[0])) as z:
            wiring=json.loads(z.read("wiring.json"))
            manual=z.read("workshop.md").decode("utf-8")
        self.assertEqual(wiring["commissioning"],self.report["systems"]["circuit"]["commissioning"])
        self.assertIn("停发不会主动回位",wiring["commissioning"][-1]["text"])
        for body in (guide,manual,(self.stage/"build-guide.md").read_text(encoding="utf-8")):
            for item in ("复接J1","复接J2","最后接独立","固定控制板前先下载","步骤6｜空载校准"):
                self.assertNotIn(item,body)
            for item in ("80mm","板VSYS","板GND","GP8经J2","NO接GP9","GPIO8","GPIO9","白线只穿第二格",
                         "固定半V+接外电正","GND接外电负","先锁螺母再焊","针序及防反键"):
                self.assertIn(item,body)
            self.assertEqual(body.count("仅测控制板 logic"),2)
            self.assertLess(body.index("仅测控制板 logic"),body.index("只接该路空载舵机"))
            self.assertLess(body.index("只接该路空载舵机"),body.index("恢复未改动的本版原程序"))
            self.assertLess(body.index("恢复未改动的本版原程序"),body.rindex("仅测控制板 logic"))
            self.assertLess(body.rindex("仅测控制板 logic"),body.index("按运行接线接回全部受控模块"))
        for item in ("锁A1、A2","暂不装舵盘","向外偏离竖直下垂36°安装舵盘","锁C","B1、B2","不强扭减速齿轮"):
            self.assertIn(item,manual)

    def test_recheck_the_order_even_when_both_copies_of_wiring_agree(self):
        self.build()
        guide=self.manual()
        path=self.stage/"workshop.md"
        for modified in (guide.replace("仅测控制板 logic","直接复接全部负载"),
                         guide+"\n第一次下载后立即接上所有受控模块。\n"):
            path.write_text(modified,encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"工序"):
                m6_trial._pack(self.stage,self.report)
        path.write_text(guide,encoding="utf-8")
        circuit=self.report["systems"]["circuit"]
        circuit["commissioning"][1]["connected"].append("drive")
        path=self.stage/"wiring.json"
        record=json.loads(path.read_bytes())
        record["commissioning"]=circuit["commissioning"]
        path.write_text(json.dumps(record),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"工序"):
            m6_trial._pack(self.stage,self.report)

    def test_unrelated_systems_keep_prior_wiring(self):
        self.spec.pop("isolation")
        self.spec["control"].pop("enable")
        self.assertIsNone(self.build())
        self.assertNotIn("isolation",json.loads((self.stage/"wiring.json").read_bytes()))
        self.assertNotIn("板端隔离",self.manual())

    def test_same_physical_marks_in_the_two_guides_and_export_without_rewriting_net_ids(self):
        # No explicit component terminals: the isolation pins are the only
        # structured source of the receiver's physical markings.
        self.spec["components"][1].pop("terminals")
        self.rows[1]["pins"]={"pos":"V+","neg":"V−","signal":"S"}
        result=self.build()
        self.assertEqual(result["status"],"pass",result)
        self.assertEqual(result["terminal_map"],{"logic.pos":"VSYS","logic.neg":"GND","drive.pos":"V+",
                                                 "drive.neg":"V−","drive.signal":"S"})
        self.assertEqual(result["physical_status"],"pending")
        guide=self.manual()
        with ZipFile(BytesIO(m6_trial._pack(self.stage,self.report)[0])) as packet:
            wiring=json.loads(packet.read("wiring.json"))
            exported=packet.read("workshop.md").decode("utf-8")
        self.assertEqual(wiring["isolation"]["terminal_map"],result["terminal_map"])
        self.assertEqual(wiring["wires"][0]["to"],"logic.pos")
        self.assertIn(["logic.GPIO8","drive.signal"],wiring["signals"])
        for body in (guide,exported,(self.stage/"build-guide.md").read_text(encoding="utf-8")):
            for item in ("logic.VSYS","logic.GND","drive.V+","drive.V−","drive.S","logic.GPIO8 → drive.S"):
                self.assertIn(item,body)
            for item in ("drive.pos","drive.neg","drive.signal","logic.pos","logic.neg"):
                self.assertNotIn(item,body)

    def test_power_pin_cannot_be_a_signal_an_occupied_gpio_or_an_incompatible_rail(self):
        self.spec["components"][1].pop("terminals")
        # Both output and dry-contact input are reserved even if their pins
        # are written with another alias, case, leading zeros or spacing.
        for pin in ("GP8","GPIO8","gp 08","GPIO_9","GP9","PWM","S","V−","3V3","3.3 V","+12V"):
            with self.subTest(pin=pin):
                self.rows[0]["pins"]["pos"]=pin
                result=self.build()
                self.assertEqual(result["status"],"fail",result)
                self.assertFalse(self.report["systems"]["firmware"]["generated"])
                self.assertEqual(result["terminal_map"],{})
        for pin in ("+5V","5.0 V","5V0","VSYS"):
            self.rows[0]["pins"]["pos"]=pin
            self.assertEqual(self.build()["status"],"pass")

    def test_swapped_pwm_and_vplus_fail_even_when_no_terminals_were_declared(self):
        self.spec["control"]["outputs"][0]["port"]="PWM"
        self.rows[1]["pins"]={"pos":"PWM","neg":"GND","PWM":"V+"}
        result=self.build()
        self.assertEqual(result["status"],"fail",result)
        self.assertIn("drive.pos",str(result["errors"]))
        self.assertIn("drive.PWM",str(result["errors"]))
        self.assertFalse(self.report["systems"]["firmware"]["generated"])
        self.rows[1]["pins"]={"pos":"V+","neg":"GND","PWM":"PWM"}
        self.assertEqual(self.build()["status"],"pass")

    def test_unclear_labels_keep_the_isolation_gate_open(self):
        self.rows[1]["pins"]={"pos":"1","neg":"2","signal":"蓝色"}
        result=self.build()
        self.assertEqual(result["status"],"pending")
        self.assertIn("无法确定用途",str(result["issues"]))
        self.assertNotIn("drive.pos",result["terminal_map"])
        guide=self.manual()
        self.assertIn("暂停永久焊接",guide)
        self.assertIn("drive.pos（标记待核）",guide)
        self.assertNotIn("drive.1",guide)
        with ZipFile(BytesIO(m6_trial._pack(self.stage,self.report)[0])) as packet:
            self.assertIn("板端隔离尚未核清",packet.read("00-试制须知.txt").decode("utf-8-sig"))

    def test_legacy_missing_is_explicitly_blocked_in_guide_without_suppressing_draft(self):
        self.spec.pop("isolation")
        result=self.build()
        self.assertEqual(result["status"],"pending")
        self.assertEqual(result["required"],result["missing"])
        self.assertTrue(self.report["systems"]["firmware"]["generated"])
        guide=self.manual()
        self.assertIn("暂停永久焊接",guide)
        self.assertIn("logic.pos、logic.neg",guide)
        data=m6_trial._pack(self.stage,self.report)[0]
        with ZipFile(BytesIO(data)) as z:
            self.assertIn("板端隔离尚未核清",z.read("00-试制须知.txt").decode("utf-8-sig"))
            self.assertEqual(json.loads(z.read("wiring.json"))["isolation"]["status"],"pending")

    def test_missing_terminal_location_and_unknown_pack_count_stay_open(self):
        self.rows[1]["pins"].pop("signal")
        self.rows[0].pop("location")
        self.items[0].update(quantity="1包",pack_count=99)
        result=self.build()
        self.assertEqual(result["status"],"pending")
        self.assertEqual(result["missing"],["drive.signal"])
        self.assertIn("拔插位置",str(result["issues"]))
        self.assertIn("可拔件数量",str(result["issues"]))

    def test_wrong_part_unknown_endpoint_reversed_polarity_and_bom_conflicts_stop_firmware(self):
        original=deepcopy(self.rows[0])
        for change in (dict(part="power"),dict(line=99),dict(name="错误名称"),
                       dict(pins={"pos":"GND","neg":"VSYS"}),dict(pins={"pos":"VBUS","neg":"GND"}),
                       dict(pins={"VCC":"VSYS","neg":"GND"})):
            with self.subTest(change=change):
                self.rows[0]=dict(original,**change)
                self.assertEqual(self.build()["status"],"fail")
                self.assertFalse(self.report["systems"]["firmware"]["generated"])

    def test_same_endpoint_same_label_and_existing_powered_part_cannot_count_twice(self):
        original=deepcopy(self.rows)
        self.rows.append(deepcopy(self.rows[0]))
        self.assertEqual(self.build()["status"],"fail")
        self.rows[:]=deepcopy(original)
        self.rows[1]["pins"]["signal"]="GND"
        self.assertEqual(self.build()["status"],"fail")
        self.rows[:]=original
        self.items[0]["part"]="logic"
        self.assertEqual(self.build()["status"],"fail")

    def test_header_consumes_one_lead_per_pin_across_rows(self):
        self.rows[0]["method"]="header"
        self.rows[0]["pins"]={"pos":"VSYS"}
        self.rows.append(dict(self.rows[0],pins={"neg":"GND"}))
        self.items[0]["quantity"]="1根"
        self.assertEqual(self.build()["status"],"fail")
        self.items[0]["quantity"]="2根"
        self.assertEqual(self.build()["status"],"pass")

    def test_reject_changed_workshop_purchase_line_or_missing_disconnect_instructions(self):
        self.build()
        guide=self.manual()
        path=self.stage/"workshop.json"
        original=json.loads(path.read_bytes())
        for change in (dict(needed="2套"),dict(name="普通裸线"),dict(line=4)):
            altered=deepcopy(original)
            altered["buy"][0].update(change)
            path.write_text(json.dumps(altered),encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"隔离|断开位置"):
                m6_trial._pack(self.stage,self.report)
        path.write_text(json.dumps(original),encoding="utf-8")
        (self.stage/"workshop.md").write_text(guide.replace("红接正","位置未核"),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"断开位置"):
            m6_trial._pack(self.stage,self.report)
