"""Only unchanged, enclosed through-openings may expose qualifying internal rays."""
import unittest

import cadquery as cq
import numpy as np

from zhizao import m5_apertures as holes
from zhizao import m5_preservation as preserve


def box(x, y, z, pos=(0, 0, 0)):
    return cq.Workplane("XY", origin=pos).box(x, y, z).val()


def frame(width=8, offset=0):
    return box(30, 26, 2).cut(box(width, 8, 4, (offset, 0, 0)))


def mesh(shape, axes, signs):
    vertices, faces = shape.tessellate(.03, .12)
    local = np.array([v.toTuple() for v in vertices])
    world = np.empty_like(local)
    world[:, axes] = local*signs
    return world, np.asarray(faces, dtype=np.int32)


class ApertureMaskTest(unittest.TestCase):
    scale = 10.

    def setup_scene(self, *, view="back", cover=None, new_cover=None, first=-3, second=-5):
        axes, signs, _ = preserve.VIEWS[view]
        cover = frame() if cover is None else cover
        old = {"cap": mesh(cover, axes, signs)}
        new = {"cap": mesh(new_cover, axes, signs) if new_cover is not None else old["cap"]}
        for source, height in ((old, first), (new, second)):
            if height is not None:
                source["inside"] = mesh(box(40, 40, 1, (0, 0, height)), axes, signs)
        keys = sorted(set(old) | set(new))
        camera = (axes, signs, np.zeros(3), self.scale)
        return [old, new, "cap", *camera, *preserve._layers(old, keys, *camera),
                *preserve._layers(new, keys, *camera)]

    def pixel(self, x, y):
        c = (holes.EDGE-1)/2
        return round(c+self.scale*y)*holes.EDGE+round(c+self.scale*x)

    def test_all_camera_axes_and_signs_only_the_aperture(self):
        for view in preserve.VIEWS:
            with self.subTest(view=view):
                args = self.setup_scene(view=view)
                mask = holes.aperture_mask(*args)
                self.assertEqual((mask.shape, mask.dtype), ((holes.EDGE**2,), np.dtype(bool)))
                self.assertEqual(mask.sum(), 80*80)
                self.assertTrue(mask[self.pixel(0, 0)])
                self.assertFalse(mask[self.pixel(5, 0)])   # cap
                self.assertFalse(mask[self.pixel(17, 0)])  # beyond silhouette

    def test_slot_to_edge_including_subpixel_and_diagonal_slits_is_not_a_hole(self):
        for width, yaw in ((2, 0), (.01, 0), (.02, 45)):
            with self.subTest(width=width, yaw=yaw):
                slot = box(25, width, 4, (12, 0, 0)).rotate((0, 0, 0), (0, 0, 1), yaw)
                args = self.setup_scene(cover=frame().cut(slot))
                self.assertFalse(holes.aperture_mask(*args).any())

    def test_blind_pocket_and_open_background_do_not_count(self):
        pocket = box(30, 26, 2).cut(box(8, 8, 2, (0, 0, 1)))
        self.assertFalse(holes.aperture_mask(*self.setup_scene(cover=pocket)).any())
        for missing in (dict(first=None), dict(second=None), dict(first=None, second=None)):
            self.assertFalse(holes.aperture_mask(*self.setup_scene(**missing)).any())

    def test_front_protrusion_flush_and_in_hole_surfaces_do_not_count(self):
        for height in (3, 0, -1.5):
            for key in ("first", "second"):
                with self.subTest(key=key, height=height):
                    args = self.setup_scene(**{key: height})
                    self.assertFalse(holes.aperture_mask(*args).any())

    def test_a_local_protrusion_does_not_hide_behind_another_sample(self):
        args = self.setup_scene()
        before, after, _, axes, signs, center, scale = args[:7]
        after["pin"] = mesh(box(2, 2, 1, (0, 0, 4)), axes, signs)
        keys = sorted(set(before) | set(after))
        args[7:] = [*preserve._layers(before, keys, axes, signs, center, scale),
                    *preserve._layers(after, keys, axes, signs, center, scale)]
        mask = holes.aperture_mask(*args)
        self.assertFalse(mask[self.pixel(0, 0)])
        self.assertTrue(mask[self.pixel(2, 0)])
        self.assertEqual(mask.sum(), 80*80-20*20)

    def test_no_exemption_even_in_shared_area_if_cap_or_hole_changed(self):
        for revised in (frame(8.01), frame(offset=.01), frame().translate((0, 0, .01))):
            self.assertFalse(holes.aperture_mask(*self.setup_scene(new_cover=revised)).any())
        args = self.setup_scene()
        del args[1]["cap"]
        self.assertFalse(holes.aperture_mask(*args).any())

    def test_only_equivalent_coplanar_triangulation_is_accepted(self):
        coords = np.array([[0., 0., 0.], [1., 0., 0.], [1., 1., 0.], [0., 1., 0.]])
        old = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
        new = np.array([[0, 1, 3], [1, 2, 3]], dtype=np.int32)
        self.assertTrue(holes._same_surface(coords, old, new))
        self.assertTrue(holes._same_surface(coords, old, old[::-1]))
        coords[0, 2] = .001
        self.assertFalse(holes._same_surface(coords, old, new))
        coords[0] = [.9, .9, 0]
        self.assertFalse(holes._same_surface(coords, old, new))

    def test_evidence_must_be_finite_complete_and_on_screen(self):
        args = self.setup_scene()
        args[-1][self.pixel(0, 0)] = np.nan
        args[-2][self.pixel(0, 1)] = 75
        self.assertFalse(holes.aperture_mask(*args)[self.pixel(0, 0)])
        self.assertFalse(holes.aperture_mask(*args)[self.pixel(0, 1)])
        args[5] = np.array([100., 0., 0.])
        self.assertFalse(holes.aperture_mask(*args).any())
        args[5] = np.zeros(3)
        args[1]["cap"] = (args[1]["cap"][0], np.array([[0, 1, -1]], dtype=np.int32))
        self.assertFalse(holes.aperture_mask(*args).any())


if __name__ == "__main__":
    unittest.main()
