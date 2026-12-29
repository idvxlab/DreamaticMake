"""Exercise raw stock declarations, revision readback and the exported buying list."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from zhizao import m6_stock_cuts as cuts, m6_systems, m6_trial, m6_workshop


class StockCuts(TestCase):
    def setUp(self):
        self.spec=dict(line=2,material="软木片",thickness_mm=2,parts=["strip","foot"])
        self.report=dict(project="fixture",revision=3,checks=[],
            design=dict(parts=[dict(id="strip",name="长条"),dict(id="foot",name="底垫")],
                        systems=dict(stock_cuts=[self.spec])),
            measurements=dict(parts=dict(strip=dict(size=[30,2,6],volume=360,solids=1),
                                         foot=dict(size=[2,12,10],volume=240,solids=1))))
        self.rows=[dict(line=n,part="",name=name,needed="1份",decision="试配")
                   for n,name in enumerate(("油墨","软木片"),1)]

    def make_book(self):
        with TemporaryDirectory() as folder:
            data=m6_systems.apply(Path(folder),self.report,dict(source_items=self.rows))
            guide=(Path(folder)/"build-guide.md").read_text(encoding="utf-8")
            self.assertIn("备料第 2 行 · 软木片",guide)
            self.assertIn("strip　30 × 6 mm",guide)
            self.assertEqual(data["checks"][0]["parts"],["foot","strip"])
            self.assertEqual(data["checks"][0]["status"],"pass")
        inventory=m6_workshop._inventory(self.report,self.rows)
        buy=deepcopy(self.rows)
        cuts.assign(data["stock_cuts"],inventory,buy)
        return dict(buy=buy,inventory=inventory)

    def test_readback_axes_net_length_and_csv(self):
        book=self.make_book()
        cuts.verify(self.report,book)
        self.assertEqual([r["cut_mm"] for r in book["inventory"]],[[30,6,2],[12,10,2]])
        self.assertEqual([r["stock_line"] for r in book["inventory"]],[2,2])
        self.assertEqual(book["buy"][1]["needed"],"1份")
        self.assertNotIn("cut_note",book["buy"][0])
        self.assertIn("净料宽 10 mm、长 42 mm",m6_trial._bill(book["buy"]).decode("utf-8-sig"))
        self.assertNotIn("cut_note",self.rows[1])

    def test_reject_inconsistent_sources(self):
        for change in [dict(line=1),dict(line=True),dict(material="木板"),dict(parts=[]),
                       dict(parts=["foot","foot"]),dict(parts=["other"]),dict(thickness_mm=3)]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.report["design"]["systems"]["stock_cuts"]=[{**self.spec,**change}]
                cuts.derive(self.report,self.rows)
        self.report["design"]["systems"]["stock_cuts"]=[self.spec]
        for key in ("asset","print","bought","bound","order","bundle"):
            with self.subTest(source=key),self.assertRaises(ValueError):
                r,rows=deepcopy(self.report),deepcopy(self.rows)
                if key=="asset":
                    r["design"]["parts"][0]["code"]="asset:x"
                if key=="print":
                    r["design"]["systems"]["prints"]=[dict(part="foot")]
                if key=="bought":
                    rows[0]["part"]="foot"
                if key=="bound":
                    rows[1]["part"]="other"
                if key=="order":
                    rows[1]["line"]=1
                if key=="bundle":
                    r["integration"]=dict(slots=[dict(part="strip",included_with="kit")])
                cuts.derive(r,rows)

    def test_nonrectangular_or_unmeasured_piece(self):
        for change in [dict(volume=351),dict(solids=2),dict(size=[30,6]),dict(size=[0,2,6])]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                r=deepcopy(self.report)
                r["measurements"]["parts"]["strip"].update(change)
                cuts.derive(r,self.rows)

    def test_packing_rechecks_readback_and_written_instructions(self):
        original=self.make_book()
        for section,index,change in [("inventory",0,dict(cut_mm=[29,6,2])),
                                     ("inventory",1,dict(stock_line=1)),("inventory",0,dict(modeled=False)),
                                     ("buy",1,dict(name="软木板")),("buy",1,dict(cut_note="过期"))]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                book=deepcopy(original)
                book[section][index].update(change)
                cuts.verify(self.report,book)
        self.report["measurements"]["parts"]["strip"].update(size=[31,2,6],volume=372)
        with self.assertRaises(ValueError):
            cuts.verify(self.report,original)

    def test_legacy_has_no_implicit_stock(self):
        legacy=dict(design=dict(systems=None))
        book=dict(buy=self.rows,inventory=[dict(part="a",source="unknown")])
        cuts.verify(legacy,book)
        book["buy"][1]["cut_note"]="未声明的裁片"
        with self.assertRaises(ValueError):
            cuts.verify(legacy,book)
