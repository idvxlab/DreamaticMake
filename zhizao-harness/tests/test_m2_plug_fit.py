"""A cable may fit the download connector but fail to reach it through the housing."""
from copy import deepcopy
from unittest import TestCase
import test_m6_passage_guide as geometry
import test_usb_pair_review as usb
import test_m2_variant_review as variants

from zhizao import m1_integration, m2_fit, m2_plug_fit as plug, m2_variant_review, m2_visual_assessment
from zhizao import m2_visible_section, m6_workshop


def line(w,h):
    return f"板端插头包胶（宽×高）：{w} × {h} mm"


class PassageToCable(TestCase):
    def setUp(self):
        f=usb.DownloadCable()
        f.setUp()
        self.source=f
        f.board["part"]="cpu"
        self.cable=f.cable
        self.cable.update(query="USB数据线",detail="匹配控制板下载口，含数据传输",quantity="1条",specs=[])
        self.power=dict(self.cable,name="USB供电引线",detail="另一端裸线")
        self.items=[f.board,self.power,self.cable]
        sha="a"*64
        self.report=dict(revision=3,base=2,project="screen",design=dict(
            parts=[dict(id=i,name=i,offset=[0,0,0]) for i in ("cpu","base")],mates=[],
            assumptions=["第3项数据线按包胶宽11mm、高7mm，沿下载口直插。"],
            systems=dict(control=dict(controller="cpu"))),
            motion=dict(source_sha256=sha),
            integration=dict(project="screen",revision=3,layout=dict(slots=[],supplies=[]),
                             bill_hash=m1_integration._bill_hash(self.items)),
            measurements=dict(parts={i:{} for i in ("cpu","base")}),checks=[],interfaces={})
        geometry.bind(self.report,sha)
        self.trial=plug.bind(self.report,self.items)
        self.assertIsNotNone(self.trial)
        self.inputs=dict(f.values,items=self.items,design=self.report["design"],_plug_trial=self.trial,
                         interfaces={"cpu":f.board_measurement})
        self.ctx=m2_fit.context(self.cable,self.inputs)

    def test_correct_row_only_query_unchanged_and_no_new_hard_limit(self):
        for item in self.items[:-1]:
            self.assertNotIn("plug_trial",m2_fit.context(item,self.inputs))
        self.assertEqual(m2_fit.query(self.cable,self.ctx),"USB数据线")
        self.assertEqual({r["key"] for r in self.ctx["requirements"] if r["hard"]},{"data","usb_pair"})
        self.assertIn("宽 11 × 高 7 mm",m2_variant_review.reference(self.ctx,item=self.cable)[0])
        self.assertIn("0.32 mm",m2_fit.mounting_note(self.ctx))
        self.assertNotIn("private",str(m2_variant_review.reference(self.ctx)))
        rows=m6_workshop._buy(dict(source_items=self.items),2,self.report)
        self.assertIn("板端插头包胶",m6_workshop.buy_criteria(rows[2]))
        self.assertNotIn("板端插头包胶",m6_workshop.buy_criteria(rows[1]))

    def test_no_inference_from_random_pocket_or_ambiguous_role_or_old_check(self):
        for change in [
            lambda r:r["design"].update(assumptions=["工具通道11×7mm，板上有下载口。"]),
            lambda r:r["design"].update(assumptions=["第2项数据线按包胶宽11mm、高7mm。"]),
            lambda r:r["design"].update(assumptions=["第3项数据线按包胶宽7mm、高11mm。"]),
            lambda r:r["integration"].update(bill_hash="old"),
            lambda r:r["design"]["systems"].update(components=[dict(part="second",role="controller")]),
            lambda r:r["passage_checks"][0].update(status="fail"),
            lambda r:r["passage_checks"][0].update(nearest_other_mm=42),
            lambda r:r["checks"][0].update(parts=["cpu"]),
            lambda r:r["integration"].update(project="other"),
            lambda r:r["motion"].update(source_sha256="e"*64),
            lambda r:r["passage_checks"][0].update(revision=4),
            lambda r:r["design"]["passages"][0].update(axis=2),
        ]:
            other=deepcopy(self.report)
            change(other)
            self.assertIsNone(plug.bind(other,self.items),change)
        other=deepcopy(self.report)
        new=[*self.items,dict(self.cable,name="USB编程线")]
        other["integration"]["bill_hash"]=m1_integration._bill_hash(new)
        self.assertIsNone(plug.bind(other,new))

    def test_centered_same_direction_bound_only(self):
        for w,h,remaining in [(10,6,.32),(11,7,.32),(11.4,7,.119),(11.4,7.4,.037),(11.64,7,0),(7,11,0)]:
            with self.subTest(w=w,h=h):
                result=plug.review(dict(quotes=[line(w,h)]),self.ctx)
                self.assertEqual(result["basis"],"merchant")
                self.assertEqual(result["status"],"check" if remaining else "resize")
                low=result["signals"][0].get("clearance_lower_bound_mm",0)
                self.assertAlmostEqual(low,remaining,delta=.001001)
                if not remaining:
                    self.assertIn("尚不能判定干涉",result["summary"])
        self.assertEqual(plug.review(dict(quotes=[line(11,7),line(11,9)]),self.ctx)["basis"],"conflict")
        self.assertEqual(plug.review(dict(quotes=["侧口：14 × 9 mm"]),self.ctx)["basis"],"pending")

    def test_purpose_cannot_come_from_a_different_line_or_an_unrelated_opening(self):
        other=deepcopy(self.report)
        other["design"]["assumptions"].append("第3项数据线按包胶宽12mm、高8mm。")
        self.assertIsNone(plug.bind(other,self.items))
        other["design"]["assumptions"]=[]
        for text in ["带好数据线。按刚才的11×7毫米插头直插。",
                     "按刚才的第2项数据线插头11×7毫米直插。",
                     "数据线收好，按刚才的11×7毫米插头直插。"]:
            other["requirements"]=[dict(text=text)]
            self.assertIsNone(plug.bind(other,self.items))
        other["requirements"]=[dict(text="按刚才的第3项数据线插头11×7毫米直插。")]
        self.assertIsNotNone(plug.bind(other,self.items))

    def test_same_geometry_from_wrong_project_revision_or_pending_layout_is_not_reused(self):
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        store=SimpleNamespace(base=Path("screen"))
        with patch("zhizao.m2_interfaces.resolve",return_value={}):
            def load(revision=3):
                return m2_fit.project_inputs(store,dict(revision=3),self.report,dict(
                    items=self.items,revision=revision))["_plug_trial"]
            self.assertEqual(load(),self.trial)
            self.assertIsNone(load(2))
            self.assertIsNone(m2_fit.inputs(store,self.report,dict(layout={"slots":[{"part":"cpu"}]}),
                                             self.items)["_plug_trial"])
            self.assertIsNone(m2_fit.inputs(store,self.report,dict(draft=self.report["design"]),
                                             self.items)["_plug_trial"])
            store.base=Path("different")
            self.assertIsNone(load())

    def test_vendor_and_formal_selection_have_distinct_proof(self):
        f=self.source
        def assess(extra=None):
            fields=[f.data,f.plug]+([extra] if extra else [])
            choice=deepcopy(f.choice)
            study=usb.project(choice)
            m2_fit.review(study,self.ctx,usb.report(usb.document(choice,*fields)))
            self.assertFalse(study["verified"])
            return choice["review"]["design_reviews"][0],study["review"]["design_followup"]
        self.assertEqual(assess()[0]["basis"],"pending")
        field=usb.field("Device-end plug overmold (W x H): 10 x 7 mm")
        approved,follow=assess(field)
        self.assertEqual(approved["basis"],"manufacturer")
        self.assertEqual(follow["part"],"cpu")
        self.assertFalse(follow["needs_geometry"])
        self.assertEqual(assess(dict(field,value=[7,10]))[0]["basis"],"pending")
        detail=f.choice["detail"]
        merchant=dict(name="板端插头包胶（宽×高）",value="14 × 9 mm",variant=detail["selected"],
                      source="参数表",quote=line(14,9),unit="")
        detail["fields"].append(merchant)
        report,follow=assess()
        self.assertEqual(report["status"],"resize")
        self.assertTrue(follow["needs_geometry"])
        self.assertEqual(assess(field)[0]["basis"],"conflict")
        merchant["variant"]="another"
        self.assertEqual(assess(field)[0]["basis"],"manufacturer")

    def test_bound_visual_sections_and_alternative_coverage(self):
        table=variants.listing()
        for section,width in zip(table["sections"],(15,11)):
            section["lines"]=["设备端插头：USB-C","数据传输：支持",line(width,7)]
        current=m2_visible_section.extract(table,"蓝款","JD")
        self.assertIsNotNone(current)
        result=m2_visual_assessment.assess(current,self.ctx)
        self.assertEqual(result["status"],"blocked")
        self.assertEqual(result["design_reviews"][0]["status"],"resize")
        self.assertEqual(variants.screen(table,self.ctx),dict(conflicts=[],alternatives=1,layout_or_control=["plug"]))
        table["sections"][1]["lines"][-1]="线径：3 mm"
        self.assertEqual(variants.screen(table,self.ctx)["alternatives"],0)
        table["sections"][1]["lines"][-1]=line(7,11)
        self.assertEqual(variants.screen(table,self.ctx)["alternatives"],0)

    def test_smaller_plug_still_needs_a_compatible_device_connector_and_data(self):
        table=variants.listing()
        plug_c="设备端插头：USB-C公头"
        plug_b="设备端插头：Micro-B公头"
        data="数据传输：支持"
        table["sections"][0]["lines"]=[plug_c,data,line(15,10)]
        for target in (["USB-C"],[],["USB-C","Micro-B"]):
            self.ctx["usb_link"]["targets"]=target
            for rows in ([plug_b,data],[data],[plug_c],[plug_c,"数据传输：不支持"],
                         [plug_c,data,"工作模式：仅充电"],[plug_c,data,plug_b],[plug_c,data]):
                with self.subTest(rows=rows,target=target):
                    table["sections"][1]["lines"]=[*rows,line(11,7)]
                    expected=int(rows==[plug_c,data] and len(target)<=1)
                    report=variants.screen(table,self.ctx)
                    self.assertEqual((report or {}).get("alternatives",0),expected)
        self.ctx["usb_link"]["targets"]=["Micro-B"]
        table["sections"][1]["lines"]=[plug_b,data,line(11,7)]
        self.assertEqual(variants.screen(table,self.ctx)["alternatives"],1)
