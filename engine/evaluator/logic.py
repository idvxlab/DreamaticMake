"""Assertion success fraction for one registered Sismic scenario."""
from .common import evidence, make, tool_failure
from .contracts import Coverage


def evaluate(spec, session):
    job, result = session.tool('sismic_statechart', 'simulate', spec.scope, scenario_ref=spec.scenario_ref)
    failure = tool_failure(spec, job, result)
    if failure is not None:
        return failure
    assertions = job.tool_input['scenario']['assertions']
    failed = len(result.findings)
    total = len(assertions)
    return make(spec, coverage=Coverage(expected=total, evaluated=total),
        status='fail' if failed else 'pass', scalar=(total - failed) / total if total else None,
        value=float(total - failed), unit='passed_assertions',
        normalization={'kind': 'assertion_fraction', 'formula': 'passed/required', 'required': total},
        details=({'scenario_ref': spec.scenario_ref, 'assertions': assertions}, *result.findings,
                 *session.data(result, 'trace'), *session.data(result, 'outputs')),
        evidence_items=(evidence(result),), source_map=result.source_map, limitations=(
            'Only the explicitly registered model assertions are measured; this is not general functional accuracy.',
            'Restricted single-unit Sismic model execution, not MCU firmware or a hardware bridge.'))
