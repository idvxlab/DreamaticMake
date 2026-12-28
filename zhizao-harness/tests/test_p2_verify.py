"""Counterexamples for the read-only digital delivery audit."""
from contextlib import redirect_stderr
import io
import json
from importlib.util import find_spec
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

from evaluations import p2_verify as audit


class DigitalKitAudit(unittest.TestCase):
    def test_no_published_revision_never_passes_or_changes_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            folder = project / ".m1"
            folder.mkdir()
            state = folder / "state.json"
            initial = json.dumps(dict(revision=0, history=[], active=None, work={"status": "running"}))
            state.write_text(initial, encoding="utf-8")
            result = audit.verify(project)
            self.assertEqual("unavailable", result["status"])
            self.assertEqual(initial, state.read_text(encoding="utf-8"))
            self.assertEqual([state], list(folder.iterdir()))
            with patch.object(sys, "argv", ["p2_verify.py", "--project", tmp, "--out", str(state)]), \
                 redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                audit.main()
            self.assertEqual(initial, state.read_text(encoding="utf-8"))

    def test_unpublished_or_wrong_release_does_not_trigger_recompile(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(audit, "recompile") as compiler:
            project = Path(tmp)
            (project/".m1").mkdir()
            (project/".m1"/"state.json").write_text('{"revision": 1, "history": [], "active": null}')
            result = audit.verify(project)
            self.assertEqual("failed", result["status"])
            self.assertIn("release", result["failures"])
            compiler.assert_not_called()

    def test_polarity_and_switched_supply(self):
        parts = {"s": dict(role="supply", terminals=["pos", "neg"]),
                 "q": dict(role="switch", terminals=["a", "b"]),
                 "x": dict(role="actuator", terminals=["pos", "neg"])}
        links = [("s.pos", "q.a"), ("q.b", "x.pos"), ("s.neg", "x.neg")]
        self.assertEqual({"x":"s"}, audit.trace_power(parts, links))
        for bad in [links[:-1], links+[("s.neg","q.b")], [("s.neg","x.pos"), ("s.pos","x.neg")]]:
            with self.assertRaises(ValueError):
                audit.trace_power(parts, bad)

    def test_disconnected_route_or_incorrect_program_pin(self):
        nodes = {p:dict(role=role, terminals=["pos","neg"])
                 for p, role in (("s","supply"), ("cpu","controller"), ("x","actuator"))}
        power = [{"from":"s."+pin, "to":pid+"."+pin} for pid in ("cpu","x") for pin in ("pos","neg")]
        segments = [{**edge, "refs":[dict(kind="power", index=i, segment=0)]}
                    for i, edge in enumerate(power)]
        segments.append({"from":"cpu.GPIO7", "to":"x.sig", "refs":[dict(kind="signal", index=0, segment=0)]})
        wiring = dict(components=nodes, wires=power, signals=[["cpu.GPIO7","x.sig"]], wire_plan={"segments":segments})
        fw = dict(controller="cpu", outputs=[dict(pin=7, part="x", port="sig", drive=[50,1000,900,1300],
                                                     kind="servo", joint=0, sine_phase=0)])
        motion = dict(period_s=2, joints=[dict(cycles=2,phase=0)])
        source = b"CHANNELS = [(7,50,1000,900,1300,0)]\nENABLE=None\nACTIVE_LOW=True\nBURST=0\nTOGGLE=False\n"
        self.assertEqual(4, audit.check_wires(wiring,fw,motion,source)["power"])
        with self.assertRaisesRegex(ValueError, "GPIO"):
            audit.check_wires(wiring,fw,motion,source.replace(b"(7,",b"(6,"))
        segments[-1]["from"] = "cpu.GPIO9"
        with self.assertRaisesRegex(ValueError, "不连通"):
            audit.check_wires(wiring,fw,motion,source)

    def test_static_timeline_or_lost_assembly_step(self):
        joint = dict(parts=["x"], range=[0, 2], kind="slide", law="linear", cycles=1, phase=0)
        timeline = [dict(fraction=i/4,values=[i/2]) for i in range(5)]
        motion = dict(spec=dict(joints=[joint], period_s=1), timeline=timeline,
                      sequence=dict(paths=[dict(id="insert0",part="x")]))
        view = dict(parts=[dict(id="x"),dict(id="y")],
                    walkthrough=dict(steps=[dict(paths=["insert0"],moving=["x"],offset_mm=[0,0,4])]))
        self.assertEqual(1, audit.motion_evidence(motion,view)["assembly_movements"])
        timeline[-1]["values"] = [0]
        with self.assertRaisesRegex(ValueError, "轨迹"):
            audit.motion_evidence(motion,view)
        timeline[-1]["values"] = [2]
        view["walkthrough"]["steps"].clear()
        with self.assertRaisesRegex(ValueError, "路径"):
            audit.motion_evidence(motion,view)

    def test_distinguish_estimate_drift_from_stale_slice(self):
        ref = dict(filament_g=10, duration="1h 1m 8s")
        drift = audit.estimate_deltas(dict(filament_g=10, duration="1h 1m 10s"), ref)
        self.assertLess(abs(drift["delta_s"]), drift["tolerance_s"])
        stale = audit.estimate_deltas(dict(filament_g=12, duration="1d 1h"), ref)
        self.assertGreater(abs(stale["delta_g"]), stale["tolerance_g"])
        self.assertGreater(abs(stale["delta_s"]), stale["tolerance_s"])

    @unittest.skipUnless(find_spec("numpy"), "STL readback needs the CAD Python environment")
    def test_same_volume_but_shifted_or_rotated_print_is_rejected(self):
        o, x, y, z = (0,0,0), (1,0,0), (0,2,0), (0,0,3)
        faces = [(o,y,x), (o,x,z), (o,z,y), (x,y,z)]
        blob = bytes(80)+struct.pack("<I", len(faces))+b"".join(
            struct.pack("<12fH", 0, 0, 0, *a, *b, *c, 0) for a,b,c in faces)
        item = dict(up="+Z", axis_order=[0,1,2], axis_sign=[1,1,1], source_sha256=audit.digest(blob))
        measured = dict(volume_mm3=1, bounds_mm=[8,20,30,10,21,33])
        pose = dict(rotation_deg=[0,0,90], offset_mm=[10,20,30])
        self.assertAlmostEqual(1, audit.print_geometry(blob, item, pose, measured)["print_stl_volume_mm3"])
        for change in ({"offset_mm":[11,20,30]}, {"rotation_deg":[0,0,0]}):
            with self.assertRaisesRegex(ValueError, "包络偏差"):
                audit.print_geometry(blob, item, {**pose, **change}, measured)


if __name__ == "__main__":
    unittest.main()
