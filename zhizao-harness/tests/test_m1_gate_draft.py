"""Exercise an inline sourcing gate without browser navigation or a remote model."""
import unittest
import sys
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

from test_integrated_build import proposal
from zhizao import m1, m2_browser, m2_sourcing
from zhizao.m1_store import Store


class GateDraft(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name)/"trial"
        self.store=Store(self.base)
        items=[dict(part=p,name=n,quantity="1 件",detail="待核实",line=0,specs=[],specified="",urls=[])
               for p,n in (("cpu","控制板"),("drive","驱动器"),("push","按钮"),("power","电源"))]
        self.source=dict(action="source",message="备料",purchases=items,layout=proposal()["layout"])
        self.entered=Event()
        self.release=Event()
        self.child=[]
        self.views=[]

    def run_case(self,wait,limit=3):
        def planner(ctx):
            if not self.views:
                self.views.append(ctx)
                return self.source,{}
            if "parallel_design" in ctx:
                self.entered.set()
                self.child.append(ctx)
                self.release.wait(timeout=12)
                return proposal(),{"usage":{"output_tokens":14}}
            self.views.append(ctx)
            raise ValueError("在发布前结束测试")
        with patch.object(m2_sourcing,"run",side_effect=wait) as search:
            result=m1.execute(self.base,"ask","请做一个按一下按钮就上下摆三次的电动玩具，采购只用淘宝。",
                              planner=planner,max_builds=limit)
        self.assertEqual(search.call_count,1,result["message"])
        self.assertEqual(self.store.read()["revision"],0)
        return self.store.read()

    def test_gate_starts_one_design_while_browser_keeps_writing(self):
        def wait(session,state,items,terminal):
            b=m2_browser.current()
            self.assertIsNotNone(b.on_idle)
            b.on_gate(dict(platform="Taobao",query="控制板"),"sign_in_requested")
            b.on_idle(4)
            self.assertFalse(self.entered.is_set())
            b.on_idle(13)
            b.on_idle(20)
            self.assertTrue(self.entered.wait(5))
            self.assertIn("登录",self.store.read()["work"]["step"])
            state["work"]["trace"].append(dict(action="cua",stage="detail",status="read"))
            state["work"]["metrics"]["tokens"]["output_tokens"]=9
            state["work"]["sourcing"]={"part:cpu":{"note":"浏览器后来写入"}}
            session.save(state)
            self.release.set()
            until=monotonic()+30
            while monotonic()<until:
                b.on_idle(30)
                if state["work"].get("ready"):
                    break
                sleep(.05)
            self.assertTrue(state["work"].get("ready"),state["events"][-2:])
            self.assertEqual(state["work"]["attempt"],1)
            b.on_idle(40)
            return 1
        result=self.run_case(wait)
        work=result["work"]
        self.assertEqual(len(self.child),1)
        self.assertEqual(self.child[0]["remaining_tools"],0)
        self.assertFalse(set(self.child[0]["operations"]) & {"source","publish","tools"})
        self.assertTrue(any(t["action"]=="cua" for t in work["trace"]))
        self.assertEqual(work["metrics"]["tokens"]["output_tokens"],23)
        self.assertEqual(work["metrics"]["builds"],1)
        self.assertEqual(work["sourcing"]["part:cpu"]["note"],"浏览器后来写入")
        self.assertTrue(work["ready"])
        self.assertEqual(work["max_builds"],3)

    def test_fresh_market_receipts_force_recheck_before_release(self):
        def wait(session,state,items,terminal):
            b=m2_browser.current()
            b.on_idle(18)
            self.assertTrue(self.entered.wait(5))
            state["purchase"]["refresh_due"]={"test":["Taobao"]}
            session.save(state)
            self.release.set()
            return 1
        state=self.run_case(wait)
        self.assertEqual(len(self.child),1)
        self.assertEqual(state["work"]["attempt"],2)
        self.assertEqual(state["work"]["metrics"]["builds"],2)
        self.assertTrue(any("复查" in e.get("notice","") for e in state["work"]["observations"]))

    def test_do_not_consume_last_build(self):
        def wait(session,state,items,terminal):
            self.assertIsNone(m2_browser.current().on_idle)
            return 0
        state=self.run_case(wait,limit=1)
        self.assertFalse(self.child)
        self.assertEqual(state["work"]["attempt"],0)

    def test_browser_timer_and_real_sourcing_yield_only_one_trial(self):
        self._browser_gate(False)

    def test_quota_in_trial_stops_current_probe_before_second_item(self):
        self._browser_gate(True)

    def _browser_gate(self,quota):
        # The helper supplies a hand-off, then an unverified result. No browser
        # or real identity is needed to test JSONL, idle detection and resume.
        helper="""
import sys,json,time
for n,line in enumerate(sys.stdin):
    row=json.loads(line)
    with open(sys.argv[1],"a") as audit:
        audit.write("x")
    if not n:
        print(json.dumps(dict(event="gate",platform="Taobao",reason="sign_in_requested")),flush=True)
        time.sleep(1.3)
    print(json.dumps(dict(event="result",result=dict(platform="Taobao",query=row["query"],
                         status="no_results",candidates=[]))),flush=True)
"""
        calls=self.base.parent/"rows"
        def launch():
            return subprocess.Popen([sys.executable,"-X","utf8","-c",helper,str(calls)],stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                    creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        def plan(ctx):
            if "parallel_design" in ctx:
                self.child.append(ctx)
                if quota:
                    from zhizao.codex_backend import QuotaUnavailable
                    raise QuotaUnavailable("模型配额停止")
                return proposal(),{}
            if not self.views:
                self.views.append(ctx)
                return self.source,{}
            raise ValueError("检查到这里")
        with patch("zhizao.m1_gate_draft.WAIT_SECONDS",.25), patch.object(m2_browser,"_start",launch), \
                patch.dict("os.environ",{"ZHIZAO_TAOBAO_MODE":"cua"}):
            result=m1.execute(self.base,"ask","做一个按一下按钮就上下摆三次的电动玩具，只在淘宝采购。",
                              planner=plan,max_builds=3)
        state=self.store.read()
        self.assertEqual(len(self.child),1,result["message"])
        self.assertEqual(state["revision"],0)
        if quota:
            self.assertEqual(result["status"],"paused",result["message"])
            self.assertEqual(calls.read_text(),"x")
            self.assertEqual(len(self.views),1)
            self.assertEqual(state["work"]["attempt"],0)
            return
        self.assertEqual(len(state["work"]["sourcing"]),4)
        self.assertEqual([e["name"] for e in state["events"] if e["name"].startswith("gate_draft")],
                         ["gate_draft_start","gate_draft_end"])
        self.assertEqual(state["work"]["attempt"],2)
        self.assertTrue(state["work"]["ready"])

    def test_cancelled_parent_never_receives_speculative_design(self):
        def wait(session,state,items,terminal):
            b=m2_browser.current()
            b.on_idle(14)
            self.assertTrue(self.entered.wait(5))
            m1.execute(self.base,"cancel")
            self.release.set()
            b.check()
        saved=self.run_case(wait)
        self.assertEqual(saved["last_status"],"cancelled")
        self.assertIsNone(saved["work"])
        self.assertFalse(saved["history"])

    def test_pause_terminates_only_the_registered_worker_and_reserves_attempt(self):
        import threading
        started=Event()
        children=[]
        def held_build(*args,**kwargs):
            proc=subprocess.Popen([sys.executable,"-c","import time; time.sleep(40)"],
                                  creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            children.append(proc)
            try:
                m1.m1_geometry._child_watcher.get()(proc)
                started.set()
                proc.wait(timeout=10)
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
            raise ValueError("停止试排")
        def wait(session,state,items,terminal):
            b=m2_browser.current()
            b.on_idle(14)
            self.release.set()
            self.assertTrue(started.wait(6))
            m1.execute(self.base,"pause")
            b.check()
        with patch.object(m1,"simulate",side_effect=held_build):
            saved=self.run_case(wait)
        self.assertEqual(saved["work"]["status"],"paused")
        self.assertEqual(saved["work"]["attempt"],1)
        self.assertFalse(saved["work"].get("ready"))
        self.assertIsNotNone(children[0].poll())
        self.assertFalse(any(t.name=="gate-draft" for t in threading.enumerate()))

    def test_interrupted_purchase_does_not_rebind_the_ready_draft(self):
        def wait(session,state,items,terminal):
            b=m2_browser.current()
            b.on_idle(14)
            self.release.set()
            until=monotonic()+30
            while monotonic()<until and not state["work"].get("ready"):
                b.on_idle(20)
                sleep(.04)
            self.assertTrue(state["work"].get("ready"))
            state["purchase"]["refresh_due"]={"test":["Taobao"]}
            session.save(state)
            raise RuntimeError("用量不足")
        saved=self.run_case(wait)
        self.assertEqual(saved["work"]["status"],"paused")
        self.assertNotEqual(saved["work"]["built_order"],m1._bill_version(saved))
        self.assertFalse(m1.candidate_view(self.store,saved)["trial"]["available"])

    def test_fast_recovery_skips_background_work(self):
        def wait(session,state,items,terminal):
            b=m2_browser.current()
            b.on_idle(5)
            b.on_idle(0)
            return 0
        state=self.run_case(wait)
        self.assertFalse(self.child)
        self.assertNotIn("gate_draft_used",state["work"])
