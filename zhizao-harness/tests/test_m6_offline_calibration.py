"""Run the generated MicroPython program against a clock and simulated contacts."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from zhizao import m6_control


class StopBench(Exception):
    pass


class OfflineCalibration(unittest.TestCase):
    def setUp(self):
        scratch=TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder=Path(scratch.name)
        plan={"controller":"cpu","available_pins":[0,3,12],
              "enable":{"part":"key","port":"NO","dry_contact":True,"mode":"once_low","cycles":3,"pin":0},
              "outputs":[{"part":"a","port":"sig","kind":"servo","pin":3,
                          "low_us":1470,"high_us":1520,"period_ms":600},
                         {"part":"b","port":"sig","kind":"servo","pin":12,
                          "low_us":1200,"high_us":1800,"period_ms":600}]}
        parts={k:{"role":"actuator","terminals":{},"logic_v":3.3} for k in ("a","b")}
        parts["cpu"]={"role":"controller","logic_v":3.3}
        self.fw=m6_control.build(self.folder,plan,parts,[])
        self.source=(self.folder/"main.py").read_bytes()
        self.bench=m6_control.calibration_copy(self.source,self.fw,3)

    def simulate(self, source, presses, until, interrupt=False):
        self.events=[]
        events=self.events
        now=0

        class Pin:
            IN, OUT, PULL_UP, PULL_DOWN=range(4)

            def __init__(self,pin,mode,pull=None,*,value=None):
                self.pin=pin
                if mode==self.IN:
                    assert pin==0 and pull==self.PULL_UP
                else:
                    assert value==0

            def value(self):
                return not any(start<=now<end for start,end in presses)

        class PWM:
            def __init__(self,line,freq,duty_u16):
                assert freq==50 and duty_u16==0
                self.pin=line.pin

            def duty_u16(self,value):
                events.append((now,self.pin,value))

            def deinit(self):
                events.append((now,self.pin,"off"))

        def advance(ms):
            nonlocal now
            if interrupt and ms==300:
                raise KeyboardInterrupt
            now+=ms
            if now>=until:
                raise StopBench

        modules={"machine":SimpleNamespace(Pin=Pin,PWM=PWM),
                 "time":SimpleNamespace(ticks_ms=lambda:now,ticks_diff=lambda a,b:a-b,sleep_ms=advance)}
        with patch.dict(sys.modules,modules), self.assertRaises(KeyboardInterrupt if interrupt else StopBench):
            exec(compile(source,"<offline bench>","exec"),{"__name__":"__main__"})
        return [(t,p,round(v*20000/65535)) for t,p,v in events if isinstance(v,int) and v>0]

    def test_every_channel_and_the_normal_image_require_a_board_only_test(self):
        rows=m6_control.commissioning(self.fw)
        self.assertEqual([r["step"] for r in rows],["download","signals","unloaded"]*3)
        self.assertEqual([r["source"] for r in rows],["computer_usb","external","external"]*3)
        self.assertEqual([r["connected"] for r in rows],
                         [[],["cpu"],["cpu","a"],[],["cpu"],["cpu","b"],[],["cpu"],["cpu","a","b"]])
        self.assertEqual([r["program"] for r in rows],
                         ["calibration/GPIO3/main.py"]*3+["calibration/GPIO12/main.py"]*3+["main.py"]*3)
        self.assertIn("一次触发应往返 3 次",rows[-2]["text"])
        self.assertIn("300 ms 后停发",rows[-2]["text"])
        self.assertIn("30 ms",rows[-2]["text"])

    def test_held_on_boot_release_and_bounce_cannot_trigger(self):
        self.assertEqual(self.simulate(self.bench,[(0,2200),(2500,2520),(2700,6000)],5000),[])
        self.assertEqual(self.simulate(self.bench,[],1200),[])
        self.assertEqual(self.simulate(self.bench,[(10,180)],800),[])

    def test_one_bounded_step_after_release_no_repeat_or_overtravel(self):
        presses=[(0,2000),(2090,2110),(2200,2700),(3250,3370),(3900,4000),(4400,4500),
                 (4800,6300),(6900,10300),(10900,14300),(14900,16200)]
        pulses=self.simulate(self.bench,presses,17000)
        self.assertEqual(pulses,[(2740,3,1495),(3410,3,1515),(4040,3,1520),
                                 (6340,3,1500),(10340,3,1480),(14340,3,1470)])
        self.assertEqual(len(self.events),3*len(pulses))
        for i,(t,p,_) in enumerate(pulses):
            self.assertEqual(self.events[i*3+1:i*3+3],[(t+300,p,0),(t+300,p,"off")])

    def test_press_during_train_is_ignored_until_rearmed_and_reboot_forgets_position(self):
        pressed=[(100,200),(300,1100),(1250,1350)]
        self.assertEqual(self.simulate(self.bench,pressed,1900),[(240,3,1495),(1390,3,1515)])
        self.assertEqual(self.simulate(self.bench,[(110,250)],900),[(290,3,1495)])

    def test_each_copy_only_drives_its_own_output_and_interrupt_deenergizes(self):
        second=m6_control.calibration_copy(self.source,self.fw,12)
        self.assertEqual(self.simulate(second,[(100,200)],1000,interrupt=True),[(240,12,1500)])
        self.assertEqual(self.events[-2:],[(240,12,0),(240,12,"off")])
        self.assertIn(b"BENCH_PIN = None",self.source)
        self.assertEqual(self.bench.replace(b"BENCH_PIN = 3",b"BENCH_PIN = None"),self.source)
        run=self.simulate(self.source,[(100,220)],500)
        self.assertEqual({pin for _,pin,_ in run},{3,12})
        self.assertGreater(len(run),2)

    def test_no_other_pin_or_rewritten_program_can_be_packaged(self):
        for pin in (0,True,3.0,"3",13):
            with self.subTest(pin=pin), self.assertRaises(ValueError):
                m6_control.calibration_copy(self.source,self.fw,pin)
        with self.assertRaises(ValueError):
            m6_control.calibration_copy(self.bench,self.fw,3)
        changed=self.source+b"\n"
        with self.assertRaises(ValueError):
            m6_control.calibration_copy(changed,dict(self.fw,source_sha256=sha256(changed).hexdigest()),3)
        for key in ("enable","outputs","source_sha256","calibration"):
            fw=deepcopy(self.fw)
            del fw[key]
            with self.subTest(key=key),self.assertRaises(ValueError):
                m6_control.calibration_copy(self.source,fw,3)
        wrong=deepcopy(self.fw)
        wrong["calibration"]["channels"][0]["start_us"]+=1
        with self.assertRaises(ValueError):
            m6_control.calibration_copy(self.source,wrong,3)

    def test_guide_matches_pin_numbers_and_power_sequence(self):
        cal=self.fw["calibration"]
        self.assertEqual(cal["offline_button"]["pin"],0)
        guide="\n".join(m6_control.calibration_guide(self.fw))
        for text in ("calibration/GPIO3/main.py","calibration/GPIO12/main.py","BENCH_PIN = 3",
                     "BENCH_PIN = 12","BENCH_PIN = None","NO 接 GPIO0","1495 μs","1470 μs",
                     "实际板卡和舵机资料","空载","实测脉宽","按住不连发","完全断电","拔掉电脑 USB"):
            self.assertIn(text,guide)
        self.assertNotIn("import bench",guide)
        self.assertEqual(cal["physical_status"],"pending")
        self.assertEqual(self.fw["source_sha256"],sha256(self.source).hexdigest())


if __name__=="__main__":
    unittest.main()
