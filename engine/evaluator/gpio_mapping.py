"""Static literal configuration audit. Never imports or executes firmware."""
import ast
import hashlib
import json
import re
from pathlib import PurePosixPath
from element.base.reference import AssetRef
from element.io.save import canonical_json
from engine.tools.assets import read_verified
from .electrical_common import pin_key, networks, parameter, finish


def literals(text, roots):
    try:
        tree = ast.parse(text)
    except (SyntaxError, RecursionError) as error:
        raise ValueError('Invalid or excessively nested configuration source') from error
    if sum(1 for _ in ast.walk(tree)) > 10000:
        raise ValueError('Configuration AST budget exceeded')
    values = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            if any(not isinstance(target, ast.Name) for target in node.targets):
                raise ValueError('Configuration item/attribute mutation is unsupported')
            if any(isinstance(n, (ast.Call, ast.NamedExpr)) for n in ast.walk(node.value)):
                raise ValueError('Module-level configuration calls are unsupported')
            names = {n.id for target in node.targets for n in ast.walk(target) if isinstance(n, ast.Name)}
            if names & roots:
                if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name) or len(names) != 1:
                    raise ValueError('Configuration root requires a single literal assignment')
                name = node.targets[0].id
                if name in values:
                    raise ValueError('Repeated configuration root assignment: ' + name)
                values[name] = ast.literal_eval(node.value)
        elif isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.ClassDef)):
            # Definitions/imports are not executed, and cannot stand in for a literal root.
            bound = {node.name} if isinstance(node, (ast.FunctionDef, ast.ClassDef)) else {
                alias.asname or alias.name.split('.')[0] for alias in node.names}
            if bound & roots:
                raise ValueError('Configuration root is shadowed by an import/definition')
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        else:
            raise ValueError('Unsupported module-level configuration code; use literal constants')
    return values


def config(spec, session):
    software = session.context.source.logic.software_projects.get(spec.software_project)
    if software is None:
        raise ValueError('Unknown software project')
    digest = hashlib.sha256(canonical_json(dict(spec.inventory)).encode('utf-8')).hexdigest()
    if digest != software['source_manifest_hash']:
        raise ValueError('Configuration inventory differs from the pinned software manifest')
    path = PurePosixPath(spec.config_file)
    if path.is_absolute() or '..' in path.parts or '\\' in spec.config_file or ':' in spec.config_file or path.as_posix() != spec.config_file:
        raise ValueError('Configuration requires a normalized relative package path')
    if any(p.lower().startswith('.env') for p in path.parts) or path.suffix != '.py':
        raise ValueError('Configuration must be a non-secret Python source file')
    sha = spec.inventory.get(spec.config_file)
    if sha is None:
        raise ValueError('Configuration file is absent from the verified software inventory')
    relative = software['relative_path'] + '/' + spec.config_file
    ref = AssetRef(relative_path=relative, sha256=sha, media_type='text/x-python')
    raw = read_verified(session.context.asset_resolver, 'project', ref)
    if len(raw) > 256000:
        raise ValueError('Configuration source byte budget exceeded')
    roots = {c.path[0] for c in (*spec.bindings, *spec.values)}
    return literals(raw.decode('utf-8'), roots), software['owner_instance'], relative, sha


def lookup(values, path):
    value = values
    for part in path:
        if not isinstance(value, dict) or part not in value:
            raise ValueError('Missing configuration literal: ' + '.'.join(path))
        value = value[part]
    if type(value) is not int:
        raise ValueError('Configuration value must be an integer, not a boolean or expression')
    return value


def evaluate(spec, session):
    p = session.context.source
    values, owner, relative, sha = config(spec, session)
    pins = p.occurrences('electrical', 'pins')
    nets, membership = networks(p)
    details, omissions = [], []
    for check in spec.bindings:
        item = {'refs': [check.pin, check.peer_pin], 'config_path': list(check.path), 'document': relative}
        try:
            pin, peer = pin_key(p, check.pin), pin_key(p, check.peer_pin)
            if pin not in pins or peer not in pins or pin.rsplit('/pins/', 1)[0] != owner:
                raise ValueError('Mapping must reference this software controller and a declared peer pin')
            number = re.fullmatch(r'GP(\d+)', pins[pin].number or '')
            if number is None:
                raise ValueError('Declared pin has no RP2040 GP number')
            actual = lookup(values, check.path)
            connected = membership.get(pin) is not None and membership.get(pin) == membership.get(peer)
            ok = actual == int(number[1]) and connected and nets[membership[pin]].kind == 'signal'
            details.append({**item, 'code': 'gpio.matches' if ok else 'gpio.mismatch',
                'outcome': 'pass' if ok else 'fail', 'configured_gp': actual,
                'declared_gp': int(number[1]), 'connected': connected})
        except (ValueError, KeyError) as error:
            omissions.append(str(error))
            details.append({**item, 'code': 'gpio.unknown', 'outcome': 'unknown', 'message': str(error)})
    for check in spec.values:
        item = {'config_path': list(check.path), 'document': relative,
                'basis': 'policy_expected_value' if check.expected is not None else 'element_parameter'}
        try:
            expected = check.expected
            if expected is None:
                lo, hi = parameter(p, check.instance, check.parameter, 'dimensionless')
                if lo != hi or not lo.is_integer():
                    raise ValueError('Expected an exact integer parameter')
                expected = int(lo)
                item['refs'] = [check.instance + '/parameters/' + check.parameter]
            actual = lookup(values, check.path)
            ok = actual == expected
            details.append({**item, 'code': 'config.matches' if ok else 'config.mismatch',
                'outcome': 'pass' if ok else 'fail', 'configured': actual, 'expected': expected})
        except (ValueError, KeyError) as error:
            omissions.append(str(error))
            details.append({**item, 'code': 'config.unknown', 'outcome': 'unknown', 'message': str(error)})
    return finish(spec, session, len(spec.bindings) + len(spec.values), details, omissions,
        assets={relative: sha, 'software_manifest': p.logic.software_projects[spec.software_project]['source_manifest_hash']},
        limitations=('Audits only selected initial literal configuration and declared net connectivity; firmware is never executed.',
                    'Bus IDs without element metadata are explicit policy expectations, not MCU pin-mux validation.',
                    'No GPIO modes, pull-ups, actual bus transactions, timings or hardware behavior are inferred.'))
