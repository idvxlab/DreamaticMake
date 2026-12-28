"""Offline, version-bound drive screening. Synthetic masses, a real placed STEP."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import m1_weighing, m6_drive_load as load, printability
from zhizao.m1_rules import digest
from zhizao.m6_types import file_hash, store
from test_m5_geometry import fabricate, part


class SourcingScreen(unittest.TestCase):
    def setUp(self):
        self.output = dict(part="motor",kind="servo",period_ms=1000,joint=0)
        self.joint = dict(kind="rotate",law="sine",cycles=3,range=[0,64])
        self.spec = dict(control=dict(outputs=[self.output]),components=[dict(part="motor",v=5)])
        self.design = dict(systems=self.spec,motion=dict(period_s=3,joints=[self.joint]))

    def test_unambiguous_target_with_or_without_explicit_link(self):
        hint = load.screen(self.design,"motor")
        for field in ("直驱","64°","5 V","0.2984 秒","带载","扭矩"):
            self.assertIn(field,hint)
        self.output.pop("joint")
        self.assertEqual(load.screen(self.design,"motor"),hint)
        self.assertEqual(load.screen(self.design,"other"),"")
        self.spec["components"].clear()
        self.assertNotIn(" V",load.screen(self.design,"motor"))
        self.design["motion"]["joints"].append(deepcopy(self.joint))
        self.assertEqual(load.screen(self.design,"motor"),"")
        self.output["joint"]=1
        self.assertTrue(load.screen(self.design,"motor"))
        self.spec["control"]["outputs"].append(dict(self.output,part="duplicate"))
        self.assertEqual(load.screen(self.design,"motor"),"")

    def test_no_hint_for_unusable_input(self):
        for missing in (None,{},dict(motion={}),dict(systems={"control":None}),True):
            self.assertEqual(load.screen(missing,"motor"),"")
        for change in (dict(range=[1,1]),dict(range=["0",2]),dict(range=[False,3]),
                       dict(range=[0,math.nan]),dict(range=[]),dict(law="linear"),
                       dict(kind="slide"),dict(cycles=2),dict(cycles=0)):
            with self.subTest(change=change),patch.dict(self.joint,change):
                self.assertEqual(load.screen(self.design,"motor"),"")
        for change in (dict(joint=-1),dict(joint=False),dict(joint=4),dict(period_ms=900),dict(kind="pwm")):
            with self.subTest(change=change),patch.dict(self.output,change):
                self.assertEqual(load.screen(self.design,"motor"),"")


class TorqueAccounting(unittest.TestCase):
    def test_identical_total_at_issue_and_replay_even_for_a_one_ulp_difference(self):
        terms=[dict(part=key,gravity_n_mm=0.,inertia_n_mm=peak)
               for key,peak in zip(("pivot","tip","arm"),(.1,.2,.3))]
        total=load._partial_torque(terms)
        self.assertEqual(total,.6)
        self.assertEqual(load._partial_torque(terms[::-1]),total)
        sequential=0.
        for t in terms:
            sequential+=t["gravity_n_mm"]+t["inertia_n_mm"]
        self.assertEqual(sequential,math.nextafter(total,math.inf))
        item=dict(status="pending",parts=[t["part"] for t in terms],included=terms,
                  missing=[],partial_torque_n_mm=total)
        result=dict(mass_accounting=1,status="pending",channels=[item])
        report=dict(systems=dict(drive_load=result))
        with patch.object(load,"assess",return_value=deepcopy(result)):
            load.verify(None,report)
            for invalid in (sequential,math.nextafter(total,0.),None):
                with patch.dict(item,partial_torque_n_mm=invalid),self.assertRaisesRegex(ValueError,"合计"):
                    load.verify(None,report)

    def test_unknown_is_distinct_from_zero_and_invalid_peaks_are_refused(self):
        self.assertIsNone(load._partial_torque([]))
        self.assertEqual(load._partial_torque([dict(gravity_n_mm=0.,inertia_n_mm=0.)]),0.)
        for v in (-.1,True,math.nan,math.inf):
            with self.subTest(value=v),self.assertRaises(ValueError):
                load._partial_torque([dict(gravity_n_mm=0.,inertia_n_mm=v)])


class DriveBoundary(unittest.TestCase):
    def test_any_timing_receipt_blocks_missing_or_downgraded_load_profile(self):
        joint,link={},{}
        servo=dict(kind="servo",joint_evidence=link)
        systems=dict(firmware=dict(outputs=[servo]))
        report=dict(design=dict(motion=dict(joints=[joint])),systems=systems)
        load.verify(None,report)  # Legacy releases may predate the load report.
        for row in (joint,servo,link):
            with patch.dict(row,time_law="rest_ends"):
                with self.assertRaisesRegex(ValueError,"缺少"):
                    load.verify(None,report)
                with patch.dict(systems,drive_load=dict(status="pending")),self.assertRaisesRegex(ValueError,"版本"):
                    load.verify(None,report)
        with patch.dict(servo,kind="digital"),patch.dict(joint,time_law="rest_ends"):
            load.verify(None,report)

    def test_center_starts_have_a_velocity_jump_but_endpoints_do_not(self):
        j=dict(range=[-30,30],phase=-.25)
        edge=load._boundary(j,4000,True)
        self.assertEqual(edge["start_deg"],0)
        self.assertAlmostEqual(edge["edge_speed_deg_s"],-15*math.pi)
        self.assertTrue(edge["from_rest_jump"] and edge["to_hold_jump"])
        self.assertIsNone(load._boundary(j,4000,False)["to_hold_jump"])
        for phase in (0,.5,-.5,1,-1):
            endpoint=load._boundary(dict(j,phase=phase),4000,True)
            self.assertFalse(endpoint["from_rest_jump"] or endpoint["to_hold_jump"])
        reversed_bounds=load._boundary(dict(j,range=[30,-30]),4000,True)
        self.assertAlmostEqual(reversed_bounds["edge_speed_deg_s"],15*math.pi)
        smooth=load._boundary(dict(j,time_law="rest_ends"),4000,True)
        self.assertEqual(smooth["edge_speed_deg_s"],0.)
        self.assertFalse(smooth["from_rest_jump"] or smooth["to_hold_jump"])

    def test_rest_ends_bounds_cover_derivatives_of_the_whole_multicycle_command(self):
        joint=dict(kind="rotate",law="sine",cycles=3,range=[-30,30],phase=-.25,time_law="rest_ends")
        _,speed,accel=load._target(joint,6,2000)
        self.assertAlmostEqual(speed,30*math.pi*1.512)
        self.assertAlmostEqual(accel,math.radians(30)*((math.pi*1.512)**2+math.pi*8))
        # Independent finite differences also cover both ends and both joins.
        def position(t):
            ramp=min(t,6-t)
            if ramp<.5:
                y=ramp/.5
                warped=.5*y**3*(6+y*(3*y-8))
                t=warped if t<3 else 6-warped
            return -30*math.cos(math.pi*t+math.tau*joint["phase"])
        dt=.001
        samples=[0.,*(position(i*dt) for i in range(6001)),0.]
        rates=[(b-a)/dt for a,b in zip(samples,samples[1:])]
        observed=max(math.radians(abs(b-a)/dt) for a,b in zip(rates,rates[1:]))
        self.assertLess(max(map(abs,rates)),speed)
        self.assertLess(observed,accel)
        self.assertGreater(observed,math.radians(30)*math.pi**2)
        with self.assertRaises(ValueError):
            load._target(dict(joint,time_law="unknown"),6,2000)

    def test_static_load_is_resolved_at_the_start_pose_without_adding_bending_to_drive(self):
        j=dict(origin=[0,0,10],axis=[0,0,1])
        parts=[dict(mass_g=75,center_mm=[10,0,14]),dict(mass_g=25,center_mm=[-10,0,14])]
        load_at=load._support_load(j,parts,90)
        weight=.1*9.80665
        self.assertEqual(load_at["status"],"pending")
        self.assertAlmostEqual(load_at["start_center_mm"][1],5)
        self.assertAlmostEqual(load_at["axial_n"],weight)
        self.assertEqual(load_at["transverse_n"],0)
        self.assertEqual(load_at["gravity_torque_n_mm"],0)
        self.assertAlmostEqual(load_at["bending_n_mm"],5*weight)
        # Opposite eccentricities must cancel as vectors.
        parts[1]["mass_g"]=75
        self.assertEqual(load._support_load(j,parts,90)["bending_n_mm"],0)
        self.assertIsNone(load._support_load(j,[],0))
        j["axis"]=[0,1,0]
        parts=[dict(mass_g=100,center_mm=[4,3,8])]
        load_at=load._support_load(j,parts,90)
        self.assertEqual(load_at["axial_n"],0)
        self.assertAlmostEqual(load_at["transverse_n"],weight)
        self.assertAlmostEqual(load_at["gravity_torque_n_mm"],-2*weight)
        self.assertAlmostEqual(load_at["bending_n_mm"],3*weight)
        j["axis"]=[0,.8,.6]
        tilt=load._support_load(j,parts,0)
        self.assertAlmostEqual(tilt["axial_n"],.6*weight)
        self.assertAlmostEqual(tilt["transverse_n"],.8*weight)
        self.assertAlmostEqual(tilt["bending_n_mm"]**2+tilt["gravity_torque_n_mm"]**2,(weight*5)**2)


class LoadScreen(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))/"test"
        self.joint = dict(parts=["lever","hub"], origin=[15,0,0], axis=[0,1,0],
                          range=[-30,30], phase=0, cycles=2, kind="rotate", law="sine")
        motion = dict(period_s=4,joints=[self.joint])
        spec = dict(prints=[dict(part="lever",material="PLA")])
        design = dict(motion=motion, systems=spec, parts=[
            part("lever","result=cq.Workplane('XY').box(4,10,20)",offset=(45,0,0),rotation=(0,0,90)),
            part("hub","result=cq.Workplane('XY').cylinder(4,3)",offset=(15,0,0))])
        measured = fabricate(self.root,design)
        step = file_hash(self.root/"assembly.step")
        folder = self.root/"print"/"lever"
        folder.mkdir(parents=True)
        source = self.root/"lever.stl"
        (folder/"print.stl").write_bytes(source.read_bytes())
        self.slip = folder/"print-preflight.json"
        estimated = dict(filament_g=.8)
        store(self.slip,dict(manifold=True,settings=printability._profile("PLA"),stl_sha256=file_hash(source),
                             slicing=dict(object_layers=100,support_layers=0,estimates=estimated)))
        self.printed = dict(part="lever",slice_status="pass",support_layers=0,material="PLA",
                            source_sha256=file_hash(source),stl_sha256=file_hash(source),
                            report_sha256=file_hash(self.slip),estimates=estimated,step_volume_mm3=800)
        link = dict(timing="pass",motion_period_s=4,
                    **{k:self.joint[k] for k in ("parts","law","kind","phase","cycles")})
        self.output = dict(kind="servo",part="drive",pin=11,joint=0,sine_phase=0,
                           joint_evidence=link,drive=[50,2000,1100,1900])
        self.firmware = dict(outputs=[self.output],motion_assembly_sha256=step,motion_spec_sha256=digest(motion))
        systems = dict(project="fixture",revision=3,spec_sha256=digest(spec),
                       firmware=self.firmware,prints=dict(lever=self.printed))
        self.report = dict(project="fixture",revision=3,design=design,measurements=measured,
                           motion=dict(spec=deepcopy(motion),source_sha256=step),systems=systems)

    def declare(self, *entries):
        spec = self.report["design"]["systems"]
        self.report["requirements"] = [dict(revision=1, text="套环单件重 15 g，柄部按 0.002 kg 预留。")]
        spec["moving_masses"] = list(entries)
        self.report["systems"]["spec_sha256"] = digest(spec)

    def test_user_load_reaches_real_step_and_release_without_becoming_a_weighing(self):
        self.declare(dict(part="hub", basis="user", mass_g=15, revision=1, quote="套环单件重 15 g"))
        load_data = load.assess(self.root,self.report)
        self.report["systems"]["drive_load"] = load_data
        ch = load_data["channels"][0]
        self.assertEqual(ch["missing"], [])
        self.assertEqual([t["part"] for t in ch["included"]], ["lever", "hub"])
        self.assertAlmostEqual(ch["support_load"]["included_mass_g"], 15.8)
        hub = ch["included"][1]
        self.assertEqual((hub["mass_g"],hub["mass_source"],hub["requirement_revision"]), (15,"user",1))
        self.assertGreater(hub["inertia_n_mm"],0)
        self.assertNotIn("measured_revision", hub)
        self.assertIn("用户指定载荷", load.brief(ch))
        self.assertIn("r001 用户指定载荷", "\n".join(load.guide(load_data)))
        self.assertEqual("用户指定载荷",m1_weighing.projection({},self.report)["weighable_parts"][1]["basis"])
        load.verify(self.root,self.report)
        self.report["requirements"][0]["text"] = "套环单件重 25 g"
        with self.assertRaisesRegex(ValueError,"引用"):
            load.verify(self.root,self.report)

    def test_claims_are_not_added_to_measurements_or_print_estimates(self):
        self.declare(dict(part="hub",basis="user",mass_g=15,revision=1,quote="套环单件重 15 g"),
                     dict(part="lever",basis="assumption",mass_g=2,note="按相似截面估算"))
        weighed = {"hub":dict(mass_g=14.25,basis="操作者实测",measured_revision=3,fact_id="weighed")}
        result = load.assess(self.root,self.report,weighed=weighed)
        row = result["channels"][0]
        self.assertEqual(len(row["included"]),2)
        self.assertAlmostEqual(row["support_load"]["included_mass_g"], 14.25+.8)
        self.assertEqual(row["included"][1]["basis"],"操作者实测")
        self.assertNotIn("mass_source",row["included"][0])
        self.assertEqual(result["declared_masses"]["hub"]["mass_g"],15)

    def test_design_mass_is_labeled_and_user_units_are_converted(self):
        self.declare(dict(part="hub",basis="assumption",mass_g=4.3,note="按简化外形和密度估算"),
                     dict(part="lever",basis="user",mass_g=2,revision=1,quote="柄部按 0.002 kg"))
        result = load.assess(self.root,self.report)
        terms = result["channels"][0]["included"]
        self.assertEqual([(r["mass_g"],r["basis"]) for r in terms],[(2,"用户指定载荷"),(4.3,"设计假设")])
        self.assertIn("质量为设计假设", "\n".join(load.guide(result)))
        self.assertNotIn("操作者称量", "\n".join(load.guide(result)))

    def test_no_mismatched_partial_fabricated_or_repeated_source(self):
        one = dict(part="hub",basis="user",mass_g=15,revision=1,quote="套环单件重 15 g")
        for change in (dict(revision=2),dict(mass_g=20),dict(mass_g=5,quote="5 g"),
                       dict(quote="估重 15 g"),dict(quote="15 g，柄部按 0.002 kg"),dict(basis="measured"),
                       dict(part="stationary"),dict(mass_g=float("nan")),dict(mass_g=True)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.declare({**one, **change})
                load.assess(self.root,self.report)
        for other in (one, dict(one,part="lever",quote="重 15 g")):
            self.declare(one,other)
            with self.assertRaisesRegex(ValueError,"重复"):
                load.assess(self.root,self.report)

    def test_rebuild_cannot_claim_an_origin_without_a_matching_verified_input(self):
        from zhizao import m1_rebuild
        self.declare(dict(part="hub",basis="user",mass_g=15,revision=1,quote="套环单件重 15 g"))
        work = dict(manual=deepcopy(self.report["design"]),requests=[],rebuild_origin={"revision":3})
        with self.assertRaisesRegex(ValueError,"原版单件载荷"):
            m1_rebuild._carry_loads(work,self.report)
        proof = load._declared_masses(self.report)
        self.report["systems"]["drive_load"] = {"declared_masses":proof}
        m1_rebuild._carry_loads(work,self.report)
        copy = dict(self.report,design=work["manual"],revision=1,
                    requirements=[dict(revision=1,text=work["requests"][0])])
        with self.assertRaisesRegex(ValueError,"无法核对"):
            load._declared_masses(copy)
        copy["rebuild_origin"] = work["rebuild_origin"]
        self.assertEqual(load._declared_masses(copy)["hub"]["basis"],"原项目指定载荷")
        copy["rebuild_origin"]["moving_masses"]["hub"] = 20
        with self.assertRaisesRegex(ValueError,"无法核对"):
            load._declared_masses(copy)

    def test_real_step_pose_parallel_axis_and_unweighed_mass(self):
        before = deepcopy(self.report)
        summary = load.assess(self.root,self.report)
        self.assertEqual(before,self.report)
        self.assertEqual(summary["status"],"pending")
        self.assertEqual(json.loads(json.dumps(summary,allow_nan=False)),summary)
        self.assertFalse((self.root/"result.json").exists())
        row = summary["channels"][0]
        self.assertEqual(row["status"],"pending")
        self.assertAlmostEqual(row["peak_speed_deg_s"],30*math.pi)
        self.assertAlmostEqual(row["seconds_per_60deg"],2/math.pi)
        accel = math.radians(30)*math.pi**2
        self.assertAlmostEqual(row["peak_accel_rad_s2"],accel)
        self.assertEqual([m["part"] for m in row["missing"]],["hub"])
        entry = row["included"][0]
        self.assertAlmostEqual(entry["radius_mm"],30)
        self.assertAlmostEqual(entry["center_mm"][0],45)
        # World X is local Y after the 90-degree placement.
        inertia = .8e-9*((10**2+20**2)/12+30**2)
        self.assertAlmostEqual(entry["inertia_kg_m2"],inertia,places=13)
        self.assertAlmostEqual(row["partial_torque_n_mm"],.8*.00980665*30+1000*inertia*accel)
        guide = "\n".join(load.guide(summary))
        for text in ("未计 hub","重心距轴 30 mm","堵转扭矩","非直驱","试切"):
            self.assertIn(text,guide)

    def test_new_receipt_binds_time_law_status_and_support_data_but_retains_legacy_bytes(self):
        self.firmware["enable"]=dict(mode="once_low",cycles=2)
        motion=self.report["design"]["motion"]
        link=self.output["joint_evidence"]
        self.joint["phase"]=link["phase"]=self.output["sine_phase"]=-.25
        def refresh():
            self.report["motion"]["spec"]=deepcopy(motion)
            self.firmware["motion_spec_sha256"]=digest(motion)
            return load.assess(self.root,self.report)
        original=refresh()
        self.assertIn("启停冲击","".join(load.guide(original)))
        self.assertIn("不连续",load.brief(original["channels"][0]))
        legacy=deepcopy(original)
        legacy.pop("load_profile")
        prior=legacy["channels"][0]
        prior.pop("boundary")
        prior.pop("support_load")
        self.report["systems"]["drive_load"]=legacy
        old_guide="\n".join(load.guide(legacy))
        self.assertNotIn("起点重力",old_guide)
        load.verify(self.root,self.report)
        self.assertEqual(old_guide,"\n".join(load.guide(legacy)))
        self.joint["time_law"]=link["time_law"]=self.output["time_law"]="rest_ends"
        result=refresh()
        with self.assertRaises(ValueError):
            load.verify(self.root,self.report)
        self.report["systems"]["drive_load"]=result
        load.verify(self.root,self.report)
        item=result["channels"][0]
        self.assertEqual(item["boundary"]["time_law"],"rest_ends")
        self.assertIn("保守上界",load.brief(item))
        self.assertIn("横向承载",load.brief(item))
        self.assertNotIn("不连续",load.brief(item))
        self.assertAlmostEqual(item["support_load"]["included_mass_g"],.8)
        self.assertAlmostEqual(item["support_load"]["gravity_torque_n_mm"],.8*.00980665*30)
        self.assertIn("保守上界","".join(load.guide(result)))
        for target,changes in [(item["support_load"],dict(axial_n=5.)),(item["support_load"],dict(status="pass")),
                               (item["boundary"],dict(from_rest_jump=True)),(item,dict(peak_speed_deg_s=1))]:
            with patch.dict(target,changes),self.assertRaises(ValueError):
                load.verify(self.root,self.report)
        for target in (self.joint,link,self.output):
            with patch.dict(target,time_law="mismatched"):
                self.assertIsNone(refresh()["channels"][0]["boundary"])
        with patch.dict(self.firmware["enable"],cycles=1):
            self.assertIsNone(refresh()["channels"][0]["boundary"])

    def test_supported_component_uses_checked_split_and_rejects_gross_mass_substitution(self):
        slip=json.loads(self.slip.read_bytes())
        lengths={"Perimeter":170.0,"Support material":30.0}
        split=printability._split_mass(lengths,200,.60,slip["settings"])
        slip.update(engine="PrusaSlicer",version=printability.VERSION)
        stats=slip["slicing"]
        stats.update(support_layers=2,estimates=dict(filament_g=.6),extrusion_roles=sorted(lengths),
                     extrusion_mass=split,extrusion_accounting=1)
        store(self.slip,slip)
        self.printed.update(support_layers=2,report_sha256=file_hash(self.slip),estimates=stats["estimates"],
                            extrusion_mass=split)
        result=load.assess(self.root,self.report)
        item=result["channels"][0]
        term,=item["included"]
        self.assertEqual(term["mass_g"],split["object_g"])
        self.assertLess(term["mass_g"],.6)
        self.assertEqual(term["support_g"],split["support_g"])
        self.assertIn("不计入负载","".join(load.guide(result)))
        self.report["systems"]["drive_load"]=result
        load.verify(self.root,self.report)
        for obj,changes in [(term,dict(mass_g=.6)),(term,dict(support_g=0)),
                            (item,dict(partial_torque_n_mm=0)),(item,dict(missing=[])),
                            (self.printed,dict(extrusion_mass=None)),(item,dict(status="pass"))]:
            with self.subTest(changes=changes),patch.dict(obj,changes),self.assertRaises(ValueError):
                load.verify(self.root,self.report)

    def test_no_servo_skips_cad_and_guide(self):
        self.output["kind"]="digital"
        with patch("zhizao.m1_geometry._run_worker") as run:
            self.assertEqual(load.guide(load.assess(self.root,self.report)),[])
            run.assert_not_called()

    def test_replay_rejects_same_sum_forged_components_and_other_revision(self):
        result=load.assess(self.root,self.report)
        self.report["systems"]["drive_load"]=json.loads(json.dumps(result))
        saved=self.report["systems"]["drive_load"]
        item,=saved["channels"]
        term,=item["included"]
        # A zero reading in one column and the same total in the other column
        # must not hide the original gravitational and inertial contributions.
        with patch.dict(term,gravity_n_mm=0.,inertia_n_mm=item["partial_torque_n_mm"]):
            self.assertEqual(load._partial_torque(item["included"]),item["partial_torque_n_mm"])
            with self.assertRaises(ValueError):
                load.verify(self.root,self.report)
        for changes in (dict(revision=4),dict(assembly_sha256="0"*64)):
            with self.subTest(changes=changes),patch.dict(saved,changes),self.assertRaises(ValueError):
                load.verify(self.root,self.report)
        with patch.dict(item,parts=["lever"],missing=[]),self.assertRaises(ValueError):
            load.verify(self.root,self.report)

    def test_missing_or_stale_mass_is_not_zero_and_never_launches_cad(self):
        for changes in (dict(support_layers=2),dict(estimated_mass=2,slice_status="pending"),
                        dict(estimates=dict(filament_g=200)),dict(stl_sha256="unrelated"),
                        dict(material="ABS"),dict(step_volume_mm3=100),dict(source_sha256="x")):
            with self.subTest(changes=changes),patch.dict(self.printed,changes),patch("zhizao.m1_geometry._run_worker") as run:
                row=load.assess(self.root,self.report)["channels"][0]
                run.assert_not_called()
                self.assertIsNone(row["partial_torque_n_mm"])
                self.assertTrue(row["peak_speed_deg_s"])
                self.assertEqual(len(row["missing"]),2)
                if "support_layers" in changes:
                    self.assertIn("支撑",row["missing"][0]["reason"])
        self.slip.write_text("{}",encoding="utf-8")
        self.assertIsNone(load.assess(self.root,self.report)["channels"][0]["partial_torque_n_mm"])

    def test_no_timing_or_foreign_assembly_gives_no_motor_claim(self):
        for target,changes in ((self.report,dict(revision=2)),(self.output,dict(drive=[50,2500,1100,1900])),
                               (self.output["joint_evidence"],dict(range_deg=[0,200])),
                               (self.firmware,dict(outputs=[self.output,deepcopy(self.output)])),
                               (self.output,dict(joint=-1)),(self.output,dict(joint=None)),
                               (self.firmware,dict(motion_spec_sha256="stale"))):
            with self.subTest(changes=changes),patch.dict(target,changes),patch("zhizao.m1_geometry._run_worker") as run:
                row=load.assess(self.root,self.report)["channels"][0]
                self.assertIsNone(row["peak_speed_deg_s"])
                self.assertIsNone(row["partial_torque_n_mm"])
                run.assert_not_called()
        (self.root/"assembly.step").write_bytes(b"other revision")
        self.assertIsNone(load.assess(self.root,self.report)["channels"][0]["peak_speed_deg_s"])

    def test_unsupported_motion_is_not_an_actuator_estimate(self):
        for field,value in (("kind","slide"),("law","linear")):
            with patch.dict(self.joint,{field:value}),patch.dict(self.output["joint_evidence"],{field:value}):
                with self.assertRaises(ValueError):
                    load._joint(self.output,self.report["design"]["motion"])

    def test_worker_failure_keeps_motion_target_but_torque_unknown(self):
        for error in (TimeoutError,MemoryError,ValueError):
            with patch("zhizao.m1_geometry._run_worker",side_effect=error):
                result=load.assess(self.root,self.report)
                row=result["channels"][0]
                self.assertTrue(row["peak_speed_deg_s"])
                self.assertIsNone(row["partial_torque_n_mm"])
                self.assertIn("扭矩待核","\n".join(load.guide(result)))

    def test_gravity_projection_uses_swept_angles_and_gravity_direction(self):
        arm=load._peak_arm
        self.assertAlmostEqual(arm([0,0,1],[8,4,6],[-300,300]),0)
        self.assertAlmostEqual(arm([0,1,0],[10,0,0],[85,95]),10*math.sin(math.radians(5)))
        self.assertAlmostEqual(arm([0,1,0],[0,0,10],[110,80]),10)
        self.assertAlmostEqual(arm([0,.8,.6],[10,0,0],[-45,45]),8)
