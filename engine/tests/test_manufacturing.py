"""FDM prechecks against analytic STL geometry and a real pinned project."""
import hashlib
import importlib.util
import json
import math
from types import SimpleNamespace
from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch
from element.base.frame import Pose
from engine.evaluator import EvaluationRequest, evaluate
from engine.tools.source import project_context


@unittest.skipUnless(importlib.util.find_spec('trimesh'), 'Optional trimesh unavailable')
class ManufacturingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import trimesh
        cls.context = project_context('examples/project_1')
        cls.box = trimesh.creation.box(extents=[10., 20., 30.])

    def run_mesh(self, mesh, policy, *, corrupt_hash=False):
        data = mesh.export(file_type='stl')
        digest = hashlib.sha256(data).hexdigest()
        context = replace(self.context, asset_resolver=lambda owner, ref: b'changed' if corrupt_hash else data)
        entry = {'ref': 'part/links/body/visuals/surface', 'owner': 'part', 'body': 'part/links/body',
                 'document': 'part/element.json', 'pointer': '/mechanical/links/body/visuals/surface',
                 'origin': Pose().model_dump(mode='json'),
                 'geometry': {'type': 'mesh', 'unit': 'mm', 'asset_ref': {
                     'artifact_id': digest, 'sha256': digest, 'media_type': 'model/stl'}}}
        with patch('engine.evaluator.printing.parts', return_value=([entry], ['part/links/body'], [])):
            return evaluate(context, {'metrics': policy})

    def oriented(self, metric, **extra):
        return {'metric': metric, 'scope': ['part'], 'orientations': {'part/links/body': [0., 0., 0., 1.]}, **extra}

    def test_mesh_quality_units_and_unmodified_assets(self):
        vertices = self.box.vertices.copy()
        report = self.run_mesh(self.box, [{'metric': 'print_geometry', 'scope': ['part']}])
        result = report.metrics[0]
        self.assertEqual(result.scalar, 1.)
        self.assertAlmostEqual(result.details[0]['volume_m3'], .000006)
        self.assertEqual(result.details[0]['boundary_edges'], 0)
        self.assertEqual(result.details[0]['nonmanifold_edges'], 0)
        self.assertIn('part/links/body/visuals/surface', result.source_map)
        self.assertTrue((vertices == self.box.vertices).all())

    def test_open_or_inverted_mesh_does_not_pass(self):
        open_mesh = self.box.copy()
        open_mesh.update_faces(list(range(len(open_mesh.faces) - 1)))
        result = self.run_mesh(open_mesh, [{'metric': 'print_geometry', 'scope': ['part']}]).metrics[0]
        self.assertEqual(result.scalar, 0.)
        self.assertGreater(result.details[0]['boundary_edges'], 0)
        inverted = self.box.copy()
        inverted.invert()
        result = self.run_mesh(inverted, [{'metric': 'print_geometry', 'scope': ['part']}]).metrics[0]
        self.assertEqual(result.scalar, 0.)
        self.assertLess(result.details[0]['volume_m3'], 0.)

    def test_explicit_orientation_controls_build_fit(self):
        spec = self.oriented('print_build_volume', build_volume_m=[.015, .025, .035])
        result = self.run_mesh(self.box, [spec]).metrics[0]
        self.assertEqual(result.scalar, 1.)
        for actual, expected in zip(result.details[0]['size_m'], [.01, .02, .03]):
            self.assertAlmostEqual(actual, expected)
        spec['orientations']['part/links/body'] = list(Pose.axis_angle((0., 0., 1.), math.pi / 2).rotation_xyzw)
        result = self.run_mesh(self.box, [spec]).metrics[0]
        self.assertEqual(result.scalar, 0.)
        self.assertLess(result.details[0]['margins_m'][0], 0.)

    def test_margin_and_missing_orientation_do_not_silently_pass(self):
        spec = self.oriented('print_build_volume', build_volume_m=[.015, .025, .035], xy_margin_m=.003)
        self.assertEqual(self.run_mesh(self.box, [spec]).scalar, 0.)
        for value in (
            {**spec, 'orientations': {'other/links/body': [0., 0., 0., 1.]}},
        ):
            result = self.run_mesh(self.box, [value]).metrics[0]
            self.assertIsNone(result.scalar)
            self.assertEqual(result.status, 'needs_input')

    def test_asset_hash_mismatch_never_scores(self):
        result = self.run_mesh(self.box, [{'metric': 'print_geometry', 'scope': ['part']}], corrupt_hash=True).metrics[0]
        self.assertIsNone(result.scalar)
        self.assertIn('STL unavailable', result.coverage.omissions[0])

    def test_visual_aliases_deduplicate_and_distinct_assets_require_selection(self):
        from engine.evaluator.printing import parts
        graphic = self.context.source.definition('case_front').mechanical.links['body'].visuals['surface']
        link = SimpleNamespace(visuals={'surface': graphic, 'alias': graphic})
        source = SimpleNamespace(
            unit_occurrences=lambda: {'part': SimpleNamespace(location=SimpleNamespace(path='part/element.json'), pointer='')},
            definition=lambda owner: SimpleNamespace(mechanical=SimpleNamespace(links={'body': link})))
        selected, bodies, missing = parts(source, ('part',))
        self.assertEqual(len(selected), 1)
        self.assertFalse(missing)
        link.visuals['alias'] = graphic.model_copy(update={'origin': Pose(translation_m=(.001, 0., 0.))})
        selected, bodies, missing = parts(source, ('part',))
        self.assertFalse(selected)
        self.assertIn('Ambiguous', missing[0])
        selected, bodies, missing = parts(source, ('part/links/body/visuals/surface',))
        self.assertEqual(len(selected), 1)
        self.assertFalse(missing)

    def test_missing_one_orientation_prevents_a_partial_score(self):
        spec = {'metric': 'print_build_volume', 'scope': ['case_front', 'case_rear'],
                'orientations': {'case_front/links/body': [0., 0., 0., 1.]}, 'build_volume_m': [.22, .22, .25]}
        result = evaluate(self.context, {'metrics': [spec]}).metrics[0]
        self.assertEqual(result.coverage.expected, 2)
        self.assertEqual(result.coverage.evaluated, 1)
        self.assertIsNone(result.scalar)
        self.assertIn('Missing explicit print orientation', result.coverage.omissions[0])

    def test_vertical_walls_and_bed_are_not_overhangs(self):
        spec = self.oriented('print_overhang', max_overhang_from_vertical_deg=45.,
                             bed_tolerance_m=.000001, normalization={'best': 0., 'worst': .0002})
        result = self.run_mesh(self.box, [spec]).metrics[0]
        self.assertEqual(result.scalar, 1.)
        self.assertEqual(result.value, 0.)
        self.assertEqual(result.details[0]['bed_face_count'], 2)

    def test_exact_cantilever_area_and_face_locations(self):
        import trimesh
        # Closed L-section extruded along Y: a 10x10 mm underside at Z=10 mm.
        polygon = [(0., 0.), (10., 0.), (10., 10.), (20., 10.), (20., 20.), (0., 20.)]
        vertices = [(x, y, z) for y in (0., 10.) for x, z in polygon]
        front = [(0, 1, 2), (0, 2, 5), (2, 3, 4), (2, 4, 5)]
        faces = front + [tuple(i + 6 for i in reversed(f)) for f in front]
        for a in range(6):
            b = (a + 1) % 6
            faces.extend([(a, a + 6, b + 6), (a, b + 6, b)])
        mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
        self.assertTrue(mesh.is_volume)
        spec = self.oriented('print_overhang', max_overhang_from_vertical_deg=45.,
                             bed_tolerance_m=.000001, normalization={'best': 0., 'worst': .0002})
        result = self.run_mesh(mesh, [spec]).metrics[0]
        self.assertAlmostEqual(result.value, .0001)
        self.assertAlmostEqual(result.scalar, .5)
        self.assertEqual(result.details[0]['risk_face_count'], 2)
        for face in result.details[0]['faces']:
            self.assertAlmostEqual(face['center_m'][2], .01)
            self.assertAlmostEqual(face['angle_from_vertical_deg'], 90.)
        del spec['normalization']
        result = self.run_mesh(mesh, [spec]).metrics[0]
        self.assertEqual(result.status, 'needs_input')
        self.assertIsNone(result.scalar)
        self.assertAlmostEqual(result.value, .0001)

    def test_invalid_normals_do_not_receive_a_risk_score(self):
        open_mesh = self.box.copy()
        open_mesh.update_faces(list(range(len(open_mesh.faces) - 1)))
        spec = self.oriented('print_overhang', max_overhang_from_vertical_deg=45.,
                             bed_tolerance_m=.000001, normalization={'best': 0., 'worst': .0002})
        result = self.run_mesh(open_mesh, [spec]).metrics[0]
        self.assertIsNone(result.scalar)
        self.assertIsNone(result.value)

    def test_profile_validation(self):
        spec = self.oriented('print_build_volume', build_volume_m=[.015, .025, .035])
        for candidate in (
            {**spec, 'scope': []}, {**spec, 'build_volume_m': [0., 1., 1.]},
            {**spec, 'xy_margin_m': .01}, {**spec, 'orientations': {}},
            {**spec, 'orientations': {'part/links/body': [0., 0., 0., 2.]}},
        ):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                EvaluationRequest.model_validate_json(json.dumps({'metrics': [candidate]}))

    def test_real_project_printing_profile(self):
        policy = json.loads(Path('engine/evaluator/examples/project_1_printing.json').read_text(encoding='utf-8'))
        original = self.context.snapshot_id
        report = evaluate(self.context, policy)
        quality, envelope, overhang = report.metrics
        self.assertEqual(quality.scalar, 1.)
        self.assertEqual(quality.coverage.evaluated, 2)
        self.assertEqual(envelope.scalar, 1.)
        self.assertIsNotNone(overhang.scalar)
        self.assertGreaterEqual(overhang.value, 0.)
        self.assertEqual(original, self.context.snapshot_id)
        self.assertTrue(all(r.evidence[0].input_asset_hashes for r in report.metrics))
        self.assertEqual(report.subject_snapshot_id, original)
        unavailable = evaluate(self.context, {'metrics': [{'metric': 'print_geometry', 'scope': ['controller']}]})
        self.assertIsNone(unavailable.scalar)
        self.assertIn('No declared visual STL', unavailable.metrics[0].coverage.omissions[0])


if __name__ == '__main__':
    unittest.main()
