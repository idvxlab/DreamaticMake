"""Lightweight electrical audits: real pins/config plus injected limit violations."""
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from element.io.save import canonical_json
from engine.tools.source import project_context
from engine.evaluator import evaluate, EvaluationRequest
from engine.evaluator.common import Session
from engine.evaluator import supply_voltage, charge_current, gpio_mapping
from engine.evaluator.electrical_common import parameter


class ElectricalEvaluatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = project_context('examples/project_1')
        cls.policy = json.loads(Path('engine/evaluator/examples/project_1_electrical.json').read_text(encoding='utf-8'))

    def spec(self, metric):
        return copy.deepcopy(next(m for m in self.policy['metrics'] if m['metric'] == metric))

    def session(self, *, pins=None, definitions=None, raw=None, software=None):
        p = self.context.source
        source = SimpleNamespace(definition=lambda owner: (definitions or {}).get(owner, p.definition(owner)),
            occurrences=lambda d,c: pins if pins is not None else p.occurrences(d,c),
            effective_nets=p.effective_nets, resolve_key=p.resolve_key,
            logic=software or p.logic, snapshot_id=p.snapshot_id)
        return Session(SimpleNamespace(source=source, snapshot_id=p.snapshot_id,
            asset_resolver=(lambda owner, ref: raw) if raw is not None else self.context.asset_resolver))

    def typed(self, spec):
        return EvaluationRequest.model_validate_json(json.dumps({'metrics':[spec]})).metrics[0]

    def test_real_project_coverage_and_unknown_charging(self):
        report = evaluate(self.context, self.policy)
        rules, voltage, gpio, charge = report.metrics
        self.assertEqual(voltage.scalar, 1.)
        self.assertEqual(voltage.coverage.evaluated, 5)
        self.assertEqual(gpio.scalar, 1.)
        self.assertEqual(gpio.coverage.evaluated, 16)
        self.assertEqual(charge.status, 'unknown')
        self.assertIsNone(charge.scalar)
        self.assertIsNone(report.scalar)
        self.assertAlmostEqual(parameter(self.context.source,'battery','maximum_charge_current','current')[1],.4)

    def test_voltage_requires_entire_range_not_overlap(self):
        pins = dict(self.context.source.occurrences('electrical','pins'))
        pin = pins['display/pins/vcc']
        power = {**pin.power, 'voltage_limits': {'min':{'value':3.4,'unit':'V'}, 'max':{'value':5.,'unit':'V'}}}
        pins['display/pins/vcc'] = pin.model_copy(update={'power':power})
        result = supply_voltage.evaluate(self.typed(self.spec('supply_voltage')), self.session(pins=pins))
        self.assertEqual(result.scalar, 0.)
        bad = next(d for d in result.details if d['outcome']=='fail')
        self.assertIn('display/pins/vcc', bad['refs'])
        self.assertAlmostEqual(bad['voltage_margin_V'], -.1)

    def test_missing_ground_or_voltage_prevents_score(self):
        spec = self.spec('supply_voltage')
        del spec['ground_pins']['rtc']
        result = evaluate(self.context, {'metrics':[spec]}).metrics[0]
        self.assertIsNone(result.scalar)
        self.assertTrue(result.coverage.omissions)
        pins = dict(self.context.source.occurrences('electrical','pins'))
        pins['display/pins/vcc'] = pins['display/pins/vcc'].model_copy(update={'power':None})
        result = supply_voltage.evaluate(self.typed(self.spec('supply_voltage')), self.session(pins=pins))
        self.assertIsNone(result.scalar)

    def test_charge_worst_case_and_unit_conversion(self):
        p = self.context.source
        original = p.definition('controller')
        def controller(current, status='known', maximum=None):
            value = {'status':status,'value':{'value':current,'unit':'mA'}}
            if maximum is not None:
                value['range']={'min':{'value':current,'unit':'mA'},'max':{'value':maximum,'unit':'mA'}}
            return original.model_copy(update={'parameters':{**original.parameters,'charge_current':value}})
        spec = self.typed(self.spec('charge_current'))
        for current, maximum, expected in ((100.,None,1.),(400.,None,1.),(500.,None,0.),(300.,450.,0.)):
            result = charge_current.evaluate(spec,self.session(definitions={'controller':controller(current, maximum=maximum)}))
            self.assertEqual(result.scalar,expected)
        result = charge_current.evaluate(spec,self.session(definitions={'controller':controller(100.,status='assumed')}))
        self.assertIsNone(result.scalar)
        bad = self.spec('charge_current')
        bad['checks'][0]['battery_pin']='battery/pins/ground'
        result = charge_current.evaluate(self.typed(bad),self.session(definitions={'controller':controller(100.)}))
        self.assertIsNone(result.scalar)

    def test_gpio_and_address_wrong_literals_are_locatable_failures(self):
        spec = self.spec('gpio_mapping')
        raw = Path('examples/project_1/software/Feather_RP2040_1/config.py').read_bytes().replace(b"'snooze': 6",b"'snooze': 7").replace(b"'address': 0x68",b"'address': 0x69")
        spec['inventory']['config.py']=hashlib.sha256(raw).hexdigest()
        software = copy.deepcopy(dict(self.context.source.logic.software_projects))
        software['controller']['source_manifest_hash']=hashlib.sha256(canonical_json(spec['inventory']).encode()).hexdigest()
        result = gpio_mapping.evaluate(self.typed(spec),self.session(raw=raw,software=SimpleNamespace(software_projects=software)))
        self.assertEqual(result.scalar,0.)
        bad = next(d for d in result.details if d['outcome']=='fail')
        self.assertEqual(bad['config_path'],['BUTTONS','snooze'])
        self.assertEqual(bad['configured_gp'],7)
        self.assertEqual(bad['declared_gp'],6)
        self.assertEqual(result.value,2.)
        address = next(d for d in result.details if d.get('config_path')==['RTC','address'])
        self.assertEqual(address['outcome'],'fail')
        self.assertEqual(address['basis'],'element_parameter')
        self.assertEqual(address['expected'],104)

    def test_manifest_tampering_and_configuration_paths_rejected(self):
        for change in (
            lambda s:s['inventory'].update({'config.py':'0'*64}),
            lambda s:s.update(config_file='../config.py'),
            lambda s:s.update(config_file='.env'),
        ):
            spec = self.spec('gpio_mapping'); change(spec)
            result = evaluate(self.context,{'metrics':[spec]}).metrics[0]
            self.assertIsNone(result.scalar)
            self.assertEqual(result.status,'needs_input')

    def test_ast_never_executes_and_rejects_mutating_code(self):
        from engine.evaluator.gpio_mapping import literals
        for text in (
            "BUTTONS = run_code()", "BUTTONS={'x':1}\nBUTTONS['x']=2",
            "BUTTONS={'x':1}\nBUTTONS.update({'x':2})", "BUTTONS={'x':1}\nx=BUTTONS.clear()",
            "BUTTONS={'x':1}\nBUTTONS={'x':2}", "from secret import BUTTONS",
            "BUTTONS={'x':1}\nx=BUTTONS\nx['x']=2", "BUTTONS={'x':1}\nx=(BUTTONS:={'x':2})",
            'BUTTONS = {',
        ):
            with self.subTest(text=text),self.assertRaises(ValueError): literals(text,{'BUTTONS'})
        self.assertEqual(literals("BUTTONS={'x':1}\ndef unused():\n raise RuntimeError()",{'BUTTONS'}),{'BUTTONS':{'x':1}})

    def test_peer_wrong_net_and_policy_bus_mismatch(self):
        spec = self.spec('gpio_mapping')
        spec['bindings'][0]['peer_pin']='button_stop/pins/pin1'
        spec['values'][0]['expected']=1
        result = evaluate(self.context,{'metrics':[spec]}).metrics[0]
        self.assertEqual(result.scalar,0.)
        self.assertEqual(result.value,2.)


if __name__=='__main__': unittest.main()
