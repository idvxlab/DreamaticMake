"""Local failure messages must identify the faulty operation without repairing by omission."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from zhizao import m1_geometry as geometry, m6_wire_lengths as lengths


class OperationDiagnostics(TestCase):
    def test_worker_reports_failed_feature_and_keeps_candidate_empty(self):
        code=("r = 15\n"
              "result = cq.Workplane('XY').box(4,4,4).edges().fillet(radius=r*2).clean()")
        design={"parts":[dict(id="cap",name="盖板",code=code,color="#a08e6a",offset=[0,0,0])]}
        with TemporaryDirectory() as home:
            target=Path(home)/"candidate"
            with self.assertRaises(ValueError) as failure:
                geometry.build(target,design)
            self.assertFalse((target/"cap.step").exists())
            self.assertFalse((target/"assembly.step").exists())
        reason=str(failure.exception)
        column=code.splitlines()[1].index("fillet")+1
        for token in ("cap（盖板）","第 2 行 result",f"第 {column} 列 fillet","圆角半径 30 mm",
                      "已选 12 条边","分组选边"):
            self.assertIn(token,reason)
        self.assertNotIn("clean",reason)

    def test_inner_call_only_and_multibyte_column(self):
        class Workplane:
            def __init__(self,plane): pass
            def size(self): return 1
            def extrude(self,until): raise RuntimeError("kernel failed\nno result")
            def clean(self): raise AssertionError("failed call must stop evaluation")
        code=("原件 = cq.Workplane('XY')\n"
              "result = (\n"
              "  原件.extrude(-4).clean())")
        with self.assertRaises(ValueError) as failure:
            geometry._evaluate(code,SimpleNamespace(Workplane=Workplane))
        reason=str(failure.exception)
        self.assertIn("第 3 行第 6 列 extrude",reason)
        self.assertIn("拉伸距离 -4 mm",reason)
        self.assertIn("kernel failed no result",reason)
        self.assertNotIn("clean",reason)
        self.assertNotIn("cq.Workplane",reason)

    def test_invalid_methods_still_stop_before_execution(self):
        code="result = cq.Workplane('XY').exportStep('private.step')"
        with self.assertRaisesRegex(ValueError,"不允许调用 exportStep"):
            geometry._evaluate(code,SimpleNamespace())


def route(a,b):
    return {"from":a,"to":b}


class NetworkDiagnostics(TestCase):
    def evaluate(self,routes):
        report={"measurements":{"parts":{}},"design":{"parts":[]}}
        circuit={"wires":[route("supply.pos","driver.pos"),route("supply.pos","core.pos")],
                 "components":{}}
        signals=[["gate.NO","core.GPIO23"],["core.GPIO11","driver.command"]]
        return lengths.evaluate(report,circuit,signals,routes,[])

    def test_signal_typo_identifies_only_corresponding_endpoints(self):
        bad=route("gate.NO","core.GP23")
        with self.assertRaises(ValueError) as failure:
            self.evaluate([route("supply.pos","core.pos"),bad])
        reason=str(failure.exception)
        for text in ("第 2 项","gate.NO → core.GP23","core.GPIO23"):
            self.assertIn(text,reason)
        self.assertNotIn("core.GPIO11",reason)
        self.assertEqual(bad["to"],"core.GP23")
        rows=self.evaluate([route("gate.NO","core.GPIO23")])
        self.assertEqual(rows[2]["to"],"core.GPIO23")
        self.assertEqual(rows[2]["status"],"missing_geometry")

    def test_reversed_duplicate_and_ambiguous_routes_do_not_autocorrect(self):
        valid=route("core.GPIO11","driver.command")
        for routes,fragments in [
            ([route("core.GPIO23","gate.NO")],["方向相反","gate.NO → core.GPIO23"]),
            ([valid,valid],["第 2 项","重复引用"]),
            ([route("supply.pos","unknown.pos")],["core.pos","driver.pos"]),
            ([route("core.GP11","driver.command")],["core.GPIO11"])]:
            with self.subTest(routes=routes), self.assertRaises(ValueError) as failure:
                self.evaluate(routes)
            for text in fragments:
                self.assertIn(text,str(failure.exception))

    def test_invalid_values_are_not_echoed_or_used_as_dictionary_keys(self):
        for invalid in ([],None,"private\nvalue","private"*800):
            with self.subTest(value=type(invalid)), self.assertRaises(ValueError) as failure:
                self.evaluate([route("core.GPIO11",invalid)])
            self.assertIn("第 1 项",str(failure.exception))
            self.assertNotIn("private",str(failure.exception))
