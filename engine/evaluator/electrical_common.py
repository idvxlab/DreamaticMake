"""Native references, dimensional parameters and binary lightweight check evidence."""
import uuid
from element.base.quantity import Range, Parameter
from element.io.records import record_hash
from engine.design.professional import key
from engine.execution import ExecutionResult
from .common import make
from .contracts import Coverage
from .normalization import BINARY


def pin_key(source, ref):
    return source.resolve_key(ref, 'electrical', 'pins')


def networks(source):
    nets = source.effective_nets()
    return nets, {key(r): id for id, net in nets.items() for r in net.nodes}


def parameter(source, owner, name, dimension):
    import json
    value = source.definition(owner).parameters.get(name)
    if isinstance(value, dict):
        value = Parameter.model_validate_json(json.dumps(value))
    if value is None or value.status != 'known' or value.value is None:
        raise ValueError(f'Known parameter required: {owner}/parameters/{name}')
    nominal = value.value.require(dimension)
    if value.range:
        return value.range.min.require(dimension), value.range.max.require(dimension)
    return nominal, nominal


def voltage(pin):
    import json
    limits = (pin.power or {}).get('voltage_limits')
    if not limits:
        raise ValueError('Missing declared pin voltage range')
    parsed = Range.model_validate_json(json.dumps(limits))
    return parsed.min.require('voltage'), parsed.max.require('voltage')


def finish(spec, session, expected, details, omissions, *, assets=None, limitations=()):
    bad = sum(d.get('outcome') == 'fail' for d in details)
    checked = sum(d.get('outcome') in ('pass', 'fail') for d in details)
    status = 'fail' if bad else ('unknown' if omissions or not checked else 'pass')
    ev = ExecutionResult(run_id=str(uuid.uuid4()), subject_snapshot_id=session.context.snapshot_id,
        input_asset_hashes=assets or {}, options_hash=record_hash(spec, 'electrical-precheck-v1'),
        backend_versions={'electrical_precheck': 'native/1'}, execution='completed', outcome=status,
        coverage=(spec.metric + ': declared model/configuration checks only',), diagnostics=tuple(details))
    return make(spec, coverage=Coverage(expected=expected, evaluated=checked, omissions=tuple(omissions)),
        status=status, scalar=0. if bad else 1., value=float(bad), unit='violations', normalization=BINARY,
        details=details, evidence_items=(ev,), limitations=limitations)
