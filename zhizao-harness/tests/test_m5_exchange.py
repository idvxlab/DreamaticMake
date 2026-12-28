"""Local, deterministic OBJ tests; the optional .3dm path has a real roundtrip fixture."""
from copy import deepcopy
from math import cos, sin, pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from zhizao import m1
from zhizao import m5_exchange as exchange
from zhizao.m5_form import validate_form


def cylinder(n=64):
    # One centimetre radius, two high. Right-handed Y-up OBJ with quad sides.
    out = ["mtllib ignored.mtl"]
    for height in (0, 2):
        for i in range(n):
            a = i*2*pi/n
            out.append(f"v {cos(a)} {height} {-sin(a)}")
    out.extend(["v 0 0 0", "v 0 2 0"])
    for j in range(n):
        a, b = j+1, (j+1)%n+1
        out += [f"f {a} {b} {b+n} {a+n}", f"f {2*n+1} {b} {a}", f"f {2*n+2} {a+n} {b+n}"]
    return "\n".join(out).encode()


def design():
    source = 'form:{"sections":[[0,0,0,21,21,2],[20,0,0,21,21,2]],"wall":2,"floor":3,"bores":[["z",0,0,1,3,8]]}'
    return dict(title="交换样件", parts=[dict(name="圆壳", id="cup", code=source, color="#336666",
                                        offset=[6, 8, 3], rotation=[0, 0, 90])],
                appearance={"shell":"cup", "sections":[7], "wall":1.8}, rules=[], assumptions=[], pending=[])


class MeshExchange(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root/"envelope.obj"
        self.source.write_bytes(cylinder())
        self.options = dict(units="cm", up="Y", tolerance=.05, points=32, sections=4)

    def test_local_axis_units_preserve_interface_and_pose(self):
        original = design()
        before = deepcopy(original)
        proposal, report = exchange.fit(original, "cup", self.source, **self.options)
        self.assertEqual(before, original)
        self.assertLess(report["max_mm"], .05)
        self.assertEqual(report["scale_to_mm"], 10)
        self.assertEqual(report["rotation_deg"], [0, 0, 90])
        self.assertEqual(report["features"]["bores"], [["z", 0, 0, 1, 3, 8]])
        spec, rows = validate_form(proposal["parts"][0]["code"])
        self.assertEqual(spec["floor"], 3)
        self.assertEqual(rows[-1][0], 20)
        np.testing.assert_allclose(rows[0][1][0], [10, 0], atol=.001)
        self.assertEqual(proposal["appearance"]["mesh"], ["cup"])

    def test_bad_inputs_and_topology_fail_closed(self):
        raw = self.source.read_bytes()
        for bad in [raw.rsplit(b"\n", 1)[0], raw+b"\nf 1 1 2", raw+b"\nf 1 2 9999", raw+b"\nv nan 0 0",
                    raw+b"\ncall file", raw+b"\nv 300 300 300", raw+b"\nf 1 2 3 4 5"]:
            with self.subTest(tail=bad[-17:]), self.assertRaises(ValueError):
                exchange.envelope(bad, ".obj", "cup", units="cm", up="Y")
        for key, val in [("units", "unknown"), ("up", "X"), ("points", 65), ("sections", 1),
                         ("tolerance", float("nan")), ("tolerance", .001)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                exchange.fit(design(), "cup", self.source, **{**self.options, key:val})
        other = design()
        other["parts"][0]["code"] = "asset:ignored"
        with self.assertRaisesRegex(ValueError, "覆盖"):
            exchange.fit(other, "cup", self.source, **self.options)

    def test_cross_section_rejects_disconnected_outlines(self):
        v, f, edges, by_face = exchange.envelope(cylinder(), ".obj", "cup", units="cm", up="Y")
        with self.assertRaisesRegex(ValueError, "多个轮廓"):
            exchange._section(np.vstack([v, v+[40, 0, 0]]), np.vstack([edges, edges+len(v)]),
                              np.vstack([by_face, by_face+len(edges)]), 5, 32)

    def test_proposal_rebuild_verifies_republished_geometry_and_rejects_edits(self):
        bundle, project = self.root/"draft", self.root/"project"
        exchange.prepare(design(), "cup", self.source, bundle, **self.options)
        result = m1.execute(project, "rebuild", str(bundle/"design.json"))
        self.assertEqual(result["status"], "published", result["message"])
        self.assertEqual(exchange.verify(bundle, project)["revision"], 1)
        copied = bundle/"source.obj"
        copied.write_bytes(copied.read_bytes()+b"\n")
        with self.assertRaisesRegex(ValueError, "已变更"):
            exchange.verify(bundle, project)
        copied.write_bytes(self.source.read_bytes())
        (project/result["active"]/"assembly.step").write_bytes(b"invalid")
        with self.assertRaisesRegex(ValueError, "发布记录"):
            exchange.verify(bundle, project)


if __name__ == "__main__":
    unittest.main()
