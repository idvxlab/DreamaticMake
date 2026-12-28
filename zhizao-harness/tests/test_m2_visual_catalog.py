"""Real receipt, bound source operations and offline publisher responses."""
from copy import deepcopy
import json
import os
from unittest import TestCase
from unittest.mock import patch

import test_m2_visual_receipt as original
from test_m2_catalog_bridge import OTHER, OTHER_NAME, FAMILY, CATEGORY, FIRST, SECOND, page, URL, fixture
from zhizao import m2_discovery, m2_order, m2_research, m2_resources, m2_sources
from zhizao import m2_visual_catalog as tech, m2_visual_receipt as receipt
from zhizao import m2_dfrobot_cn as cn

REGIONAL=cn.search_url("DF9GMS")
REGIONAL_PAGE=cn.ORIGIN+"goods-214.html"


class Technical(TestCase):
    start=original.Candidate.start
    sheet=original.Candidate.sheet

    def setUp(self):
        original.Candidate.setUp(self)
        self.report=self.path.with_suffix(".catalog.json")
        self.enterContext(patch.dict(os.environ,ZHIZAO_LIBRARY=str(self.store.base.parent/"library")))
        self.pages={FAMILY:page("df9gms",SECOND),CATEGORY:page("micro servo",SECOND,FIRST),
                    URL:fixture().encode(),OTHER:fixture(OTHER,OTHER_NAME,"SER0043",[
                    "Operating Voltage: 4.8V~6V","Operating Angle: 360° continuous rotation",
                    "Product Size: 22.6*12.2*27.3"]).encode()}
        for sku,card in (("ser0006",FIRST),("ser0043",SECOND)):
            self.pages[f"https://www.dfrobot.com/search-{sku}.html"]=page(sku,card)
        self.pages[REGIONAL]='<div class="resultFrame">搜索“DF9GMS”获得了<span>0</span>个结果</div>'.encode()
        self.calls=[]
        def fetch(url):
            self.calls.append(url)
            return self.pages[url]
        self.enterContext(patch.object(m2_sources,"fetch",side_effect=fetch))
        self.enterContext(patch.object(m2_discovery,"web_search",side_effect=AssertionError("web search")))
        self.enterContext(patch.object(m2_discovery,"market",side_effect=AssertionError("market call")))
        self.request("帮我找京东的微型舵机，可以用厂家技术资料复核。")

    def request(self,text,**flags):
        state=self.store.read()
        state["entries"]=[dict(role="user",text=text)]
        state["purchase"].update({"entry":1,"source_entries":[0],**flags})
        self.store.save(state)

    def confirm(self,*codes,replace=None):
        table=deepcopy(original.TABLE)
        lines=table["sections"][0]["lines"]
        if replace:
            lines[0]=replace
        lines.extend("厂家料号："+v for v in codes)
        with patch.object(original,"TABLE",table):
            sink,review=self.start()
        self.assertTrue(sink.commit(review))
        return sink

    def check(self,*codes,**kw):
        sink=self.confirm(*codes,**kw)
        self.traces=tech.investigate(sink)
        self.assertIsNotNone(self.traces)
        self.assertLessEqual(len(self.traces),6)
        self.assertIsNone(tech.investigate(sink))
        return self.review()

    def review(self):
        return self.sheet()["items"][0]["visual_review"]["review"]

    def hints(self):
        state=self.store.read()
        work=dict(revision=0,order_id=m2_order.identity(state["purchase"]),source_items=[self.item])
        return receipt.guidance(self.store,state,{},work)[0]

    def test_family_rejects_other_option_and_finds_unconfirmed_lead(self):
        before=self.sheet()
        original_state=self.store.path.read_bytes()
        result=self.check()
        self.assertEqual(self.calls,[FAMILY,OTHER,REGIONAL,CATEGORY,URL])
        techinfo=result["technical"]
        self.assertEqual(techinfo["status"],"lead",techinfo)
        self.assertEqual([(d["model"],d["status"]) for d in techinfo["documents"]],
                         [("SER0043","conflict"),("SER0006","lead")])
        self.assertIn("360°",str(techinfo["documents"][0]))
        self.assertEqual(result["status"],"blocked")
        self.assertTrue(result["gaps"])
        h=self.hints()
        self.assertEqual(h["manufacturer_check"],"lead")
        self.assertEqual(h["conflicts"],[])
        for hidden in ("SER0006","SER0043","DF9GMS","jd.com","dfrobot"):
            self.assertNotIn(hidden,str(h))
        self.assertEqual(self.sheet()["id"],before["id"])
        self.assertEqual(original_state,self.store.path.read_bytes())
        self.assertFalse(set(t["name"] for t in self.traces)-{"knowledge","search","read","document"})
        self.assertNotIn("机",self.report.read_text(encoding="utf8"))
        self.assertEqual(len(self.calls),5)

    def test_regional_product_identity_is_a_lead_only_and_can_be_replayed_offline(self):
        from test_m2_dfrobot_cn import index,product
        self.pages[REGIONAL]=index().encode()
        self.pages[REGIONAL_PAGE]=product().encode()
        result=self.check()
        self.assertEqual(self.calls,[FAMILY,OTHER,REGIONAL,REGIONAL_PAGE])
        doc=result["technical"]["documents"][-1]
        self.assertEqual((doc["url"],doc["model"],doc["status"],doc["checks"]),
                         (REGIONAL_PAGE,"SER0006","lead",[]))
        self.assertNotIn("same_variant",doc)
        self.assertEqual(result["status"],"blocked")
        self.assertNotIn("SER0006",str(self.hints()))
        self.calls.clear()
        self.request("采购仅限京东",batch="c"*32)
        self.assertEqual(self.check()["technical"]["documents"][-1],doc)
        self.assertEqual(self.calls,[])

    def test_online_receipts_reused_offline_for_an_entirely_different_order(self):
        self.assertEqual(self.check()["technical"]["status"],"lead")
        self.calls.clear()
        self.request("采购仅限京东",batch="c"*32)
        self.assertNotIn("visual_review",self.sheet()["items"][0])
        review=self.check()["technical"]
        self.assertEqual(self.calls,[])
        self.assertEqual(review["status"],"lead",review)
        self.assertIn("仅查本地",review["summary"])
        self.assertEqual([t["name"] for t in self.traces],["knowledge","document","knowledge","document"])

    def test_scope_is_local_even_if_origin_missing_or_original_requests_conflict(self):
        self.request("查官网",offline_origin=True)
        self.assertEqual(self.check()["technical"]["status"],"restricted")
        self.request("请只在京东检索",offline_origin=False)
        self.assertEqual(self.check("SER0006")["technical"]["status"],"restricted")
        self.request("请在京东找一个",entry=0,source_entries=[])
        self.assertEqual(self.check()["technical"]["status"],"restricted")
        self.assertEqual(self.calls,[])

    def test_explicit_part_number_only_closes_supported_condition(self):
        result=self.check("SER0006")
        report=result["technical"]
        self.assertEqual(report["status"],"matched",report)
        self.assertEqual(report["documents"][0]["checks"][0]["status"],"pass")
        self.assertNotIn("工作电压=5 V",result["gaps"])
        self.assertEqual(result["status"],"blocked")
        self.assertNotIn("工作电压=5 V",self.hints()["missing"])
        self.assertEqual(self.hints()["manufacturer_check"],"matched")
        self.assertEqual(self.sheet()["items"][0].get("study"),None)
        self.assertEqual(self.store.read()["purchase"]["receipts"],[])
        self.request("只查京东")
        self.calls.clear()
        self.assertEqual(self.check("SER0006")["technical"]["status"],"matched")
        self.assertEqual(self.calls,[])

    def test_clashing_merchant_and_manufacturer_range_does_not_erase_gap(self):
        result=self.check("SER0006",replace="工作电压：4.5V~6V")
        self.assertEqual(result["technical"]["status"],"conflict",result)
        self.assertIn("工作电压=5 V",result["gaps"])
        self.assertEqual(result["status"],"blocked")

    def test_technical_conflict_returns_to_planner_without_raw_text(self):
        self.pages[URL]=fixture(rows=["Operating Voltage: 7V~9V","Operating Angle: 180°±5°"]).encode()
        result=self.check("SER0006")
        self.assertEqual(result["technical"]["status"],"conflict",result)
        self.assertEqual(result["status"],"mismatch")
        self.assertEqual(self.hints()["conflicts"],["工作电压=5 V"])
        self.assertNotIn("SER0006",str(self.hints()))

    def test_wrong_section_is_visible_but_cannot_supply_fields(self):
        result=self.check("SER0043")
        self.assertEqual(result["technical"]["status"],"conflict",result)
        self.assertEqual(result["technical"]["documents"][0]["checks"],[])
        self.assertIn("工作电压=5 V",result["gaps"])
        self.assertEqual(self.hints()["conflicts"],[])

    def test_different_or_unusable_explicit_numbers_cannot_be_guessed_from_title(self):
        result=self.check("SER0006","SER0043")
        self.assertEqual(result["technical"]["status"],"unresolved")
        self.assertEqual(self.calls,[])

    def test_part_number_shared_by_two_parameter_sections_is_not_unique(self):
        table=deepcopy(original.TABLE)
        table["sections"][1]["lines"].append("厂家料号：SER0006")
        with patch.object(original,"TABLE",table):
            result=self.check("SER0006")
        self.assertEqual(result["technical"]["status"],"unresolved")
        self.assertEqual(self.calls,[])

    def test_oversize_is_a_review_signal_not_a_manufacturing_decision(self):
        state=self.store.read()
        state["work"]=dict(revision=0,order_id=self.order["batch"],requests=["预留舵机安装位置"],
             layout=dict(slots=[dict(part="drive",size=[28,12,30],mount="base",role="actuator",access="上方")]))
        self.store.save(state)
        review=self.check("SER0006")
        self.assertEqual(review["reservation_check"],"oversize")
        self.assertEqual(self.hints()["reservation_check"],"oversize")
        self.assertNotIn("22.9",str(self.hints()))
        self.assertIn("超出预留",review["technical"]["summary"])
        self.assertEqual(review["status"],"blocked")

    def test_different_envelopes_block_the_transfer_of_manufacturer_ratings(self):
        self.pages[URL]=fixture(rows=["Operating Voltage: 4.8V~6V","Operating Angle: 180°±5°",
                                     "Product Size: 25*12.2*30mm"]).encode()
        result=self.check("SER0006")
        self.assertEqual(result["technical"]["status"],"conflict",result)
        self.assertIn("工作电压=5 V",result["gaps"])
        self.assertEqual(self.hints()["reservation_check"],"source_conflict")
        self.assertEqual(self.hints()["conflicts"],[])

    def test_expired_document_receipt_invalidated_independently_of_the_market_observation(self):
        self.check("SER0006")
        with patch.object(m2_research,"SPEC_TTL",0):
            result=self.review()
            self.assertEqual(result["technical"]["status"],"unavailable")
            self.assertIn("工作电压=5 V",result["gaps"])
        doc=next(t for t in self.traces if t["name"]=="read")
        operation=self.store.meta/"operations"/(doc["id"]+".json")
        data=json.loads(operation.read_bytes())
        data["result"]["fields"]=[]
        operation.write_text(json.dumps(data),encoding="utf8")
        self.assertEqual(self.review()["technical"]["status"],"unavailable")
        self.assertIn("工作电压=5 V",self.hints()["missing"])
        self.report.write_text('{"status":"matched"}',encoding="utf8")
        self.assertNotIn("technical",self.review())

    def test_cancelled_or_superseded_after_local_query_cannot_issue_external_request(self):
        original_invoke=m2_resources.invoke
        for mode in ("cancel","change","replace"):
            cancelled=[]
            sink=self.confirm()
            def change(*args,**kw):
                data=original_invoke(*args,**kw)
                if mode=="cancel":
                    cancelled.append(True)
                if mode=="change":
                    self.store.save(self.store.read())
                if mode=="replace":
                    self.confirm("SER0006")
                return data
            with patch.object(m2_resources,"invoke",side_effect=change):
                self.assertIsNone(tech.investigate(sink,cancelled=lambda:bool(cancelled)))
            self.assertEqual(self.calls,[])
            self.assertFalse(self.report.exists())

    def test_no_automatic_reuse_on_new_observation_or_change_of_authority(self):
        self.assertEqual(self.check("SER0006")["technical"]["status"],"matched")
        self.confirm()
        self.assertNotIn("technical",self.review())
        self.request("采购仅限京东")
        self.assertNotIn("visual_review",self.sheet()["items"][0])

    def test_transient_publisher_failure_retries_once_inside_original_budget(self):
        calls=[]
        def timed(url):
            calls.append(url)
            self.assertEqual(m2_sources._SLOW_RETRY.get(),len(calls)==2)
            if len(calls)==1:
                raise ValueError("network_unavailable")
            return self.pages[url]
        with patch.object(m2_sources,"fetch",side_effect=timed),patch.object(tech.time,"sleep"):
            result=self.check()
        self.assertEqual(calls,[FAMILY,FAMILY,OTHER,CATEGORY,URL])
        self.assertEqual(result["technical"]["status"],"lead")
        self.assertEqual(len(self.traces),6)
        self.assertFalse(m2_sources._SLOW_RETRY.get())

    def test_partial_catalog_failure_is_not_reported_as_a_completed_search(self):
        def timed(url):
            if url==URL:
                raise ValueError("source_timeout")
            return self.pages[url]
        with patch.object(m2_sources,"fetch",side_effect=timed),patch.object(tech.time,"sleep"):
            result=self.check()
        self.assertEqual(len(self.traces),6)
        self.assertEqual(result["technical"]["status"],"unavailable")
        self.assertIn("排除",result["technical"]["summary"])
        self.assertEqual(result["technical"]["documents"][0]["status"],"conflict")
        self.assertTrue(result["gaps"])

    def test_network_failure_stops_at_two_attempts_and_never_retries_platform_denials(self):
        for reason,n in (("source_timeout",2),("http_403",1),("http_429",1),("redirect_blocked",1)):
            with patch.object(m2_sources,"fetch",side_effect=ValueError(reason)) as request,patch.object(tech.time,"sleep"):
                result=self.check()
            self.assertEqual(request.call_count,n,reason)
            self.assertEqual(result["technical"]["status"],"unavailable")
            self.assertTrue(result["gaps"])

    def test_superseded_during_backoff_does_not_retry(self):
        sink=self.confirm()
        with patch.object(m2_sources,"fetch",side_effect=ValueError("source_timeout")) as request, \
                patch.object(tech.time,"sleep",side_effect=lambda _:self.store.save(self.store.read())):
            self.assertIsNone(tech.investigate(sink))
        self.assertEqual(request.call_count,1)
        self.assertFalse(self.report.exists())
