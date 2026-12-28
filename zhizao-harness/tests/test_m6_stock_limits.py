"""Direct-purchase head ranges on synthetic STEP assemblies only."""
from copy import deepcopy
import json
from unittest import TestCase

import cadquery as cq

import test_m6_head_seat as examples
from test_m6_fasteners import fixture
from zhizao import m1_seat_guard as guard, m6_fasteners, m6_stock_limits as limits


def item(*specs,basis="design"):
    return dict(name="平底小头配套螺栓",quantity="1套",
                specs=[dict(value=s,basis=basis) for s in ("直径2mm","头下长度8mm",*specs)])


class StockLimits(TestCase):
    def setUp(self):
        sample=examples.HeadSeat()
        sample.setUp()
        self.addCleanup(sample.doCleanups)
        self.stage=sample.stage
        self.prototype=sample.cut_plate(cq.Solid.makeBox(8,6,6,(2.3,-3,-1)))
        self.work=dict(project="test",revision=1)
        self.stock=item("头径3.5至3.6mm","头高不超过1.6mm","十字平底小头")

    def evaluate(self,stock,*,diameter=3.6,height=1.6,source=None,**changes):
        report=deepcopy(source or self.prototype)
        report.update(project="test",revision=2,base=1)
        row=report["design"]["systems"]["fasteners"][0]
        row.update(name=stock["name"],head_diameter_mm=diameter,head_height_mm=height,**changes)
        self.work["source_items"]=[stock]
        result=m6_fasteners.evaluate(self.stage,report,self.work,report["checks"])
        json.dumps(result,allow_nan=False)
        report["systems"]={"fasteners":result}
        self.tasks=guard.review(self.work,report)
        self.guide="\n".join(m6_fasteners.guide(result))
        self.report=report
        return result["groups"][0]

    def baseline(self):
        original=item("头径5mm","头高1mm")
        original["name"]="原配螺栓"
        self.assertEqual(self.evaluate(original,diameter=5,height=1)["status"],"pending")
        self.assertTrue(self.tasks)

    def test_direct_reselection_preserves_nominal_stock_and_checks_both_ends(self):
        self.baseline()
        g=self.evaluate(self.stock)
        self.assertEqual(g["status"],"pass",self.guide)
        self.assertFalse(self.tasks)
        self.assertFalse(guard.pending(self.work,self.report,items=[self.stock]))
        s=g["stock_limits"]
        self.assertEqual((s["modeled_diameter_mm"],s["modeled_height_mm"]),(3.6,1.6))
        self.assertEqual(s["holes"][0]["radial_cover_mm"],.65)
        self.assertEqual((s["holes"][0]["lower"],s["holes"][0]["upper"]),("pass","pass"))
        self.assertNotIn("head_processing",g)
        self.assertIn("直接采购成品",self.guide)
        self.assertIn("仍须核实具体款式",self.guide)
        self.assertNotIn("已核实现货",self.guide)
        changed=item("头径3.4至3.6mm","头高不超过1.6mm")
        self.assertTrue(guard.pending(self.work,self.report,items=[changed]))

    def test_maximum_height_and_diameter_and_minimum_cover_are_binding(self):
        for stock,change,message in ((self.stock,dict(diameter=3.55),"头径上限"),
                                     (self.stock,dict(diameter=3.599999),"头径上限"),
                                     (self.stock,dict(height=1.5),"头高上限"),
                                     (item("头径2.2至3.6mm"),{},"不能覆盖"),
                                     (item("头径2.1至3.6mm"),{},"不能覆盖")):
            with self.subTest(message=message):
                g=self.evaluate(stock,**change)
                self.assertEqual(g["status"],"fail")
                self.assertIn(message," ".join(g["errors"]))
                self.assertTrue(self.tasks)

    def test_unsupported_evidence_does_not_clear_the_original_defect(self):
        self.baseline()
        for stock,change in ((self.stock,dict(washer_mm=.1)),
                             (item("头径3.5至3.6mm","头高不超过1.6mm",basis="assumption"),{}),
                             (item("头径3.5至3.6mm","头径3.3至3.6mm","头高≤1.6mm"),{}),
                             (item("头径不超过3.6mm","头高≤1.6mm"),{})):
            with self.subTest(stock=stock,change=change):
                g=self.evaluate(stock,**change)
                self.assertNotEqual(g["status"],"pass")
                self.assertTrue(self.tasks)
        unknown=self.evaluate(self.stock,diameter=3.6,washer_mm=.1)
        self.assertEqual(unknown["stock_limits"]["holes"][0]["lower"],"pending")

    def test_conflicting_nominal_and_actual_overhang_are_not_hidden(self):
        self.baseline()
        for stock in (item("头径3.5至3.6mm","头高≤1.6mm","头径4.4mm"),
                      item("头径3.5至3.6mm","头高≤1.6mm","头高1.8mm"),
                      item("头径3.5至3.6mm","头高≤1.6mm","螺栓头直径4.4mm")):
            g=self.evaluate(stock)
            self.assertEqual(g["status"],"fail")
            self.assertNotEqual(g["stock_limits"]["status"],"pass")
            self.assertTrue(self.tasks)
        g=self.evaluate(item("头径4.3至4.8mm","头高≤1.6mm"),diameter=4.8)
        self.assertEqual(g["holes"][0]["head_seat"]["reason"],"overhang")
        self.assertNotEqual(g["stock_limits"]["status"],"pass")
        self.assertTrue(self.tasks)

    def test_height_only_needs_an_identified_seat(self):
        self.baseline()
        stock=item("头径3.6mm","头高≤1.6mm")
        g=self.evaluate(stock,washer_mm=.1)
        self.assertEqual(g["stock_limits"]["status"],"pending")
        self.assertTrue(self.tasks)
        self.assertEqual(self.evaluate(stock)["stock_limits"]["status"],"pass")
        self.assertFalse(self.tasks)

    def test_same_plane_screw_heads_cannot_overlap_each_other(self):
        g=self.evaluate(self.stock)
        second=deepcopy(g["holes"][0])
        second["head_seat"]["center_mm"][0]+=3.4
        second["center"][0]+=3.4
        g["holes"].append(second)
        g["count"]=2
        receipt=limits.check(g,self.stock)
        self.assertEqual(receipt["status"],"fail")
        self.assertIn("3.4 mm"," ".join(receipt["errors"]))

    def test_counterbore_height_is_not_flat_plate_clearance(self):
        r=fixture(self.stage,tapped=True)
        stock=item("头径4.5至5mm","头高≤1.6mm")
        stock["specs"][0]["value"]="直径2.6mm"
        g=self.evaluate(stock,diameter=5,source=r)
        self.assertEqual(g["stock_limits"]["status"],"pending")
        self.assertEqual(g["stock_limits"]["holes"][0]["recess_clearance_mm"],-.6)

    def test_only_direct_structured_requirements_are_accepted(self):
        for text in ("头径3.5至3.6mm","螺钉头部直径 3.50mm ～ 3.60 mm","头部外径3.55±0.05毫米"):
            d=limits.head_diameter(item(text,basis="user"))
            self.assertEqual((d["min_mm"],d["max_mm"],d["basis"]),(3.5,3.6,"user"))
        for text in ("头高不超过1.6mm","头部高度≤1.6毫米","头高<=1.6mm"):
            h=limits.head_height(item(text))
            self.assertEqual((h["min_mm"],h["max_mm"],h["max_inclusive"]),(None,1.6,True))
        for text in ("头径3.6mm","加工后头径3.5至3.6mm","毛坯头径3.5至3.6mm","头径3.6至3.5mm",
                     "外径3.5至3.6mm","头径3.5至3.6cm","头径3.6mm上下","头径3.5至3.6mm仅参考"):
            self.assertIsNone(limits.head_diameter(item(text)))
        self.assertIsNone(limits.head_diameter(dict(item(),detail="头径3.5至3.6mm",name="头径3.5至3.6mm")))

    def test_postprocess_remains_separate(self):
        stock=item("加工后头径3.5至3.6mm","头径4.3至4.5mm","头高不超过1.6mm")
        self.assertIsNone(limits.head_diameter(stock))
        g=self.evaluate(stock)
        self.assertIn("head_processing",g)
        self.assertNotIn("stock_limits",g)
        self.assertEqual(self.evaluate(stock,diameter=3.5)["status"],"fail")
