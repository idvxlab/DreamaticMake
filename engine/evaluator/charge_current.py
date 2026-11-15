"""Worst declared charging current versus the pack charging-current limit."""
from .electrical_common import pin_key, networks, parameter, finish


def evaluate(spec, session):
    p = session.context.source
    pins = p.occurrences('electrical', 'pins')
    nets, membership = networks(p)
    details, omissions = [], []
    for check in spec.checks:
        item = {'refs': [check.charger_pin, check.battery_pin],
                'charger_parameter': check.charger_parameter, 'battery_parameter': check.battery_parameter}
        try:
            charger, battery = pin_key(p, check.charger_pin), pin_key(p, check.battery_pin)
            if charger not in pins or battery not in pins or charger == battery:
                raise ValueError('Distinct declared charger and battery pins required')
            net_id = membership.get(charger)
            if net_id is None or net_id != membership.get(battery) or nets[net_id].kind != 'power':
                raise ValueError('Charger and battery must share a declared power net')
            _, current = parameter(p, charger.rsplit('/pins/', 1)[0], check.charger_parameter, 'current')
            allowed, _ = parameter(p, battery.rsplit('/pins/', 1)[0], check.battery_parameter, 'current')
            if current < 0 or allowed <= 0:
                raise ValueError('Nonnegative charge current and positive pack limit required')
            ok = current <= allowed
            details.append({**item, 'code': 'charge.within_limit' if ok else 'charge.exceeds_limit',
                'outcome': 'pass' if ok else 'fail', 'maximum_charge_A': current,
                'allowed_charge_A': allowed, 'margin_A': allowed - current})
        except (ValueError, KeyError) as error:
            omissions.append(str(error))
            details.append({**item, 'code': 'charge.unknown', 'outcome': 'unknown', 'message': str(error)})
    return finish(spec, session, len(spec.checks), details, omissions, limitations=(
        'Uses known current parameters only; assumed/unknown values do not establish compatibility.',
        'Checks the declared charge path and limit; does not validate charger circuitry, battery chemistry, protection or temperature.'))
