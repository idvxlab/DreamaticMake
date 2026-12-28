"""Generic research through the same registry as the agent. All network and shop replies are fixtures."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch

from zhizao import m1, m2_discovery as search, m2_leads, m2_public, m2_resources as resources
from zhizao.m1_store import Store


DOC = "https://maker.example.org/catalog/manual"
ITEM = "https://item.jd.com/123456789012.html"
RESULTS = f"""<h3 class="ad"><a href="https://ad.example.com">广告</a></h3>
<h3 class="res-title article"><a data-mdurl="{DOC}" href="https://www.so.com/link?opaque">
<em>未预设的</em> 链轮规格</a></h3>
<h3 class="res-title"><a data-mdurl="{DOC}">duplicate</a></h3>
<h3 class="res-title"><a data-mdurl="{ITEM}">shop</a></h3>
<h3 class="res-title"><a data-mdurl="https://127.0.0.1/internal">local</a></h3>""".encode()


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name)/"one")
        self.work = {"revision":0,"readonly":True}

    def call(self, name, **args):
        return resources.invoke(self.store, self.work, name, args)

    def test_prompt_and_catalog(self):
        work = {"requests":["帮我上京东搜个能用的"]}
        resources.prepare(work,{})
        self.assertTrue({"market_search","market_read","web_read","web_search","research_cache"}
                        <= resources.prompt(work)["tools"].keys())
        found = resources.discover("淘宝 京东 商品搜索 marketplace")
        self.assertIn("market_search", {t["name"] for t in found["tools"]})
        blocked = self.call("read",url="https://search.jd.com/Search?keyword=gear")
        self.assertIn("market_search",blocked["notice"])

    @patch.object(search, "_search_bytes", return_value=RESULTS)
    def test_general_search_and_project_isolation(self, provider):
        result = self.call("web_search",query="非标 链轮 M3×8")
        self.assertEqual([{"url":DOC,"title":"未预设的 链轮规格","kind":"lead"}],result["results"])
        self.assertFalse(result["cached"])
        self.assertTrue(self.call("web_search",query="非标    链轮 M3×8")["cached"])
        self.assertEqual(1, provider.call_count)
        self.assertFalse(self.call("web_search",query="非标 链轮 M3×8",refresh=True)["cached"])
        self.assertEqual(2, provider.call_count)
        self.work["offline"]=True
        cached = self.call("research_cache",query="链轮")
        self.assertEqual(result["version"], cached["results"][0]["version"])
        self.assertEqual(result["results"],self.call("research_cache",version=result["version"])["results"])
        other = Store(self.store.base.parent/"two")
        self.assertFalse(m2_leads.lookup(other)["results"])
        with self.assertRaises(ValueError):
            m2_leads.lookup(other,version=result["version"])
        for name, args in (("web_search",{"query":"abc"}),("market_search",{"query":"abc"}),
                           ("web_read",{"url":DOC}),("market_read",{"url":ITEM})):
            self.assertIn("禁止联网",self.call(name,**args)["error"])
        self.assertEqual(2,provider.call_count)

    @patch.object(search, "_search_bytes")
    def test_fallback_and_incomplete_results(self, provider):
        rss = f"<rss><channel><item><link>{DOC}</link><title>chain</title></item></channel></rss>".encode()
        provider.side_effect = [TimeoutError(),rss]
        r = self.call("web_search",query="small sprocket")
        self.assertEqual("bing",r["engine"])
        self.assertEqual(DOC,r["results"][0]["url"])
        provider.side_effect = [b'<!DOCTYPE test><rss/>', b"<html>challenge</html>"]
        self.assertEqual("unavailable",self.call("web_search",query="other sprocket")["status"])
        self.assertIn("error",self.call("web_search",query="x",engine="not_a_provider"))
        self.assertIn("error",self.call("web_search",query="user@example.org"))
        self.assertIn("error",self.call("market_search",query="token:abc"))
        self.assertIn("error",self.call("market_search",query="型号",platform="other"))
        self.assertEqual(4,provider.call_count)

    @patch.object(m2_public,"fetch")
    def test_page_replay_freshness_and_failed_refresh(self, fetch):
        fetch.side_effect = [(DOC,"text/plain",b"model A"), (DOC,"text/plain",b"model B"), TimeoutError()]
        a = self.call("web_read",url=DOC)
        self.assertEqual("unverified_public_text", a["scope"])
        self.assertNotIn("fields",a)
        self.assertTrue(self.call("web_read",url=DOC,page=0)["cached"])
        with patch.object(time,"time",return_value=time.time()+90000):
            self.assertTrue(self.call("research_cache",version=a["version"])["stale"])
        b = self.call("web_read",url=DOC,refresh=True)
        self.assertNotEqual(a["version"],b["version"])
        self.assertTrue(self.call("research_cache",version=a["version"])["stale"])
        self.assertFalse(self.call("research_cache",version=b["version"])["stale"])
        self.assertEqual("unavailable", self.call("web_read",url=DOC,refresh=True)["status"])
        self.assertTrue(self.call("research_cache",version=b["version"])["stale"])
        self.assertEqual("model A",self.call("research_cache",version=a["version"])["text"])
        self.assertIn("error",self.call("document",version=a["version"]))

    @patch.object(search,"_probe")
    def test_jd_default_loose_query_only_safe_product_metadata(self, probe):
        probe.return_value={"status":"results_observed","candidates":[
            {"url":ITEM+"?tracking=private","title":"微型仪表用齿轮","options":["12 齿","16 齿"],
             "selectedSkuVerified":True,"account":"private"},
            {"url":"https://evil.example.com/","title":"not a product"},
            {"url":"https://item.taobao.com/item.htm?id=99","title":"other platform"}]}
        r = self.call("market_search",query="小模数 减速机构")
        self.assertEqual("JD",r["platform"])
        probe.assert_called_once_with({"platform":"JD","query":"小模数 减速机构","discovery":True})
        self.assertEqual([ITEM],[item["url"] for item in r["results"]])
        self.assertFalse(r["results"][0]["selectedSkuVerified"])
        self.assertEqual("微型仪表用齿轮",self.work["tool_history"][-1]["leads"][0]["title"])
        self.assertTrue(self.call("market_search",query="小模数 减速机构",platform="京东")["cached"])
        r = self.call("market_read",url=ITEM+"?tracking=private")
        self.assertEqual(ITEM,probe.call_args.args[0]["url"])
        self.assertEqual(["12 齿","16 齿"],r["results"][0]["options"])
        self.assertEqual("use_marketplace_browser", self.call("web_read",url=ITEM)["reason"])
        self.assertIn("error",self.call("market_read",url="https://item.jd.com.evil.com/31.html"))
        self.assertEqual("blocked",self.call("web_read",url=DOC+"?token=private")["status"])
        for p in (self.store.meta/"operations").glob("*.json"):
            self.assertNotIn("private",p.read_text(encoding="utf8"))
        self.assertEqual(2,probe.call_count)
        with patch.object(time,"time",return_value=time.time()+901):
            self.assertFalse(self.call("market_read",url=ITEM)["cached"])

    @patch.object(search,"_probe",return_value={"status":"results_observed",
                  "candidates":[{"title":"测试候选","url":ITEM}]})
    def test_jd_search_driver_separates_old_cache_and_receipts(self, probe):
        with patch.dict("os.environ",{"ZHIZAO_JD_MODE":"direct"}):
            direct = self.call("market_search",query="齿轮")
            self.assertEqual("direct",direct["driver"])
        with patch.dict("os.environ",{"ZHIZAO_JD_MODE":""}):
            visual = self.call("market_search",query="齿轮")
            self.assertFalse(visual["cached"])
            self.assertEqual("cua",visual["driver"])
            self.assertNotEqual(direct["version"],visual["version"])
            self.assertTrue(self.call("market_search",query="齿轮")["cached"])
            self.assertEqual("cua",self.work["tool_history"][-1]["driver"])
        self.assertEqual(2,probe.call_count)

    @patch.object(search,"_probe",return_value={"status":"results_observed",
                  "candidates":[{"title":"测试候选","url":"https://item.taobao.com/item.htm?id=88"}]})
    def test_taobao_driver_cache_ignores_jd_setting(self, probe):
        with patch.dict("os.environ",{"ZHIZAO_TAOBAO_MODE":"direct"}):
            direct = self.call("market_search",query="衬套",platform="淘宝")
            self.assertEqual("direct",direct["driver"])
        with patch.dict("os.environ",{"ZHIZAO_TAOBAO_MODE":"", "ZHIZAO_JD_MODE":"direct"}):
            visual = self.call("market_search",query="衬套",platform="Taobao")
            self.assertEqual("cua",visual["driver"])
            self.assertFalse(visual["cached"])
            self.assertNotEqual(direct["version"],visual["version"])
            with patch.dict("os.environ",{"ZHIZAO_JD_MODE":"cua"}):
                self.assertTrue(self.call("market_search",query="衬套",platform="淘宝")["cached"])
                self.assertEqual("cua",self.work["tool_history"][-1]["driver"])
        self.assertEqual(2,probe.call_count)

    @patch.object(search,"_probe",return_value={"status":"site_challenge","candidates":[]})
    def test_gate_blocks_only_same_platform_this_run(self, probe):
        r = self.call("market_search",query="无刷风机")
        self.assertEqual("blocked",r["status"])
        self.assertEqual("site_challenge",self.work["tool_history"][-1]["reason"])
        self.assertEqual("blocked",self.call("market_read",url=ITEM,refresh=True)["status"])
        self.assertEqual("blocked",self.call("market_search",query="换个词")["status"])
        self.assertEqual(1,probe.call_count)
        self.call("market_search",query="齿轮",platform="Taobao")
        self.assertEqual(2,probe.call_count)
        self.assertFalse(self.call("research_cache")["results"])
        self.work["tool_start"]=len(self.work["tool_history"])
        self.call("market_search",query="无刷风机")
        self.assertEqual(3,probe.call_count)

    def test_concurrent_late_result_is_not_the_head(self):
        started,release=Event(),Event()
        def fetch(url):
            if not started.is_set():
                started.set()
                release.wait(3)
                return url,"text/plain",b"late"
            return url,"text/plain",b"new"
        with patch.object(m2_public,"fetch",side_effect=fetch),ThreadPoolExecutor(1) as pool:
            task=pool.submit(m2_leads.run,self.store,{},"web_read",{"url":DOC})
            self.assertTrue(started.wait(2))
            self.call("web_read",url=DOC,refresh=True)
            release.set()
            self.assertTrue(task.result()["stale"])
            self.assertEqual("new",self.call("web_read",url=DOC)["text"])

    @patch.object(search,"_probe",return_value={"status":"sign_in_requested"})
    def test_read_only_request_beside_existing_project(self, probe):
        def wait(payload):
            return {"action":"clarify","message":"待确认"},{}
        m1.execute(self.store.base,"ask","制作底板",planner=wait)
        def decide(payload):
            if not payload["tool_history"]:
                return {"action":"tools","calls":[{"name":"market_search","arguments":json.dumps(
                    {"query":"直线轴套"})}],"message":"查询京东"},{}
            return {"action":"answer","message":"京东需要登录"},{}
        result=m1.execute(self.store.base,"ask","只查京东的直线轴套",planner=decide)
        self.assertEqual(0,result["revision"])
        self.assertEqual("waiting",result["work"]["status"])
        self.assertEqual("sign_in_requested",result["research"]["tools"][-1]["reason"])
        self.assertFalse(self.store.read()["work"].get("tool_history"))
        self.assertEqual(1,probe.call_count)


if __name__ == "__main__":
    unittest.main()
