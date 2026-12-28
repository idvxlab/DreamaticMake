"""A button return and the external supply may share a board-side leg."""
from io import BytesIO
import json
from unittest import TestCase
from zipfile import ZipFile

from zhizao import m6_systems, m6_trial, m6_wire_lengths, m6_wire_plan
if __package__:
    from . import test_m6_isolation as iso
else:
    import test_m6_isolation as iso


class BoardReturn(TestCase):
    def setUp(self):
        f=self.f=iso.Isolation()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.spec["wire_routes"]=[
            {"from":"logic.neg","to":"power.neg","via":["rail"],"segment_lengths_mm":[150,None]},
            {"from":"trigger.COM","to":"logic.GND","via":["rail"],"segment_lengths_mm":[None,160]}]
        f.report={"project":"test","revision":3,"base":2,"checks":[],"interfaces":{},"requirements":[],
                  "design":{"title":"板端回路","parts":[dict(id="rail",name="分线端子")],"systems":f.spec},
                  "measurements":{"parts":{}}}

    def build(self):
        f=self.f
        return m6_systems.apply(f.stage,f.report,f.work)["circuit"]

    def test_same_board_and_relay_link_the_two_rows_without_merging_leads(self):
        f=self.f
        c=self.build()
        plan=c["wire_plan"]
        power=dict(kind="power",index=1,segment=0)
        signal=dict(kind="signal",index=2,segment=1)
        self.assertEqual(plan["return_checks"],[dict(board="logic",relay="rail",status="pending",
            power=[power],signal=[signal],disconnect={"point":1,"line":1})])
        runs=[s for s in plan["segments"] if power in s["refs"] or signal in s["refs"]]
        self.assertEqual([r["refs"] for r in runs],[[power],[signal]])
        self.assertEqual([r["disconnects"] for r in runs],[{"logic.neg":dict(point=1,line=1)},{}])
        self.assertEqual([r["length_mm"] for r in c["wire_lengths"] if r["length_mm"]],[150,160])
        self.assertEqual(c["isolation"]["physical_status"],"pending")
        check=next(r for r in f.report["checks"] if r["id"]=="system/wire/return/logic/rail")
        self.assertEqual(check["status"],"pending")
        manual=f.manual()
        for guide in (manual,(f.stage/"build-guide.md").read_text(encoding="utf-8")):
            self.assertIn("不要据此多接一根线",guide)
            self.assertIn("拔开清单第 1 行的板端负线",guide)
            self.assertIn("查清绕过断开点的路径并隔离",guide)
            self.assertIn("与信号3核对",next(row for row in guide.splitlines() if row.startswith("|电源2|logic.GND")))
            self.assertIn("与电源2核对",next(row for row in guide.splitlines() if row.startswith("|信号3|rail")))
            self.assertNotIn("共用回线",next(row for row in guide.splitlines() if row.startswith("|信号3|trigger.COM")))
        with ZipFile(BytesIO(m6_trial._pack(f.stage,f.report)[0])) as z:
            self.assertEqual(json.loads(z.read("wiring.json"))["wire_plan"],plan)
            self.assertIn(m6_wire_plan.blocker(c),json.loads(z.read("workshop.json"))["blockers"])

    def test_power_toward_board_and_unknown_mark_still_require_isolation(self):
        f=self.f
        f.spec["wires"][1].reverse()
        f.spec["wire_routes"][0]={"from":"power.neg","to":"logic.neg","via":["rail"]}
        f.rows[0]["pins"]["neg"]="待核"
        del f.spec["components"][1]["terminals"]
        c=self.build()
        self.assertEqual(c["wire_plan"]["return_checks"][0]["power"][0]["segment"],1)
        self.assertNotIn("logic.neg",c["isolation"]["terminal_map"])
        self.assertIn("logic.neg（标记待核）",f.manual())
        self.assertIn("确认隔离前勿接电脑或通电",m6_wire_plan.blocker(c))

    def test_equal_lengths_and_labels_or_a_common_upstream_node_are_insufficient(self):
        f=self.f
        f.report["design"]["parts"].append(dict(id="aux",name="另一端子"))
        f.spec["wire_routes"][1].update(via=["rail","aux"],segment_lengths_mm=[None,None,150])
        c=self.build()
        self.assertNotIn("return_checks",c["wire_plan"])
        self.assertIsNone(m6_wire_plan.blocker(c))
        self.assertNotIn("共用回线",f.manual())

    def test_unrelated_signal_device_and_unrouted_edges_are_not_board_returns(self):
        f=self.f
        c=self.build()
        c["components"]["other"]={"role":"controller"}
        for start,end,via in (("trigger.NO","logic.GND",["rail"]),("trigger.COM","other.GND",["rail"]),
                              ("trigger.COM","logic.GPIO1",["rail"]),("trigger.COM","logic.GND",[])):
            with self.subTest(start=start,end=end,via=via):
                routes=[f.spec["wire_routes"][0],{"from":start,"to":end,"via":via}]
                c["wire_lengths"]=m6_wire_lengths.evaluate(f.report,c,[[start,end]],routes,[])
                self.assertNotIn("return_checks",m6_wire_plan.plan(c))

    def test_missing_point_keeps_warning_without_borrowing_a_different_line(self):
        self.f.rows.pop(0)
        c=self.build()
        self.assertIsNone(c["wire_plan"]["return_checks"][0]["disconnect"])
        self.assertIn("先确定板端负线的可拔位置与物料",self.f.manual())

    def test_capacitor_tap_sharing_a_relay_does_not_supply_an_extra_board_ground(self):
        f=self.f
        f.spec["components"].append(dict(part="cap",name="电容",role="polarized_capacitor",
                                         max_v=10,capacitance_uf=100,parallel_to="logic"))
        f.spec["wires"].extend([["cap.pos","logic.pos"],["cap.neg","logic.neg"]])
        f.spec["wire_routes"].append({"from":"cap.neg","to":"logic.neg","via":["rail"]})
        c=self.build()
        self.assertEqual([r["index"] for r in c["wire_plan"]["return_checks"][0]["power"]],[1])
        warning=m6_wire_plan.blocker(c)
        self.assertIn("电容分支",warning)
        self.assertIn("板端回线",warning)
        self.assertIn(warning,f.manual())
        m6_trial._pack(f.stage,f.report)

    def test_repack_rejects_matching_copies_that_hide_the_possible_bypass(self):
        f=self.f
        c=self.build()
        f.manual()
        del c["wire_plan"]["return_checks"]
        path=f.stage/"wiring.json"
        path.write_text(json.dumps({**json.loads(path.read_bytes()),**c}),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"分段接线"):
            m6_trial._pack(f.stage,f.report)
