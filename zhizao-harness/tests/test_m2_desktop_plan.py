"""Read-only desktop handoff against real purchase projections. Merchant rows are fixtures."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from zhizao import m1, m1_integration, m2_desktop_plan as plan, m2_purchase, m2_visual_agent


def stamp(**offset):
    return (datetime.now(timezone.utc) + timedelta(**offset)).isoformat()


class DesktopPlan(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = m1.Store(Path(tmp.name) / "joint")
        self.item = dict(name="角度舵机", query="角度舵机 5V", part="motor", quantity="1 件",
            detail="直流供电", specified="", urls=[], specs=[dict(value="工作电压5V", basis="user")])
        slot = dict(part="motor", role="actuator", mount="base", size=[20, 10, 26], access="从上装入")
        self.layout = dict(strategy="parallel", reason="重排", adjustable="内部", slots=[slot])
        self.active = dict(project="joint", revision=1, base=0, design={"parts":[]},
                integration=dict(revision=1, project="joint", layout=self.layout,
                                 bill_hash=m1_integration._bill_hash([self.item])))
        state = self.store.read()
        state.update(purchase=dict(revision=1, source_revision=0, platforms=["JD"],
            batch="a"*32, entry=0, items=[self.item], receipts=[], notes=[]))
        stage=self.store.stage()
        (stage/"engineering.json").write_text(json.dumps(self.active),encoding="utf-8")
        self.store.publish(state,stage,0)
        self.state = self.store.read()
        self.sheet = m2_purchase.view(self.store, self.state, self.active)[1]
        task = m2_visual_agent.VisualTask.from_purchase(self.store, revision=1, sheet_id=self.sheet["id"],
            part="motor", environment="JD")
        self.path = self.store.meta / "desktop-selection"
        self.path.mkdir()
        self.row = dict(project="joint", revision=1, id=self.sheet["id"], part="motor", item=0,
            status="candidate", stage="assessed", platform="JD", source="merchant", scope=task.scope,
            query=task.goal["query"], run_id="b"*32, url="https://item.jd.com/123456789.html",
            variant="R10 标准款", heading="R10 标准款", started_at=stamp(minutes=-2),
            observed_at=stamp(minutes=-1), finished_at=stamp(), decision=dict(recommended=True),
            rows=[dict(field="工作电压", value="3.5V~6V"), dict(field="外形尺寸", value="23 × 12.2 × 29 mm")])
        self.save()

    def save(self, **edits):
        row = dict(self.row, **edits)
        (self.path / (row["run_id"]+".json")).write_text(json.dumps(row), encoding="utf-8")

    def prepare(self):
        return plan.prepare(self.store, self.store.read(), self.active, 1, self.sheet["id"])

    def interrupted(self):
        from zhizao import m2_desktop_proof as proof
        task=m2_visual_agent.VisualTask.from_purchase(self.store,revision=1,
            sheet_id=self.sheet["id"],part="motor",environment="JD",retain=False)
        details={k:self.row[k] for k in ("scope","query","variant","heading","rows","url","observed_at")}
        run=dict(status="stopped",stage="identity",reviewed=[details],source=None,
                 observed_at=None,heading=None,variant=None,rows=[],url=None)
        self.save(**run)
        self.assertEqual(self.prepare()["status"],"hold")
        proof.record(self.store,task,run)
        return run

    def test_completed_sku_survives_technical_stop_only_with_independent_proof(self):
        run=self.interrupted()
        work=self.candidates()
        ref=work["desktop_sources"][0]
        self.assertEqual(ref["variant"],self.row["variant"])
        self.assertIn("proof",ref)
        self.assertIn("工作电压：3.5V~6V",plan.context(work)["desktop_selection"][0]["parameters"])
        report=self.check(work,[31,13,24])
        self.assertTrue(report["integration"]["desktop_review"][0]["adopted"])
        plan.validate(self.store,work,report)
        self.assertFalse(plan.live(self.store,dict(ref,rows=[])))
        for change in (dict(stage="verification"),dict(stage="cancelled"),dict(stage="private"),
                       dict(stage="account_abnormal"),dict(observation="暂停选型"),dict(started_at=stamp())):
            self.save(**{**run,**change})
            self.assertEqual(self.prepare()["status"],"hold")
            self.assertFalse(plan.live(self.store,ref))
        self.save(**run)
        self.assertTrue(plan.live(self.store,ref))
        (self.store.meta/"desktop-proof"/(ref["proof"]+".json")).write_text("{}")
        self.assertEqual(self.prepare()["status"],"hold")
        self.assertFalse(plan.live(self.store,ref))

    def test_projection_cannot_relabel_fields_or_mix_variants(self):
        run=self.interrupted()
        ref=self.candidates()["desktop_sources"][0]
        original=run["reviewed"][0]
        for change in (dict(variant="R10 短款"),dict(query="其他"),dict(url="https://item.jd.com/333333333.html"),
                       dict(rows=[dict(field="工作电压",value="6V")]),dict(observed_at=stamp(minutes=-4))):
            self.save(**dict(run,reviewed=[dict(original,**change)]))
            self.assertEqual(self.prepare()["status"],"hold")
            self.assertFalse(plan.live(self.store,ref))

    def candidates(self):
        data = self.prepare()
        self.assertEqual(data["status"], "ready", data)
        work = dict(revision=1, project="joint", requests=["按选型复核"], source_items=[self.item],
                    layout=deepcopy(self.layout))
        plan.attach(self.store, work, self.active, data)
        return work

    def check(self, work, size, status="clear"):
        work["layout"]["slots"][0]["size"] = size
        tests = [dict(part="motor", status=status)]
        report = dict(design=self.active["design"], measurements={}, revision=2, checks=[],
                      integration=dict(gaps=[], risks=[], reserve_checks=tests))
        plan.review(self.store, work, self.active, report, report["integration"])
        return report

    def test_replan_must_change_capacity_then_verify_actual_box(self):
        work = self.candidates()
        self.assertTrue(work["offline"])
        self.assertEqual(work["desktop_sources"][0]["initial"]["status"], "revise")
        self.assertEqual(m1_integration.context(work, self.active)["desktop_selection"][0]["estimate"]
                         ["unordered_edges_mm"], [12.2, 23, 29])
        self.assertTrue(self.check(work, [20,10,26])["integration"]["gaps"])
        self.assertTrue(self.check(work, [31,13,24], "obstructed")["integration"]["gaps"])
        report = self.check(work, [31,13,24])
        self.assertFalse(report["integration"]["gaps"])
        self.assertTrue(report["integration"]["desktop_review"][0]["adopted"])
        plan.validate(self.store, work, report)
        self.assertEqual(m1_integration.sizing(work), {})
        self.save(observation="本人看到账号异常")
        with self.assertRaises(ValueError):
            plan.validate(self.store, work, report)

    def test_cross_version_reuse_rechecks_original_receipt_and_does_not_change_source(self):
        work = self.candidates()
        report = self.check(work, [31,13,24])
        before = deepcopy(report)
        new = dict(source_items=[self.item])
        plan.attach(self.store, new, report)
        self.assertEqual(new["desktop_sources"], work["desktop_sources"])
        self.assertNotIn("desktop_plan", new)
        changed = dict(source_items=[dict(self.item, part="different")])
        plan.attach(self.store, changed, report)
        self.assertNotIn("desktop_sources", changed)
        self.assertEqual(before, report)

    def test_requested_evidence_must_be_adopted_and_checked_on_this_revision(self):
        work = self.candidates()
        report = self.check(work, [31,13,24])
        for change in (dict(adopted=False), dict(checked_revision=1)):
            edited = deepcopy(report)
            edited["integration"]["desktop_review"][0].update(change)
            with self.assertRaises(ValueError):
                plan.validate(self.store, work, edited)
        with self.assertRaises(ValueError):
            plan.validate(self.store, dict(work, desktop_sources=[]), dict(report, integration={}))

    def test_workshop_counts_desktop_fit_separately_from_verified_offer(self):
        from zhizao import m2_supply, m6_workshop
        work = self.candidates()
        report = self.check(work, [31,13,24])
        report["integration"]["layout"] = work["layout"]
        row = m6_workshop._buy(work, 1, report)[0]
        summary = m2_supply.summarize([row])
        self.assertEqual((row["desktop_reference"], row["source_revision"]), ("JD", 1))
        self.assertEqual((row["platforms"], row["supply_status"]), ([], "design_reference"))
        self.assertEqual((summary["desktop_references"], summary["matched_listings"], summary["needs_check"]), (1, 0, 1))
        self.assertIn("试排 1 项", summary["summary"])
        self.assertNotIn("https:", json.dumps(row))
        for change in (dict(checked_revision=1), dict(adopted=False),
                       dict(source={**work["desktop_sources"][0], "observed_at":stamp(days=-2)}),
                       dict(source={**work["desktop_sources"][0], "url":"https://www.example.org/item"})):
            edited = deepcopy(report)
            edited["integration"]["desktop_review"][0].update(change)
            self.assertNotIn("desktop_reference", m6_workshop._buy(work, 1, edited)[0])
        other_site = dict(work, requests=["只在淘宝查"])
        self.assertNotIn("desktop_reference", m6_workshop._buy(other_site, 1, report)[0])

    def test_new_failure_beats_previous_candidate(self):
        self.save(run_id="d"*32, started_at=stamp(), status="stopped", stage="account_abnormal")
        self.assertEqual(self.prepare()["status"], "hold")

    def entry_stop(self, stage="entry_input_focused"):
        start, finish = stamp(seconds=-12), stamp(seconds=-5)
        progress = ["start", "launch", "attach_foreground"]
        if not stage.endswith("_not_ready"):
            progress.append("storefront_check")
            if stage == "location_unconfirmed":
                progress.append("return_home")
        events = [dict(kind="progress", stage=s, message=s, at=start) for s in progress]
        events.append(dict(kind="result", stage=stage, message=stage, at=finish))
        return dict(project="joint", revision=1, id=self.sheet["id"], part="motor", item=0,
            binding="f"*64, run_id="d"*32, platform="Taobao", status="stopped", stage=stage,
            browser="chrome" if stage == "chrome_not_ready" else "edge", query=self.row["query"],
            route="Windows 原生", started_at=start, finished_at=finish, events=events, message=stage,
            batch=dict(batch_id="e"*32, binding="a"*64, items=[0], total=1, position=1,
                       full_order=True, review_design=True, status="interrupted"))

    def write_stop(self, record):
        (self.path / (record["run_id"] + ".json")).write_text(json.dumps(record), encoding="utf-8")

    def test_other_market_failed_entry_preserves_original_sku_and_never_becomes_the_source(self):
        self.save(binding="f"*64, finished_at=stamp(seconds=-30))
        before = self.prepare()
        work = self.candidates()
        report = self.check(work, [31,13,24])
        for stage in ("edge_not_ready", "chrome_not_ready", "location_unconfirmed", "entry_input_focused"):
            with self.subTest(stage=stage):
                stop = self.entry_stop(stage)
                if stage == "chrome_not_ready":
                    del stop["batch"]
                self.write_stop(stop)
                self.assertEqual(self.prepare(), before)
                self.assertEqual(before["sources"][0]["platform"], "JD")
                self.assertEqual(before["sources"][0]["run_id"], self.row["run_id"])
                plan.validate(self.store,work,report)
        # Another harmless entry cannot erase a real intervening attempt.
        self.write_stop(dict(self.entry_stop(), run_id="c"*32))
        self.assertEqual(self.prepare(), before)
        self.write_stop(dict(self.entry_stop(), run_id="c"*32, started_at=stamp(seconds=-20),
                             status="stopped", stage="verification"))
        self.assertEqual(self.prepare()["status"], "hold")
        with self.assertRaises(ValueError):
            plan.validate(self.store,work,report)

    def test_cross_site_entry_requires_complete_unambiguous_progress_without_even_one_risk_event(self):
        self.save(binding="f"*64, finished_at=stamp(seconds=-30))
        ref = self.candidates()["desktop_sources"][0]
        stop = self.entry_stop()
        events, batch = stop["events"], stop["batch"]
        bad = [
            dict(status="cancelled"), dict(platform="JD"), dict(platform="other"), dict(revision=2),
            dict(id="c"*32), dict(binding="c"*64), dict(item=1), dict(browser="dedicated"),
            dict(observation="已暂停"), dict(usage={"model_calls":1}), dict(count=0), dict(rows=[{}]),
            dict(reviewed=[{}]), dict(page_rows=[{}]), dict(variant="曾查看"), dict(url="已打开"),
            dict(retry_after_seconds=1), dict(batch=dict(batch,pausing=True)),
            dict(batch=dict(batch,status="blocked")), dict(batch=dict(batch,return_stage="restricted")),
            dict(finished_at=None), dict(started_at=stamp(seconds=-45)), dict(finished_at=stamp(days=1)),
            dict(events=[]), dict(events=events[1:]), dict(events=events[:-1]),
            dict(events=[events[0],*events[2:]]), dict(events=[*events[:-1],dict(events[-1],stage="other")]),
            dict(events=[dict(events[0],at=stamp(days=-1)),*events[1:]]),
            dict(events=[*events[:-1],dict(events[-1],kind="progress")]),
        ]
        for kind, stage in [("operator","pause"), ("handoff","obscured"), *(
                ("progress", s) for s in ("search_sent","search_focus","resume_results","reading_titles",
                        "attached","opening","signin","verification","account_abnormal","site_throttled",
                        "restricted","attach_input_busy","attach_signin","attach_verification",
                        "user_input","cancelled","access_unknown"))]:
            extra = dict(events[2],kind=kind,stage=stage)
            bad.append(dict(events=[*events[:2],extra,*events[2:]]))
        for index, change in enumerate(bad):
            with self.subTest(case=index):
                self.write_stop(dict(stop, **change))
                self.assertFalse(plan.live(self.store,ref))
                self.assertEqual(self.prepare()["status"], "hold")

    def test_cross_site_entry_cannot_restore_stale_retracted_or_unproven_data(self):
        self.write_stop(self.entry_stop())
        for change in (dict(observed_at=stamp(days=-2)), dict(observation="撤回"), dict(rows=[]),
                       dict(scope="9"*64), dict(stage="unconfirmed"), dict(binding=None)):
            with self.subTest(change=change):
                self.save(**dict({"binding":"f"*64, "finished_at":stamp(seconds=-30)}, **change))
                self.assertEqual(self.prepare()["status"], "hold")

    def test_independent_sku_proof_survives_other_site_entry_but_is_still_required(self):
        self.row.update(binding="f"*64,finished_at=stamp(seconds=-30))
        self.interrupted()
        ref = self.candidates()["desktop_sources"][0]
        self.write_stop(self.entry_stop())
        self.assertEqual(self.prepare()["sources"],[ref])
        (self.store.meta/"desktop-proof"/(ref["proof"]+".json")).write_text("{}")
        self.assertFalse(plan.live(self.store,ref))
        self.assertEqual(self.prepare()["status"],"hold")

    def test_entry_exception_is_not_for_trial_option_labels(self):
        from zhizao import m2_desktop_proof, m2_option_specs
        task = m2_visual_agent.VisualTask.from_purchase(self.store, revision=1,
            sheet_id=self.sheet["id"], part="motor", environment="JD", retain=False)
        label = "试验款 宽度 36 mm"
        raw = dict(source="selected_option", label=label, rows=m2_option_specs.explicit_rows(label),
                   index=1, count=2, marker="check", figure_id="a"*64, group_id="b"*64)
        run = dict(self.row, binding="f"*64, finished_at=stamp(seconds=-30),
                   heading="", variant=label, rows=[], decision=dict(status="hold", recommended=False))
        detail = {k:run[k] for k in ("scope","query","variant","heading","rows","url","observed_at")}
        run["reviewed"] = [dict(detail, option_reference=raw)]
        m2_desktop_proof.record(self.store,task,run)
        self.save(**run)
        trial = self.prepare()["option_references"][0]
        self.write_stop(self.entry_stop())
        self.assertFalse(plan.live(self.store,trial))
        self.assertEqual(self.prepare()["status"],"hold")

    def test_newer_failure_revokes_only_affected_design_source_even_across_versions(self):
        work=self.candidates()
        report=self.check(work,[31,13,24])
        ref=work["desktop_sources"][0]
        self.save(run_id="c"*32,revision=2,part="independent",started_at=stamp(),status="stopped")
        plan.validate(self.store,work,report)
        self.save(run_id="d"*32,revision=2,started_at=stamp(),status="stopped",stage="account_abnormal")
        with self.assertRaises(ValueError):
            plan.validate(self.store,work,report)
        inherited=dict(source_items=[self.item])
        plan.attach(self.store,inherited,report)
        self.assertNotIn("desktop_sources",inherited)
        self.assertFalse(plan.live(self.store,ref))

    def test_projection_ages_without_changing_whole_sheet_identity(self):
        work=self.candidates()
        report=self.check(work,[31,13,24])
        current=deepcopy(self.active)
        current["integration"].update(desktop_review=report["integration"]["desktop_review"])
        def read():
            return m2_purchase.view(self.store,self.state,current)[1]
        before=read()
        self.assertIn("desktop_design",before["items"][0])
        self.save(observation="暂停")
        after=read()
        self.assertEqual(after["items"][0]["desktop_design"]["status"],"expired")
        self.assertEqual(before["id"],after["id"])

    def test_explicit_fit_change_prevents_adoption_without_blocking_ordinary_revision(self):
        work=self.candidates()
        del work["desktop_plan"],work["desktop_requested"]
        work["layout"]["slots"][0]["size"]=[31,13,24]
        result=dict(design=self.active["design"],measurements={},revision=3,checks=[])
        checked=dict(risks=[],gaps=[],slots=[dict(part="motor",user_envelope=dict(local_mm=[31,13,24]))])
        plan.review(self.store,work,self.active,result,checked)
        self.assertFalse(checked["gaps"])
        self.assertFalse(checked["desktop_review"][0]["adopted"])
        self.assertEqual(checked["desktop_review"][0]["status"],"changed")

    def test_self_supplied_is_preserved_in_trial_without_a_purchase_instruction(self):
        from zhizao import m6_workshop, m6_trial
        for qty,detail,skip in (("自备1件","只作尺寸参考",True),("1件","不另购。",True),
                               ("1只","用户已有，不重复采购。暂按配套舵盘设计。",True),
                               ("1台","用户已有，机外放置。",True),("1只","用户已有，仍需补买一只",False),
                               ("1米","用户已有。",False),("1个","用户已有，无需另购。",True),
                               ("2颗","用户已有，数量待核。",False),("2个","本人已有。",False),
                               ("1台","用户已有电源，另需接头。",False),
                               ("1件","优先自备，若缺则买",False),("1个","需自备螺丝",False)):
            item=dict(self.item,quantity=qty,detail=detail)
            row=m6_workshop._buy(dict(source_items=[item]),1)[0]
            self.assertEqual(row["status"]=="self_supplied",skip)
            if skip:
                self.assertIn("不另购",row["decision"])
                self.assertIn("不适用",m6_trial._bill([row]).decode("utf-8-sig"))

    def test_no_cross_variant_stale_foreign_or_unsafe_data(self):
        for change in (dict(heading="X25"), dict(scope="a"*64), dict(url="https://example.org/"),
                dict(observed_at=stamp(days=-2)), dict(observation="已中止"), dict(rows=[]),
                dict(rows=[dict(field="工作电压", value="24V")]), dict(part="other"), dict(query="其他件")):
            with self.subTest(change=change):
                self.save(**change)
                self.assertEqual(self.prepare()["status"], "hold")

    def test_preflight_must_match_after_click_and_after_intervening_change(self):
        key = self.prepare()["plan_id"]
        self.save(rows=[dict(field="工作电压", value="4V~6V")])
        self.assertNotEqual(key, self.prepare()["plan_id"])
        before = self.store.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "本版选型"):
            m1.execute(self.store.base, "ask", "按选型改图。", 1, "desktop-"+key)
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_workbench_and_engine_share_one_scoped_preflight_identifier(self):
        import os, shutil, subprocess, sys
        node=shutil.which("node")
        if not node:
            self.skipTest("Node workbench unavailable")
        bid="2"*32
        batch=dict(batch_id=bid,items=[0],position=1,total=1,status="complete",
                   review_design=True,binding="9"*64)
        self.save(batch=batch)
        expected=plan.prepare(self.store,self.store.read(),self.active,1,self.sheet["id"],batch_id=bid)
        self.assertEqual(expected["status"],"ready")
        script="""
        const {designPlan}=require('./tools/desktop-workbench.cjs');
        const [folder,id,batch_id]=process.argv.slice(1);
        designPlan({folder,id,revision:1,batch_id}).then(x=>process.stdout.write(JSON.stringify(x)));
        """
        for current in (bid,"3"*32):
            data=json.loads(subprocess.check_output([node,"-e",script,str(self.store.base),self.sheet["id"],current],
                        cwd=Path(__file__).resolve().parents[1],env={**os.environ,"ZHIZAO_PYTHON":sys.executable},
                        timeout=40))
            if current!=bid:
                self.assertEqual(data["status"],"hold")
            else:
                self.assertEqual(data["plan_id"],expected["plan_id"])
                self.assertEqual(data["batch_runs"],[dict(platform="JD",item=0,run_id=self.row["run_id"])])
                self.assertNotIn("sources",data)
                self.assertNotIn("option_references",data)
                self.assertNotIn(self.row["url"],str(data))

    def test_reordered_line_keeps_identity_but_changed_bom_does_not(self):
        work = self.candidates()
        work["source_items"].insert(0, dict(self.item, part="other"))
        self.assertFalse(self.check(work, [31,13,24])["integration"]["gaps"])
        work["source_items"] = [dict(self.item, name="替换件")]
        self.assertTrue(self.check(work, [31,13,24])["integration"]["gaps"])
