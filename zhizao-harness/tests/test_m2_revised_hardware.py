"""Offline replay of the real source loop, before the next geometry build."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from zhizao import m1, m2_fit, m2_interfaces, m2_requirements, m2_sourcing as sourcing


def row(*values,line=1,basis="design",**changes):
    item=dict(name="盘头自攻螺钉",part="",quantity="2颗",detail="安装板",specified="",urls=[],line=line,
              specs=[dict(basis=basis,value=v) for v in values])
    return {**item,**changes}


def hard(context,key):
    return {r["value"] for r in context["requirements"] if r["key"]==key and r["hard"] and r["op"]=="="}


class RevisedHardware(TestCase):
    def setUp(self):
        self.work=dict(revision=7,requests=["检索配套零件"],offline=True,layout={"slots":[]})
        self.old=[sourcing.need(row("直径2.6mm","头径4.4mm","长度8mm",line=n),self.work) for n in (1,2)]
        self.work["source_items"]=self.old
        self.design=dict(systems=dict(fasteners=[
            dict(kind="self_tap",line=n,name="盘头自攻螺钉",diameter_mm=2.6,length_mm=8,
                 head_diameter_mm=4.4,head_height_mm=1.6) for n in (1,2)]))

    def prepare(self,*items,mode="update"):
        bill=sourcing.prepare(list(items),self.work,[],False,mode=mode)
        self.work["source_items"]=bill
        return bill

    def observe(self,bill,*,terminal=False):
        # Inspect actual search and fit conditions without a store or network.
        search=sourcing.search_plan
        seen=[]
        def capture(*args,**kwargs):
            result=search(*args,**kwargs)
            seen.append(result)
            return result
        with patch.object(m1,"current",return_value=dict(design=self.design)), \
             patch.object(m2_interfaces,"resolve",return_value={}), \
             patch.object(sourcing,"search_plan",side_effect=capture):
            sourcing.run(SimpleNamespace(store=None),dict(work=self.work),bill,terminal=terminal)
        return seen

    def test_edit_only_the_submitted_dimensions_for_this_search(self):
        before=deepcopy(self.design)
        bill=self.prepare(row("头部直径3.6mm","头下长度6mm"))
        (q,ctx),=self.observe(bill)
        self.assertEqual(hard(ctx,"head_diameter"),{3.6})
        self.assertEqual(hard(ctx,"length"),{6.})
        self.assertEqual(hard(ctx,"diameter"),{2.6})
        self.assertEqual(hard(ctx,"head_height"),{1.6})
        self.assertTrue(any(r["hard"] and r["key"]=="self_tapping" for r in ctx["requirements"]))
        self.assertIn("6mm",q)
        self.assertNotIn("8mm",q)
        self.assertEqual(self.design,before)
        self.assertEqual(bill[1],self.old[1])
        self.assertNotIn("prior_specs",json.dumps(bill))
        self.assertNotIn("hardware_edit",str(ctx))
        # An unrelated retry, an ordinary fit review and the build still see
        # the unchanged geometry until it has actually been revised.
        (_,rerun),=self.observe(bill)
        self.assertEqual(hard(rerun,"head_diameter"),{3.6,4.4})
        values=dict(design=self.design,items=bill,checks=[],interfaces={},requests=[])
        for review in (m2_fit.context(bill[0],values),m2_requirements.build(bill[0],**values)):
            self.assertEqual(hard(review,"length"),{6.,8.})
        self.assertEqual(hard(m2_fit.context(bill[1],values),"head_diameter"),{4.4})

    def test_two_same_name_rows_and_nonordinal_lookup_are_independent(self):
        self.old[0]["line"]=9
        self.design["systems"]["fasteners"][1]["head_height_mm"]=2
        first,second=self.observe(self.prepare(row("头高1.4mm",line=2),row("杆径2.2mm",line=1,basis="user")))
        self.assertEqual(hard(first[1],"diameter"),{2.2})
        self.assertEqual(hard(first[1],"head_height"),{1.6})
        self.assertEqual(hard(second[1],"diameter"),{2.6})
        self.assertEqual(hard(second[1],"head_height"),{1.4})

    def test_user_conditions_are_not_replaced_by_a_model_design(self):
        self.old[0]["specs"]=[dict(basis="user",value="头径4.4mm")]
        self.work["requests"]=["盘头自攻螺钉长度8mm"]
        (_,ctx),=self.observe(self.prepare(row("头径3.6mm","长度6mm")))
        for key,old,new in (("head_diameter",4.4,3.6),("length",8.,6.)):
            self.assertEqual(hard(ctx,key),{old,new})
            self.assertTrue(any(r["key"]==key and r["value"]==old and r["basis"]=="user"
                                for r in ctx["requirements"]))

    def test_no_general_exemption_for_assumptions_limits_notes_or_unchanged_specs(self):
        for item in (row("头径3.6mm",basis="assumption"),row("头径不超过3.6mm"),
                     row(detail="建议按头径3.6mm试配"),row("头径3.6mm","头径4mm")):
            with self.subTest(item=item):
                self.work["source_items"]=self.old
                (_,ctx),=self.observe(self.prepare(item))
                self.assertIn(4.4,hard(ctx,"head_diameter"))
        self.old[0]["specs"]=[dict(basis="design",value="头径3.6mm")]
        self.work["source_items"]=self.old
        (_,ctx),=self.observe(self.prepare(row("头径3.6mm",quantity="5颗")))
        self.assertEqual(hard(ctx,"head_diameter"),{3.6,4.4})

    def test_range_replaces_only_the_previous_nominal_for_one_search(self):
        bill=self.prepare(row("头径3.5～3.6mm、头高≤1.5mm"))
        (q,ctx),=self.observe(bill)
        self.assertEqual(q,"盘头自攻螺钉 外径2.6mm 长度8mm")
        self.assertEqual({(r["key"],r["op"],r["value"]) for r in ctx["requirements"]
                          if r["key"].startswith("head_") and r["hard"]},
                         {("head_diameter",">=",3.5),("head_diameter","<=",3.6),("head_height","<=",1.5)})
        (_,rerun),=self.observe(bill)
        self.assertEqual(hard(rerun,"head_diameter"),{4.4})
        self.assertEqual(hard(rerun,"head_height"),{1.6})
        # Reordering or reformatting the same interval is not a new size.
        (_,same),=self.observe(self.prepare(row("头高不超过1.5mm","头径3.5至3.6mm")))
        self.assertEqual(hard(same,"head_diameter"),{4.4})
        self.assertEqual(hard(same,"head_height"),{1.6})

    def test_user_dimensions_survive_the_edit_and_serialized_bill(self):
        self.old[0]["specs"]=[dict(basis="user",value="头径4.4mm")]
        bill=self.prepare(row("头径3.5至3.6mm","头高不超过1.5mm"))
        self.observe(bill)
        restored=json.loads(json.dumps(bill))
        ctx=m2_requirements.build(restored[0],items=restored,design=self.design)
        self.assertTrue(any(r["key"]=="head_diameter" and r["value"]==4.4 and r["basis"]=="user"
                            for r in ctx["requirements"]))
        self.assertIn("头部直径≥3.5 mm",[r["label"] for r in ctx["requirements"]])
        self.assertEqual(restored[1],self.old[1])

    def test_no_mixed_head_interval_or_free_text_can_hide_the_geometry(self):
        for values in (("头径3.5至3.6mm","头径3.55mm"),("头径3.5至3.6mm","头径3.7至4.0mm")):
            self.work["source_items"]=self.old
            (_,ctx),=self.observe(self.prepare(row(*values)))
            self.assertIn(4.4,hard(ctx,"head_diameter"))
        with self.assertRaises(ValueError):
            self.prepare(row("头径3.5～3.6mm、cookie:123"))

    def test_terminal_replace_and_saved_rows_do_not_qualify(self):
        for mode,terminal,save in (("update",True,False),("replace",False,False),("update",False,True)):
            with self.subTest(mode=mode,terminal=terminal,save=save):
                self.work["source_items"]=self.old
                bill=self.prepare(row("头径3.6mm"),mode=mode)
                if save:
                    self.work["source_items"]=bill=json.loads(json.dumps(bill))
                _,ctx=self.observe(bill,terminal=terminal)[0]
                self.assertEqual(hard(ctx,"head_diameter"),{3.6,4.4})
