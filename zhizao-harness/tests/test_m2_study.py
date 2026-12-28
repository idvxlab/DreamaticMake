"""Exercise the actual purchase queue, JSONL protocol, evidence store and design restore."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import subprocess
import sys
import json
import os

from zhizao import m1,m2_browser,m2_resources,m2_study,m2_study_vision
from zhizao.m1_store import Store

URL="https://item.taobao.com/item.htm?id="
PIPE=r"""
import json,sys
def send(o):
    print(json.dumps(o),flush=True)
def review(stage,**kw):
    send(dict(event="study",stage=stage,platform=site,**kw))
    return json.loads(sys.stdin.readline())['index']
for line in sys.stdin:
    row=json.loads(line)
    site,q=row["platform"],row["query"]
    cards=[dict(url="https://item.taobao.com/item.htm?id="+str(i),title="联轴器"+str(i))for i in (53,54,55)]
    if "url" in row:
        hit=next(c for c in cards if c["url"]==row["url"])
        hit["options"]=["标准款","加长款"]
        i=review("variant",**hit)
        assert i==1
        review("detail",**hit,selected="加长款",images=[],parameters=["加长款 内径 3 mm"])
        cards=[hit]
    elif row.get("study"):
        assert review("screen",cards=cards,images=[])==-1
    send(dict(event="result",result=dict(status="results_observed",query=q,platform=site,candidates=cards)))
"""


def fake():
    return subprocess.Popen([sys.executable,"-X","utf8","-u","-c",PIPE],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))


class StudyHost(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project=Path(tmp.name)/"coupler"
        self.store=Store(self.project)
        self.items=[dict(name="联轴器",part="shaft",quantity="1 件",detail="检查转轴配合",line=0,specs=[
            {"basis":"design","value":"3mm"}],specified="",urls=[])]
        self.calls=[]
        for target in (patch.object(m2_browser,"_start",side_effect=fake),
                       patch.object(m2_study_vision,"decide",side_effect=self.review),
                       patch.dict(os.environ,ZHIZAO_TAOBAO_MODE="cua")):
            target.start()
            self.addCleanup(target.stop)

    def review(self,need,event):
        self.calls.append((need["part"],event["stage"]))
        if event["stage"]=="screen":
            return {"choices":[dict(index=i,reason="需比对孔径")for i in [1,0]],
                    "rejected":[dict(index=2,reason="非直连")]},{}
        if event["stage"]=="variant":
            return dict(index=1,reason="有加长款"),{}
        return dict(verdict="candidate" if event["title"].endswith("54") else "reject",
                    reason="待核对公差",fields=[dict(name="内径",value="3",unit="mm",variant="加长款",
                    source="参数表第1行",quote="加长款 内径 3 mm")],unknown=["公差"],impact=["复核 shaft 的配合"]),{}

    def ask(self,text="只在淘宝搜索，先不要选型"):
        steps=iter(("source","clarify"))
        def planner(ctx):
            return {"action":next(steps),"purchases":self.items,"message":"核对装配"},{}
        return m1.execute(self.project,"ask",text,planner=planner)

    def study(self,s,index="@0",**kwargs):
        return m1.execute(self.project,"purchase_study",s["purchase"]["id"]+index,expected=0,**kwargs)

    def test_changed_measurement_reprojects_only_matching_receipts_and_clears_detached_sizes(self):
        from copy import deepcopy
        from zhizao import m2_interfaces,m2_loop,m2_order,m2_fit
        self.items[0]["specs"]=[dict(value="内径3mm",basis="design")]
        result=self.study(self.ask())
        state=self.store.read()
        work=state["work"]
        m2_order.restore(work,state["purchase"],result["purchase"])
        original=deepcopy(work["sourcing"])
        count=len(self.calls)
        def bind(n):
            return m2_interfaces.bind(self.store,"shaft",expected=0,description=dict(
                name="联轴器",source="卡尺实测",scope="加长款外形",facts=dict(
                    variant="加长款",product_url=URL+"54",bore_mm=3,length_mm=n)))["interface"]
        def current(bucket="sourcing"):
            return work[bucket]["part:shaft"]["study"]
        first=bind(24)
        m2_loop.snapshot(self.store,work,{})
        self.assertTrue(current()["verified"])
        old=deepcopy(current())
        self.assertEqual(old["choices"][0]["review"]["dimensions"]["length"]["mm"],24)
        second=bind(28)
        public=m2_loop.project_state(self.store,{**state,"work":work},{})
        latest=public["research"]["sourcing"]["part:shaft"]["study"]
        self.assertTrue(m2_fit.current_review(latest,second))
        self.assertEqual(current(),old)
        m2_loop.snapshot(self.store,work,{})
        for bucket in ("sourcing","retained_sourcing"):
            changed=current(bucket)
            self.assertTrue(m2_fit.current_review(changed,second))
            self.assertEqual(changed["choices"][0]["review"]["dimensions"]["length"]["mm"],28)
        m2_interfaces.bind(self.store,"shaft",expected=0,previous=second["binding"])
        m2_loop.snapshot(self.store,work,{"interfaces":{"shaft":first}})
        self.assertFalse(current()["verified"])
        self.assertNotIn("dimensions",current()["choices"][0]["review"])
        self.assertTrue(m2_fit.current_review(current(),None))
        self.assertEqual(self.store.read()["purchase"],state["purchase"])
        self.assertTrue(m2_fit.current_review(old,first))
        work["order_id"]="another-order"
        work["sourcing"]=original
        bind(31)
        m2_loop.snapshot(self.store,work,{})
        self.assertEqual(current()["stage"],"historical")
        self.assertFalse(current()["verified"])
        self.assertNotIn("dimensions",current()["choices"][0]["review"])
        self.assertEqual(len(self.calls),count)

    def test_legacy_slot_bound_is_soft_for_cards_variants_and_detail_without_rebinding(self):
        self.items[0].update(detail="暂留安装空间，选型后可重排支架。",specs=[
            dict(value="长度不超过24mm",basis="design"),dict(value="内径3mm",basis="design")])
        # Reproduce a historical order that actually sent every dimension.
        with patch("zhizao.m2_market_terms.compact",side_effect=lambda item,ctx,q:q):
            self.ask()
        state=self.store.read()
        state["work"]["layout"]={"slots":[dict(part="shaft",size=[24,16,16])]}
        self.store.save(state)
        old=state["purchase"]["items"][0]
        self.assertIn("24mm",old["query"])
        seen=[]
        def inspect(need,event):
            seen.append((event["stage"],need["query"],need["specs"][0]["basis"]))
            return self.review(need,event)
        with patch.object(m2_study_vision,"decide",side_effect=inspect):
            result=self.study(m1.execute(self.project,"status"))
        self.assertEqual({s for s,_,_ in seen},{"screen","variant","detail"})
        self.assertEqual({(q,b) for _,q,b in seen},{("联轴器 内径3mm","assumption")})
        row=result["purchase"]["items"][0]
        self.assertEqual(row["study"]["binding"],m2_study.binding(old))
        self.assertEqual(row["query"],old["query"])
        self.assertEqual(row["next_query"],"联轴器 内径3mm")
        self.assertEqual(self.store.read()["purchase"]["items"][0]["specs"],old["specs"])
        self.assertNotIn("长度",str([r for r in row["study"]["review"]["requirements"] if r["hard"]]))

    def test_search_selection_and_restore(self):
        s=self.ask()
        self.assertFalse(self.calls)
        before=self.store.read()
        result=self.study(s,request_id="one")
        self.assertEqual(result["procurement"]["status"],"complete",result["message"])
        self.assertEqual(result["procurement"]["study"],dict(screened=1,read=1,verified=0,remaining=0,unresolved=1,active=False))
        study=result["purchase"]["items"][0]["study"]
        self.assertEqual([c["url"] for c in study["choices"]],[URL+"54",URL+"53"])
        self.assertIn("联轴器54",study["recommendation"])
        self.assertEqual(study["choices"][0]["detail"]["fields"][0]["value"],"3")
        self.assertFalse(study["verified"])
        self.assertEqual(len(self.calls),5)
        self.assertTrue(self.study(s,request_id="one")["replayed"])
        self.assertEqual(self.study(s)["status"],"stale_order")
        self.assertEqual(self.study(result,"@1")["status"],"stale_order")
        after=self.store.read()
        self.assertEqual([t["name"] for t in after["purchase_job"]["tool_history"]],
                         ["market_search","market_read","market_read"])
        for key in ("work","entries","active","revision","history"):
            self.assertEqual(before[key],after[key])
        payloads=[]
        def planner(ctx):
            payloads.append(ctx)
            return {"action":"clarify","message":"核实公差","purchases":self.items},{}
        m1.execute(self.project,"resume",planner=planner)
        context=payloads[0]["sourcing"]["part:shaft"]["study"]
        self.assertEqual(context["impact"],["复核 shaft 的配合"])
        self.assertNotIn("parameters",context["choices"][0]["detail"])
        self.assertEqual(len(self.calls),5)

    def test_grouped_parameters_survive_queue_and_restore_without_crossing_options(self):
        # Exercise the actual queue, pipe, response validation and receipt
        # projection. Only the page and model response are fixtures.
        body=r"""
        hit["title"]+=" 加长款"
        i=review("variant",**hit,group="型号",previous=[],images=[])
        assert i==1
        sku=dict(status="confirmed",actions=["kept"],
                 groups=[dict(name="型号",options=hit["options"],selected="加长款")])
        review("detail",**hit,selected="加长款",images=[],parameters=[],sku=sku,
               sections=[dict(heading="标准款",lines=["内径：6 mm","长度：8 mm"]),
                         dict(heading="加长款",lines=["内径：3 mm","长度：18 mm"])])
"""
        helper=PIPE[:PIPE.index('        i=review("variant"')]+body+PIPE[PIPE.index("        cards=[hit]"):]
        def inspect(need,event):
            if event["stage"]!="detail":
                return self.review(need,event)
            request,_=m2_study_vision._request(need,event)
            raw=dict(verdict="candidate",reason="需核实公差",unknown=["公差"],impact=[],
                     fields=[dict(name="内径",value="3",unit="mm",source="参数表第1行",
                                  variant="加长款",quote="内径：3 mm")])
            return m2_study_vision._review("detail",raw,request),{}
        with patch(__name__+".PIPE",helper),patch.object(m2_study_vision,"decide",side_effect=inspect):
            result=self.study(self.ask())
        self.assertEqual(result["procurement"]["status"],"complete",result["message"])
        stored=m1.execute(self.project,"status")
        for state in (result,stored):
            study=state["purchase"]["items"][0]["study"]
            self.assertFalse(study["verified"])
            self.assertEqual(len(study["choices"]),2)
            for c in study["choices"]:
                d=c["detail"]
                self.assertEqual(d["parameters"],["内径：3 mm","长度：18 mm"])
                self.assertEqual(d["fields"][0]["variant"],"加长款")
                self.assertEqual(d["section"]["heading"],"加长款")
                self.assertNotIn("内径：6 mm",str(d))

    def test_two_unresolved_choices_automatically_trigger_a_third_detail_read(self):
        def screen_three(need,event):
            if event["stage"]=="screen":
                return {"choices":[dict(index=i,reason="可比较") for i in (1,0,2)],"rejected":[]},{}
            result,usage=self.review(need,event)
            if event["stage"]=="detail":
                result["verdict"]="unknown"
            return result,usage
        with patch.object(m2_study_vision,"decide",side_effect=screen_three):
            result=self.study(self.ask())
        study=result["purchase"]["items"][0]["study"]
        self.assertEqual([c["url"] for c in study["choices"]],[URL+"54",URL+"53",URL+"55"])
        self.assertEqual(self.calls.count(("shaft","detail")),3)
        self.assertEqual(study["review"]["status"],"blocked")
        self.assertFalse(study["verified"])
        self.assertIn("备选商品","".join(study["review"]["actions"]))
        self.assertEqual(m1.execute(self.project,"status")["purchase"]["items"][0]["study"],study)

    def test_explicit_search_only_limits_design_browsing(self):
        for request in ("设计装配件，先只在淘宝搜索", "做一套装置，别点进商品详情", "制作机架，先不要选型"):
            self.assertFalse(m2_study.wants(dict(requests=[request])))
        self.assertTrue(m2_study.wants(dict(requests=["只在淘宝搜索，核对参数和款式"],readonly=True)))

    def test_focus_stop_explains_why_the_window_closed_despite_previous_results(self):
        before=self.ask()
        def stop(row):
            m2_browser.current().on_vision(row,"focus",{"status":"cua_stopped"})
            return {"status":"cua_stopped"}
        with patch.object(m2_browser._Browser,"probe",side_effect=stop):
            result=self.study(before)
        for view in (result,m1.execute(self.project,"status")):
            status=view["procurement"]
            self.assertEqual(status["status"],"blocked")
            self.assertIn("未能确认搜索框",status["step"])
            self.assertIn("未输入或提交",status["step"])
            self.assertEqual(status["study"]["screened"],0)

    def test_delayed_listings_announce_once_then_screen_without_another_search(self):
        before=self.ask()
        events=[]
        script=PIPE.replace('        assert review("screen"', '''        send(dict(event="progress",stage="waiting_listings",platform=site))
        send(dict(event="gate",reason="listing_timeout",platform=site))
        assert review("screen"''')
        original=m2_browser._Browser.probe
        def observe(browser,row):
            callback=browser.on_gate
            def record(row,reason):
                callback(row,reason)
                events.append(self.store.read()["purchase_job"]["step"])
            browser.on_gate=record
            try:
                return original(browser,row)
            finally:
                browser.on_gate=callback
        with patch(__name__+".PIPE",script),patch.object(m2_browser._Browser,"probe",observe):
            result=self.study(before)
        self.assertEqual(result["procurement"]["status"],"complete")
        self.assertEqual(len(events),2)
        self.assertIn("无需手动搜索",events[0])
        self.assertIn("保留当前页",events[1])
        job=self.store.read()["purchase_job"]
        self.assertEqual([t["name"] for t in job["tool_history"]].count("market_search"),1)
        self.assertEqual([t["stage"] for t in job["trace"] if t.get("status")=="waiting"],
                         ["waiting_listings","listing_timeout"])
        self.assertEqual(self.calls.count(("shaft","screen")),1)

    def test_close_while_loading_keeps_original_candidates_and_does_not_claim_mismatch(self):
        before=self.ask()
        script=PIPE.replace('        assert review("screen",cards=cards,images=[])==-1', '''        send(dict(event="progress",stage="waiting_listings",platform=site))
        send(dict(event="gate",reason="listing_timeout",platform=site))
        send(dict(event="result",result=dict(status="listing_timeout",query=q,platform=site,candidates=[])))
        continue''')
        with patch(__name__+".PIPE",script):
            result=self.study(before)
        for view in (result,m1.execute(self.project,"status")):
            status=view["procurement"]
            self.assertEqual(status["status"],"blocked")
            self.assertIn("列表读取超时",status["step"])
            self.assertEqual(status["study"]["screened"],0)
            # A failed study cannot turn a successful historical search into
            # a pending search or replace that search's saved candidate list.
            self.assertEqual(status["pending"],before["procurement"]["pending"])
            current=view["purchase"]["items"][0]["channels"][0]["candidates"]
            previous=before["purchase"]["items"][0]["channels"][0]["candidates"]
            self.assertEqual([c["url"] for c in current],[c["url"] for c in previous])
            self.assertTrue(current and all(c["stale"] for c in current))
        self.assertEqual(self.store.read()["purchase_job"]["tool_history"][-1]["reason"],"listing_timeout")
        self.assertFalse(self.calls)

    def test_early_result_exit_is_distinct_from_no_choice_and_product_mismatch(self):
        before=self.ask()
        def stop(row):
            m2_browser.current().on_vision(row,"submit",{})
            return {"status":"no_extractable_listing"}
        with patch.object(m2_browser._Browser,"probe",side_effect=stop):
            result=self.study(before)
        for view in (result,m1.execute(self.project,"status")):
            self.assertIn("尚未打开详情页",view["procurement"]["step"])
            self.assertNotIn("同一件商品",view["procurement"]["step"])

    def test_limited_then_resume_only_unfinished_product(self):
        start=self.ask()
        with patch.object(m2_resources,"MAX_TOOLS",2):
            partial=self.study(start)
            self.assertEqual(partial["procurement"]["status"],"paused")
            self.assertEqual(partial["purchase"]["items"][0]["study"]["stage"],"screened")
        result=self.study(partial,"")
        self.assertEqual(result["procurement"]["study"]["read"],1)
        self.assertEqual([t["name"] for t in self.store.read()["purchase_job"]["tool_history"]],["market_read"])
        self.assertEqual(len(self.calls),5)

    def expired_receipt(self,position):
        """Age just one previously checked operation. The new read can have
        the same content hash but a new receipt and a current timestamp."""
        from zhizao import m2_purchase
        ident=self.store.read()["purchase_job"]["tool_history"][position]["id"]
        original=m2_purchase._proof
        def proof(store,receipt,*args):
            value=original(store,receipt,*args)
            if value and receipt==ident:
                return dict(value,stale=True,observed_at="2000-01-01T00:00:00+00:00")
            return value
        return patch.object(m2_purchase,"_proof",side_effect=proof)

    def test_expired_screen_never_resumes_old_links_and_failed_search_preserves_history(self):
        first=self.ask()
        with patch.object(m2_resources,"MAX_TOOLS",2):
            before=self.study(first)
        old=before["purchase"]["items"][0]["study"]
        with self.expired_receipt(0):
            current=m1.execute(self.project,"status")
            row=current["purchase"]["items"][0]["study"]
            self.assertTrue(row["screen_stale"])
            self.assertEqual(row["stage"],"screened")
            self.assertFalse(row["verified"])
            self.assertEqual(row["recommendation"],"")
            self.assertNotIn("dimensions",row["choices"][0]["review"])
            with patch.object(m2_browser._Browser,"probe",return_value={"status":"site_challenge"}) as probe:
                stopped=self.study(current,"")
            self.assertEqual(probe.call_count,1)
            self.assertNotIn("url",probe.call_args.args[0])
            self.assertEqual(stopped["procurement"]["status"],"blocked")
            retained=stopped["purchase"]["items"][0]["study"]
            self.assertEqual(retained["screen"],old["screen"])
            self.assertEqual(retained["choices"][0]["detail"]["fields"],old["choices"][0]["detail"]["fields"])
            after=self.study(stopped,"")
            job=self.store.read()["purchase_job"]
            self.assertEqual([t["name"] for t in job["tool_history"]],["market_search","market_read","market_read"])
            self.assertNotEqual(after["purchase"]["items"][0]["study"]["screen"],old["screen"])
            self.assertEqual(after["procurement"]["status"],"complete")

    def test_expired_partial_detail_is_reread_alongside_unfinished_choice(self):
        first=self.ask()
        with patch.object(m2_resources,"MAX_TOOLS",2):
            before=self.study(first)
        with self.expired_receipt(1):
            current=m1.execute(self.project,"status")
            self.assertTrue(current["purchase"]["items"][0]["study"]["choices"][0]["detail"]["stale"])
            after=self.study(current,"")
        job=self.store.read()["purchase_job"]
        self.assertEqual([(t["name"],t["url"]) for t in job["tool_history"]],
                         [("market_read",URL+"54"),("market_read",URL+"53")])
        self.assertEqual(after["procurement"]["status"],"complete")
        new=after["purchase"]["items"][0]["study"]
        self.assertEqual(new["screen"],before["purchase"]["items"][0]["study"]["screen"])
        self.assertTrue(all(not c["detail"].get("stale") for c in new["choices"]))

    def test_completed_comparison_rechecks_only_expired_detail_on_a_fresh_screen(self):
        before=self.study(self.ask())
        original=before["purchase"]["items"][0]["study"]
        with self.expired_receipt(2):
            current=m1.execute(self.project,"status")
            self.assertEqual(current["procurement"]["study"]["remaining"],1)
            after=self.study(current,"")
        job=self.store.read()["purchase_job"]
        self.assertEqual([(t["name"],t["url"]) for t in job["tool_history"]],[("market_read",URL+"53")])
        self.assertEqual(after["procurement"]["status"],"complete")
        self.assertEqual(after["procurement"]["study"]["remaining"],0)
        fresh=after["purchase"]["items"][0]["study"]
        self.assertEqual(fresh["screen"],original["screen"])
        self.assertEqual(fresh["choices"][0]["detail"],original["choices"][0]["detail"])

    def test_screen_expiration_without_detail_expiry_prevents_reuse(self):
        before=self.study(self.ask())
        with self.expired_receipt(0):
            old=m1.execute(self.project,"status")
            study=old["purchase"]["items"][0]["study"]
            self.assertEqual(study["stage"],"read")
            self.assertEqual(study["review"]["status"],"pending")
            self.assertFalse(study["verified"])
            self.assertEqual(old["procurement"]["study"]["remaining"],1)
            after=self.study(old,"")
        self.assertNotEqual(after["purchase"]["items"][0]["study"]["screen"],
                            before["purchase"]["items"][0]["study"]["screen"])
        self.assertEqual(after["procurement"]["status"],"complete")

    def test_receipt_corruption_cannot_promote_partial_read(self):
        s=self.study(self.ask())
        ident=self.store.read()["purchase_job"]["tool_history"][-1]["id"]
        path=self.store.meta/"operations"/(ident+".json")
        report=json.loads(path.read_bytes())
        report["result"]["study"]["detail"]["fields"][0]["value"]="500"
        path.write_text(json.dumps(report),encoding="utf-8")
        current=m1.execute(self.project,"status")
        self.assertEqual(current["procurement"]["study"]["read"],0)
        self.assertEqual(current["procurement"]["status"],"blocked")
        self.assertNotEqual(s["purchase"]["id"],current["purchase"]["id"])

    def test_same_search_different_parts_do_not_share_choice(self):
        self.items.append(dict(self.items[0],part="idler",line=0))
        report=self.ask("设计一个传动装置，仅在淘宝选型")
        self.assertEqual([part for part,stage in self.calls if stage=="screen"],["shaft","idler"])
        self.assertEqual([i["study"]["part"]for i in report["purchase"]["items"]],["shaft","idler"])

    def test_failed_refresh_is_not_reported_as_previous_success(self):
        before=self.study(self.ask())
        with patch.object(m2_browser._Browser,"probe",return_value={"status":"site_challenge"}):
            result=self.study(before)
        self.assertEqual(result["procurement"]["status"],"blocked")
        self.assertEqual(result["procurement"]["completed"],1)
        self.assertEqual(result["purchase"]["items"][0]["study"],before["purchase"]["items"][0]["study"])

    def test_misrouted_messages_are_rejected(self):
        row={"platform":"Taobao","url":URL+"53","query":"商品详情"}
        event={"event":"study","platform":"Taobao","stage":"detail","url":row["url"],"title":"联轴器",
               "selected":"","options":[],"parameters":["孔径 3 mm"],"images":[]}
        self.assertTrue(m2_study.valid_event(event,row,["variant"]))
        for change in (dict(url=URL+"55"),dict(images=[{"index":1}]),dict(parameters=["收货地址"]),
                       dict(platform="JD"),dict(account="x"),dict(stage="other")):
            self.assertFalse(m2_study.valid_event({**event,**change},row,[]))
        self.assertFalse(m2_study.valid_event(event,row,["detail"]))

    def test_linkless_screen_requires_numbered_images_and_matching_landing(self):
        png="iVBORw0KGgoAAAANSUhEUgAAAAQAAAACCAIAAADwyuo0AAAAEElEQVR4nGP8z4AATEhsBgAZNQEDGy9LEgAAAABJRU5ErkJggg=="
        row=dict(platform="Taobao",query="联轴器")
        cards=[dict(card="53",title="短联轴器"),dict(card="54",title="长联轴器")]
        images=[dict(index=i,width=4,height=2,png=png) for i in range(2)]
        event=dict(event="study",platform="Taobao",stage="screen",cards=cards,images=images)
        self.assertTrue(m2_study.valid_event(event,row,[]))
        for change in (dict(images=images[:1]),dict(cards=cards[:1]*2),
                       dict(cards=[cards[0],dict(title="长",url=URL+"54")]),
                       dict(cards=[cards[0],dict(title="长",card="54&action=buy")])):
            self.assertFalse(m2_study.valid_event({**event,**change},row,[]))
        capture=m2_study.Capture(dict(revision=0),dict(self.items[0],query=row["query"]))
        self.assertEqual(capture.accept(event,self.review(capture.need,event)[0]),1)
        self.assertIsNone(capture.result)
        hit=dict(title="长联轴器",url=URL+"54")
        for invalid in ([],[hit,hit],[dict(hit,url=URL+"154")],[dict(hit,title="短联轴器")],
                        [dict(hit,url="https://item.jd.com/54.html")],[dict(hit,url=URL+"54&action=buy")]):
            self.assertFalse(capture.resolve_card(dict(platform="Taobao",candidates=invalid)))
            self.assertIsNone(capture.result)
        self.assertTrue(capture.resolve_card(dict(platform="Taobao",candidates=[hit])))
        self.assertEqual(capture.result["choices"],[dict(url=URL+"54",reason="需比对孔径")])
        self.assertFalse(capture.resolve_card(dict(platform="Taobao",candidates=[hit])))

    def test_manual_product_confirmation_is_exact_single_use_and_only_restores_option_review(self):
        handoff="""        for n in range(1,4):
            send(dict(event="retry",platform=site,attempt=n))
        send(dict(event="gate",platform=site,reason="cua_handoff"))
"""
        proof='        send(dict(event="confirmed_product",platform=site,url=row["url"]))\n'
        for name,prefix,ok in (("right",handoff+proof,True),("wrong",handoff+proof.replace('row["url"]','row["url"]+"1"'),False),
                               ("unsolicited",proof,False),("duplicate",handoff+proof+proof,False)):
            helper=PIPE.replace('        i=review("variant"',prefix+'        i=review("variant"')
            with self.subTest(name=name),patch(__name__+".PIPE",helper),m2_browser.session(check=lambda:None,on_gate=lambda *_:None) as browser:
                self.calls.clear()
                with m2_study.capture({"revision":0},self.items[0]):
                    result=browser.probe(dict(platform="Taobao",query="联轴器",url=URL+"54",discovery=True))
                self.assertEqual(result["status"],"results_observed" if ok else "unexpected_response")
                self.assertEqual(len(self.calls),2 if ok else 0)

    def test_refresh_discards_prior_evidence_and_never_restores_clicks(self):
        body=r"""
        assert row["refreshDetail"] and row["visualSKU"]
        def read(value,chosen="加长款",title="联轴器54",state="confirmed"):
            sku=dict(status=state,groups=[dict(name="型号",options=hit["options"],selected=chosen)])
            return review("detail",url=hit["url"],title=title,selected=chosen,options=hit["options"],
                          sku=sku,images=[],parameters=[value])
        def reset():
            send(dict(event="refresh_detail",platform=site,url=row["url"]))
            assert json.loads(sys.stdin.readline())==dict(event="refresh_detail",allow=True)
        read("旧款参数")
        reset()
        READ_AGAIN
"""
        for mode,actions,status in (
                ("update",'read("加长款 内径 3 mm")',"results_observed"),
                ("no new batch","pass","unexpected_response"),
                ("second reset","reset()","unexpected_response"),
                ("new title",'read("更新","加长款","别的商品")',"cua_target_changed"),
                ("new choice",'read("更新","标准款")',"cua_target_changed"),
                ("new controls",'review("variant",**hit)',"unexpected_response"),
                ("unconfirmed",'read("更新")',"unexpected_response")):
            fragment=body.replace("READ_AGAIN",actions)
            if mode=="unconfirmed":
                fragment=fragment.replace('read("旧款参数")','read("旧款参数","","联轴器54","unconfirmed")')
            helper=PIPE[:PIPE.index('        review("detail"')]+fragment+PIPE[PIPE.index("        cards=[hit]"):]
            self.calls.clear()
            gates=[]
            with self.subTest(mode=mode),patch(__name__+".PIPE",helper),m2_browser.session(
                    check=lambda:None,on_gate=lambda row,reason:gates.append(reason)) as browser:
                with m2_study.capture({"revision":0},self.items[0]):
                    result=browser.probe(dict(platform="Taobao",query="联轴器",url=URL+"54",discovery=True))
                    capture=browser.study
                self.assertEqual(result["status"],status)
                self.assertEqual(sum(stage=="variant" for _,stage in self.calls),1)
                if mode=="update":
                    self.assertEqual(capture.result["detail"]["parameters"],["加长款 内径 3 mm"])
                    self.assertNotIn("旧款参数",str(capture.result))
                    self.assertEqual(capture.stages,["variant","detail"])
                    self.assertEqual(gates,["refresh_detail"])
                elif mode!="unconfirmed":
                    self.assertIsNone(capture.result)

    def test_manual_search_cannot_trigger_an_implicit_image_click(self):
        helper=r"""
import json,sys
row=json.loads(sys.stdin.readline())
def send(**kw):
    print(json.dumps(dict(platform=row["platform"],**kw)),flush=True)
for i in range(1,4):
    send(event="retry",attempt=i)
send(event="gate",reason="cua_handoff")
send(event="study",stage="screen",cards=[dict(card="53",title="联轴器")],
     images=[dict(index=0,width=4,height=2,png="iVBORw0KGgoAAAANSUhEUgAAAAQAAAACCAIAAADwyuo0AAAAEElEQVR4nGP8z4AATEhsBgAZNQEDGy9LEgAAAABJRU5ErkJggg==")])
assert json.loads(sys.stdin.readline())==dict(event="study",index=-1)
print(json.dumps(dict(event="result",result=dict(platform=row["platform"],query=row["query"],
      status="no_extractable_listing",candidates=[]))),flush=True)
sys.stdin.read()
"""
        with patch(__name__+".PIPE",helper), m2_browser.session(check=lambda:None,on_gate=lambda *_:None) as browser:
            with m2_study.capture({"revision":0},self.items[0]):
                result=browser.probe(dict(platform="Taobao",query="联轴器",discovery=True))
        self.assertEqual(result["status"],"no_extractable_listing")
        self.assertFalse(self.calls)

    def test_price_expiry_keeps_fields_but_replacement_with_other_products_revokes_recommendation(self):
        from zhizao import m2_leads
        self.study(self.ask())
        with patch.dict(m2_leads.TTL,market_read=0,market_search=0):
            now=m1.execute(self.project,"status")
        row=now["purchase"]["items"][0]
        self.assertTrue(row["channels"][0]["stale"])
        self.assertEqual(row["study"]["stage"],"read")
        state=self.store.read()
        record=state["purchase"]
        files=[json.loads((self.store.meta/"operations"/(r[0]+".json")).read_bytes())["result"]
               for r in record["receipts"]]
        item=record["items"][0]
        def view(item):
            return m2_study.project(files,item,0,record["batch"])
        self.assertIsNone(view(dict(item,detail="需要 5 mm 轴")))
        files.append(dict(tool="market_search",platform="Taobao",query=item["query"],status="ok",
                          results=[{"url":URL+"99"}]))
        self.assertEqual(view(item)["stage"],"historical")
        self.assertFalse(view(item)["recommendation"])

    def test_selected_variant_must_agree_with_requested_option(self):
        observation=m2_study.Capture({"batch":"x","revision":0},self.items[0],"screen")
        observation.accept({"stage":"variant","options":["短","长"]},{"index":1,"reason":"长轴"})
        event=dict(stage="detail",options=["短","长"],selected="短",images=[],parameters=[],url=URL+"53")
        observation.accept(event,dict(verdict="candidate",reason="可复核",fields=[],impact=[],unknown=[]))
        self.assertEqual(observation.result["detail"]["verdict"],"unknown")

    def test_design_dependencies_only_include_the_affected_interface_and_checks(self):
        data={"part":"shaft","impact":[]}
        m2_study.design_impact(data,{"parts":[{"id":n}for n in ("shaft","arm","base","switch")],
            "mates":[{"a":"shaft","b":"arm"}]},[{"id":"motion","parts":["base","shaft"]},
                                              {"id":"voltage","parts":["switch"]}])
        self.assertEqual(data["dependencies"],dict(part="shaft",related=["arm","base"],checks=["motion"]))
