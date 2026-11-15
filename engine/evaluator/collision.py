"""Static interference: a hard binary constraint, never diluted by pair count."""
from .common import evidence, make, omissions, tool_failure
from .contracts import Coverage
from .normalization import BINARY


def evaluate(spec, session):
    job, result = session.tool('fcl_collision', 'collision', spec.scope, spec.options.model_dump(mode='json'))
    failure = tool_failure(spec, job, result)
    if failure is not None:
        return failure
    measurements = session.data(result, 'measurements')
    expected = len(job.tool_input['pairs'])
    failed = bool(result.findings)
    return make(spec, coverage=Coverage(expected=expected, evaluated=len(measurements), omissions=omissions(result)),
        status='fail' if failed else 'pass', scalar=0. if failed else 1.,
        value=float(len({tuple(sorted(f['refs'])) for f in result.findings})), unit='violating_pairs',
        normalization=BINARY, details=(*result.findings, *measurements), evidence_items=(evidence(result),), source_map=result.source_map,
        limitations=('Checks declared collision geometry; outer envelopes can produce conservative interference.',
                     'No verified penetration depth. Intended contact must be excluded with an explicit pair selection.'))
