"""Exercise second-pass lookup on isolated receipts, including the ambiguous two-servo page."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch,Mock
import os

from zhizao import m2_browser,m2_discovery,m2_fit,m2_leads,m2_research,m2_resources,m2_sources,m2_sourcing
from zhizao import m2_study,m2_study_sources as sources
from zhizao.m1_store import Store
from test_m2_dfrobot import fixture, URL
from test_m2_dfrobot_search import page,FIRST,SECOND
from test_m2_study_sections import NEED, observation, TABLE,answer

OTHER="https://www.dfrobot.com/product-1579.html"
CATEGORY="https://www.dfrobot.com/search-micro%20servo.html"
FAMILY="https://www.dfrobot.com/search-df9gms.html"
OTHER_NAME="DFRobot DF9GMS 360 Degree Micro Servo (1.6Kg)"


def lookup(store,work,*,item=NEED,table=TABLE,fields=(),ctx=None):
    """Only the market page is replayed. The tool runner still has to write both receipts."""
    e=observation(table)
    capture=m2_study.Capture(work,item,"screen1")
    capture.accept(dict(stage="variant",options=e["options"],group="规格",previous=[]),
                   dict(index=e["options"].index(e["selected"]),reason="复查所选款式"))
    capture.accept(e,answer(*fields))
    row={"status":"ok","results":[{k:e[k] for k in ("url","title","options")}]}
    with patch.object(m2_discovery,"market",return_value=row),patch.object(m2_browser,"current",return_value=SimpleNamespace(study=capture)):
        session={**work,"offline":False,"tool_history":[],"requests":["查京东"]}
        data=m2_resources.invoke(store,session,"market_read",{"url":e["url"],"refresh":True})
    work["tool_history"].append(session["tool_history"][-1])
    work["tool_start"]=work.get("tool_start",0)+1
    choice=dict(url=e["url"],title=e["title"],detail={**data["study"]["detail"],"version":data["version"]})
    study={**capture.scope,"stage":"read","choices":[choice]}
    report=sources.research(SimpleNamespace(store=store,save=Mock()),dict(work=work),item,study,ctx or {})
    return study,report


def setup():
    return {"requests":["核对厂家资料"],"revision":0,"metrics":{},"tool_history":[],"batch":"fixture",
            "readonly":True,"trace":[],"observations":[]}


class CatalogBridge(TestCase):
    def setUp(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        self.store=Store(root/"isolated")
        self.enterContext(patch.dict(os.environ,ZHIZAO_LIBRARY=str(root/"library")))
        self.work=setup()
        self.pages={FAMILY:page("df9gms",SECOND),CATEGORY:page("micro servo",SECOND,FIRST),
                    URL:fixture().encode(),OTHER:fixture(OTHER,OTHER_NAME,"SER0043",[
                        "Operating Voltage: 4.8V~6V","Operating Angle: 360° continuous rotation",
                        "Product Size: 22.6*12.2*27.3"]).encode()}
        self.calls=[]
        def fetch(url):
            self.calls.append(url)
            return self.pages[url]
        self.enterContext(patch.object(m2_sources,"fetch",side_effect=fetch))
        self.web=self.enterContext(patch.object(m2_discovery,"web_search",side_effect=AssertionError("Unexpected external search")))

    def test_research_follows_brand_then_category_but_never_applies_similar_sku(self):
        study,result=lookup(self.store,self.work)
        self.assertEqual(self.calls,[FAMILY,OTHER,CATEGORY,URL],result)
        self.assertEqual(len(result["leads"]),1,result)
        lead=result["leads"][0]
        self.assertEqual((lead["url"],lead["model"],lead["matched"]),(URL,"SER0006",False))
        self.assertEqual(result["documents"],[])
        self.assertEqual(result["receipts"],[])
        self.assertIn("360°",str(result["actions"]))
        self.assertEqual(sources.identity(study["choices"][0]["detail"]),"")
        self.assertEqual(sources.model_hint(study["choices"][0]["detail"]),"DF9GMS")
        result["leads"][0]["model"]="FAKE1234"
        restored=sources.resolve(self.store,result,study=study)
        self.assertEqual(restored["leads"][0]["model"],"SER0006")
        self.assertFalse(sources.resolve(self.store,result,study=dict(study,screen="other"))["leads"])
        rule=dict(label="工作电压",source="试验约束",key="voltage",kind="exact",hard=True,op="=",unit="V",value=5)
        m2_fit.review(study,dict(requirements=[rule],interface={}),restored)
        self.assertFalse(study["verified"])
        self.assertIn("SER0006",str(study["review"]["actions"]))
        self.assertIn("厂家货号待确认",study["choices"][0]["review"]["catalog_hint"])
        self.assertNotIn("dimensions",study["choices"][0]["review"])
        for word in ("SER0006","SER0043","DFRobot","DF9GMS"):
            with self.assertRaises(ValueError):
                m2_sourcing.guard("微型舵机 "+word,self.work)
        with patch.object(m2_leads,"TTL",dict(m2_leads.TTL,market_read=0)):
            self.assertFalse(sources.resolve(self.store,result)["leads"])
        with patch.object(m2_research,"SPEC_TTL",0):
            self.assertFalse(sources.resolve(self.store,result)["leads"])

    def test_changed_dimension_or_voltage_cannot_make_a_suggestion(self):
        for old,new in (("22.9","22.6"),("4.8V","4.9V"),("30mm","30")):
            altered=deepcopy(TABLE)
            altered["sections"][0]["lines"]=[line.replace(old,new) for line in altered["sections"][0]["lines"]]
            _,result=lookup(self.store,setup(),table=altered)
            self.assertFalse(result["leads"])
            self.assertFalse(result["documents"])

    def test_matching_title_does_not_override_a_conflicting_specification(self):
        self.pages[URL]=fixture(rows=["Operating Voltage: 4.8V~6V","Operating Angle: 360° continuous rotation",
                                      "Product Size: 22.9*12.2*30mm"]).encode()
        _,result=lookup(self.store,setup())
        self.assertFalse(result["leads"])
        self.assertFalse(result["documents"])
        self.assertIn("360°",sources._other_variant(
            {"snippets":[dict(locator="specifications line 1",excerpt="Operating Angle: 360° continuous rotation")]},
            {"selected":"型号 A 180°"}))

    def test_repeated_lookup_reuses_cache_without_promoting_an_unbound_sku(self):
        first=lookup(self.store,setup())[1]
        calls=list(self.calls)
        second=lookup(self.store,setup())[1]
        self.assertEqual(first["leads"][0]["model"],second["leads"][0]["model"])
        self.assertEqual(calls,self.calls)
        self.assertFalse(second["documents"])

    def test_lookup_cannot_leave_platform_or_consume_remaining_allowance(self):
        for text in ("只查京东","仅在淘宝","不要访问外网"):
            _,result=lookup(self.store,setup(),ctx=dict(requests=[text]))
            self.assertFalse(result["leads"])
        self.assertEqual(self.calls,[])
        _,result=lookup(self.store,setup(),ctx=dict(source_budget=4))
        self.assertEqual(self.calls,[FAMILY,OTHER])
        self.assertFalse(result["leads"])

    def test_exact_sku_and_variant_disagreement(self):
        for code,href,angle in (("SER0043",OTHER,False),("SER0006",URL,True)):
            item=deepcopy(TABLE)
            item["sections"][0]["lines"].append("厂家料号："+code)
            field=dict(name="厂家料号",quote="厂家料号："+code,source="参数表第16行",
                       value=code,unit="",variant=TABLE["selected"])
            self.pages["https://www.dfrobot.com/search-"+code.lower()+".html"]=page(code.lower(),FIRST if angle else SECOND)
            study,result=lookup(self.store,setup(),table=item,fields=[field])
            doc=result["documents"][0]
            self.assertEqual(doc["url"],href)
            self.assertEqual(doc["matched"],angle)
            self.assertEqual(bool(doc["fields"]),angle)
            self.assertFalse(result["leads"])
            if not angle:
                self.assertIn("360°",doc["variant_conflict"])

    def test_family_on_a_technical_row_still_does_not_identify_one_variant(self):
        detail=dict(selected=TABLE["selected"],options=TABLE["options"],fields=[dict(name="产品型号",value="DF9GMS",
                     variant=TABLE["selected"],quote="产品型号：DF9GMS",source="参数表第1行")])
        self.assertEqual(sources.identity(detail),"")
        self.assertEqual(sources.model_hint(detail),"DF9GMS")
        self.assertEqual(sources.identity(dict(detail,options=[TABLE["selected"],"DF9GMSX 180°"])),"DF9GMS")

    def test_wrong_brand_unknown_catalog_and_untrusted_prefix(self):
        with self.assertRaises(ValueError):
            m2_research.search(m2_resources.library(),"motor",publisher="https://bad.invalid")
        self.assertFalse(self.calls)
        for prefix,brand in (("DF9GMS","Unknown"),("TOKEN53","DFROBOT"),("phone123456789","DFROBOT"),
                             ("V12","DFROBOT"),("usb","DFROBOT"),("9g","DFROBOT")):
            item=deepcopy(TABLE)
            item["options"]=[s.replace("DF9GMS",prefix) for s in item["options"]]
            item["selected"]=item["options"][0]
            item["title"]=brand+" "+item["selected"]
            event=observation(item)
            capture=m2_study.Capture(setup(),NEED,"screen1")
            capture.accept(dict(stage="variant",options=item["options"],group="规格",previous=[]),
                           dict(index=0,reason="核对规格"))
            capture.accept(event,answer())
            detail=capture.result["detail"]
            if prefix in ("TOKEN53","phone123456789"):
                self.assertNotIn("section",detail)
            else:
                self.assertEqual(detail["section"]["rows"],15)
            self.assertEqual(sources.model_hint(detail),"",prefix)
        self.assertFalse(self.calls)

    def test_inferred_prefix_stays_in_named_catalog_on_miss(self):
        self.pages[FAMILY]=page("df9gms")
        _,result=lookup(self.store,setup())
        self.assertFalse(result["leads"])
        self.web.assert_not_called()
        self.assertEqual(self.calls,[FAMILY])

    def test_publisher_query_cannot_reuse_broader_results_or_seed_broader_cache(self):
        root=m2_resources.library()
        with patch.object(m2_sources,"search_all",return_value=([{"url":URL,"publisher":"DFRobot"}],[])) as search:
            for term,order in (("motor",[None,"DFRobot"]),("encoder",["DFRobot",None])):
                for site in order:
                    self.assertFalse(m2_research.search(root,term,publisher=site)["cached"])
                    self.assertEqual(search.call_args.kwargs.get("only"),site)
                for site in order:
                    self.assertTrue(m2_research.search(root,term,publisher=site)["cached"])
            self.assertEqual(search.call_count,4)
