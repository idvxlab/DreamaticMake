"""Coupon location follows the printed solid, not a hard-coded hole or model."""
from copy import deepcopy
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import cadquery as cq
import numpy as np

from zhizao import m1_geometry, m6_fit_samples as fit, m6_print, m6_sample_walls as walls, m6_trial
from zhizao.m6_types import file_hash


class LocalSections(TestCase):
    def setUp(self):
        self.stage = Path(self.enterContext(TemporaryDirectory()))
        self.mesh = self.stage / "print" / "panel" / "print.stl"
        self.mesh.parent.mkdir(parents=True)

    def fixture(self, *, up="+Z", angles=(0, 0, 0), near=True, stepped=False):
        offset = [16, -31, 12]
        loc = cq.Location(*offset, *angles)
        axis = "y" if angles[0] == 90 else "x" if angles[1] == 90 else "z"
        plate = cq.Solid.makeBox(40, 16, 10)
        options = []
        for x in (7, 27):
            bands = []
            for z, length, diameter in ([(0, 6, 2), (6, 4, 5)] if stepped else [(0, 10, 2)]):
                plate = plate.cut(cq.Solid.makeCylinder(diameter / 2, length, (x, 8, z)))
                center = cq.Vertex.makeVertex(x, 8, z + length / 2).moved(loc).toTuple()
                bands.append(dict(axis=axis, center=list(center), length=length, diameter=diameter, internal=True))
            options.append(dict(part="panel", offset=offset, rotation=list(angles), bands=bands))
        if near:
            # A diagonal neighbouring pocket, not visible from the part bounding box.
            # Centre distance 4. It reaches only part of the bore depth.
            plate = plate.cut(cq.Solid.makeCylinder(1 if stepped else 2, 3, (30.2, 10.4, 8)))
        source = self.stage / "panel.stl"
        plate.exportStl(str(source), tolerance=.03, angularTolerance=.15, relative=False)
        _, manifest = m6_print._orient(source, self.mesh, up)
        return dict(manifest, print_stl="print/panel/print.stl", up=up), options

    def test_pocket_near_only_one_end_rotated_and_all_print_directions(self):
        for up, angles in zip(("+X", "-X", "+Y", "-Y", "+Z", "-Z"),
                              [(0, 0, 31), (90, 37, 0), (0, 90, 0)] * 2):
            with self.subTest(up=up):
                source, requests = self.fixture(up=up, angles=angles)
                chosen, evidence = walls.choose(self.stage, source, requests)
                self.assertIs(chosen, requests[1])
                self.assertEqual(evidence["status"], "sampled")
                self.assertAlmostEqual(evidence["near_wall_mm"], 1, delta=.01)
                # If the thinner bore was already the first, retain it.
                self.assertIs(walls.choose(self.stage, source, requests[::-1])[0], chosen)

    def test_stepped_hole_includes_short_second_band(self):
        source, requests = self.fixture(stepped=True, up="-Z")
        chosen, evidence = walls.choose(self.stage, source, requests)
        self.assertIs(chosen, requests[1])
        self.assertAlmostEqual(evidence["near_wall_mm"], .5, delta=.01)

    def test_outside_crop_allowance_preserves_original_order_without_claiming_a_wall(self):
        source, requests = self.fixture(near=False)
        chosen, evidence = walls.choose(self.stage, source, requests)
        self.assertIs(chosen, requests[0])
        self.assertEqual(evidence["status"], "sampled")
        self.assertIsNone(evidence["near_wall_mm"])

    def test_no_ranking_for_missing_geometry_partial_evidence_or_excessive_work(self):
        source, requests = self.fixture()
        moved = deepcopy(requests)
        moved[1]["bands"][0]["center"][0] += .3
        for info, options in ((source, moved), (dict(source, stl_sha256="stale"), requests),
                              (dict(source, print_stl="../wrong.stl"), requests),
                              (dict(source, axis_sign=[1, 1, -1]), requests), (source, requests * 33)):
            chosen, evidence = walls.choose(self.stage, info, options)
            self.assertIs(chosen, options[0])
            self.assertEqual(evidence, dict(status="unknown", candidates=len(options)))
        self.mesh.unlink()
        self.assertEqual(walls.choose(self.stage, source, requests)[1]["status"], "unknown")


class TrialSelection(TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        stage = cls.stage = Path(temp.name)
        base = cq.Solid.makeBox(40, 24, 10)
        lid = cq.Solid.makeBox(40, 24, 3, (0, 0, 10))
        for x in (10, 37.6):
            base = base.cut(cq.Solid.makeCylinder(1, 9, (x, 12, 2)))
            lid = lid.cut(cq.Solid.makeCylinder(1.5, 5, (x, 12, 9)))
        assembly = cq.Assembly()
        assembly.add(base, name="base")
        assembly.add(lid, name="cover")
        assembly.export(str(stage / "assembly.step"))
        base.exportStl(str(stage / "base.stl"), relative=False)
        pattern = dict(kind="hole_pattern", a="base", b="cover", axis="z", diameter_a=2, diameter_b=3, count=2)
        parts = [dict(id=key, offset=[0, 0, 0]) for key in ("base", "cover")]
        report = cls.report = dict(design=dict(parts=parts, mates=[pattern], systems={}),
            integration={"layout": {"slots": []}}, measurements=m1_geometry.inspect_step(stage / "assembly.step"),
            checks=[dict(id="mate/0/hole_pattern/base/cover", status="pass")])
        prints = m6_print.build(stage, [dict(part="base", material="PLA", up="+Z")], report, report["checks"], [])
        report["systems"] = {"prints": prints}
        fit.apply(stage, report)
        cls.book = dict(assembly_sha256=file_hash(stage / "assembly.step"), fit_samples=report["fit_samples"])

    def test_real_clipped_trial_keeps_thin_side_and_does_not_add_a_trial(self):
        samples = self.report["fit_samples"]
        row, = samples["rows"]
        self.assertEqual(samples["selection_version"], walls.VERSION)
        self.assertAlmostEqual(row["bands"][0]["center"][0], 37.6)
        self.assertEqual(row["wall_selection"]["near_wall_mm"], 1.4)
        self.assertIn("每段取 3 个截面", fit.criterion(row))
        self.assertIn("1.4 mm", "\n".join(fit.guide(samples)))
        self.assertIn("不代表全孔最薄处", fit.criterion(row))
        files = {}
        m6_trial._samples(self.stage, self.report, self.book, files.__setitem__)
        mesh = np.frombuffer(files[row["file"]], offset=84, dtype=[("p", "<f4", (4, 3)), ("attr", "<u2")])
        self.assertAlmostEqual(float(mesh["p"][:, 1:, 0].max()), 40)
        self.assertAlmostEqual(float(mesh["p"][:, 1:, 0].min()), 33.1, places=4)

    def test_export_rechecks_the_location_evidence_and_printed_solid(self):
        for mode in ("bands", "evidence", "version", "delete", "orientation"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                report = deepcopy(self.report)
                data = report["fit_samples"]
                row, = data["rows"]
                if mode == "bands":
                    row["bands"] = fit.select(report)[0][1]["bands"]
                elif mode == "evidence":
                    row["wall_selection"]["near_wall_mm"] = 7
                elif mode == "version":
                    data["selection_version"] = "future"
                elif mode == "orientation":
                    report["systems"]["prints"]["base"]["axis_order"] = [1, 2, 0]
                else:
                    data.pop("selection_version")
                    row.pop("wall_selection")
                m6_trial._samples(self.stage, report, dict(self.book, fit_samples=data), lambda *_: self.fail())

    def test_unversioned_plans_never_consult_new_mesh_ranking(self):
        legacy = deepcopy(self.report)
        legacy.pop("fit_samples")
        original, = fit.select(legacy)
        self.assertEqual(original[1]["bands"][0]["center"][0], 10)
        old_stage = Path(self.enterContext(TemporaryDirectory()))
        shutil.copyfile(self.stage / "assembly.step", old_stage / "assembly.step")
        shutil.copytree(self.stage / "print", old_stage / "print")
        # Produce the historic, first-bore coupon using the real STEP worker and slicer.
        with mock.patch.object(fit, "select", return_value=[original]):
            fit.apply(old_stage, legacy)
        samples = legacy["fit_samples"]
        self.assertNotIn("selection_version", samples)
        self.assertEqual(samples["rows"][0]["bands"][0]["center"][0], 10)
        with mock.patch.object(walls, "choose", side_effect=AssertionError("legacy rank")):
            files = {}
            m6_trial._samples(old_stage, legacy, dict(self.book, fit_samples=samples), files.__setitem__)
            self.assertEqual(list(files), ["samples/01/fit.stl"])
            with self.assertRaisesRegex(ValueError, "试样与本版孔位"):
                # Even if an old package has no selection metadata, the old location is still enforced.
                old = deepcopy(self.report["fit_samples"])
                old.pop("selection_version")
                old["rows"][0].pop("wall_selection")
                legacy["fit_samples"] = old
                m6_trial._samples(self.stage, legacy, dict(self.book, fit_samples=old), lambda *_: self.fail())
