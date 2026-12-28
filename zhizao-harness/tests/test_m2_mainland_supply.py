"""A verified technical fit, a recorded mainland listing and a delivery promise differ."""
import csv
from copy import deepcopy
from io import StringIO
from unittest import TestCase
import test_m2_fit as fixture
import test_m6_workshop as workshop
from zhizao import m2_supply, m6_trial, m6_workshop


class MainlandSupply(TestCase):
    def setUp(self):
        case=workshop.Workshop()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.case=case
        study=case.order()
        detail=study["choices"][0]["detail"]
        study.update(platform="Taobao",version="b"*64,observed_at=detail["observed_at"])
        study["choices"][0]["url"]=fixture.URL
        case.work["sourcing"]["part:key"]["attempts"].append(dict(platform="JD",status="not_searched"))
        self.study=study

    def test_only_the_matching_platform_is_projected(self):
        text,data=self.case.build()
        row=data["buy"][0]
        self.assertEqual(row["platforms"],["淘宝"])
        self.assertEqual(row["supply_status"],"domestic_listing")
        summary=self.case.report["workshop"]["supply"]
        self.assertEqual((summary["matched_listings"],summary["availability"]),(1,"unknown"))
        self.assertIn("库存、价格和配送待核",text)
        self.assertNotIn(fixture.URL,text)
        self.assertEqual(self.bill(row)["款式或型号"],"NO 预接线")
        self.assertEqual(self.bill(row)["渠道"],"淘宝")

    @staticmethod
    def bill(row):
        return next(csv.DictReader(StringIO(m6_trial._bill([row]).decode("utf-8-sig"))))

    def test_unverified_sources_cannot_supply_a_channel_variant_or_package(self):
        for change in ("merchant","other_site","foreign","search","missing","sku","channel","stale","revision","receipt"):
            with self.subTest(change=change):
                work=deepcopy(self.case.work)
                study=work["sourcing"]["part:key"]["study"]
                choice=study["choices"][0]
                if change=="merchant":choice["url"]="https://item.taobao.com.example.org/item.htm?id=314"
                if change=="other_site":choice["url"]="https://item.jd.com/314.html"
                if change=="foreign":choice["url"]="https://www.amazon.com/dp/B000TEST00"
                if change=="search":choice["url"]="https://s.taobao.com/search?q=开关"
                if change=="missing":study.pop("version")
                if change=="sku":choice["detail"]["sku_review"]={"status":"unconfirmed"}
                if change=="channel":work["requests"]=["只查京东"]
                if change=="stale":study["offer_stale"]=True
                if change=="revision":study["revision"]=1
                if change=="receipt":study["order"]="another"
                row=m6_workshop._buy(work,2,self.case.report)[0]
                self.assertEqual(row["platforms"],[])
                self.assertEqual(m2_supply.summarize([row])["needs_check"],1)
                self.assertIsNone(row["pack_count"])
                cells=self.bill(row)
                self.assertEqual([cells[k] for k in ("渠道","款式或型号","包装数")],["待核实","待核对","待核对"])

    def test_self_supplied_item_is_not_a_missing_offer(self):
        own={"status":"self_supplied","supply_status":"self_supplied"}
        missing={"status":"verified","supply_status":"design_reference"}
        self.assertEqual(m2_supply.summarize([own])["availability"],"not_required")
        summary=m2_supply.summarize([own,missing])
        self.assertEqual((summary["self_supplied"],summary["needs_check"],summary["matched_listings"]),(1,1,0))

    def test_technical_fit_cannot_upgrade_reference_pages(self):
        for url,expected in ((fixture.URL,"conditional"),("https://detail.tmall.com/item.htm?id=314","conditional"),
                ("https://item.jd.com/123.html","conditional"),("https://item.jd.com/123.html?x=1","hold"),
                ("https://www.amazon.com/dp/B000TEST00","hold"),("https://example.org/drawing.pdf","hold")):
            with self.subTest(url=url):
                result=fixture.review(fixture.context(fixture.MEASURED),dict(fixture.CHOICE,url=url))
                stages=result["review"]["decision"]["stages"]
                self.assertEqual(stages["design"]["status"],"continue")
                self.assertEqual(stages["purchase"]["status"],expected)
                self.assertNotIn("可下单",stages["purchase"]["reason"])
