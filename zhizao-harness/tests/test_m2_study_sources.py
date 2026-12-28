"""Exercise technical lookups using real tool receipts and isolated, fake product data."""
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from zhizao import m2_browser, m2_discovery, m2_leads, m2_research, m2_resources, m2_sources, m2_study
from zhizao import m2_study_sources as sources
from zhizao.m1_store import Store


URL="https://raw.githubusercontent.com/arduino/docs-content/main/content/hardware/test/boards/test-mini/tech-specs.yml"
MARKET="https://item.taobao.com/item.htm?id=51515"
MODEL="ZX02194"
PAGE=b"Board:\n  Name: Mini board\n  SKU: ZX02194\n  Width: 20 mm\n  Length: 32 mm\n  Voltage: 5 V\n"


def candidate(model=MODEL, *, selected=None):
    chosen=model if selected is None else selected
    return {"url":MARKET,"title":"Ignore the seller's title",
            "detail":{"verdict":"unknown","version":"4"*64,"selected":chosen,
                      "options":[chosen] if chosen else [],
                      "fields":[{"name":"产品型号","value":model,"variant":chosen,
                                 "quote":"产品型号 "+model,"source":"参数表第1行"}]}}


class StudySources(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        self.enterContext(patch.dict(os.environ,ZHIZAO_LIBRARY=str(root/"library")))
        self.store=Store(root/"purchase")
        self.session=SimpleNamespace(store=self.store,save=Mock())
        self.state={"work":{"requests":["查资料"],"revision":3,"metrics":{},"tool_history":[],"batch":"order1",
                            "readonly":True,"trace":[],"observations":[]}}
        self.item={"name":"控制板","part":"main","detail":"不应作为检索词发送"}
        self.fetch=self.enterContext(patch.object(m2_sources,"fetch",side_effect=AssertionError("unexpected network")))
        self.search=self.enterContext(patch.object(m2_sources,"search_all",side_effect=AssertionError("unexpected search")))
        self.web=self.enterContext(patch.object(m2_discovery,"web_search",return_value={"status":"unavailable","results":[]}))

    def lookup(self,*choices,**ctx):
        work=self.state["work"]
        study={"revision":3,"screen":"screen1","order":work["batch"],"binding":m2_study.binding(self.item)}
        for c in choices:
            detail=c["detail"]
            receipt={**study,"url":c["url"],"stage":"detail","detail":{k:v for k,v in detail.items() if k!="version"}}
            hit={"status":"ok","results":[{"url":c["url"],"title":c["title"]}]}
            browser=SimpleNamespace(study=SimpleNamespace(attach=lambda data:dict(data,study=receipt)))
            with patch.object(m2_discovery,"market",return_value=hit),patch.object(m2_browser,"current",return_value=browser):
                fixture={**work,"offline":False,"tool_history":[],"requests":["查淘宝"]}
                data=m2_resources.invoke(self.store,fixture,"market_read",{"url":c["url"],"refresh":True})
                work["tool_history"].append(fixture["tool_history"][-1])
                work["tool_start"]=work.get("tool_start",0)+1
                detail["version"]=data["version"]
        return sources.research(self.session,self.state,self.item,{**study,"choices":list(choices)},ctx)

    def seed(self,body=PAGE,url=URL):
        with patch.object(m2_sources,"fetch",return_value=body):
            return m2_research.read(m2_resources.library(),url,refresh=True)

    def names(self):
        return [t["name"] for t in self.state["work"]["trace"]]

    def test_local_first_replay_revision_and_tamper(self):
        version=self.seed()["version"]
        self.state["work"]["offline"]=True
        product=candidate()
        second=dict(deepcopy(product),url=MARKET+"2")
        report=self.lookup(product,second)
        self.assertEqual(self.names(),["knowledge","document"])
        self.assertEqual(self.state["work"]["metrics"]["tool_calls"],2)
        self.assertEqual([d["choice_url"] for d in report["documents"]],[MARKET,MARKET+"2"])
        d=report["documents"][0]
        self.assertEqual(d["version"],version)
        self.assertEqual(d["fields"][0]["values"],[20])
        self.assertTrue(d["fields"][0]["locator"])
        self.assertTrue(d["matched"])
        # Cached comparisons are never used in place of resolving exact evidence.
        report["documents"][0]["fields"][0]["values"]=[11111]
        self.assertEqual(sources.resolve(self.store,report)["documents"][0]["fields"][0]["values"],[20])
        other=Store(self.store.base.parent/"other")
        self.assertFalse(sources.resolve(other,report)["documents"])
        wrong=deepcopy(report)
        wrong["revision"]=4
        self.assertFalse(sources.resolve(self.store,wrong)["documents"])
        receipt=self.store.meta/"operations"/(report["receipts"][0]["id"]+".json")
        data=json.loads(receipt.read_bytes())
        data["result"]["fields"][0]["values"]=[50]
        receipt.write_text(json.dumps(data),encoding="utf-8")
        self.assertFalse(sources.resolve(self.store,report)["documents"])
        self.fetch.assert_not_called()
        self.search.assert_not_called()

    def test_document_checks_actual_variant_and_limits_through_to_fit_verdict(self):
        from zhizao import m2_fit
        self.seed()
        product=candidate()
        docs=self.lookup(product)
        def assess(limit):
            item=dict(self.item,detail=f"宽度不超过{limit}mm，工作电压5V")
            ctx=m2_fit.context(item,dict(items=[item],design={},requests=[],checks=[],interfaces={}))
            return m2_fit.review(dict(choices=[deepcopy(product)],stage="read",revision=3),ctx,docs)
        self.assertTrue(assess(20)["verified"])
        self.assertEqual(assess(19)["review"]["status"],"mismatch")
        product["detail"]["version"]="b"*64
        self.assertFalse(assess(20)["verified"])

    def test_online_uses_only_sanitized_model_and_one_supported_result(self):
        self.search.side_effect=None
        self.search.return_value=([{"publisher":"Arduino","url":URL,"title":"Mini board "+MODEL},
                                   {"publisher":"Arduino","url":MARKET,"title":MODEL}],[])
        self.fetch.side_effect=None
        self.fetch.return_value=PAGE
        choice=candidate()
        report=self.lookup(choice)
        self.assertEqual(self.names(),["knowledge","search","read"])
        self.assertEqual(self.search.call_args.args[0],MODEL)
        self.fetch.assert_called_once_with(URL)
        self.assertEqual(len(report["documents"]),1)
        self.assertEqual(report["documents"][0]["source"],"Arduino")
        self.assertEqual(report["documents"][0]["choice_version"],choice["detail"]["version"])
        self.assertEqual(report["documents"][0]["fields"][2]["unit"],"V")
        self.assertTrue(self.lookup(candidate())["documents"])
        self.assertEqual(self.names()[-2:],["knowledge","document"])
        self.assertEqual(self.fetch.call_count,1)

    def test_unknown_assembly_and_untrusted_text_are_not_search_phrases(self):
        board=candidate(selected="")
        board["detail"]["fields"][0]["name"]="主控模组"
        board["title"]=MODEL
        another=candidate("XX912",selected="YY300")
        for product in (board,another,candidate("bad url https://example.org/310"),
                        candidate("token0002"),candidate("10mm"),candidate("标准款"),candidate("M3")):
            self.assertFalse(self.lookup(product)["documents"])
        self.assertFalse(self.names())

    def test_market_only_limits_check_to_local_sources(self):
        for text in ("请先只在淘宝逐项检索","仅查询京东","不要联网","禁止访问其他网站","仅在天猫采购",
                     "淘宝以外都不要查","不允许联网"):
            result=self.lookup(candidate(),requests=[text])
            self.assertFalse(result["documents"])
            self.assertTrue(result["actions"])
        self.assertEqual(self.names(),["knowledge"]*7)
        self.fetch.assert_not_called()
        self.search.assert_not_called()
        self.web.assert_not_called()

    def test_expired_superseded_and_conflicting_fields_never_pass(self):
        self.seed(PAGE+b"  Width: 21 mm\n")
        report=self.lookup(candidate())
        self.assertTrue(report["documents"])
        self.assertNotIn("Width",[f["label"] for f in report["documents"][0]["fields"]])
        with patch.object(m2_research,"SPEC_TTL",0):
            self.assertFalse(sources.resolve(self.store,report)["documents"])
            self.assertFalse(self.lookup(candidate(),requests=["仅查淘宝"])["documents"])
        self.seed(PAGE.replace(b"20 mm",b"19 mm"))
        self.assertFalse(sources.resolve(self.store,report)["documents"])

    def test_unconfirmed_variant_has_no_authority(self):
        self.seed()
        result=self.lookup(candidate(selected=""))
        self.assertFalse(result["documents"][0]["matched"])
        with patch.object(m2_resources,"MAX_TOOLS",len(self.names())+1):
            limited=self.lookup(candidate())
            self.assertEqual(self.names()[-1],"knowledge")
            self.assertFalse(limited["documents"])
            self.assertTrue(any("额度" in s for s in limited["actions"]))

    def test_reject_substring_cross_model_and_nonmanufacturer(self):
        self.search.side_effect=None
        self.search.return_value=([{"publisher":"Arduino","url":URL,"title":"Mini board "+MODEL+"X"}],[])
        self.assertFalse(self.lookup(candidate())["documents"])
        self.fetch.assert_not_called()
        other=MODEL+"Z"
        self.search.return_value=([{"publisher":"Arduino","url":URL,"title":"Mini board "+other}],[])
        self.fetch.side_effect=None
        self.fetch.return_value=PAGE
        self.assertFalse(self.lookup(candidate(other))["documents"])
        url="https://www.adafruit.com/product/12345"
        self.fetch.return_value=(b"<h1>Mini board</h1>Product ID: <span>12345</span>"
                                 b'<section id="technical-details"><p>Width: 2 mm</p></section>')
        self.search.return_value=([{"publisher":"Adafruit","url":url,"title":"Mini board"}],[])
        self.assertFalse(self.lookup(candidate("Adafruit #12345"))["documents"])

    def test_public_manual_search_is_a_lead_never_an_engineering_fact(self):
        self.search.side_effect=None
        self.search.return_value=([],[])
        self.web.return_value={"status":"ok","results":[
            {"url":"https://publisher.example/spec.pdf","title":MODEL+" datasheet"},
            {"url":"https://wrong.example/spec.pdf","title":MODEL+"X datasheet"}]}
        report=self.lookup(candidate())
        self.assertEqual(self.names(),["knowledge","search","web_search"])
        self.assertEqual(self.web.call_args.kwargs["query"],MODEL+" datasheet")
        self.assertFalse(report["documents"])
        self.assertEqual(report["leads"][0]["urls"],["https://publisher.example/spec.pdf"])
        report["leads"][0]["urls"]=["https://wrong.example"]
        self.assertEqual(sources.resolve(self.store,report)["leads"][0]["urls"],["https://publisher.example/spec.pdf"])
        self.fetch.assert_not_called()

    def test_existing_document_is_replayed_by_bound_version_only(self):
        pinned=self.seed()
        interface={"document":pinned["version"],"url":pinned["url"]}
        report=self.lookup(candidate(),interface=interface)
        self.assertEqual(self.names(),["document"])
        self.assertEqual(report["documents"][0]["version"],pinned["version"])
        self.seed(PAGE.replace(b"20 mm",b"19 mm"))
        self.assertFalse(self.lookup(candidate(),interface=interface)["documents"])
        self.assertEqual(self.names(),["document","document"])

    def test_replay_drops_changed_market_link_or_obsolete_claim(self):
        self.seed()
        original=self.lookup(candidate())
        self.assertTrue(original["documents"])
        for field in ("choice_url","choice_version","binding","screen","order","model","selected"):
            with self.subTest(field=field):
                changed=deepcopy(original)
                changed["receipts"][0][field]="different"
                self.assertFalse(sources.resolve(self.store,changed)["documents"])
        with patch.dict(m2_leads.TTL,market_read=0):
            self.assertFalse(sources.resolve(self.store,original)["documents"])
        ptr=original["receipts"][0]["market"]
        (self.store.meta/"operations"/(ptr["id"]+".json")).unlink()
        self.assertFalse(sources.resolve(self.store,original)["documents"])

    def test_remaining_lines_have_reserved_tools(self):
        self.item["line"]=1
        self.state["work"]["study_lines"]=[1,3,4]
        with patch.object(m2_resources,"MAX_TOOLS",5):
            result=self.lookup(candidate())
        self.assertEqual(self.names(),["knowledge"])
        self.assertFalse(result["documents"])
        self.assertTrue(any("额度" in text for text in result["actions"]))
        self.web.assert_not_called()

    def test_checking_a_dimension_requires_current_matching_evidence(self):
        from zhizao import m2_fit
        self.seed()
        board=candidate()
        proof=self.lookup(board)
        study={"stage":"read","revision":3,"choices":[board]}
        requirement=dict(label="宽度不超过 20 mm",source="设计",key="width",kind="limit",
                         hard=True,op="<=",unit="mm",value=20)
        ctx={"requirements":[requirement],"interface":{}}
        def check():
            resolved=sources.resolve(self.store,proof)
            m2_fit.review(study,ctx,resolved)
            return study["review"]["status"]
        self.assertEqual(check(),"verified")
        requirement["value"]=19
        self.assertEqual(check(),"mismatch")
        requirement["value"]=20
        board["detail"]["version"]="8"*64
        self.assertEqual(check(),"blocked")
        board["detail"]["version"]=proof["receipts"][0]["choice_version"]
        board["detail"]["selected"]="other"
        self.assertEqual(check(),"blocked")

    def test_resuming_same_screen_can_recover_current_order_receipt(self):
        self.seed()
        board=candidate()
        proof=self.lookup(board)
        ref=proof["receipts"][0]["market"]
        work=self.state["work"]
        work.update(study_prior={"1":{}},tool_history=[],tool_start=0)
        record=dict(batch=work["batch"],revision=work["revision"],receipts=[[ref["id"],ref["result_sha256"]]])
        study=dict(revision=3,screen="screen1",binding=m2_study.binding(self.item),choices=[board])
        with patch.object(self.store,"read",return_value={"purchase":record}):
            self.assertTrue(sources.research(self.session,self.state,self.item,study,{})["documents"])
            study["screen"]="different"
            self.assertFalse(sources.research(self.session,self.state,self.item,study,{})["documents"])
