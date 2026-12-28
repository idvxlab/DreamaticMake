"""Purchased stock, post-machining dimensions and planner decisions stay distinct."""
import csv
from io import StringIO
from unittest import TestCase

from zhizao import m2_processing as process, m2_requirements, m2_sourcing, m6_assembly, m6_workshop, m6_trial


def item(text="加工后头径3.5至3.6mm",basis="design"):
    return dict(part="",name="安装自攻螺钉",quantity="2颗",specified="",urls=[],
                detail="毛坯选十字盘头，原头径4.4mm、高1.6mm。加工后头径3.55±0.05mm，按图验收。",
                specs=[dict(value="直径2.6mm",basis="assumption"),
                       dict(value="头下长度8mm",basis="assumption"),dict(value=text,basis=basis)])


def values(r):
    hardware=dict(line=1,name=r["name"],kind="self_tap",diameter_mm=2.6,length_mm=8,head_diameter_mm=3.6,head_height_mm=1.6)
    return dict(items=[r],design=dict(systems=dict(fasteners=[hardware]),layout={"slots":[]}),
                requests=[],checks=[],interfaces={})


class Processing(TestCase):
    def test_limits_are_not_inferred_from_copy_or_a_weak_source(self):
        for text in ("加工后头径3.5 至 3.6 mm","定径后头部直径3.55±0.05毫米","车削后螺钉头部外径3.50mm～3.60mm"):
            self.assertEqual(process.head_diameter(item(text)),dict(min_mm=3.5,max_mm=3.6,value=text,basis="design"))
        for text in ("加工后头径3.6至3.5mm","加工后头径3.55mm","加工后头径3.55±4mm","加工后头径3.5～3.6cm",
                     "产品名3.5～3.6mm","加工后头径3.5至3.6mm参考"):
            self.assertIsNone(process.head_diameter(item(text)))
        self.assertIsNone(process.head_diameter(item(basis="assumption")))
        r=item()
        r["specs"].append(dict(value="加工后头径3.4～3.9mm",basis="design"))
        self.assertIsNone(process.head_diameter(r))
        self.assertIn("未核清",process.note(r))

    def test_public_and_sku_constraints_only_use_the_blank(self):
        w=dict(requests=["采购紧固件"],layout={"slots":[]})
        for r in (item(),item(basis="assumption"),item("加工后头径3.6mm")):
            public=m2_sourcing.need(r,w)
            self.assertNotIn("加工后",public["query"])
            self.assertEqual(public["specs"],r["specs"])
            q,ctx=m2_sourcing.search_plan(r,values(r),w)
            self.assertFalse(any(s in q for s in ("加工后","3.6","3.5")))
            hard={f["label"] for f in ctx["requirements"] if f["hard"]}
            self.assertEqual(hard,{"头部直径=4.4 mm","头部高度=1.6 mm","外径=2.6 mm","长度=8 mm","自攻螺纹"})

    def test_blank_and_acceptance_appear_in_separate_columns(self):
        r=item()
        source=values(r)
        design=source["design"]
        report=dict(design=design,integration=dict(layout=design["layout"]),checks=[],measurements={})
        row,=m6_workshop._buy({"source_items":[m2_sourcing.need(r,{"requests":[]})]},1,report)
        labels,note=m6_workshop.buy_text(row)
        self.assertIn("毛坯核对",labels)
        self.assertIn("4.4 mm",labels)
        self.assertNotIn("3.6",labels)
        self.assertIn("3.5～3.6 mm",note)
        self.assertEqual(row["status"],"pending")
        actual=list(csv.reader(StringIO(m6_trial._bill([row]).decode("utf-8-sig"))))[1]
        self.assertEqual(actual[11:13],[labels,note])

    def test_only_associated_tools_hold_for_external_processing(self):
        def group(line):
            hole=dict(center=[0,0,0],tools={"plate":{"path":f"tool{line}"}},status="pass",insert_toward="+Z")
            return dict(line=line,holes=[hole],head="plate",a="plate",b="base",axis="z",
                        status="pass",name="盘头自攻",diameter_mm=2.6,length_mm=8)
        rows=dict(groups=[group(1),group(2)])
        original,holds=m6_assembly._fasteners(rows,True)
        self.assertEqual(holds,set())
        plan,holds=m6_assembly._fasteners(rows,True,{1:process.note(item())})
        self.assertEqual(holds,{"tool1"})
        self.assertIn("先验收加工件",plan["tool1"])
        self.assertIn("3.5～3.6 mm",plan["tool1"])
        self.assertEqual(plan["tool2"],original["tool2"])

    def test_standard_heads_still_get_the_mating_size(self):
        r=item()
        r.update(detail="普通盘头",specs=[])
        req=m2_requirements.build(r,**values(r))
        self.assertFalse(process.note(r))
        self.assertEqual([s["value"] for s in req["requirements"] if s["key"]=="head_diameter"],[3.6])
