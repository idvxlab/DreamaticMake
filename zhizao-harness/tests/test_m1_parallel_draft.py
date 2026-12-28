"""Exercise two independent writers on one order and checked draft, without browsing."""
from pathlib import Path
from copy import deepcopy
from tempfile import TemporaryDirectory
import os
import unittest
from unittest.mock import patch

from test_integrated_build import ASK, proposal
from zhizao import m1, m2_order, m2_discovery
from zhizao.m1_store import Store


class Draft(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name)/"trial"
        self.store=Store(self.base)
        items=[dict(part=p,name=n,quantity="1 件",detail="待核实",line=0,specs=[],specified="",urls=[])
               for p,n in (("cpu","控制板"),("drive","驱动器"),("push","按钮"))]
        self.source=dict(action="source",message="备料",purchases=items,layout=proposal()["layout"])
        def plan(ctx):
            if ctx.get("coordination",{}).get("layout"):
                raise ValueError("中断建模")
            return self.source,{}
        with patch.object(m2_discovery,"_probe",return_value={"status":"cua_target_changed"}):
            result=m1.execute(self.base,"ask",ASK+"，后续只用淘宝",planner=plan,max_builds=2)
        self.assertTrue(result["purchase"],result["message"])
        with self.store.lock():
            state=self.store.read()
            job=m2_order.new_job(state,result["purchase"],None)
            job["pid"]=os.getpid()
            self.token=job["token"]
            self.job_id=job["run_id"]
            self.store.save(state)

    def test_independent_build_keeps_live_receipts(self):
        def plan(ctx):
            self.assertIn("parallel_design",ctx)
            with self.store.lock():
                state=self.store.read()
                state["purchase_job"]["step"]="正在读商品页"
                state["purchase"]["refresh_due"]=[1]
                self.store.save(state)
            return proposal(),{}
        result=m1.execute(self.base,"resume",planner=plan,request_id="independent")
        self.assertEqual(result["status"],"waiting",result["message"])
        saved=self.store.read()
        self.assertTrue(saved["work"]["ready"])
        self.assertEqual(saved["work"]["attempt"],1)
        self.assertEqual(saved["work"]["max_builds"],2)
        self.assertEqual(saved["revision"],0)
        self.assertEqual(saved["purchase_job"]["token"],self.token)
        self.assertEqual(saved["purchase_job"]["step"],"正在读商品页")
        self.assertEqual(saved["purchase"]["refresh_due"],[1])
        self.assertIn("变化",saved["receipts"]["independent"]["message"])
        # An update with no fitted dimensions still invalidates the packet.
        # The next protected resume must check again without another search.
        checked=m1.execute(self.base,"resume",self.job_id,planner=lambda ctx:self.fail("unexpected model"))
        self.assertEqual(checked["status"],"waiting",checked["message"])
        current=self.store.read()
        self.assertEqual(current["work"]["attempt"],2)
        self.assertEqual(current["work"]["built_order"],m1._bill_version(current))
        self.assertFalse(checked["work"]["parallel_available"])

    def _last_build(self):
        result=m1.execute(self.base,"resume",self.job_id,max_builds=1,planner=lambda ctx:(proposal(),{}))
        self.assertEqual(result["status"],"waiting",result["message"])
        self.assertEqual(result["completion"]["state"],"review")
        self.assertFalse(result["work"]["candidate"]["previous"])
        self.assertEqual(result["completion"]["remaining_builds"],0)
        return result["work"]["candidate"]["id"]

    def test_cap_hides_stale_candidate_but_explicit_extension_can_recheck(self):
        original=self._last_build()
        with self.store.lock():
            s=self.store.read()
            s["purchase"]["refresh_due"]=[1]
            self.store.save(s)
        snapshot=self.store.read()
        result=m1.execute(self.base,"status")
        self.assertEqual(result["completion"]["state"],"limit")
        self.assertFalse(result["completion"]["checked_candidate"])
        self.assertIn("采购",result["work"]["step"])
        self.assertFalse(result["work"]["parallel_available"])
        self.assertTrue(result["work"]["candidate"]["previous"])
        self.assertFalse(result["work"]["candidate"]["trial"].get("available"))
        self.assertEqual(snapshot,self.store.read())
        with self.assertRaisesRegex(ValueError,"采购"):
            m1.checked_candidate(self.store,snapshot)
        no_model=lambda ctx:self.fail("不应重新规划")
        stopped=m1.execute(self.base,"resume",self.job_id,planner=no_model)
        self.assertEqual(stopped["status"],"blocked")
        self.assertIn("上限",stopped["message"])
        self.assertIn("采购",stopped["message"])
        frozen=self.store.read()
        self.assertFalse(frozen["work"]["ready"])
        self.assertEqual(frozen["work"]["reference"]["id"],original)
        self.assertEqual(frozen["purchase"],snapshot["purchase"])
        self.assertEqual(frozen["purchase_job"],snapshot["purchase_job"])
        result=m1.execute(self.base,"resume",self.job_id,planner=no_model,max_builds=2)
        self.assertEqual(result["completion"]["state"],"review",result["message"])
        self.assertEqual(result["work"]["attempt"],2)
        self.assertFalse(result["work"]["candidate"]["previous"])
        self.assertNotEqual(result["work"]["candidate"]["id"],original)
        self.assertEqual(self.store.read()["purchase"],snapshot["purchase"])

    def test_old_checker_after_buyer_pauses_preserves_order_at_cap(self):
        original=self._last_build()
        m1.execute(self.base,"purchase_pause",self.job_id)
        before=self.store.read()
        with patch.object(m1,"_CHECKER_REVISION","later"):
            status=m1.execute(self.base,"status")
            self.assertTrue(status["work"]["candidate"]["previous"])
            self.assertIn("规则",status["completion"]["reason"])
            with self.assertRaisesRegex(ValueError,"检查规则"):
                m1.checked_candidate(self.store,before)
            result=m1.execute(self.base,"resume",planner=lambda ctx:self.fail())
        self.assertEqual(result["status"],"blocked")
        self.assertEqual(result["work"]["candidate"]["id"],original)
        self.assertEqual(before["purchase"],self.store.read()["purchase"])
        self.assertEqual(before["purchase_job"],self.store.read()["purchase_job"])
        self.assertEqual(self.store.read()["revision"],0)

    def test_new_round_from_paused_expired_draft_keeps_layout_and_original_order(self):
        self._last_build()
        m1.execute(self.base,"purchase_pause",self.job_id)
        m1.execute(self.base,"pause")
        with self.store.lock():
            s=self.store.read()
            s["purchase"]["refresh_due"]=[1]
            self.store.save(s)
        self.assertEqual(m1.execute(self.base,"status")["completion"]["state"],"limit")
        self.assertTrue(m1._same_offline_draft(s["work"],s["purchase"]))
        for change in (dict(offline=False),dict(revision=12),dict(batch="other"),dict(history=[{}]),
                       dict(items=s["purchase"]["items"][:-1]),dict(platforms=["JD"])):
            self.assertFalse(m1._same_offline_draft(s["work"],dict(s["purchase"],**change)))
        def plan(ctx):
            saved=self.store.read()["work"]
            self.assertEqual(saved["order_id"],s["purchase"]["batch"])
            self.assertEqual(saved["requests"][:-1],s["work"]["requests"])
            self.assertEqual(saved["draft"],s["work"]["draft"])
            self.assertTrue(ctx["coordination"]["layout"])
            self.assertEqual(saved["attempt"],0)
            self.assertFalse(saved.get("ready"))
            raise ValueError("确认新一轮上下文后停止")
        with patch.object(m2_discovery,"_probe",side_effect=AssertionError):
            result=m1.execute(self.base,"ask","沿用当前方案，根据新清单继续设计并复核装配。",planner=plan)
        self.assertIn("确认新一轮上下文后停止",result["message"])
        self.assertEqual(self.store.read()["revision"],0)

    def test_receipt_moved_to_history_cannot_restore_pre_search_signature(self):
        s=self.store.read()
        work=s["work"]
        m2_order.bind(work,s["purchase"])
        before=deepcopy(s["purchase"])
        before.pop("history",None)
        before["receipts"]=[]
        s["purchase"]=deepcopy(before)
        original=m1._bill_version(s)
        s["purchase"]["receipts"]=[["new-proof","digest"]]
        self.assertNotEqual(original,m1._bill_version(s))
        m2_order.save_record(s,work,deepcopy(before),before["entry"])
        self.assertEqual(s["purchase"]["receipts"],[])
        self.assertTrue(s["purchase"]["history"])
        self.assertNotEqual(original,m1._bill_version(s))

    def test_cannot_browse_or_publish(self):
        for decision in (self.source,dict(action="publish",message="已完成")):
            with patch.object(m2_discovery,"_probe",side_effect=AssertionError):
                result=m1.execute(self.base,"resume",planner=lambda ctx:(decision,{}))
            self.assertEqual(result["status"],"blocked",result["message"])
            self.assertEqual(self.store.read()["purchase_job"]["token"],self.token)
            self.assertEqual(self.store.read()["revision"],0)

    def test_pause_design_only(self):
        def plan(ctx):
            wk=m1.execute(self.base,"status")["work"]
            self.assertTrue(wk["parallel_draft"])
            self.assertEqual(len(wk["run_id"]),32)
            self.assertEqual(m1.execute(self.base,"pause","wrong")["status"],"stale_order")
            m1.execute(self.base,"pause",wk["run_id"])
            self.assertEqual(m1.execute(self.base,"pause",wk["run_id"])["status"],"stale_order")
            return proposal(),{}
        self.assertTrue(m1.execute(self.base,"status")["work"]["parallel_available"])
        m1.execute(self.base,"resume",self.job_id,planner=plan)
        saved=self.store.read()
        self.assertEqual(saved["work"]["status"],"paused")
        self.assertEqual(saved["purchase_job"]["token"],self.token)
        self.assertEqual(saved["work"]["attempt"],0)

    def test_old_parallel_start_never_runs_a_normal_session(self):
        m1.execute(self.base,"purchase_pause",self.job_id)
        reply=m1.execute(self.base,"resume",self.job_id,planner=lambda ctx:self.fail("unexpected launch"))
        self.assertEqual(reply["status"],"stale_order")
        self.assertFalse(reply["work"]["parallel_available"])

    def test_wrong_job(self):
        with self.store.lock():
            state=self.store.read()
            state["purchase_job"]["batch"]="unrelated"
            self.store.save(state)
        with self.assertRaisesRegex(ValueError,"采购正在运行"):
            m1.execute(self.base,"resume",planner=lambda ctx:self.fail())

    def test_transient_windows_read_handle_retry_keeps_generation(self):
        previous=self.store.read()
        failure=PermissionError("active reader")
        failure.winerror=5
        original=os.replace
        calls=[]
        def replace(src,dst):
            calls.append(src)
            if len(calls)==1:
                raise failure
            original(src,dst)
        with patch("zhizao.m1_store.os.replace",side_effect=replace):
            self.store.save(previous)
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[0],calls[1])
        self.assertEqual(self.store.read()["_generation"],previous["_generation"])
        self.assertEqual(self.store.read()["purchase_job"]["token"],self.token)
