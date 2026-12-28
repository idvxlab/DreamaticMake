"""Real released geometry, no desktop, network or commercial software required."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zhizao import m1, m2_resources, m5_project
from zhizao.m1_store import Store


class ShapeIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        src = cls.root/"source.json"
        shape = {"sections":[[0,0,0,26,26,2],[16,0,0,26,26,2]],"floor":2,"wall":2,
                 "bores":[["z",0,0,0,3,6]]}
        design = dict(title="带定位孔的可取托盘",parts=[
            dict(id="cup",name="外壳",offset=[8,4,0],rotation=[0,0,90],color="#117766",code="form:"+json.dumps(shape)),
            dict(id="body",name="内托",offset=[8,4,2],color="#884422",
                 code="result=cq.Workplane('XY').circle(9).extrude(11)")],
            appearance=dict(shell="cup",inside=["body"],sections=[5,10],wall=1.4,gap=0,mesh=["cup"]),
            mates=[],rules=[],assumptions=[],pending=[])
        src.write_text(json.dumps(design),encoding="utf-8")
        cls.store = Store(cls.root/"case")
        result = m1.execute(cls.store.base,"rebuild",str(src))
        if result["status"]!="published":
            raise AssertionError(result.get("message"))
        cls.export = m5_project.resource(cls.store,1,dict(action="export",part="cup"))
        cls.envelope = cls.store.base/cls.export["folder"]/"envelope.obj"

    def test_registry_intent_and_permissions(self):
        for q in ("造型回传","Rhino","Blender","工业设计","外壳"):
            self.assertIn("shape_exchange",{x["name"] for x in m2_resources.discover(q)["tools"]})
        work = {"requests":["外观"],"revision":1,"readonly":True}
        m2_resources.prepare(work,{})
        self.assertIn("shape_exchange",m2_resources.prompt(work)["tools"])
        invoke = lambda **kw:m2_resources.invoke(self.store,work,"shape_exchange",kw)
        self.assertIn("parts",invoke())
        self.assertEqual(work["tool_history"][-1]["origin"],"agent")
        self.assertIn("error",invoke(action="export",part="cup"))
        self.assertIn("error",invoke(action="apply",proposal="a"*64))
        self.assertIn("error",invoke(action="import",file=str(self.envelope)))
        self.assertIn("error",invoke(action="review",proposal="../"))
        self.assertEqual(work["tool_history"][-1]["summary"]["tone"],"fail")
        direct = m2_resources.standalone(self.store,"shape_exchange",dict(action="inspect",part="cup"),1)
        self.assertEqual(direct["status"],"ok")
        self.assertTrue((self.store.meta/"operations"/(direct["receipt"]["id"]+".json")).is_file())
        self.assertEqual(direct["result"]["features"]["bores"][0][4],3)
        self.assertEqual(direct["result"]["rotation_deg"],[0,0,90])
        self.assertEqual(direct["result"]["offset_mm"],[8,4,0])

    def test_non_form_is_locked_and_stale_ids_fail(self):
        exported = m5_project.resource(self.store,1,dict(action="export",part="body"))
        self.assertFalse(exported["editable"])
        self.assertNotIn("envelope.obj",exported["files"])
        for args in (dict(action="export",part="body",format="stl"),dict(action="style",part="body",profile=[1]*5),
                     dict(action="inspect",part="missing"), dict(action="review",proposal=self.export["context"])):
            with self.assertRaises(ValueError):
                m5_project.resource(self.store,1,args)
        with self.assertRaises(ValueError):
            m5_project.resource(self.store,0,{})
        for profile in ([1,1], [True,1,1,1,0], [1,1,1,1,91], [float("nan"),1,1,1,0]):
            with self.assertRaises(ValueError):
                m5_project.resource(self.store,1,dict(action="style",part="cup",profile=profile))
        with self.assertRaises(ValueError):
            m5_project.operator(self.store,1,dict(action="import",context=exported["context"],file=str(self.envelope),
                                                 units="mm",up="Z",tolerance=.1))

    def test_import_inspect_tamper_and_reject_do_not_publish(self):
        initial = self.store.path.read_bytes()
        imported = m5_project.operator(self.store,1,dict(action="import",context=self.export["context"],
                 file=str(self.envelope),units="mm",up="Z",tolerance=.15,points=32,sections=4))
        self.assertTrue(imported["eligible"],imported)
        action = dict(action="review",proposal=imported["proposal"])
        review = m5_project.resource(self.store,1,action)
        self.assertTrue(review["code"].startswith("form:"))
        self.assertIn(imported["proposal"],[p["proposal"] for p in m5_project.resource(self.store,1,{})["proposals"]])
        path = self.store.base/imported["folder"]/"design.json"
        saved = path.read_bytes()
        try:
            path.write_bytes(saved+b" ")
            with self.assertRaisesRegex(ValueError,"变化"):
                m5_project.operator(self.store,1,{**action,"action":"apply"})
        finally:
            path.write_bytes(saved)
        bad = m5_project.resource(self.store,1,dict(action="style",part="cup",profile=[.65,.65,.65,.65,0]))
        self.assertFalse(bad["eligible"])
        self.assertTrue(bad["failures"])
        rejected = m5_project.operator(self.store,1,dict(action="apply",proposal=bad["proposal"]))
        self.assertEqual(rejected["status"],"blocked")
        self.assertNotIn("code",rejected)
        self.assertEqual(self.store.path.read_bytes(),initial)
        self.assertTrue(self.store.verify(self.store.read())["ok"])


if __name__=="__main__":
    unittest.main()
