"""Exercise only numeric host templates. No project execution or hardware imports."""
from copy import deepcopy
from hashlib import sha256
import json
import sys
from unittest import TestCase
from unittest.mock import patch

from zhizao import m6_control, m6_virtual_io as virtual


def fixture(period=1500,cycles=3,*,dry=True,phase=0,reverse=False,multi=False,crlf=False):
    key={"mode":"once_low","pin":14,"cycles":cycles,"dry_contact":dry}
    row=dict(kind="servo",pin=15,drive=[50,period,1500,1720],reverse=reverse)
    if phase is not None:
        row["sine_phase"]=phase
    channels=[row]
    if multi:
        channels.append(dict(row,pin=3,drive=[50,period,1150,1850],reverse=not reverse))
    source=m6_control._source(channels,key).encode()
    if crlf:
        source=source.replace(b"\n",b"\r\n")
    return dict(generated=True,source="main.py",enable=key,outputs=channels,
                calibration=m6_control._calibration(channels,key),source_sha256=sha256(source).hexdigest()),source


class VirtualIO(TestCase):
    def test_held_boot_bounce_press_long_hold_and_repress_share_one_run(self):
        fw,source=fixture(crlf=True)
        before=deepcopy(fw)
        machine=sys.modules.get("machine")
        time=sys.modules["time"]
        receipt=virtual.evaluate(fw,source)
        self.assertEqual(fw,before)
        self.assertIs(sys.modules.get("machine"),machine)
        self.assertIs(sys.modules["time"],time)
        self.assertEqual(receipt["status"],"pass",receipt)
        self.assertEqual(receipt["physical_status"],"pending")
        self.assertIn("实机波形",receipt["scope"])
        self.assertNotIn(receipt["scope"],receipt["summary"])
        self.assertEqual(receipt["source_sha256"],sha256(source).hexdigest())
        self.assertEqual(receipt["button_pin"],14)
        self.assertEqual(receipt["timing_error_ms"],0)
        self.assertEqual(receipt["observed_motion_ms"],4500)
        self.assertEqual(receipt["home_ms"],300)
        rows=receipt["stages"]
        self.assertEqual([r["id"] for r in rows],["boot_held","bounce","short","held","repress"])
        self.assertEqual([r["bursts"] for r in rows],[0,0,1,1,1])
        self.assertEqual([r["cycles"] for r in rows],[0,0,3,3,3])
        self.assertEqual([r["active_ms"] for r in rows],[0,0,4800,4800,4800])
        self.assertGreater(rows[3]["press_ms"],rows[3]["active_ms"]+30)
        for row in rows[2:]:
            self.assertEqual(row["signal_start_ms"]-row["press_at_ms"],30)
            self.assertEqual(row["signal_stop_ms"]-row["signal_start_ms"],4800)
        self.assertEqual(receipt["channels"],[dict(pin=15,frequency_hz=50,min_us=1500,max_us=1720,
                         start_us=1500,home_us=1500,cycles_per_burst=[3,3,3],stopped=True)])
        self.assertEqual(json.loads(json.dumps(receipt)),receipt)

    def test_nonintegral_tick_rounds_only_the_end_of_the_full_run(self):
        for period,cycles,error in ((203,3,1),(201,1,9),(777,10,0),(1501,3,7)):
            with self.subTest(period=period,cycles=cycles):
                receipt=virtual.evaluate(*fixture(period,cycles,phase=-.125,reverse=True,multi=True))
                self.assertEqual(receipt["status"],"pass",receipt)
                self.assertEqual(receipt["timing_error_ms"],error)
                self.assertEqual(receipt["observed_motion_ms"],period*cycles+error)
                for ch in receipt["channels"]:
                    self.assertEqual(ch["cycles_per_burst"],[cycles]*3)
                    self.assertEqual(ch["start_us"],ch["home_us"])
                self.assertEqual([c["start_us"] for c in receipt["channels"]],[1688,1253])

    def test_active_low_without_dry_contact_and_triangular_wave(self):
        receipt=virtual.evaluate(*fixture(phase=None,dry=False,cycles=1))
        self.assertEqual(receipt["status"],"pass",receipt)
        self.assertEqual(receipt["channels"][0]["cycles_per_burst"],[1,1,1])

    def test_unsupported_plans_are_skipped_and_unresolvable_cases_are_pending(self):
        fw,source=fixture()
        for other in (None,{},dict(fw,generated=False),dict(fw,enable=None),
                      dict(fw,enable={"mode":"while_low"}),dict(fw,outputs=[dict(kind="digital")])):
            self.assertEqual(virtual.evaluate(other,source),{})
        for incomplete in ((fw,None),(dict(fw,source_sha256=None),source)):
            self.assertEqual(virtual.evaluate(*incomplete)["status"],"pending")
        with patch.object(virtual,"_capture",side_effect=AssertionError("sample cap was not enforced")):
            self.assertEqual(virtual.evaluate(*fixture(3600000,12))["status"],"pending")
        # The numeric triangle is so narrow that no polling instant hits its summit.
        fw,_=fixture(201,phase=None)
        fw["outputs"][0]["drive"][3]=1501
        fw["calibration"]=m6_control._calibration(fw["outputs"],fw["enable"])
        code=m6_control._source(fw["outputs"],fw["enable"]).encode()
        fw["source_sha256"]=sha256(code).hexdigest()
        self.assertEqual(virtual.evaluate(fw,code)["status"],"pending")

    def test_files_are_never_executed_even_if_an_altered_digest_matches(self):
        fw,source=fixture()
        changed=source+b"\nraise AssertionError('must never run')\n"
        with patch.object(virtual,"_capture",side_effect=AssertionError("must reject before simulation")):
            for changed_fw,code in ((fw,changed),(dict(fw,source_sha256=sha256(changed).hexdigest()),changed),
                                    (dict(fw,source_sha256="0"*64),source),
                                    (dict(fw,calibration={}),source)):
                self.assertEqual(virtual.evaluate(changed_fw,code)["status"],"fail")

    def test_same_midpoint_and_source_do_not_prove_direction_or_trigger_duration(self):
        fw,source=fixture(period=1000,cycles=1,phase=.25)
        channel=fw["outputs"][0]
        link=dict(kind="rotate",law="sine",phase=.25,cycles=1,range_deg=[-30,30],first_target_deg=30,
                  motion_period_s=1,expected_period_ms=1000,timing="pass")
        channel.update(joint=0,joint_evidence=link)
        self.assertEqual(virtual.evaluate(fw,source)["status"],"pass")
        older=deepcopy(link)
        older.pop("first_target_deg")
        channel["joint_evidence"]=older
        self.assertEqual(virtual.evaluate(fw,source)["status"],"pass")
        with patch.object(virtual,"_capture",side_effect=AssertionError("stale movement reached simulation")):
            for bad in (None,dict(link,phase=-.25),dict(link,cycles=2),dict(link,motion_period_s=2),
                        dict(link,expected_period_ms=800),dict(link,first_target_deg=-30),
                        dict(link,range_deg=[30,-30]),dict(link,timing="pending")):
                with self.subTest(bad=bad):
                    channel["joint_evidence"]=bad
                    self.assertEqual(virtual.evaluate(fw,source)["status"],"fail")

    def test_strict_numbers_duplicates_and_limits_are_checked_before_source_generation(self):
        fw,source=fixture()
        with patch.object(m6_control,"_source",side_effect=AssertionError("unvalidated template")):
            for invalid in ({"pin":True},{"pin":-1},{"pin":14},{"pin":"__import__('machine')"},
                            {"drive":[50,0,1500,1720]},{"drive":[50,500,1800,1500]},
                            {"drive":[50,400,500,True]},{"drive":[50,200,500,2501]},
                            {"reverse":1},{"sine_phase":float("nan")},{"sine_phase":float("inf")}):
                bad=dict(fw,outputs=[dict(fw["outputs"][0],**invalid)])
                self.assertEqual(virtual.evaluate(bad,source)["status"],"fail")
            for invalid in ({"cycles":True},{"cycles":13},{"dry_contact":1},{"pin":"bad"}):
                bad=dict(fw,enable=dict(fw["enable"],**invalid))
                self.assertEqual(virtual.evaluate(bad,source)["status"],"fail")
            for size in (0,2,9):
                self.assertEqual(virtual.evaluate(dict(fw,outputs=fw["outputs"]*size),source)["status"],"fail")

    def test_faults_are_detected_from_observations(self):
        fw,source=fixture()
        capture=virtual._capture
        # Actual short-press activation is [430,5230) with hold [4930,5230).
        for tick,value in ((10,1500),(26,1500),(43,1590),(80,0),(88,1543),(494,1600),
                          (523,1500),(1050,1500),(1093,0)):
            def disturbed(*args):
                traces=capture(*args)
                traces[15][tick]=value
                return traces
            with self.subTest(tick=tick),patch.object(virtual,"_capture",disturbed):
                self.assertEqual(virtual.evaluate(fw,source)["status"],"fail")
