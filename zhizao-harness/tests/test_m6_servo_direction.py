"""Validate directional servo commands against the actual generated templates."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import test_m6_offline_calibration as offline
from zhizao import kinematics, m6_control, m6_virtual_io


class ServoDirection(unittest.TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))
        self.parts={"cpu":{"role":"controller","logic_v":3.3},
                    "motor":{"role":"actuator","logic_v":3.3,"terminals":{}}}
        self.channel=dict(kind="servo",part="motor",port="signal",pin=7,low_us=1150,
                          high_us=1850,period_ms=1000,joint=0)
        self.plan=dict(controller="cpu",outputs=[self.channel],
                       enable=dict(mode="once_low",cycles=3,part="key",port="NO",dry_contact=True,pin=0))
        self.joint=dict(kind="rotate",law="sine",phase=0,cycles=3,range=[-25,39],parts=["flap"])
        self.motion=dict(period_s=3,joints=[self.joint])

    def build(self):
        self.checks=[]
        self.fw=m6_control.build(self.path,self.plan,self.parts,self.checks,motion=self.motion)
        self.assertTrue(self.fw["generated"],self.checks)
        self.source=(self.path/"main.py").read_bytes()
        self.guide="\n".join(m6_control.calibration_guide(self.fw))
        return self.fw["outputs"][0]

    def test_rest_ends_uses_one_clock_across_all_cycles_and_checks_signed_pulses(self):
        self.joint.update(time_law="rest_ends",phase=-.25)
        for reverse in (False,True):
            self.channel["reverse"]=reverse
            row=self.build()
            self.assertIn("平滑起停",self.guide)
            self.assertEqual(row["time_law"],row["joint_evidence"]["time_law"])
            result=self.fw["virtual_io"]
            self.assertEqual(result["status"],"pass",result)
            self.assertEqual(result["physical_status"],"pending")
            self.assertEqual(result["channels"][0]["time_law"],"rest_ends")
            self.assertEqual(result["channels"][0]["cycles_per_burst"],[3,3,3])
            self.assertIn(b"burst_phase(elapsed, spec[2])",self.source)
            # Check the actual template trace against CAD at every signal tick.
            stages,end=m6_virtual_io._schedule(3000)
            trace=m6_virtual_io._capture(m6_control._source([row],self.plan["enable"]),
                [row],self.plan["enable"],stages,end)[7]
            start=result["stages"][2]["signal_start_ms"]//result["sample_ms"]
            for ms in range(0,3001,result["sample_ms"]):
                angle=kinematics.value(self.joint,ms/3000)
                delta=int((angle+25)*700/64+.5)
                self.assertEqual(trace[start+ms//result["sample_ms"]],1850-delta if reverse else 1150+delta)
            self.assertNotEqual(trace[start+12],trace[start+112])
            self.assertEqual(trace[start+112],trace[start+212])

    def test_rest_ends_rejects_mixed_cycles_period_ambiguity_and_unbounded_run(self):
        self.joint.update(time_law="rest_ends",phase=.25)
        for patch in (dict(period_s=3.001),dict(joints=[self.joint,self.joint])):
            with self.subTest(patch=patch),self.assertRaisesRegex(ValueError,"平滑起停"):
                m6_control.build(self.path,self.plan,self.parts,[],motion=dict(self.motion,**patch))
        for gate in (None,dict(self.plan["enable"],cycles=1),dict(mode="while_low",pin=0,part="key",port="NO",dry_contact=True)):
            with self.subTest(gate=gate),self.assertRaisesRegex(ValueError,"平滑起停"):
                m6_control.build(self.path,dict(self.plan,enable=gate),self.parts,[],motion=self.motion)

    def test_rest_ends_timing_cannot_be_added_or_removed_from_saved_evidence(self):
        self.joint.update(time_law="rest_ends",phase=-.125)
        self.build()
        for omit in ("link","row","both"):
            fw=deepcopy(self.fw)
            row=fw["outputs"][0]
            if omit!="link":
                row.pop("time_law")
            if omit!="row":
                row["joint_evidence"].pop("time_law")
            result=m6_virtual_io.evaluate(fw,self.source)
            self.assertNotEqual(result["status"],"pass",result)
        from zhizao import m1_agent
        self.assertIn("time_law",m1_agent.INSTRUCTIONS)

    def test_omitted_direction_reproduces_the_legacy_firmware(self):
        self.plan["enable"]["pin"]=4
        self.assertIs(self.build()["reverse"],False)
        old=self.source
        # Trusted template digest recorded before adding reverse support.
        self.assertEqual(sha256(old.replace(b"\r\n",b"\n")).hexdigest(),
                         "3cd94c48123f329b796c9d123c113c289e823cec2d955c2faf1cf71252e26750")
        original=self.fw["compile"].get("sha256")
        self.channel["reverse"]=False
        self.build()
        self.assertEqual(self.source,old)
        self.assertEqual(self.fw["compile"].get("sha256"),original)

    def test_centered_one_shot_tracks_the_same_two_sides_and_stops(self):
        from zhizao import m1_agent
        self.assertIn("phase=-0.25",m1_agent.INSTRUCTIONS)
        self.assertIn("phase=0.25",m1_agent.INSTRUCTIONS)
        self.assertNotIn("phase 为 0，range 从 0 开始",m1_agent.INSTRUCTIONS)
        self.plan["enable"]["cycles"]=1
        for phase,bounds,reverse,first,pulse in (
                (.25,[-36,36],False,36,1850),(-.25,[-36,36],False,-36,1150),
                (-.75,[36,-36],True,-36,1150),(.75,[36,-36],True,36,1850)):
            with self.subTest(phase=phase,bounds=bounds,reverse=reverse):
                self.channel["reverse"]=reverse
                joint=dict(self.joint,axis=[0,0,1],origin=[0,0,0],cycles=1,phase=phase,range=bounds)
                self.motion=kinematics.normalize(dict(period_s=1,joints=[joint]),[dict(id="flap")])
                row=self.build()
                self.assertEqual(row["joint_evidence"]["first_target_deg"],first)
                self.assertIn(f"0° → {first}° → 0° → {-first}° → 0°",self.guide)
                virtual=self.fw["virtual_io"]
                self.assertEqual(virtual["status"],"pass")
                self.assertEqual(virtual["physical_status"],"pending")
                self.assertEqual(virtual["channels"][0]["cycles_per_burst"],[1,1,1])
                # The first press lasts well past stop. A separate press must
                # produce a fresh complete run, with no intervening pulses.
                events=offline.OfflineCalibration().simulate(self.source,[(100,1850),(2200,2350)],3700)
                trace={ms:us for ms,pin,us in events if pin==7}
                self.assertEqual(set(trace),set(range(130,1430,10))|set(range(2230,3530,10)))
                for start in (130,2230):
                    angles=[kinematics.value(self.motion["joints"][0],i/4) for i in range(5)]
                    self.assertEqual([round(v,6) for v in angles],[0,first,0,-first,0])
                    self.assertEqual([trace[start+250*i] for i in range(5)],
                                     [1500,pulse,1500,3000-pulse,1500])
                    self.assertEqual({trace[start+t] for t in range(1000,1300,10)},{1500})

    def test_midpoint_can_be_offset_from_the_assembly_zero_and_legacy_guides_replay(self):
        self.joint["phase"]=-.25
        row=self.build()
        self.assertIn("7° → -25° → 7° → 39° → 7°",self.guide)
        del row["joint_evidence"]["first_target_deg"]
        old="\n".join(m6_control.calibration_guide(self.fw))
        self.assertNotIn("每周期目标角顺序",old)
        self.assertIn("-25° 对应 1150 μs，39° 对应 1850 μs",old)

    def test_motion_phase_and_return_hold_follow_mirrored_physical_endpoints(self):
        self.parts["other"]=deepcopy(self.parts["motor"])
        self.plan["outputs"].append(dict(self.channel,pin=8,part="other",joint=1))
        self.channel["reverse"]=True
        self.motion["joints"].append(dict(self.joint,parts=["other_flap"]))
        for phase in (0,.125,.5,-.25):
            with self.subTest(phase=phase):
                for j in self.motion["joints"]:
                    j["phase"]=phase
                first=self.build()
                self.assertIs(first["reverse"],True)
                self.assertIs(self.fw["outputs"][1]["reverse"],False)
                self.assertEqual(first["drive"][2:],[1150,1850])
                self.assertEqual(first["sine_phase"],phase)
                self.assertEqual(first["joint_evidence"]["range_deg"],[-25,39])
                self.assertEqual(first["joint_evidence"]["mechanical_calibration"],"pending")
                bench=offline.OfflineCalibration()
                pulses=bench.simulate(self.source,[(100,220)],3600)
                traces={pin:{t:us for t,p,us in pulses if p==pin} for pin in (7,8)}
                self.assertEqual(set(traces[7]),set(range(130,3430,10)))
                for ms,reverse_us in traces[7].items():
                    forward_us=traces[8][ms]
                    elapsed=min(ms-130,3000)
                    angle=kinematics.value(self.joint,elapsed/3000)
                    expected=1150+700*(angle+25)/64
                    self.assertAlmostEqual(forward_us,expected,delta=.51)
                    self.assertEqual(reverse_us+forward_us,3000)
                for row in self.fw["calibration"]["channels"]:
                    actual=traces[row["pin"]]
                    self.assertEqual(actual[130],row["start_us"])
                    self.assertEqual({actual[t] for t in range(3130,3430,10)},{row["start_us"]})
                self.assertIn("-25° 对应 1850 μs，39° 对应 1150 μs",self.guide)
                self.assertIn("-25° 对应 1150 μs，39° 对应 1850 μs",self.guide)

    def test_calibration_press_durations_use_physical_pulse_and_go_home_one_step(self):
        for reverse in (False,True):
            self.channel["reverse"]=reverse
            self.build()
            copy=m6_control.calibration_copy(self.source,self.fw,7)
            # Bounce, held first press, short, exactly one second, exactly three seconds.
            pulses=offline.OfflineCalibration().simulate(copy,
                [(100,120),(300,3500),(4700,4900),(6100,7100),(8300,11300)],12000)
            self.assertEqual([us for _,_,us in pulses],[1500,1520,1500,1520 if reverse else 1480])
            self.assertIn("首次有效按键只发中点",self.guide)
            self.assertIn("40 ms 消抖",self.guide)
            self.assertIn("3 秒再松开只向程序起点靠近一步",self.guide)
            self.assertIn("程序起点为 "+("1850" if reverse else "1150")+" μs",self.guide)
            changed=deepcopy(self.fw)
            changed["outputs"][0]["reverse"]=not reverse
            with self.assertRaises(ValueError):
                m6_control.calibration_copy(self.source,changed,7)

    def test_inferred_joint_and_descending_angles_keep_input_endpoint_order(self):
        self.channel.pop("joint")
        self.channel["reverse"]=True
        self.plan.pop("enable")
        self.joint["range"]=[39,-25]
        row=self.build()
        self.assertEqual(row["joint_evidence"]["binding"],"inferred")
        self.assertEqual(row["joint_evidence"]["range_deg"],[39,-25])
        self.assertIn("39° 对应 1850 μs，-25° 对应 1150 μs",self.guide)
        self.assertIn("向程序起点 1850 μs 靠近一步",self.guide)

    def test_invalid_direction_or_binding_rejected_before_emission(self):
        def rejected(outputs,motion):
            plan=dict(self.plan,outputs=[outputs])
            with self.assertRaises(ValueError):
                m6_control.build(self.path,plan,self.parts,[],motion=motion)
            self.assertFalse((self.path/"main.py").exists())
        for value in (1,0,None,"true","false"):
            rejected(dict(self.channel,reverse=value),self.motion)
        for kind in ("digital","pwm"):
            out=dict(kind=kind,period_ms=1000,duty_pct=50,part="motor",port="signal",pin=7,reverse=True)
            if kind=="pwm":
                out["freq_hz"]=1000
            rejected(out,self.motion)
        out=dict(self.channel,reverse=True)
        rejected(dict(out,low_us=1850,high_us=1150),self.motion)
        for changes in (dict(kind="slide"),dict(law="linear"),dict(range=[5,5])):
            rejected(out,dict(period_s=3,joints=[dict(self.joint,**changes)]))
        out.pop("joint")
        rejected(out,{})
        rejected(out,dict(period_s=3,joints=[self.joint,self.joint]))
