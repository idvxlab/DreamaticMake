"""Offline replay of a synthetic panel stack and one bound public section."""
from copy import deepcopy
import json
from unittest import TestCase

from test_m1_mounting_targets import face, pair, report
from zhizao import m2_fit, m2_panel_fit as panel, m2_visible_section


def context(*,reverse=False):
    sign=-1 if reverse else 1
    data=report([pair("control","front",12,12.6),pair("control","shell",12,12.6),
                 pair("control","retainer",12,12.2)],
                dict(control=[face(12,0,internal=False,length=20)],
                     front=[face(12.6,-9*sign,length=2)],shell=[face(12.6,-6.5*sign,length=3)],
                     retainer=[face(12.2,-3.5*sign,length=3)]))
    slot=dict(part="control",role="input",mount="front",size=[20,30,20],
              access="装配说明里的临时夹厚 8 mm 不可作为几何证据")
    data["design"].update(layout=dict(slots=[slot,dict(part="retainer",role="other",mount="control",
                                                       included_with="control")]),
                          systems=dict(prints=[dict(part="shell"),dict(part="front")]))
    item=dict(name="面板自复位按钮",part="control",quantity="1个",
              specs=[dict(basis="design",value="常开瞬时型"),dict(basis="assumption",value="可夹持8mm厚面板")])
    return m2_fit.context(item,dict(items=[item],design=data["design"],checks=data["checks"],
                                    interfaces={},requests=[],readback=data["measurements"]))


def section(*quotes):
    table=dict(link="https://item.jd.com/10038667813365.html",title="防水系列 按钮甲款",
               selected="按钮甲款",options=["按钮甲款","按钮乙款"],
               sections=[dict(heading="按钮甲款",lines=list(quotes)),
                         dict(heading="按钮乙款",lines=["安装孔径：22mm","最大板厚：1mm"])])
    evidence=m2_visible_section.extract(table,"按钮甲款","JD")
    assert evidence
    return evidence


def signals(result):
    return {s["kind"]:s for s in result["signals"]}


class PanelFit(TestCase):
    def setUp(self):
        self.ctx=context()
        self.evidence=section("面板开孔：Φ16 mm","最大面板厚度：4mm")

    def test_two_prints_not_the_barrel_nut_or_design_assumptions(self):
        for ctx in (self.ctx,context(reverse=True)):
            prior=deepcopy((ctx,self.evidence))
            result=panel.review(self.evidence,ctx)
            self.assertEqual(prior,(ctx,self.evidence))
            self.assertEqual(result["status"],"resize")
            self.assertEqual(signals(result),{
                "cutout":dict(kind="cutout",status="resize",claimed_mm=16,model_mm=12.6),
                "panel_thickness":dict(kind="panel_thickness",status="resize",max_mm=4,model_mm=5)})
            self.assertIn("有改模风险",result["summary"])
            self.assertNotIn("通过",result["summary"])
            self.assertNotIn("verified",json.dumps(result,allow_nan=False))

    def test_matching_source_is_advisory_only_and_preserves_units(self):
        for thickness in ("适配面板厚度：1～5毫米","最大可夹面板厚度（毫米）：5",
                          "适用板厚：0.1cm至0.5cm","面板厚度：≤5mm","最大夹持厚度：不超过5mm"):
            with self.subTest(thickness=thickness):
                evidence=section("安装孔直径（mm）：Ø12.6","螺纹外径：1.2 cm",thickness)
                result=panel.review(evidence,self.ctx)
                rows=signals(result)
                self.assertEqual(result["status"],"check")
                self.assertEqual(rows["barrel"]["claimed_mm"],12)
                self.assertEqual(rows["barrel"]["model_mm"],12)
                self.assertEqual(rows["cutout"]["claimed_mm"],12.6)
                self.assertEqual(rows["panel_thickness"]["max_mm"],5)
                self.assertNotIn("通过",result["summary"])

    def test_barrel_is_not_a_drill_instruction_or_model_code(self):
        result=panel.review(section("螺纹安装径：14mm","按钮头直径：16mm","厚度：2mm"),self.ctx)
        rows=signals(result)
        self.assertEqual(rows["barrel"]["status"],"resize")
        self.assertNotIn("claimed_mm",rows["cutout"])
        self.assertNotIn("max_mm",rows["panel_thickness"])
        result=panel.review(section("螺纹安装径：M16","直径：12mm","面板厚度：4mm"),self.ctx)
        self.assertEqual(result["status"],"check")
        self.assertNotIn("barrel",signals(result))
        self.assertNotIn("max_mm",signals(result)["panel_thickness"])

    def test_outside_either_end_of_a_range(self):
        for value in ("1-4mm","6 ～ 8 mm","0至4mm"):
            result=panel.review(section("安装面板厚度："+value,"开孔尺寸：12.3-12.8mm"),self.ctx)
            self.assertEqual(signals(result)["panel_thickness"]["status"],"resize")
            self.assertEqual(signals(result)["cutout"]["status"],"check")

    def test_unknown_units_conflicting_aliases_and_conditional_claims(self):
        for text in ("安装孔径：16", "安装孔径（cm）：16mm", "安装孔径：16×18mm", "安装孔径：约16mm",
                     "安装孔径：16±1mm", "安装孔径：16mm或19mm","安装孔径：16mm（带垫片）",
                     "安装孔径：16mm/20mm","安装孔径：16mm-2cm","安装孔径：16mm-18"):
            self.assertEqual(panel.review(section(text),self.ctx)["status"],"check",text)
        result=panel.review(section("开孔尺寸：20mm","安装孔径：16mm","最大面板厚度：3mm",
                                    "最大板厚：4mm"),self.ctx)
        self.assertEqual(result["status"],"check")
        self.assertNotIn("max_mm",signals(result)["panel_thickness"])
        self.assertNotIn("claimed_mm",signals(result)["cutout"])

    def test_variant_and_claim_scope_are_not_borrowed(self):
        for changes in (dict(variant="别的型号"),dict(variant=""),dict(heading="其他参数段"),
                        dict(quotes=["型号：其他系列","开孔尺寸：16mm"]),
                        dict(quotes=["说明：本页数值仅供参考","开孔尺寸：16mm"])):
            result=panel.review(dict(self.evidence,**changes),self.ctx)
            self.assertEqual(result["status"],"check")
            self.assertNotIn("claimed_mm",signals(result)["cutout"])
        private=section("备注：原始商家文本","面板开孔：Φ16 mm")
        packed=json.dumps(panel.review(private,self.ctx),ensure_ascii=False,allow_nan=False)
        self.assertNotRegex(packed,"原始商家文本|按钮甲款|item.jd.com")

    def test_discontinuous_stack_steps_or_missing_receipts_never_prove_thickness(self):
        for change in ("gap","overlap","counterbore","missing","shift","unknown_peer","failed","out_of_reach",
                       "retainer_gap","damaged"):
            with self.subTest(change=change):
                ctx=deepcopy(self.ctx)
                info=ctx["installation"]
                walls=info["measurements"]["parts"]["shell"]["cylinders"]
                if change=="gap":
                    walls[0]["length"]=2
                elif change=="overlap":
                    walls[0]["length"]=4
                elif change=="counterbore":
                    walls.append(face(16,-4.5,length=1))
                elif change=="missing":
                    info["checks"].pop()
                elif change=="shift":
                    walls[0]["center"][0]=.2
                elif change=="unknown_peer":
                    info["design"]["layout"]["slots"].pop()
                elif change=="failed":
                    info["checks"][0]["status"]="fail"
                elif change=="retainer_gap":
                    info["measurements"]["parts"]["retainer"]["cylinders"][0]["center"][1]+=.2
                elif change=="damaged":
                    walls.append(dict(internal=True,axis="y"))
                else:
                    info["measurements"]["parts"]["control"]["cylinders"][0]["length"]=18
                result=panel.review(section("最大板厚：3mm"),ctx)
                self.assertEqual(result["status"],"check")
                self.assertNotIn("model_mm",signals(result)["panel_thickness"])

    def test_no_evidence_transfer_to_other_parts(self):
        self.assertIsNone(panel.review(self.evidence,dict(self.ctx,part="other")))
        self.assertIsNone(panel.review(self.evidence,{}))
        self.ctx["installation"]["slot"]["role"]="actuator"
        self.assertIsNone(panel.review(self.evidence,self.ctx))
        self.ctx["installation"]["slot"]["role"]="input"
        self.ctx["installation"]["design"]["mates"]=[]
        self.assertIsNone(panel.review(self.evidence,self.ctx))
