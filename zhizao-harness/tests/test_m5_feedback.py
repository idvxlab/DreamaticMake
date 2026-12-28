"""Actual STEP readback, software rendering and local planner payloads."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from PIL import Image

from zhizao import m1, m5, m5_feedback, visual_input
from zhizao.m1_store import Store
from test_m5_geometry import fabricate, part


def design():
    code = "result = cq.Workplane('XY').box(9,4,9)"
    return {"title":"夹层","parts":[part("near",code,[0,-4,0],color="#ff2200"),
                                      part("far",code,[0,4,0],color="#0022ff")],
            "appearance":{"intent":"保留两层颜色"},"pending":[],"rules":[],"assumptions":[]}


class CadFeedback(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store=Store(Path(temp.name)/"project")

    def sample(self):
        self.design=design()
        stage=self.store.meta/"staging"/uuid4().hex
        stage.parent.mkdir()
        measured=fabricate(stage,self.design)
        self.appearance=appearance=m5.review(stage,self.design,measured)
        self.stage=stage
        self.work={"revision":7,"attempt":3,"draft":self.design,"ready":{"id":stage.name}}
        visual_input._remember(self.work,stage,{"revision":8,"design":self.design,
                              "appearance":appearance,"project":"project"})

    def attach(self,work=None,visual=None):
        payload={}
        visual_input.attach(self.store,visual,payload,work=work or self.work)
        return payload

    def test_near_color_occludes_far_and_section_exposes_other_side(self):
        self.sample()
        self.assertEqual(self.appearance["status"],"pending")
        self.assertEqual(self.appearance["style_approval"],"pending")
        result=self.attach()
        feedback=result["cad_feedback"]
        self.assertTrue(feedback["checked"])
        self.assertEqual(feedback["source_sha256"],sha256((self.stage/"assembly.step").read_bytes()).hexdigest())
        self.assertEqual(feedback["revision"],8)
        self.assertEqual(feedback["attempt"],3)
        self.assertNotIn(str(self.store.base),str(feedback))
        with Image.open(BytesIO(result["_image_png"])) as sheet:
            size=m5_feedback.SIZE
            # At Y=0, the rear item is cut away. The red part is visible from behind.
            front=sheet.getpixel((size//2,24+size//2))
            cut=sheet.getpixel((size+size//2,48+size+size//2))
            self.assertGreater(front[0],front[2]+100)
            self.assertGreater(cut[0],cut[2]+100)
            rear=sheet.crop((0,24+size,size,48+2*size))
            self.assertTrue(any(b>r+100 for _,(r,g,b) in rear.getcolors(rear.width*rear.height)))

    def test_invalidated_snapshot_does_not_fall_back_to_earlier_preview(self):
        self.sample()
        for delta in [{"attempt":4},{"revision":8},{"ready":{"id":uuid4().hex}},
                      {"decision_pins":{"any":"changed"}},{"ready":None,"reference":self.work["ready"]}]:
            with self.subTest(delta=delta):
                result=self.attach({**self.work,**delta})
                self.assertNotIn("_image_png",result)
                self.assertEqual(result["cad_feedback"]["status"],"pending")
        changed=deepcopy(self.work)
        changed["draft"]["parts"][1]["color"]="#ffffff"
        self.assertNotIn("_image_png",self.attach(changed))
        for relative in (m5_feedback.IMAGE,"assembly.step"):
            file=self.stage/relative
            original=file.read_bytes()
            file.write_bytes(original+b"!")
            self.assertNotIn("_image_png",self.attach())
            file.write_bytes(original)

    def test_failed_check_must_match_latest_attempt_and_cannot_be_called_accepted(self):
        self.sample()
        self.work["ready"]=None
        self.work["trace"]=[{"action":"inspect_step","stage":self.stage.name,"errors":["clearance"]}]
        self.store.archive(self.stage)
        result=self.attach()
        self.assertFalse(result["cad_feedback"]["checked"])
        self.assertIn("_image_png",result)
        self.work["trace"].append({"action":"inspect_step","stage":uuid4().hex,"errors":["new"]})
        self.assertNotIn("_image_png",self.attach())

    def test_reference_region_only_contains_supplied_photos(self):
        self.sample()
        buf=BytesIO()
        Image.new("RGB",(60,40),(0,250,0)).save(buf,format="PNG")
        name=sha256(buf.getvalue()).hexdigest()+".png"
        refs=self.store.meta/"references"
        refs.mkdir()
        (refs/name).write_bytes(buf.getvalue())
        visual={"references":[{"view":"front","file":name}]}
        result=self.attach(visual=visual)
        self.assertIn("仅左栏",result["reference_order"])
        self.assertNotIn(str(refs),str(result["visual_requirements"]))
        with Image.open(BytesIO(result["_image_png"])) as sheet:
            self.assertEqual(sheet.getpixel((224,28+224)),(0,250,0))
            with Image.open(self.stage/m5_feedback.IMAGE) as original:
                self.assertEqual(sheet.crop((460,28,sheet.width,sheet.height)).tobytes(), original.tobytes())
        (self.stage/m5_feedback.IMAGE).unlink()
        result=self.attach(visual=visual)
        self.assertEqual(result["cad_feedback"]["status"],"pending")
        with Image.open(BytesIO(result["_image_png"])) as sheet:
            self.assertEqual(sheet.size,(448,448))

    def test_budget_exhaustion_keeps_measurements_pending(self):
        data=design()
        folder=self.store.base/"local"
        measured=fabricate(folder,data)
        with patch.object(m5_feedback,"render",side_effect=MemoryError):
            report=m5.review(folder,data,measured)
        self.assertEqual(report["status"],"pending")
        self.assertEqual(report["feedback"]["status"],"pending")
        self.assertEqual(len(report["views"]),4)
        self.assertFalse((folder/m5_feedback.IMAGE).exists())

    def test_one_sentence_without_reference_receives_checked_cad_for_next_decision(self):
        seen=[]
        def planner(payload):
            seen.append(payload)
            if len(seen)==1:
                return {**design(),"action":"build","message":"检查形态"},{}
            return {"action":"publish","message":"交付检查稿"},{}
        result=m1.execute(self.store.base,"ask","做一组颜色不同的夹层外观样件",planner=planner)
        self.assertEqual(result["status"],"published",result.get("message"))
        self.assertNotIn("_image_png",seen[0])
        self.assertEqual(len(seen),2)
        self.assertEqual(seen[1]["cad_feedback"]["source_sha256"],result["appearance"]["sha256"])
        self.assertEqual(seen[1]["cad_feedback"]["origin"],"candidate")
        self.assertTrue(seen[1]["cad_feedback"]["checked"])
        self.assertNotIn("reference_geometry",seen[1])
        self.assertIn("_image_png",seen[1])
        first={"attempt":0,"revision":1}
        old=self.attach(first)
        self.assertEqual(old["cad_feedback"]["origin"],"published_baseline")
        self.assertEqual(old["cad_feedback"]["revision"],1)
        self.assertIn("旧版",old["cad_feedback"]["scope"])
        self.assertNotEqual(old["_image_png"],seen[1]["_image_png"])
        for change in [{"attempt":1},{"prior_work":{"draft":design()}},{"reference":{"id":uuid4().hex}}]:
            self.assertNotIn("_image_png",self.attach({**first,**change}))
        def consult(payload):
            self.assertEqual(payload["cad_feedback"]["origin"],"published_baseline")
            self.assertEqual(payload["cad_feedback"]["source_sha256"],result["appearance"]["sha256"])
            return {"action":"answer","message":"查看已发布的配色与重合程度。"},{}
        read=m1.execute(self.store.base,"ask","只讨论当前配色，不修改设计",planner=consult)
        self.assertEqual(read["status"],"answer",read.get("message"))
        published=self.store.folder(self.store.read())
        (published/m5_feedback.IMAGE).write_bytes(b"changed")
        self.assertNotIn("_image_png",self.attach(first))

    def test_layout_without_separate_style_request_still_has_visual_review(self):
        data=design()
        del data["appearance"]
        root=self.store.base/"draft"
        result=m5.review(root,data,fabricate(root,data),integrated=True)
        self.assertEqual(result["status"],"pending")
        self.assertEqual(result["feedback"]["status"],"available")
