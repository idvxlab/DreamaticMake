"""A sampled trajectory constraint, not continuous collision detection."""
from .common import evidence, make, omissions, tool_failure
from .contracts import Coverage
from .normalization import BINARY


def evaluate(spec, session):
    job, result = session.tool('fcl_collision', 'trajectory_collision', spec.scope, spec.options.model_dump(mode='json'))
    failure = tool_failure(spec, job, result)
    if failure is not None:
        return failure
    measurements = session.data(result, 'measurements')
    times = [f['time_s'] for f in job.tool_input['frames']]
    expected = len(job.tool_input['pairs']) * len(times)
    failed = bool(result.findings)
    return make(spec, coverage=Coverage(expected=expected, evaluated=len(measurements), omissions=omissions(result)),
        status='fail' if failed else 'pass', scalar=0. if failed else 1.,
        value=float(len({m['time_s'] for m in result.findings})), unit='violating_sample_times', normalization=BINARY,
        details=({'sample_times_s': times, 'first_detected_violation_s': min((f['time_s'] for f in result.findings), default=None)},
                 *result.findings, *measurements), evidence_items=(evidence(result),), source_map=result.source_map,
        limitations=('Score covers only the selected trajectory samples; intervals between samples are unproven.',
                     'No force, friction, contact response or automatic key-travel/electrical coupling.'))
