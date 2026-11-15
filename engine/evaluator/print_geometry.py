"""Closed, consistently wound, positive-volume STL precheck."""
from .common import make
from .contracts import Coverage
from .normalization import BINARY
from .printing import load_parts, native_evidence, solid, source_map


def evaluate(spec, session):
    import numpy as np
    loaded, expected, omissions, details = load_parts(spec, session)
    bad = 0
    for entry, mesh in loaded:
        valid = solid(mesh)
        bad += not valid
        counts = np.bincount(mesh.edges_unique_inverse)
        details.append({'code': 'print.valid_mesh' if valid else 'print.invalid_mesh', 'refs': [entry['ref']],
            'triangles': len(mesh.faces), 'watertight': bool(mesh.is_watertight),
            'winding_consistent': bool(mesh.is_winding_consistent), 'volume_m3': float(mesh.volume),
            'boundary_edges': int((counts == 1).sum()), 'nonmanifold_edges': int((counts > 2).sum())})
    status = 'fail' if bad else ('unknown' if omissions or not loaded else 'pass')
    return make(spec, coverage=Coverage(expected=expected, evaluated=len(loaded), omissions=omissions),
        status=status, scalar=0. if bad else 1., value=float(bad), unit='invalid_mesh_parts',
        normalization=BINARY, details=details, source_map=source_map(loaded),
        evidence_items=(native_evidence(spec, session, loaded, status, details),), limitations=(
            'Topological precheck only; self-intersections, nested shells and physical printability are not proven.',
            'Declared visual STL is explicitly selected as print input; no automatic repair or collision-proxy substitution.'))
