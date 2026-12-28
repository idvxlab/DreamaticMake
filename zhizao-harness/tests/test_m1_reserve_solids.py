"""Allowance trials use the current static assembly, including mounting hardware."""
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cadquery as cq

from zhizao import m1_geometry as geometry
from zhizao import m1_reserve_solids as reserve


def box(x=2, y=2, z=2):
    return cq.Workplane("XY").box(x, y, z).val()


def in_process(root, task):
    # All fixtures are generated here. Avoid launching a CAD worker per failure
    # case, while still exercising real STEP import, placement and booleans.
    with patch.object(Path, "cwd", return_value=root):
        return reserve.worker(task)


class ReserveSolidsTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.worker_patch = patch.object(geometry, "_run_worker", side_effect=in_process)
        self.fast = self.worker_patch.start()
        self.addCleanup(self.worker_patch.stop)

    def build(self, **components):
        assembly = cq.Assembly(name="m1_assembly")
        parts = {}
        for key, (shape, *placement) in components.items():
            pose = cq.Location(*placement) if placement else cq.Location()
            cq.exporters.export(shape, str(self.folder / (key + ".step")))
            assembly.add(shape, name=key, loc=pose)
            parts[key] = dict(geometry._measure(shape.moved(pose)), local_size=geometry._measure(shape)["size"])
        assembly.export(str(self.folder / "assembly.step"))
        self.measured = {"parts": parts}

    def trial(self, size=(4, 2, 2), **kwargs):
        row = reserve.screen(self.folder, self.measured, "board", size, **kwargs)
        json.dumps(row, allow_nan=False)
        return row

    def test_real_worker_open_shell_and_all_options_contain_the_stationary_part(self):
        sleeve = cq.Workplane("XY").circle(10).circle(7).extrude(6).translate((0, 0, -3)).val()
        self.build(board=(box(),), shell=(sleeve,))
        original = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        measured = deepcopy(self.measured)
        self.worker_patch.stop()
        row = self.trial([4, 4, 4], alternatives=True)
        self.assertEqual(row["status"], "clear")
        self.assertEqual(row["center_blockers"], [])
        self.assertEqual(row["blockers"], [])
        self.assertEqual(row["best"], row["clear_options"][0])
        self.assertTrue(row["complete"])
        self.assertEqual((row["tested"], row["planned"]), (27, 27))
        self.assertEqual(len({tuple(o["min_mm"]) for o in row["clear_options"]}), 27)
        for o in row["clear_options"]:
            for i in range(3):
                self.assertGreaterEqual(o["extra_min_mm"][i], 0)
                self.assertGreaterEqual(o["extra_max_mm"][i], 0)
                self.assertAlmostEqual(o["min_mm"][i] + o["extra_min_mm"][i], -1)
                self.assertAlmostEqual(o["max_mm"][i] - o["extra_max_mm"][i], 1)
                self.assertAlmostEqual(o["max_mm"][i] - o["min_mm"][i], 4)
        self.assertEqual(self.measured, measured)
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()}, original)
        # A clear box in this open tube proves no enclosed volume, insertion or motion.
        self.assertNotIn("passed", row)

    def test_only_one_side_free_and_touching_is_allowed(self):
        self.build(board=(box(),), mounting_pad=(box(), -2, 0, 0, 0, 0, 0))
        row = self.trial(alternatives=True)
        self.assertEqual(row["status"], "clear")
        self.assertEqual(row["center_blockers"], ["mounting_pad"])
        self.assertEqual(row["blockers"], ["mounting_pad"])
        self.assertEqual(row["tested"], 3)
        self.assertEqual(row["clear_options"], [row["best"]])
        self.assertEqual(row["best"], dict(min_mm=[-1, -1, -1], max_mm=[3, 1, 1],
                                           extra_min_mm=[0, 0, 0], extra_max_mm=[2, 0, 0]))
        exact = self.trial([2, 2, 2])
        self.assertEqual((exact["status"], exact["tested"], exact["planned"]), ("clear", 1, 1))
        self.assertTrue(exact["complete"])
        self.assertNotIn("clear_options", exact)

    def test_all_positions_blocked_and_each_blocker_counted_once(self):
        self.build(board=(box(),), left=(box(), -2.5, 0, 0, 0, 0, 0), right=(box(), 2.5, 0, 0, 0, 0, 0))
        row = self.trial(alternatives=True)
        self.assertEqual(row["status"], "obstructed")
        self.assertEqual((row["tested"], row["planned"]), (3, 3))
        self.assertTrue(row["complete"])
        self.assertEqual(row["center_blockers"], ["left", "right"])
        self.assertEqual(row["blockers"], ["left", "right"])
        self.assertIsNone(row["best"])
        self.assertEqual(row["clear_options"], [])

    def test_world_pose_and_bulk_readback_once(self):
        self.build(board=(box(2, 3, 6), 10, 20, 30, 90, 0, 0), peer=(box(), 50, 0, 0, 0, 0, 0))
        rows = reserve.screen_many(self.folder, self.measured,
                                   {"board": [2, 6, 3], "peer": [4, 4, 4], "missing": [2, 2, 2]})
        self.fast.assert_called_once()
        self.assertEqual(rows["missing"]["status"], "unknown")
        self.assertEqual(rows["board"]["status"], "clear")
        self.assertEqual(rows["board"]["planned"], 1)
        for actual, expected in zip(rows["board"]["best"]["min_mm"], [9, 17, 28.5]):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual((rows["peer"]["tested"], rows["peer"]["planned"]), (1, 27))
        self.assertFalse(rows["peer"]["complete"])
        row = self.trial([2, 3, 6])
        self.assertEqual((row["status"], row["tested"], row["planned"]), ("oversize", 0, 0))
        self.assertIsNone(row["best"])

    def test_inconsistent_measurements_or_hidden_components_fail_closed(self):
        self.build(board=(box(),), far=(box(), 50, 0, 0, 0, 0, 0))
        original = self.measured
        for key, value in (("min", [0, 0, 0]), ("max", [1, 1, 1]), ("size", [1, 1, 1]),
                           ("local_size", [3, 2, 2]), ("volume", 7), ("solids", 2)):
            with self.subTest(key=key):
                self.measured = deepcopy(original)
                self.measured["parts"]["far"][key] = value
                self.assertEqual(self.trial()["status"], "unknown")
        self.measured = deepcopy(original)
        del self.measured["parts"]["far"]
        self.assertEqual(self.trial()["status"], "unknown")
        self.measured = original
        cq.exporters.export(box(2, 3, 4), str(self.folder / "far.step"))
        self.assertEqual(self.trial()["status"], "unknown")

    def test_reject_missing_or_shared_files_and_resource_exhaustion(self):
        self.build(board=(box(),), support=(box(), -2, 0, 0, 0, 0, 0))
        with patch.object(reserve, "_MAX_INTERSECTIONS", 0):
            self.assertEqual(self.trial()["status"], "unknown")
        with patch.object(geometry, "_run_worker", side_effect=TimeoutError()):
            self.assertEqual(self.trial()["status"], "unknown")
        self.fast.reset_mock()
        with patch.object(geometry, "_MAX_ARTIFACTS", 32):
            self.assertEqual(self.trial()["status"], "unknown")
        shared = self.folder / "shared.step"
        os.link(self.folder / "support.step", shared)
        self.assertEqual(self.trial()["status"], "unknown")
        shared.unlink()
        (self.folder / "support.step").unlink()
        self.assertEqual(self.trial()["status"], "unknown")
        (self.folder / "assembly.step").unlink()
        self.assertEqual(self.trial()["status"], "unknown")
        self.fast.assert_not_called()

    def test_boolean_failure_or_partial_search_does_not_release_options(self):
        self.build(board=(box(),), rail=(box(.8, 5, 2), -2.5, 0, 0, 0, 0, 0))
        with patch.object(reserve._Budget, "common", side_effect=RuntimeError("Invalid B-Rep")):
            self.assertEqual(self.trial()["status"], "unknown")
        with patch.object(reserve, "_SECONDS", 0):
            self.assertEqual(self.trial([2, 2, 2])["status"], "unknown")
        with patch.object(reserve, "_MAX_INTERSECTIONS", 1):
            row = self.trial([4, 4, 2], alternatives=True)
        self.assertEqual(row["status"], "unknown")
        self.assertFalse(row["complete"])
        self.assertGreater(row["tested"], 0)
        self.assertLess(row["tested"], row["planned"])
        self.assertIsNone(row["best"])
        self.assertEqual(row["clear_options"], [])

    def test_invalid_inputs_never_run_cad(self):
        self.measured = {"parts": {"board": {"min": [-1] * 3, "max": [1] * 3}}}
        for size in ([0, 2, 3], [1, 2, True], [float("nan"), 2, 3], [1, 2], None):
            row = self.trial(size, alternatives=True)
            self.assertEqual(row["status"], "unknown")
            self.assertEqual(row["clear_options"], [])
        self.measured["parts"]["../other"] = self.measured["parts"]["board"]
        self.assertEqual(self.trial()["status"], "unknown")
        self.fast.assert_not_called()
