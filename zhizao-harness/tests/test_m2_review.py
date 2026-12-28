"""Release and project-boundary regressions with real CAD and scripted decisions."""

import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cadquery as cq

from zhizao import m1, m2_interfaces, m2_research, m2_resources, m2_team
from zhizao.m1_store import Store


URL = "https://www.adafruit.com/product/900031"
PAGE = (b'<h1>Test board</h1>Product ID: <span>900031</span>'
        b'<section id="technical-details"><p>Voltage: 5 V</p></section>')
BOARD = "result = cq.Workplane('XY').box(17, 11, 4)"
PLATE = ("body = cq.Workplane('XY').box(22, 14, 4)\n"
         "result = body.faces('>Z').workplane().pushPoints([(-7,3),(4,3),(-7,-3),(4,-3)]).hole(2)")


def decision(action, **fields):
    return {"action": action, "message": action, **fields}


def part(part_id, code, offset=None):
    return {"id": part_id, "name": part_id, "color": "#267a75", "code": code,
            "offset": [0, 0, 0] if offset is None else offset}


def build(*parts, mates=None, title="board assembly"):
    return decision("build", title=title, parts=list(parts), rules=[], mates=mates or [])


def mate(kind, count=0, diameter=0):
    return {"kind": kind, "a": "board", "b": "tray", "axis": "z", "count": count,
            "diameter_a": diameter, "diameter_b": diameter, "value": 0}


class ReviewRegressions(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.library = self.root / "library"
        self.store = Store(self.root / "project")
        env = patch.dict(os.environ, {"ZHIZAO_LIBRARY": str(self.library)})
        env.start()
        self.addCleanup(env.stop)

    def ask(self, request, *steps):
        queue = iter(steps)

        def planner(payload):
            item = next(queue, decision("clarify"))
            return (item(payload) if callable(item) else item), {}

        return m1.execute(self.store.base, "ask", request, planner=planner)

    def publish(self, candidate):
        result = self.ask("创建装配", candidate, decision("publish"))
        self.assertEqual("published", result["status"], result["message"])
        return result

    def document_asset(self):
        with patch.object(m2_research.sources, "fetch", return_value=PAGE):
            doc = m2_research.read(self.library, URL)
        field, = doc["fields"]
        result = m2_resources.standalone(self.store, "model_asset", {
            "name": "test board", "code": BOARD, "document": doc["version"], "fields": [field["id"]],
            "applicability": "test board envelope", "simplifications": "plain box",
        }, 0)
        self.assertEqual("ok", result["status"], result["message"])
        return doc, result["result"]

    def write_step(self, filename, shape):
        path = self.root / filename
        cq.exporters.export(shape, str(path))
        return path

    def test_local_step_is_private_until_explicitly_shared(self):
        source = self.write_step("restricted.step", cq.Workplane("XY").box(17, 11, 4))
        private = m2_interfaces.import_file(self.store, source,
                                             name="restricted geometry")["asset"]
        other = Store(self.root / "second-project")

        def search(store, query):
            return m2_resources.standalone(store, "assets", {"query": query}, 0)["result"]["assets"]

        self.assertIn(private["id"], {asset["id"] for asset in search(self.store, "restricted geometry")})
        self.assertEqual([], search(other, "restricted geometry"))
        direct = m2_resources.standalone(other, "asset", {"id": private["id"]}, 0)
        self.assertNotEqual("ok", direct["status"])

        public = m2_interfaces.import_file(self.store, source,
                                            name="shared geometry", shared=True)["asset"]
        self.assertIn(public["id"], {asset["id"] for asset in search(other, "shared geometry")})

    def test_interface_only_change_reopens_linked_physical_review(self):
        def description(voltage):
            return {"name": "control board", "source": "operator bench", "scope": "power connector",
                    "facts": {"voltage_v": voltage}}

        m2_interfaces.bind(self.store, "board", description=description(5), expected=0)
        candidate = build(part("board", BOARD))
        first = self.publish(candidate)
        observation = "board 的 5 V 电源接头已试装。"
        m1.execute(self.store.base, "observe", observation, expected=1)
        m2_interfaces.bind(self.store, "board", description=description(24), expected=1)

        second = self.ask("更换板件电气规格，沿用几何", candidate, decision("publish"))
        self.assertEqual(2, second["revision"], second["message"])
        self.assertEqual(first["interfaces"]["board"]["version"],
                         second["impact"]["interfaces"]["board"]["replaces"])
        self.assertEqual(["board"], second["impact"]["reused"])
        original, = second["facts"]
        self.assertEqual((1, observation), (original["revision"], original["text"]))
        self.assertTrue(any(item["revision"] == 1 and item["text"] == observation and "board" in item["parts"]
                            for item in second["impact"]["physical_review"]))

    def test_replay_checks_the_hash_of_bundled_evidence(self):
        doc, asset = self.document_asset()
        delivery = self.publish(build(part("board", asset["code"])))
        package = self.root / "package"
        shutil.copytree(self.store.base / delivery["active"], package)
        dossier = package / "evidence" / (doc["version"] + ".json")

        with patch.dict(os.environ, {"ZHIZAO_LIBRARY": str(self.root / "empty-library")}):
            with patch.object(m2_research.sources, "fetch", side_effect=AssertionError("offline replay fetched")):
                baseline = m1.execute(self.root / "pristine-rebuild", "rebuild", str(package / "design.json"))
                self.assertEqual("published", baseline["status"], baseline["message"])
                corrupted = json.loads(dossier.read_bytes())
                corrupted["fields"][0]["values"] = [48.0]
                dossier.write_text(json.dumps(corrupted), encoding="utf-8")

                changed = m1.execute(self.root / "tampered-rebuild", "rebuild", str(package / "design.json"))
                self.assertEqual(0, changed["revision"], changed["message"])
                self.assertEqual("blocked", changed["status"])

    def test_offline_restriction_survives_a_clarification(self):
        waiting = self.ask("禁止联网，按本地资料制作控制板", decision("clarify"))
        self.assertEqual("waiting", waiting["status"])
        call = {"name": "read", "arguments": json.dumps({"url": URL})}
        with patch.object(m2_research.sources, "fetch", return_value=PAGE) as fetch:
            response = self.ask("用 5 V 的方案", decision("tools", calls=[call]), decision("answer"))
            fetch.assert_not_called()
        self.assertEqual(0, response["revision"])

    def test_stale_evidence_cannot_support_a_new_release(self):
        doc, asset = self.document_asset()
        first = self.publish(build(part("board", asset["code"])))
        candidate = build(part("board", asset["code"]), title="updated assembly")
        with patch.object(m2_research, "SPEC_TTL", 0), patch.object(m2_research.sources, "fetch", side_effect=OSError()):
            stale = m2_research.read(self.library, URL, refresh=True)
            self.assertEqual("stale", stale["status"])
            self.assertEqual(doc["version"], stale["previous_version"])
            final = self.ask("更新装配图", candidate, decision("publish"))
            self.assertEqual(1, final["revision"], final["message"])

            m2_interfaces.bind(self.store, "board", expected=1, description={
                "name": "test board", "source": "operator bench", "scope": "weight measurement",
                "facts": {"weight_g": 42},
            })
            final = self.ask("保留原几何，补记重量", candidate, decision("publish"))
        self.assertEqual(1, final["revision"], final["message"])
        self.assertEqual(first["active"], final["active"])
        self.assertEqual(doc["version"], final["interfaces"]["board"]["document"])
        self.assertTrue(m1.execute(self.store.base, "verify", expected=1)["ok"])

    def test_face_only_cannot_replace_locating_holes_on_an_unrelated_edit(self):
        plate = cq.Workplane("XY").box(22, 14, 4)
        plate = plate.faces(">Z").workplane().pushPoints([(-7, 3), (4, 3), (-7, -3), (4, -3)]).hole(2)
        asset = m2_interfaces.import_file(self.store, self.write_step("plate.step", plate))["asset"]
        board = part("board", asset["code"])
        first = self.publish(build(board, part("tray", PLATE, [0, 0, 4]),
                                   mates=[mate("hole_pattern", 4, 2), mate("face")]))
        self.assertTrue(any("hole_pattern" in check["id"] and check["status"] == "pass"
                            for check in first["checks"]))
        bad = build(board, part("tray", PLATE, [30, 0, 4]), mates=[mate("face")])
        later = self.ask("只更新展示标题，保留四孔定位和贴合要求", bad, decision("publish"))
        self.assertEqual(first["active"], later["active"], later["message"])
        self.assertEqual(1, later["revision"])

    def test_resume_reuses_accepted_specialist_result_and_counts_interrupted_run(self):
        tasks = [{"id": task_id, "role": task_id, "goal": "复核装配", "acceptance": "核对范围",
                  "reads": [], "depends": dependencies}
                 for task_id, dependencies in (("upstream", []), ("downstream", ["upstream"]))]
        called = []

        def worker(payload, stop):
            called.append(payload["task"]["id"])
            output = {"summary": "数字复核", "evidence": [], "assumptions": [], "gaps": [], "impacts": [],
                      "claims": [], "choices": [], "conflicts": []}
            return output, {"usage": {"input_tokens": 11, "output_tokens": 3}}

        def planner(payload):
            if payload["team"].get("status") == "complete":
                return decision("answer"), {}
            return decision("team", tasks=tasks), {}

        event = m2_team._Run.event

        def interrupt(run, name, **fields):
            event(run, name, **fields)
            if name == "accepted" and fields["task"] == "upstream":
                raise KeyboardInterrupt()

        with patch.object(m2_team, "_codex", worker):
            with patch.object(m2_team._Run, "event", interrupt), self.assertRaises(KeyboardInterrupt):
                m1.execute(self.store.base, "ask", "请做两项依赖复核", planner=planner)
            self.assertEqual(["upstream"], called)
            recovered = m1.execute(self.store.base, "resume", planner=planner)

        self.assertEqual("answer", recovered["status"], recovered["message"])
        self.assertEqual(["upstream", "downstream"], called)
        self.assertEqual("complete", recovered["research"]["team"]["status"])
        self.assertEqual(2, recovered["metrics"]["specialist_calls"])
        self.assertEqual(28, recovered["metrics"]["specialist_tokens"])
