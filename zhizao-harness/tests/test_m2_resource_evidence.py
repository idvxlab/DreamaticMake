"""Operator summaries, provenance and method evidence. All projects are temporary."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from zhizao import m1, m2_loop, m2_resources as resources
from zhizao.m1_store import Store


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name)/"project")
        self.work = {"requests":["设计可打印的零件，比较方案，在淘宝采购，验证装配孔位"],
                     "revision":0, "metrics":{}, "trace":[], "observations":[]}
        resources.prepare(self.work, {})

    def methods(self, report):
        return {m["id"]:m for m in resources.evaluate_methods(self.work, report)}

    def test_chinese_dependent_intents_and_audit_trail(self):
        for query in ("两只齿轮咬合后能顺畅转一圈吗", "旋转时会碰撞吗", "摆动的时候会卡住吗"):
            hits = resources.discover(query)
            self.assertTrue({"measure","check"} <= {t["name"] for t in hits["tools"]})
            self.assertTrue({"assembly","verification"} <= {m["id"] for m in hits["methods"]})
        required = ("discover method knowledge research_cache web_search web_read market_search "
                    "market_read search read document remember compare assets asset fetch_step "
                    "model_asset select measure check trial shape_exchange").split()
        self.assertTrue(set(required).issubset(resources.CATALOG))
        self.assertEqual(set(resources.CATALOG), set(resources._LABELS))
        resources.invoke(self.store,self.work,"method",{"id":"assembly"})
        trace = self.work["tool_history"][-1]
        resources.prepare(self.work,{})
        method = self.methods({})["assembly"]
        self.assertEqual(method["source"],"agent")
        self.assertEqual(set(method["sources"]),{"agent","automatic"})
        self.assertEqual(trace["id"],method["receipt"])
        self.assertEqual(trace["method_id"],"assembly")
        self.assertEqual(method["status"],"missing")
        self.work["tool_start"]=1
        self.assertEqual(self.methods({})["assembly"]["source"],"inherited")
        manual = resources.standalone(self.store,"method",{"id":"assembly"},0)
        self.assertEqual(manual["receipt"]["origin"],"standalone")

    def test_origin_is_explicit_and_public_summary_does_not_echo_errors(self):
        session = SimpleNamespace(store=self.store,save=lambda _:None)
        call = {"calls":[{"name":"market_search","arguments":json.dumps({"query":"涂料","platform":"Taobao"})}]}
        with patch("zhizao.m2_discovery._probe",return_value={"status":"no_results"}):
            m2_loop.tools(session,{"work":self.work},call,step="任意批处理文案")
            m2_loop.tools(session,{"work":self.work},call)
        self.assertEqual([t["origin"] for t in self.work["tool_history"]],["batch","agent"])
        self.assertTrue(all(t["summary"]["kind"]=="empty" for t in self.work["tool_history"]))
        private = "LOCAL_ACCOUNT_SECRET_FOR_TEST"
        with patch.object(resources,"_run",side_effect=OSError(private)):
            resources.invoke(self.store,self.work,"asset",{"id":"a"*64})
        self.assertNotIn(private,json.dumps(self.work["tool_history"][-1]))
        resources.invoke(self.store,self.work,"research_cache",{"query":private})
        self.assertNotIn(private,json.dumps(self.work["tool_history"][-1]))
        for name in resources.CATALOG:
            summary = resources._summary(name,{"error":private},{"code":private})
            self.assertEqual(summary["tone"],"fail")
            self.assertNotIn(private,str(summary))
            self.assertTrue(summary["title"] and summary["boundary"])
        self.work["offline"]=True
        resources.invoke(self.store,self.work,"web_search",{"query":"公开资料"})
        self.assertEqual(self.work["tool_history"][-1]["summary"]["kind"],"policy")

    def test_checks_and_evidence_require_scoped_nonempty_records(self):
        report={"requirements":["一条需求"],"measurements":{"value":1},
                "interfaces":{"jig":{"evidence":["仅标题"]}},
                "checks":[{"id":"mate/x","status":"pass"},{"id":"mate/y","status":"fail"},
                          {"id":"pending-2","name":"打印件的电压","status":"pending"}]}
        rows = self.methods(report)
        self.assertEqual(len(rows),7)
        self.assertEqual({k for k,r in rows.items() if r["status"]=="failed"},{"assembly","verification"})
        self.assertEqual(sum(r["status"]=="missing" for r in rows.values()),5)
        report["checks"]=[{"id":"system/wall/p","status":"pass","parts":["p"]},
                          {"id":"system/slice/p","status":"pending","parts":["p"]}]
        self.assertEqual(self.methods(report)["dfm"]["status"],"partial")
        report["checks"][1]["status"]="fail"
        self.assertEqual(self.methods(report)["dfm"]["status"],"failed")
        report["checks"][1]["status"]="pass"
        self.assertEqual(self.methods(report)["dfm"]["status"],"observed")
        report["interfaces"]["jig"].update(document="v1", evidence=[{"locator":"data-3","values":[8]}])
        self.assertEqual(self.methods(report)["sourcing"]["status"],"observed")

    def test_deferred_market_search_has_no_new_site_visit_and_preserves_previous_receipt(self):
        with patch("zhizao.m2_discovery._probe",return_value={"status":"site_challenge"}) as probe:
            resources.invoke(self.store,self.work,"market_search",{"query":"尼龙板"})
            resources.invoke(self.store,self.work,"market_search",{"query":"泡棉胶"})
        original, deferred = self.work["tool_history"]
        self.assertEqual(probe.call_count,1)
        self.assertEqual(probe.call_args.args[0]["platform"],"Taobao")
        self.assertNotIn("deferred",original)
        self.assertEqual(original["summary"]["kind"],"interaction")
        self.assertTrue(deferred["deferred"])
        self.assertEqual(deferred["blocked_by"],original["id"])
        self.assertEqual(deferred["summary"]["kind"],"deferred")
        self.assertIn("本次未访问",deferred["summary"]["detail"])
        self.assertNotIn("observed_at",deferred)
        saved=json.loads((self.store.meta/"operations"/(deferred["id"]+".json")).read_bytes())
        self.assertEqual(saved["trace"]["blocked_by"],original["id"])

    def test_comparison_rejects_unknown_duplicates_stale_and_previous_turn(self):
        a = {"version":"a"*64,"status":"pass","freshness":"fresh","checks":[{"status":"pass"}]}
        b = {**a,"version":"b"*64,"status":"fail","checks":[{"status":"fail"}]}
        receipt = {"name":"compare","status":"ok","comparison":[a,b]}
        self.work["tool_history"]=[receipt]
        self.assertEqual(self.methods({})["alternatives"]["status"],"observed")
        self.work["tool_start"]=1
        self.assertEqual(self.methods({})["alternatives"]["status"],"missing")
        self.work["tool_start"]=0
        for altered in (a,{**b,"freshness":"stale"},{**b,"superseded":True},
                        {**b,"checks":[]},{**b,"checks":[{"status":"unknown"}]}):
            receipt["comparison"]=[a,altered]
            self.assertEqual(self.methods({})["alternatives"]["status"],"partial")
        receipt["comparison"]=[{**a,"status":"unknown","checks":[{"status":"unknown"}]}]
        self.assertEqual(self.methods({})["alternatives"]["status"],"missing")

    def test_current_draft_is_checked_previous_draft_is_separate_and_tamper_invalidates(self):
        decisions = iter([{"action":"build","message":"试件","title":"版本检查","rules":[],
                           "parts":[{"id":"body","name":"试件","offset":[0,0,0],"color":"#346672",
                                     "code":"result=cq.Workplane('XY').box(9,8,7)"}]},
                          {"action":"clarify","message":"需核对安装基准"}])
        reply = m1.execute(self.store.base,"ask","设计一个机械试件，检查尺寸",
                           planner=lambda _: (next(decisions),{}))
        self.assertEqual(reply["status"], "waiting",str(reply)[:400])
        self.assertEqual(reply["research"]["evidence_scope"],"draft")
        self.assertEqual(reply["revision"],0)
        self.assertEqual(reply["research"]["evidence_revision"],1)
        rows = {r["id"]:r for r in reply["research"]["methods"]}
        self.assertEqual(rows["parametric"]["status"],"observed")
        state = self.store.read()
        self.assertEqual(state["last_run"]["evidence_scope"],"draft")
        inherited = deepcopy(state)
        inherited["work"]["reference"] = inherited["work"].pop("ready")
        previous = m2_loop.project_state(self.store,inherited,{})["research"]
        self.assertEqual(previous["evidence_scope"],"previous_draft")
        self.assertTrue(previous["reference_methods"])
        self.assertFalse(any(r["status"]=="observed" for r in previous["methods"]))
        path = self.store.meta/"staging"/state["work"]["ready"]["id"]/"engineering.json"
        path.write_text("{}",encoding="utf-8")
        stale = m1.execute(self.store.base,"status")["research"]
        self.assertEqual(stale["evidence_scope"],"invalidated")
        self.assertFalse(any(r["status"]=="observed" for r in stale["methods"]))
        self.assertEqual(m2_loop.record(self.work,{"revision":1})["evidence_scope"],"published")


if __name__ == "__main__":
    unittest.main()
