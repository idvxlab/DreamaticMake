"""The workshop, CSV and workbench must convey the same revision of a need."""
from copy import deepcopy
import csv
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from zhizao import m1_integration, m2_purchase, m6_trial, m6_workshop
from zhizao.m2_purchase_notes import selection_note


class PurchaseAdvice(TestCase):
    def setUp(self):
        self.store=SimpleNamespace(base=Path("sample"))
        self.items=[
            dict(name="直流微型电机",part="drive",quantity="1件",query="直流微型电机",specified="",
                 specs=[dict(value="5V供电",basis="design")],detail="带匹配的齿轮和护套；暂按5V峰值不超过1.5A选。",urls=[]),
            dict(name="两芯接插件",part="",quantity="1套",query="两芯接插件",specified="",
                 specs=[dict(value="两芯防反插",basis="design")],detail="P3两侧各建议至少110mm，包含绝缘套。",urls=[]),
            dict(name="接线辅料",part="",quantity="1套",query="接线辅料",specified="",
                 specs=[dict(value="电源线22至24AWG",basis="assumption")],
                 detail="红黑各0.4m，另配标识贴、热缩管，插接线另计。",urls=[])]
        layout=dict(strategy="hardware_first",slots=[],supplies=[])
        self.circuit=dict(connection="板至P3两线各暂留125mm，感应器至P4两线各暂留200mm。电容至P3支路约80mm。",
                          isolation=dict(points=[dict(name="两芯接插件",line=2,bound=True,location="P3在盖板下方")]))
        component=dict(part="drive",role="actuator",v=5,peak_a=1.2,basis="峰值不高于1.2A。")
        self.report=dict(base=1,revision=2,project="sample",checks=[],measurements={},
                         integration=dict(layout=layout,bill_hash=m1_integration._bill_hash(self.items)),
                         design=dict(parts=[dict(id="drive")],systems=dict(components=[component])),
                         systems=dict(project="sample",revision=2,circuit=self.circuit))
        self.state=dict(revision=2,purchase=dict(entry=1,source_revision=1,revision=2,platforms=[],
                        items=self.items,notes=[],receipts=[],offline=True))

    def sheet(self):
        with patch("zhizao.m2_interfaces.pins",return_value={}):
            return m2_purchase.view(self.store,self.state,self.report)[1]["items"]

    def test_one_bill_in_three_views_does_not_rewrite_the_order_or_claim_verification(self):
        before=deepcopy((self.report,self.state))
        rows=m6_workshop._buy(dict(source_items=self.items),1,self.report)
        sheet=self.sheet()
        out=[]
        m6_workshop._materials(out,dict(inventory=[],buy=rows,budget=dict(status="pass")))
        guide="\n".join(out)
        csv_rows=list(csv.reader(StringIO(m6_trial._bill(rows).decode("utf-8-sig"))))[1:]
        self.assertEqual(len(csv_rows),len(rows))
        for row,view,cells in zip(rows,sheet,csv_rows):
            self.assertEqual(row["status"],"pending")
            self.assertEqual(view["detail"],row["selection_note"])
            self.assertEqual(cells[12],row["selection_note"])
            self.assertIn(cells[12],guide)
            self.assertIn(cells[11],guide)
        for text in (guide,str(rows),str(sheet),str(csv_rows)):
            self.assertNotIn("1.5A",text)
            for keyword in ("峰值电流≤1.2 A","齿轮和护套","110mm","板至P3两线各暂留125mm","红黑各0.4m","热缩管"):
                self.assertIn(keyword,text)
            self.assertNotIn("200mm",text)
            self.assertNotIn("80mm",text)
        self.assertEqual(before,(self.report,self.state))

    def test_unrelated_stale_and_ambiguous_wiring_is_not_a_purchase_condition(self):
        for key in ("bill","revision","project","draft","line","name","unbound","duplicate"):
            with self.subTest(key=key):
                self.setUp()
                point=self.circuit["isolation"]["points"][0]
                if key=="bill":
                    self.report["integration"]["bill_hash"]="0"*64
                elif key=="draft":
                    self.state["purchase"]["batch"]="draft"
                    self.state["work"]=dict(revision=2,order_id="draft",draft=self.report["design"])
                elif key in ("revision","project"):
                    self.report["systems"][key]=0
                elif key=="duplicate":
                    self.circuit["isolation"]["points"].append(dict(point,line=3))
                else:
                    point["bound" if key=="unbound" else key]=False
                self.assertEqual(self.sheet()[1]["detail"],self.items[1]["detail"])

    def test_only_superseded_explicit_trials_yield_to_same_scope_hard_bounds(self):
        for value,criterion in (("暂按外径不超过2cm选","外径≤18 mm"),
                                ("暂按额定电流不低于500mA选","额定电流≥0.8 A"),
                                ("暂按峰值不超过800mA选","峰值电流<0.8 A")):
            self.assertIn("原试选",selection_note(value,[criterion]))
        limits=["工作电压=5 V","峰值电流≤1.2 A"]
        for note in ("暂按5V峰值不超过1200mA选","暂按5V峰值不超过0.9A选","暂按6V峰值不超过1.5A选",
                     "暂按5V额定电流不超过1.5A选","相邻支路暂按5V峰值不超过1.5A选","实测5V峰值1.5A",
                     "用户指定5V峰值不超过1.5A","图纸限定峰值不超过1.5A","厂家手册建议按峰值不超过1.5A选",
                     "暂按5V峰值不超过1.5A选，另配两根引线"):
            self.assertEqual(selection_note(note,limits),note)
        for criteria in ([],["峰值电流≤1.2 A"],[*limits,"工作电压=6 V"],[*limits,"峰值电流≤1.1 A"]):
            old=self.items[0]["detail"]
            self.assertEqual(selection_note(old,criteria),old)

    def test_archived_row_without_layout_survives_and_raw_legacy_note_is_never_mutated(self):
        old=m6_workshop._buy(dict(source_items=self.items),1)[0]
        self.assertEqual(old["selection_note"],self.items[0]["detail"])
        self.assertIn("1.5A",m6_trial._bill([old]).decode("utf-8-sig"))
        old["criteria"]=["工作电压=5 V","峰值电流≤1.2 A"]
        before=deepcopy(old)
        self.assertNotIn("1.5A",m6_trial._bill([old]).decode("utf-8-sig"))
        self.assertEqual(before,old)
