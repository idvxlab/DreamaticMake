"""Offline stock/finish projections, including a released mixed-stage pattern."""
from copy import deepcopy
import csv
from io import StringIO
import json
from unittest import TestCase

from zhizao import (m2_processing as process, m2_requirements, m2_sourcing,
                    m2_study, m2_visual_assessment, m6_fasteners, m6_trial, m6_workshop)


def material(*specs,detail="",name="盘头自攻螺钉毛坯"):
    return dict(part="",quantity="2颗",name=name,detail=detail,urls=[],specified="",
                specs=[s if isinstance(s,dict) else dict(basis="design",value=s) for s in specs])


def source(item):
    hardware=dict(line=1,name=item["name"],kind="self_tap",diameter_mm=2.6,length_mm=8,
                  head_height_mm=1.6,head_diameter_mm=3.6)
    return dict(items=[item],design=dict(layout={"slots":[]},systems={"fasteners":[hardware]}),
                requests=[],checks=[],interfaces={})


def plan(item):
    return m2_sourcing.search_plan(item,source(item),dict(requests=["离线核对毛坯"]))


def group(item):
    g=dict(source(item)["design"]["systems"]["fasteners"][0],
           count=1,bom={"bound":True},errors=[],issues=[],
           holes=[dict(head_seat=dict(method="step_plane_ring",status="pass",bore_diameter_mm=2.9))])
    m6_fasteners._finish_head(g,[item])
    return g


class StockAndFinish(TestCase):
    def test_original_bill_keeps_both_stages_but_only_stock_reaches_discovery_and_selection(self):
        item=material("螺纹外径2.6mm","头下长度8mm","毛坯头径4.4mm","毛坯头高1.6mm",
                      "PH0十字盘头","加工后头径3.5至3.6mm","加工后头高1.6mm",
                      detail="逐颗夹持，成品头径3.5至3.6mm，保留十字槽。加工后去毛刺。")
        item["query"]="盘头螺钉 加工后头高1.6mm 成品头径3.6mm"
        before=deepcopy(item)
        query,ctx=plan(item)
        self.assertEqual(process.finish_keys(item),{"head_diameter","head_height"})
        self.assertEqual(ctx["finish_head"]["min_mm"],3.5)
        self.assertEqual(ctx["public_need"]["specs"],item["specs"][:5])
        self.assertIn("2.6mm",query)
        self.assertIn("8mm",query)
        hard=[r["label"] for r in ctx["requirements"] if r["hard"]]
        self.assertEqual(set(hard),{"外径=2.6 mm","长度=8 mm","头部直径=4.4 mm","头部高度=1.6 mm",
                                    "PH0十字盘头","自攻螺纹"})
        capture=m2_study.Capture(dict(revision=2),item,context=ctx,search_query=query)
        self.assertEqual(capture.scope["binding"],m2_study.binding(item))
        for data in (query,ctx["public_need"],capture.need):
            self.assertNotRegex(json.dumps(data,ensure_ascii=False),r"加工后|成品头径|3\.5|3\.6")
        data=source(item)
        report=dict(design=data["design"],integration=dict(layout=data["design"]["layout"]),checks=[],measurements={})
        row,=m6_workshop._buy({"source_items":[item]},2,report)
        labels,note=m6_workshop.buy_text(row)
        self.assertNotRegex(labels,r"加工后|3\.5|3\.6")
        self.assertIn("毛坯核对",labels)
        self.assertIn("头部高度=1.6 mm",labels)
        self.assertIn("3.5～3.6 mm",note)
        self.assertIn("加工后头高标称 1.6 mm",note)
        self.assertIn("实物待核",note)
        self.assertEqual(list(csv.reader(StringIO(m6_trial._bill([row]).decode("utf-8-sig"))))[1][11:13],
                         [labels,note])
        self.assertEqual(item,before)
        g=group(item)
        self.assertEqual(g["head_processing"]["status"],"pass")
        self.assertEqual(g["finish_checks"][0]["status"],"pending")
        self.assertFalse(g["issues"])

    def test_distinct_dimensions_can_change_independently_without_leaking_through_hardware(self):
        item=material("毛坯头高2.0mm","加工后头高1.6mm","毛坯杆径3.1mm","车削后杆径2.6mm",
                      "毛坯长度11mm","截短后头下长度8mm","加工后表面去毛刺")
        query,ctx=plan(item)
        self.assertEqual(process.finish_keys(item),{"head_height","diameter","length"})
        self.assertNotRegex(query,r"加工后|车削后|截短后|1\.6mm|2\.6mm|8mm|去毛刺")
        dimensions={(r["key"],r["value"]) for r in ctx["requirements"] if r["hard"]}
        self.assertTrue({("head_height",2),("diameter",3.1),("length",11)}<=dimensions)
        self.assertFalse({("head_height",1.6),("diameter",2.6),("length",8)} & dimensions)
        self.assertIn("加工后表面去毛刺",process.note(item))
        self.assertNotIn("头径尚未",process.note(item))
        g=group(item)
        self.assertNotIn("head_processing",g)
        self.assertEqual(len(g["finish_checks"]),3)
        self.assertFalse(g["issues"])

    def test_ambiguous_or_assumed_finish_is_pending_and_cannot_borrow_a_matching_nominal(self):
        for specs in (("加工后头高1.5mm",),("加工后头高1.6mm","加工后头高1.7mm"),
                      ("加工后头高1.5至1.7mm",),(dict(basis="assumption",value="加工后头高1.6mm"),)):
            with self.subTest(specs=specs):
                item=material("毛坯头高1.8mm",*specs)
                g=group(item)
                self.assertTrue(g["issues"])
                self.assertTrue(g["bom"]["issues"])
                self.assertEqual(g["finish_checks"][0]["status"],"pending")
                self.assertFalse(g["errors"])
                self.assertNotIn("head_processing",g)
                self.assertEqual([r["value"] for r in plan(item)[1]["requirements"] if r["key"]=="head_height"],[1.8])
        item=material("加工后头高1.6mm")
        self.assertFalse(any(r["key"]=="head_height" for r in plan(item)[1]["requirements"]))
        self.assertFalse(process.note(material(name="加工后头高1.6mm")))
        self.assertIsNone(process.head_diameter(material(detail="成品头径3.5至3.6mm")))

    def test_mixed_clauses_previous_user_limits_and_non_screw_features_remain_separate(self):
        item=material("毛坯头高2mm，加工后头高1.6mm；头径3.6mm","加工后硬度35HRC")
        self.assertEqual(process.stock_specs(item),[dict(basis="design",value="毛坯头高2mm")])
        self.assertEqual(m6_fasteners._bom_dimensions(item,{})[2],[])
        self.assertIn("硬度35HRC",process.note(item))
        request=source(item)
        request["hardware_edit"]=(1,[dict(basis="user",value="毛坯长度11mm，加工后长度8mm")])
        ctx=m2_requirements.build(item,**request)
        self.assertIn("长度=11 mm",[r["label"] for r in ctx["requirements"] if r["basis"]=="user"])
        self.assertNotIn("长度=8 mm",[r["label"] for r in ctx["requirements"] if r["basis"]=="user"])
        self.assertFalse(process.is_finish("成品电源线"))
        self.assertEqual(process.stock_text("毛坯板厚8mm，加工后厚度5mm，宽度20mm。加工前长度60mm"),
                         "毛坯板厚8mm。加工前长度60mm")

    def test_visual_section_compares_the_blank_even_if_only_head_height_changes(self):
        item=material("毛坯头高2mm","加工后头高1.6mm")
        ctx=plan(item)[1]
        def review(*rows):
            result=m2_visual_assessment.assess(dict(variant="窄头",heading="窄头",quotes=rows),ctx)
            return next(r for r in result["checks"] if r["key"]=="head_height")
        self.assertEqual(review("毛坯头高：1.6mm")["status"],"fail")
        c=review("加工后头高：1.6mm","毛坯头高：2mm")
        self.assertEqual(c["status"],"unknown")
        self.assertEqual(c["quotes"],["毛坯头高：2mm"])
        self.assertEqual(review("成品头高：1.6mm")["quotes"],[])
