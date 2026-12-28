"""Agreement of untrusted option text, published sizes and exact SKU measurements."""
from copy import deepcopy
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch

import test_m2_visual_catalog as fixture
from test_m2_fit import MEASURED, SELECT, context as driver_context
from test_m2_variant_followup import detail, fresh
from test_m2_visual_assessment import context, section
from zhizao import m1_integration, m2_fit as fit, m2_interfaces, m2_study, m2_variant_review
from zhizao import m2_visual_assessment as assessment, m2_visual_catalog as catalog
from zhizao.m1_rules import digest


class MerchantDimensions(TestCase):
    def setUp(self):
        self.ctx = context("工作电压5V", slot=[34, 33, 14])

    def screen(self, *lines):
        return assessment.assess(section(*lines), self.ctx)

    def test_complete_scalar_dimensions_allow_rotation_and_never_confirm_fit(self):
        for lines in (("宽度：1.22cm", "高度（mm）：30", "长度：22.9 mm"),
                      ("overall width: 12.2 mm", "height: 30 mm", "product length: 22.9 mm"),
                      ("产品宽度：12.2mm", "总长：22.9mm", "外形高度：30mm", "结合面高度：61mm"),
                      ("宽：12.2mm", "高：30mm", "长：22.9mm", "长度：2.29cm")):
            result=self.screen(*lines)
            self.assertEqual(result["reservation_check"], "orientation_check", lines)
            self.assertIn("安装方向",result["notes"][0])
            self.assertEqual(result["status"],"blocked")

    def test_no_missing_axis_inference_or_use_of_local_zone_and_uncertain_dimensions(self):
        for line in ("包装尺寸：50×90×10mm", "输出轴长度：50mm", "线长：50mm", "板长：50mm",
                     "本体长度：50mm", "接头长度：50mm", "长度：50±1mm", "长度：约50毫米",
                     "长度：35或40mm", "长度(mm)：3.5cm", "长度：40"):
            # A known width and height do not authorize inferring a missing length.
            result=self.screen(line, "宽度：20mm", "高度：5mm")
            self.assertNotIn("reservation_check",result,line)
        self.assertNotIn("reservation_check", self.screen("宽度：20mm","高度：5mm"))

    def test_even_partial_axes_can_disprove_but_not_establish_fit(self):
        for lines in (("长度：50mm",), ("长度：34mm","高度：33.5mm"),
                      ("长度：34mm","高度：33.5mm","宽：2mm")):
            result = self.screen(*lines)
            self.assertEqual(result["reservation_check"],"oversize")
            self.assertEqual(result["status"],"blocked")
            self.assertIn("超出预留",result["notes"][0])
        self.assertNotIn("reservation_check",self.screen("长度：34mm","高度：33mm"))
        evidence=section("长度：50 mm","宽度：12.2 mm","高度：30 mm")
        self.assertIn("envelope",m2_variant_review._observed(evidence,self.ctx,[])[2])

    def test_conflicting_scalar_and_triplet_cannot_authorize_geometry(self):
        for lines in (("长度：20mm","长度：21mm"),
                      ("产品尺寸：30*10*20mm","长度：50mm"),
                      ("产品尺寸：30*10*20mm","宽度：10mm","高度：10mm"),
                      ("长×宽×高：30×10×20mm","宽度：30mm"),
                      ("外形尺寸：30×10×20mm","产品尺寸：30×10×19mm")):
            result=self.screen(*lines)
            self.assertEqual(result["reservation_check"],"source_conflict",lines)
            self.assertNotIn("design_reviews",result)
            self.assertIn("envelope",m2_variant_review._observed(section(*lines),self.ctx,[])[2])
        # No order can be inferred from anonymous boxes. Repeated edge lengths are allowed.
        result=self.screen("产品尺寸：30*10*10mm","宽度：10mm","高度：10mm")
        self.assertEqual(result["reservation_check"],"orientation_check")

    def test_local_or_other_source_never_completes_a_merchant_box(self):
        facts=[fit._fact("height",10,"mm","实测",True)]
        ev=section("长度：30mm","宽度：20mm")
        self.assertNotIn("reservation_check",assessment.assess(ev,self.ctx,facts=facts))
        # An operator size tied to the current item can expose disagreement in one axis.
        disputed=assessment.assess(ev,self.ctx,facts=[fit._fact("length",20,"mm","实测",True)])
        self.assertEqual(disputed["reservation_check"],"source_conflict")


class ManufacturerDimensions(TestCase):
    def setUp(self):
        self.case=fixture.Technical()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        state=self.case.store.read()
        state["work"]=dict(revision=0,order_id=self.case.order["batch"],requests=["预留舵机安装位置"],
            layout=dict(slots=[dict(part="drive",size=[34,33,14],mount="base",role="actuator",access="上方")]))
        self.case.store.save(state)

    def review(self, *lines):
        table=deepcopy(fixture.original.TABLE)
        original=table["sections"][0]["lines"]
        pos=original.index("产品尺寸：22.9*12.2*30mm")
        original[pos:pos+1]=lines
        with patch.object(fixture.original,"TABLE",table):
            return self.case.check("SER0006")

    def test_one_bad_axis_blocks_the_technical_pass_and_restores_the_planning_gap(self):
        for lines in (("长度：50 mm","宽度：12.2 mm","高度：30 mm"),
                      ("产品尺寸：22.9*12.2*30mm","长度：50 mm"), ("宽度：10mm",)):
            review=self.review(*lines)
            self.assertEqual(review["technical"]["status"],"conflict",lines)
            self.assertIn("尺寸不一致",review["summary"])
            self.assertEqual(catalog.scoped_checks(review,"pass"),[])
            hint=self.case.hints()
            self.assertEqual(hint["reservation_check"],"source_conflict")
            self.assertIn("工作电压=5 V",hint["missing"])
            self.assertNotIn("50 mm",str(hint))

    def test_scalar_merchant_rows_sort_only_against_anonymous_published_box(self):
        review=self.review("长度：30 mm","宽度：12.2 mm","高度：22.9 mm")
        self.assertEqual(review["technical"]["status"],"matched")
        self.assertEqual(review["reservation_check"],"orientation_check")
        self.assertEqual(review["status"],"blocked")

    def test_even_without_a_catalog_only_a_bound_physical_measurement_can_dispute_an_axis(self):
        table=fixture.original.TABLE
        for sku,expected in ((table["selected"],"source_conflict"),(table["options"][1],"orientation_check")):
            pin=dict(MEASURED,binding="pin",facts=dict(product_url=table["link"],variant=sku,width_mm=19))
            with patch.object(m2_interfaces,"resolve",return_value={"drive":pin}):
                self.case.confirm()
                review=self.case.review()
                self.assertNotIn("technical",review)
                self.assertEqual(review.get("reservation_check"),expected)


class FormalSelection(TestCase):
    def setUp(self):
        self.pin=dict(MEASURED,binding="pin",facts=dict(product_url="https://item.jd.com/2024.html",
            variant=SELECT,width_mm=19,length_mm=28,height_mm=11,solderless=True))
        self.ctx=driver_context(self.pin)
        self.ctx.update(has_design=True,part_present=True,installation={
            "slot":dict(part="driver",size=[34,33,14],mount="base"),
            "design":{"parts":[{"id":"driver"}]}, "checks":[],
            "measurements":{"parts":{"driver":dict(size=[28,19,11],local_size=[28,19,11])}}})

    def compare(self,*lines):
        _,d=detail(*lines,code=SELECT)
        d["observed_at"]=datetime.now(timezone.utc).isoformat()
        self.assertFalse(d["fields"])
        self.assertTrue(m2_variant_review.bound_section(d))
        item=dict(part="driver",name="驱动模块",quantity="1 件",detail="",query="驱动模块",specs=[],specified="")
        study=fit.review(fresh(d,binding=m2_study.binding(item),order="same"),self.ctx)
        work=dict(revision=5,order_id="same",source_items=[item],decision_pins={"driver":self.pin},
                  sourcing={"part:driver":{"study":m2_study.compact(study)}})
        return study,m1_integration.sizing(work)

    def test_cannot_verify_or_forward_conflicting_dimensions_even_when_both_pass_upper_limit(self):
        for quotes in (("长度：50mm","宽度：19mm","高度：11mm"), ("宽度：18mm",),
                       ("产品尺寸：50×19×11mm",), ("高×宽×长：28×19×11mm",)):
            study,sizing=self.compare(*quotes)
            review=study["choices"][0]["review"]
            self.assertFalse(study["verified"])
            self.assertEqual(review["status"],"blocked")
            self.assertIn("尺寸的来源不一致",review["summary"])
            self.assertNotIn("dimensions",review)
            self.assertNotIn("driver",sizing)
            self.assertIn("测量范围",study["review"]["next"])
            self.assertFalse(study["review"]["design_followup"]["needs_geometry"])
            self.assertEqual(self.pin["facts"]["width_mm"],19)

    def test_consistent_dimensions_reach_layout_and_old_compact_decisions_must_replay(self):
        for quotes in (("产品尺寸：19×28×11mm",), ("长度：28mm","宽度：19mm","高度：11mm")):
            study,sizing=self.compare(*quotes)
            self.assertTrue(study["verified"])
            self.assertEqual(sizing["driver"]["dimensions"]["width"]["mm"],19)
            compact=m2_study.compact(study)
            self.assertTrue(fit.current_review(compact,self.pin))
            compact["review"]["choice_basis"]=digest(["installed-parts-v2","same",fit.proof_key(study),[SELECT]])
            self.assertFalse(fit.current_review(compact,self.pin))

    def test_unconfirmed_or_wrong_variant_text_cannot_overrule_the_measured_item(self):
        _,d=detail("长度：50mm",code=SELECT)
        for change in ({"section":{}},{"section":dict(d["section"],variant="other")},
                       {"section":dict(d["section"],rows=5)},{"sku_review":{}}):
            record=fresh({**d,**change})
            result=fit.review(record,self.ctx)
            self.assertNotIn(fit._DISPUTED_SIZE,result["review"]["gaps"])
