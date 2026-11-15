"""Fixed anchors: scores never depend on the candidate population."""
import math


def clamp(value):
    if not math.isfinite(value):
        raise ValueError('Normalization requires a finite value')
    return max(0., min(1., value))


def lower_is_better(value, anchors):
    if not math.isfinite(value):
        raise ValueError('Normalization requires a finite value')
    if value <= anchors.best:
        return 1.
    if value >= anchors.worst:
        return 0.
    return clamp((anchors.worst - value) / (anchors.worst - anchors.best))


def clearance(value, required):
    if not math.isfinite(required) or required <= 0:
        raise ValueError('Required clearance must be finite and positive')
    if not math.isfinite(value):
        raise ValueError('Normalization requires a finite value')
    if value <= 0:
        return 0.
    if value >= required:
        return 1.
    return clamp(value / required)


def lower_rule(anchors, unit):
    return {'kind': 'lower_is_better', 'formula': 'clip((worst-value)/(worst-best),0,1)',
            'best': anchors.best, 'worst': anchors.worst, 'unit': unit}


BINARY = {'kind': 'binary', 'formula': '1 if all required checks pass else 0'}
