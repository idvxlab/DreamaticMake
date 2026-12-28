"""Exercise generated, numeric-only control templates with simulated pins."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from zhizao import m6_control


class ServoBench(unittest.TestCase):
    def setUp(self):
        self.channels = [
            dict(pin=9, drive=[50, 400, 1100, 1800], sine_phase=.5),
            dict(pin=10, drive=[50, 500, 1451, 1500]),
            dict(pin=11, drive=[0, 500, 250, 0]),
            dict(pin=12, drive=[100, 500, 32768, 0]),
        ]
        self.events = []
        self.interrupt = False

    def load(self, gate=None, name="bench", source=None):
        events = self.events

        class Pin:
            OUT = 1

            def __init__(self, pin, mode, value):
                self.pin = pin
                events.append(("pin", pin, mode, value))

        class PWM:
            def __init__(self, line, freq, duty_u16):
                self.pin = line.pin
                events.append(("pwm", self.pin, freq, duty_u16))

            def duty_u16(self, value):
                events.append(("duty", self.pin, value))

            def deinit(self):
                events.append(("off", self.pin))

        def sleep(ms):
            events.append(("sleep", ms))
            if self.interrupt:
                raise KeyboardInterrupt

        scope = {"__name__":name}
        modules = {"machine":SimpleNamespace(Pin=Pin, PWM=PWM),
                   "time":SimpleNamespace(sleep_ms=sleep, ticks_ms=lambda:0, ticks_diff=lambda a,b:a-b)}
        with patch.dict(sys.modules, modules), patch("builtins.print"):
            exec(compile(source or m6_control._source(self.channels, gate), "<generated>", "exec"), scope)
        return scope

    def test_import_and_ungated_boot_are_quiet(self):
        self.load(name="__main__")
        self.load(gate={"mode":"once_low","cycles":3,"pin":0})
        self.assertEqual(self.events, [])
        self.assertEqual(m6_control.calibration_guide({}), [])

    def test_only_servo_pins_and_bounded_steps_after_midpoint(self):
        jog = self.load()["jog"]
        for args in [(11,), (12,), (1,), (9.0,), (9, 1), (9, "start"), (9, -1),
                     (9, 20), (9, 0.0), (9, False), (9, "run")]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                jog(*args)
        self.assertEqual(self.events, [])
        self.assertEqual(jog(10), 1475)
        self.assertEqual(self.events, [
            ("pin", 10, 1, 0), ("pwm", 10, 50, 0), ("duty", 10, (1475*65535+10000)//20000),
            ("sleep", 300), ("duty", 10, 0), ("off", 10)])
        self.assertEqual(jog(10, 1), 1495)
        self.assertEqual(jog(10, 1), 1500)
        before = len(self.events)
        with self.assertRaises(ValueError):
            jog(10, 1)
        self.assertEqual(len(self.events), before)
        self.assertEqual(jog(10, -1), 1480)
        self.assertEqual(jog(10), 1480)
        self.assertEqual(jog(10, "start"), 1460)
        self.assertEqual(jog(10, "start"), 1451)
        with self.assertRaises(ValueError):
            jog(10, -1)

    def test_home_follows_phase_and_each_axis_keeps_its_own_command(self):
        namespace = self.load()
        jog = namespace["jog"]
        self.assertEqual(jog(9), 1450)
        self.assertEqual(jog(10), 1475)
        self.assertEqual(jog(9, "start"), 1470)
        self.assertEqual(jog(10, "start"), 1455)
        for _ in range(17):
            last = jog(9, "start")
        self.assertEqual(last, 1800)
        self.assertEqual(self.events[-4], ("duty", 9, namespace["command"](namespace["CHANNELS"][0], 0)))
        self.assertEqual(jog(10, "start"), 1451)

    def test_interrupt_stops_and_next_move_is_bounded_by_last_command(self):
        jog = self.load()["jog"]
        self.assertEqual(jog(9), 1450)
        self.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            jog(9, -1)
        self.assertEqual(self.events[-2:], [("duty", 9, 0), ("off", 9)])
        self.interrupt = False
        self.assertEqual(jog(9, 1), 1450)

    def test_held_enable_cannot_start_servo_until_released_and_reasserted(self):
        self.channels = self.channels[:1]
        for mode in ("toggle_low", "while_high", "while_low", "once_low"):
            with self.subTest(mode=mode):
                now = 0
                commands = {}
                class Pin:
                    IN, OUT, PULL_UP, PULL_DOWN = range(4)
                    def __init__(self, *args, **kwargs): pass
                    def value(self):
                        active = now < 70 or now >= 120
                        return active if mode == "while_high" else not active

                class PWM:
                    def __init__(self, *args, **kwargs): pass
                    def duty_u16(self, value): commands[now] = value
                    def deinit(self): pass

                def advance(ms):
                    nonlocal now
                    now += ms
                    if now >= 190:
                        raise StopIteration

                scope = self.load({"mode":mode, "pin":2, "cycles":2})
                scope.update(Pin=Pin, PWM=PWM, ticks_ms=lambda:now, sleep_ms=advance)
                with self.assertRaises(StopIteration):
                    scope["run"]()
                self.assertFalse(any(v for t,v in commands.items() if t < 150))
                self.assertGreater(commands[150], 0)
                self.assertEqual(commands[190], 0)

    def test_no_false_calibration_for_digital_or_fixed_pwm(self):
        self.channels = self.channels[2:]
        self.assertNotIn("jog", self.load())
        self.assertIsNone(m6_control._calibration(self.channels, None))

    def test_generated_guide_uses_same_values_and_no_physical_pass(self):
        plan = {"controller":"cpu", "outputs":[
            {"part":"motor","pin":5,"port":"sig","kind":"servo",
             "low_us":1150,"high_us":1850,"period_ms":600}]}
        parts = {"cpu":{"role":"controller"}, "motor":{"role":"actuator","terminals":{}}}
        with TemporaryDirectory() as folder:
            stage = Path(folder)
            fw = m6_control.build(stage, plan, parts, [])
            code = (stage/"main.py").read_text(encoding="utf-8")
            self.assertEqual(self.load(source=code)["CAL"], {5:(1150, 1850, 1150)})
            self.assertIn(fw["compile"]["status"], {"pass", "pending"})
        cal = fw["calibration"]
        self.assertEqual(cal["channels"], [{"pin":5, "mid_us":1500, "start_us":1150}])
        self.assertEqual(cal["physical_status"], "pending")
        self.assertFalse(fw["tested_on_board"])
        self.assertTrue(cal["manual_run"])
        guide = "\n".join(m6_control.calibration_guide(fw))
        for text in ("bench.jog(5)", "bench.jog(5, 'start')", "1500 μs", "1150 μs",
                     "bench.run()", "断电", "切断动力", "不保证保持或回位"):
            self.assertIn(text, guide)
