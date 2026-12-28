"""Offline projection from one confirmed section to planning and purchase checks."""
from copy import deepcopy
from datetime import timedelta
import json
from unittest import TestCase
from unittest.mock import patch

import test_m2_visual_catalog as fixture
from zhizao import m2_fit, m2_order, m2_purchase, m2_research
from zhizao import m2_visual_catalog as catalog, m2_visual_receipt as receipt


class GuidanceScope(TestCase):
    def setUp(self):
        self.case=fixture.Technical()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def test_shared_code_with_brand_prefix_cannot_establish_a_rating(self):
        for selected,other in (("SER0006","DFRobot SER0006"),("SER0006","DFRobot #ser0006"),
                               ("DFRobot SER0006","SER0006")):
            with self.subTest(other=other):
                table=deepcopy(fixture.original.TABLE)
                table["sections"][1]["lines"].append("厂家料号："+other)
                with patch.object(fixture.original,"TABLE",table):
                    review=self.case.check(selected)
                self.assertEqual(review["technical"]["status"],"unresolved")
                self.assertEqual(self.case.calls,[])
                self.assertEqual(catalog.scoped_checks(review,"pass"),[])
                self.assertIn("工作电压=5 V",self.case.hints()["missing"])

    def test_distinct_code_suffix_keeps_verified_checks(self):
        table=deepcopy(fixture.original.TABLE)
        table["sections"][1]["lines"].append("厂家料号：DFRobot SER0006-A")
        with patch.object(fixture.original,"TABLE",table):
            review=self.case.check("SER0006")
        self.assertEqual([c["key"] for c in catalog.scoped_checks(review,"pass")],["voltage"])
        self.assertNotIn("工作电压=5 V",self.case.hints()["missing"])
        self.assertEqual(self.case.hints()["conflicts"],[])

    def test_legitimate_hard_failure_survives_but_unknowns_and_soft_or_other_rules_do_not(self):
        self.case.pages[fixture.URL]=fixture.fixture(rows=["Operating Voltage: 7V~9V",
                                                           "Operating Angle: 180°±5°"]).encode()
        review=self.case.check("SER0006")
        self.assertEqual(self.case.hints()["conflicts"],["工作电压=5 V"])
        self.assertEqual(review["status"],"mismatch")
        checked=catalog.scoped_checks(review,"fail")
        self.assertEqual([c["key"] for c in checked],["voltage"])
        doc=review["technical"]["documents"][0]
        doc["checks"]=[dict(checked[0],hard=False),dict(checked[0],key="input_voltage"),
                       dict(checked[0],label="工作电压=9 V"),dict(checked[0],status="unknown")]
        self.assertEqual(catalog.scoped_checks(review,"fail"),[])

    def test_unrelated_conflict_never_reaches_planner_even_with_checks_attached(self):
        self.case.check("SER0043")
        sheet=self.case.sheet()
        review=sheet["items"][0]["visual_review"]["review"]
        report=review["technical"]
        doc=report["documents"][0]
        self.assertEqual(report["status"],"conflict")
        self.assertFalse(doc.get("same_variant"))
        doc["checks"]=[dict(review["checks"][0],status="fail")]
        with patch.object(m2_purchase,"view",return_value=(None,sheet)):
            self.assertEqual(self.case.hints()["conflicts"],[])
            for status in ("lead","unavailable","unresolved","restricted","matched"):
                report["status"]=status
                doc["same_variant"]=True
                self.assertEqual(self.case.hints()["conflicts"],[])

    def test_supplier_disagreement_cannot_turn_a_pass_into_design_evidence(self):
        review=self.case.check("SER0006",replace="工作电压：4.5V~6V")
        doc=review["technical"]["documents"][0]
        self.assertTrue(doc["same_variant"])
        self.assertEqual(doc["checks"][0]["status"],"pass")
        self.assertEqual(catalog.scoped_checks(review,"pass"),[])
        self.assertIn("工作电压=5 V",self.case.hints()["missing"])

    def test_two_different_envelopes_cannot_be_resolved_by_picking_one_to_match_the_catalog(self):
        state=self.case.store.read()
        state["work"]=dict(revision=0,order_id=self.case.order["batch"],requests=["预留舵机安装位置"],
            layout=dict(slots=[dict(part="drive",size=[23,13,30],mount="base",role="actuator",access="上方")]))
        self.case.store.save(state)
        table=deepcopy(fixture.original.TABLE)
        table["sections"][0]["lines"].append("外形尺寸：26*13*31mm")
        with patch.object(fixture.original,"TABLE",table):
            review=self.case.check("SER0006")
        self.assertEqual(review["technical"]["status"],"conflict")
        self.assertEqual(self.case.hints()["reservation_check"],"source_conflict")
        self.assertIn("工作电压=5 V",self.case.hints()["missing"])
        self.assertEqual(self.case.hints()["conflicts"],[])

    def test_operator_measurement_and_catalog_must_agree_before_assigning_a_failure(self):
        self.case.pages[fixture.URL]=fixture.fixture(rows=["Operating Voltage: 7V~9V",
                                                           "Operating Angle: 180°±5°"]).encode()
        self.case.check("SER0006")
        data=json.loads(self.case.path.read_bytes())
        claims,expiry=receipt._claims(data)
        state=self.case.store.read()
        ctx=m2_fit.context(self.case.item,m2_fit.project_inputs(self.case.store,state,{},state["purchase"]))
        ctx["interface"]=dict(kind="operator",version="a"*64,source="操作者实测",
            facts=dict(product_url=claims["link"],variant=claims["variant"],voltage_v=5))
        merchant=catalog.assessment.assess(claims,ctx)
        review,_=catalog.enrich(self.case.store,0,data,claims,ctx,merchant,expiry)
        self.assertEqual(review["technical"]["status"],"conflict")
        self.assertIn("实测",review["technical"]["summary"])
        self.assertEqual(review["status"],"blocked")
        self.assertEqual(catalog.scoped_checks(review,"fail"),[])
        ctx["interface"]["facts"]["variant"]="另一款"
        review,_=catalog.enrich(self.case.store,0,data,claims,ctx,merchant,expiry)
        self.assertEqual(review["status"],"mismatch")
        self.assertEqual([c["key"] for c in catalog.scoped_checks(review,"fail")],["voltage"])

    def test_expired_technical_snapshot_restores_gap_and_expired_projection_is_not_reused(self):
        review=self.case.check("SER0006")
        self.assertTrue(catalog.scoped_checks(review,"pass"))
        with patch.object(receipt,"_now",return_value=receipt._now()+timedelta(days=100)):
            self.assertEqual(catalog.scoped_checks(review,"pass"),[])
        with patch.object(m2_research,"SPEC_TTL",0):
            self.assertIn("工作电压=5 V",self.case.hints()["missing"])
            self.assertEqual(self.case.hints()["manufacturer_check"],"unavailable")
        state=self.case.store.read()
        sheet=self.case.sheet()
        work=dict(revision=0,order_id=m2_order.identity(state["purchase"]),source_items=[self.case.item])
        row=sheet["items"][0]["visual_review"]
        row["expires_at"]=(receipt._now()-timedelta(seconds=1)).isoformat()
        with patch.object(m2_purchase,"view",return_value=(None,sheet)):
            self.assertEqual(receipt.guidance(self.case.store,state,{},work),[])

    def test_multiple_bound_publications_fail_closed_even_beyond_display_limit(self):
        review=self.case.check("SER0006")
        doc=review["technical"]["documents"][0]
        other=dict(doc,status="conflict",url="other",checks=[dict(doc["checks"][0],status="fail")])
        rejected=[dict(status="conflict",model=str(i),summary="其他款式",checks=[]) for i in range(3)]
        data=json.loads(self.case.path.read_bytes())
        claims,expiry=receipt._claims(data)
        saved=dict(documents=[dict(revision=0)]*5,operations=[])
        with patch.object(catalog,"_verified",side_effect=[(d,expiry) for d in [*rejected,doc,other]]):
            report,_=catalog._report(self.case.store,data,claims,{},saved,expiry)
        self.assertEqual(report["status"],"conflict")
        self.assertEqual(len(report["documents"]),3)
        self.assertEqual(catalog.scoped_checks(dict(review,technical=report),"pass"),[])
        self.assertEqual(catalog.scoped_checks(dict(review,technical=report),"fail"),[])
