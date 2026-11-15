"""Independent per-part printer-envelope fit in an explicit print orientation."""
from .common import make
from .contracts import Coverage
from .normalization import BINARY
from .printing import load_parts, native_evidence, print_vertices, source_map


def evaluate(spec, session):
    loaded, expected, omissions, details = load_parts(spec, session, oriented=True)
    available = (spec.build_volume_m[0] - 2 * spec.xy_margin_m,
                 spec.build_volume_m[1] - 2 * spec.xy_margin_m, spec.build_volume_m[2] - spec.top_margin_m)
    failed, utilization = 0, []
    for entry, mesh in loaded:
        vertices, _ = print_vertices(entry, mesh, spec)
        size = vertices.max(axis=0).tolist()
        margins = [b - a for a, b in zip(size, available)]
        overflow = any(m < -1e-9 for m in margins)
        failed += overflow
        utilization.extend(s / b for s, b in zip(size, available))
        details.append({'code': 'print.exceeds_build_volume' if overflow else 'print.fits_build_volume',
            'refs': [entry['ref']], 'body': entry['body'], 'size_m': size, 'available_m': list(available),
            'margins_m': margins, 'orientation_xyzw': list(spec.orientations[entry['body']])})
    status = 'fail' if failed else ('unknown' if omissions or not loaded else 'pass')
    return make(spec, coverage=Coverage(expected=expected, evaluated=len(loaded), omissions=omissions),
        status=status, scalar=0. if failed else 1., value=max(utilization, default=None), unit='maximum_axis_utilization',
        normalization=BINARY, details=details, source_map=source_map(loaded),
        evidence_items=(native_evidence(spec, session, loaded, status, details),), limitations=(
            'Only individual-part rectangular-envelope fit is checked; no automatic orientation search or batch packing.',
            'Part is rebased to bed; brim, raft, supports, toolhead exclusions and printer kinematics are not included.',
            'Envelope fit does not prove mesh validity, adhesion or physical print success.'))
