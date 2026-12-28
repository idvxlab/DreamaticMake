"""Horizontal support is a surface-coverage claim in the current assembly."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cadquery as cq

from zhizao import m1_geometry as geometry
from zhizao import m1_reserve_solids as reserve
from zhizao import m1_support_solids as support


def box(x=62, y=29, h=4):
    return cq.Workplane("XY").box(x, y, h).val()


def hole(radius=2):
    return cq.Workplane("XY", origin=(0, 0, -5)).circle(radius).extrude(10).val()


def in_process(root, task):
    # Generated test fixtures only. Keep the STEP readback in every test.
    with patch.object(Path, "cwd", return_value=root):
        return support.worker(task)


class SupportSolidsTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.worker_patch = patch.object(geometry, "_run_worker", side_effect=in_process)
        self.fast = self.worker_patch.start()
        self.addCleanup(self.worker_patch.stop)

    def build(self, *, module=None, shelf=None, pad=None, gap=0, yaw=0, shift=0):
        assembly = cq.Assembly(name="m1_assembly")
        parts = {}
        components = {"module": (module or box(), shift, 2+gap), "shelf": (shelf or box(66, 34), 0, -2)}
        if pad is not None:
            components["pad"] = (pad, 0, .5)
        for key, (shape, dx, z) in components.items():
            pose = cq.Location(13+dx, -20, z+9, 0, 0, yaw)
            cq.exporters.export(shape, str(self.folder / (key+".step")))
            assembly.add(shape, name=key, loc=pose)
            parts[key] = dict(geometry._measure(shape.moved(pose)), local_size=geometry._measure(shape)["size"])
        assembly.export(str(self.folder / "assembly.step"))
        self.measured = {"parts": parts}

    def trial(self, **options):
        request = {"module": dict({"mount": "shelf", "size_mm": [62, 29]}, **options)}
        row = support.screen_many(self.folder, self.measured, request)["module"]
        json.dumps(row, allow_nan=False)
        return row

    def test_real_worker_through_layer_leaves_inputs_unchanged(self):
        self.build(gap=1, pad=box(h=1))
        files = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        before = deepcopy(self.measured)
        self.worker_patch.stop()
        row = self.trial(through="pad", gap_mm=1)
        self.assertEqual(row["status"], "pass", row)
        self.assertEqual((row["required_mm2"], row["gap_mm"], row["bottom_z_mm"]), (1798, 1, 10))
        for name in ("missing", "base_missing", "mount_missing", "through_bottom_missing", "through_top_missing"):
            self.assertEqual(row[name+"_mm2"], 0)
        self.assertEqual(self.measured, before)
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()}, files)

    def test_yaw_and_shelf_inside_housing(self):
        outside = box(2, 3, 12).translate((37, 0, 4))
        shelf = cq.Compound.makeCompound([box(66, 34), outside])
        for yaw in (0, 90, 23):
            with self.subTest(yaw=yaw):
                self.build(yaw=yaw, shelf=shelf)
                row = self.trial()
                self.assertEqual(row["status"], "pass", row)
                self.assertEqual((row["missing_mm2"], row["gap_mm"]), (0, 0))

    def test_shelf_overhang_and_placement_are_not_just_distance(self):
        for width, shift in ((60, 0), (66, 4)):
            with self.subTest(width=width):
                self.build(shelf=box(width, 34), shift=shift)
                row = self.trial(gap_mm=0)
                self.assertEqual((row["status"], row["gap_mm"]), ("fail", 0))
                self.assertEqual((row["base_missing_mm2"], row["mount_missing_mm2"], row["missing_mm2"]),
                                 (0, 58, 58))

    def test_holes_and_corners_count_once_in_the_footprint(self):
        cut = hole()
        self.build(module=box().cut(cut), shelf=box(66, 34).cut(cut))
        row = self.trial()
        self.assertEqual(row["status"], "fail")
        for name in ("missing_mm2", "mount_missing_mm2", "base_missing_mm2"):
            self.assertAlmostEqual(row[name], math.pi*4, places=6)
        self.build(module=box().cut(box(4, 4, 8).translate((31, 14.5, 0))))
        row = self.trial()
        self.assertEqual((row["status"], row["missing_mm2"], row["mount_missing_mm2"]), ("fail", 4, 0))

    def test_coplanar_patches_combine_but_recessed_material_does_not(self):
        for slot in (0, 1):
            width = (62-slot)/2
            halves = [box(width, 29).translate((s*(width+slot)/2, 0, 0)) for s in (-1, 1)]
            if slot:
                halves.append(box(1, 29, 2).translate((0, 0, -1)))
            self.build(shelf=cq.Compound.makeCompound(halves))
            row = self.trial()
            self.assertEqual(row["status"], "fail" if slot else "pass", row)
            self.assertEqual(row["mount_missing_mm2"], 29*slot)

    def test_diagonal_seam_is_not_a_rectangle_edge(self):
        a, b, c, d = (-31, -14.5), (31, -14.5), (31, 14.5), (-31, 14.5)
        halves = [cq.Workplane("XY", origin=(0, 0, -2)).polyline(points).close().extrude(4).val()
                  for points in ((a, b, c), (c, d, a))]
        self.build(module=cq.Compound.makeCompound(halves), yaw=35)
        self.assertEqual(self.trial()["status"], "pass")

    def test_gap_requires_a_matching_layer_for_contact(self):
        self.build(gap=1, pad=box(h=1))
        self.assertEqual(self.trial(gap_mm=1)["status"], "projected")
        self.assertEqual(self.trial()["status"], "unknown")
        self.assertEqual(self.trial(gap_mm=0)["status"], "fail")
        self.assertEqual(self.trial(through="pad")["status"], "pass")
        self.assertEqual(self.trial(through="pad", gap_mm=.5)["status"], "fail")
        for offset in (.1, -.1):
            self.build(gap=1, pad=box(h=.8).translate((0, 0, offset)))
            row = self.trial(through="pad", gap_mm=1)
            self.assertEqual(row["status"], "fail", row)
            self.assertIn("下表面" if offset > 0 else "上表面", row["reason"])

    def test_oversized_shifted_pad_and_blind_recess(self):
        self.build(gap=1, pad=box(66, 34, 1).translate((4, 0, 0)))
        row = self.trial(through="pad")
        self.assertEqual((row["status"], row["missing_mm2"]), ("fail", 58))
        self.assertEqual((row["through_top_missing_mm2"], row["through_bottom_missing_mm2"]), (58, 58))
        self.build(gap=1, pad=box(h=1).cut(box(4, 4, 1).translate((0, 0, -.5))))
        row = self.trial(through="pad")
        self.assertEqual((row["status"], row["missing_mm2"]), ("fail", 16))
        self.assertEqual((row["through_top_missing_mm2"], row["through_bottom_missing_mm2"]), (0, 16))

    def test_apparent_coverage_cannot_hide_an_intrusion_or_two_floating_sheets(self):
        boss = box(2, 2, 1).translate((0, 0, 2.5))
        self.build(shelf=cq.Compound.makeCompound([box(66, 34), boss]))
        row = self.trial()
        self.assertEqual((row["status"], row["missing_mm2"]), ("fail", 0))
        self.assertIn("相交", row["reason"])
        skins = [box(h=.2).translate((0, 0, z)) for z in (-.4, .4)]
        self.build(gap=1, pad=cq.Compound.makeCompound(skins))
        row = self.trial(through="pad")
        self.assertEqual((row["status"], row["missing_mm2"]), ("fail", 0))
        self.assertIn("断开", row["reason"])
        pads = [box(31, 29, 1).translate((x, 0, 0)) for x in (-15.5, 15.5)]
        self.build(gap=1, pad=cq.Compound.makeCompound(pads))
        self.assertEqual(self.trial(through="pad")["status"], "pass")

    def test_unsupported_inputs_stale_readback_or_budget_never_pass(self):
        self.build()
        for options in (dict(through="shelf"), dict(mount="module"), dict(through="absent"),
                        dict(size_mm=[62, float("nan")]), dict(gap_mm=-1)):
            self.assertEqual(self.trial(**options)["status"], "unknown")
        self.fast.assert_not_called()
        with patch.object(reserve, "_MAX_INTERSECTIONS", 0):
            self.assertEqual(self.trial()["status"], "unknown")
        self.measured["parts"]["module"]["min"][0] += .1
        self.assertEqual(self.trial()["status"], "unknown")
        self.build()
        cq.exporters.export(box(60, 29), str(self.folder / "module.step"))
        self.assertEqual(self.trial()["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
