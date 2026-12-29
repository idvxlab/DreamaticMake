"""Two real CAD revisions with the planner and the merchant boundary kept offline."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from zhizao import m1, m1_gate_draft, m2_desktop_plan as desktop, m2_desktop_proof, m2_visual_agent
if __package__:
    from .test_integrated_build import LAYOUT, proposal
else:
    from test_integrated_build import LAYOUT, proposal


class DraftReviewLoop(TestCase):
    LOCAL = "沿用当前草稿，先离线继续设计，暂缓采购。"

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = m1.Store(Path(temp.name) / "toggle")
        self.market = self.enterContext(patch.object(m1_gate_draft, "source", return_value=False))

    def draft(self, *, provisional_supply=False):
        items = [dict(name=name, part=part, query=name, quantity="1件", detail="待核对安装尺寸",
                      specs=[], specified="", urls=[])
                 for name, part in (("控制板", "cpu"), ("角度舵机", "drive"), ("按键开关", "push"),
                                    ("电源", "power"), ("连接线", ""), ("自粘垫", ""))]
        initial = proposal()
        if provisional_supply:
            supply = next(r for r in initial["systems"]["components"] if r["role"] == "supply")
            supply.update(a=3, basis="外接电源暂按 3 A 试排，未核实。")
        decisions = iter([dict(action="source", message="准备物料", purchases=items,
                               layout=json.dumps(LAYOUT)), initial])

        def planner(context):
            decision = next(decisions, None)
            if decision is None:
                raise ValueError("模拟采购时暂停")
            return decision, {}

        result = m1.execute(self.store.base, "ask", "做一只按一下按钮就上下摆三次的电动玩具，只在京东选型。", planner=planner)
        self.assertEqual(result["status"], "blocked", result["message"])
        self.assertEqual(result["revision"], 0)
        self.assertTrue(self.store.read()["work"]["ready"])
        self.market.assert_called_once()
        # Like a gate draft, the first candidate predates the final receipt.
        state = self.store.read()
        state["work"]["status"] = "paused"
        state["work"]["built_order"] = "previous"
        self.store.save(state)
        self.assertTrue(m1._recheck_reason(state))
        return result

    def select(self, result, index, *, interrupted=False, option=None):
        # Fixtures never touch an actual order, model, network or browser.
        part = self.store.read()["purchase"]["items"][index]["part"]
        task = m2_visual_agent.VisualTask.from_purchase(self.store, revision=result["revision"],
            sheet_id=result["purchase"]["id"], part=part or None, row_index=None if part else index,
            environment="JD", retain=False)
        stamp = datetime.now(timezone.utc).isoformat()
        choice = "试验款 " + str(index + 1)
        row = dict(project=self.store.base.name, revision=result["revision"], id=result["purchase"]["id"],
                   part=part, item=index, status="candidate", stage="assessed", platform="JD", source="merchant",
                   scope=task.scope, query=task._desktop_queries[0], run_id=str(index + 1)*32,
                   url=f"https://item.jd.com/{12345678 + index}.html", variant=choice, heading=choice,
                   started_at=stamp, observed_at=stamp, finished_at=stamp,
                   rows=[dict(field="外形尺寸", value="8 × 7 × 6 mm" if index == 0 else "4 × 5 × 6 mm")])
        if part=="power":
            row["rows"] = [dict(field="输出电压", value="5 V"), dict(field="输出电流", value="2 A")]
        elif not part:
            row["rows"] = [dict(field="线长", value="120 mm")]
        if option:
            from zhizao.m2_option_specs import explicit_rows
            raw = dict(source="selected_option", label=option, rows=explicit_rows(option), index=1,
                       count=2, marker="check", figure_id="a"*64, group_id="b"*64)
            self.assertTrue(raw["rows"])
            row.update(heading="", variant=option, rows=[], decision=dict(status="hold",recommended=False))
            detail = {k: row[k] for k in ("scope", "query", "variant", "heading", "rows", "url", "observed_at")}
            row["reviewed"] = [dict(detail, option_reference=raw)]
            m2_desktop_proof.record(self.store, task, row)
        if interrupted:
            detail = {k: row[k] for k in ("scope", "query", "variant", "heading", "rows", "url", "observed_at")}
            row.update(status="stopped", stage="changes", reviewed=[detail], source=None, observed_at=None,
                       heading=None, variant=None, rows=[], url=None)
            m2_desktop_proof.record(self.store, task, row)
        folder = self.store.meta / "desktop-selection"
        folder.mkdir(exist_ok=True)
        path = folder / (row["run_id"] + ".json")
        path.write_text(json.dumps(row), encoding="utf-8")
        return path

    def plan(self, result, state=None):
        state = state or self.store.read()
        return desktop.prepare(self.store, state, m1.current(self.store, state), state["revision"],
                               result["purchase"]["id"])

    def review(self, result, plan, *, width, withdraw=None, followup=None, unchanged=False):
        proposal2 = proposal()
        proposal2["parts"][0]["code"] = f"result=cq.Workplane('XY').box({width},14,2)"
        layout = deepcopy(LAYOUT)
        layout["slots"][0]["size"] = [8, 7, 7]
        proposal2["layout"] = json.dumps(layout)
        calls = []

        def revise(context):
            self.assertTrue(context["offline"])
            coordination = context["coordination"]
            if plan.get("option_items"):
                self.assertTrue(coordination["desktop_option_references"])
                if not plan["sources"]:
                    self.assertNotIn("desktop_selection", coordination)
            else:
                self.assertTrue(coordination["desktop_selection"])
            self.assertEqual(len(context["current_design"]["parts"]), 5)
            if not calls:
                self.assertNotIn("publish", context["operations"])
                self.assertTrue(context["coordination"]["gaps"])
                calls.append("build")
                return proposal2, {}
            self.assertEqual(calls, ["build"])
            self.assertIn("publish", context["operations"])
            self.assertFalse(context["coordination"]["gaps"])
            if withdraw:
                row = json.loads(withdraw.read_bytes())
                row["observation"] = "账号异常"
                withdraw.write_text(json.dumps(row), encoding="utf-8")
            calls.append("publish")
            return dict(action="publish", message="已重排并复查数字装配"), {}

        updated = m1.execute(self.store.base, "ask", followup or "按本版桌面选型结果复核设计并调整布局，不重复检索。",
                             result["revision"], None if followup else "desktop-" + plan["plan_id"] +
                             ("-"+plan["batch_id"] if plan.get("batch_id") else ""), planner=revise)
        self.assertEqual(calls, ["build"] if unchanged else ["build", "publish"], updated["message"])
        self.market.assert_called_once()
        return updated

    def test_proved_option_can_enlarge_trial_space_without_becoming_a_listing(self):
        first = self.draft()
        self.select(first,0,option="甲款 宽度 7 mm")
        self.assertEqual(self.plan(first)["status"],"hold")
        self.select(first,0,option="甲款 宽度 8 mm")
        self.assertEqual(self.plan(first)["option_references"][0]["target"]["edges"],[8])
        path = self.select(first,0,option="甲款 外形尺寸 8×7×6 mm")
        prepared = self.plan(first)
        self.assertEqual(prepared["status"],"ready",prepared)
        self.assertEqual((prepared["items"],prepared["option_items"],prepared["sources"]),([0],[0],[]))
        original = path.read_bytes()
        for change in (dict(observation="用户反馈"),dict(status="stopped",stage="unconfirmed"),
                       dict(part="other"),dict(item=2),dict(scope="3"*64),dict(id="other")):
            path.write_text(json.dumps(dict(json.loads(original),**change)),encoding="utf8")
            self.assertEqual(self.plan(first)["status"],"hold")
        changed = json.loads(original)
        changed["reviewed"][0]["option_reference"]["index"] = 2
        path.write_text(json.dumps(changed),encoding="utf8")
        self.assertEqual(self.plan(first)["status"],"hold")
        changed = json.loads(original)
        changed["reviewed"][0]["page_rows"] = [dict(field="外形尺寸",value="11×7×6 mm")]
        path.write_text(json.dumps(changed),encoding="utf8")
        self.assertEqual(self.plan(first)["status"],"hold")
        path.write_bytes(original)
        updated = self.review(first,prepared,width=61)
        self.assertEqual(updated["status"],"published",updated["message"])
        state = self.store.read()
        report = m1.current(self.store,state)
        self.assertTrue(self.store.verify(state)["ok"])
        self.assertNotIn("desktop_design",updated["purchase"]["items"][0])
        self.assertNotIn("desktop_review",report["integration"])
        trial = report["integration"]["desktop_option_review"][0]
        self.assertTrue(trial["changed"])
        self.assertFalse(trial["adopted"] or trial["recommended"] or trial["requirements_verified"])
        self.assertEqual(report["workshop"]["supply"]["matched_listings"],0)
        self.assertEqual(report["workshop"]["supply"]["desktop_references"],0)
        self.assertEqual(self.plan(updated)["status"],"hold")
        self.select(updated,0,option="甲款 外形尺寸 8×7×6 mm")
        self.assertEqual(self.plan(updated)["status"],"hold")

    def test_nominal_angle_cannot_publish_an_unrelated_change(self):
        first = self.draft()
        self.select(first,1,option="试验款 旋转10°")
        self.assertEqual(self.plan(first)["status"],"hold")
        self.select(first,1,option="试验款 旋转180°")
        plan = self.plan(first)
        self.assertEqual(plan["status"],"ready",plan)
        original = self.store.read()["purchase"]
        original_draft = self.store.read()["work"]["draft"]
        result = self.review(first,plan,width=61,unchanged=True)
        self.assertEqual((result["status"],result["revision"]),("blocked",0))
        self.assertIn("未带来可核查",result["message"])
        self.assertEqual(self.store.read()["purchase"],original)
        self.assertEqual(self.store.read()["work"]["draft"], original_draft)

    def test_automatic_review_scopes_the_build_to_the_completed_batch_only(self):
        first=self.draft()
        self.select(first,2)
        path=self.select(first,0)
        row=json.loads(path.read_bytes())
        bid="a"*32
        row["batch"]=dict(batch_id=bid,items=[0],binding="f"*64,review_design=True,
                          position=1,total=1,status="complete")
        path.write_text(json.dumps(row),encoding="utf-8")
        def scoped():
            state=self.store.read()
            return desktop.prepare(self.store,state,m1.current(self.store,state),0,first["purchase"]["id"],batch_id=bid)
        self.assertEqual(self.plan(first)["items"],[0,2])
        plan=scoped()
        self.assertEqual(plan["items"],[0])
        self.assertEqual(plan["batch_runs"],[dict(item=0,platform="JD",run_id=row["run_id"])])
        self.assertNotEqual(plan["plan_id"],self.plan(first)["plan_id"])
        for changes in ({"status":"paused"},{"items":[2]},{"total":2},{"review_design":False},{"batch_id":"e"*32}):
            path.write_text(json.dumps(dict(row,batch={**row["batch"],**changes})),encoding="utf-8")
            self.assertEqual(scoped()["status"],"hold")
        with self.assertRaisesRegex(ValueError,"条件已变化"):
            m1.execute(self.store.base,"ask","按本版桌面选型复核设计。",0,
                       "desktop-"+plan["plan_id"]+"-"+bid,planner=lambda _:self.fail("stale batch"))
        path.write_text(json.dumps(row),encoding="utf-8")
        updated=self.review(first,plan,width=61)
        self.assertEqual(updated["status"],"published",updated["message"])
        self.assertIn("desktop_design",updated["purchase"]["items"][0])
        self.assertNotIn("desktop_design",updated["purchase"]["items"][2])

    def test_local_continuation_rechecks_the_paused_candidate_and_keeps_the_bill_offline(self):
        first = self.draft()
        self.select(first, 0)
        state = self.store.read()
        state["work"]["plan"] = [dict(id="old",task="访问商城",after=[],status="open",detail="")]
        state["work"]["plan_started"] = True
        state["work"]["requests"].append("全程免焊。")
        self.store.save(state)
        status = m1.execute(self.store.base, "status")
        self.assertTrue(status["work"]["candidate"]["previous"])
        self.assertTrue(status["work"]["can_continue_offline"])
        self.assertEqual(self.store.read(),state)

        def revise(context):
            self.assertTrue(context["offline"])
            self.assertFalse(context["sourcing_policy"]["search"])
            self.assertEqual(context["work_order"], state["work"]["requests"]+[self.LOCAL])
            self.assertEqual(context["plan"], [])
            self.assertEqual(context["current_design"]["parts"], state["work"]["draft"]["parts"])
            self.assertNotIn("desktop_selection", context["coordination"])
            self.assertEqual(len(context["current_purchase"]), 6)
            self.assertEqual(self.store.read()["purchase"], state["purchase"])
            if "publish" not in context["operations"]:
                self.assertTrue(context["coordination"]["gaps"])
                return proposal(), {}
            self.assertFalse(context["coordination"]["gaps"])
            return dict(action="publish", message="本地重新构建，实物待核。"), {}

        result = m1.execute(self.store.base, "ask", self.LOCAL, 0, "local-check", planner=revise)
        self.assertEqual((result["status"],result["revision"]),("published",1),result["message"])
        self.assertTrue(result["trial"]["available"])
        self.assertTrue(result["integration"]["offline"])
        self.assertEqual(result["study_channels"], ["JD"])
        self.assertEqual(result["metrics"]["builds"],1)
        now=self.store.read()
        self.assertTrue(self.store.verify(now)["ok"])
        self.assertTrue(now["purchase"]["offline"])
        self.assertNotEqual(now["purchase"]["batch"],state["purchase"]["batch"])
        self.assertEqual(now["purchase"]["items"],state["purchase"]["items"])
        self.assertFalse(now["purchase"]["receipts"])
        self.assertFalse(any(row.get("desktop_design") for row in result["purchase"]["items"]))
        self.market.assert_called_once()
        self.assertTrue(m1.execute(self.store.base,"ask",self.LOCAL,0,"local-check",
                                   planner=lambda _:self.fail("duplicate"))["replayed"])

    def test_local_continuation_rejects_an_unrelated_order_or_project_without_a_write(self):
        self.draft()
        state = self.store.read()
        for section, fields in [
                ("work",dict(project="other")), ("work",dict(order_id="other")),
                ("work",dict(draft={})), ("work",dict(layout={})),
                ("purchase",dict(items=state["purchase"]["items"][:-1]))]:
            with self.subTest(section=section,field=next(iter(fields))):
                invalid=deepcopy(state)
                invalid[section].update(fields)
                self.assertFalse(m1._can_continue_offline(self.store,invalid,{}))
        state["purchase"]["batch"]="other"
        self.store.save(state)
        self.assertFalse(m1.execute(self.store.base,"status")["work"]["can_continue_offline"])
        with self.assertRaisesRegex(ValueError,"清单"):
            m1.execute(self.store.base,"ask",self.LOCAL,0,planner=lambda _:self.fail("unrelated"))
        self.assertEqual(self.store.read(),state)

    def test_local_intent_requires_continuity_without_a_negated_edit(self):
        for prompt in (self.LOCAL,"先绕开自动选型，基于现有草稿继续做。",
                       "先离线，继续这版草稿，不用采购。","沿用之前的装配草稿，禁止联网。"):
            self.assertTrue(m1._continue_locally(prompt),prompt)
        for prompt in ("按当前草稿继续联网选型","先离线做个别的项目","不要使用原来的草稿，先离线。",
                       "暂缓采购，不沿用草稿","离线，不要继续当前草稿","沿用草稿，但另起一个项目，禁止联网"):
            self.assertFalse(m1._continue_locally(prompt),prompt)

    def test_local_hold_rejects_changed_bill_on_resume(self):
        self.draft()
        def interrupt(context):
            self.assertTrue(context["offline"])
            raise ValueError("停在复核前")
        result=m1.execute(self.store.base,"ask","先绕开选型，沿用现有草稿继续做。",0,planner=interrupt)
        self.assertEqual(result["status"],"blocked")
        state=self.store.read()
        state["purchase"]["batch"]="changed"
        self.store.save(state)
        stopped=m1.execute(self.store.base,"resume",expected=0,planner=lambda _:self.fail("invalidated"))
        self.assertEqual(stopped["status"],"stale_order")
        self.assertEqual(self.store.read(),state)
        self.market.assert_called_once()

    def test_local_planner_cannot_turn_a_network_request_into_a_purchase_receipt(self):
        self.draft()
        original=self.store.read()["purchase"]
        calls=iter([dict(action="tools", message="尝试联网",
                         calls=[dict(name="market_search",arguments='{"query":"控制板","platform":"JD"}')]),
                    proposal(),dict(action="publish",message="试排完成。")])
        def planner(ctx):
            self.assertTrue(ctx["offline"])
            self.assertEqual(self.store.read()["purchase"],original)
            return next(calls),{}
        with patch("zhizao.m2_resources._run", side_effect=AssertionError("offline network access")):
            result=m1.execute(self.store.base,"ask",self.LOCAL,0,planner=planner)
        self.assertEqual(result["status"],"published",result["message"])
        state=self.store.read()
        self.assertFalse(state["purchase"]["receipts"])
        self.assertTrue(all(not item.get("urls") for item in state["purchase"]["items"]))
        tool=state["last_run"]["tools"][0]
        self.assertEqual((tool["name"],tool["status"]),("market_search","error"))
        operation=json.loads((self.store.meta/"operations"/(tool["id"]+".json")).read_bytes())
        self.assertIn("禁止联网",operation["result"]["error"])
        self.assertEqual(operation["input"],{})
        self.market.assert_called_once()

    def test_local_failure_preserves_order_and_resume_stays_offline(self):
        self.draft()
        before=self.store.read()
        def interrupt(context):
            self.assertTrue(context["offline"])
            raise ValueError("测试暂停")
        result=m1.execute(self.store.base,"ask",self.LOCAL,0,planner=interrupt)
        self.assertEqual((result["status"],result["revision"]),("blocked",0))
        self.assertFalse(result["work"]["can_continue_offline"])
        self.assertEqual(self.store.read()["purchase"],before["purchase"])
        self.assertEqual(self.store.read()["work"]["draft"],before["work"]["draft"])
        def retry(context):
            self.assertTrue(context["offline"])
            self.assertEqual(len(context["current_purchase"]),6)
            self.assertEqual(self.store.read()["purchase"],before["purchase"])
            if "publish" not in context["operations"]:
                return proposal(),{}
            return dict(action="publish",message="已复检"),{}
        result=m1.execute(self.store.base,"resume",expected=0,planner=retry)
        self.assertEqual(result["status"],"published",result["message"])
        self.assertTrue(self.store.read()["purchase"]["offline"])
        self.market.assert_called_once()

    def test_paused_first_draft_rebuilds_then_reopens_only_the_original_channel(self):
        first = self.draft()
        self.assertEqual(self.plan(first)["status"], "hold")
        self.select(first, 0)
        state = self.store.read()
        for key, value in (("status", "running"), ("project", "other"), ("order_id", "other"),
                           ("layout", {}), ("draft", {"parts": []}), ("manual", {}), ("readonly", True)):
            with self.subTest(key=key):
                modified = deepcopy(state)
                modified["work"][key] = value
                self.assertEqual(self.plan(first, modified)["status"], "hold")
        prepared = self.plan(first)
        self.assertEqual(prepared["status"], "ready", prepared)
        self.assertTrue(prepared["draft"])
        self.assertEqual(prepared["sources"][0]["initial"]["status"], "revise")
        second = self.review(first, prepared, width=61)
        self.assertEqual(second["status"], "published", second["message"])
        self.assertEqual(second["revision"], 1)
        self.assertNotEqual(first["purchase"]["id"], second["purchase"]["id"])
        state = self.store.read()
        self.assertTrue(self.store.verify(state)["ok"])
        self.assertFalse(state["purchase"]["offline"])
        self.assertEqual(state["purchase"]["platforms"], ["JD"])
        self.assertFalse(state["purchase"]["receipts"])
        checked = m1.current(self.store, state)["integration"]["desktop_review"][0]
        self.assertEqual(checked["allocation"]["size"], [8, 7, 7])
        self.assertEqual(checked["allocation"]["status"], "clear")
        item = second["purchase"]["items"][0]["desktop_design"]
        self.assertTrue(item["adopted"] and item["recommended"])
        self.assertEqual((item["revision"], item["checked_revision"]), (0, 1))
        self.assertNotIn("desktop_design", second["purchase"]["items"][2])
        self.assertEqual(self.plan(second)["status"], "hold")
        with self.assertRaises(ValueError):
            m2_visual_agent.VisualTask.from_purchase(self.store, revision=1, sheet_id=second["purchase"]["id"],
                                                     part="push", environment="Taobao")
        self.select(second, 2)
        prepared = self.plan(second)
        self.assertEqual(prepared["items"], [2])
        third = self.review(second, prepared, width=62)
        self.assertEqual(third["status"], "published", third["message"])
        self.assertEqual(third["revision"], 2)
        self.assertTrue(self.store.verify(self.store.read())["ok"])
        for index, origin in ((0, 0), (2, 1)):
            item = third["purchase"]["items"][index]["desktop_design"]
            self.assertTrue(item["adopted"] and item["recommended"])
            self.assertEqual((item["revision"], item["checked_revision"]), (origin, 2))
        self.assertNotIn("desktop_design", third["purchase"]["items"][1])

    def test_revocation_after_generation_preserves_draft_order_and_blocks_release(self):
        first = self.draft()
        path = self.select(first, 0)
        original = self.store.read()
        updated = self.review(first, self.plan(first), width=61, withdraw=path)
        self.assertEqual(updated["status"], "blocked")
        self.assertEqual(updated["revision"], 0)
        self.assertIn("依据已经变化", updated["message"])
        self.assertEqual(self.store.read()["purchase"], original["purchase"])
        self.assertEqual(self.store.read()["history"], [])
        self.assertEqual(self.plan(updated)["status"], "hold")

    def test_tentative_supply_target_requires_real_circuit_recheck_before_adoption(self):
        first = self.draft(provisional_supply=True)
        self.select(first, 3)
        prepared = self.plan(first)
        self.assertEqual(prepared["status"], "ready", prepared)
        initial = prepared["sources"][0]["initial"]
        self.assertEqual(initial["status"], "revise")
        self.assertEqual(initial["required_recheck"][0]["key"], "output_current")
        for stage in ("power","purchase","fabrication","release"):
            self.assertEqual(initial["stages"][stage]["status"], "hold")
        second = self.review(first, prepared, width=61)
        self.assertEqual(second["status"], "published", second["message"])
        state = self.store.read()
        report = m1.current(self.store, state)
        supply = next(r for r in report["design"]["systems"]["components"] if r["role"] == "supply")
        self.assertEqual(supply["a"], 2)
        checked = second["purchase"]["items"][3]["desktop_design"]
        self.assertEqual(checked["status"], "conditional")
        self.assertTrue(checked["adopted"] and checked["design_only"])
        self.assertFalse(checked["requirements_verified"])
        for stage in ("purchase","power","release"):
            self.assertEqual(checked["stages"][stage]["status"], "hold")
        self.assertEqual(report["workshop"]["supply"]["matched_listings"], 0)

    def test_blocked_review_keeps_original_needs_and_respects_later_offline_request(self):
        first = self.draft()
        self.select(first, 0)
        prepared = self.plan(first)
        original = self.store.read()["purchase"]

        def paused(context):
            self.assertTrue(context["coordination"]["desktop_selection"])
            raise ValueError("模拟规划器中断")

        blocked = m1.execute(self.store.base, "ask", "按本版选型复核设计。", first["revision"],
                             "desktop-" + prepared["plan_id"], planner=paused)
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(self.store.read()["purchase"], original)
        second = self.review(first, prepared, width=61, followup="继续调整外形并生成，只使用本地资料。")
        self.assertEqual(second["status"], "published", second["message"])
        state = self.store.read()
        self.assertTrue(state["purchase"]["offline"])
        self.assertEqual(state["purchase"]["platforms"], ["JD"])
        self.assertEqual(len(state["purchase"]["items"]), len(original["items"]))
        self.assertEqual(m1.current(self.store, state)["workshop"]["supply"]["desktop_references"], 1)

    def test_unmodelled_line_alone_can_trigger_review_but_cannot_move_by_position(self):
        first = self.draft()
        path = self.select(first, 4, interrupted=True)
        prepared = self.plan(first)
        self.assertEqual(prepared["status"], "ready", prepared)
        self.assertEqual((prepared["items"], prepared["parts"]), ([4], []))
        ref = prepared["sources"][0]
        self.assertTrue(ref["proof"])
        items = self.store.read()["purchase"]["items"]
        self.assertIs(desktop.matching(ref, list(reversed(items))), items[4])
        self.assertIsNone(desktop.matching(ref, items+[deepcopy(items[4])]))
        for change in (dict(quantity="2件"), dict(detail="另一项需求"), dict(query="延长线")):
            changed = deepcopy(items)
            changed[4].update(change)
            self.assertIsNone(desktop.matching(ref, changed))
        original = path.read_bytes()
        row = json.loads(original)
        row["item"] = 5
        path.write_text(json.dumps(row), encoding="utf-8")
        self.assertEqual(self.plan(first)["status"], "hold")
        path.write_bytes(original)
        second = self.review(first, prepared, width=61)
        self.assertEqual(second["status"], "published", second["message"])
        self.assertTrue(second["purchase"]["items"][4]["desktop_design"]["adopted"])
        self.assertNotIn("desktop_design", second["purchase"]["items"][5])
        self.assertTrue(self.store.verify(self.store.read())["ok"])
