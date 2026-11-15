"""Conservative world AABB of declared collision geometry at a specified pose."""
import itertools
import json
import math
import uuid
import importlib.metadata
from element.base.frame import Pose, rotate
from element.io.records import record_hash
from element.interfaces.geometry import TriangleMesh
from element.io.mesh import resolve_stl
from engine.tools.assets import read_verified
from engine.tools.source import collision_entries, poses
from engine.execution import ExecutionResult
from .common import evidence, make, tool_failure, unavailable
from .contracts import Coverage
from .normalization import lower_is_better, lower_rule


def local_bounds(entry, session, reports):
    g = entry['geometry']
    kind = g['type']
    if kind == 'box':
        half = [v / 2 for v in g['size_m']]
    elif kind == 'sphere':
        half = [g['radius_m']] * 3
    elif kind in ('cylinder', 'capsule'):
        z = g['length_m'] / 2 if kind == 'cylinder' else g['segment_length_m'] / 2 + g['radius_m']
        half = [g['radius_m'], g['radius_m'], z]
    elif kind == 'brep':
        r = reports[entry['ref']]
        if not r['valid']:
            raise ValueError('Invalid STEP shape')
        return r['bounds_m'][:3], r['bounds_m'][3:]
    elif kind == 'mesh':
        shape = TriangleMesh.model_validate_json(json.dumps({'kind': 'triangle_mesh',
            'asset_ref': g['asset_ref'], 'unit': g['unit'], 'collision_mode': entry['interpretation']}))
        mesh = resolve_stl(shape, lambda ref: read_verified(session.context.asset_resolver, entry['owner'], ref))
        return mesh.bounds[0].tolist(), mesh.bounds[1].tolist()
    else:
        raise NotImplementedError('Unsupported bounds geometry: ' + kind)
    return [-v for v in half], half


def evaluate(spec, session):
    entries, missing = collision_entries(session.context.source)
    def selected(ref):
        return not spec.scope or any(ref == s or ref.startswith(s + '/') for s in spec.scope)
    known = [e['ref'] for e in entries] + missing
    if any(not any(r == s or r.startswith(s + '/') for r in known) for s in spec.scope):
        return unavailable(spec, 'Unknown occupied-space scope')
    entries = [e for e in entries if selected(e['ref'])]
    missing = [r for r in missing if selected(r)]
    if not entries:
        return unavailable(spec, 'No collision geometry in selected scope')
    world_poses = poses(session.context.source, spec.options.positions)
    problems = ['Missing collision geometry: ' + r for r in missing]
    evidence_items, reports = [], {}
    breps = tuple(e['ref'] for e in entries if e['geometry']['type'] == 'brep')
    if breps:
        job, result = session.tool('occt_geometry', 'inspect_step', breps)
        failure = tool_failure(spec, job, result)
        if failure is not None:
            return failure
        evidence_items.append(evidence(result))
        reports = {r['ref']: r for r in session.data(result, 'reports')}
    bounds, details = [], []
    for e in entries:
        if e['approximation'] != 'outer':
            problems.append('Unproven outer envelope: ' + e['ref'])
        try:
            lo, hi = local_bounds(e, session, reports)
            if not all(math.isfinite(v) for v in (*lo, *hi)) or any(a > b for a, b in zip(lo, hi)):
                raise ValueError('Invalid local bounds')
            placement = world_poses[e['body']].compose(Pose.model_validate_json(json.dumps(e['origin'])))
            points = [tuple(a + b for a, b in zip(rotate(placement.rotation_xyzw, corner), placement.translation_m))
                      for corner in itertools.product(*zip(lo, hi))]
            margin = e['margin_m']
            low = [min(p[i] for p in points) - margin for i in range(3)]
            high = [max(p[i] for p in points) + margin for i in range(3)]
            bounds.append((low, high))
            details.append({'refs': [e['ref']], 'bounds_m': [*low, *high],
                            'document': e.get('document'), 'pointer': e.get('pointer')})
        except (ValueError, KeyError, ImportError, OSError, NotImplementedError) as error:
            problems.append(f"Bounds unavailable for {e['ref']}: {error}")
            details.append({'refs': [e['ref']], 'code': 'bounds.unavailable', 'message': str(error)})
    value = None
    if bounds:
        lo = [min(b[0][i] for b in bounds) for i in range(3)]
        hi = [max(b[1][i] for b in bounds) for i in range(3)]
        size = [b - a for a, b in zip(lo, hi)]
        value = math.prod(size)
        details.append({'code': 'space.world_aabb', 'bounds_m': [*lo, *hi], 'size_m': size,
                        'volume_m3': value, 'positions': dict(spec.options.positions)})
    anchors = spec.normalization
    status = 'unknown' if problems else ('needs_input' if anchors is None else ('fail' if value >= anchors.worst else 'pass'))
    if anchors is None:
        details.append({'code': 'normalization.required', 'message': 'Provide best/worst AABB volume anchors in m3.'})
    native_versions = {'occupied_space': 'native/1'}
    if any(e['geometry']['type'] == 'mesh' for e in entries) and bounds:
        try:
            native_versions['trimesh'] = importlib.metadata.version('trimesh')
        except importlib.metadata.PackageNotFoundError:
            pass
    evidence_items.append(ExecutionResult(run_id=str(uuid.uuid4()),
        subject_snapshot_id=session.context.snapshot_id, input_asset_hashes=session.context.source.asset_hashes,
        options_hash=record_hash({'scope': spec.scope, 'positions': spec.options.positions}, 'evaluation-space-v1'),
        backend_versions=native_versions, execution='completed' if bounds else 'failed',
        outcome=status if status in ('pass', 'fail') else 'unknown',
        coverage=('World-axis AABB of selected declared collision geometry; verified bytes for loaded mesh assets',),
        diagnostics=tuple({'code': 'space.incomplete', 'message': p} for p in problems)))
    return make(spec, coverage=Coverage(expected=len(entries) + len(missing), evaluated=len(bounds), omissions=tuple(problems)),
        status=status, scalar=lower_is_better(value, anchors) if value is not None and anchors else None,
        value=value, unit='m3', normalization=lower_rule(anchors, 'm3') if anchors else {}, details=details,
        evidence_items=evidence_items, limitations=(
            'World-axis-aligned bounding volume of declared collision geometry, including collision margins; orientation-dependent.',
            'Rotated local bounding boxes conservatively overestimate curved and non-box shapes.',
            'Missing geometry makes the observed bounds partial; unproven envelopes prevent a scalar.',
            'Not cavity volume, solid union volume, projected footprint or continuous swept volume.'))
