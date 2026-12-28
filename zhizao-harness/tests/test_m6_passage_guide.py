"""A probe result is a geometric observation; a physical fit stays open."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from zhizao import m1, m6_passage_guide as passage, m6_trial, m6_workshop
from zhizao.m1_rules import digest
from zhizao.m1_store import Store
if __package__:
    from .test_integrated_build import ASK, proposal
else:
    from test_integrated_build import ASK, proposal


def bind(report,assembly):
    spec=dict(id="ab"*8,part="cpu",section_mm=[11,7],candidate="1"*64,candidate_sha256="d"*64,
              source_revision=max(1,report["revision"]-1),reference_only=True,model={"offset":[2,3,4]},
              receipt="private-receipt-only",source_metadata={"private":"do not publish"})
    row={k:spec[k] for k in ("id","part","section_mm","source_revision","reference_only","candidate_sha256")}
    row.update(revision=report["revision"],assembly_sha256=assembly,criterion_sha256=digest(spec),status="pass",
               target_contact=True,nearest_other_mm=.32,blockers=[],contacts=[],start_mm=[-4,3,2],
               direction=[-1,0,0],width_axis=[0,1,0],travel_mm=55,
               pairs=[dict(part="cpu",distance_mm=0.,status="contact"),
                      dict(part="base",distance_mm=.32,status="clear")],detail="仅为参考件的几何试算。")
    check=dict(id="passage/"+spec["id"],name="cpu 直插通道",parts=sorted(report["measurements"]["parts"]),
               value=.32,unit="mm",criterion=row["criterion_sha256"],status="pass",detail=row["detail"])
    report["design"]["passages"]=[spec]
    report["passage_checks"]=[row]
    report["checks"].append(check)
    return spec,row,check


class PassageGuide(TestCase):
    def setUp(self):
        names={"cpu":"控制模块","base":"壳体"}
        self.sha=sha256(b"assembly").hexdigest()
        self.report=dict(revision=3,base=2,project="test",
            design=dict(parts=[dict(id=k,name=v,offset=[0,0,0]) for k,v in names.items()],
                        mates=[],title="直插通道示例"),
            measurements=dict(parts={k:dict(size=[12,11,10],local_size=[12,11,10]) for k in names}),
            checks=[],interfaces={})
        self.spec,self.row,self.check=bind(self.report,self.sha)

    def render(self):
        with TemporaryDirectory() as tmp:
            stage=Path(tmp)
            (stage/"assembly.step").write_bytes(b"assembly")
            m6_workshop.apply(stage,self.report,dict(revision=2,source_items=[]))
            return json.loads((stage/"workshop.json").read_bytes()),(stage/"workshop.md").read_text(encoding="utf-8")

    def test_support_is_optional_and_binds_the_face_to_this_assembly(self):
        seat=dict(status="measured",part="cpu",mount="base",area_mm2=81.269,normal=[0,0,-1],
                  reference_area_mm2=95.,gap_mm=.5,assembly_sha256=self.sha,reason="private")
        self.row["reference_seat"]=seat
        data,guide=self.render()
        self.assertIn("81.27 mm²",guide)
        self.assertIn("两面相距 0.5 mm",guide)
        self.assertIn("投影不能证明贴合或强度",guide)
        self.assertNotIn("reason",data["installation"]["passage_checks"][0]["reference_seat"])
        for key,value in (("part","base"),("mount","cpu"),("area_mm2",96),("gap_mm",-1),
                          ("assembly_sha256","f"*64),("normal",[0,0,.5])):
            with self.subTest(key=key):
                self.row["reference_seat"]=dict(seat,**{key:value})
                with self.assertRaises(ValueError):
                    passage.records(self.report,self.sha)
        self.row["reference_seat"]=dict(seat,status="unknown",area_mm2=None)
        _,guide=self.render()
        self.assertIn("未能确定唯一承面",guide)
        self.assertNotIn("81.27",guide)

    def test_without_layout_or_motion_still_prints_the_same_check(self):
        data,guide=self.render()
        row,=data["installation"]["passage_checks"]
        self.assertEqual(row["nearest_parts"],["base"])
        self.assertEqual(row["criterion_sha256"],digest(self.spec))
        self.assertNotIn("receipt",row)
        self.assertNotIn("candidate",row)
        self.assertNotIn("source_metadata",row)
        self.assertNotIn("pairs",row)
        for text in ("控制模块（cpu）","参考件的几何试算","未据此选定型号","实物试配或电气验证",
                     "宽 × 高 11 × 7 mm","0.32 mm","最近为 base","外移方向（-1，0，0）","55 mm","r002"):
            self.assertIn(text,guide)
        test,=[t for t in data["tests"] if t["id"]==self.check["id"]]
        self.assertEqual(test["status"],"untested")
        self.assertEqual(test["parts"],["cpu","base"])
        self.assertIn("固定前核实偏心和伸入长度",guide)

    def test_failed_obstructed_and_missing_evidence_never_become_a_trial_pass(self):
        self.row.update(status="fail",nearest_other_mm=0.,blockers=["base"],detail="有干涉。")
        self.row["pairs"][1].update(status="interference",distance_mm=0.)
        self.check.update(status="fail",value=0.,detail=self.row["detail"])
        data,guide=self.render()
        self.assertEqual(data["status"],"fail")
        self.assertIn("未通过，暂停试装",guide)
        self.assertIn("发生干涉的零件有 base",guide)
        self.assertFalse(any(t["id"].startswith("passage/") for t in data["tests"]))
        for key in ("pairs","start_mm","direction","width_axis","travel_mm"):
            self.row.pop(key)
        self.row.update(nearest_other_mm=None,target_contact=False,blockers=[],detail="缺少本版依据。")
        self.check.update(value=None,detail=self.row["detail"])
        _,guide=self.render()
        self.assertIn("位置或方向证据不全",guide)
        self.assertIn("未确认贴靠目标件",guide)
        self.assertNotIn("最小净距为 0 mm",guide)

    def test_reject_stale_spec_assembly_verdict_or_witnesses(self):
        for patch in (dict(assembly_sha256="f"*64),dict(section_mm=[7,11]),dict(part="base"),
                      dict(candidate_sha256="e"*64),dict(criterion_sha256="e"*64),dict(revision=1),
                      dict(reference_only=False),dict(source_revision=1),dict(source_revision=True),
                      dict(status="fail"),dict(target_contact=False),dict(contacts=["base"]),dict(blockers=["base"]),
                      dict(start_mm=None),dict(direction=[0,0,0]),dict(width_axis=[-1,0,0]),dict(travel_mm=0),
                      dict(nearest_other_mm=.01),dict(nearest_other_mm=float("nan")),dict(pairs=[])):
            with self.subTest(patch=patch),self.assertRaisesRegex(ValueError,"通道"):
                passage.records(dict(self.report,passage_checks=[dict(self.row,**patch)]),self.sha)
        for patch in (dict(criterion="a"*64),dict(status="fail"),dict(value=.1),dict(unit="mm²")):
            with self.subTest(check=patch),self.assertRaisesRegex(ValueError,"通道"):
                passage.records(dict(self.report,checks=[dict(self.check,**patch)]),self.sha)
        self.spec["model"]["offset"][2]=40
        with self.assertRaisesRegex(ValueError,"通道"):
            self.render()

    def test_numerical_contact_even_with_matching_summary_cannot_pass(self):
        for value in (0.,1e-6,None,False):
            self.check["value"]=self.row["nearest_other_mm"]=self.row["pairs"][1]["distance_mm"]=value
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,"通道"):
                passage.records(self.report,self.sha)

    def test_rebuilt_project_preserves_the_original_revision_but_never_borrows_its_verdict(self):
        self.report.update(revision=1,base=0)
        self.row.update(revision=1,source_revision=24)
        self.spec.update(source_revision=24)
        for origin in (None,"","test","TEST","  ","../renamed","x\\renamed"):
            if origin is not None:
                self.spec["source_project"]=origin
            self.row["criterion_sha256"]=self.check["criterion"]=digest(self.spec)
            with self.subTest(origin=origin),self.assertRaisesRegex(ValueError,"通道"):
                passage.records(self.report,self.sha)
        self.spec["source_project"]="previous-model"
        with self.assertRaisesRegex(ValueError,"通道"):
            passage.records(self.report,self.sha)
        self.row["criterion_sha256"]=self.check["criterion"]=digest(self.spec)
        data,guide=self.render()
        record,=data["installation"]["passage_checks"]
        self.assertEqual(record["source_project"],"previous-model")
        self.assertEqual(record["revision"],1)
        self.assertIn("原工程「previous-model」r024",guide)
        self.assertIn("本工程 r001 已另行复核，两版资料勿混用",guide)
        self.row["source_project"]="different-model"
        with self.assertRaisesRegex(ValueError,"通道"):
            passage.records(self.report,self.sha)

    def test_duplicate_missing_and_reordered_evidence(self):
        with self.assertRaises(ValueError):
            passage.records(dict(self.report,passage_checks=[]),self.sha)
        second=deepcopy(self.report)
        for key,row in ((self.report["design"]["passages"],self.spec),(self.report["passage_checks"],self.row),
                        (self.report["checks"],self.check)):
            key.append(deepcopy(row))
        with self.assertRaises(ValueError):
            passage.records(self.report,self.sha)
        spec,row,check=second["design"]["passages"][0],second["passage_checks"][0],second["checks"][0]
        spec["id"]=row["id"]="c"*16
        check["id"]="passage/"+spec["id"]
        row["criterion_sha256"]=check["criterion"]=digest(spec)
        self.report["design"]["passages"][1]=spec
        self.report["passage_checks"][1]=row
        self.report["checks"][1]=check
        self.assertEqual(len(passage.records(self.report,self.sha)),2)
        self.report["passage_checks"].reverse()
        with self.assertRaises(ValueError):
            passage.records(self.report,self.sha)


class PassagePacket(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root=Path(tmp.name)/"test-machine"
        candidate=proposal()
        candidate["systems"]["prints"]=[dict(part=p,material="PLA",up="+Z") for p in ("base","arm")]
        actions=iter([candidate,dict(action="clarify",message="等待现场核对")])
        m1.execute(root,"ask",ASK,planner=lambda ctx:(next(actions),{}))
        store=Store(root)
        state=store.read()
        cls.original,cls.report=m1.checked_candidate(store,state)
        cls.work=state["work"]

    def test_legacy_and_whitelisted_packet_reject_tampering(self):
        data=json.loads((self.original/"workshop.json").read_bytes())
        self.assertNotIn("passage_checks",data["installation"])
        self.assertNotIn("passage_sha256",self.report["workshop"])
        with TemporaryDirectory() as tmp:
            stage=Path(tmp)/"stage"
            shutil.copytree(self.original,stage,ignore=shutil.ignore_patterns("trial.zip"))
            report=deepcopy(self.report)
            spec,row,check=bind(report,data["assembly_sha256"])
            m6_workshop.apply(stage,report,self.work)
            payload,_=m6_trial._pack(stage,report)
            with ZipFile(BytesIO(payload)) as packet:
                doc=packet.read("workshop.md").decode()
                manifest=json.loads(packet.read("workshop.json"))
                self.assertIn("直通空间复核",doc)
                self.assertIn("0.32 mm",doc)
                self.assertNotIn(spec["receipt"],str(manifest)+doc)
                self.assertNotIn("source_metadata",str(manifest))
                self.assertEqual(manifest["installation"]["passage_checks"][0]["section_mm"],[11,7])
                self.assertEqual(sum(t["id"]==check["id"] for t in manifest["tests"]),1)
            book=stage/"workshop.json"
            raw=book.read_bytes()
            for field in ("installation","tests"):
                data=json.loads(raw)
                if field=="installation":
                    data["installation"]["passage_checks"][0]["start_mm"]=[1,2,3]
                else:
                    data["tests"]=[t for t in data["tests"] if t["id"]!=check["id"]]
                book.write_text(json.dumps(data),encoding="utf-8")
                with self.subTest(field=field),self.assertRaisesRegex(ValueError,"通道"):
                    m6_trial._pack(stage,report)
            book.write_bytes(raw)
            guide=stage/"workshop.md"
            original=guide.read_bytes()
            for old in ("直通空间复核","固定前核实偏心和伸入长度"):
                guide.write_bytes(original.replace(old.encode(),b"removed"))
                report["workshop"]["guide_sha256"]=sha256(guide.read_bytes()).hexdigest()
                with self.subTest(text=old),self.assertRaisesRegex(ValueError,"通道"):
                    m6_trial._pack(stage,report)
            guide.write_bytes(original)
            report["workshop"]["guide_sha256"]=sha256(original).hexdigest()
            row["travel_mm"]=99
            with self.assertRaisesRegex(ValueError,"通道"):
                m6_trial._pack(stage,report)
