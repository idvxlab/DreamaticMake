"""Trial packet integrity and scope using a real offline candidate and isolated project."""
from copy import deepcopy
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from zhizao import m1, m6_trial
from zhizao.m1_store import Store
if __package__:
    from .test_integrated_build import ASK,proposal
else:
    from test_integrated_build import ASK,proposal


class TrialPackage(TestCase):
    @classmethod
    def setUpClass(cls):
        temp=TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root=Path(temp.name)/"fixture"
        candidate=proposal()
        candidate["systems"]["prints"]=[dict(part=key,material="PLA",up="+Z") for key in ("base","arm")]
        actions=iter([candidate,dict(action="clarify",message="等待现场核对")])
        def planner(ctx):
            cls.latest=ctx
            return next(actions),{}
        cls.result=m1.execute(cls.root,"ask",ASK,planner=planner)
        cls.store=Store(cls.root)
        state=cls.store.read()
        cls.original,cls.data=m1.checked_candidate(cls.store,state)
        cls.context=state["work"]

    def setUp(self):
        self.report=deepcopy(self.data)
        self.work=deepcopy(self.context)
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage=Path(tmp.name)/"isolated"
        shutil.copytree(self.original,self.stage,ignore=shutil.ignore_patterns("trial.zip"))

    def test_known_export_fault_gets_targeted_recovery_without_leaking_arbitrary_errors(self):
        for fault,known in [(ValueError("舵机初筛分项扭矩与合计不符"),True),
                            (ValueError("舵机初筛分项扭矩与合计不符 Cookie=private"),False),
                            (OSError("local private path"),False)]:
            with self.subTest(fault=fault),patch.object(m6_trial,"_pack",side_effect=fault):
                result=m6_trial.apply(self.stage,self.report,self.work,eligible=True)
                self.assertFalse(result["available"])
                self.assertEqual("保留当前结构" in result["summary"],known)
                self.assertNotIn("private",str(result))
                self.assertFalse((self.stage/"trial.zip").exists())

    def test_candidate_uses_real_checks_without_publishing(self):
        self.assertEqual(self.result["revision"],0)
        trial=self.result["work"]["candidate"]["trial"]
        self.assertEqual(self.store.read()["history"],[])
        if self.report["systems"]["firmware"]["compile"]["status"]!="pass":
            self.assertFalse(trial["available"])
            self.assertFalse((self.original/"trial.zip").exists())
            return
        self.assertTrue(trial["available"],trial)
        packet=self.original/"trial.zip"
        self.assertEqual(sha256(packet.read_bytes()).hexdigest(),trial["sha256"])
        with ZipFile(packet) as z:
            self.assertIsNone(z.testzip())
            feedback=self.latest["observations"][-1]
            self.assertEqual(feedback["trial"]["files"],sorted(z.namelist()))
            self.assertEqual(feedback["workshop_counts"],self.report["workshop"]["counts"])
            self.assertEqual(feedback["distinct_poses"],self.report["motion"]["distinct_poses"])
            self.assertEqual(set(z.namelist()),{"00-试制须知.txt","assembly.step","checksums.json","main.py","main.mpy",
                "motion.json","preview.html","print/arm/print.stl","print/base/print.stl","purchase.csv","wiring.json",
                "workshop.json","workshop.md","calibration/GPIO8/main.py"})
            self.assertIn(b"BENCH_PIN = 8",z.read("calibration/GPIO8/main.py"))
            self.assertIn(b"BENCH_PIN = None",z.read("main.py"))
            self.assertEqual(json.loads(z.read("wiring.json"))["connection"],self.report["systems"]["circuit"]["connection"])
            self.assertIn("不可据此直接通电",z.read("00-试制须知.txt").decode("utf-8-sig"))
            self.assertIn("Content-Security-Policy",z.read("preview.html").decode())
            self.assertNotIn(ASK,z.read("workshop.md").decode())
            hashes=json.loads(z.read("checksums.json"))["sha256"]
            self.assertEqual(set(z.namelist())-{"checksums.json"},set(hashes))
            for name,checksum in hashes.items():
                self.assertEqual(sha256(z.read(name)).hexdigest(),checksum)
            self.assertEqual(z.read("assembly.step"),(self.original/"assembly.step").read_bytes())
            self.assertEqual(z.read("print/arm/print.stl"),(self.original/"print/arm/print.stl").read_bytes())
            self.assertEqual(z.read("main.py"),(self.original/"main.py").read_bytes())

    def test_print_demand_and_whole_slice_receipts_are_rechecked(self):
        plan=self.report["filament"]
        self.assertEqual(plan["revision"],1)
        self.assertEqual(plan,self.report["workshop"]["filament"])
        with ZipFile(self.original/"trial.zip") as packet:
            self.assertEqual(plan,json.loads(packet.read("workshop.json"))["filament"])
            self.assertIn(plan["summary"],packet.read("workshop.md").decode())
        path=self.stage/"workshop.json"
        raw=path.read_bytes()
        data=json.loads(raw)
        data["inventory"][next(i for i,v in enumerate(data["inventory"]) if v["source"]=="print")]["print"]["estimates"]["filament_g"]=0
        path.write_text(json.dumps(data),encoding="utf8")
        with self.assertRaises(ValueError):
            m6_trial._pack(self.stage,self.report)
        path.write_bytes(raw)
        proof=self.stage/self.report["systems"]["prints"]["arm"]["report"]
        proof.write_bytes(proof.read_bytes()+b" ")
        with self.assertRaises(ValueError):
            m6_trial._pack(self.stage,self.report)

    def test_installation_retains_dimensions_without_operator_note(self):
        from io import BytesIO
        target=self.stage/"workshop.json"
        data=json.loads(target.read_bytes())
        ref=dict(status="measured",version="revision-hash",features={"pitch":29},
                 binding="private-local-binding",scope="private-original-observation")
        slot=next(s for s in data["installation"]["slots"] if s["part"]=="drive")
        slot["reference"]=ref
        target.write_text(json.dumps(data),encoding="utf-8")
        with ZipFile(BytesIO(m6_trial._pack(self.stage,self.report)[0])) as packet:
            slots=json.loads(packet.read("workshop.json"))["installation"]["slots"]
            item=next(s for s in slots if s["part"]=="drive")
            self.assertEqual(item["reference"],dict(status="measured",version="revision-hash",features={"pitch":29}))
            self.assertNotIn(b"private-original-observation",packet.read("workshop.json"))
        self.assertIn("private-local-binding",target.read_text(encoding="utf-8"))
        point=dict(key="shaft_diameter",axis="y",peer="base",mm=11.8,version="revision-hash")
        ref["locations"]=[dict(point,binding="private-local-binding",scope="private-original-observation")]
        target.write_text(json.dumps(data),encoding="utf-8")
        with ZipFile(BytesIO(m6_trial._pack(self.stage,self.report)[0])) as packet:
            clean=packet.read("workshop.json")
            item=next(s for s in json.loads(clean)["installation"]["slots"] if s["part"]=="drive")
            self.assertEqual(item["reference"]["locations"],[point])
            self.assertNotIn(b"private-",clean)
        slot["access"]="路径不变，但安装工序已改"
        target.write_text(json.dumps(data),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"三维试装"):
            m6_trial._pack(self.stage,self.report)

    def test_reserve_projection_and_packet_cannot_replay_a_changed_assembly(self):
        report=self.report
        installation=json.loads((self.stage/"workshop.json").read_bytes())["installation"]
        rows=installation["reserve_checks"]
        self.assertTrue(rows)
        self.assertEqual(self.result["work"]["candidate"]["integration"]["reserve_checks"],rows)
        self.assertEqual(m1._engineering_view(report)["integration"]["reserve_checks"],rows)
        self.assertNotIn("note",report["integration"]["reserve_checks"][0])
        for field in ("visual","appearance_preservation","decision_pins","draft"):
            work=deepcopy(self.work)
            work[field]={"changed":True}
            self.assertTrue(m6_trial._validate(report,work,True))
        report["integration"]["reserve_assembly_sha256"]="f"*64
        with self.assertRaisesRegex(ValueError,"预留复查"):
            m6_trial._pack(self.stage,report)

    def test_reserve_trial_rejects_stale_json_and_edited_guide(self):
        path=self.stage/"workshop.json"
        saved=path.read_bytes()
        data=json.loads(saved)
        data["installation"]["reserve_checks"][0]["note"]="尚未复核"
        path.write_text(json.dumps(data),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"预留空间"):
            m6_trial._pack(self.stage,self.report)
        path.write_bytes(saved)
        guide=self.stage/"workshop.md"
        guide.write_bytes(guide.read_bytes().replace("预留空间复核".encode(),"预留复核".encode()))
        self.report["workshop"]["guide_sha256"]=sha256(guide.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError,"预留复查"):
            m6_trial._pack(self.stage,self.report)

    def test_default_deny_gaps_stale_and_changed_digital_results(self):
        self.assertFalse(m6_trial.apply(self.stage,self.report,self.work)["available"])
        for change in ("failure","clear","gaps","new_layout","wrong_revision","unsliced","uncompiled"):
            report,work=deepcopy(self.report),deepcopy(self.work)
            if change=="failure":
                report["checks"][0]["status"]="fail"
            elif change=="clear":
                report["checks"].clear()
            elif change=="gaps":
                report["integration"]["gaps"]=["缺少安装件"]
            elif change=="new_layout":
                work["layout"]["slots"][0]["size"][0]=12
            elif change=="wrong_revision":
                work["revision"]=5
            elif change=="unsliced":
                report["systems"]["prints"]["base"]["slice_status"]="pending"
            else:
                report["systems"]["firmware"]["compile"]["status"]="pending"
            self.assertFalse(m6_trial.apply(self.stage,report,work,eligible=True)["available"],change)
            self.assertFalse((self.stage/"trial.zip").exists())

    def test_never_include_sibling_files_hard_links_or_escaped_stl_paths(self):
        name="print/arm/print.stl"
        original=self.report["systems"]["prints"]["arm"]
        original["print_stl"]="../../.m1/state.json"
        with self.assertRaises(ValueError):
            m6_trial._pack(self.stage,self.report)
        original["print_stl"]=name
        (self.stage/"secret.bin").hardlink_to(self.stage/name)
        with self.assertRaises(ValueError):
            m6_trial._pack(self.stage,self.report)

    def test_changed_sources_and_privacy_fields_prevent_export(self):
        for name,suffix in [("assembly.step",b"x"),("main.py",b"x"),("print/base/print.stl",b"x"),
                            ("workshop.md",b"\napi_key=EXAMPLE"),("preview.html",b"\nuser@example.invalid")]:
            file=self.stage/name
            saved=file.read_bytes()
            file.write_bytes(saved+suffix)
            with self.assertRaises(ValueError,msg=name):
                m6_trial._pack(self.stage,self.report)
            file.write_bytes(saved)

    def test_single_button_preview_is_bound_to_the_verified_program_and_actual_motion(self):
        from zhizao import cad_viewer
        workshop=json.loads((self.stage/"workshop.json").read_bytes())
        preview=self.stage/"preview.html"
        data=cad_viewer.extract(preview.read_text("utf-8"),self.report["design"])
        timing=data["trigger"]
        self.assertEqual(timing,workshop["trigger"])
        self.assertEqual(timing,self.report["workshop"]["trigger"])
        self.assertEqual(timing["assembly_sha256"],sha256((self.stage/"assembly.step").read_bytes()).hexdigest())
        self.assertEqual(timing["source_sha256"],sha256((self.stage/"main.py").read_bytes()).hexdigest())
        self.assertEqual([timing[k] for k in ("motion_ms","home_ms","cycles","button_pin")],[1200,300,3,10])
        self.assertIn("模拟按一次",(self.stage/"workshop.md").read_text("utf-8"))
        for field,value in (("phase",.25),("parts",["base"]),("range",[-10,10])):
            report=deepcopy(self.report)
            report["design"]["motion"]["joints"][0][field]=value
            self.assertIsNone(cad_viewer.trigger_timing(report,timing["assembly_sha256"]))
        self.assertIsNone(cad_viewer.trigger_timing(self.report,"0"*64))
        for key,value in (("status","pending"),("cycles",1),("source_sha256","0"*64)):
            report=deepcopy(self.report)
            report["systems"]["firmware"]["virtual_io"][key]=value
            self.assertIsNone(cad_viewer.trigger_timing(report,timing["assembly_sha256"]))
        report=deepcopy(self.report)
        data["trigger"]["home_ms"]=0
        cad_viewer._render(preview,data)
        report["workshop"]["preview_sha256"]=sha256(preview.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError,"单次触发预览"):
            m6_trial._pack(self.stage,report)

    def test_walkthrough_cannot_be_replaced_or_renumbered_in_the_trial(self):
        from zhizao import cad_viewer
        work=json.loads((self.stage/"workshop.json").read_bytes())
        plan=work["walkthrough"]
        self.assertEqual(plan["assembly_sha256"],work["assembly_sha256"])
        self.assertEqual(plan["revision"],self.report["revision"])
        html=self.stage/"preview.html"
        src=html.read_text(encoding="utf-8")
        self.assertEqual(cad_viewer.extract(src,self.report["design"])["walkthrough"],plan)
        guide=(self.stage/"workshop.md").read_text(encoding="utf-8")
        for i,step in enumerate(plan["steps"],1):
            self.assertIn(f"{i}. **{step['title']}**",guide)
        self.assertTrue(all(r["status"]=="untested" for r in work["tests"]))
        wrong=deepcopy(plan)
        wrong["steps"].reverse()
        cad_viewer.refresh(html,wrong,self.report["design"])
        with self.assertRaisesRegex(ValueError,"三维试装"):
            m6_trial._pack(self.stage,self.report)
        cad_viewer.refresh(html,plan,self.report["design"])
        work["sequence"]["steps"].reverse()
        (self.stage/"workshop.json").write_text(json.dumps(work),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"试装顺序"):
            m6_trial._pack(self.stage,self.report)

    def test_order_uses_line_and_variant_never_links_or_formulas(self):
        row=dict(line=2,part="led",name=" =1+1",needed="2 件",decision="待核",variant="@OTHER",
                 platforms=["淘宝"],supply_status="domestic_listing",gaps=["接头"],url="https://example.invalid")
        body=m6_trial._bill([row]).decode("utf-8-sig")
        self.assertNotIn("https",body)
        cells=list(csv.reader(StringIO(body)))[1]
        self.assertEqual(cells[0:6],["2","led","'=1+1","2 件","'@OTHER","待核"])
        self.assertIn("待核价",cells)
