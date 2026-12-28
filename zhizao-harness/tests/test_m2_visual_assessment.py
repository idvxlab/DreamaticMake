"""Offline replay of public merchant sections. No browser or inference calls."""
from copy import deepcopy
import json
from unittest import TestCase

from zhizao import m2_fit, m2_visible_section
from zhizao.m2_visual_assessment import assess
from test_m2_visible_section import TABLE


def context(spec, *, slot=None, basis="user"):
    item = dict(part="drive", name="微型舵机", quantity="1 件", specs=[dict(basis=basis, value=spec)])
    design = {}
    if slot is not None:
        design = dict(parts=[dict(id="drive")], layout={"slots":[dict(part="drive", size=slot, mount="base")]})
    return m2_fit.context(item, dict(items=[item], design=design, checks=[], requests=[], interfaces={}))


def section(*quotes):
    table = deepcopy(TABLE)
    if quotes:
        table["sections"][0]["lines"] = list(quotes)
    result = m2_visible_section.extract(table, "180°", "JD")
    assert result is not None
    return result


class VisualAssessment(TestCase):
    def test_supply_estimate_preserves_conditional_stall_limits_without_extrapolation(self):
        ctx=context("工作电压5V",slot=[33,31,14])
        config=ctx["installation"]["design"]["systems"]={"components":[dict(part="drive",v=5,peak_a=1.1)]}
        review=assess(section(),ctx)
        self.assertIn("峰值 1.1 A",review["power_check"])
        self.assertIn("≤1000mA(6V)，≤8000mA(4.8V)",review["power_check"])
        self.assertIn("5 V 下",review["power_check"])
        self.assertEqual(review["status"],"blocked")
        self.assertNotIn("power_check",assess(section("空载电流：200mA"),ctx))
        config["components"][0]["part"]="another"
        self.assertNotIn("power_check",assess(section(),ctx))

    def test_public_section_replay_cites_whole_line_and_never_releases_cad_dimensions(self):
        evidence = section()
        ctx = context("工作电压5V，峰值电流不超过500mA，高度不超过20mm", slot=[31, 13, 23])
        original = deepcopy((evidence, ctx))
        result = assess(evidence, ctx)
        self.assertEqual((evidence, ctx), original)
        self.assertEqual(result["status"], "blocked")
        checks = {c["key"]:c for c in result["checks"]}
        self.assertEqual(checks["voltage"]["quotes"], ["工作电压：4.8V~6V"])
        self.assertIn("第1行", checks["voltage"]["source"])
        self.assertIn("仅有商家声明", checks["voltage"]["evidence"])
        self.assertIn("8000mA", evidence["quotes"][5])
        self.assertFalse(checks["peak_current"]["quotes"])
        self.assertFalse(checks["height"]["quotes"])
        self.assertIn("22.9*12.2*30mm", result["notes"][0])
        self.assertIn("未标明", result["notes"][0])
        self.assertIn("至少一种方向", result["notes"][0])
        self.assertTrue(all(c["status"] == "unknown" for c in checks.values()))
        self.assertEqual(len(result["gaps"]), 3)
        self.assertEqual(set(result), {"summary", "status", "checks", "gaps", "notes", "reservation_check"})
        self.assertEqual(result["reservation_check"],"orientation_check")
        self.assertNotIn("verified", json.dumps(result, allow_nan=False))

    def test_range_coverage_inclusive_endpoints_and_no_single_limit_inference(self):
        for spec, expected in (("工作电压3.3V", "mismatch"), ("工作电压7.4V", "mismatch"),
                               ("工作电压4.8V", "blocked"), ("工作电压6V", "blocked"),
                               ("工作电压4.8V~6V", "blocked"), ("工作电压4.5V~6V", "mismatch"),
                               ("工作电压5V~7V", "mismatch"), ("工作电压至少7V", "blocked")):
            with self.subTest(spec=spec):
                result = assess(section(), context(spec))
                self.assertEqual(result["status"], expected)
                if expected == "mismatch":
                    self.assertIn("4.8", result["summary"])
                    self.assertTrue(any(c["status"] == "fail" for c in result["checks"]))
        self.assertEqual(assess(section(), context("工作电压9V", basis="assumption"))["status"], "blocked")
        interval = assess(section(), context("工作电压4.5V~6V"))
        self.assertIn("端点 4.5 V", interval["summary"])

    def test_header_units_and_exact_scale_must_agree_with_the_field(self):
        for q in ("工作电压（V）：4.8~6", "工作电压(V)：4.8V～6V", "工作电压：5000mV"):
            result = assess(section(q), context("工作电压3.3V"))
            self.assertEqual(result["status"], "mismatch", q)
            self.assertEqual(result["checks"][0]["quotes"], [q])
        for q in ("工作电压（A）：12V", "工作电压：3MV", "工作电压：5000mV~10V",
                  "工作电压（V）：2.4A～3A", "工作电压：约5000mV"):
            self.assertEqual(assess(section(q), context("工作电压5V"))["status"], "blocked", q)

    def test_no_borrowing_values_from_title_conditions_labels_or_other_voltage_domains(self):
        for q in ("空载电流：50mA（3.3V）", "堵转电流：≤8000mA(4.8V)", "输出电压：12V", "输入电压：9V",
                  "信号电压：3.3V", "耐压：50V", "工作电压：约12V", "工作电压：6V/9V",
                  "工作电压：12V ± 1V", "工作电压：12", "工作电压：9A", "工作电压：6~4V",
                  "工作电压：12V(空载)", "工作电压：1.2A~3.7V", "工作电压：≥12V"):
            with self.subTest(q=q):
                result = assess(section(q), context("工作电压5V"))
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(result["checks"][0]["status"], "unknown")
        input_only = assess(section("输入电压范围：9～12伏"), context("输入电压5V"))
        self.assertEqual(input_only["status"], "mismatch")
        self.assertEqual(input_only["checks"][0]["quotes"], ["输入电压范围：9～12伏"])

    def test_inconsistent_aliases_and_mixed_numbers_are_not_cherry_picked(self):
        for q in ("板宽：19mm", "宽度：20mm或30mm", "宽度：约10mm", "板宽：5V"):
            with self.subTest(q=q):
                result = assess(section("宽度：2.5cm", q), context("宽度不超过20mm"))
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(result["checks"][0]["quotes"], ["宽度：2.5cm", q])
        conflict = assess(section("工作电压：6V", "工作电压：4.8V~6V"), context("工作电压5V"))
        self.assertEqual(conflict["status"], "blocked")

    def test_direct_dimensions_and_current_use_correct_units_and_fields(self):
        evidence = section("宽度：2.1厘米", "安装孔距：16mm", "工作电流：800mA")
        result = assess(evidence, context("宽度不超过20mm，安装孔距16mm，工作电流不超过0.5A"))
        self.assertEqual(result["status"], "mismatch")
        checks = {c["key"]:c for c in result["checks"]}
        self.assertEqual(checks["width"]["status"], "fail")
        self.assertEqual(checks["width"]["quotes"], ["宽度：2.1厘米"])
        self.assertEqual(checks["pitch"]["status"], "unknown")
        self.assertEqual(checks["operating_current"]["status"], "fail")
        self.assertEqual(assess(section("厚度(mm)：6"), context("厚度不超过5mm"))["status"], "mismatch")

    def test_only_explicit_axes_can_be_compared_to_individual_limits(self):
        narrow = context("高度不超过12mm", slot=[10, 20, 30])
        result = assess(section(), narrow)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("各方向均超出预留", result["notes"][0])
        for q in ("产品尺寸：30×20×16", "产品尺寸：约30×20×16mm", "包装尺寸：30×20×16mm",
                  "产品尺寸：30×20×16mm ±1mm", "外形尺寸：30×20×16mm或20×15×10mm",
                  "外形尺寸：30mm*2cm*16mm"):
            self.assertFalse(assess(section(q), narrow)["notes"], q)
        axes = "外形尺寸（高×长×宽）：16×30×20mm"
        result = assess(section(axes), narrow)
        self.assertEqual(result["status"], "mismatch")
        self.assertEqual(result["checks"][0]["quotes"], [axes])
        self.assertEqual(assess(section("长×宽×高：16×30×10mm"), narrow)["status"], "blocked")

    def test_control_mode_requires_an_explicit_same_variant_position_claim(self):
        ctx = context("位置控制")
        for quote in ("控制方式：位置控制","控制模式：位置闭环","Control Mode: Position control"):
            with self.subTest(quote=quote):
                result = assess(section(quote), ctx)
                check, = result["checks"]
                self.assertEqual((result["status"], check["status"]), ("blocked", "unknown"))
                self.assertEqual(check["quotes"], [quote])
                self.assertIn("仅有商家声明", check["evidence"])
        for quote in ("控制方式：仅调速","控制模式：不支持位置控制","Control mode: speed control only"):
            self.assertEqual(assess(section(quote), ctx)["status"], "mismatch")
        for lines in (["控制方式：PWM"], ["控制方式：位置控制", "位置控制：否"], ["商品名称：位置控制"]):
            result = assess(section(*lines), ctx)
            self.assertEqual(result["status"], "blocked")
            self.assertNotIn("仅有商家声明", result["checks"][0]["evidence"])
        for line in ("控制方式：360°","控制方式：位置控制或调速，按选项发货"):
            # 360° is another SKU in TABLE. Neither it nor a mixed row may
            # cross the section boundary. Also check an isolated neutral SKU.
            table=deepcopy(TABLE)
            table["sections"][0]["lines"]=[line]
            self.assertIsNone(m2_visible_section.extract(table,"180°","JD"))
            result=assess(dict(heading="绿款",variant="绿款",quotes=[line]),ctx)
            self.assertEqual(result["status"],"blocked")
            self.assertNotIn("仅有商家声明",result["checks"][0]["evidence"])

    def test_claims_about_capabilities_do_not_confirm_them_or_imply_motion(self):
        ctx = context("位置控制")
        self.assertEqual(assess(section("位置控制：不支持"), ctx)["status"], "mismatch")
        self.assertEqual(assess(section("位置控制：是"), ctx)["status"], "blocked")
        self.assertEqual(assess(section(), ctx)["status"], "blocked")
        ctx["requirements"] = [dict(key="servo_travel", label="舵机可控总摆角≥90 °",
                                    hard=True, kind="limit", op=">=", unit="°", value=90)]
        for quote in ("摆角：45°", "操作角度：45°", "总摆角：45°±5°", "总摆角：单侧45°"):
            self.assertEqual(assess(section(quote), ctx)["status"], "blocked")
        self.assertEqual(assess(section("总摆角：45°"), ctx)["status"], "mismatch")
