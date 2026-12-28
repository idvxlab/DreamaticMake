"""Static rectangular reserves inform trial fitting without certifying it."""
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from zhizao import m6_reserve_guidance, m6_workshop


class ReserveGuidance(TestCase):
    def setUp(self):
        parts=[dict(id=pid,name=name,offset=[0,0,0])
               for pid,name in (("board","控制板"),("frame","前壳"),("cap","电容"))]
        self.slot=dict(part="board",mount="frame",size=[12,21,15],step_mm=[10,20,12],access="从上方放入")
        self.row=dict(project="module",revision=3,part="board",reserved_mm=[12,21,15],status="clear",
                      tested=3,planned=27,blockers=["frame"],center_blockers=["frame"],
                      best=dict(min_mm=[-2,0,0],max_mm=[10,21,15],extra_min_mm=[2,0,0],extra_max_mm=[0,1,3]))
        self.integration=dict(project="module",revision=3,slots=[self.slot,
            dict(part="cap",mount="frame",size=[11,22,12],step_mm=[10,20,12],access="在板侧放入")],
            risks=["仍需核实款式和插拔位置。"],gaps=[])
        self.report=dict(project="module",revision=3,base=2,design=dict(title="显示模块",parts=parts,mates=[]),
                         measurements={"parts":{p["id"]:dict(size=[10,20,12]) for p in parts}},
                         checks=[],interfaces={},integration=self.integration)

    def build(self):
        with TemporaryDirectory() as root:
            stage=Path(root)
            work=dict(revision=2,order_id="receipt2",source_items=[],sourcing={})
            summary=m6_workshop.apply(stage,deepcopy(self.report),work)
            packet=json.loads((stage/"workshop.json").read_bytes())
            self.assertEqual(summary["blockers"],packet["blockers"])
            return packet,(stage/"workshop.md").read_text(encoding="utf-8")

    def test_legacy_unchanged_and_clear_preserves_installation_gates(self):
        legacy=self.build()
        self.integration["reserve_checks"]=[]
        self.assertEqual(self.build(),legacy)
        self.assertNotIn("reserve_checks",legacy[0]["installation"])
        self.assertNotIn("预留空间复核",legacy[1])
        self.integration["reserve_checks"]=[dict(self.row,note="卖家保证可装",raw_evidence="卖家保证可装")]
        packet,guide=self.build()
        for key in ("status","physical_status","blockers","assembly","tests","buy"):
            self.assertEqual(legacy[0][key],packet[key])
        self.assertEqual(packet["physical_status"],"untested")
        rows=packet["installation"]["reserve_checks"]
        self.assertEqual(rows,m6_reserve_guidance.records(self.report))
        self.assertIn("\n".join(m6_workshop.reserve_guide(rows)),guide)
        for text in ("仍需核实款式和插拔位置","零件位置不动","壳内边界、装入路径、插拔和弯线空间",
                     "控制板（board）","居中分配会与前壳（frame）重叠","−X 2 mm、+Y 1 mm、+Z 3 mm"):
            self.assertIn(text,guide)
        self.assertNotIn("卖家保证",str(rows)+guide)

    def test_overlapping_and_rebalanced_space(self):
        self.integration["reserve_checks"]=[dict(self.row,shared_with=["cap"])]
        packet,guide=self.build()
        self.assertIn("与电容（cap）的预留重叠，同一处空间不能重复计算",guide)
        self.assertNotIn("一种未见重叠",guide)
        self.assertTrue(any("控制板（board）" in s and "预留空间复核" in s for s in packet["blockers"]))
        self.integration["reserve_checks"]=[dict(self.row,rebalanced_with=["cap"])]
        new,guide=self.build()
        self.assertIn("已与电容（cap）的预留错开",guide)
        self.assertIn("+Z 3 mm",guide)
        self.assertEqual(packet["tests"],new["tests"])
        self.assertEqual(packet["status"],new["status"])
        self.assertFalse(any("预留空间复核" in s for s in new["blockers"]))

    def test_box_blockage_is_not_a_failed_physical_fit(self):
        self.integration["reserve_checks"]=[dict(self.row,status="obstructed",tested=27,best=None)]
        packet,guide=self.build()
        self.assertIn("试过的 27 种分配均有遮挡，涉及前壳（frame）",guide)
        self.assertIn("异形实物仍可能放得下",guide)
        self.assertEqual(packet["status"],"pending")
        self.assertEqual(packet["physical_status"],"untested")
        self.integration["reserve_checks"]=[dict(self.row,status="unknown",tested=1,best=None)]
        packet,guide=self.build()
        self.assertIn("尚未确认预留空间",guide)
        self.assertNotIn("均有遮挡",guide)
        self.assertTrue(any("预留空间复核" in s for s in packet["blockers"]))

    def test_oversize_reports_readback_excess_and_keeps_redesign_gate(self):
        self.integration["reserve_checks"]=[dict(self.row,status="oversize",tested=0,planned=0,best=None)]
        self.integration["gaps"]=["安装件需重排。"]
        self.slot["step_mm"]=[13.125,20,15.2]
        packet,guide=self.build()
        self.assertIn("X 方向超出 1.125 mm、Z 方向超出 0.2 mm",guide)
        self.assertEqual(packet["status"],"fail")

    def test_unmodeled_part_or_mount_stays_unknown_in_incomplete_candidate(self):
        self.slot.pop("step_mm")
        for missing in ("board","frame"):
            with self.subTest(missing=missing):
                self.report["design"]["parts"]=[dict(id=pid,name=pid,offset=[0,0,0])
                                                 for pid in ("board","frame","cap") if pid!=missing]
                self.report["measurements"]["parts"]={p["id"]:dict(size=[10,20,12])
                                                      for p in self.report["design"]["parts"]}
                self.integration["gaps"]=["board 尚未建模或缺少安装件 frame。"]
                self.integration["reserve_checks"]=[dict(self.row,status="unknown",tested=0,planned=0,
                                                         blockers=[],center_blockers=[],best=None)]
                packet,guide=self.build()
                self.assertIn("先补齐本版模型中的 "+missing,guide)
                self.assertEqual(packet["installation"]["reserve_checks"][0]["status"],"unknown")
                self.assertEqual(packet["status"],"fail")
                self.assertEqual(packet["physical_status"],"untested")
                self.integration["reserve_checks"]=[self.row]
                with self.assertRaises(ValueError):
                    self.build()

    def test_reject_unbound_or_inconsistent_evidence(self):
        for patch in (dict(project="other"),dict(revision=2),dict(part="frame"),dict(reserved_mm=[12,22,15]),
                      dict(status="obstructed",best=None),dict(best=None),dict(blockers=["stale"]),
                      dict(best=dict(self.row["best"],extra_max_mm=[0,-1,3]))):
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                self.integration["reserve_checks"]=[dict(self.row,**patch)]
                self.build()
        with self.assertRaises(ValueError):
            self.integration["reserve_checks"]=[self.row,self.row]
            self.build()
