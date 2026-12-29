"""Generated wiring is provisional. Unverified assumptions may never enable power."""
from copy import deepcopy
from datetime import datetime, timezone
from unittest import TestCase

from test_m2_control_fit import context as wired
from zhizao import m2_decision, m2_desktop_plan as plan, m2_fit, m2_study


def controller(*, specs=(), requests=(), rail=5, chip=None):
    design = deepcopy(wired("control")["installation"]["design"])
    design["systems"]["components"][0]["v"] = rail
    board = design["systems"]["components"][1]
    board.update(v=rail if chip is None else chip, basis="暂按试排设计")
    item = dict(part="control", name="开发板", quantity="1 件", query="开发板", specs=list(specs))
    ctx = m2_fit.context(item, dict(items=[item], design=design, checks=[], requests=requests, interfaces={}))
    return item, ctx


def compare(ctx, rows, **kw):
    data = dict(variant="测试板甲", heading="测试板甲", rows=rows)
    data.update(kw)
    return m2_decision.from_rows(ctx, **data)["decision"]


class ProvisionalControls(TestCase):
    def test_magnetic_contact_shows_actual_function_without_claiming_evidence(self):
        design=deepcopy(wired("control")["installation"]["design"])
        design["systems"]["control"]["enable"].update(dry_contact=True,mode="once_low")
        design["parts"].append(dict(id="toggle",name="柜门干簧管"))
        items=[dict(part="control",name="控制板"),dict(part="toggle",name="有线门磁")]
        def labels(i):
            ctx=m2_fit.context(items[i],dict(items=items,design=design,checks=[],requests=[],interfaces={}))
            return {r["key"]:r["label"] for r in ctx["requirements"]}
        self.assertEqual(labels(0)["button_input"],"外接无源触点输入")
        self.assertIn("磁铁靠近导通、远离断开",labels(1)["normally_open"])
        design["parts"][-1]["name"]="按钮"
        self.assertEqual(labels(0)["button_input"],"外接按键输入")
        self.assertEqual(labels(1)["normally_open"],"常开触点")

    def test_unnamed_input_range_is_a_layout_hint_only(self):
        _, ctx = controller()
        original = deepcopy(ctx)
        for label, span in (("输入电压","3.3V-7V"), ("供电范围","3.3–7 V"), ("电源电压","3.3 伏到 7 伏"),
                            ("Input voltage range","3.3 V to 7 V"), ("供电电压","3300–7000 mV")):
            with self.subTest(label=label):
                d = compare(ctx, {label:span})
                self.assertEqual(d["status"], "conditional")
                self.assertTrue(d["design_only"])
                self.assertFalse(d["requirements_verified"])
                self.assertEqual(d["supply_screen"], dict(key="terminal_voltage", basis="merchant",
                                 min_v=3.3, max_v=7.0, rail_v=5, quote=f"{label}：{span}"))
                self.assertIn("3.3–7 V", d["summary"])
                checks = {c["key"]:c for c in d["constraints"]}
                for key in ("terminal_voltage","logic_voltage","micropython","button_input","servo_signal"):
                    self.assertEqual(checks[key]["origin"], "adjustable")
                    self.assertEqual(checks[key]["status"], "unknown")
                    self.assertNotIn("purchase", checks[key]["affects"])
                    self.assertIn(key, {c["key"] for c in d["pending_checks"]})
                for stage in ("purchase","power","release"):
                    self.assertEqual(d["stages"][stage]["status"], "hold")
        self.assertEqual(ctx, original)

    def test_external_rail_is_independent_of_chip_operating_voltage(self):
        _, ctx = controller(chip=3.3)
        decision = compare(ctx, {"输入电压":"4.8–7 V"})
        self.assertEqual(decision["supply_screen"]["rail_v"], 5)
        self.assertEqual({c["key"] for c in decision["pending_checks"] if c["key"].endswith("voltage")},
                         {"voltage", "terminal_voltage", "logic_voltage"})
        self.assertFalse(compare(ctx, {"输入电压":"3–3.6 V"})["recommended"])

    def test_other_claims_are_not_supply_intervals(self):
        _, ctx = controller()
        for rows in ({"工作电压":"3.3V–7V"}, {"标题":"输入电压 3.3V-7V"}, {"输出电压":"3.3–7V"},
                     {"输入电压":"3.3/7 V"}, {"输入电压":"3.3–7"}, {"输入电压":"3.3–4.5V"},
                     {"输入电压":"3.3–7V，限轻载"}, {"信号输入电压":"3.3–7V"},
                     {"输入电压":"3.3–7V","供电电压":"4.8–6V"}, {"输入电压":"3.3–7V","型号":"其他款"},
                     [{"field":"输入电压","value":"3.3–7V","variant":"乙款"}],
                     [{"field":"输入电压","value":"3.3–7V","scope":"listing"}]):
            with self.subTest(rows=rows):
                d = compare(ctx, rows)
                self.assertFalse(d["recommended"])
                self.assertNotIn("supply_screen", d)
        for change in (dict(fresh=False), dict(identity_confirmed=False), dict(heading="测试板乙")):
            self.assertFalse(compare(ctx, {"输入电压":"3.3–7V"}, **change)["recommended"])

    def test_exact_pin_evidence_and_user_locks_have_priority(self):
        rows = {"输入电压":"3.3V-7V"}
        _, ctx = controller()
        denied = compare(ctx, dict(rows, VSYS="禁止输入"))
        self.assertFalse(denied["recommended"])
        self.assertNotIn("supply_screen", denied)
        supported = compare(ctx, dict(rows, VSYS输入电压="4.8V-5.2V"))
        self.assertNotIn("supply_screen", supported)
        states = {c["key"]:c["status"] for c in supported["constraints"]}
        self.assertEqual((states["terminal_voltage"], states["logic_voltage"]), ("merchant","unknown"))
        for key, value in (("支持MicroPython","否"), ("舵机信号接口","无"), ("外接按键输入","无")):
            with self.subTest(key=key):
                lock = controller(specs=[dict(basis="user", value=key)])[1]
                self.assertEqual(compare(lock, {**rows, key:value})["status"], "reject")
                self.assertEqual(compare(ctx, {**rows, key:value})["status"], "revise")

    def test_used_pin_conflict_triggers_controller_rework_not_a_size_change(self):
        _, ctx = controller()
        d = compare(ctx, {"输入电压":"3.3V-7V", "GPIO7 PWM输出":"否"})
        self.assertEqual(d["status"], "revise")
        self.assertIn("接线和程序", d["next"])
        self.assertNotIn("安装方向", d["next"])
        self.assertEqual(d["stages"]["power"]["status"], "hold")

    def test_revision_recomputes_the_range_and_retains_pending_checks(self):
        item, ctx = controller()
        ref = dict(part="control", revision=0, name=item["name"], variant="测试板甲", heading="测试板甲",
                   observed_at=datetime.now(timezone.utc).isoformat(), binding=m2_study.binding(item),
                   url="https://item.jd.com/123456.html", rows=[dict(field="输入电压",value="3.3V-7V")])
        ref["initial"] = plan.compact(plan._advice(ref, ctx))
        continuation = plan.context(dict(desktop_sources=[ref], source_items=[item]))["desktop_selection"][0]
        self.assertEqual(continuation["supply_screen"]["rail_v"], 5)
        self.assertIn("logic_voltage", {c["key"] for c in continuation["pending_checks"]})
        changed = plan._advice(ref, controller(rail=9)[1])
        self.assertFalse(changed["recommended"])
        self.assertNotIn("supply_screen", changed)
