"""In-memory coordination only: no platform, model, CAD or project writes."""
from copy import deepcopy
from unittest import TestCase

from zhizao import m1_integration as sync, visual_input


def baseline(size=(46,26,10)):
    slot=dict(part="board",role="controller",mount="base",size=list(size),access="背面抽出")
    layout=dict(strategy="parallel",reason="先试排电路",adjustable="可改变壳体轮廓",slots=[slot])
    return dict(project="fixture",revision=3,integration=dict(project="fixture",revision=3,
                layout=layout,slots=[dict(**slot,step_mm=[44,25,9],local_mm=[44,25,9])]))


def task(active,**facts):
    pin=dict(kind="operator",source="操作者实测",scope="机内主控板",binding="physical",
             version="fixture-v2",facts=facts)
    w=dict(project=active["project"],revision=3,requests=["保持外形不变，用我已有的主控板。"],
           decision_pins={"board":pin},visual={"locks":[dict(view="top",part="base",revision=1)]})
    sync.inherit(w,active,None)
    visual_input.inherit_preservation(w,active)
    return w


def readback(w,local,step):
    s=w["layout"]["slots"][0]
    row=dict(**s,step_mm=step,local_mm=local,reference=sync.sizing(w)["board"])
    result=dict(project=w["project"],revision=4,input_digest=sync.snapshot(w),slots=[row],gaps=[])
    sync.observe(w,dict(integration=result,checks=[]))


class Allocation(TestCase):
    def test_old_adjustable_is_subordinate_to_both_locks_and_measured_pin(self):
        active=baseline()
        original=deepcopy(active)
        w=task(active,length_mm=74,width_mm=39,height_mm=12)
        saved=deepcopy(w)
        plan=sync.context(w)
        self.assertEqual(plan["readback_basis"],dict(origin="published_baseline",revision=3))
        self.assertEqual(plan["constraints"]["appearance_preservation"],dict(revision=3,color=True))
        self.assertEqual(plan["constraints"]["view_locks"],w["visual"]["locks"])
        self.assertEqual(plan["constraints"]["measured_parts"],["board"])
        self.assertIn("作废",plan["constraints"]["priority"])
        issue,=plan["layout_conflicts"]
        self.assertEqual((issue["kind"],issue["part"],issue["mount"]),("reservation","board","base"))
        self.assertEqual(issue["local_mm"],[74,39,12])
        self.assertEqual(issue["reserved_mm"],[46,26,10])
        self.assertIn("对角线",issue["reason"])
        self.assertNotIn("step_mm",issue)
        self.assertEqual(w,saved)
        self.assertEqual(active,original)
        self.assertEqual(sync.resize_targets(w),{"board":[74,39,12]})

    def test_replanning_alone_does_not_turn_a_reservation_into_a_readback(self):
        w=task(baseline(),length_mm=74,width_mm=39,height_mm=12)
        expanded=deepcopy(w["layout"])
        expanded["slots"][0]["size"]=[40,80,14]
        sync.update(w,expanded)
        pending=sync.context(w)["layout_conflicts"][0]
        self.assertEqual(pending["kind"],"pending_readback")
        self.assertEqual(pending["previous_mm"],[46,26,10])
        readback(w,[74,39,12],[74,39,12])
        ctx=sync.context(w)
        self.assertEqual(ctx["readback_basis"],dict(origin="current_draft",revision=4))
        self.assertEqual(ctx["layout_conflicts"][0]["kind"],"step_overrun")
        readback(w,[74,39,12],[39,74,12])
        self.assertEqual(sync.context(w)["layout_conflicts"],[])
        self.assertEqual(w["appearance_preservation"]["revision"],3)

    def test_axis_check_is_advisory_and_current_pose_supersedes_it_only_on_same_basis(self):
        w=task(baseline((40,40,12)),length_mm=46,width_mm=6,height_mm=6)
        initial=sync.context(w)["layout_conflicts"][0]
        self.assertIn("换向",initial["reason"])
        self.assertNotIn("对角线",initial["reason"])
        # A 45-degree installation can fit a part longer than either side.
        readback(w,[46,6,6],[36.77,36.77,6])
        self.assertEqual(sync.context(w)["layout_conflicts"],[])
        original=deepcopy(w["integration"])
        for changes in (dict(revision=3),dict(project="elsewhere"),dict(input_digest="older")):
            w["integration"]={**original,**changes}
            self.assertEqual(sync.context(w)["layout_conflicts"][0]["kind"],"reservation")
        w["integration"]=original
        w["decision_pins"]["board"]["version"]="changed"
        self.assertEqual(sync.context(w)["layout_conflicts"][0]["kind"],"reservation")
        self.assertEqual(sync.context(w)["readback_basis"]["origin"],"previous_check")

    def test_room_for_the_old_proxy_is_not_evidence_of_room_for_the_new_component(self):
        w=task(baseline((80,45,15)),length_mm=74,width_mm=39,height_mm=12)
        readback(w,[44,25,9],[44,25,9])
        issue,=sync.context(w)["layout_conflicts"]
        self.assertEqual(issue["kind"],"model_mismatch")
        self.assertEqual(issue["readback_local_mm"],[44,25,9])
        self.assertEqual(issue["local_mm"],[74,39,12])
        del w["integration"]["slots"][0]["local_mm"]
        self.assertEqual(sync.context(w)["layout_conflicts"][0]["kind"],"pending_readback")
        readback(w,[74,39,12],[74,39,12])
        self.assertFalse(sync.context(w)["layout_conflicts"])

    def test_partial_values_do_not_assume_unknown_axes_or_override_rotation(self):
        for facts in (dict(length_mm=10,width_mm=46,height_mm=26),dict(height_mm=45)):
            w=task(baseline(),**facts)
            self.assertEqual(sync.context(w)["layout_conflicts"],[])
        w=task(baseline(),height_mm=75)
        self.assertEqual(sync.context(w)["layout_conflicts"][0]["local_mm"],[None,None,75])
        w["decision_pins"]["board"]["source"]="尚未实测"
        plan=sync.context(w)
        self.assertNotIn("measured_parts",plan["constraints"])
        self.assertEqual(plan["layout_conflicts"],[])
        self.assertEqual(plan["constraints"]["view_locks"][0]["revision"],1)
