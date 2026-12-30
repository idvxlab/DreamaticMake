"""Offline workbench journals and borrowed-tab checks for single retries."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import quote_plus

import test_desktop_edge_scope as browser
from test_desktop_worker_batch import worker
from zhizao import m2_desktop_proof as proof


class SingleRetry(unittest.TestCase):
    query="微动开关"
    route=("start","launch","attach_foreground","attached","search","submit","search_sent")
    back=("observe_screen","opening","listing_clicked","identity_check","skip","back","tab_closed",
          "compare_next","observe_screen","end_comparison")

    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name)
        self.store=SimpleNamespace(base=base,meta=base/".m1")
        self.folder=self.store.meta/"desktop-selection"
        self.folder.mkdir(parents=True)
        self.task=SimpleNamespace(_desktop_item=1,_desktop_queries=(self.query,"限位开关"),scope="f"*64,
            _source=dict(environment="JD",revision=3,sheet_id="sheet",part="switch"),
            _fit_context=True,_specified=False,goal={"query":self.query},check=Mock())

    def write(self,steps=None,stage="unconfirmed",age=60,run="a",**fields):
        at=(datetime.now(timezone.utc)-timedelta(seconds=age)).isoformat()
        if steps is None:
            steps=self.route+self.back
        def event(kind,name):
            return dict(kind=kind,stage=name,message="记录",at=at)
        events=[event("progress",s) if isinstance(s,str) else s for s in steps]+[event("result",stage)]
        row=dict(project=self.store.base.name,id="sheet",revision=3,item=1,part="switch",
                 browser="chrome",platform="JD",route="Windows 原生",scope=self.task.scope,
                 query=self.query,run_id=run*32,started_at=at,finished_at=at,
                 status="stopped",stage=stage,events=events,binding="b"*64,message="记录")
        (self.folder/(row["run_id"]+".json")).write_text(json.dumps(dict(row,**fields)),encoding="utf8")
        return row

    def prior(self):
        return proof.single_resumable_query(self.store,self.task,self.query,"chrome")

    def test_only_a_returned_unconfirmed_visit_or_a_proven_list_stop(self):
        for prefix in (self.route,("start","launch","attached","resume_results")):
            for stage,tail in (("unconfirmed",self.back),("unconfirmed",self.back[:-2]),
                               ("obscured",("observe_screen","opening","listing_refused")),
                               ("screen_blocked",("observe_screen",)),
                               ("results_unreadable",("loading",)),("changes",("observe_screen",))):
                with self.subTest(stage=stage,tail=tail):
                    self.write(prefix+tail,stage)
                    self.assertEqual(self.prior(),self.query)

    def test_binding_age_and_latest_failure_cannot_be_relaxed(self):
        self.write(age=120)
        for change in (dict(project="other"),dict(revision=4),dict(id="other"),dict(part="other"),
                       dict(item=True),dict(item=0),dict(scope=None),dict(scope="a"*64),dict(platform="Taobao"),
                       dict(browser="edge"),dict(route="其他"),dict(status="candidate"),dict(batch={}),
                       dict(observation="account_abnormal"),dict(query="限位开关"),dict(finished_at=None),
                       dict(stage="verification"),dict(status="running",finished_at=None)):
            with self.subTest(change=change):
                self.write(run="b",**change)
                self.assertFalse(self.prior())
        self.write(run="b",age=1900)
        self.write(age=1901)
        self.assertFalse(self.prior())
        self.write(age=-60)
        self.assertFalse(self.prior())

    def test_current_workbench_request_does_not_replace_last_completed_record(self):
        self.write()
        self.write(run="b",stage="start",age=0,status="running",finished_at=None,
                   events=[dict(kind="progress",stage="start")])
        self.assertEqual(self.prior(),self.query)
        self.task._desktop_queries=("限位开关",self.query)
        self.assertFalse(self.prior())
        self.assertFalse(proof.single_resumable_query(self.store,self.task,"限位开关","chrome"))

    def test_no_manual_event_unsafe_page_or_missing_return(self):
        for stage in ("signin","user_input","verification","account_abnormal","focus_changed",
                      "restricted","scope_changed","resumed","refine",
                      dict(kind="handoff",stage="obscured"),dict(kind="operator",stage="continue")):
            with self.subTest(stage=stage):
                self.write(self.route+(stage,)+self.back)
                self.assertFalse(self.prior())
        for tail in (self.back[:6],self.back[:7],self.back+("opening",),
                     self.back+("opening","listing_clicked","back"),("end_comparison",)):
            self.write(self.route+tail)
            self.assertFalse(self.prior())
        for hint in ("attach_verification","attach_signin","attach_input_busy"):
            self.write(self.route[:2]+(hint,)+self.route[3:]+self.back)
            self.assertFalse(self.prior())
        self.write(self.route[1:]+self.back)
        self.assertFalse(self.prior())
        self.write(self.route+("observe_screen","opening"),"obscured")
        self.assertFalse(self.prior())
        self.write(self.route+("opening","listing_clicked"),"changes")
        self.assertFalse(self.prior())

    def test_long_comparisons_need_a_complete_record(self):
        steps=self.route+("observe_screen","browse_results")*48+self.back
        self.write(steps)
        self.assertEqual(self.prior(),self.query)
        self.write(steps,events_truncated=True)
        self.assertFalse(self.prior())
        self.write(steps[1:])
        self.assertFalse(self.prior())

    def test_worker_reobserves_only_the_live_page_and_never_reuses_candidates(self):
        self.write(reviewed=[{"url":"https://item.jd.com/123456.html","title":"旧候选"}])
        args=SimpleNamespace(part="switch",row_index=None,project=self.store.base,revision=3,
                             sheet="sheet",platform="JD",browser="chrome")
        window=Mock(attached=True,entry_detail=False,reuse_form=None)
        window.edge.resume_query=self.query
        events=[]
        def select(job):
            job.search()
            raise worker.Hold("unconfirmed")
        with patch.object(worker,"exclusive",return_value=nullcontext()),patch.object(worker,"emit",events.append), \
             patch.object(worker.m1,"Store",return_value=self.store), \
             patch.object(worker.VisualTask,"from_purchase",return_value=self.task), \
             patch.object(worker.Window,"attach",return_value=window) as attach, \
             patch.object(worker.Selection,"run",select),patch.object(proof,"recent_unresolved") as ranking:
            self.assertEqual(worker.run(args,worker.Control(False)),0)
        self.assertEqual(attach.call_args.kwargs,dict(resume=False,resume_query=self.query))
        window.resume_results.assert_called_once_with(self.query)
        ranking.assert_not_called()
        self.assertEqual(self.task._desktop_recent,())
        self.assertEqual([e["stage"] for e in events],["launch","attached","resume_results","unconfirmed"])
        self.assertEqual(events[-1]["scope"],self.task.scope)


class SingleAttach(unittest.TestCase):
    def setUp(self):
        browser.AttachTests.setUp(self)

    def open(self,url,site="JD",query="微动开关"):
        self.window.reader.document.return_value=(None,None,url)
        return browser.edge.attach(self.factory,site,self.check,timeout=2,resume=False,resume_query=query)

    def test_only_exact_public_list_no_detail_or_campaign_permission(self):
        url="https://s.taobao.com/search?q="+quote_plus("微动开关")
        for address in (browser.RESULTS,browser.RESULTS+"&page=2",url):
            site="JD" if "jd.com" in address else "Taobao"
            self.assertIs(self.open(address,site),self.window)
            self.assertEqual(self.window.edge.resume_query,"微动开关")
            self.assertFalse(self.window.edge.campaign)
            self.assertFalse(self.window.entry_detail)
        for address in (browser.ITEM,browser.RESULTS+"A",browser.RESULTS+"&keyword=",
                        browser.RESULTS+"&Keyword=1",browser.RESULTS+"#other",
                        "https://www.taobao.com/wow/promo",url+"&q=other"):
            with self.subTest(address=address),self.assertRaisesRegex(browser.Hold,"edge_not_ready"):
                self.open(address,"JD" if "jd.com" in address else "Taobao")
        with self.assertRaisesRegex(browser.Hold,"edge_not_ready"):
            self.open(browser.RESULTS,query="")
        self.window.reader.snapshot.assert_not_called()
