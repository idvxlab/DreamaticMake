"""A normally open contact can be actuated by a magnet, a lever or a button."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile
import json

from zhizao import cad_viewer, m1, m6_avr, m6_control, m6_input, m6_virtual_io
from zhizao.m1_store import Store
if __package__:
    from .test_integrated_build import proposal
    from .test_m6_avr import declarations
else:
    from test_integrated_build import proposal
    from test_m6_avr import declarations


class ContactLanguage(TestCase):
    def test_component_name_can_describe_the_actuator_but_never_define_the_wiring(self):
        gate=dict(part="switch07",dry_contact=True)
        for name,kind in [("抽屉式干簧管","magnetic_contact"),("门磁感应开关","magnetic_contact"),
                          ("限位开关","contact"),("无源触点","contact"),("面板按钮",None)]:
            report=dict(design=dict(parts=[dict(id="other",name="按钮"),dict(id="switch07",name=name)]))
            self.assertEqual(m6_input.presentation(gate,report).get("input_kind"),kind)
            self.assertEqual(m6_input.presentation(dict(gate,dry_contact=False),report)["input_kind"],"signal")
        self.assertEqual(m6_input.presentation(gate,{}),{"input_kind":"contact"})
        self.assertEqual(m6_input.presentation(dict(gate,part="key"),{}),{})

    def test_new_contact_and_old_button_packets_use_the_same_program(self):
        prop=proposal()
        plan=prop["systems"]["control"]
        plan["enable"]["part"]="probe"
        parts={"cpu":dict(role="controller",logic_v=3.3),
               "drive":dict(role="actuator",logic_v=3.3,terminals={})}
        with TemporaryDirectory() as tmp:
            stage=Path(tmp)
            fw=m6_control.build(stage,plan,parts,[],motion=prop["motion"])
            source=(stage/"main.py").read_bytes()
            self.assertIn("probe NO 接 GPIO10", "\n".join(m6_control.calibration_guide(fw)))
            self.assertIn("持续闭合",fw["virtual_io"]["summary"])
            old=deepcopy(fw)
            del old["input_kind"]
            self.assertIn("短按",m6_virtual_io.evaluate(old,source)["summary"])
            self.assertEqual(m6_control.calibration_copy(source,old,8),m6_control.calibration_copy(source,fw,8))

    def test_non_button_avr_keeps_its_terminal_and_signal_sequence(self):
        raw,_,_,_=declarations()
        gate=raw["enable"]
        fw=dict(generated=True,compile=dict(status="pass"),enable=gate,controller="ctrl",
                outputs=[dict(pin=raw["outputs"][0]["pin"],part="motor")],input_kind="magnetic_contact")
        from unittest.mock import patch
        timing=dict(button_pin=gate["pin"],servo_pin=fw["outputs"][0]["pin"],period_ms=1000,
                    low_us=1100,high_us=1800,start_us=1100,home_ms=300,debounce_ms=30)
        with patch.object(m6_avr,"plan_for",return_value=timing):
            guide="\n".join(m6_avr.calibration(fw))
        self.assertIn(f"{gate['part']} NO 接 D{gate['pin']}",guide)
        self.assertIn("配对磁铁",guide)
        self.assertNotIn("按钮",guide)

    def test_magnetic_contact_reaches_one_archived_guide_wiring_preview_and_checks(self):
        candidate=proposal()
        # Leave the old test fixture's ID unchanged to catch ID-only classification.
        next(p for p in candidate["parts"] if p["id"]=="push")["name"]="常开磁簧开关"
        candidate["systems"]["prints"]=[dict(part=p,material="PLA",up="+Z") for p in ("arm","base")]
        actions=iter([candidate,dict(action="clarify",message="等待现场核对")])
        with TemporaryDirectory() as tmp:
            root=Path(tmp)/"contact"
            m1.execute(root,"ask","离线做一个闭合触点触发上下摆三次的电动玩具",planner=lambda _: (next(actions),{}))
            store=Store(root)
            stage,report=m1.checked_candidate(store,store.read())
            fw=report["systems"]["firmware"]
            self.assertEqual(fw["input_kind"],"magnetic_contact")
            self.assertEqual(fw["virtual_io"]["status"],"pass")
            self.assertEqual(fw["virtual_io"]["stages"][2]["label"],"短时闭合")
            self.assertEqual(fw["virtual_io"]["physical_status"],"pending")
            self.assertEqual(fw["virtual_io"],m6_virtual_io.evaluate(fw,(stage/"main.py").read_bytes()))
            workshop=json.loads((stage/"workshop.json").read_bytes())
            preview=cad_viewer.extract((stage/"preview.html").read_text("utf8"),report["design"])
            self.assertEqual(preview["trigger"]["input_kind"],"magnetic_contact")
            self.assertEqual(workshop["trigger"],preview["trigger"])
            self.assertEqual(workshop["firmware"]["input_kind"],"magnetic_contact")
            self.assertIn("配对磁铁",next(t["criterion"] for t in workshop["tests"] if t["id"]=="switch"))
            if fw["compile"]["status"]!="pass":
                self.assertFalse(report["trial"]["available"])
                return
            for file in ("workshop.md","build-guide.md","wiring.json","workshop.json"):
                text=(stage/file).read_text("utf8")
                self.assertNotRegex(text,r"按钮|短按|长按|按键|松开|手能按到")
                self.assertIn("磁控常开触点 push",text)
            guide=(stage/"workshop.md").read_text("utf8")
            for text in ("配对磁铁","靠近时应闭合","push NO 接 GPIO10","每次闭合后再断开才发指令",
                         "模拟触发一次","持续闭合","未烧录"):
                self.assertIn(text,guide)
            self.assertTrue(report["trial"]["available"],report["trial"])
            with ZipFile(stage/"trial.zip") as z:
                archived=z.read("workshop.md").decode("utf8")
                self.assertIn("\n".join(m6_control.calibration_guide(fw)).strip(),archived.replace("\r\n","\n"))
                self.assertIn("磁控常开触点",z.read("wiring.json").decode("utf8"))
            other=deepcopy(report)
            other["systems"]["firmware"]["input_kind"]="contact"
            self.assertIsNone(cad_viewer.trigger_timing(other,workshop["assembly_sha256"]))
