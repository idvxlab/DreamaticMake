"""Exercise standalone mechanics outside the integrated electronics path."""
from copy import deepcopy
from unittest import TestCase
import cadquery as cq

import test_m6_head_seat as samples
from zhizao import m1, m1_completion as completion, m1_integration as integration, m1_seat_guard, m6_fasteners


class Standalone(TestCase):
    def test_guard_and_previous_hole_set_survive_without_a_layout(self):
        sample=samples.HeadSeat()
        sample.setUp()
        self.addCleanup(sample.doCleanups)
        original=sample.cut_plate(cq.Solid.makeBox(8,6,6,(2.3,-3,-1)))
        w=dict(requests=["纯机械固定"],revision=2,project="bench",attempt=0,
               source_items=[dict(name="连接件",quantity="1套",specs=[])])
        self.assertFalse(integration.needed(w))
        for i in range(2):
            r=deepcopy(original)
            if i:
                r["design"]["systems"]["fasteners"][0]["washer_mm"]=.01
            r.update(project="bench",revision=3,base=2)
            result=m6_fasteners.evaluate(sample.stage,r,w,r["checks"])
            r["systems"]={"fasteners":result}
            self.assertIsNone(integration.review(w,r,stage=sample.stage))
            self.assertTrue(r["assembly_tasks"][0]["id"].startswith("head_seat/"))
            integration.observe(w,r)
            self.assertTrue(integration.outstanding(w))
            self.assertEqual(integration.context(w)["design_tasks"],r["assembly_tasks"])
            self.assertNotIn("integration",r)
            w["attempt"]+=1
            state=completion.assess(w,r)
            self.assertNotEqual(state["state"],"review")
            self.assertTrue(m1_seat_guard.pending(w,r))
            if not i:
                self.assertEqual(r["assembly_tasks"][0]["metric"]["value"],.2)
                nxt=dict(revision=2,project="bench",attempt=0,source_items=w["source_items"],requests=w["requests"])
                m1_seat_guard.inherit(nxt,w)
                w=nxt

    def test_progress_only_uses_the_same_set_of_measured_holes(self):
        w={"attempt":0}
        def review(value,key="same"):
            task=dict(id="head_seat/1",parts=["a","b"],summary="待修",name="承面",
                      metric=dict(key="head_seat/"+key,value=value,unit="mm"))
            w["attempt"]+=1
            return completion.assess(w,dict(checks=[dict(id="system/fasteners/1",status="pending")],assembly_tasks=[task]))
        self.assertFalse(review(.8)["improved"])
        for v in (.6,.4,.2):
            result=review(v)
            self.assertEqual(result["state"],"repair")
            self.assertIn("head_seat/1",result["improved"])
        self.assertFalse(review(.1,"new")["improved"])
        self.assertFalse(review(.4)["improved"])
        self.assertEqual(review(.2)["state"],"stalled")

    def test_new_evidence_invalidates_the_candidate_even_without_a_layout(self):
        w=dict(ready={"id":"old"},draft={"systems":{"fasteners":[{}]}},checker_revision=m1._CHECKER_REVISION)
        state=dict(work=w,purchase=dict(items=[]))
        w["built_order"]=m1._bill_version(state)
        self.assertFalse(m1._recheck_reason(state))
        state["purchase"]["items"].append({"name":"新规格"})
        self.assertIn("承面",m1._recheck_reason(state))
