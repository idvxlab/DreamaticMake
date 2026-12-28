"""Host integration tests. Scripted choices, real workers, no network or model calls."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import json
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from zhizao import m1, m2_purchase, visual_input, kinematics, codex_backend
from zhizao.m1_store import Store


def part(key,xyz,size=(4,4,4)):
    return dict(id=key,name=key,offset=xyz,color="#408487",code=f"result = cq.Workplane('XY').box{size}")


def example():
    return dict(title="离线检查试件",parts=[part("body",[0,0,0]),part("stop",[12,0,0])],
        appearance={"intent":"对照实物几何","mesh":["body"]},
        motion={"joints":[dict(parts=["body"],kind="slide",range=[0,5],axis=[1,0,0])],
                "insertions":[{"part":"body","from":[0,0,30]}],
                "tools":[dict(part="body",at=[0,0,2],axis=[0,0,1],radius=2,length=12)]},
        systems={"prints":[dict(part="body",material="PLA",up="+Z",ambient_c=25,load_n=1)]},
        rules=[],pending=[],assumptions=[])


class Engineering(unittest.TestCase):
    def test_run_budget_stops_at_the_floor_of_either_window(self):
        from zhizao import planner
        server=object.__new__(codex_backend._Server)
        with patch.dict(os.environ, ZHIZAO_QUOTA_MIN="50"):
            with TemporaryDirectory() as folder:
                store=Store(Path(folder)/"run-limit")
                self.assertEqual(m1.view(store,store.read())["codex_quota_floor"],50)
            for primary,secondary in [(50,12),(20,50),(51,45),(19,65),(49,40)]:
                limits=dict(primary=dict(usedPercent=primary),secondary=dict(usedPercent=secondary))
                with patch.object(server, "rpc", return_value=dict(rateLimitsByLimitId=dict(codex=limits))):
                    if max(primary,secondary)>=50:
                        with self.assertRaisesRegex(codex_backend.QuotaUnavailable,"50%"):
                            server.remaining(100)
                    else:
                        self.assertEqual(server.remaining(100),51)
            with patch.object(planner.shutil,"which",return_value="node"),patch.object(planner.subprocess,"run") as probe:
                probe.return_value.returncode=30
                with self.assertRaisesRegex(codex_backend.QuotaUnavailable,"50%"):
                    planner.quota()

    def setUp(self):
        d=TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.project=Path(d.name)/"project"
        self.store=Store(self.project)

    def build(self,design):
        file=self.project.parent/"design.json"
        file.write_text(json.dumps(design),encoding="utf8")
        return m1.execute(self.project,"rebuild",str(file))

    def test_assembly_reference_and_visual_lock(self):
        design=example()
        first=self.build(design)
        self.assertEqual(first["status"],"published",first["message"])
        folder=self.project/first["active"]
        self.assertEqual(first["appearance"]["sha256"],first["motion"]["source_sha256"])
        self.assertEqual(len(first["motion"]["timeline"]),13)
        self.assertIn("print/body/print.stl",first["files"])
        self.assertIn("build-guide.md",first["files"])
        self.assertIn("motion.json",first["files"])
        self.assertIn("白模",(folder/"preview.html").read_text(encoding="utf8"))
        image=(folder/first["appearance"]["views"]["front"]["image"]).read_bytes()
        filename=sha256(image).hexdigest()+".png"
        (self.store.meta/"references").mkdir()
        (self.store.meta/"references"/filename).write_bytes(image)
        (self.store.meta/"inputs").mkdir()
        op=str(uuid4())
        delta={"references":[{"file":filename,"view":"front","min_iou":.95}],
               "locks":[{"view":"front","min_iou":.999}],
               "feedback":[{"view":"side","text":"保持正面尺寸不变","rect":[0,.1,.7,.8]}]}
        (self.store.meta/"inputs"/(op+".json")).write_text(json.dumps(delta))
        design["systems"]={}
        steps=iter([dict(design,action="build",message="对照"),dict(action="publish",message="完成")])
        def planner(payload):
            self.assertTrue(payload["_image_png"].startswith(b"\x89PNG"))
            self.assertEqual(payload["visual_requirements"]["locks"][0]["revision"],1)
            self.assertNotIn(str(self.project),repr(payload["visual_requirements"]))
            return next(steps),{}
        next_view=m1.execute(self.project,"ask","保持正面外形并取消试切",1,op,planner=planner)
        self.assertEqual(next_view["status"],"published",next_view.get("work") or next_view["message"])
        self.assertNotIn("print/body/print.stl",next_view["files"])
        self.assertEqual(next_view["appearance"]["locks"][0]["status"],"pass")
        self.assertIn("visual",next_view["impact"]["changes"]["specifications"])
        design["parts"][1]["offset"][0]=25
        result=self.build(design)
        self.assertEqual(result["status"],"blocked")
        self.assertEqual(result["revision"],2)
        self.assertTrue(self.store.verify(self.store.read())["ok"])

    def test_midpath_and_access_are_independent_of_static_check(self):
        design=example()
        design.pop("systems")
        design.pop("appearance")
        spec=design["motion"]
        spec["joints"][0].update(range=[0,24],law="linear")
        spec["insertions"][0]["from"]=[24,0,0]
        spec["tools"][0].update(at=[2,0,0],axis=[1,0,0],length=20)
        result=self.build(design)
        self.assertEqual(result["status"],"blocked",result["message"])
        obs=self.store.read()["work"]["observations"][-1]
        ids={c["id"] for c in obs["checks"] if c["status"]=="fail"}
        self.assertEqual(ids,{"motion/travel","motion/insert0","motion/tool0"})
        self.assertEqual(obs["measurements"]["pairs"][0]["overlap"],0)
        self.assertEqual(obs["motion"]["worst"][0]["fraction"],.5)
        self.assertEqual(result["revision"],0)

    def test_form_and_offcentre_rotation(self):
        design=example()
        design.pop("systems")
        design["parts"][0]["code"]='form:{"sections":[[0,0,0,6,7,2],[4,0,0,7,6,3],[7,0,0,4,5,2]]}'
        design["motion"]={"joints":[dict(parts=["body"],kind="rotate",origin=[0,0,1],axis=[0,0,2],range=[-45,45])]}
        result=self.build(design)
        self.assertEqual(result["status"],"published",result["message"])
        folder=self.project/result["active"]
        self.assertTrue(result["appearance"]["geometry"])
        compile((folder/"models"/"body.py").read_text(encoding="utf8"),"body.py","exec")
        self.assertEqual(result["motion"]["spec"]["joints"][0]["axis"],[0,0,1])

    def test_inbox_is_host_owned(self):
        for field in ({"references":[{"view":"front","file":"../x.png"}]},
                      {"locks":[{"view":"top","_baseline":"other"}]},
                      {"locks":[{"view":"side","rect":[.6,0,.5,1]}]}):
            with self.assertRaises(ValueError):
                visual_input.merge({},field,1)
        with self.assertRaises(ValueError):
            kinematics.normalize({"joints":[dict(kind="slide",parts=["body"],axis=[0,0,0],range=[0,9])]},example()["parts"])
        with self.assertRaises(ValueError):
            m1.extension('{"x":NaN}',{},"systems")
        with patch.dict(os.environ,ZHIZAO_QUOTA_MIN="10"):
            self.assertEqual(codex_backend.quota_floor(),10)
        with patch.dict(os.environ,ZHIZAO_QUOTA_MIN="1"):
            self.assertEqual(codex_backend.quota_floor(),30)

    def test_shop_channel_not_consultation(self):
        self.assertFalse(m1.consultation("我想做一个带开关的模型，买东西只查淘宝，请给我装配模型。"))
        self.assertTrue(m1.consultation("先不要建模，买东西只查淘宝"))
        self.assertTrue(m1.consultation("只查淘宝"))
        self.assertEqual(m2_purchase.scope(["买东西只查淘宝","需要小一号"]),["Taobao"])
        self.assertEqual(m2_purchase.scope(["买东西只查淘宝","改用京东"]),["JD"])
        self.assertFalse(m2_purchase.wanted("设计两个配合件，不需要采购"))
        self.assertEqual(m2_purchase.scope(["只查淘宝","不需要采购"]),[])
        work={"requests":["设计两个配合件，不需要采购"]}
        m1.m2_resources.prepare(work,{})
        self.assertNotIn("sourcing",work["methods"])

    def test_failed_repair_preserves_last_preview(self):
        good=example()
        for key in ("motion","systems","appearance"):
            del good[key]
        wrong=deepcopy(good)
        wrong["parts"][1]["offset"]=[0,0,0]
        attempts=iter([dict(good,action="build",message="初稿"),dict(wrong,action="build",message="尝试修订"),
                       dict(action="clarify",message="无可发布候选")])
        reply=m1.execute(self.project,"ask","设计离线试件",planner=lambda p:(next(attempts),{}))
        self.assertEqual(reply["revision"],0)
        self.assertTrue(reply["work"]["candidate"]["previous"])
        self.assertEqual(reply["research"]["evidence_scope"],"previous_draft")
        with self.assertRaises(ValueError):
            m1.checked_candidate(self.store,self.store.read())
