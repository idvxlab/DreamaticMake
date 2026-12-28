"""A local, signed comparison can outlive an offer, never its sources or exact SKU."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import test_m2_build_recheck as build
from zhizao import m1_integration, m2_browser, m2_discovery, m2_leads, m2_order, m2_packs
from zhizao import m2_purchase, m2_research, m2_resources, m2_study, m2_study_sources, m6_workshop


@contextmanager
def at(instant):
    with patch.object(m2_purchase,"datetime",wraps=datetime) as purchase, \
            patch.object(m2_study,"datetime",wraps=datetime) as study, \
            patch.object(m2_leads,"time",wraps=m2_leads.time) as timer:
        purchase.now.return_value=study.now.return_value=instant
        timer.time.return_value=instant.timestamp()
        yield


class Freshness(TestCase):
    def setUp(self):
        self.t=t=build.BuildReview()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.store=t.case.store
        t.source()
        self.start=datetime.fromisoformat(t.study["observed_at"])
        self.record=t.record
        self.record["items"][0]["urls"]=[t.study["choices"][0]["url"]]
        self.proof=next(iter(self.record["study_sources"].values()))

    def sheet(self,record=None):
        state=dict(revision=4,purchase=dict(record or self.record,revision=4))
        return m2_purchase.view(self.store,state,self.t.report)[1]

    def test_price_expires_but_same_variant_can_drive_rebuild_for_one_day(self):
        with at(self.start+timedelta(hours=2)):
            sheet=self.sheet()
            row=sheet["items"][0]
            self.assertTrue(row["channels"][0]["stale"])
            self.assertTrue(all(c["stale"] for c in row["channels"][0]["candidates"]))
            self.assertEqual(datetime.fromisoformat(sheet["next_expiry"]),self.start+timedelta(days=1))
            study=row["study"]
            self.assertTrue(study["verified"])
            self.assertTrue(study["offer_stale"])
            self.assertIn("仅作工程参考",study["review"]["summary"])
            self.assertIn("重新查看款式、包装、价格和库存",study["review"]["next"])
            self.assertFalse(m2_study.remaining(sheet))
            self.assertFalse(m2_study.resumable(study))
            self.assertFalse(m2_study_sources.resolve(self.store,self.proof)["documents"])
            self.assertTrue(m2_study_sources.resolve(self.store,self.proof,study=study)["documents"])
            self.assertEqual(self.t.recheck()["status"],"verified")
            self.assertEqual(m1_integration.sizing(self.t.work)["main"]["dimensions"]["length"]["mm"],32)
            buy=m6_workshop._buy(self.t.work,3,self.t.report)[0]
            self.assertEqual(buy["status"],"verified")
            self.assertTrue(buy["offer_stale"])
            self.assertEqual(buy["supply_status"],"expired")
            self.assertEqual(buy["platforms"],[])
            self.assertIn("重查链接",buy["decision"])
            self.assertIsNone(buy["pack_count"])
            self.assertIsNone(buy["unit_price_cny"])
            detail=dict(study["choices"][0]["detail"],selected="5件装",options=["5件装"])
            self.assertIsNone(m2_packs.estimate("8件",detail))
            self.assertEqual(m2_packs.estimate("8件",dict(detail,offer_stale=False))["pack_count"],2)
        self.t.case.fetch.assert_not_called()

    def test_complete_study_expires_and_incomplete_never_resumes_expired_urls(self):
        with at(self.start+timedelta(hours=1)):
            row=self.sheet(dict(self.record,receipts=self.record["receipts"][:1]))["items"][0]
            self.assertTrue(row["study"]["screen_stale"])
            self.assertFalse(m2_study.resumable(row["study"]))
        with at(self.start+timedelta(hours=24)):
            sheet=self.sheet()
            self.assertEqual(m2_study.remaining(sheet),[1])
            self.assertFalse(sheet["items"][0]["study"]["verified"])
            self.assertNotIn("main",m1_integration.sizing(self.t.work))
            self.assertEqual(self.t.recheck()["status"],"pending")

    def test_stale_document_missing_receipt_and_explicit_refresh_are_not_authority(self):
        with at(self.start+timedelta(hours=1)):
            self.assertFalse(self.sheet(dict(self.record,study_sources={}))["items"][0]["study"]["verified"])
            with patch.object(m2_research,"freshness",return_value="stale"):
                stale=self.sheet()["items"][0]["study"]
                self.assertFalse(stale["verified"])
                self.assertNotIn("dimensions",stale["choices"][0]["review"])
            due={m2_purchase._binding(self.t.item):["Taobao"]}
            old=self.sheet(dict(self.record,refresh_due=due))["items"][0]["study"]
            self.assertEqual(old["stage"],"historical")
            self.assertFalse(old["verified"])
            self.assertFalse(m2_study_sources.resolve(self.store,self.proof,study=old)["documents"])

    def test_unchanged_listing_hash_cannot_cover_a_new_sku_or_a_failed_refresh(self):
        older=self.record["receipts"][-1]
        raw=m2_purchase._proof(self.store,*older,3)
        updated=deepcopy(raw["study"])
        updated["detail"].update(selected="另一种接头",options=["另一种接头"])
        browser=SimpleNamespace(modes={"Taobao":"cua"},study=SimpleNamespace(attach=lambda data:dict(data,study=updated)))
        with patch.object(m2_browser,"current",return_value=browser), \
                patch.object(m2_discovery,"market",return_value={"status":"ok","results":raw["results"]}):
            other=m2_resources.invoke(self.store,dict(self.t.work,offline=False),"market_read",
                                      dict(url=raw["url"],refresh=True))
        self.assertEqual(raw["version"],other["version"])
        with at(self.start+timedelta(hours=1)):
            changed=m2_purchase._proof(self.store,*older,3)
            self.assertTrue(changed["stale"])
            self.assertFalse(changed.get("study_reference"))
            self.assertFalse(self.sheet()["items"][0]["study"]["verified"])

    def test_failed_refresh_revokes_the_old_comparison_even_when_offer_aged(self):
        data=m2_purchase._proof(self.store,*self.record["receipts"][-1],3)
        with patch.object(m2_discovery,"market",return_value=dict(status="blocked",reason="site_challenge",results=[])):
            m2_resources.invoke(self.store,dict(self.t.work,offline=False),"market_read",
                                dict(url=data["url"],refresh=True))
        with at(self.start+timedelta(hours=1)):
            self.assertFalse(self.sheet()["items"][0]["study"]["verified"])
            self.assertEqual(self.t.recheck()["status"],"pending")

    def test_fourteen_slow_rows_do_not_requeue_the_first_completed_comparisons(self):
        record=dict(self.record,items=[],receipts=[],study_sources={})
        # Each line takes 7 minutes, close to the local timing log. The
        # queries and listing body are deliberately reused by different rows.
        for n in range(14):
            item=dict(self.t.item,part=f"unit{n}",urls=list(self.record["items"][0]["urls"]))
            record["items"].append(item)
            work=dict(self.t.work,offline=False,tool_history=[],source_items=[item])
            stamp=self.start+timedelta(minutes=7*(n+1))
            for pair in self.record["receipts"]:
                source=m2_purchase._proof(self.store,*pair,3)
                raw=dict(source["study"],screen="row"+str(n),binding=m2_study.binding(item))
                browser=SimpleNamespace(modes={"Taobao":"cua"},study=SimpleNamespace(
                    attach=lambda data:dict(data,study=raw)))
                with at(stamp),patch.object(m2_browser,"current",return_value=browser), \
                        patch.object(m2_discovery,"market",return_value=dict(status="ok",results=source["results"])):
                    hit=m2_resources.invoke(self.store,work,source["tool"],dict(source["request"],refresh=True)
                        if source["tool"]=="market_search" else dict(url=source["url"],refresh=True))
                    self.assertNotIn("error",hit)
                trace=work["tool_history"][-1]
                record["receipts"].append([trace["id"],trace["result_sha256"]])
        with at(stamp+timedelta(minutes=1)):
            sheet=self.sheet(record)
            summary=m2_study.progress(sheet,{})
            self.assertEqual((summary["read"],summary["remaining"],summary["verified"]),(14,0,0))
            self.assertEqual(summary["unresolved"],14)
            self.assertFalse(m2_order.pending(sheet))
            self.assertTrue(sheet["items"][0]["channels"][0]["stale"])
            self.assertFalse(sheet["items"][-1]["channels"][0].get("stale"))
