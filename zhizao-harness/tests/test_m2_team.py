"""Deterministic concurrency tests. The optional live benchmark is tools/m2-team-eval.py."""
from collections import Counter
from copy import deepcopy
import json
from tempfile import TemporaryDirectory
from threading import Barrier, Event
import unittest
from unittest.mock import patch

from zhizao.codex_backend import QuotaUnavailable
from zhizao.m1_store import Store
from zhizao.m2_team import is_current, load_report, run_team


def task(name, reads=("pcb",), depends=()):
    return {"id": name, "goal": "检查安装和信号", "acceptance": "给出依据和缺口",
            "role": name, "reads": list(reads), "depends": list(depends)}


def part(name, width):
    return {"name": name, "version": name + "-v1", "facts": {"width": width}, "source": "测试假设"}


def review(payload):
    claims = [{"interface": key, "field": "width", "value": str(item["facts"]["width"])}
              for key, item in payload["interfaces"].items()]
    return ({"summary": "已复核接口", "assumptions": [], "evidence": ["测试假设"], "gaps": ["未试装"],
             "impacts": [], "claims": claims, "choices": [], "conflicts": []},
            {"model": "fixture", "usage": {"input_tokens": 20, "output_tokens": 3}})


class TeamTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(directory.name)
        self.interfaces = {"pcb": part("old-model", 31), "rail": part("independent", 19)}
        self.tasks = [task("mount"), task("wire"), task("cut", ["rail"]),
                      task("firmware", [], ["wire"])]

    def execute(self, worker=review, **kwargs):
        return run_team(self.store, 0, self.tasks, self.interfaces, worker=worker, **kwargs)

    def test_live_swap_old_completion_arrives_late(self):
        started = Barrier(3, timeout=3)
        release = Event()
        self.tasks[0]["goal"] = "核对旧称 old-model 对应的现行 pcb 版本"
        self.tasks[0]["acceptance"] = "输入 width=31，独立上限 50 mm"
        seen = []

        def worker(payload):
            name = payload["task"]["id"]
            seen.append(payload)
            if name == "cut" or payload["interfaces"]["pcb"]["name"] == "old-model":
                started.wait()
                if name == "wire":
                    self.assertTrue(release.wait(3))
            return review(payload)

        def change(entry):
            if entry["event"] == "accepted" and entry["task"] == "mount":
                self.interfaces["pcb"] = part("new-model", 43)
            if entry["event"] == "superseded" and entry["task"] == "wire":
                release.set()

        result = self.execute(worker, on_event=change, refresh=lambda: self.interfaces)
        self.assertTrue(is_current(result, self.interfaces, 0), result)
        self.assertEqual(Counter(p["task"]["id"] for p in seen),
                         {"mount": 2, "wire": 2, "cut": 1, "firmware": 1})
        for payload in seen:
            name = payload["task"]["id"]
            if name == "cut":
                self.assertEqual(set(payload["interfaces"]), {"rail"})
            else:
                self.assertEqual(set(payload["interfaces"]), {"pcb"})
                if payload["interfaces"]["pcb"]["name"] == "new-model":
                    self.assertNotIn("old-model", json.dumps(payload))
                    self.assertNotIn("width=31", json.dumps(payload))
                    if name == "mount":
                        self.assertIn("50 mm", payload["task"]["acceptance"])
            self.assertEqual(set(payload["upstream"]), {"wire"} if name == "firmware" else set())
        self.assertEqual(result["metrics"]["calls"], 6)
        self.assertEqual(result["metrics"]["usage"]["input_tokens"], 120)
        events = [(e["event"], e.get("task")) for e in result["events"]]
        self.assertIn(("invalidated", "mount"), events)
        self.assertIn(("stale", "wire"), events)
        self.assertLess(events.index(("accepted", "wire")), events.index(("started", "firmware")))
        archive = json.loads((self.store.base / result["archive"]).read_bytes())
        self.assertEqual(sum(t["status"] == "stale" for t in archive["attempts"]), 1)
        self.assertEqual(archive["results"]["firmware"]["basis"], archive["results"]["wire"]["basis"])
        self.assertFalse(self.store.path.exists(), "模型和团队均不得创建发布记录")

    def test_previous_reuse_requires_full_read_set_and_same_project(self):
        before = self.execute()
        self.assertTrue(is_current(before, self.interfaces, 0))
        self.assertFalse(is_current(before, self.interfaces, 1))
        same = self.execute(previous=before)
        self.assertEqual(same["metrics"]["calls"], 0)
        self.interfaces["pcb"]["facts"]["width"] = 41  # Deliberately keep version label unchanged.
        self.assertFalse(is_current(before, self.interfaces, 0))
        after = self.execute(previous=before)
        self.assertEqual(after["metrics"]["calls"], 3)
        self.assertEqual(after["results"]["cut"], before["results"]["cut"])
        self.assertTrue(is_current(after, self.interfaces))
        self.assertEqual(self.execute(previous=after, context=["新要求"])["metrics"]["calls"], 4)
        with TemporaryDirectory() as other:
            copy = run_team(Store(other), 0, self.tasks, self.interfaces, worker=review, previous=after)
            self.assertEqual(copy["metrics"]["calls"], 4)
        after["results"]["wire"]["output"]["summary"] = "伪造"
        self.assertFalse(is_current(after, self.interfaces))
        self.assertEqual(self.execute(previous=after)["metrics"]["calls"], 2)

    def test_reject_cycles_unknown_interfaces_and_unbounded_roles(self):
        for bad in ([task("one")], [task("a"), task("a")],
                    [task("a", [], ["b"]), task("b", [], ["a"])],
                    [task("a"), task("b", [], ["missing"])], [task("a"), task("b", ["missing"])],
                    [task("a"), {**task("b"), "transcript": "private"}]):
            self.tasks = bad
            with self.assertRaises(ValueError):
                self.execute()

    def test_conflict_requires_parent_choice_then_reuses_unaffected(self):
        def worker(payload):
            out, metrics = review(payload)
            name = payload["task"]["id"]
            if name in ("mount", "wire"):
                value = "right" if name == "wire" and "统一" not in payload["task"]["goal"] else "left"
                out["choices"].append({"interface": "pcb", "field": "exit", "value": value})
            return out, metrics

        first = self.execute(worker)
        self.assertEqual(first["status"], "conflict")
        self.assertEqual(first["conflicts"][0]["field"], "exit")
        self.assertFalse(is_current(first, self.interfaces))
        self.tasks[1]["goal"] += "，依据用户决定统一左出线"
        next_run = self.execute(worker, previous=first)
        self.assertTrue(is_current(next_run, self.interfaces))
        self.assertEqual(next_run["metrics"]["calls"], 2)

    def test_correct_wrong_fact_once_and_reject_fabricated_evidence(self):
        def worker(payload):
            out, metrics = review(payload)
            if payload["task"]["id"] == "wire" and not payload["correct"]:
                out["claims"][0]["value"] = "3"
            return out, metrics

        corrected = self.execute(worker)
        self.assertTrue(is_current(corrected, self.interfaces))
        self.assertEqual(corrected["metrics"]["calls"], 5)

        def liar(payload):
            out, metrics = review(payload)
            if payload["task"]["id"] == "wire":
                out["claims"][0]["field"] = "invented"
            return out, metrics

        blocked = self.execute(liar)
        self.assertEqual(blocked["status"], "blocked")
        self.assertIn("无相应接口事实", blocked["errors"]["wire"])
        self.assertCountEqual(blocked["pending"], ["wire", "firmware"])
        self.assertEqual(blocked["metrics"]["calls"], 4)

    def test_budget_resume_and_quota_stop(self):
        first = self.execute(max_calls=2)
        self.assertEqual(first["status"], "paused")
        self.assertEqual(first["metrics"]["calls"], 2)
        second = self.execute(previous=first)
        self.assertTrue(is_current(second, self.interfaces))
        self.assertEqual(second["metrics"]["calls"], 2)
        limited = self.execute(max_tokens=21, max_workers=1)
        self.assertEqual(limited["status"], "paused")
        self.assertEqual(limited["metrics"]["calls"], 1)

        def quota(_):
            raise QuotaUnavailable("用量停止线")

        paused = self.execute(quota, max_workers=1)
        self.assertEqual(paused["status"], "paused")
        self.assertIn("用量停止线", paused["reason"])
        self.assertEqual(paused["metrics"]["calls"], 1)
        self.assertFalse(paused["results"])

    def test_cancel_and_host_interrupt_has_durable_archive(self):
        stop = Event()

        def worker(payload):
            stop.set()
            return review(payload)

        cancelled = self.execute(worker, check=lambda: not stop.is_set(), max_workers=1)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertFalse(cancelled["results"])
        interrupted = Event()

        def check():
            if interrupted.is_set():
                raise InterruptedError("暂停")

        with self.assertRaises(InterruptedError):
            self.execute(check=check, on_event=lambda e: interrupted.set() if e["event"] == "started" else None)
        self.assertTrue(all(json.loads(p.read_bytes())["status"] == "cancelled"
                            for p in (self.store.meta / "teams").glob("*.json")))

    def test_interface_removed_during_execution(self):
        active = deepcopy(self.interfaces)

        def event(entry):
            if entry["event"] == "started":
                active.pop("pcb", None)

        result = self.execute(on_event=event, refresh=lambda: active)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(set(result["results"]), {"cut"})
        self.assertFalse(is_current(result, active))

    def test_restore_from_disk_after_model_session_interrupted(self):
        events = []

        def store_event(event):
            events.append(event)
            if event["event"] == "accepted":
                raise InterruptedError("主控已断开")

        with self.assertRaises(InterruptedError):
            self.execute(on_event=store_event, max_workers=1)
        self.assertEqual(events[0]["event"], "planned")
        run_id = events[0]["run_id"]
        recovered = load_report(Store(self.store.base), run_id)
        self.assertEqual(recovered["status"], "cancelled")
        self.assertNotIn("attempts", recovered)
        self.assertEqual(list(recovered["results"]), ["mount"])
        final = self.execute(previous=recovered)
        self.assertEqual(final["metrics"]["calls"], 3)
        self.assertTrue(is_current(final, self.interfaces))
        with self.assertRaises(ValueError):
            load_report(self.store, "../../state")

    def test_real_registry_refresh_preserves_unrelated_bindings(self):
        from zhizao.m2_interfaces import bind, pins

        def description(name, width):
            return {"name": name, "facts": {"width": width}, "scope": "unit test", "source": "synthetic"}

        bind(self.store, "pcb", description=description("board_A", 31))
        bind(self.store, "rail", description=description("rail", 22))
        self.interfaces = pins(self.store)

        def change(event):
            if event["event"] == "accepted" and event["task"] == "mount" and not changed.is_set():
                changed.set()
                bind(Store(self.store.base), "pcb", description=description("board_B", 39),
                     expected=0, previous=self.interfaces["pcb"]["binding"])

        changed = Event()
        final = self.execute(refresh=lambda: pins(self.store), on_event=change)
        self.assertTrue(changed.is_set())
        self.assertTrue(is_current(final, pins(self.store)))
        self.assertFalse(is_current(final, self.interfaces))
        self.assertEqual(sum(e["event"] == "started" and e["task"] == "cut" for e in final["events"]), 1)

    def test_host_discards_plan_after_change_and_synthesizes_only_current_advice(self):
        from zhizao.m1 import execute
        from zhizao.m2_interfaces import bind, pins

        def swap(name, width):
            bind(self.store, "pcb", description={"name": name, "facts": {"width": width},
                                                "scope": "fixture", "source": "synthetic"})

        swap("before_planning", 31)
        plans = []
        tasks = [task("mount"), task("wire"), task("firmware", [], ["wire"])]
        barrier = Barrier(2, timeout=4)
        changed = Event()

        def worker(payload, stop):
            name = payload["interfaces"]["pcb"]["name"]
            self.assertNotEqual(name, "before_planning")
            if name == "during_planning":
                barrier.wait()
                if payload["task"]["id"] == "mount":
                    swap("during_review", 38)
                    changed.set()
                else:
                    self.assertTrue(changed.wait(3))
            return review(payload)

        def planner(payload):
            plans.append(payload["interfaces"]["pcb"]["name"])
            if len(plans) == 1:
                swap("during_planning", 36)
            if not payload["team"]:
                return {"action": "team", "message": "专业复核", "tasks": tasks}, {}
            self.assertEqual(payload["team"]["status"], "complete")
            for r in payload["team"]["results"].values():
                self.assertEqual(r["output"]["claims"][0]["value"], "38")
                self.assertEqual(r["basis"]["pcb"]["version"], pins(self.store)["pcb"]["version"])
            return {"action": "answer", "message": "只读复核完成"}, {}

        with patch("zhizao.m2_team._codex", worker):
            response = execute(self.store.base, "ask", "只查看当前板的接口，不改设计", planner=planner)
        self.assertEqual(response["status"], "answer", response)
        self.assertEqual(response["revision"], 0)
        self.assertEqual(plans, ["before_planning", "during_planning", "during_review"])
        self.assertEqual(response["metrics"]["specialist_calls"], 5)
        self.assertEqual(response["research"]["team"]["status"], "complete")


if __name__ == "__main__":
    unittest.main()
