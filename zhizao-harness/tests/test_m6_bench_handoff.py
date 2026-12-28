"""An isolated, two-axis assembly with separate power and signal leads."""
from copy import deepcopy
import unittest

from zhizao import m6_assembly, m6_control, m6_workshop


class BenchHandoff(unittest.TestCase):
    def setUp(self):
        fw=dict(controller="board",generated=True,enable=dict(part="key",mode="once_low",cycles=2),
                signals=[["key.NO","board.GPIO5"],["key.COM","board.GND"]],
                outputs=[dict(part=part,pin=n,kind="servo",joint_evidence=dict(parts=[part+"_arm"]))
                         for part,n in (("left",3),("right",4))],
                calibration=dict(offline_button=dict(pin=5),channels=[dict(pin=3),dict(pin=4)]))
        points=[dict(part=part,line=line,name=name,location=location,bound=True)
                for part,line,name,location in (("board",1,"板端插头","上方"),
                     ("left",2,"电源线","正极"),("left",2,"电源线","负极"),
                     ("left",3,"信号线","侧面"),("right",4,"三芯插头","底部"))]
        self.circuit=dict(solder=False,isolation=dict(status="pass",points=points),
                          commissioning=m6_control.commissioning(fw),
                          wire_plan=dict(segments=[{"route":"via","from":"board.pos","to":"junction"}]))
        self.report=dict(systems=dict(circuit=self.circuit,firmware=fw))
        self.steps=[dict(kind="place",part="left_arm",moving=["left_arm"],
                         installed=["board","left","right","junction"])]

    def checkpoint(self):
        return m6_assembly._checkpoint(self.report,self.steps,{"key"})[1]

    def test_return_must_be_measured_at_both_walkthrough_and_bench(self):
        self.circuit["wire_plan"]["return_checks"]=[dict(board="board",relay="junction",
            power=[dict(kind="power",index=1)],signal=[dict(kind="signal",index=2)],
            disconnect=dict(line=1),status="pending")]
        self.circuit["isolation"]["required"]=["board.neg","board.pos"]
        self.circuit["components"]=["board","junction"]
        self.report["design"]={"parts":[{"id":"board"},{"id":"junction"}]}
        self.assertIn("电源2、信号3 可能共用板端回线","".join(self.checkpoint()["notes"]))
        test=next(row for row in m6_workshop._bench(self.report) if row["id"]=="isolation")
        self.assertEqual(test["parts"],["board","junction"])
        self.assertEqual(test["status"],"untested")
        self.assertIn("清单第 1 行",test["criterion"])
        self.assertIn("测板地与外电负端是否仍导通",test["criterion"])

    def test_each_connector_has_its_own_line_and_each_step_uses_only_its_devices(self):
        before=deepcopy(self.report)
        gate=self.checkpoint()
        self.assertIn("left（清单第 2 项） · 电源线 · 正极",gate["notes"])
        self.assertIn("left（清单第 2 项） · 电源线 · 负极",gate["notes"])
        self.assertIn("left（清单第 3 项） · 信号线 · 侧面",gate["notes"])
        board="board（清单第 1 项）"
        left="left（清单第 2 项、清单第 3 项）"
        right="right（清单第 4 项）"
        for idx,loads in enumerate(([left],[right],[left,right])):
            rows=gate["schedule"][idx*3:idx*3+3]
            self.assertEqual([r[2] for r in rows],["全部拔开",board,"、".join([board,*loads])])
        self.assertEqual([r[0] for r in gate["schedule"]],[r["program"] for r in self.circuit["commissioning"]])
        self.assertEqual(self.report,before)
        self.circuit["commissioning"].reverse()
        self.assertIsNone(m6_assembly._checkpoint(self.report,self.steps,{"key"}))

    def test_bench_precedes_all_mechanical_steps_and_keeps_electrical_interlocks(self):
        old=self.checkpoint()
        index,gate=m6_assembly._checkpoint(self.report,self.steps,{"key"},bench_first=True)
        self.assertEqual(index,0)
        self.assertFalse(gate["installed"])
        self.assertIsNone(gate["view_from"])
        self.assertTrue(gate["hold"])
        self.assertIn("机外下载",gate["title"])
        notes="".join(gate["notes"])
        for text in ("暂不装壳","控制板 board","触发件 key","空载执行器 left、right",
                     "接线件 junction","先试插","重新接线后先复查","确认无残压"):
            self.assertIn(text,notes)
        self.assertNotIn("留在原位",notes)
        for field in ("power","schedule","focus"):
            self.assertEqual(gate[field],old[field])

    def test_installed_preassembled_and_loose_parts_have_separate_instructions(self):
        self.steps[0]["installed"]=["left"]
        index,gate=m6_assembly._checkpoint(self.report,self.steps,{"right","key"})
        self.assertEqual(index,0)
        self.assertEqual(gate["installed"],["left"])
        notes="".join(gate["notes"])
        self.assertIn("已就位 left。留在原位",notes)
        self.assertIn("机外预装件 key、right。",notes)
        self.assertIn("尚未定位 board、junction。仅将这些散件",notes)
        self.assertIn("执行器本体保持固定，只脱开传动",notes)
        self.assertNotIn("机外分别固定控制板、空载执行器",notes)
        old=m6_assembly._checkpoint(self.report,self.steps,{"right","key"},placement_aware=False)[1]
        self.assertIn("机外分别固定控制板、空载执行器","".join(old["notes"]))
        for field in ("power","schedule","focus","installed"):
            self.assertEqual(gate[field],old[field])

    def test_reference_gate_still_stops_when_every_part_is_in_the_assembly(self):
        self.steps[0].update(kind="reference",moving=[])
        self.steps[0]["installed"].append("key")
        gate=self.checkpoint()
        self.assertTrue(gate["hold"])
        notes="".join(gate["notes"])
        self.assertIn("传动安装次序待核",notes)
        self.assertNotIn("尚未定位",notes)
        self.assertNotIn("机外预装件",notes)
        self.assertIn("无法确认时停止",notes)

    def test_unbound_or_unplaced_dependencies_do_not_borrow_a_sibling_line(self):
        self.circuit["isolation"]["points"][3]["bound"]=False
        self.steps[0]["installed"].remove("junction")
        gate=self.checkpoint()
        notes="\n".join(gate["notes"])
        for phrase in ("清单待核","未解决前不要接电脑 USB 或通电","尚未定位 junction",
                       "预装组稳放在机旁","正式进线还没装好时","拆除临时线"):
            self.assertIn(phrase,notes)
        self.assertNotIn("清单第 3 项",notes)
        self.assertIn("清单待核",gate["schedule"][2][2])

    def test_instruments_follow_the_test_plan_and_never_change_the_bill(self):
        data=dict(tests=[dict(id=k) for k in ("power_off","signals","unloaded")],buy=[],budget={})
        before=deepcopy(data)
        guide="\n".join(m6_workshop._bench_tools(data,self.report))
        for text in ("自备、借用或另购","不计入产品备料和预算","万用表","限流","启动峰值","测温",
                     "示波器","舵机脉宽","免焊预制测试线","禁止电脑 USB 与外部电源同时供电"):
            self.assertIn(text,guide)
        self.assertEqual(data,before)
        self.assertFalse(m6_workshop._bench_tools(data,{}))
        plain={"systems":{"circuit":{"solder":True}}}
        data["tests"]=[dict(id="power_off")]
        guide="\n".join(m6_workshop._bench_tools(data,plain))
        self.assertIn("万用表",guide)
        for text in ("限流","示波器","舵机","免焊"):
            self.assertNotIn(text,guide)
