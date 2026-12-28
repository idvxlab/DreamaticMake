"""The placed candidate is compared to each actual, verified neighbour, never itself."""
from contextlib import chdir
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import cadquery as cq

from zhizao import m1_geometry as geometry, m6_candidate_clearance as clearance


def box(x=0, y=0, z=0, width=2, depth=2, height=2):
    return cq.Solid.makeBox(width, depth, height, (x, y, z))


class CandidateClearance(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(chdir(self.root))
        self.assembly = self.root / "assembly.step"
        self.prepare({"part": (box(), cq.Location(4, 0, 0, 0, 0, 90)),
                      "wall": (box(), cq.Location(6, 0, 0, 0, 0, 0)),
                      "floor": (box(width=12, depth=8, height=1), cq.Location(0, -2, -1, 0, 0, 0))})

    def prepare(self, items):
        a = cq.Assembly(name="root")
        self.parts = {}
        for key, (solid, pose) in items.items():
            a.add(solid, name=key, loc=pose)
            cq.exporters.export(solid, str(self.root / (key + ".step")))
            self.parts[key] = geometry._measure(solid.moved(pose))
            self.parts[key]["local_size"] = geometry._measure(solid)["size"]
        a.export(str(self.assembly))
        self.digest = sha256(self.assembly.read_bytes()).hexdigest()

    def world(self):
        return clearance.load_world(cq, "part", self.parts, assembly_sha256=self.digest)

    def compare(self, candidate, **kw):
        return clearance.compare(cq, candidate, kw.get("part", "part"), kw.get("parts", self.parts),
                                 assembly_sha256=kw.get("digest", self.digest))

    def unknown(self, result):
        self.assertFalse(result["complete"])
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["pairs"], [])
        self.assertIsNone(result["min_distance_mm"])
        self.assertTrue(result["reason"])
        json.dumps(result, allow_nan=False)

    def test_pose_original_excluded_contact_gap_and_volume(self):
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        world = self.world()
        datum = clearance.original(world)
        self.assertEqual(geometry._measure(datum)["min"], [2, 0, 0])
        same = clearance.compare_world(cq, datum, world)
        self.assertTrue(same["complete"])
        self.assertEqual(same["assembly_sha256"], self.digest)
        self.assertEqual(same["contacts"], ["floor"])
        self.assertEqual(same["blockers"], [])
        self.assertEqual(same["status"], "contact")
        self.assertIn("未验证", same["scope"])
        self.assertEqual({r["part"]: r["distance_mm"] for r in same["pairs"]}, {"floor": 0., "wall": 2.})
        shifted = clearance.compare_world(cq, datum.translate((0, 0, .1)), world)
        self.assertEqual(shifted["status"], "clear")
        self.assertAlmostEqual(shifted["min_distance_mm"], .1)
        overlap = clearance.compare_world(cq, box(5, 0, 0), world)
        self.assertEqual(overlap["status"], "interference")
        self.assertEqual(overlap["blockers"], ["wall"])
        self.assertEqual(overlap["contacts"], ["floor"])
        self.assertAlmostEqual(next(r["intersection_mm3"] for r in overlap["pairs"] if r["part"] == "wall"), 4.)
        self.assertEqual(overlap["min_distance_mm"], 0.)
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()}, before)

    def test_compound_nearest_body_and_real_hollow_region(self):
        # Bounding boxes of shell and candidate overlap; the first solid sits inside a void.
        shell = box(0, 0, 0, 12, 12, 12).cut(box(1, 1, 1, 10, 10, 10))
        self.prepare({"part": (box(2, 2, 2), cq.Location()), "wall": (shell, cq.Location())})
        trial = cq.Compound.makeCompound([box(2, 2, 2), box(8.75, 5, 5)])
        result = self.compare(trial)
        self.assertTrue(result["complete"])
        self.assertEqual(result["candidate_mm"]["solids"], 2)
        self.assertEqual(result["status"], "clear")
        self.assertAlmostEqual(result["min_distance_mm"], .25)
        result = self.compare(trial.translate((.5, 0, 0)))
        self.assertEqual(result["status"], "interference")
        self.assertAlmostEqual(result["pairs"][0]["intersection_mm3"], 1)

    def test_fully_contained_and_multiple_contact_fragments(self):
        a = box(6.1, .1, .1, .5, .5, .5)
        b = box(7.1, .1, .1, .5, .5, .5)
        r = self.compare(cq.Compound.makeCompound([a, b]))
        self.assertEqual(r["status"], "interference")
        self.assertEqual(r["min_distance_mm"], 0.)
        self.assertAlmostEqual(sum(row["intersection_mm3"] for row in r["pairs"]), .25)
        # An internally overlapping compound must not cause a double-counted volume.
        self.unknown(self.compare(cq.Compound.makeCompound([a, a.translate((.25, 0, 0))])))

    def test_declarations_digest_and_missing_files_fail_closed(self):
        for name in ("volume", "solids", "size", "min", "max"):
            parts = deepcopy(self.parts)
            del parts["wall"][name]
            with self.subTest(field=name):
                self.unknown(self.compare(box(), parts=parts))
        for parts in ({}, {"part": self.parts["part"]}, dict(self.parts, WALL=self.parts["wall"]),
                      {k: v for k, v in self.parts.items() if k != "wall"},
                      dict(self.parts, floor=dict(self.parts["floor"], volume=1000))):
            self.unknown(self.compare(box(), parts=parts))
        for bad in ("wrong", None, "f"*64):
            self.unknown(self.compare(box(), digest=bad))
        self.unknown(self.compare(box(), part="old"))
        self.unknown(self.compare(box(), part="../old"))
        (self.root / "part.step").unlink()
        self.unknown(self.compare(box()))

    def test_duplicate_leaf_names_in_actual_assembly_are_rejected(self):
        top = cq.Assembly(name="root")
        for index, (key, data) in enumerate(self.parts.items()):
            child = cq.Assembly(name="group" + str(index))
            child.add(geometry._read_component(self.root / (key + ".step"), cq), name=key,
                      loc=cq.Location(*data["min"], 0, 0, 0))
            top.add(child)
        duplicate = cq.Assembly(name="second")
        duplicate.add(box(), name="wall", loc=cq.Location(4, 5, 6, 0, 0, 0))
        top.add(duplicate)
        top.export(str(self.assembly))
        self.digest = sha256(self.assembly.read_bytes()).hexdigest()
        ids = [name.split("/")[-1] for _, name, _, _ in cq.Assembly.load(str(self.assembly))]
        self.assertEqual(ids.count("wall"), 2)
        self.unknown(self.compare(box()))

    def test_incomplete_independent_read_and_moved_local_body_rejected(self):
        original = geometry._read_component
        def missing_root(path, cq):
            return box() if path.name == "assembly.step" else original(path, cq)
        with mock.patch.object(geometry, "_read_component", side_effect=missing_root):
            self.unknown(self.compare(box()))
        cq.exporters.export(box(1, 0, 0), str(self.root / "wall.step"))
        self.unknown(self.compare(box()))

    def test_invalid_standalone_geometry_and_unfinished_operations_give_no_partial_result(self):
        world = self.world()
        stray = cq.Edge.makeLine((0, 3, 0), (0, 4, 0))
        for bad in (None, stray, cq.Compound.makeCompound([box(), stray]), box(0, 0, 0, 10001)):
            self.unknown(clearance.compare_world(cq, bad, world))
        with mock.patch.object(clearance, "_distance", side_effect=[.1, RuntimeError("failed")]):
            self.unknown(clearance.compare_world(cq, box(2, 0, 1), world))
        with mock.patch.object(world.budget, "common", side_effect=RuntimeError("no boolean")):
            self.unknown(clearance.compare_world(cq, box(5, 0, 0), world))
        world.budget.until = 0
        self.unknown(clearance.compare_world(cq, box(), world))

    def test_resource_limits_and_numeric_contact(self):
        world = self.world()
        slight = clearance.compare_world(cq, box(2, 0, 5.e-7), world)
        self.assertEqual(slight["contacts"], ["floor"])
        self.assertGreater(slight["min_distance_mm"], 0)
        world.attempts = clearance._MAX_POSES
        self.unknown(clearance.compare_world(cq, box(), world))
        with mock.patch.object(geometry, "_MAX_ARTIFACTS", 64):
            self.unknown(self.compare(box()))
        with mock.patch.object(geometry, "MAX_PARTS", 2):
            self.unknown(self.compare(box()))
