"""Variant and assembly boundaries for unverified catalogue speed comparisons."""
from copy import deepcopy
from unittest import TestCase
import test_servo_travel_review as travel
from zhizao import m2_control_fit as control, m2_variant_review, m2_visual_assessment as visual


class SpeedReview(TestCase):
    def setUp(self):
        self.rig=travel.ServoTravel()
        self.rig.setUp()
        self.evidence=self.rig.controlled()
        self.rig.joint.update(time_law="rest_ends",range=[0,64])
        self.rig.design["systems"]["control"]["enable"]=dict(mode="once_low",cycles=3)
        self.evidence["quotes"]=[]

    def speed(self,*lines):
        result=control.review(dict(self.evidence,quotes=list(lines)),self.rig.ctx())
        return next((s for s in (result or {}).get("signals",[]) if s["kind"]=="servo_speed"),None)

    def test_smoother_motion_does_not_turn_conservative_margin_into_a_hard_limit(self):
        values=(("空载速度：0.30 s/60°（5 V）","slow"),
                ("空载速度：220 ms/60度 @5V","margin"),
                ("工作速度（5V，空载）：180毫秒/60度","screen_only"),
                ("No load speed: 0.15 sec/60deg (5 V)","screen_only"),
                ("空载速度：0.18 s/60°(4.8V)","other_voltage"),
                ("速度：0.18 s/60°(5V)","load_unknown"),
                ("带载速度：0.31 s/60°(5V)","load_unknown"))
        before=deepcopy(self.rig.design)
        for line,verdict in values:
            with self.subTest(line=line):
                signal=self.speed(line)
                self.assertEqual(signal["comparison"],verdict)
                self.assertEqual(signal["status"],"check")
                self.assertAlmostEqual(signal["sampled_s_per_60"],.24171,places=5)
                self.assertAlmostEqual(signal["conservative_s_per_60"],.197365,places=5)
                projection=visual.assess(dict(self.evidence,quotes=[line]),self.rig.ctx())
                self.assertEqual(projection["status"],"blocked")
                self.assertNotIn("servo_speed",[c["key"] for c in projection["checks"]])
        self.assertEqual(self.rig.design,before)

    def test_one_voltage_two_wires_and_one_placed_direct_output(self):
        sys=self.rig.design["systems"]
        sys["components"][0].pop("v")
        sys["components"][0].update(min_v=4.8,max_v=6)
        sys["components"].append(dict(part="src",role="supply",v=5))
        line="空载速度：0.3s/60°(5V)"
        self.assertIsNone(self.speed(line))
        sys["wires"]=[["src.pos","act.pos"]]
        self.assertIsNone(self.speed(line))
        sys["wires"].append(["act.neg","src.neg"])
        self.assertEqual(self.speed(line)["comparison"],"slow")
        from zhizao import m2_requirements
        self.assertEqual(m2_requirements.current_budget(self.rig.ctx()),(5,None,1.2))
        advice=visual.assess(dict(self.evidence,quotes=["堵转电流：1.4 A (4.8V)",line]),self.rig.ctx())
        self.assertIn("5 V、峰值 1.2 A",advice["power_check"])
        self.assertIn("4.8V",advice["power_check"])
        sys["wires"].append(["act.pos","src.neg"])
        self.assertIsNone(self.speed(line))
        self.assertIsNone(m2_requirements.current_budget(self.rig.ctx()))
        sys["wires"].pop()
        sys["components"][1]["v"]=7
        self.assertIsNone(self.speed(line))
        sys["components"][1]["v"]=5
        self.rig.joint["origin"]=[0,0,0]
        self.assertIsNone(self.speed(line))

    def test_no_splicing_of_conditions_units_or_different_quoted_variants(self):
        for line in ("0.15s/60°","0.15s/90°(5V)","0.15秒(5V)","0.15ms/60°(5V)",
                     "0.15s/60°(5V或6V)","0.15~0.20s/60°(5V)","-0.15s/60°(5V)",
                     "0.15s/60°(5V) (6V)","0.15MS/60°(5V)","0.15s/60°(5000mV)"):
            with self.subTest(line=line):
                result=self.speed("空载速度："+line,"工作电压：5V")
                self.assertTrue(result is None or result["comparison"]=="unclear",result)
        good="空载速度：0.18s/60°(5V)"
        self.assertEqual(self.speed(good,"工作速度：0.30s/60°(5V)")["comparison"],"unclear")
        self.assertEqual(self.speed(good,"空载速度：0.28s/60°(6V)")["comparison"],"screen_only")
        self.assertIsNone(self.speed(good,"型号：另一款"))
        self.assertIsNone(self.speed(good,"备注：连续旋转"))
        self.assertIsNone(self.speed(good,"备注：多型号通用参数"))

    def test_faster_variant_must_preserve_position_control(self):
        from zhizao import m2_visible_section
        ctx=self.rig.ctx()
        constraints=[r["label"] for r in ctx["requirements"] if r["hard"]]
        self.assertIn("位置控制",constraints)
        slow=["控制方式：位置控制","空载速度：0.30s/60°(5V)"]
        table=dict(link="https://item.jd.com/2024.html",title="舵机 蓝款",selected="蓝款",
                   options=["蓝款","黑款"],sections=[dict(heading="蓝款",lines=slow),dict(heading="黑款",lines=[])])
        for mode,expected in (([],0),(["控制模式：仅调速"],0),(["控制方式：PWM"],0),
                              (["控制方式：位置控制"],1),(["位置控制：支持"],1)):
            with self.subTest(mode=mode):
                table["sections"][1]["lines"]=mode+["空载速度：0.18s/60°(5V)"]
                hint=m2_variant_review.screen(table,"JD",ctx,constraints)
                self.assertEqual(hint["alternatives"],expected)
                self.assertEqual(m2_visible_section.extract(table,"蓝款","JD")["quotes"],slow)

    def test_fast_option_is_no_improvement_if_the_pulse_span_is_lost_or_off_target(self):
        ctx=self.rig.ctx()
        # 700 us of a 2000 us interval. 180±5° gives 61.25–64.75°.
        base=["帧频：50Hz","控制脉宽：500us~2500us"]
        current=base+["操作角度：180°±5°","空载速度：0.30s/60°(5V)"]
        table=dict(link="https://item.jd.com/2024.html",title="舵机 蓝款",selected="蓝款",
                   options=["蓝款","黑款"],sections=[dict(heading="蓝款",lines=current),dict(heading="黑款",lines=[])])
        for alt,expected in (([],0),(["操作角度：160°"],0),(["操作角度：210°"],0),
                             (["操作角度：180°±5°"],1),(["操作角度：180°±5°","型号：另一款"],0)):
            with self.subTest(alt=alt):
                table["sections"][1]["lines"]=base+alt+["空载速度：0.18s/60°(5V)"]
                self.assertEqual(m2_variant_review.screen(table,"JD",ctx,[])["alternatives"],expected)
        # With only the scale advisory, require a comparable alternative.
        table["sections"][0]["lines"]=base+["操作角度：160°"]
        table["sections"][1]["lines"]=base+["操作角度：180°±5°"]
        self.assertEqual(m2_variant_review.screen(table,"JD",ctx,[]),
                         dict(conflicts=[],alternatives=1,layout_or_control=["servo_scale"]))
        table["sections"][1]["lines"]=base[1:]+["操作角度：180°±5°"]
        self.assertIsNone(m2_variant_review.screen(table,"JD",ctx,[]))
        for angle,msg in (("160°","可能达不到目标"),("210°","可能超出目标")):
            report=visual.assess(dict(self.evidence,quotes=base+["操作角度："+angle]),ctx)
            self.assertEqual(report["status"],"blocked")
            self.assertIn(msg,report["design_reviews"][0]["summary"])

    def test_only_a_supported_alternative_is_suggested_to_the_model(self):
        from zhizao import m2_visible_section as visible
        ctx=self.rig.ctx()
        lines=["帧频：50Hz","控制脉宽：500us~2500us","空载速度：0.30s/60°(5V)"]
        table=dict(link="https://item.jd.com/2024.html",title="舵机 蓝款",selected="蓝款",
                   options=["蓝款","黑款"],sections=[dict(heading="蓝款",lines=lines),dict(heading="黑款",lines=[])])
        for alt,expected in ((["空载速度：0.22s/60°(5V)"],1),(["空载速度：0.18s/60°(5V)"],1),
                             (["空载速度：0.18s/60°(6V)"],0),(["动作速度：0.18s/60°(5V)"],0),
                             (["空载速度：0.32s/60°(5V)"],0),(["长度：16 mm"],0)):
            with self.subTest(alt=alt):
                table["sections"][1]["lines"]=lines[:2]+alt
                before=deepcopy(table)
                keys=set()
                hint=m2_variant_review.screen(table,"JD",ctx,[],improvements=keys)
                self.assertEqual(hint,dict(conflicts=[],alternatives=expected,layout_or_control=["servo_speed"]))
                self.assertEqual(len(keys),expected)
                self.assertEqual(table,before)
                self.assertEqual(visible.extract(table,"蓝款","JD")["quotes"],lines)
        table["sections"][1]["lines"]=["操作角度：180°","空载速度：0.18s/60°(5V)"]
        self.assertEqual(m2_variant_review.screen(table,"JD",ctx,[])["alternatives"],0)
        table["sections"][0]["lines"]=lines[:2]+["空载速度：0.12s/60°(6V)"]
        table["sections"][1]["lines"]=lines[:2]+["空载速度：0.18s/60°(5V)"]
        self.assertEqual(m2_variant_review.screen(table,"JD",ctx,[]),
                         dict(conflicts=[],alternatives=1,layout_or_control=["servo_conditions"]))
        table["sections"][1]["lines"]=lines[:2]+["空载速度：0.10s/60°(4.8V)"]
        self.assertIsNone(m2_variant_review.screen(table,"JD",ctx,[]))
