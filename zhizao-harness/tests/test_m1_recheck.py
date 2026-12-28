"""A replacement packet must come from verified design inputs, never run a new planner."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from zhizao import m1,m6_trial,m1_integration
from zhizao.m1_store import Store
from test_integrated_build import ASK,proposal


class LocalMaterials(TestCase):
    def test_old_release_needs_unambiguous_line_and_original_digest(self):
        item=dict(name="按钮",part="switch",quantity="1件",detail="用户已有。",line=1,
                  specs=[],query="按键",specified="",urls=[])
        row=dict(line=1,name=item["name"],part=item["part"],needed=item["quantity"],selection_note=item["detail"])
        record=dict(revision=1,project="toy",buy=[row])
        sources={"line:1":dict(item,urls=["https://invalid.example"],study={"verified":True})}
        report=dict(revision=1,project="toy",trial={"available":True},requirements=[{"text":"不上电商"}],
                    integration=dict(revision=1,project="toy",bill_hash=m1_integration._bill_hash([item])),
                    resources=dict(sourcing=sources))
        read=m1_integration.local_materials
        self.assertEqual(read(report,record),[item])
        self.assertFalse(read(report,dict(record,revision=2)))
        self.assertFalse(read(report,dict(record,buy=[dict(row,needed="2件")])))
        self.assertFalse(read(dict(report,requirements=[{"text":"上京东查"}]),record))
        sources["another"]=deepcopy(sources["line:1"])
        self.assertFalse(read(report,record))
        report["integration"]["local_materials"]=[dict(item,urls=["https://invalid.example"],stock=50)]
        self.assertEqual(read(report),[item])
        report["integration"]["local_materials"][0]["query"]="新词"
        self.assertFalse(read(report,record))

    def test_recheck_does_not_grant_shopping_or_require_a_planner(self):
        with TemporaryDirectory() as temp:
            project=Path(temp)/"toy"
            build=proposal()
            build["systems"].update(connection="先断开运行电源再接下载线。",prints=[
                dict(part=key,material="PLA",up="+Z") for key in ("base","arm")])
            items=[dict(part=pid,name=name,line=0,quantity="1件",detail="用户已有。",specs=[],urls=[],specified="")
                   for pid,name in (("cpu","控制器"),("drive","舵机"),("push","按钮"),("power","电源"))]
            actions=iter([dict(action="source",layout=build["layout"],purchases=items,message="离线列备料"),
                          build,dict(action="publish",message="完成")])
            published=m1.execute(project,"ask",ASK+"，不上电商。",planner=lambda ctx:(next(actions),{}))
            self.assertEqual(published["status"],"published",published["message"])
            store=Store(project)
            original=m1.current(store,store.read())
            self.assertFalse(store.read().get("purchase"))
            self.assertEqual(len(m1_integration.local_materials(original)),4)
            again=m1.execute(project,"recheck",expected=1,request_id="local-copy",
                             planner=lambda ctx:self.fail("local recheck invoked planner"))
            self.assertEqual(again["status"],"published",again["message"])
            self.assertFalse(store.read().get("purchase"))
            self.assertEqual(m1.current(store,store.read())["integration"]["bill_hash"],original["integration"]["bill_hash"])
            self.assertTrue(store.verify(store.read(),1)["ok"])


class Regenerate(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root=Path(tmp.name)/"initial"/"product"
        build=proposal()
        build["assumptions"]=["保留 20mm 引线，旧版 1100 至 1800µs及20°仅为暂定，核对接口极性。"]
        build["systems"].update(connection="先断开运行电源再接下载线。",prints=[
            dict(part=key,material="PLA",up="+Z") for key in ("base","arm")])
        items=[dict(part=pid,name=name,line=0,quantity="1件",detail="核实安装尺寸",specs=[],urls=[],specified="")
               for pid,name in (("cpu","控制器"),("drive","舵机"),("push","按钮"),("power","电源"))]
        actions=iter([dict(action="source",layout=build["layout"],purchases=items,message="离线列备料"),
                      build,dict(action="publish",message="完成")])
        result=m1.execute(cls.root,"ask",ASK,planner=lambda ctx:(next(actions),{}))
        if result["status"]!="published":
            raise AssertionError(result["message"])

    def setUp(self):
        from shutil import copytree
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)/"product"
        copytree(self.root,self.folder)
        self.store=Store(self.folder)
        self.prior=self.store.read()
        self.old=m1.current(self.store,self.prior)
        if not self.old.get("trial",{}).get("available"):
            from unittest import SkipTest
            if self.old["systems"]["firmware"]["compile"]["status"]!="pass":
                raise SkipTest("requires MicroPython compiler")
            self.fail(str(self.old.get("trial")))

    def recheck(self,**kw):
        return m1.execute(self.folder,"recheck",expected=kw.get("revision",1),request_id="regen",
                          planner=lambda ctx:self.fail("should never call planner"))

    def test_new_project_recovers_only_the_verified_offline_inputs(self):
        original=self.store.folder(self.prior)
        target=Store(self.folder.parent/"replica")
        self.prior["purchase"]["items"][0].update(urls=["https://invalid.example/"],chosen="old")
        self.store.save(self.prior)
        result=m1.execute(target.base,"rebuild",str(original/"design.json"),
                          planner=lambda ctx:self.fail("offline rebuild cannot run a planner"))
        self.assertEqual(result["status"],"published",result["message"])
        state=target.read()
        report=m1.current(target,state)
        self.assertEqual(report["rebuild_origin"]["project"],"product")
        self.assertEqual(report["rebuild_origin"]["manifest_sha256"],self.prior["history"][0]["sha256"])
        self.assertEqual(report["integration"]["bill_hash"],self.old["integration"]["bill_hash"])
        self.assertEqual(report["integration"]["layout"],self.old["integration"]["layout"])
        self.assertEqual(report["workshop"]["counts"]["verified"],0)
        self.assertTrue(report["trial"]["available"])
        self.assertTrue(state["purchase"]["offline"])
        self.assertNotEqual(self.prior["purchase"]["batch"],state["purchase"]["batch"])
        self.assertFalse(state["purchase"]["receipts"])
        self.assertFalse(state["purchase"]["items"][0]["urls"])
        self.assertNotIn("chosen",state["purchase"]["items"][0])
        self.assertTrue(self.store.verify(self.prior)["ok"])

    def test_bound_mass_revises_without_unlocking_then_rebuilds_as_a_design_input(self):
        source = "离线保持原设计、采购清单、外形、运动和接线不变，按摆臂单件 4.2 g 复核载荷并更新试制包。"
        build = deepcopy(self.old["design"])
        build.update(action="build", message="复核指定载荷",rules=[])
        build["systems"]["moving_masses"] = [
            dict(part="arm",mass_g=4.2,basis="user",revision=2,quote="摆臂单件 4.2 g")]
        actions = iter([build,dict(action="publish",message="交付")])
        updated = m1.execute(self.folder,"ask",source,planner=lambda ctx:(next(actions),{}))
        self.assertEqual(updated["status"],"published",updated["message"])
        state = self.store.read()
        source_report = m1.current(self.store,state)
        self.assertEqual(source_report["motion_preservation"]["status"],"pass")
        self.assertEqual(source_report["design"]["motion"],self.old["design"]["motion"])
        self.assertEqual(source_report["design"]["systems"]["control"],self.old["design"]["systems"]["control"])
        self.assertEqual(source_report["design"]["rules"],self.old["design"]["rules"])
        self.assertEqual(source_report["systems"]["drive_load"]["channels"][0]["included"][0]["basis"],"用户指定载荷")
        target = Store(self.folder.parent/"replica")
        path = self.store.folder(state)/"design.json"
        copied = m1.execute(target.base,"rebuild",str(path),planner=lambda ctx:self.fail("复建不可调用模型"))
        self.assertEqual(copied["status"],"published",copied["message"])
        for rev in (1,2):
            if rev == 2:
                result = m1.execute(target.base,"recheck",expected=1,request_id="rebind",
                                    planner=lambda ctx:self.fail("复核不可调用模型"))
                self.assertEqual(result["status"],"published",result["message"])
            current = m1.current(target,target.read())
            self.assertEqual(current["revision"],rev)
            self.assertNotIn(source,str(current["requirements"]))
            self.assertFalse(current["facts"])
            term = current["systems"]["drive_load"]["channels"][0]["included"][0]
            self.assertEqual((term["basis"],term["origin_revision"],term["mass_g"]),("原项目指定载荷",2,4.2))
            self.assertNotIn("measured_revision",term)
        self.assertTrue(self.store.verify(state)["ok"])

    def test_wrong_bill_and_failed_rebuild_never_commit_a_queue(self):
        original=self.store.folder(self.prior)
        target=Store(self.folder.parent/"failed")
        with patch("zhizao.m1_rebuild.validate",side_effect=ValueError("复建清单不符")):
            result=m1.execute(target.base,"rebuild",str(original/"design.json"))
        self.assertEqual(result["status"],"blocked",result["message"])
        self.assertIn("复建清单不符",result["message"])
        self.assertNotIn("purchase",target.read())
        self.assertEqual(target.read()["revision"],0)
        self.prior["purchase"]["items"][0]["quantity"]="999件"
        self.store.save(self.prior)
        with self.assertRaisesRegex(ValueError,"本版离线清单"):
            m1.execute(self.folder.parent/"other","rebuild",str(original/"design.json"))

    def test_weight_updates_this_release_without_touching_stl_and_replays_once(self):
        from zhizao import m1_weighing
        prior=m1.view(self.store,self.prior)
        self.assertEqual([p["part"] for p in prior["weighable_parts"]],["arm"])
        first=prior["systems"]["drive_load"]["channels"][0]
        row=dict(revision=1,release=self.prior["history"][0]["sha256"],test_id="fit",operator="隔离夹具",
                 text="  模拟去支撑后的单件，非实物  ",outcome="observed",weighing=dict(part="arm",mass_g=3.75))
        def record(uid,data):
            return m1.execute(self.folder,"trial_record",json.dumps(data),expected=1,request_id=uid)
        for change in (dict(test_id="unloaded"),dict(outcome="pass"),dict(outcome="fail"),
                       *[dict(weighing=v) for v in ({"part":"base","mass_g":1},[],None,{"part":"arm"},
                          {"part":"arm","mass_g":1,"basis":"我指定"},
                          *[dict(part="arm",mass_g=g) for g in (0,-.1,True,"0.2",None,1000001,.0001)])]):
            with self.subTest(change=change),self.assertRaises(ValueError):
                record("invalid-weight",{**row,**change})
        after=record("weigh-arm",row)
        self.assertEqual(after["facts"][-1]["text"],row["text"])
        self.assertEqual(after["facts"][-1]["weighing"]["mass_g"],3.75)
        self.assertEqual(after["facts"][-1]["parts"],["arm"])
        self.assertEqual(after["systems"]["drive_load"]["channels"][0],first)
        load=after["measured_drive_load"]["channels"][0]
        self.assertEqual(load["status"],"pending")
        self.assertEqual(load["included"][0]["mass_g"],3.75)
        self.assertEqual(load["included"][0]["measured_revision"],1)
        self.assertEqual(after["weighable_parts"][0]["basis"],"操作者实测")
        self.assertEqual(after["trial_results"]["fit"]["outcome"],"observed")
        self.assertTrue(self.store.verify(self.store.read())["ok"])
        with patch("zhizao.m1_geometry._run_worker",side_effect=AssertionError("read ran CAD")):
            self.assertTrue(record("weigh-arm",row)["replayed"])
            state=self.store.read()
            self.assertEqual(len(state["facts"]),1)
            self.assertEqual(m1.view(self.store,state)["measured_drive_load"],after["measured_drive_load"])
            stale=deepcopy(state)
            stale["measured_load"]["load"]["channels"][0]["included"][0]["mass_g"]=9999
            self.assertNotIn("measured_drive_load",m1.view(self.store,stale))
            stale=deepcopy(state)
            stale["facts"][0]["release"]="different"
            self.assertNotIn("measured_drive_load",m1.view(self.store,stale))
        again=record("weigh-again",dict(row,weighing=dict(part="arm",mass_g=7.5)))
        load2=again["measured_drive_load"]["channels"][0]
        self.assertEqual(len(again["facts"]),2)
        self.assertAlmostEqual(load2["partial_torque_n_mm"],2*load["partial_torque_n_mm"])
        copy=deepcopy(self.old)
        copy.update(revision=2,facts=again["facts"])
        self.assertEqual(m1_weighing.retained(copy)["arm"]["mass_g"],7.5)
        with patch.dict(copy["systems"]["prints"]["arm"]["estimates"],duration="16m 23s"):
            self.assertEqual(m1_weighing.retained(copy)["arm"]["mass_g"],7.5)
        for key,value in (("stl_sha256","other"),("material","ABS"),("process",{}),("up","-Z")):
            with patch.dict(copy["systems"]["prints"]["arm"],{key:value}):
                self.assertEqual(m1_weighing.retained(copy),{})
        self.assertNotIn("measured_drive_load",m1_weighing.projection(self.store.read(),copy))
        self.assertEqual(m1.current(self.store,self.store.read()),self.old)
        issued=self.calibrate(self.observe_servo())
        self.assertEqual(issued["status"],"published",issued["message"])
        self.assertNotIn("measured_drive_load",issued)
        self.assertFalse(issued["trial_results"])
        term=issued["systems"]["drive_load"]["channels"][0]["included"][0]
        self.assertEqual((term["measured_revision"],term["mass_g"]),(1,7.5))
        with ZipFile(self.store.folder(self.store.read())/"trial.zip") as kit:
            self.assertIn("r001 操作者称量",kit.read("workshop.md").decode("utf-8"))
            self.assertNotIn("模拟去支撑后的单件",str(json.loads(kit.read("workshop.json"))))
        with self.assertRaises(ValueError):
            m1.execute(self.folder,"trial_record",json.dumps(row),expected=2,request_id="superseded")

    @patch("zhizao.m1_head_options.notes",return_value={1:"安装前核对螺钉头部空间。"})
    def test_visual_online_prepares_jd_without_dispatch_and_preserves_release(self,notes):
        from test_supervised_visual import live
        from zhizao import m2_browser,m2_order,m2_sourcing
        # A JD-only bill can have the exact same displayed rows on both sides.
        self.prior["purchase"]["platforms"]=["JD"]
        self.store.save(self.prior)
        args=(self.folder,"purchase_visual_online")
        before=m1.view(self.store,self.prior)["purchase"]
        self.assertEqual(before["items"][0]["seat_note"],notes.return_value[1])
        with patch.object(m2_browser,"_start",side_effect=AssertionError),patch.object(
                m2_sourcing,"run",side_effect=AssertionError),patch.object(
                m1.ProcurementSession,"run_order",side_effect=AssertionError),patch.object(live,"log"):
            result=m1.execute(*args,before["id"],expected=1,request_id="visual")
            self.assertEqual(result["status"],"prepared")
            self.assertEqual(result["study_channels"],[])
            self.assertEqual(result["purchase_check"]["scope"],"release")
            self.assertEqual(result["purchase_check"]["sheet"],result["purchase"]["id"])
            self.assertNotEqual(result["purchase"]["id"],before["id"])
            self.assertEqual(result["purchase"]["items"],before["items"])
            self.assertEqual(result["procurement"]["status"],"blocked")
            saved=self.store.read()
            self.assertNotIn("purchase_job",saved)
            self.assertEqual(saved["purchase_archive"][-1],self.prior["purchase"])
            self.assertEqual(saved["purchase"]["platforms"],["JD"])
            self.assertTrue(m2_order.from_offline(saved["purchase"],self.old))
            self.assertEqual(saved["purchase"]["offline_origin"]["sheet"],before["id"])
            self.assertEqual(saved["purchase"]["receipts"],[])
            for key in ("active","history","revision","facts","work","last_run","entries","metrics"):
                self.assertEqual(saved.get(key),self.prior.get(key))
            self.assertTrue(self.store.verify(saved)["ok"])
            online=result["purchase"]["id"]
            self.assertEqual(m1.execute(self.folder,"status")["purchase"]["id"],online)
            with self.assertRaisesRegex(ValueError,"已变化"):
                live.Batch(self.store,1,before["id"],[0],2,self.fail,None)
            b=live.Batch(self.store,1,online,list(range(4)),2,self.fail,None)
            task,_,_=b.next_row()
            self.assertEqual(task._source["sheet_id"],online)
            self.assertFalse(task._visual_target["technical_online"])
            self.assertEqual(len(b.rows),4)
            replay=m1.execute(*args,before["id"],expected=1,request_id="visual")
            self.assertTrue(replay["replayed"])
            self.assertEqual(replay["receipt"]["purchase_id"],online)
            self.assertEqual(m1.execute(*args,before["id"],1,"again")["status"],"stale_order")
            with self.assertRaisesRegex(ValueError,"重复操作编号"):
                m1.execute(*args,online,1,"visual")
            self.assertEqual(saved,self.store.read())

    def test_desktop_online_explicit_taobao_prepares_only_no_background_worker(self):
        from zhizao import m2_order
        self.prior["purchase"]["platforms"]=["Taobao"]
        self.store.save(self.prior)
        old=m1.view(self.store,self.prior)["purchase"]["id"]
        args=(self.folder,"purchase_desktop_online")
        with patch.object(m1.ProcurementSession,"run_order",side_effect=AssertionError):
            for suffix in ("",":JD","@0:Taobao",":taobao",":Taobao\n"):
                self.assertEqual(m1.execute(*args,old+suffix,1,"desktop")["status"],"stale_order")
            self.assertEqual(self.store.read(),self.prior)
            result=m1.execute(*args,old+":Taobao",1,"desktop")
            self.assertEqual(result["status"],"prepared")
            self.assertNotEqual(old,result["purchase"]["id"])
            after=self.store.read()
            self.assertEqual(after["purchase"]["offline_origin"]["mode"],"desktop")
            self.assertEqual(after["purchase"]["platforms"],["Taobao"])
            self.assertEqual(after["purchase_archive"][-1],self.prior["purchase"])
            self.assertTrue(m2_order.from_offline(after["purchase"],self.old))
            self.assertFalse(after.get("purchase_job"))
            self.assertEqual(after["active"],self.prior["active"])
            self.assertTrue(m1.execute(*args,old+":Taobao",1,"desktop")["replayed"])

    def test_visual_online_rejects_non_exact_scope_and_competing_work(self):
        import os
        args=(self.folder,"purchase_visual_online")
        sheet=m1.view(self.store,self.prior)["purchase"]["id"]
        for slug,expected,request in [(sheet+suffix,1,"visual") for suffix in
                (":JD",":Taobao","@0","@0:JD","\n"," extra")]+[
                (sheet,None,"visual"),(sheet,True,"visual"),(sheet,0,"visual"),(sheet,1,None),
                ("a"*32,1,"visual"),("https://item.jd.com/123.html",1,"visual")]:
            self.assertEqual(m1.execute(*args,slug,expected,request)["status"],"stale_order")
        self.assertEqual(self.store.read(),self.prior)
        for key in ("work","purchase_job"):
            state=self.store.read()
            state["work"]=None
            state[key]={"status":"running","pid":os.getpid()}
            self.store.save(state)
            self.assertEqual(m1.execute(*args,sheet,1,"visual")["status"],"busy")
            self.assertEqual(self.store.read(),state)
        self.prior=self.store.read()
        self.prior.pop("purchase_job")
        self.prior["purchase"]["platforms"]=["Taobao"]
        self.store.save(self.prior)
        denied=m1.view(self.store,self.prior)["purchase"]["id"]
        self.assertEqual(m1.execute(*args,denied,1,"visual")["status"],"stale_order")
        self.assertEqual(self.store.read(),self.prior)
        self.prior["purchase"]["platforms"]=["JD"]
        self.prior["purchase"]["items"][0]["quantity"]="错版"
        self.store.save(self.prior)
        wrong=m1.view(self.store,self.prior)["purchase"]["id"]
        self.assertEqual(m1.execute(*args,wrong,1,"visual")["status"],"stale_order")
        self.assertEqual(self.store.read(),self.prior)

    def test_visual_online_request_is_atomic_across_callers(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        gate=Barrier(2)
        sheet=m1.view(self.store,self.prior)["purchase"]["id"]
        def prepare(_):
            gate.wait(timeout=5)
            return m1.execute(self.folder,"purchase_visual_online",sheet,1,"same-request")
        with ThreadPoolExecutor(max_workers=2) as pool:
            answers=list(pool.map(prepare,range(2)))
        self.assertEqual(sum(bool(a.get("replayed")) for a in answers),1)
        self.assertEqual(len({a["purchase"]["id"] for a in answers}),1)
        self.assertEqual(len(self.store.read()["purchase_archive"]),1)

    def test_explicit_offline_to_online_uses_real_queue_and_preserves_release(self):
        from zhizao import m2_browser,m2_study_vision,m2_sourcing
        from test_m2_study import fake,StudyHost
        import os
        start=m1.view(self.store,self.prior)
        self.assertEqual(start["study_channels"],["Taobao","JD"])
        self.assertIsNone(start["procurement"])
        key=start["purchase"]["id"]
        args=(self.folder,"purchase_study",key+":Taobao")
        self.calls=[]
        public=[]
        original=m2_sourcing.search_plan
        def plan(item,inputs,work,**opts):
            result=original(item,inputs,work,**opts)
            public.append((item["part"],result[0],bool(result[1].get("installation"))))
            return result
        with patch.object(m2_browser,"_start",side_effect=fake),patch.object(
                m2_study_vision,"decide",side_effect=lambda *a:StudyHost.review(self,*a)),patch.dict(
                os.environ,ZHIZAO_TAOBAO_MODE="cua"),patch.object(m2_sourcing,"search_plan",side_effect=plan):
            result=m1.execute(*args,expected=1,request_id="whole")
            saved=self.store.read()
            self.assertEqual(result["procurement"]["study"]["read"],4,result.get("message"))
            self.assertEqual(result["procurement"]["study"]["verified"],0)
            self.assertEqual(result["study_channels"],[])
            self.assertEqual(saved["purchase"]["platforms"],["Taobao"])
            self.assertEqual(saved["purchase"]["offline_origin"]["sheet"],key)
            self.assertNotEqual(saved["purchase"]["batch"],self.prior["purchase"]["batch"])
            self.assertEqual(saved["purchase"]["items"],self.prior["purchase"]["items"])
            self.assertTrue(any(p=="drive" and installed for p,_,installed in public))
            self.assertEqual({p for p,s in self.calls if s=="screen"},{"cpu","drive","push","power"})
            self.assertTrue(any(s=="variant" for p,s in self.calls))
            self.assertTrue(any(s=="detail" for p,s in self.calls))
            for field in ("active","history","work","facts","last_run","entries","revision"):
                self.assertEqual(saved[field],self.prior[field])
            self.assertTrue(self.store.verify(saved)["ok"])
            self.assertEqual(saved["purchase_job"]["metrics"]["builds"],0)
            self.assertTrue(m1.execute(*args,expected=1,request_id="whole")["replayed"])
            self.assertEqual(m1.execute(*args,expected=1,request_id="again")["status"],"stale_order")
            captured=[]
            def first_decision(ctx):
                captured.append(ctx)
                return {"action":"clarify","message":"核实原版接线及安装位置"},{}
            with patch.object(m2_browser,"_start",side_effect=AssertionError):
                m1.execute(self.folder,"ask","按已选商品尺寸改版，不要再联网。",planner=first_decision)
            self.assertTrue(captured)
            self.assertEqual(len(captured[0]["sourcing"]),4)
            self.assertTrue(self.store.read()["work"]["offline"])
            self.assertEqual(self.store.read()["work"]["prior_platforms"],["Taobao"])
            self.assertEqual(self.store.read()["work"]["order_id"],saved["purchase"]["batch"])

    def test_online_attempt_keeps_exact_channel_and_no_result_reissue(self):
        from zhizao import m1_integration,m2_order,m2_sourcing
        state=self.store.read()
        view=m1.view(self.store,state)
        m2_order.start_online_study(state,self.old,view["purchase"],"Taobao")
        record=state["purchase"]
        self.assertTrue(m2_order.can_reissue(record,self.old))
        self.assertTrue(m1.view(self.store,state)["servo_rebuild"])
        for request,offline,platforms in [("按选型结果调整底座",True,["Taobao"]),
                ("使用淘宝选型结果修改安装支架",True,["Taobao"]),
                ("请继续联网复核并调整设计",False,["Taobao"]),("仅在京东重新检索",False,["JD"])]:
            w=dict(revision=1,requests=[request])
            m1_integration.inherit(w,self.old,record)
            self.assertEqual(bool(w.get("offline")),offline,request)
            self.assertEqual(m2_sourcing.channels(w),platforms,request)
        record["receipts"]=[["entry","hash"]]
        self.assertFalse(m2_order.can_reissue(record,self.old))
        for field,value in [("revision",0),("platforms",["JD"]),("batch","another")]:
            self.assertFalse(m2_order.from_offline({**record,field:value},self.old))

    def test_silent_stale_or_disallowed_transition_never_touches_browser(self):
        from zhizao import m2_browser
        with patch.object(m2_browser,"_start",side_effect=AssertionError):
            state=self.store.read()
            state["purchase"]["platforms"]=["Taobao"]
            self.store.save(state)
            result=m1.view(self.store,state)
            self.assertEqual(result["study_channels"],["Taobao"])
            key=result["purchase"]["id"]
            for slug,expected,request in [(key,1,"offline"),(key+"@0",1,"solo"),(key+":JD",1,"site"),
                    (key+":Taobao",1,None),(key+":Taobao",0,"old"),(key+":Taobao@1",1,"custom"),
                    ("a"*32+":Taobao",1,"sheet")]:
                self.assertEqual(m1.execute(self.folder,"purchase_study",slug,expected,request)["status"],"stale_order")
            self.assertTrue(self.store.read()["purchase"]["offline"])
            state["purchase"]["items"][0]["quantity"]="不是原清单"
            self.assertEqual(m1.view(self.store,state)["study_channels"],[])

    def test_exact_design_preserved_without_new_shopping(self):
        with patch("zhizao.m2_sourcing.run",side_effect=AssertionError):
            report=self.recheck()
        self.assertEqual(report["status"],"published",report["message"])
        self.assertEqual(report["revision"],2)
        self.assertTrue(self.recheck()["replayed"])
        state=self.store.read()
        new=m1.current(self.store,state)
        for k in ("design","interfaces","facts"):
            self.assertEqual(new[k],self.old[k])
        self.assertEqual(self.prior["purchase"]["items"],state["purchase"]["items"])
        self.assertTrue(self.store.verify(state,1)["ok"])
        self.assertEqual(state["metrics"]["calls"],0)
        with ZipFile(self.store.folder(state)/"trial.zip") as z:
            self.assertIn(b"BENCH_PIN = 8",z.read("calibration/GPIO8/main.py"))
            self.assertEqual(json.loads(z.read("wiring.json"))["connection"],new["design"]["systems"]["connection"])
            lengths=json.loads(z.read("wiring.json"))["wire_lengths"]
            self.assertTrue(lengths)
            self.assertEqual(lengths,new["systems"]["circuit"]["wire_lengths"])
            self.assertIn("预接装入下限",(self.store.folder(state)/"workshop.md").read_text(encoding="utf8"))

    def test_changed_order_and_stale_call_refused(self):
        state=deepcopy(self.prior)
        state["purchase"]["items"][0]["quantity"]="5"
        self.store.save(state)
        for version in (1,0,None):
            with self.assertRaises(ValueError):
                self.recheck(revision=version)
        self.assertEqual(self.store.read()["revision"],1)

    def observe_servo(self,first=1700,second=1200,uid="unloaded",**extra):
        row=dict(revision=1,release=self.prior["history"][0]["sha256"],test_id="unloaded",operator="模拟台架",
                 text="  隔离夹具测试，非实物记录\n  ",outcome="observed",servo=dict(pin=8,first_us=first,second_us=second))
        result=m1.execute(self.folder,"trial_record",json.dumps({**row,**extra}),expected=1,request_id=uid)
        self.assertEqual(result["revision"],1)
        return result["facts"][-1]["fact_id"]

    def calibrate(self,fact,uid="revise",revision=1):
        return m1.execute(self.folder,"calibrate",fact,expected=revision,request_id=uid,
                          planner=lambda ctx:self.fail("the declared correction cannot call a planner"))

    def test_observation_does_not_edit_files_until_requested_then_recompile_and_keep_original(self):
        with patch("zhizao.m2_sourcing.run",side_effect=AssertionError):
            key=self.observe_servo()
            self.assertEqual(self.store.read()["active"],self.prior["active"])
            result=self.calibrate(key)
        self.assertEqual(result["status"],"published",result["message"])
        self.assertEqual(result["revision"],2)
        self.assertTrue(self.calibrate(key)["replayed"])
        state=self.store.read()
        new=m1.current(self.store,state)
        old=deepcopy(self.old["design"])
        old["systems"]["control"]["outputs"][0].update(reverse=True,low_us=1200,high_us=1700)
        self.assertEqual(new["design"],old)
        self.assertEqual(new["facts"][0]["revision"],1)
        self.assertEqual(new["servo_settings"][0]["fact_id"],key)
        from zhizao import m1_servo
        later=deepcopy(new)
        later.pop("servo_settings")
        m1_servo.retain(new,later)
        self.assertEqual(new["servo_settings"],later.pop("servo_settings"))
        later["design"]["systems"]["control"]["outputs"][0]["reverse"]=False
        later["systems"]["firmware"]["outputs"][0]["reverse"]=False
        with self.assertRaisesRegex(ValueError,"实测端点"):
            m1_servo.retain(new,later)
        later["interfaces"]["drive"]={"version":"8"*64}
        m1_servo.retain(new,later)
        self.assertNotIn("servo_settings",later)
        self.assertEqual(new["facts"][0]["text"],"  隔离夹具测试，非实物记录\n  ")
        self.assertFalse(result["trial_results"])
        self.assertEqual(result["servo_channels"][0]["limits_us"],[1200,1700])
        self.assertTrue(result["servo_channels"][0]["reverse"])
        self.assertNotIn("1800",str(result["assumptions"]))
        self.assertIn("保留 20mm",str(result["assumptions"]))
        self.assertTrue(self.store.verify(state,1)["ok"])
        fw=new["systems"]["firmware"]
        self.assertEqual(fw["compile"]["status"],"pass")
        self.assertFalse(fw["uploaded"] or fw["tested_on_board"])
        self.assertEqual(fw["calibration"]["channels"][0]["start_us"],1700)
        self.assertEqual(self.prior["purchase"]["items"],state["purchase"]["items"])
        self.assertNotEqual(fw["source_sha256"],self.old["systems"]["firmware"]["source_sha256"])
        with ZipFile(self.store.folder(state)/"trial.zip") as z:
            self.assertIn(b"BENCH_PIN = 8",z.read("calibration/GPIO8/main.py"))
            for f in z.namelist():
                self.assertNotIn("隔离夹具测试".encode(),z.read(f))
            self.assertEqual(json.loads(z.read("workshop.json"))["physical_status"],"untested")
            guide=z.read("workshop.md").decode("utf-8")
            self.assertNotIn("1100 至 1800",guide)
            self.assertIn("0° 对应 1700 μs",guide)
            self.assertIn("核对接口极性",guide)
        with self.assertRaises(ValueError):
            self.calibrate(key,"other",2)

    def test_resume_calibration_reconstructs_only_the_recorded_mapping(self):
        key=self.observe_servo()
        with patch.object(m1.Session,"run",return_value=None):
            self.calibrate(key)
        m1.execute(self.folder,"pause")
        state=self.store.read()
        state["work"]["draft"]["parts"]=[]
        state["work"]["attempt"]=1
        self.store.save(state)
        with self.assertRaisesRegex(ValueError,"构建次数"):
            m1.execute(self.folder,"resume")
        result=m1.execute(self.folder,"resume",max_builds=2,
                          planner=lambda ctx:self.fail("calibration must stay offline"))
        self.assertEqual(result["status"],"published",result["message"])
        current=m1.current(self.store,self.store.read())
        self.assertEqual(current["design"]["parts"],self.old["design"]["parts"])
        self.assertEqual(current["servo_settings"][0]["fact_id"],key)

    def test_endpoint_scope_and_ambiguity_are_rejected_before_rebuild(self):
        for kw in [dict(first=1801),dict(first=1200),dict(second=1099),dict(second=1200.1),
                   dict(test_id="signals"),dict(outcome="pass"),dict(servo={"pin":8}),
                   dict(servo=dict(pin=9,first_us=1100,second_us=1800))]:
            with self.subTest(args=kw),self.assertRaises(ValueError):
                self.observe_servo(**kw)
        self.assertFalse(self.store.read()["facts"])
        first=self.observe_servo()
        same=self.observe_servo(1100,1800,"again")
        for fid in [first,same,"0"*32,""]:
            with self.assertRaises(ValueError):
                self.calibrate(fid)
        self.assertEqual(self.store.read()["revision"],1)

    def test_failed_trial_requires_review_and_cannot_auto_promote(self):
        key=self.observe_servo()
        row=dict(revision=1,release=self.prior["history"][0]["sha256"],test_id="signals",
                 operator="模拟台架",text="仅测试，波形错误",outcome="fail")
        m1.execute(self.folder,"trial_record",json.dumps(row),expected=1,request_id="failed")
        with self.assertRaisesRegex(ValueError,"失败记录"):
            self.calibrate(key)
        self.assertEqual(self.store.read()["revision"],1)

    def test_carried_failure_blocks_calibration_until_explicit_matching_retest(self):
        row=dict(revision=1,release=self.prior["history"][0]["sha256"],test_id="travel/0",
                 operator="模拟台架",text="夹具模拟，摆臂卡滞",outcome="fail")
        failed=m1.execute(self.folder,"trial_record",json.dumps(row),expected=1,request_id="jam")
        original=failed["facts"][-1]
        build=proposal()
        build["systems"]=deepcopy(self.old["design"]["systems"])
        actions=iter([build,dict(action="publish",message="设计复核完成")])
        with patch("zhizao.m2_sourcing.run",side_effect=AssertionError):
            second=m1.execute(self.folder,"ask","沿用原清单，离线复核当前设计。",planner=lambda ctx:(next(actions),{}))
        self.assertEqual(second["status"],"published",second["message"])
        self.assertEqual(second["revision"],2)
        def record(uid,**fields):
            data=dict(row,revision=2,release=second["history"][-1]["sha256"])
            data.update(fields)
            return m1.execute(self.folder,"trial_record",json.dumps(data),expected=2,request_id=uid)
        reading=record("endpoints",test_id="unloaded",outcome="observed",text="夹具模拟空载读数",
                       servo=dict(pin=8,first_us=1700,second_us=1200))
        key=reading["facts"][-1]["fact_id"]
        independent=record("separate",outcome="pass",text="单独验证另一件样品")
        self.assertEqual(independent["trial_results"]["travel/0"]["outcome"],"pass")
        self.assertTrue(independent["servo_failure"])
        self.assertFalse(independent["servo_rebuild"])
        with self.assertRaisesRegex(ValueError,"失败记录"):
            self.calibrate(key,revision=2)
        self.assertEqual(self.store.read()["revision"],2)
        retested=record("resolved",outcome="pass",text="同一夹具按同一判据复测通过",supersedes=original["fact_id"])
        self.assertFalse(retested["servo_failure"])
        self.assertTrue(retested["servo_rebuild"])
        self.assertEqual(retested["facts"][0],original)
        final=self.calibrate(key,uid="calibrated",revision=2)
        self.assertEqual(final["status"],"published",final["message"])
        self.assertEqual(final["revision"],3)

    def test_next_revision_receives_local_measurement_and_rebuilds_only_corrected_axis(self):
        from zhizao import m2_interfaces
        m2_interfaces.bind(self.store,"cpu",expected=1,description=dict(
            name="板卡夹具",scope="本项目本件",source="操作者实测",facts=dict(length_mm=6)))
        build=proposal()
        build["systems"]=deepcopy(self.old["design"]["systems"])
        next(p for p in build["parts"] if p["id"]=="cpu")["code"]="result=cq.Workplane('XY').box(6,5,4)"
        actions=iter([build,dict(action="publish",message="已重新计算")])
        calls=[]
        def planner(ctx):
            calls.append(ctx["coordination"])
            return next(actions),{}
        with patch("zhizao.m2_sourcing.run",side_effect=AssertionError):
            result=m1.execute(self.folder,"ask","沿用原清单，按测量的控制器外形改版，离线执行。",planner=planner)
        self.assertEqual(result["status"],"published",result["message"])
        self.assertEqual(calls[0]["sizing"]["cpu"]["dimensions"]["length"]["mm"],6)
        self.assertIn("base",calls[0]["recheck"]["cpu"]["parts"])
        self.assertFalse(calls[-1]["recheck"])
        state=self.store.read()
        report=m1.current(self.store,state)
        self.assertEqual(report["measurements"]["parts"]["cpu"]["local_size"],[6,5,4])
        self.assertEqual(self.old["measurements"]["parts"]["cpu"]["local_size"],[5,5,4])
        self.assertEqual(self.prior["purchase"]["items"],state["purchase"]["items"])
        self.assertTrue(self.store.verify(state,1)["ok"])

    def test_failed_regeneration_keeps_old_release_and_order(self):
        with patch.object(m6_trial,"apply",return_value={}):
            reply=self.recheck()
        self.assertEqual(reply["status"],"blocked",reply["message"])
        state=self.store.read()
        for key in ("history","active","revision","purchase"):
            self.assertEqual(self.prior[key],state[key])
        self.assertTrue(self.store.verify(state)["ok"])
