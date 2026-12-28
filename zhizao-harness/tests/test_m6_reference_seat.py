"""Projected-area checks use geometry, never assumed electronics footprints."""
from math import pi
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cadquery as cq

from zhizao import m1_geometry as geometry, m1_reserve_solids as reserve, m6_reference_seat as seat


def block(x, y, z, at=(0, 0, 0)):
    return cq.Workplane().box(x, y, z).val().translate(at)


def hole(shape, x, r, low=-10, high=10):
    return shape.cut(cq.Solid.makeCylinder(r, high-low, (x, 0, low)))


def group(*shapes):
    return cq.Compound.makeCompound(list(shapes))


def world(support, **others):
    # The old part in the slot overlaps the entire proposed interface. It
    # must be replaced when testing visibility, not treated as an obstacle.
    solids = dict(module=block(30, 12, 6), shelf=support, **others)
    parts = {k: (s, geometry._measure(s)) for k, s in solids.items()}
    return SimpleNamespace(part="module", assembly_sha256="1"*64,
                           pieces=parts, budget=reserve._Budget())


class ReferenceSeat(unittest.TestCase):
    def setUp(self):
        self.module = block(20, 10, 2)
        self.shelf = block(22, 12, 2, (0, 0, -3))

    def measured(self, row, area, gap=1., total=200., normal=(0, 0, -1)):
        self.assertEqual(row["status"], "measured", row)
        self.assertEqual((row["part"], row["mount"], row["assembly_sha256"]), ("module", "shelf", "1"*64))
        for key, value in (("area_mm2", area), ("reference_area_mm2", total), ("gap_mm", gap)):
            self.assertAlmostEqual(row[key], value, places=6)
        for actual, expect in zip(row["normal"], normal):
            self.assertAlmostEqual(actual, expect, places=8)

    def unknown(self, row):
        self.assertEqual(row["status"], "unknown", row)
        self.assertTrue(row["reason"])
        for key in ("area_mm2", "gap_mm", "reference_area_mm2", "normal"):
            self.assertIsNone(row[key])

    def test_through_holes_different_faces_and_unrelated_solid_in_aperture(self):
        candidate = hole(self.module, -3, 2)
        shelf = hole(self.shelf, 4, 1)
        w = world(shelf, pin=block(.5, .5, .5, (-3, 0, -1.5)))
        self.measured(seat.evaluate(cq, candidate, w, "shelf"), 200-5*pi, total=200-4*pi)
        # Aligned through holes are removed once, not once per surface.
        self.measured(seat.evaluate(cq, candidate, world(hole(self.shelf, -3, 2)), "shelf"),
                      200-4*pi, total=200-4*pi)

    def test_blind_recess_on_mounting_side(self):
        candidate = hole(self.module, 1, 2, low=-4, high=-.25)
        self.measured(seat.evaluate(cq, candidate, world(self.shelf), "shelf"),
                      200-4*pi, total=200-4*pi)

    def test_placement_roll_pitch_yaw_and_flipped_support(self):
        for rotation in ((180, 0, 0), (90, 90, 90), (37, -21, 119)):
            with self.subTest(rotation=rotation):
                pose = cq.Location(-14, 19, 3, *rotation)
                shelf = block(14, 12, 2, (6, 0, -3))
                delta = cq.Vertex.makeVertex(0, 0, -1).moved(pose).Center()-cq.Vector(-14, 19, 3)
                w = world(shelf.moved(pose))
                self.measured(seat.evaluate(cq, self.module.moved(pose), w, "shelf"),
                              110, normal=delta.toTuple())

    def test_split_base_and_overlapping_solid_faces_cannot_inflate_projection(self):
        a, b = (block(10, 10, 2, (x, 0, 0)) for x in (-5, 5))
        left, right = (block(12, 12, 2, (x, 0, -3)) for x in (-4, 4))
        for halves in ((a, b), (b, a)):
            self.measured(seat.evaluate(cq, group(*halves), world(group(left, right)), "shelf"), 200)

    def test_closest_terrace_only_and_flush_contact(self):
        terrace = block(9, 5, 1, (1, 0, -1.5))
        shelf = self.shelf.fuse(terrace)
        self.measured(seat.evaluate(cq, self.module, world(shelf), "shelf"), 45, gap=0.)
        lowered = shelf.translate((0, 0, -.5))
        self.measured(seat.evaluate(cq, self.module, world(lowered), "shelf"), 45, gap=.5)

    def test_another_part_intercepts_even_a_small_area_of_the_gap(self):
        w = world(self.shelf, spacer=block(1, 1, .2, (9.8, 0, -1.25)))
        row = seat.evaluate(cq, self.module, w, "shelf")
        self.unknown(row)
        self.assertIn("遮挡", row["reason"])

    def test_ambiguous_clamp_scale_lateral_edge_and_collision_fail_closed(self):
        clamp = group(self.shelf, self.shelf.translate((0, 0, 6)))
        long_gap = self.shelf.translate((0, 0, -100))
        nearer_wall = group(self.shelf, block(1, 6, 2, (10.6, 0, 0)))
        collision = self.shelf.translate((0, 0, 1.1))
        for shape in (clamp, long_gap, nearer_wall, collision, block(1, 1, 1, (20, 20, 20))):
            self.unknown(seat.evaluate(cq, self.module, world(shape), "shelf"))
        self.unknown(seat.evaluate(cq, cq.Solid.makeSphere(1, angleDegrees1=-90), world(self.shelf), "shelf"))

    def test_no_anchor_budget_or_partial_result(self):
        w = world(self.shelf)
        for name in ("absent", "module", None):
            self.unknown(seat.evaluate(cq, self.module, w, name))
        with patch.object(seat, "_boolean", side_effect=RuntimeError("kernel error")):
            self.unknown(seat.evaluate(cq, self.module, w, "shelf"))
        w.budget.left = 0
        self.unknown(seat.evaluate(cq, self.module, w, "shelf"))
        w.budget.until = 0
        self.unknown(seat.evaluate(cq, self.module, w, "shelf"))


if __name__ == "__main__":
    unittest.main()
