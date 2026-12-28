"""The trial kit must preserve the checked footprint without exporting user notes."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from zhizao import m1, m6_support_guidance as guidance, m6_trial, m6_workshop
from zhizao.m1_store import Store
if __package__:
    from .test_integrated_build import ASK, proposal
else:
    from test_integrated_build import ASK, proposal


class Guidance(TestCase):
    def setUp(self):
        names={"mod":"驱动模块","pad":"绝缘片","box":"壳体"}
        self.slot=dict(part="mod",mount="box",size=[33,26,9],step_mm=[32,25,9],local_mm=[25,32,9],
                       access="沿上方放入",base_support=dict(size_mm=[25,32],through="pad"))
        self.support=dict(project="motor",revision=4,part="mod",mount="box",through="pad",size_mm=[25,32],
                          source_revision=4,request_sha256=None,basis="设计声明",status="pass",required_mm2=800,
                          gap_mm=1,missing_mm2=0,reason="同一位置完整贴合。")
        self.check=dict(id="support/mod",value=0,parts=["mod","pad","box"],status="pass",
                        name="承托",unit="mm²",detail=self.support["reason"])
        self.report=dict(project="motor",revision=4,base=3,
            design=dict(title="电机座",parts=[dict(id=k,name=v,offset=[0,0,0]) for k,v in names.items()],mates=[]),
            measurements=dict(parts={k:dict(size=[32,25,9],local_size=[25,32,9]) for k in names}),
            checks=[self.check],interfaces={},integration=dict(project="motor",revision=4,slots=[self.slot],
                gaps=[],risks=[],support_checks=[self.support],support_assembly_sha256=sha256(b"assembly4").hexdigest()))

    def guide(self):
        with TemporaryDirectory() as root:
            stage=Path(root)
            (stage/"assembly.step").write_bytes(b"assembly4")
            m6_workshop.apply(stage,deepcopy(self.report),dict(revision=3,order_id="cart3",source_items=[],sourcing={}))
            return json.loads((stage/"workshop.json").read_bytes()), (stage/"workshop.md").read_text(encoding="utf-8")

    def test_intermediate_layer_is_visible_and_must_be_fitted(self):
        self.support["base_span_mm"]=[32.000001,25]
        data,guide=self.guide()
        self.assertIn("驱动模块（mod） → 绝缘片（pad） → 壳体（box）",guide)
        self.assertIn("25 × 32 mm（800 mm²）",guide)
        self.assertIn("底面到托面间距 1 mm",guide)
        self.assertIn("设计声明",guide)
        self.assertIn("粘接、受压变形和强度须另验",guide)
        self.assertEqual(data["physical_status"],"untested")
        test=next(x for x in data["tests"] if x["id"]=="support/mod")
        self.assertEqual(test["status"],"untested")
        self.assertEqual(test["parts"],["mod","pad","box"])
        self.assertIn("两面",test["criterion"])

    def test_missing_surface_and_projection_do_not_claim_contact(self):
        self.report["integration"]["gaps"]=["复核承托。"]
        self.support.update(status="fail",missing_mm2=50,reason="中间层未完整覆盖底面。")
        self.check.update(status="fail",value=50)
        data,guide=self.guide()
        self.assertEqual(data["status"],"fail")
        self.assertIn("缺少覆盖 50 mm²",guide)
        self.assertNotIn("模型整面贴合",guide)
        self.slot["base_support"].pop("through")
        self.support.update(status="projected",missing_mm2=0,through=None,reason="有间隙。")
        self.check.update(status="pending",value=0,parts=["mod","box"])
        data,guide=self.guide()
        self.assertIn("仅投影覆盖",guide)
        self.assertNotIn("模型整面贴合",guide)
        self.support.update(status="unknown",gap_mm=None,missing_mm2=None,reason="缺少读回。")
        self.check.update(value=None)
        data,guide=self.guide()
        self.assertIn("尚未核实贴合",guide)
        self.assertFalse(any(t["id"]=="support/mod" for t in data["tests"]))

    def test_source_axes_and_incomplete_readback(self):
        note="以长宽高 25 × 32 × 9 毫米设计"
        self.report["requirements"]=[dict(text=note,revision=2)]
        self.slot["user_envelope"]=pin=dict(part="mod",basis="用户设计要求",source_revision=2,
            request_sha256=sha256(note.encode()).hexdigest(),subject="保留在工程记录",local_mm=[25,32,9],status="pass")
        data,guide=self.guide()
        self.assertIn("r002 用户要求整件长宽高 25 × 32 × 9 mm，STEP 局部读回 25 × 32 × 9 mm。相符",guide)
        self.assertIn("32 × 25 × 9",guide)
        self.assertNotIn("保留在工程记录",str(data))
        pin.update(local_mm=[26,32,9],status="mismatch")
        self.assertIn("不符，先改图复核",self.guide()[1])
        self.slot.pop("local_mm")
        self.report["measurements"]["parts"]["mod"].pop("local_size")
        pin["status"]="missing"
        self.assertIn("缺少读回",self.guide()[1])
        pin["source_revision"]=3
        with self.assertRaisesRegex(ValueError,"整件外形"):
            guidance.slots(self.report)

    def test_reject_unbound_coverage(self):
        for patch in (dict(project="other"),dict(revision=3),dict(mount="pad"),dict(through="missing"),
                      dict(size_mm=[20,33]),dict(size_mm=[16,50]),dict(base_span_mm=[24,32]),
                      dict(required_mm2=600),dict(status="unknown"),dict(missing_mm2=1),
                      dict(source_revision=2),dict(basis="用户设计要求"),dict(part="box")):
            with self.subTest(patch=patch),self.assertRaisesRegex(ValueError,"整面承托"):
                self.report["integration"]["support_checks"]=[dict(self.support,**patch)]
                guidance.records(self.report)
        self.report["integration"]["support_checks"]=[]
        with self.assertRaisesRegex(ValueError,"整面承托"):
            guidance.records(self.report)

    def test_handbook_rejects_old_assembly_before_packaging(self):
        self.report["integration"]["support_assembly_sha256"]="a"*64
        with self.assertRaisesRegex(ValueError,"装配 STEP"):
            self.guide()


class SupportPacket(TestCase):
    @classmethod
    def setUpClass(cls):
        temp=TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root=Path(temp.name)/"support-demo"
        candidate=proposal()
        candidate["systems"]["prints"]=[dict(part=pid,material="PLA",up="+Z") for pid in ("base","arm")]
        actions=iter([candidate,dict(action="clarify",message="等待现场核对")])
        cls.brief=ASK+"。控制板按长 5、宽 5、高 4 毫米设计，5×5 的平底要完整托住。"
        m1.execute(root,"ask",cls.brief,planner=lambda ctx:(next(actions),{}))
        store=Store(root)
        cls.stage,cls.report=m1.checked_candidate(store,store.read())

    def test_export_shows_numeric_evidence_only(self):
        self.assertTrue(self.report["trial"]["available"],self.report["trial"])
        with ZipFile(self.stage/"trial.zip") as packet:
            self.assertIsNone(packet.testzip())
            guide=packet.read("workshop.md").decode()
            installation=json.loads(packet.read("workshop.json"))["installation"]
            self.assertIn("模型整面贴合",guide)
            self.assertIn("STEP 局部读回 5 × 5 × 4 mm",guide)
            self.assertNotIn(self.brief,guide)
            self.assertNotIn("request_sha256",str(installation))
            self.assertNotIn("subject",str(installation))
            self.assertEqual(installation["support_checks"][0]["required_mm2"],25)
            self.assertEqual(installation["support_checks"][0]["basis"],"用户设计要求")
            self.assertEqual(sha256(packet.read("assembly.step")).hexdigest(),
                             self.report["integration"]["support_assembly_sha256"])

    def test_refuse_stale_geometry_edited_guide_and_removed_test(self):
        report=deepcopy(self.report)
        report["integration"]["support_assembly_sha256"]="f"*64
        with self.assertRaisesRegex(ValueError,"整面承托"):
            m6_trial._pack(self.stage,report)
        data=json.loads((self.stage/"workshop.json").read_bytes())
        guide=(self.stage/"workshop.md").read_text(encoding="utf-8")
        hashes=(self.report["integration"]["support_assembly_sha256"],self.report["workshop"]["guide_sha256"])
        def verify():
            m6_trial._support_instructions(data,self.report,guide,*hashes)
        verify()
        guide=guide.replace("整面承托复核","承托复核")
        with self.assertRaisesRegex(ValueError,"整面承托"):
            verify()
        guide=(self.stage/"workshop.md").read_text(encoding="utf-8")
        data["tests"]=[t for t in data["tests"] if not t["id"].startswith("support/")]
        with self.assertRaisesRegex(ValueError,"实物复核"):
            verify()
        data["installation"]["support_checks"][0]["required_mm2"]=24
        with self.assertRaisesRegex(ValueError,"工程报告"):
            verify()
