"""Single-variant capability fixtures. No web requests, stores or device access."""
import json
from unittest import TestCase

from zhizao import m2_control_fit as fit, m2_pin_functions as functions


def plan(mode="once_low"):
    return {
        "controller": "ctrl",
        "enable": {"part": "key", "mode": mode, "pin": 3},
        "outputs": [
            {"part": "arm", "kind": "servo", "pin": 21,
             "period_ms": 3500, "low_us": 900, "high_us": 2100},
            {"part": "lamp", "kind": "pwm", "pin": 4,
             "period_ms": 720, "freq_hz": 800, "duty_pct": 20},
            {"part": "relay", "kind": "digital", "pin": 8, "period_ms": 720, "duty_pct": 20}
        ],
    }


def targets(control):
    # Reference() removes unused and multiply allocated GPIOs before deriving
    # extra capabilities. The simulated board has no relation to a real SKU.
    design = {"systems": {"control": control, "components": [{"part": "ctrl", "role": "controller"}]}}
    ctx = {"part": "ctrl", "installation": {"slot": {"part": "ctrl"}, "design": design}}
    return functions.reference(control, fit.reference(ctx)["pins"])


def check(*quotes, control=None):
    evidence = {"variant": "单一测试款", "heading": "单一测试款", "quotes": list(quotes)}
    return functions.review(fit._rows(evidence), targets(plan() if control is None else control),
                            parse_range=fit._range, denied=fit._denied)


class PinFunctions(TestCase):
    def test_active_low_requires_explicit_internal_pull_up(self):
        for mode in ("once_low", "toggle_low", "while_low"):
            for quote in ("GPIO3内部上拉:不支持", "GP3片内上拉电阻：无", "GP3:不支持内部上拉",
                          "GPIO3 internal pull-up: not supported", "GP3 Pin.PULL_UP: unavailable"):
                row, = check("GP3输入:支持", quote, control=plan(mode))
                self.assertEqual(row, {"kind": "pin_pull_up", "pin": 3, "status": "resize"}, quote)
                self.assertIn("内部上拉", functions.note(row))

    def test_active_high_uses_pull_down(self):
        control = plan("while_high")
        self.assertFalse(check("GP3内部上拉:否", control=control))
        row, = check("GP3内部下拉:不支持", control=control)
        self.assertEqual((row["kind"], row["status"]), ("pin_pull_down", "resize"))
        self.assertIn("内部下拉", functions.note(row))

    def test_no_guesses_about_external_resistors_or_other_pins(self):
        for quote in ("物理引脚3内部上拉:无", "3号脚内部上拉:无", "GP03外接上拉电阻:无",
                      "GPIO3内部下拉:不支持", "GP30内部上拉:无", "GPIO3按键输入:支持",
                      "GP3上拉电阻:无", "内部上拉:不支持", "GP21内部上拉:无"):
            self.assertFalse(check(quote), quote)
        for quotes in (("GP3内部上拉:支持",), ("GP3内部上拉:仅睡眠时不可用",),
                       ("GP3内部上拉:否", "GPIO3内置上拉:支持"), ("GP3:某些情况下不支持内部上拉",)):
            row, = check(*quotes)
            self.assertEqual(row["status"], "check")
            self.assertNotIn("商家标注不支持", functions.note(row))

    def test_servo_pwm_frequency_not_motion_rate(self):
        for line in ("GP21 PWM频率范围:500-20000Hz", "GPIO21 PWM 输出频率 (kHz):0.5–20",
                     "GP21 PWM frequency range:500 Hz 至 20000 Hz"):
            row, = check("GPIO21 PWM输出:支持", line)
            self.assertEqual(row, dict(pin=21, kind="pin_pwm_frequency", status="resize",
                                       required_min=50, required_max=50, min=500, max=20000))
            self.assertIn("50 Hz", functions.note(row))
            self.assertIn("500–20000 Hz", functions.note(row))

    def test_other_pwm_targets_and_endpoints(self):
        row, = check("GP4 PWM频率范围:50-400 Hz")
        self.assertEqual((row["required_min"], row["status"]), (800, "resize"))
        for quote in ("GP4 PWM频率范围:100-800Hz", "GP4 PWM频率:0.8–10 kHz",
                      "GP4 PWM固定频率:800 Hz", "GP4 PWM频率:固定为800Hz"):
            row, = check(quote)
            self.assertEqual(row["status"], "check")
            self.assertLessEqual(row["min"], 800)
            self.assertGreaterEqual(row["max"], 800)
        row, = check("GP4 固定PWM频率:200 Hz")
        self.assertEqual(row["status"], "resize")

    def test_unqualified_single_rate_bad_units_and_mixed_fields(self):
        for quotes in (("GP21 PWM频率:100Hz",), ("GP21 PWM频率范围:500–1000",),
                       ("GP21 PWM频率范围:500–1000 MHz",), ("GP21 PWM频率范围:500-2000Hz（节能时）",),
                       ("GP21 PWM频率范围:1kHz~2000Hz",), ("GP21 PWM频率范围(Hz):0.1–4kHz",),
                       ("GP21 PWM频率范围:500–1000 Hz", "GPIO21 PWM频率:1至2000Hz"),
                       ("GP21 PWM频率范围:500–1000 Hz", "GPIO21 PWM频率:按芯片配置")):
            row, = check(*quotes)
            self.assertEqual(row["status"], "check", quotes)
            self.assertNotIn("min", row, quotes)
            self.assertNotIn("商家标注", functions.note(row))

    def test_explicit_frequency_limits_report_only_the_declared_bound(self):
        row, = check("GPIO21 PWM最低频率:0.1kHz")
        self.assertEqual((row["status"], row["min"]), ("resize", 100))
        self.assertNotIn("max", row)
        self.assertIn("最低 100 Hz", functions.note(row))
        row, = check("GP4 PWM频率上限(Hz):600")
        self.assertEqual((row["status"], row["max"]), ("resize", 600))
        self.assertNotIn("min", row)
        self.assertIn("最高 600 Hz", functions.note(row))
        row, = check("GP4 PWM最低频率:200Hz", "GP4 PWM最高频率:100Hz")
        self.assertEqual(row["status"], "check")
        self.assertNotIn("min", row)
        self.assertNotIn("max", row)

    def test_unrelated_pwm_denials_and_unbound_evidence(self):
        for quote in ("GPIO8 PWM频率范围:300-400Hz", "GPIO42 PWM频率范围:300-400Hz",
                      "GPIO3 PWM频率范围:300-400Hz", "GPIO21 PWM输入频率范围:300-400Hz",
                      "GP21转速范围:100-600Hz", "PWM频率范围:100-600Hz", "GPIO21默认PWM频率:900Hz"):
            self.assertFalse(check(quote), quote)
        self.assertFalse(check("型号:另外一款", "GP21 PWM频率范围:300-400Hz"))
        self.assertFalse(check("款式:多款通用参数", "GP3内部上拉:否"))

    def test_no_default_on_bad_config_or_duplicate_pins(self):
        control = plan("unrecognized")
        control["outputs"][0]["freq_hz"] = 840
        control["outputs"][1]["freq_hz"] = 0
        self.assertFalse(targets(control))
        control = plan()
        control["outputs"][0]["pin"] = 3
        self.assertFalse(check("GP3内部上拉:否", "GP3 PWM频率范围:200–300Hz", control=control))
        control.pop("enable")
        self.assertFalse(check("GP3内部上拉:否", control=control))

    def test_unknown_text_stays_out_of_machine_signals(self):
        rows = check("GPIO3内部上拉:受限条件(外链不可用)", "GPIO21 PWM频率范围:用户尚未实测")
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["status"] == "check" for row in rows))
        self.assertNotIn("外链", json.dumps(rows, ensure_ascii=False))
        self.assertIsNone(functions.note({"kind": "gpio_input", "pin": 3}))
