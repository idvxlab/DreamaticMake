"""Evaluation invariants, analytical geometry and real project tool integration."""
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from element.base.frame import Pose
from engine.evaluator import EvaluationRequest, evaluate, evaluate_project
from engine.evaluator.contracts import Coverage, LowerIsBetter, MetricResult
from engine.evaluator.normalization import clearance, lower_is_better
from engine.evaluator.service import EVALUATORS
from engine.execution import ExecutionResult
from engine.tools import ToolRunResult
from engine.tools.source import project_context


class EvaluatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = project_context('examples/project_1')

    def test_fixed_normalization_anchors_and_clipping(self):
        anchors = LowerIsBetter(best=10., worst=30.)
        self.assertEqual([lower_is_better(v, anchors) for v in (0, 10, 20, 30, 40)], [1., 1., .5, 0., 0.])
        self.assertEqual(clearance(.00015, .0003), .5)
        self.assertEqual(clearance(.001, .0003), 1.)
        self.assertEqual(clearance(1e308, 1e-308), 1.)
        for value in (float('nan'), float('inf')):
            with self.assertRaises(ValueError): lower_is_better(value, anchors)
        for required in (0., -1., float('inf')):
            with self.assertRaises(ValueError): clearance(1., required)

    def test_policy_rejects_ambiguous_or_nonfinite_configuration(self):
        for metrics in (
            [], [{'metric': 'clearance', 'options': {'minimum_m': 0.}}],
            [{'metric': 'material_volume', 'normalization': {'best': 2., 'worst': 1.}}],
            [{'metric': 'collision'}, {'metric': 'collision'}],
            [{'metric': 'collision', 'weight': float('inf')}],
            [{'metric': 'electrical_rules', 'scope': ['controller']}],
            [{'metric': 'collision', 'options': {'shell': 'ignored'}}],
        ):
            with self.subTest(metrics=metrics), self.assertRaises(ValueError):
                EvaluationRequest.model_validate_json(json.dumps({'metrics': metrics}))
        with self.assertRaises(ValueError):
            MetricResult(id='bad', metric='collision', status='pass', scalar=1.,
                coverage=Coverage(expected=2, evaluated=1))

    def test_native_joint_limits_report_bad_reference_and_gate_total(self):
        result = evaluate(self.context, {'metrics': [
            {'metric': 'joint_limits', 'options': {'positions': {'button_stop/joints/press': .0005}}},
            {'metric': 'electrical_rules'}]})
        self.assertEqual(result.scalar, 0.)
        joint = result.metrics[0]
        self.assertEqual(joint.status, 'fail')
        bad = [d for d in joint.details if d['code'] == 'joint.limit_violation']
        self.assertEqual(bad[0]['refs'], ['button_stop/joints/press'])
        self.assertAlmostEqual(bad[0]['margin'], -.0001)
        self.assertEqual(result.metrics[1].scalar, 1.)
        unknown = evaluate(self.context, {'metrics': [{'metric': 'joint_limits', 'scope': ['missing/joints/x']}]})
        self.assertIsNone(unknown.scalar)

    def test_aggregate_weights_missing_values_and_hard_gate(self):
        def fake(spec, session):
            value = None if spec.id == 'missing' else (.25 if spec.id == 'bad' else 1.)
            return MetricResult(id=spec.result_id, metric=spec.metric,
                status='unknown' if value is None else ('fail' if value < 1 else 'pass'), scalar=value,
                coverage=Coverage(expected=1, evaluated=0 if value is None else 1))
        with patch.dict(EVALUATORS, collision=fake):
            policy = {'metrics': [{'metric': 'collision', 'id': 'bad', 'weight': 3., 'hard_gate': False},
                                  {'metric': 'collision', 'id': 'good'}]}
            self.assertAlmostEqual(evaluate(self.context, policy).scalar, .4375)
            policy['metrics'][0]['hard_gate'] = True
            self.assertEqual(evaluate(self.context, policy).scalar, 0.)
            policy['metrics'][1]['id'] = 'missing'
            partial = evaluate(self.context, policy)
            self.assertIsNone(partial.scalar)
            self.assertEqual(partial.status, 'fail')
            self.assertAlmostEqual(partial.scored_weight_fraction, .75)
            policy['metrics'][1]['id'] = 'good'
            for spec in policy['metrics']: spec['weight'] = 1e308
            self.assertTrue(math.isfinite(evaluate(self.context, policy).scalar))

    def test_space_world_transform_and_partial_coverage(self):
        entry = {'ref': 'a/links/body/collisions/box', 'body': 'a/links/body', 'owner': 'a',
                 'geometry': {'type': 'box', 'size_m': [2., 4., 6.]}, 'margin_m': 0.,
                 'origin': Pose().model_dump(mode='json'), 'approximation': 'outer'}
        pose = Pose(translation_m=(10., 0., 0.)).compose(Pose.axis_angle((0., 0., 1.), math.pi / 2))
        policy = {'metrics': [{'metric': 'occupied_space', 'normalization': {'best': 24., 'worst': 72.}}]}
        with patch('engine.evaluator.space.collision_entries', return_value=([entry], [])), \
             patch('engine.evaluator.space.poses', return_value={'a/links/body': pose}):
            result = evaluate(self.context, policy).metrics[0]
            self.assertAlmostEqual(result.value, 48.)
            self.assertAlmostEqual(result.scalar, .5)
            self.assertEqual(result.evidence[-1].subject_snapshot_id, self.context.snapshot_id)
            size = result.details[-1]['size_m']
            for actual, expected in zip(size, [4., 2., 6.]): self.assertAlmostEqual(actual, expected)
            with patch('engine.evaluator.space.collision_entries', return_value=([entry], ['b/links/body'])):
                partial = evaluate(self.context, policy).metrics[0]
                self.assertEqual(partial.coverage.expected, 2)
                self.assertIsNone(partial.scalar)
                self.assertEqual(partial.status, 'unknown')
            entry['approximation'] = 'unknown'
            self.assertIsNone(evaluate(self.context, policy).metrics[0].scalar)

    def test_missing_logic_and_empty_pair_set_do_not_pass(self):
        result = evaluate(self.context, {'metrics': [{'metric': 'logic_scenario', 'scenario_ref': 'not-registered.json'}]})
        self.assertEqual(result.metrics[0].status, 'unsupported')
        self.assertIsNone(result.scalar)
        result = evaluate(self.context, {'metrics': [{'metric': 'collision', 'scope': ['case_front']}]})
        self.assertIsNone(result.scalar)
        self.assertNotEqual(result.metrics[0].status, 'pass')

    def test_cancellation_and_policy_hash(self):
        from dataclasses import replace
        context = replace(self.context, cancelled=lambda: True)
        first = evaluate(context, {'metrics': [{'metric': 'joint_limits'}]})
        self.assertEqual(first.metrics[0].status, 'cancelled')
        self.assertEqual(first.policy_hash, evaluate(context, first.policy).policy_hash)
        second = evaluate(context, {'metrics': [{'metric': 'joint_limits', 'weight': 2.}]})
        self.assertNotEqual(first.policy_hash, second.policy_hash)

    def test_worker_failure_and_stale_evidence_do_not_score(self):
        ev = ExecutionResult(run_id='failure', subject_snapshot_id=self.context.snapshot_id,
            options_hash='0' * 64, execution='failed', outcome='unknown')
        result = ToolRunResult(tool_id='fcl_collision', operation='collision', evidence=ev.model_dump(mode='json'),
            findings=({'code': 'worker.failed', 'message': 'Native worker unavailable', 'refs': []},))
        with patch('engine.evaluator.common.Session.tool', return_value=(SimpleNamespace(status='ready', requirements=()), result)):
            report = evaluate(self.context, {'metrics': [{'metric': 'collision'}]})
            self.assertEqual(report.metrics[0].status, 'error')
            self.assertIsNone(report.scalar)
            self.assertEqual(report.metrics[0].details[0]['code'], 'worker.failed')
        result = result.model_copy(update={'evidence': {**result.evidence, 'subject_snapshot_id': '0' * 64}})
        with patch('engine.evaluator.common.Session.tool', return_value=(SimpleNamespace(status='ready', requirements=()), result)):
            with self.assertRaisesRegex(ValueError, 'another design snapshot'):
                evaluate(self.context, {'metrics': [{'metric': 'collision'}]})

    def test_cli_real_project_and_invalid_policy(self):
        self.context.workspace.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.context.workspace) as directory:
            config = Path(directory) / 'policy.json'
            config.write_text(json.dumps({'metrics': [{'metric': 'joint_limits'}, {'metric': 'electrical_rules'}]}), encoding='utf-8')
            command = [sys.executable, '-B', '-m', 'engine.evaluator', 'examples/project_1', '--config', str(config)]
            run = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout)['scalar'], 1.)
            config.write_text(json.dumps({'metrics': []}), encoding='utf-8')
            run = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 2)
            self.assertIn('error', json.loads(run.stderr))

    @unittest.skipUnless(importlib.util.find_spec('sismic'), 'Optional Sismic unavailable')
    def test_real_registered_logic_assertions_and_empty_assertions(self):
        from dataclasses import replace
        from engine.tests.fixtures.statechart import statechart_context
        context = statechart_context(self.context)
        policy = {'metrics': [{'metric': 'logic_scenario', 'scenario_ref': 'simulation/interlock.json'}]}
        result = evaluate(context, policy)
        self.assertEqual(result.scalar, 1.)
        self.assertEqual(result.metrics[0].coverage.expected, 1)
        scenario = json.loads(context.scenario_resolver('simulation/interlock.json'))
        scenario['assertions'].append({'kind': 'at', 'at_s': .5, 'state': 'moving'})
        context = replace(context, scenario_resolver=lambda ref: json.dumps(scenario))
        result = evaluate(context, policy)
        self.assertEqual(result.metrics[0].scalar, .5)
        self.assertEqual(result.scalar, 0.)  # hard gate retains the failed assertion
        scenario['assertions'] = []
        result = evaluate(context, policy)
        self.assertEqual(result.metrics[0].status, 'unknown')
        self.assertIsNone(result.scalar)

    @unittest.skipUnless(importlib.util.find_spec('OCP'), 'Optional OCCT unavailable')
    def test_real_project_step_volume_dedup_and_shared_evidence(self):
        result = evaluate_project('examples/project_1', {'metrics': [
            {'metric': 'geometry_validity', 'scope': ['case_front', 'case_rear']},
            {'metric': 'material_volume', 'scope': ['case_front', 'case_rear'],
             'normalization': {'best': .00003, 'worst': .00015}},
            {'metric': 'material_volume', 'id': 'unanchored', 'scope': ['case_front', 'case_rear']}]})
        valid, material, unanchored = result.metrics
        self.assertEqual(valid.scalar, 1.)
        self.assertEqual(material.coverage.expected, 2)
        self.assertAlmostEqual(material.value, .00007931426003597637, places=10)
        self.assertAlmostEqual(material.scalar, (.00015 - material.value) / .00012)
        self.assertEqual(valid.evidence[0].run_id, material.evidence[0].run_id)
        self.assertEqual(unanchored.status, 'needs_input')
        self.assertEqual(unanchored.value, material.value)
        self.assertIsNone(result.scalar)
        self.assertIsInstance(json.loads(result.model_dump_json())['metrics'], list)

    @unittest.skipUnless(importlib.util.find_spec('fcl'), 'Optional FCL unavailable')
    def test_real_fcl_metrics_against_analytical_boxes(self):
        from engine.tools.runner import execute
        from engine.tests.test_tools import entry, collision_data
        from engine.evaluator import collision, clearance as clearance_module, trajectory
        from engine.evaluator.contracts import CollisionSpec, ClearanceSpec, TrajectorySpec
        context = self.context

        class AnalyticalSession:
            def __init__(self, data): self.input = data
            def tool(self, tool, operation, scope, options):
                self.input['minimum_m'] = options.get('minimum_m', 0.)
                self.raw = execute(tool, operation, self.input)
                ev = ExecutionResult(run_id='analytical', subject_snapshot_id=context.snapshot_id,
                    options_hash='0' * 64, execution=self.raw['execution'], outcome=self.raw['outcome'])
                result = ToolRunResult(tool_id=tool, operation=operation, evidence=ev.model_dump(mode='json'),
                    findings=tuple(self.raw['findings']), coverage_items=tuple(
                        {'omissions': self.input['omissions']} for _ in self.input['entries']))
                return SimpleNamespace(tool_input=self.input, status='ready'), result
            def data(self, result, field): return self.raw.get(field, [])

        data = collision_data([entry('a'), entry('b', 1.1)])
        session = AnalyticalSession(data)
        static = collision.evaluate(CollisionSpec(), session)
        self.assertEqual(static.scalar, 1.)
        spec = ClearanceSpec.model_validate_json('{"options":{"minimum_m":0.2}}')
        gap = clearance_module.evaluate(spec, session)
        self.assertAlmostEqual(gap.value, .1)
        self.assertAlmostEqual(gap.scalar, .5)
        data['omissions'] = ['Unproven approximation']
        self.assertIsNone(clearance_module.evaluate(spec, session).scalar)
        data['omissions'] = []
        data['entries'] = [entry('a'), entry('b')]
        data['frames'] = [{'time_s': t, 'poses': {'a/body': Pose().model_dump(mode='json'),
            'b/body': Pose(translation_m=(x, 0., 0.)).model_dump(mode='json')}} for t, x in ((0., -2.), (.5, 0.), (1., 2.))]
        trajectory_spec = TrajectorySpec.model_validate_json(json.dumps({'options': {
            'samples': [{'time_s': 0., 'positions': {}}, {'time_s': 1., 'positions': {}}]}}))
        moving = trajectory.evaluate(trajectory_spec, session)
        self.assertEqual(moving.scalar, 0.)
        self.assertEqual(moving.coverage.expected, 3)
        self.assertEqual(moving.details[0]['first_detected_violation_s'], .5)


if __name__ == '__main__':
    unittest.main()
