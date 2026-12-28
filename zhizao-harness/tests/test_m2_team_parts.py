"""Specialist proposals. Network, purchasing and model calls are not needed."""
from copy import deepcopy
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from zhizao import m1, m2_loop, m2_team
from zhizao.m1_store import Store


PROGRAM = "width = 11\nresult = cq.Workplane('XY').box(width, 7, 3)"


def task(name, part="", reads=(), depends=()):
    return {"id": name, "role": "试件复核", "goal": "独立试算或审阅上游观测", "acceptance": "核对宽度",
            "reads": list(reads), "depends": list(depends), "part_id": part}


def worker(payload, stop=None):
    output = {"summary": "临时试件", "evidence": [], "assumptions": ["局部原点在体心"],
              "gaps": ["实物未测"], "impacts": [], "choices": [], "conflicts": [],
              "claims": [{"interface": k, "field": "width", "value": str(v["facts"]["width"])}
                         for k, v in payload["interfaces"].items()]}
    if payload["task"].get("part_id"):
        output["program"] = PROGRAM
    return output, {"usage": {"input_tokens": 9, "output_tokens": 4}}


class TeamPartTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name)
        self.tasks = [task("make", "insert"), task("review", depends=["make"])]

    def run_plan(self, handler=worker, *, inputs=None, **kw):
        return m2_team.run_team(self.store, 0, self.tasks, inputs or {}, worker=handler, **kw)

    def test_measurement_reaches_only_dependents_and_explicit_adoption_is_bound_to_revision(self):
        self.tasks[0]["reads"] = ["jig"]
        inputs = {"jig":{"version":"1", "facts":{"width":11}}}
        observed = {}

        def fixture(payload):
            if payload["task"]["id"] == "review":
                up = payload["upstream"]["make"]
                observed.update(up["artifact"])
                self.assertNotIn("program", up["output"])
            return worker(payload)

        report = self.run_plan(fixture, inputs=inputs)
        self.assertTrue(m2_team.is_current(report, inputs, 0), report)
        self.assertEqual(observed["measurement"]["size"], [11, 7, 3])
        self.assertEqual(report["metrics"]["cad_calls"], 1)
        self.assertEqual(self.store.read()["revision"], 0)
        self.assertTrue(observed["reference"].startswith("team:"))
        self.assertNotIn("program", m2_loop.short_team(report)["results"]["make"]["output"])
        work = {"revision":0, "team":report}
        active = {"interfaces": inputs}
        decision = {"parts":[{"id":"insert", "code":observed["reference"]}]}
        own = {"parts":[{"id":"insert", "code":"result=cq.Workplane('XY').box(3,3,3)"}]}
        self.assertIs(m2_loop.resolve_team_parts(self.store, work, active, own), own)
        self.assertNotIn("team_bindings", work)
        resolved = m2_loop.resolve_team_parts(self.store, work, active, decision)
        self.assertEqual(resolved["parts"][0]["code"], PROGRAM)
        self.assertEqual(decision["parts"][0]["code"], observed["reference"])
        self.assertIn("insert", m2_loop.record(work, {"design":resolved})["adopted_team_parts"])
        self.assertNotIn("adopted_team_parts", m2_loop.record(work, {"design":own}))
        self.assertEqual(report["metrics"]["usage"], {"input_tokens":18, "output_tokens":8})
        reused = self.run_plan(inputs=inputs, previous=report)
        self.assertEqual(reused["metrics"]["calls"], 0)
        self.assertEqual(reused["metrics"]["cad_calls"], 0)
        self.assertEqual(reused["results"]["make"]["artifact"], observed)
        for part in ({"id":"other","code":observed["reference"]}, {"id":"insert","code":"team:"+"a"*64}):
            with self.assertRaises(ValueError):
                m2_loop.resolve_team_parts(self.store, work, active, {"parts":[part]})
        for change in ({"readonly":True}, {"revision":1}, {"team":{**report, "status":"conflict"}}):
            with self.assertRaises(ValueError):
                m2_loop.resolve_team_parts(self.store, {**work, **change}, active, decision)
        old = {"interfaces":{"jig":{"version":"2", "facts":{"width":14}}}}
        with self.assertRaises(ValueError):
            m2_loop.resolve_team_parts(self.store, work, old, decision)
        with self.assertRaises(ValueError):
            m2_loop.resolve_team_parts(self.store, {**work,"draft":resolved}, old,
                                       {"parts":[{"id":"insert","code":""}]})
        edited = deepcopy(report)
        edited["results"]["make"]["artifact"]["measurement"]["size"][0] = 99
        self.assertFalse(m2_team.is_current(edited, inputs, 0))
        edited = deepcopy(report)
        edited["metrics"]["calls"] = 0
        with self.assertRaisesRegex(ValueError, "档案"):
            m2_loop.resolve_team_parts(self.store, {**work, "team":edited}, active, decision)

    def test_project_interface_and_case_insensitive_collisions_rejected_before_dispatch(self):
        for value in ("Insert", "aux", "../other", "already", None):
            self.tasks[1]["part_id"] = value
            with self.assertRaises(ValueError):
                self.run_plan(inputs={"already":{"version":"1"}})
        with self.assertRaisesRegex(ValueError, "只读"):
            m2_loop.consult(SimpleNamespace(store=self.store), {"work":{"readonly":True}}, {}, self.tasks, None)

    def test_wrong_program_corrected_once_and_both_model_calls_count(self):
        def broken(payload):
            out, metrics = worker(payload)
            if payload["task"]["id"] == "make" and not payload["correct"]:
                out["program"] = "import os"
            return out, metrics
        report = self.run_plan(broken)
        self.assertTrue(m2_team.is_current(report, {}, 0), report)
        self.assertEqual(report["metrics"]["cad_calls"], 1)
        self.assertEqual(report["metrics"]["calls"], 3)
        self.assertEqual(report["metrics"]["usage"]["input_tokens"], 27)

    def test_failed_geometry_preserves_independent_review_and_counts_failed_work(self):
        self.tasks.append(task("parallel"))
        with patch("zhizao.m2_team_parts.observe", side_effect=ValueError("无独立实体")):
            report = self.run_plan()
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(set(report["results"]), {"parallel"})
        self.assertEqual(report["metrics"]["calls"], 3)
        self.assertEqual(report["metrics"]["cad_calls"], 2)
        self.assertIn("无独立实体", report["errors"]["make"])

    def test_review_cannot_smuggle_code_and_no_motion_claim_from_conflict(self):
        def unassigned(payload):
            out, metrics = worker(payload)
            if payload["task"]["id"] == "make":
                out.update(conflicts=["缺少关键安装基准"], program="")
            else:
                out["program"] = PROGRAM
            return out, metrics
        report = self.run_plan(unassigned)
        self.assertEqual(report["status"], "conflict")
        self.assertNotIn("artifact", report["results"]["make"])
        self.assertEqual(report["metrics"]["cad_calls"], 0)
        self.tasks = [task("one"), task("two")]
        rejected = self.run_plan(unassigned)
        self.assertEqual(rejected["status"], "blocked")
        self.assertFalse(rejected["results"])
        self.assertEqual(rejected["metrics"]["cad_calls"], 0)

    def test_host_route_explicit_reference_and_rebuild(self):
        def planner(payload):
            if not payload["team"]:
                return {"action":"team","message":"独立试算和审阅","tasks":self.tasks}, {}
            if "publish" in payload["operations"]:
                return {"action":"publish","message":"数字试件已检查"}, {}
            self.assertEqual(payload["team"]["status"], "complete")
            ref = payload["team"]["results"]["make"]["artifact"]["reference"]
            return {"action":"build", "message":"组装数字试件", "title":"独立试件", "rules":[],
                    "parts":[{"id":"insert", "name":"试件","color":"#386497", "offset":[0,0,0], "code":ref},
                             {"id":"pin", "name":"定位柱","color":"#9e5349", "offset":[12,0,0],
                              "code":"result=cq.Workplane('XY').cylinder(3,2)"}]}, {}
        with patch("zhizao.m2_team._codex", worker):
            response = m1.execute(self.store.base, "ask", "设计一对独立试件，检查后提交", planner=planner)
        self.assertEqual(response["status"], "published", str(response)[:500])
        self.assertEqual(response["metrics"]["specialist_calls"], 2)
        self.assertEqual(response["metrics"]["specialist_cad_calls"], 1)
        self.assertEqual(response["metrics"]["builds"], 1)
        active = m1.current(self.store, self.store.read())
        self.assertEqual(active["design"]["parts"][0]["code"], PROGRAM)
        self.assertEqual(set(active["resources"]["adopted_team_parts"]), {"insert"})
        self.assertEqual(len(active["measurements"]["pairs"]), 1)
        self.assertAlmostEqual(active["measurements"]["pairs"][0]["clearance"], 4.5)


if __name__ == "__main__":
    unittest.main()
