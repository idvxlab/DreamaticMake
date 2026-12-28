"""Offline, non-authoritative control checks. All engineering and shop values are fixtures."""
from copy import deepcopy
import json
import math
from unittest import TestCase

from zhizao import m2_fit, m2_visible_section
from zhizao.m2_control_fit import review


def context(part):
    modules=[{"part":"source","role":"supply","v":5},
             {"part":"control","role":"controller","v":5,"logic_v":3.3,"basis":"经验估算 2A"},
             {"part":"motion","role":"actuator","v":5,"peak_a":1.1}]
    configuration={"controller":"control","available_pins":[4,7,11,23],
                   "enable":{"part":"toggle","pin":4,"port":"NO","mode":"while_low"},
                   "outputs":[{"part":"motion","pin":7,"port":"sig","kind":"servo",
                               "low_us":1050,"high_us":1820,"period_ms":4000},
                              {"part":"lamp","pin":11,"port":"in","kind":"digital",
                               "period_ms":300,"duty_pct":25}]}
    systems={"components":modules,"control":configuration,
             "isolation":[{"part":"control","method":"plug","pins":{"pos":"VSYS","neg":"GND"}}],
             "wires":[["source.pos","control.pos"],{"from":"control.neg","to":"source.neg"}]}
    design={"parts":[{"id":item["part"]} for item in modules],
            "layout":{"slots":[{"part":part,"size":[20,20,20]}]},"systems":systems}
    item={"part":part,"name":"待核对模块","quantity":"1 件","specs":[]}
    return m2_fit.context(item,{"items":[item],"design":design,"checks":[],"interfaces":{},"requests":[]})


def section(*quotes):
    return {"variant":"单一标准款","heading":"单一标准款","quotes":list(quotes)}


def signals(result):
    return {(row["kind"],row["status"]) for row in result["signals"]}


class ControlFit(TestCase):
    def test_denials_reference_only_the_used_pin_function(self):
        ctx=context("control")
        result=review(section("GP4：仅输出","GPIO7 PWM输出：否","GPIO11：不能输出","GPIO23：不可用"),ctx)
        self.assertEqual(result["status"],"resize")
        self.assertEqual(signals(result),{("gpio_pwm","resize"),("gpio_output","resize"),("gpio_input","resize")})
        self.assertEqual([item["pin"] for item in result["signals"]],[4,7,11])
        self.assertIn("GPIO7",result["summary"])
        for quote in ("物理引脚7：不可用","GPIO70：未引出","GPIO23：未引出","GP4 PWM：不支持",
                      "GPIO7按键输入：不支持","可用GPIO：GPIO1、GPIO2","控制器：GPIO7未引出"):
            self.assertIsNone(review(section(quote),ctx),quote)
        self.assertEqual(review(section("未引出引脚：GP7、GP18"),ctx)["status"],"resize")
        self.assertEqual(review(section("GP7：仅输入"),ctx)["status"],"resize")
        self.assertEqual(review(section("GP7：支持PWM"),ctx)["status"],"check")

    def test_pin_or_connection_changes_in_the_current_design(self):
        ctx=context("control")
        system=ctx["installation"]["design"]["systems"]
        system["control"]["outputs"][0]["pin"]=23
        system["isolation"][0]["pins"]["pos"]="VIN"
        self.assertIsNone(review(section("GPIO7：无","VSYS：未引出"),ctx))
        result=review(section("VIN：禁止接入电源","GP23：未引出"),ctx)
        self.assertEqual(signals(result),{("supply_pin","resize"),("gpio_pwm","resize")})
        self.assertIn("VIN",result["summary"])
        system.pop("isolation")
        system["components"][1]["basis"]="使用VSYS供电，GP7用来输出信号"
        self.assertIsNone(review(section("VSYS：禁止输入","GPIO7：仅输入","供电方式：仅USB供电"),ctx))
        system["components"][1]["terminals"]={"pos":"VSYS"}
        self.assertEqual(review(section("VSYS：未引出"),ctx)["status"],"resize")

    def test_supply_checks_actual_rail_and_named_power_input(self):
        ctx=context("control")
        for line in ("VSYS引脚：未引出","VSYS供电：不支持","VSYS：仅输出","VSYS：不支持5V输入",
                     "VSYS 5V供电：否","供电方式：仅支持USB供电","外部供电：否","供电引脚：不支持VSYS"):
            result=review(section(line),ctx)
            self.assertEqual(signals(result),{("supply_pin","resize")},line)
        result=review(section("VSYS输入电压：2.5~4.5V"),ctx)
        self.assertEqual(signals(result),{("supply_voltage","resize")})
        self.assertEqual(result["signals"][0]["required_min"],5)
        self.assertEqual(review(section("VSYS输入电压范围：1.8 V 至 5 V"),ctx)["status"],"check")
        self.assertIsNone(review(section("VIN输入电压：1.8~3.3V","工作电压：3.3V","电流：1A"),ctx))
        ctx["installation"]["design"]["systems"]["wires"].pop()
        self.assertIsNone(review(section("VSYS输入电压：2~3V","供电方式：仅USB供电"),ctx))

    def test_only_explicit_and_unambiguous_negatives_can_prompt_a_change(self):
        ctx=context("control")
        for quotes in (("GP7：部分版本未引出",),("GPIO7：不支持PWM","GP7 PWM：支持"),
                       ("VSYS：输出或输入，按说明书操作",),("VSYS输入电压：3.3V",),
                       ("VSYS 供电：否","VSYS供电：支持"),("GPIO7：未引出（特定版本）",)):
            self.assertEqual(review(section(*quotes),ctx)["status"],"check",quotes)
        for quotes in (("型号：另一款","GPIO7：未引出"),("说明：多款共用参数","GPIO7：未引出"),
                       ("未引出引脚：GP7、GP8（部分版本）",),("适用范围：基础版/高级版","GP4：不可用"),
                       ("备注：仅供参考","VSYS：不可用")):
            self.assertIsNone(review(section(*quotes),ctx))

    def test_frequency_is_not_motion_cycle_or_motor_speed(self):
        ctx=context("motion")
        for line in ("PWM帧频：300Hz","PWM频率：0.3kHz","PWM信号周期：4ms","帧频范围(Hz)：60~200"):
            result=review(section(line),ctx)
            self.assertEqual(signals(result),{("servo_frame","resize")},line)
            self.assertEqual(result["signals"][0]["required_min"],50)
        for line in ("PWM频率：50Hz","PWM频率:0.05kHz","帧周期：20 ms","PWM频率范围：50至330Hz"):
            result=review(section(line),ctx)
            self.assertEqual(result["status"],"check",line)
            self.assertLessEqual(result["signals"][0]["min"],50)
            self.assertGreaterEqual(result["signals"][0]["max"],50)
        for line in ("机械周期:4000ms","频率:300Hz","转速:200rpm","电机PWM频率:1000Hz",
                     "中心脉宽:1500μs","死区宽度:8us","转动角度:180°","堵转电流:1500mA"):
            self.assertIsNone(review(section(line),ctx),line)

    def test_full_pulse_range_includes_both_design_endpoints(self):
        ctx=context("motion")
        for line in ("脉宽范围：1100–2000μs","PWM脉宽: 0.6至1.8 ms","脉冲宽度范围（us）: 1100~2500",
                     "控制信号脉宽：1100µs～2000µs","pulse width range: 1.2ms-2.3ms"):
            result=review(section(line),ctx)
            self.assertEqual(signals(result),{("servo_pulse","resize")},line)
            row=result["signals"][0]
            self.assertEqual((row["required_min"],row["required_max"]),(1050,1820))
        result=review(section("信号范围：1050usec~1820usec"),ctx)
        self.assertEqual(result["signals"],[dict(kind="servo_pulse",status="check",required_min=1050,
                                                 required_max=1820,min=1050,max=1820)])
        changed=ctx["installation"]["design"]["systems"]["control"]["outputs"][0]
        changed.update(low_us=1200,high_us=1800)
        self.assertEqual(review(section("脉宽范围：1.2~1.8ms"),ctx)["status"],"check")

    def test_unknown_units_conditions_and_conflicting_rows_have_no_limits(self):
        ctx=context("motion")
        for quotes in (("脉宽：1500μs",),("脉宽范围：1200-1800",),("PWM频率：300",),
                       ("PWM频率：300Hz 或 50Hz",),("PWM频率：330Hz（高性能模式）",),
                       ("PWM频率：300Hz","PWM帧周期：20ms"),("脉宽范围：1ms~1800us",),
                       ("脉宽范围（ms）：1100–2000us",),("脉宽范围：1.8~1.2 ms",),
                       ("PWM频率：300MHz",),("脉宽范围：0.6~1.8MS",),("脉宽范围：1~2mm",)):
            result=review(section(*quotes),ctx)
            self.assertEqual(result["status"],"check",quotes)
            self.assertNotIn("min",result["signals"][0])

    def test_no_plan_wrong_variant_ambiguous_targets_and_unrelated_parts(self):
        evidence=section("PWM帧频：330 Hz")
        ctx=context("motion")
        for changes in (dict(heading="另一款"),dict(variant="另一款"),dict(variant=""),dict(quotes=[]),
                        dict(heading="A款/B款",variant="A款/B款"),dict(quotes=["其他款没有这个参数"])):
            self.assertIsNone(review(dict(evidence,**changes),ctx))
        self.assertIsNone(review(evidence,context("control")))
        self.assertIsNone(review(evidence,context("source")))
        self.assertIsNone(review(evidence,dict(ctx,part="different")))
        self.assertIsNone(review(evidence,dict(ctx,installation={})))
        system=ctx["installation"]["design"]["systems"]
        duplicate=deepcopy(system["control"]["outputs"][0])
        duplicate["pin"]=23
        system["control"]["outputs"].append(duplicate)
        self.assertIsNone(review(evidence,ctx))
        system["control"]["outputs"].pop()
        system["control"]["outputs"][0]["kind"]="pwm"
        self.assertIsNone(review(evidence,ctx))

    def test_bound_section_read_only_signal_schema_and_sanitized_summary(self):
        table={"link":"https://item.taobao.com/item.htm?id=314159","title":"驱动器 180° 单一版",
               "selected":"180° 单一版","options":["180° 单一版","270° 标准版"],
               "sections":[{"heading":"180°","lines":["PWM帧频：300Hz","脉宽范围：1100~1900us"]},
                           {"heading":"270°","lines":["PWM帧频：50Hz"]}]}
        evidence=m2_visible_section.extract(table,"180°","Taobao")
        self.assertIsNotNone(evidence)
        ctx=context("motion")
        original=deepcopy((ctx,evidence))
        result=review(evidence,ctx)
        self.assertEqual((ctx,evidence),original)
        self.assertEqual(set(result),{"status","signals","summary"})
        self.assertEqual(signals(result),{("servo_frame","resize"),("servo_pulse","resize")})
        for row in result["signals"]:
            for key,value in row.items():
                if key not in ("kind","status"):
                    self.assertIn(type(value),(float,int))
                    self.assertTrue(math.isfinite(value))
        text=json.dumps(result,ensure_ascii=False,allow_nan=False)
        for value in (evidence["variant"],evidence["link"],"180°","驱动器","verified","通过","314159"):
            self.assertNotIn(value,text)

    def test_firmware_warning_is_not_a_hard_purchase_rejection(self):
        from zhizao.m2_visual_assessment import assess
        ctx=context("motion")
        result=assess(section("PWM帧频：250 Hz","脉宽范围：1200–1800μs","堵转电流：2000mA"),ctx)
        self.assertEqual(result["status"],"blocked")
        self.assertFalse(any(c["status"]=="fail" for c in result["checks"]))
        control=next(r for r in result["design_reviews"] if r["area"]=="control")
        self.assertEqual(control["status"],"resize")
        self.assertEqual(signals(control),{("servo_frame","resize"),("servo_pulse","resize")})

    def test_pin_mismatch_drives_visual_comparison_but_unknown_is_not_a_fix(self):
        from test_m2_terminal_voltage import hint
        from zhizao import m2_variant_review, m2_visual_assessment
        ctx=context("control")
        original=["GP4内部上拉：不支持","GPIO7 PWM频率范围：500–20000 Hz"]
        compatible=["GP4内部上拉：支持","GPIO7 PWM频率范围：1–20000 Hz"]
        result=m2_visual_assessment.assess(section(*original),ctx)
        self.assertEqual(result["status"],"blocked")
        conflict=next(r for r in result["design_reviews"] if r["area"]=="control")
        self.assertEqual(signals(conflict),{("pin_pull_up","resize"),("pin_pwm_frequency","resize")})
        self.assertIn("GPIO4 需要内部上拉",m2_fit.mounting_note(ctx))
        self.assertIn("GPIO7 PWM 需要 50 Hz",m2_variant_review.reference(ctx))
        self.assertEqual(hint(ctx,original,compatible)["alternatives"],1)
        for other in ([compatible[0]], [compatible[1]], [compatible[0],"GPIO7 PWM频率下限：1 Hz"],
                      ["GP4内部上拉：视版本而定",compatible[1]], [compatible[0],"GPIO8 PWM频率范围：1-20000 Hz"],
                      [compatible[0],"GPIO7 PWM频率范围：1-20000"]):
            self.assertEqual(hint(ctx,original,other)["alternatives"],0,other)
        partial=[compatible[0],original[1]]
        self.assertEqual(hint(ctx,partial,[compatible[1]])["alternatives"],0)
        self.assertIsNone(hint(ctx,compatible,original))
