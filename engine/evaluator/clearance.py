"""Worst selected clearance / required clearance; no reward beyond compliance."""
from .common import evidence, make, omissions, tool_failure
from .contracts import Coverage
from .normalization import clearance


def evaluate(spec, session):
    job, result = session.tool('fcl_collision', 'clearance', spec.scope, spec.options.model_dump(mode='json'))
    failure = tool_failure(spec, job, result)
    if failure is not None:
        return failure
    measurements = session.data(result, 'measurements')
    value = min((m['distance_m'] for m in measurements), default=None)
    required = spec.options.minimum_m
    return make(spec, coverage=Coverage(expected=len(job.tool_input['pairs']), evaluated=len(measurements), omissions=omissions(result)),
        status='fail' if result.findings else 'pass', scalar=clearance(value, required) if value is not None else None,
        value=value, unit='m', normalization={'kind': 'minimum_ratio', 'formula': 'clip(min_distance/required,0,1)', 'required': required, 'unit': 'm'},
        details=(*result.findings, *measurements), evidence_items=(evidence(result),), source_map=result.source_map,
        limitations=('Worst selected pair controls the score; distance includes declared collision margins.',))
