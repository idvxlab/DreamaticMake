"""STEP evidence gives a bounded comparison, never a proxy for a real SKU."""
from copy import deepcopy
import json
from unittest import TestCase

from test_m6_head_limits import group
from zhizao import m1_head_options as options, m1_integration, m2_fit, m6_workshop


def case():
    groups=[group("plate",3.1,9,number=2,count=4),group("mount",count=2)]
    for g in groups:
        g.update(bom={"bound":True},name="塑料自攻螺钉")
    bill=[{}, {},dict(name="塑料自攻螺钉",quantity="6颗",query="自攻螺钉",specs=[])]
    design={"parts":[{"id":"plate"},{"id":"mount"}],"systems":{"fasteners":[]}}
    work=dict(project="enclosure",revision=6,source_items=bill,draft=deepcopy(design),layout={"slots":[]})
    report=dict(project=work["project"],revision=7,base=6,design=design,
                motion=dict(source_sha256="3"*64),appearance=dict(sha256="3"*64),
                systems=dict(project=work["project"],revision=7,fasteners=dict(groups=groups)),
                integration=dict(bill_hash=m1_integration._bill_hash(bill)))
    return work,report


class Choices(TestCase):
    def test_blocked_staging_evidence_splits_into_the_actual_hole_groups(self):
        w,r=case()
        options.observe(w,r)
        view=m1_integration.context(w)["head_options"]
        self.assertTrue(view["current"])
        self.assertEqual(view["origin"],"candidate")
        line,=view["lines"]
        self.assertTrue(line["needs_change"])
        self.assertEqual([g["head"] for g in line["groups"]],["plate","mount"])
        self.assertEqual(line["groups"][1]["offset_screen"]["min_mm"],3.2)
        self.assertEqual(line["offset_screen"]["min_mm"],3.6)
        self.assertEqual(line["offset_screen"]["max_mm"],3.7)
        self.assertEqual(line["holes"],6)
        self.assertIn("不满足",options.notes(r)[3])
        w["source_items"][2]["quantity"]="4颗"
        self.assertFalse(options.context(w)["head_options"]["current"])
        w["source_items"][2]["quantity"]="6颗"
        w["draft"]["parts"][1]["offset"]=[4,0,0]
        self.assertFalse(options.context(w)["head_options"]["current"])
        self.assertNotIn("code",json.dumps(view))

    def test_release_older_candidate_and_wrong_document_are_not_interchangeable(self):
        w,r=case()
        options.observe(w,r)
        self.assertEqual(options.context(dict(w,project="other")), {})
        self.assertEqual(options.context(dict(w,revision=7)), {})
        w.pop("head_options")
        w["revision"]=7
        self.assertEqual(options.context(w,r)["head_options"]["origin"],"published")
        self.assertFalse(options.context(w,dict(r,project="other")))
        self.assertFalse(options.context(w,dict(r,motion={})))
        self.assertFalse(options.context(w,dict(r,appearance={"sha256":"0"*64})))
        r["systems"]["revision"]=6
        self.assertFalse(options.context(w,r))

    def test_no_inference_from_legacy_or_an_unbound_purchase_row(self):
        w,r=case()
        before=deepcopy(r)
        for g in r["systems"]["fasteners"]["groups"]:
            for h in g["holes"]:
                h.pop("head_seat")
        self.assertIsNone(options.snapshot(r))
        before["systems"]["fasteners"]["groups"][0]["bom"]["bound"]=False
        self.assertIsNone(options.snapshot(before))
        self.assertEqual(options.notes(before),{})

    def test_finished_head_and_parallel_offset_alarm_are_independent(self):
        w,r=case()
        g=group("mount",diameter=3.6,count=2)
        g.update(line=3,bom={"bound":True},head_processing=dict(min_mm=3.5,max_mm=3.6,status="pass"))
        r["systems"]["fasteners"]["groups"]=[g]
        self.assertIn("0.05 mm",options.notes(r)[3])
        g["head_processing"]["min_mm"]=3.2
        self.assertTrue(options.snapshot(r)["lines"][0]["offset_risk"])
        self.assertFalse(options.snapshot(r)["lines"][0]["needs_change"])
        self.assertIn("若螺杆偏到孔边",options.notes(r)[3])
        g["head_processing"]["min_mm"]=2.9
        self.assertTrue(options.snapshot(r)["lines"][0]["needs_change"])

    def test_standard_size_query_uses_the_stock_while_review_retains_driver_and_head(self):
        from zhizao import m2_sourcing
        item=dict(name="塑料自攻螺钉毛坯",part="",quantity="2颗",specified="",detail="",
                  specs=[dict(value=v,basis="design") for v in ("螺纹外径2.6mm","头下长度8mm",
                         "毛坯头径4.4mm","毛坯头高1.6mm","PH0十字盘头","加工后头径3.5至3.6mm","加工后头高1.6mm")])
        work=dict(requests=["采购紧固件"],layout={"slots":[]})
        item=m2_sourcing.need(item,work)
        hardware=dict(line=1,name=item["name"],kind="self_tap",diameter_mm=2.6,length_mm=8,head_diameter_mm=3.6,head_height_mm=1.6)
        design=dict(layout=work["layout"],systems=dict(fasteners=[hardware]))
        q,ctx=m2_sourcing.search_plan(item,dict(items=[item],design=design,requests=[],checks=[],interfaces={}),work)
        self.assertEqual(q,"塑料自攻螺钉 外径2.6mm 长度8mm")
        labels=[r["label"] for r in ctx["requirements"] if r["hard"]]
        self.assertTrue({"PH0十字盘头","头部直径=4.4 mm","头部高度=1.6 mm"}<=set(labels))
        self.assertIsNone(m2_fit._screw_search(dict(item,specified="Specific"),ctx))
        conflicts=deepcopy(ctx)
        conflicts["requirements"].append(dict(key="length",hard=True,op="=",unit="mm",value=9))
        self.assertIsNone(m2_fit._screw_search(item,conflicts))
        criterion=m6_workshop.buy_criteria(dict(criteria=labels,requirements=item["specs"],processing_note="待验"))
        self.assertEqual(criterion.count("4.4"),1)
        self.assertNotIn("3.6",criterion)
        self.assertNotIn("加工后",criterion)
