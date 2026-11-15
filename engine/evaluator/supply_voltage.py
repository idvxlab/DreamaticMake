"""Declared full-range supply compatibility with an explicitly checked common ground."""
from engine.design.professional import key
from .electrical_common import pin_key, networks, voltage, finish


def evaluate(spec, session):
    p = session.context.source
    pins = p.occurrences('electrical', 'pins')
    nets, membership = networks(p)
    grounds = {owner: pin_key(p, ref) for owner, ref in spec.ground_pins.items()}
    details, omissions, expected = [], [], 0
    def ground(ref):
        owner = ref.rsplit('/pins/', 1)[0]
        declared = pins[ref].reference_pin
        g = pin_key(p, owner + '/pins/' + declared) if declared else grounds.get(owner)
        if declared and owner in grounds and grounds[owner] != g:
            raise ValueError('Ground override conflicts with declared reference pin')
        if g not in pins or g.rsplit('/pins/', 1)[0] != owner:
            raise ValueError('Explicit same-unit reference ground required: ' + ref)
        net_id = membership.get(g)
        if net_id is None or nets[net_id].kind != 'ground':
            raise ValueError('Reference pin is not on a declared ground net: ' + str(g))
        return net_id
    for id, net in nets.items():
        if net.kind != 'power':
            continue
        members = [key(r) for r in net.nodes]
        sources = [r for r in members if pins[r].electrical_type == 'power_out' or (pins[r].power or {}).get('role') == 'source']
        consumers = [r for r in members if r not in sources]
        if not consumers:
            expected += 1
            omissions.append('No receiving pins on power net: ' + id)
        for sink in consumers:
            expected += 1
            item = {'net': id, 'refs': [*sources, sink]}
            try:
                if len(sources) != 1:
                    raise ValueError('Exactly one declared source required; power switching is not inferred')
                src = sources[0]
                a, b = voltage(pins[src]), voltage(pins[sink])
                ga, gb = ground(src), ground(sink)
                same_ground = ga == gb and (net.reference_net is None or net.reference_net == ga)
                margin = min(a[0] - b[0], b[1] - a[1])
                ok = margin >= 0 and same_ground
                details.append({**item, 'code': 'supply.compatible' if ok else 'supply.incompatible',
                    'outcome': 'pass' if ok else 'fail', 'source_range_V': a, 'allowed_range_V': b,
                    'voltage_margin_V': margin, 'source_ground_net': ga, 'sink_ground_net': gb})
            except (ValueError, KeyError) as error:
                omissions.append(f'{id}/{sink}: {error}')
                details.append({**item, 'code': 'supply.unknown', 'outcome': 'unknown', 'message': str(error)})
    return finish(spec, session, expected, details, omissions, limitations=(
        'Compares full declared voltage ranges, not predicted operating voltages or digital VIH/VIL.',
        'No load current, dropout, charging direction, supply switching or transient simulation.',
        'Explicit ground mappings are policy assumptions checked against actual ground-net membership.'))
