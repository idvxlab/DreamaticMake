"""A marketplace change is explicit, scoped to one bill and isolated from old evidence."""
import os
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from zhizao import m1, m2_browser, m2_discovery, m2_leads, m2_order, m2_resources, m2_sourcing, m2_study_sources
from zhizao.m1_store import Store


class MarketSwitch(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store=Store(Path(temp.name)/"joint")
        self.calls=[]
        for guard in (patch.object(m2_discovery,"_probe",side_effect=self.probe),
                      patch.object(m2_browser,"_start",side_effect=AssertionError("unexpected browser")),
                      patch.object(m2_study_sources,"research",return_value={})):
            guard.start()
            self.addCleanup(guard.stop)

    def probe(self,row):
        """Only the marketplace I/O and vision observations are simulated."""
        site=row["platform"]
        self.calls.append((site,row["query"],row.get("url")))
        study=m2_browser.current().study
        url={"Taobao":"https://item.taobao.com/item.htm?id=5728","JD":"https://item.jd.com/1849.html"}[site]
        card=dict(url=url,title=site+" 配件")
        if study:
            if "url" not in row:
                study.accept(dict(stage="screen",cards=[card],images=[]),
                             dict(choices=[dict(index=0,reason="核对安装尺寸")],rejected=[]))
            else:
                self.assertEqual(row["url"],url)
                variant=site+" 标准款"
                study.accept(dict(stage="detail",url=url,selected=variant,options=[variant],parameters=[],images=[]),
                             dict(verdict="unknown",reason="待核对孔径",fields=[],unknown=["孔径"],impact=[]))
        return dict(status="results_observed",candidates=[card])

    def bill(self,offline=False):
        items=[dict(part=part,name=name,line=0,quantity="1 件",detail="核对实际装配尺寸",urls=[],specified="",
                    specs=[dict(basis="design",value=value)])
               for part,name,value in (("shaft","联轴器","内径3mm"),("tube","软管","内径4mm"))]
        steps=iter(("source","clarify"))
        def planner(_):
            action=next(steps)
            rows=list(items)
            if action=="clarify" and not offline:
                rows[1]=dict(items[1],urls=["https://item.taobao.com/item.htm?id=5728"])
            message="拟选旧款 TB-5728，待核对配合" if action=="clarify" and not offline else "核对配合"
            return dict(action=action,purchases=rows,message=message),{}
        text="离线列备料，不联网" if offline else "只在淘宝搜索，先不要选型"
        result=m1.execute(self.store.base,"ask",text,planner=planner)
        self.assertEqual(self.store.read()["purchase"]["offline"],offline)
        self.calls.clear()
        return result["purchase"]["id"]

    def switch(self,target,request="switch",revision=0):
        return m1.execute(self.store.base,"purchase_switch",target,expected=revision,request_id=request)

    def test_explicit_line_only_replaces_evidence_and_replays_without_search(self):
        result=m1.execute(self.store.base,"purchase_study",self.bill()+"@1",expected=0,request_id="initial")
        old=result["purchase"]["items"][1]["study"]
        self.assertEqual(old["stage"],"read")
        prior=self.store.read()
        source=prior["purchase"]
        self.assertTrue(source["receipts"])
        self.assertTrue(source["items"][1]["urls"])
        self.calls.clear()
        target=result["purchase"]["id"]+"@1:JD"
        switched=self.switch(target)
        saved=self.store.read()
        record=saved["purchase"]
        self.assertEqual(saved["purchase_archive"][-1],source)
        self.assertNotEqual(record["batch"],source["batch"])
        self.assertEqual(record["platforms"],["JD"])
        self.assertEqual(saved["revision"],prior["revision"])
        self.assertTrue(m2_order.link(saved["work"],record))
        self.assertEqual(m2_sourcing.channels(saved["work"]),["JD"])
        self.assertFalse(any(i["urls"] for i in saved["work"]["source_items"]))
        self.assertEqual(len(record["items"]),2)
        for a,b in zip(source["items"],record["items"]):
            self.assertTrue(m2_order.same_need(a,b))
            self.assertFalse(b["urls"])
        self.assertTrue(record["receipts"])
        self.assertTrue(set(r[0] for r in source["receipts"]).isdisjoint(r[0] for r in record["receipts"]))
        self.assertFalse(set(source.get("study_sources",{})).intersection(record.get("study_sources",{})))
        self.assertNotIn("item.taobao.com",str(switched["purchase"]))
        first,second=switched["purchase"]["items"]
        self.assertFalse(first.get("study"))
        self.assertEqual(second["study"]["order"],record["batch"])
        self.assertNotEqual(second["study"]["screen"],old["screen"])
        self.assertEqual(second["study"]["choices"][0]["detail"]["selected"],"JD 标准款")
        self.assertEqual([(site,q) for site,q,url in self.calls if not url],[("JD",source["items"][1]["query"])])
        self.assertEqual([site for site,_,_ in self.calls],["JD","JD"])
        self.calls.clear()
        self.assertTrue(self.switch(target)["replayed"])
        self.assertEqual(self.switch(target,"late")["status"],"stale_order")
        self.assertEqual(self.store.read(),saved)
        self.assertFalse(self.calls)

    def test_challenge_alone_does_not_change_site(self):
        sheet=self.bill()
        with patch.object(m2_discovery,"_probe",return_value=dict(status="site_challenge")) as gate:
            result=m1.execute(self.store.base,"purchase_study",sheet+"@1",expected=0,request_id="gate")
        self.assertEqual([c.args[0]["platform"] for c in gate.call_args_list],["Taobao"])
        self.assertEqual(result["procurement"]["status"],"blocked")
        blocked=self.store.read()
        self.assertEqual(blocked["purchase"]["platforms"],["Taobao"])
        self.assertFalse(blocked.get("purchase_archive"))
        self.switch(result["purchase"]["id"]+"@1:JD")
        self.assertEqual(self.store.read()["purchase"]["platforms"],["JD"])
        self.assertEqual([site for site,_,_ in self.calls],["JD","JD"])

    def test_resume_and_follow_up_do_not_replay_archived_skus_even_via_cache(self):
        sheet=self.bill()
        prior=self.store.read()
        previous=prior["work"]["tool_history"]
        old_version=previous[-1]["version"]
        self.switch(sheet+"@1:JD")
        self.calls.clear()
        contexts=[]
        def planner(ctx):
            contexts.append(ctx)
            if len(contexts)==1:
                return dict(action="tools",message="查项目中的既有依据",calls=[
                    dict(name="research_cache",arguments='{"query":"软管"}'),
                    dict(name="research_cache",arguments='{"version":"'+old_version+'"}')]),{}
            return dict(action="clarify",message="记录试装条件"),{}
        m1.execute(self.store.base,"resume",planner=planner)
        m1.execute(self.store.base,"ask","沿用上一次装配方案，继续设计",planner=planner)
        self.assertEqual(len(contexts),3)
        for ctx in contexts:
            self.assertEqual(ctx["shopping_platforms"],["JD"])
            self.assertNotIn("item.taobao.com",str(ctx))
            self.assertNotIn("TB-5728",str(ctx))
            self.assertNotIn(old_version,str(ctx))
            self.assertIn("JD 标准款",str(ctx["sourcing"]))
        cache=contexts[1]["tool_results"][0]["data"]
        self.assertEqual([r["platform"] for r in cache["results"]],["JD"])
        self.assertFalse(self.calls)
        saved=self.store.read()
        self.assertEqual(saved["work"]["tool_history"][:len(previous)],previous)
        self.assertIn("TB-5728",str(saved["entries"]))
        self.assertIn("item.taobao.com",str(m2_leads.lookup(self.store,version=old_version)))

    def test_legacy_switch_recovers_boundary_and_keeps_newer_receipts(self):
        sheet=self.bill()
        self.switch(sheet+"@1:JD")
        state=self.store.read()
        work=state["work"]
        boundary=work.pop("market_context_start")+1
        work["tool_history"].append(dict(id="old_doc",origin="batch",name="document",group="source"))
        work["tool_history"].extend(state["purchase_job"]["tool_history"])
        self.store.save(state)
        seen=[]
        def planner(ctx):
            seen.append(ctx)
            return dict(action="clarify",message="核对配合"),{}
        m1.execute(self.store.base,"resume",planner=planner)
        self.assertEqual(self.store.read()["work"]["market_context_start"],boundary)
        self.assertNotIn("item.taobao.com",str(seen[0]))
        self.assertEqual([r["platform"] for r in seen[0]["tool_history"]],["JD","JD"])

    def test_projection_preserves_independent_engineering_calls_and_scopes_cache_versions(self):
        history=[dict(id="geometry",name="inspect_step",group="geometry",origin="agent"),
                 dict(id="older",name="market_read",platform="JD",version="old"),
                 dict(id="old_specs",name="document",origin="batch",group="source"),
                 dict(id="pinned",name="document",origin="agent",group="source"),
                 dict(id="fresh",name="market_read",platform="JD",version="new"),
                 dict(id="cache",name="research_cache")]
        results=[dict(name=t["name"],receipt=t["id"],data={}) for t in history]
        results[-1]["data"]=dict(scope="project_leads_only",status="ok",results=[
            dict(tool="market_read",platform="JD",version="old"),
            dict(tool="market_read",platform="Taobao",version="new"),
            dict(tool="market_read",platform="JD",version="new"),
            dict(tool="web_read",version="reference")])
        work=dict(tool_history=history,tool_results=results,market_context_start=4,requests=["仅在京东采购"])
        before=deepcopy(work)
        payload=m2_resources.prompt(work)
        self.assertEqual([t["id"] for t in payload["tool_history"]],["geometry","pinned","fresh","cache"])
        self.assertEqual([t["receipt"] for t in payload["tool_results"]],["geometry","pinned","fresh","cache"])
        self.assertEqual(payload["tool_results"][-1]["data"]["results"],results[-1]["data"]["results"][2:])
        self.assertEqual(work,before)

    def test_explicit_whole_bill_uses_only_new_site_in_original_order(self):
        sheet=self.bill()
        original=self.store.read()["purchase"]["items"]
        result=self.switch(sheet+":JD")
        self.assertEqual([(site,q) for site,q,url in self.calls if not url],[("JD",r["query"]) for r in original])
        self.assertEqual(result["procurement"]["study"]["read"],2)
        for row in result["purchase"]["items"]:
            self.assertEqual([c["platform"] for c in row["channels"]],["JD"])

    def test_old_tab_stays_stale_when_returning_to_an_identical_empty_bill(self):
        with patch.object(m2_discovery,"_probe",return_value=dict(status="site_challenge")) as gate:
            sheet=self.bill()
            old=self.switch(sheet+"@1:JD","first")["purchase"]["id"]
            middle=self.switch(old+"@1:Taobao","back")["purchase"]["id"]
            current=self.switch(middle+"@1:JD","again")["purchase"]["id"]
            before=self.store.read()
            gate.reset_mock()
            self.assertEqual(self.switch(old+"@1:Taobao","stale-tab")["status"],"stale_order")
            self.assertNotEqual(old,current)
            gate.assert_not_called()
            self.assertEqual(self.store.read(),before)

    def test_invalid_requests_and_normal_study_cannot_switch(self):
        sheet=self.bill()
        before=self.store.read()
        for target,request,revision in (("a"*32+"@0:JD","wrong",0),(sheet+"@0:JD",None,0),
                (sheet+"@0:JD","stale",1),(sheet+"@0:JD","unspecified",None),
                (sheet+"@0:Amazon","other",0),(sheet+":Taobao","same",0),(sheet+"@2:JD","missing",0),
                (sheet+"@-1:JD","negative",0),(sheet+"@0","no-site",0),(sheet+"@0:JD:Taobao","both",0)):
            with self.subTest(target=target,request=request):
                self.assertEqual(self.switch(target,request,revision)["status"],"stale_order")
        for suffix in ("@0:JD",":JD"):
            result=m1.execute(self.store.base,"purchase_study",sheet+suffix,expected=0,request_id="study")
            self.assertEqual(result["status"],"stale_order")
        self.assertEqual(self.store.read(),before)
        self.assertFalse(self.calls)

    def test_offline_bill_cannot_be_promoted_by_switch(self):
        sheet=self.bill(offline=True)
        prior=self.store.read()
        self.assertEqual(self.switch(sheet+"@1:JD")["status"],"stale_order")
        self.assertEqual(self.store.read(),prior)
        self.assertFalse(self.calls)

    def test_running_purchase_must_be_paused_before_switch(self):
        sheet=self.bill()
        state=self.store.read()
        job=m2_order.new_job(state,m1.view(self.store,state)["purchase"],None)
        job["pid"]=os.getpid()
        self.store.save(state)
        self.assertEqual(self.switch(sheet+"@1:JD")["status"],"busy")
        self.assertEqual(self.store.read(),state)
        self.assertFalse(self.calls)
