"""Declared joint-position limits, using the native coupling resolver."""
import uuid
from element.io.records import record_hash
from engine.design.professional import joint_positions
from engine.execution import ExecutionResult
from .common import make, unavailable
from .contracts import Coverage
from .normalization import BINARY


def evaluate(spec, session):
    source = session.context.source
    joints = source.effective_joints()
    selected = {source.joint_key(s) for s in spec.scope} if spec.scope else {k for k, j in joints.items() if j.type != 'fixed'}
    if any(k not in joints or joints[k].type == 'fixed' for k in selected):
        return unavailable(spec, 'Scope must select moving joint references')
    # Keep explicit candidate values for diagnostics if the native resolver rejects an out-of-limit pose.
    q = {f'{i}/joints/{j}': v for i in source.unit_occurrences()
         for j, v in source.definition(i).mechanical.initial_positions.items()}
    q.update({source.joint_key(k): v for k, v in source.motion.initial_positions.items()})
    q.update({source.joint_key(k): v for k, v in spec.options.positions.items()})
    resolver_error = None
    try:
        q = joint_positions(source, spec.options.positions)
    except ValueError as error:
        resolver_error = str(error)
        if not resolver_error.startswith('Joint position exceeds limit: '):
            return unavailable(spec, resolver_error)
        violated = resolver_error.removeprefix('Joint position exceeds limit: ')
        if violated not in selected or violated not in q:
            return unavailable(spec, resolver_error)
    details, missing, failures = [], [], []
    for ref in sorted(selected):
        joint = joints[ref]
        value = q.get(ref)
        if value is None:
            missing.append('Missing joint position: ' + ref)
            continue
        limit = joint.limit
        lo = limit.lower if limit else None
        hi = limit.upper if limit else None
        if joint.type != 'continuous' and (lo is None or hi is None):
            missing.append('Incomplete joint limits: ' + ref)
        bad = (lo is not None and value < lo) or (hi is not None and value > hi)
        item = {'refs': [ref], 'position': value, 'lower': lo, 'upper': hi,
                'unit': 'm' if joint.type == 'prismatic' else 'rad',
                'margin': min([v for v in (value - lo if lo is not None else None,
                    hi - value if hi is not None else None) if v is not None], default=None),
                'code': 'joint.limit_violation' if bad else 'joint.within_limits'}
        details.append(item)
        if bad:
            failures.append(item)
    # Native resolution stopped early: unresolved couplings must not receive a complete score.
    if resolver_error and source.motion.couplings:
        missing.append('Native coupling resolution stopped at an invalid joint position')
    outcome = 'fail' if failures else ('unknown' if missing or not selected else 'pass')
    execution = ExecutionResult(run_id=str(uuid.uuid4()), subject_snapshot_id=source.snapshot_id,
        options_hash=record_hash({'scope': spec.scope, 'options': spec.options.model_dump(mode='json')}, 'evaluation-motion-v1'),
        input_asset_hashes=source.asset_hashes, backend_versions={'joint_limits': 'native/1'},
        execution='completed', outcome=outcome, coverage=('Native joint positions, project limits and coupling resolver',),
        diagnostics=tuple(failures))
    return make(spec, coverage=Coverage(expected=len(selected), evaluated=len(details), omissions=tuple(missing)),
        status=outcome, scalar=0. if failures else 1., value=float(len(failures)), unit='violating_joints',
        normalization=BINARY, details=details, evidence_items=(execution,),
        limitations=('Only declared position bounds are checked; no velocity, acceleration, forces or reachability search.',))
