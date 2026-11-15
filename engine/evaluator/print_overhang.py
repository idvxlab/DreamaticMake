"""Orientation-dependent steep downward surface area: a geometric risk proxy."""
import math
from .common import make
from .contracts import Coverage
from .normalization import lower_is_better, lower_rule
from .printing import load_parts, native_evidence, print_vertices, solid, source_map, MAX_FACE_DETAILS


def evaluate(spec, session):
    import numpy as np
    loaded, expected, omissions, details = load_parts(spec, session, oriented=True)
    omissions = list(omissions)
    total, evaluated = 0., 0
    for entry, mesh in loaded:
        if not solid(mesh):
            omissions.append('Reliable outward normals require a valid closed mesh: ' + entry['ref'])
            details.append({'code': 'print.invalid_mesh', 'refs': [entry['ref']]})
            continue
        vertices, rotation = print_vertices(entry, mesh, spec)
        triangles = vertices[mesh.faces]
        normals = np.asarray(mesh.face_normals) @ rotation.T
        # Angle away from a vertical surface: wall=0°, horizontal underside=90°.
        limit = math.sin(math.radians(spec.max_overhang_from_vertical_deg))
        bed = triangles[:, :, 2].max(axis=1) <= spec.bed_tolerance_m
        mask = (normals[:, 2] < -limit - 1e-12) & ~bed
        indices = np.flatnonzero(mask)
        area = float(mesh.area_faces[mask].sum())
        total += area
        evaluated += 1
        faces = [{'face_index': int(i), 'center_m': triangles[i].mean(axis=0).tolist(),
                  'angle_from_vertical_deg': math.degrees(math.asin(float(np.clip(-normals[i, 2], 0., 1.)))),
                  'area_m2': float(mesh.area_faces[i])} for i in indices[:MAX_FACE_DETAILS]]
        details.append({'code': 'print.overhang_candidates', 'refs': [entry['ref']],
            'body': entry['body'], 'orientation_xyzw': list(spec.orientations[entry['body']]),
            'risk_area_m2': area, 'risk_face_count': len(indices), 'checked_face_count': len(mesh.faces),
            'bed_face_count': int(bed.sum()), 'faces': faces, 'face_details_truncated': len(indices) > MAX_FACE_DETAILS})
    anchors = spec.normalization
    if anchors is None:
        details.append({'code': 'normalization.required', 'message': 'Provide best/worst risk-area anchors in m2.'})
    status = 'unknown' if omissions or not evaluated else ('needs_input' if anchors is None else ('fail' if total >= anchors.worst else 'pass'))
    return make(spec, coverage=Coverage(expected=expected, evaluated=evaluated, omissions=tuple(omissions)),
        status=status, scalar=lower_is_better(total, anchors) if evaluated and anchors else None,
        value=total if evaluated else None, unit='m2', normalization=lower_rule(anchors, 'm2') if anchors else {},
        details=details, source_map=source_map(loaded),
        evidence_items=(native_evidence(spec, session, loaded, status, details),), limitations=(
            'Geometric risk area only: steep downward triangles above the declared bed tolerance, not support volume or a failure probability.',
            'Bridges, support from earlier layers, support removability and process calibration are not analyzed.',
            'Threshold is configured per process; no universal unsupported-angle guarantee. Triangle IDs refer to the loaded STL.',
            'Diagnostic face lists are bounded; risk totals still use every triangle in each selected mesh.'))
