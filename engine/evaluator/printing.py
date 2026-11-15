"""Bounded FDM prechecks of explicit visual STL assets; no slicer or silent repair."""
import importlib.metadata
import json
import uuid
from element.base.frame import Pose, rotate
from element.base.reference import AssetRef
from element.io.mesh import load_stl, MeshDependencyError
from element.io.records import record_hash
from engine.execution import ExecutionResult
from engine.tools.assets import read_verified

MAX_PARTS = 64
MAX_FACES = 300_000
MAX_FACE_DETAILS = 256


def parts(source, scope):
    """Select one declared visual STL per link. No collision-proxy or print.step guesses."""
    candidates, bodies = [], []
    for owner, node in source.unit_occurrences().items():
        for link_id, link in source.definition(owner).mechanical.links.items():
            body = f'{owner}/links/{link_id}'
            bodies.append(body)
            for id, graphic in link.visuals.items():
                if graphic.geometry.type != 'mesh':
                    continue
                candidates.append({'ref': f'{body}/visuals/{id}', 'body': body, 'owner': owner,
                    'document': node.location.path,
                    'pointer': node.pointer + f'/mechanical/links/{link_id}/visuals/{id}',
                    **graphic.model_dump(mode='json')})
    def matches(ref, s):
        return ref == s or ref.startswith(s + '/')
    known = bodies + [e['ref'] for e in candidates]
    if any(not any(matches(r, s) for r in known) for s in scope):
        raise ValueError('Unknown printable part scope')
    selected_bodies = [b for b in bodies if any(matches(b, s) or matches(s, b) for s in scope)]
    selected, missing = [], []
    for body in selected_bodies:
        group = [e for e in candidates if e['body'] == body and any(matches(e['ref'], s) for s in scope)]
        # Identical visual aliases of one asset are one representation, not multiple physical parts.
        unique = {json.dumps([e['geometry'], e['origin']], sort_keys=True): e for e in group}
        if len(unique) != 1:
            missing.append(('No declared visual STL: ' if not unique else 'Ambiguous visual STL selection: ') + body)
        else:
            selected.append(next(iter(unique.values())))
    if len(selected_bodies) > MAX_PARTS:
        raise ValueError('FDM precheck part budget exceeded (64)')
    return selected, selected_bodies, missing


def load_parts(spec, session, *, oriented=False):
    selected, bodies, omissions = parts(session.context.source, spec.scope)
    if oriented:
        unused = set(spec.orientations) - set(bodies)
        if unused:
            raise ValueError('Orientation keys must select scoped link references: ' + ', '.join(sorted(unused)))
    loaded, failed = [], []
    faces = 0
    for entry in selected:
        if session.context.cancelled():
            omissions.append('FDM precheck cancelled before loading: ' + entry['ref'])
            continue
        if faces >= MAX_FACES:
            omissions.append('Expanded FDM mesh triangle budget reached: ' + entry['ref'])
            continue
        if oriented and entry['body'] not in spec.orientations:
            omissions.append('Missing explicit print orientation: ' + entry['body'])
            continue
        geometry = entry['geometry']
        ref = AssetRef.model_validate_json(json.dumps(geometry['asset_ref']))
        key = ('fdm-mesh', entry['owner'], ref.sha256, geometry['unit'])
        try:
            if ref.media_type not in ('model/stl', 'application/sla', 'application/vnd.ms-pki.stl'):
                raise ValueError('Printing prechecks require STL media type')
            if key not in session.cache:
                data = read_verified(session.context.asset_resolver, entry['owner'], ref)
                session.cache[key] = load_stl(data, geometry['unit'])
            mesh = session.cache[key]
            faces += len(mesh.faces)
            if faces > MAX_FACES:
                raise ValueError('Expanded FDM mesh triangle budget exceeded (300000)')
            loaded.append((entry, mesh))
        except MeshDependencyError as error:
            raise NotImplementedError(str(error)) from error
        except (ValueError, OSError) as error:
            omissions.append(f"STL unavailable for {entry['ref']}: {error}")
            failed.append({'code': 'print.asset_unavailable', 'refs': [entry['ref']], 'message': str(error)})
    return loaded, len(bodies), tuple(omissions), failed


def solid(mesh):
    import math
    return bool(mesh.is_watertight and mesh.is_winding_consistent and math.isfinite(mesh.volume) and mesh.volume > 0)


def print_vertices(entry, mesh, spec):
    """Explicit asset-to-link and link-to-print rotation, then independently place on bed."""
    import numpy as np
    origin = Pose.model_validate_json(json.dumps(entry['origin']))
    placement = Pose(rotation_xyzw=spec.orientations[entry['body']]).compose(origin)
    basis = ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))
    rotation = np.asarray([rotate(placement.rotation_xyzw, axis) for axis in basis]).T
    vertices = np.asarray(mesh.vertices) @ rotation.T + np.asarray(placement.translation_m)
    # Each part is assessed independently, not as an inferred plate packing or assembly pose.
    vertices = vertices - vertices.min(axis=0)
    return vertices, rotation


def native_evidence(spec, session, loaded, status, details):
    return ExecutionResult(run_id=str(uuid.uuid4()), subject_snapshot_id=session.context.snapshot_id,
        options_hash=record_hash(spec, 'fdm-precheck-v1'),
        input_asset_hashes={e['owner'] + ':' + e['geometry']['asset_ref']['sha256']: e['geometry']['asset_ref']['sha256'] for e, _ in loaded},
        backend_versions={'fdm_precheck': 'native/1', 'trimesh': importlib.metadata.version('trimesh'),
                          'numpy': importlib.metadata.version('numpy')},
        execution='completed', outcome=status if status in ('pass', 'fail') else 'unknown',
        coverage=('Selected hash-verified STL geometry only; no slicing, manufacture or physical qualification',),
        diagnostics=tuple(d for d in details if d.get('code', '').endswith(('invalid_mesh', 'exceeds_build_volume', 'asset_unavailable'))))


def source_map(loaded):
    return {e['ref']: {k: e[k] for k in ('body', 'owner', 'document', 'pointer')} for e, _ in loaded}
