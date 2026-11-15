"""Sum selected STEP solid volumes in m³; not cavity or union volume."""
from .common import evidence, make
from .contracts import Coverage
from .geometry import inspect, solid_report
from .normalization import lower_is_better, lower_rule


def evaluate(spec, session):
    result, reports, failure = inspect(spec, session)
    if failure is not None:
        return failure
    bad = [r['ref'] for r in reports if not solid_report(r)]
    coverage = Coverage(expected=len(reports), evaluated=len(reports),
        omissions=tuple('Invalid solid volume: ' + ref for ref in bad))
    value = None if bad else sum(r['volume_m3'] for r in reports)
    anchors = spec.normalization
    details = [{**r, 'refs': [r['ref']]} for r in reports]
    if anchors is None:
        details.append({'code': 'normalization.required', 'message': 'Provide best/worst volume anchors in m3; no design-independent default is assumed.'})
    status = 'unknown' if bad else ('needs_input' if anchors is None else ('fail' if value >= anchors.worst else 'pass'))
    return make(spec, coverage=coverage, status=status,
        scalar=lower_is_better(value, anchors) if value is not None and anchors else None,
        value=value, unit='m3', normalization=lower_rule(anchors, 'm3') if anchors else {}, details=details,
        evidence_items=(evidence(result),), source_map=result.source_map, limitations=(
            'Sum of selected solid volumes assumes non-overlapping representations; not a Boolean union or cavity volume.',
            'Collision STEP is preferred over visual STEP per link; identical same-link representations are counted once.',
            'Occurrences remain distinct: reused physical parts are counted per occurrence.',
            'Geometric volume is not sliced print material, support material or infill consumption.'))
