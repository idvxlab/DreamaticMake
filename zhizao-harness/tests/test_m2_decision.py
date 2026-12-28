"""Offline engineering decisions, with independent read-back of visual receipts."""
from copy import deepcopy
from datetime import timedelta
from unittest import TestCase
from unittest.mock import patch

import test_m2_fit as fit_fixture
import test_m2_visual_catalog as catalog_fixture
import test_m2_visual_receipt as receipt_fixture
from test_m2_visual_assessment import context
from zhizao import m2_decision, m2_fit, m2_visual_receipt


def compare(ctx, rows, **kwargs):
    return m2_decision.from_rows(ctx, variant="标准款", link=fit_fixture.URL, rows=rows, **kwargs)


class Decision(TestCase):
    def test_nominal_rotation_never_proves_control_mode_or_loaded_travel(self):
        ctx = context("工作电压5V，逻辑电平3.3V，位置控制")
        ctx["requirements"].append(dict(key="servo_travel", label="可控总摆角≥18 °", unit="°",
                                        kind="limit", op=">=", value=18, basis="design", hard=True))
        rows = {"工作电压":"3.5V~6V", "转动角度":"180°", "舵机类型":"模拟舵机"}
        review = compare(ctx, rows)
        d = review["decision"]
        self.assertEqual((review["status"], d["status"]), ("blocked", "conditional"))
        self.assertEqual(d["nominal_rotation"]["degrees"], 180)
        self.assertEqual(d["nominal_rotation"]["load"], "unspecified")
        checks = {c["key"]:c for c in d["constraints"]}
        for key in ("servo_travel", "position_control"):
            self.assertEqual(checks[key]["status"], "unknown")
            self.assertIn("180°", checks[key]["evidence"])
            self.assertIn("未说明", checks[key]["evidence"])
            self.assertIn("第2行", checks[key]["evidence_source"])
        self.assertEqual(checks["logic_voltage"]["status"], "unknown")
        self.assertIn("18°", str(d["actions"]))
        self.assertIn("3.3 V 信号", str(d["actions"]))
        self.assertNotIn("未定孔位", str(d["actions"]))
        self.assertEqual(d["stages"]["power"]["status"], "hold")
        self.assertEqual(compare(ctx, {"旋转角度":"120度（空载）"})["decision"]["nominal_rotation"]["load"], "no_load")
        self.assertFalse(compare(ctx, {"转动角度":"180°"})["decision"]["recommended"])
        for value in ("±90°", "180°/270°", "180°左右", "转速180°/s", "360°", "180"):
            self.assertNotIn("nominal_rotation", compare(ctx, {"转动角度":value})["decision"])
        self.assertNotIn("nominal_rotation", compare(ctx, {"转动角度":"180°","摆动角度":"90°"})["decision"])
        self.assertEqual(compare(ctx, dict(rows, 总摆角="10°"))["decision"]["status"], "reject")

    def test_variant_typography_is_normalized_without_fuzzy_matching(self):
        ctx = context("工作电压5V")
        for row_variant, expected in (("标准款(带线)", True), ("标准款（带线）", True),
                                      ("标准款(无线)", False), ("标准款", False), (None, False)):
            result = m2_decision.from_rows(ctx, variant="标准款（带线）",
                rows=[dict(field="工作电压", value="5V", variant=row_variant)])
            self.assertEqual(result["decision"]["recommended"], expected)

    def test_missing_peak_current_and_mounting_do_not_prevent_prototyping(self):
        ctx = context("工作电压5V，峰值电流不超过1.5A，孔距20mm", slot=[31, 13, 23])
        before = deepcopy(ctx)
        review = compare(ctx, {"工作电压":"3.5V~6V", "外形尺寸":"23 × 12.2 × 29 mm"})
        self.assertEqual(ctx, before)
        self.assertEqual(review["status"], "blocked")
        self.assertNotIn("dimensions", review)
        d = review["decision"]
        self.assertEqual((d["status"], d["recommended"]), ("conditional", True))
        self.assertEqual(d["layout_estimate"]["unordered_edges_mm"], [12.2, 23, 29])
        self.assertEqual(d["layout_estimate"]["basis"], "merchant")
        self.assertEqual(d["stages"]["design"]["status"], "conditional")
        self.assertEqual(d["stages"]["fabrication"]["status"], "conditional")
        for stage in ("purchase", "power", "release"):
            self.assertEqual(d["stages"][stage]["status"], "hold")
        checks = {c["key"]:c for c in d["constraints"]}
        self.assertEqual(checks["voltage"]["status"], "merchant")
        self.assertEqual(checks["peak_current"]["status"], "unknown")
        self.assertIn("power", checks["peak_current"]["affects"])
        self.assertNotIn("fabrication", checks["peak_current"]["affects"])
        self.assertIn("fabrication", checks["pitch"]["affects"])
        self.assertIn("过流保护", str(d["actions"]))

    def test_locked_voltage_and_size_are_not_relaxed_to_fit(self):
        ctx = context("工作电压5V，宽度不超过20mm", slot=[30, 30, 30])
        for rows in ({"工作电压":"12V", "宽度":"19mm"}, {"工作电压":"5V", "宽度":"21mm"}):
            d = compare(ctx, rows)["decision"]
            self.assertEqual(d["status"], "reject")
            self.assertFalse(d["recommended"])
            self.assertTrue(all(s["status"] == "hold" for s in d["stages"].values()))
            self.assertTrue(all(c["origin"] == "fixed" for c in d["constraints"] if c["hard"]))

    def test_oversize_is_a_layout_change_not_an_unqualified_purchase(self):
        ctx = context("工作电压5V", slot=[30, 30, 30])
        review = compare(ctx, {"工作电压":"5V", "尺寸":"35*20*10mm"})
        self.assertEqual(review["reservation_check"], "oversize")
        d = review["decision"]
        self.assertEqual(d["status"], "revise")
        self.assertTrue(d["recommended"])
        self.assertIn("干涉", d["next"])
        self.assertEqual(d["stages"]["purchase"]["status"], "hold")
        self.assertEqual(d["stages"]["fabrication"]["status"], "conditional")

    def test_missing_and_contradictory_variants_remain_distinct(self):
        ctx = context("工作电压5V")
        for rows in ([], {"商品标题":"5V 可用"}, {"型号":"5V"},
                     [{"field":"工作电压", "value":"5V", "variant":"其他款"}]):
            d = compare(ctx, rows)["decision"]
            self.assertEqual(d["status"], "hold")
            self.assertFalse(d["recommended"])
        for args in (dict(fresh=False), dict(identity_confirmed=False)):
            d = compare(ctx, {"工作电压":"5V"}, **args)["decision"]
            self.assertFalse(d["recommended"])
            self.assertNotIn("merchant", str(d))
        self.assertFalse(compare(None, {"工作电压":"5V"})["decision"]["recommended"])
        for rows in ([dict(field="工作电压", value="5V"), dict(field="工作电压", value="12V")],
                     [dict(field="外形尺寸", value="20*15*10mm"), dict(field="尺寸", value="20*15*30mm")]):
            d = compare(ctx, [*rows, dict(field="工作电压", value="5V")])["decision"]
            self.assertEqual(d["status"], "hold")
            self.assertIn("矛盾", d["summary"])
            self.assertNotIn("layout_estimate", d)

    def test_design_connection_can_change_but_user_solderless_condition_cannot(self):
        for basis, expected in (("design","revise"), ("user","reject")):
            ctx = context("工作电压5V，已焊排针", basis=basis)
            d = compare(ctx, {"工作电压":"5V", "已焊排针":"否"})["decision"]
            self.assertEqual(d["status"], expected)
            self.assertEqual(d["stages"]["power"]["status"], "hold")
            self.assertEqual(compare(ctx, {"工作电压":"5V"})["decision"]["status"], "conditional")

    def test_explicit_user_peak_cap_and_design_budget_have_different_remedies(self):
        rows = {"工作电压":"5V", "峰值电流":"2A"}
        fixed = context("工作电压5V，峰值电流不超过1.5A")
        self.assertEqual(compare(fixed, rows)["decision"]["status"], "reject")
        item = dict(part="sensor", name="传感器", specs=[], quantity="1 件")
        design = dict(systems={"components":[dict(part="sensor", role="sensor", v=5, peak_a=1.5,
                                                   basis="峰值电流不超过1.5A")]})
        ctx = m2_fit.context(item, dict(items=[item], design=design, checks=[], requests=[], interfaces={}))
        review = compare(ctx, rows)
        self.assertEqual(review["status"], "mismatch")
        d = review["decision"]
        self.assertEqual(d["status"], "revise")
        self.assertIn("重算供电", d["next"])
        self.assertEqual(d["stages"]["power"]["status"], "hold")
        design["systems"]["components"][0]["basis"] = "已有驱动器额定限制，峰值电流不超过1.5A"
        locked = m2_fit.context(item, dict(items=[item], design=design, checks=[], requests=[], interfaces={}))
        d = compare(locked, rows)["decision"]
        self.assertEqual(d["status"], "reject")
        self.assertEqual(next(c["origin"] for c in d["constraints"] if c["key"] == "peak_current"), "fixed")

    def test_exact_operator_pin_vetoes_wrong_size_without_crossing_variants(self):
        ctx = context("工作电压5V", slot=[31, 20, 30])
        ctx["interface"] = dict(fit_fixture.MEASURED, facts=dict(
            product_url=fit_fixture.URL, variant="标准款", width_mm=19))
        rows = {"外形尺寸":"20*12*30mm", "工作电压":"5V"}
        mismatch = compare(ctx, rows)["decision"]
        self.assertEqual(mismatch["status"], "hold")
        self.assertNotIn("layout_estimate", mismatch)
        ctx["interface"]["facts"]["variant"] = "其他款"
        self.assertEqual(compare(ctx, rows)["decision"]["status"], "conditional")

    def test_provisional_setpoints_require_an_explicit_new_comparison(self):
        from zhizao import m2_desktop_plan as plan
        item = dict(part="unit", name="直流电源", specs=[], quantity="1 件")
        source = dict(part="unit", role="supply", v=5, a=3, basis="暂按 3A 试排")
        ref = dict(variant="标准款", heading="标准款", url=fit_fixture.URL,
                   rows=[dict(field="输出电压",value="5 V"), dict(field="输出电流",value="2 A")])

        def check(*, values=None, edits=None, requests=(), pins=None):
            row = dict(item, **(edits or {}))
            design = dict(systems=dict(components=[dict(source, **(values or {}))]))
            ctx = m2_fit.context(row, dict(items=[row], design=design, checks=[], requests=requests,
                                           interfaces=pins or {}))
            return plan._advice(ref, ctx)

        initial = check()
        self.assertEqual(initial["status"], "revise")
        self.assertTrue(initial["design_only"])
        self.assertFalse(initial["requirements_verified"])
        ref["initial"] = plan.compact(initial)
        self.assertEqual(check()["status"], "revise")
        self.assertEqual(check(values=dict(a=2))["status"], "conditional")
        removed = check(values=dict(a=None))
        self.assertEqual(removed["status"], "hold")
        self.assertFalse(removed["recommended"])
        self.assertIn("输出电流", removed["summary"])
        for locked in (dict(values=dict(basis="未核实")),
                       dict(values=dict(basis="已有电源固定接口，暂按 3A 试排")),
                       dict(pins={"unit":dict(kind="operator",facts={})}),
                       dict(edits=dict(specified="用户指定版本")),
                       dict(edits=dict(specs=[dict(value="输出电流至少3A",basis="user")])),
                       dict(edits=dict(specs=[dict(value="输出电流至少3A",basis="design")])),
                       dict(requests=["整机必须用5 V电源，输出至少3A。"])):
            with self.subTest(locked=locked):
                result = check(**locked)
                self.assertEqual(result["status"], "reject")
                self.assertFalse(result["design_only"] or result["requirements_verified"])

    def test_provisional_control_voltage_never_unlocks_user_or_pinned_interfaces(self):
        item = dict(part="control",name="控制模块",specs=[],quantity="1 件")
        component = dict(part="control",role="controller",v=5,logic_v=3.3,basis="逻辑电平暂按试排值")
        rows = {"工作电压":"5V","逻辑电平":"5V"}
        for requests, status in (([], "revise"), (["必须用 3.3 伏信号。"],"reject")):
            ctx = m2_fit.context(item, dict(items=[item], design=dict(systems=dict(components=[component])),
                                           checks=[], requests=requests, interfaces={}))
            result = compare(ctx, rows)["decision"]
            self.assertEqual(result["status"], status)
            self.assertEqual(result["stages"]["power"]["status"], "hold")
            self.assertEqual(result["stages"]["purchase"]["status"], "hold")

    def test_trial_travel_can_be_redesigned_without_assuming_nominal_rotation_is_controllable(self):
        from zhizao import m6_drive_load
        item = dict(part="drive",name="位置驱动器",specs=[],quantity="1 件")
        component = dict(part="drive",role="actuator",v=5,basis="暂按首版动作试排")
        control = dict(outputs=[dict(kind="servo",part="drive")])
        design = dict(systems=dict(components=[component],control=control))
        with patch.object(m6_drive_load, "direct_travel", return_value=90):
            for requests, expected in (([], "revise"), (["必须保留 90° 摆动。"], "reject")):
                ctx = m2_fit.context(item, dict(items=[item], design=design, checks=[], requests=requests, interfaces={}))
                trial = compare(ctx, {"工作电压":"5V", "总摆角":"45°"})["decision"]
                self.assertEqual(trial["status"], expected)
                if expected=="revise":
                    self.assertEqual(trial["required_recheck"][0]["key"], "servo_travel")
                    self.assertIn("保留目标动作",trial["next"])
                nominal = compare(ctx, {"工作电压":"5V", "转动角度":"120°"})["decision"]
                need = next(c for c in nominal["constraints"] if c["key"]=="servo_travel")
                self.assertEqual(need["status"], "unknown")
                self.assertFalse(nominal["requirements_verified"])

    def test_current_study_ranks_without_promoting_or_reusing_stale_evidence(self):
        choice = deepcopy(fit_fixture.CHOICE)
        choice["detail"]["fields"] = [dict(name="宽度", value=19, unit="mm", variant=fit_fixture.SELECT,
                                           quote="宽度 19mm", source="参数")]
        study = dict(choices=[deepcopy(fit_fixture.CHOICE), choice], stage="read", revision=2)
        report = m2_fit.review(deepcopy(study), fit_fixture.context())
        self.assertFalse(report["verified"])
        self.assertEqual(report["review"]["decision"]["status"], "conditional")
        self.assertEqual(report["review"]["decision"]["revision"], 2)
        for key in ("screen_stale", "offer_stale"):
            old = m2_fit.review(dict(deepcopy(study), **{key:True}), fit_fixture.context())
            self.assertNotIn("decision", old["review"])
            self.assertTrue(all("decision" not in c["review"] for c in old["choices"]))
        for flags in ({"search_expired":True}, {"stale":True}, {"offer_stale":True},
                      {"sku_review":{"status":"ambiguous"}}):
            changed = deepcopy(choice)
            changed["detail"].update(flags)
            old = fit_fixture.review(fit_fixture.context(), changed)
            self.assertFalse(old["review"].get("decision", {}).get("recommended"))
        measured = fit_fixture.review(fit_fixture.context(fit_fixture.MEASURED))
        self.assertTrue(measured["verified"])
        d = measured["review"]["decision"]
        self.assertEqual(d["status"], "recommend")
        self.assertTrue(d["requirements_verified"])
        self.assertFalse(d["design_only"])
        self.assertEqual(d["stages"]["purchase"]["status"], "conditional")
        self.assertEqual(d["stages"]["release"]["status"], "hold")

    def test_project_receipt_expiry_withdraws_recommendation(self):
        fixture = receipt_fixture.Candidate()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        saved = fixture.saved()
        d = saved["review"]["decision"]
        self.assertEqual((d["part"], d["revision"], d["version"]), ("drive", 0, saved["version"]))
        self.assertTrue(d["recommended"])
        with patch.object(m2_visual_receipt, "_now",
                          return_value=m2_visual_receipt._now()+timedelta(minutes=16)):
            row = fixture.sheet()["items"][0]
            self.assertNotIn("visual_review", row)
            self.assertNotIn("decision", row["visual_history"])

    def test_bound_manufacturer_conflict_withdraws_recommendation(self):
        fixture = catalog_fixture.Technical()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.pages[catalog_fixture.URL] = catalog_fixture.fixture(rows=[
            "Operating Voltage: 7V~9V", "Operating Angle: 180°±5°"]).encode()
        review = fixture.check("SER0006")
        self.assertEqual(review["technical"]["status"], "conflict")
        self.assertEqual(review["decision"]["status"], "hold")
        self.assertFalse(review["decision"]["recommended"])
