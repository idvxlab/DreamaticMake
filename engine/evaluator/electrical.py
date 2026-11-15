"""Existing v3 electrical rule execution, not analogue or firmware simulation."""
from engine.execution import run_check
from .common import make
from .contracts import Coverage
from .normalization import BINARY


def evaluate(spec, session):
    source = session.context.source
    result = run_check(source, 'electrical_rules')
    pins = source.occurrences('electrical', 'pins')
    warnings = tuple(d.get('code', 'Unverified electrical rule') for d in result.diagnostics if d.get('severity') != 'error')
    errors = [d for d in result.diagnostics if d.get('severity') == 'error']
    if result.execution != 'completed':
        warnings += ('Electrical rule execution did not complete',)
    return make(spec, coverage=Coverage(expected=len(pins), evaluated=len(pins) if result.execution == 'completed' else 0, omissions=warnings),
        status='fail' if errors else 'pass', scalar=0. if errors else 1., value=float(len(errors)), unit='rule_errors',
        normalization=BINARY, details=result.diagnostics, evidence_items=(result,), limitations=(
            'Coverage is the existing pin/net, push-pull, power/ground and unconnected-declaration rule profile.',
            'A pass does not verify voltage compatibility, current, bus transactions, GPIO execution or physical wiring.'))
