"""STEP validity, with one geometric representation per link (no visual double count)."""
import json
import math
from engine.tools.occt.adapter import entries
from .common import evidence, make, tool_failure, unavailable
from .contracts import Coverage
from .normalization import BINARY


def selected_steps(source, scope):
    candidates = list(entries(source))
    def matches(e, s):
        return s in (e['ref'], e['body'], e['owner']) or e['owner'].startswith(s + '/')
    if any(not any(matches(e, s) for e in candidates) for s in scope):
        raise ValueError('Scope does not select declared STEP geometry')
    selected = [e for e in candidates if not scope or any(matches(e, s) for s in scope)]
    bodies = {e['body'] for e in selected}
    result = []
    for body in sorted(bodies):
        group = [e for e in selected if e['body'] == body]
        collision = [e for e in group if '/collisions/' in e['ref']]
        seen = set()
        for e in collision or group:
            signature = json.dumps([e['geometry'], e['origin']], sort_keys=True)
            if signature not in seen:
                result.append(e)
                seen.add(signature)
    return result


def inspect(spec, session):
    selected = selected_steps(session.context.source, spec.scope)
    if not selected:
        return None, [], unavailable(spec, 'No declared STEP geometry in scope')
    job, result = session.tool('occt_geometry', 'inspect_step', tuple(e['ref'] for e in selected))
    failure = tool_failure(spec, job, result)
    if failure is not None:
        return result, [], failure
    reports = session.data(result, 'reports')
    if {r['ref'] for r in reports} != {e['ref'] for e in selected}:
        return result, [], unavailable(spec, 'STEP reports do not cover selected occurrences', status='error', evidence_items=(evidence(result),))
    return result, reports, None


def solid_report(report):
    volume = report['volume_m3']
    return report['valid'] and report['solids'] > 0 and math.isfinite(volume) and volume > 0


def evaluate(spec, session):
    result, reports, failure = inspect(spec, session)
    if failure is not None:
        return failure
    bad = [r for r in reports if not solid_report(r)]
    details = [{**r, 'refs': [r['ref']], 'code': 'geometry.invalid_solid' if r in bad else 'geometry.valid_solid'} for r in reports]
    return make(spec, coverage=Coverage(expected=len(reports), evaluated=len(reports)), status='fail' if bad else 'pass',
        scalar=0. if bad else 1., value=float(len(bad)), unit='invalid_occurrences', normalization=BINARY,
        details=details, evidence_items=(evidence(result),), source_map=result.source_map,
        limitations=('Checks selected whole STEP representations for valid positive-volume solids, not manufacturing acceptance.',))
