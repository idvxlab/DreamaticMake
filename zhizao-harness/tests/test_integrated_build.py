"""A host-side control simulation, packaging checks and real M1 design loop."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import sys
import unittest
from unittest.mock import patch
from zhizao import m1, m1_integration as sync, m2_fit, m6_control
from zhizao.m1_store import Store

ASK="离线做一只按一下按钮就上下摆三次的电动玩具"
LAYOUT={"strategy":"hardware_first","reason":"先确定传动轴和插头方向","adjustable":"外壳和支座",
        "slots":[dict(part=p,mount="base",role=r,size=[6,6,7],access="沿上方落入，顶部留线")
                for p,r in [("cpu","controller"),("drive","actuator"),("push","input")]]}


def plan(n=3):
    return {"controller":"cpu","available_pins":[8,10],
            "enable":{"pin":10,"part":"push","port":"NO","dry_contact":True,"mode":"once_low","cycles":n},
            "outputs":[dict(joint=0,kind="servo",pin=8,part="drive",port="SIG",period_ms=400,low_us=1100,high_us=1800)]}


def movement():
    return {"period_s":1.2,"samples":13,
            "joints":[dict(kind="rotate",origin=[20,0,6],axis=[0,0,1],parts=["arm"],range=[0,20],law="sine",cycles=3,phase=0)],
            "insertions":[dict(part="drive",against=["base","cpu"],**{"from":[0,0,20]})]}


def proposal():
    parts=[]
    for pid,x,z,dims in [("base",0,0,"60,14,2"),("drive",20,3,"4,4,4"),("cpu",-20,3,"5,5,4"),
                         ("push",0,3,"5,5,4"),("arm",20,6,"10,3,2")]:
        parts.append(dict(id=pid,name=pid,offset=[x,0,z],code="result=cq.Workplane('XY').box("+dims+")",color="#007777"))
    system={"control":plan(),"solder":False,
            "isolation":[dict(part="cpu",method="plug",pins=dict(pos="待核",neg="待核"),location="底座左端的电源接头"),
                         dict(part="drive",method="plug",pins=dict(pos="待核",neg="待核",SIG="待核"),location="底座右端的舵机接头")],
            "components":[dict(part="power",name="电源",role="supply",v=5,a=2,peak_a=3),
                dict(part="cpu",role="controller",v=5,a=.1,peak_a=.2,logic_v=3.3),
                dict(part="drive",role="actuator",v=5,a=.5,peak_a=1,logic_v=3.3)],
            "wires":[["power."+p,id+"."+p] for id in ("cpu","drive") for p in ("neg","pos")]}
    return dict(action="build",parts=parts,layout=json.dumps(LAYOUT),message="试排",
                title="桌面机构",motion=movement(),systems=system,assumptions=["待核对尺寸"],rules=[])


class Integration(unittest.TestCase):
    def test_unbuilt_accessory_can_move_to_current_bill_but_cannot_vanish(self):
        accessory=dict(part="lead",role="other",mount="base",size=[8,8,10],access="断电插拔")
        first=dict(LAYOUT,slots=[*LAYOUT["slots"],accessory])
        dest=dict(part="lead",line=1,name="带线接头",access="上方留出拔插距离")
        revised=dict(LAYOUT,supplies=[dest])
        work=dict(revision=1)
        sync.update(work,first)
        with self.assertRaisesRegex(ValueError,"保留器件"):
            sync.update(work,LAYOUT)
        for protected in (dict(checked_shapes={"lead":"s"}),dict(decision_pins={"lead":{}}),
                          dict(draft=dict(parts=[dict(id="lead")])),dict(integration=dict(slots=[dict(part="lead",reference={"id":"x"})]))):
            with self.assertRaisesRegex(ValueError,"保留器件"):
                sync.update({**work,**protected},revised)
        sync.update(work,revised)
        with self.assertRaisesRegex(ValueError,"保留器件"):
            sync.update(work,LAYOUT)
        with self.assertRaisesRegex(ValueError,"保留器件"):
            sync.update(work,dict(revised,slots=LAYOUT["slots"][:-1],
                                   supplies=[dest,{**dest,"part":"push"}]))
        for name,n,ok in [("其他接头","1 套",False),("带线接头","0套",False),("带线接头","1 套",True)]:
            gaps,risks=[],[]
            sync._check_supplies(work["layout"],[dict(name=name,quantity=n)],set(),gaps,risks)
            self.assertEqual(bool(gaps),not ok)
            if ok:
                self.assertIn("上方留出拔插距离",risks[0])
        sync.update(work,first)
        self.assertNotIn("supplies",work["layout"])

    def test_complete_candidate_and_shortcut_attempt(self):
        with TemporaryDirectory() as name:
            root=Path(name)/"rig"
            first=proposal()
            first.pop("systems")
            first["parts"]=[p for p in first["parts"] if p["id"]!="cpu"]
            first["motion"]={}
            finish=dict(action="publish",message="装配")
            decisions=iter([first,finish,proposal(),finish])
            contexts=[]
            def planner(ctx):
                contexts.append(ctx)
                return next(decisions),{}
            result=m1.execute(root,"ask",ASK,planner=planner)
            self.assertEqual(result["status"],"published",result["message"])
            self.assertTrue(contexts[1]["coordination"]["gaps"])
            self.assertFalse(contexts[3]["coordination"]["gaps"])
            self.assertEqual(result["metrics"]["builds"],2)
            folder=root/result["active"]
            for path in ("assembly.step","integration.json","workshop.md","main.py","wiring.json","motion.json"):
                self.assertTrue((folder/path).is_file(),path)
            saved=json.loads((folder/"integration.json").read_bytes())
            self.assertEqual(saved["expected_cycles"],3)
            self.assertEqual(saved["slots"][0]["step_mm"],[5,5,4])
            self.assertTrue(Store(root).verify(Store(root).read())["ok"])

    def test_promised_empty_box_reaches_repair_and_needs_second_step_receipt(self):
        # Script only the proposals. Real builds, the CAD worker, feedback,
        # repair gate and publication must all handle the box independently.
        with TemporaryDirectory() as name:
            root=Path(name)/"allocation"
            layout=deepcopy(LAYOUT)
            layout["slots"][0]["require_box"]=True
            initial=proposal()
            initial["layout"]=json.dumps(layout)
            push=next(p for p in initial["parts"] if p["id"]=="push")
            push["offset"]=[-20,0,7.5]
            corrected=proposal()
            corrected["layout"]=""
            contexts=[]
            actions=iter([initial,corrected,dict(action="publish",message="已重排并复查")])
            def planner(ctx):
                contexts.append(ctx)
                return next(actions),{}
            result=m1.execute(root,"ask",ASK+"，主控板须保留完整的 6×6×7 mm 空间。",planner=planner)
            self.assertEqual(result["status"],"published",result["message"])
            self.assertEqual(result["metrics"]["builds"],2)
            self.assertNotIn("publish",contexts[1]["operations"])
            first=contexts[1]["coordination"]
            self.assertEqual(first["design_tasks"][0]["id"],"reserve_box/cpu")
            self.assertEqual(first["reserve_checks"][0]["status"],"obstructed")
            self.assertEqual(first["reserve_checks"][0]["blockers"],["base","push"])
            second=contexts[2]["coordination"]
            self.assertTrue(second["current"])
            self.assertFalse(second["design_tasks"])
            self.assertEqual(second["reserve_checks"][0]["extra_max_mm"],[.5,.5,3])
            self.assertTrue(second["layout"]["slots"][0]["require_box"])
            self.assertIn("publish",contexts[2]["operations"])
            self.assertEqual(len(Store(root).read()["history"]),1)

    def test_unbound_layout_never_becomes_a_public_hard_constraint(self):
        work={"requests":[ASK],"revision":1}
        sync.update(work,LAYOUT)
        self.assertTrue(sync.needed(work))
        self.assertFalse(sync.needed({**work,"readonly":True}))
        item=dict(name="驱动器",part="drive",query="驱动器",specs=[])
        ctx=m2_fit.context(item,dict(items=[item],design={"layout":LAYOUT},interfaces={},checks=[],requests=[]))
        self.assertIn("6 × 6 × 7",str(ctx["requirements"]))
        self.assertFalse(any(r["hard"] for r in ctx["requirements"]))
        self.assertEqual(m2_fit.query(item,ctx),"驱动器")
        work["integration"]=dict(input_digest=sync.snapshot(work),gaps=[])
        self.assertFalse(sync.outstanding(work))
        work["source_items"]=[item]
        self.assertTrue(sync.outstanding(work))
        with self.assertRaises(ValueError):
            sync.update(work,dict(LAYOUT,slots=LAYOUT["slots"][:-1]))

    def test_early_search_gets_layout_feedback_without_browsing(self):
        with TemporaryDirectory() as name:
            ctxs=[]
            def planner(ctx):
                ctxs.append(ctx)
                return {"action":"source","message":"找材料","purchases":[{"name":"控制器"}]},{}
            result=m1.execute(Path(name)/"scope","ask",ASK,planner=planner)
            self.assertEqual(result["status"],"blocked")
            self.assertIn("layout",ctxs[1]["observations"][-1]["notice"])
            self.assertFalse(result["purchase"])

    def test_control_rejects_count_drift(self):
        with TemporaryDirectory() as name:
            checks=[]
            result=m6_control.build(Path(name),plan(2),dict(cpu=dict(role="controller"),
                drive=dict(role="actuator",terminals={})),checks,motion=movement())
            self.assertFalse(result["generated"])
            self.assertEqual(next(c["status"] for c in checks if "burst" in c["id"]),"fail")

    def test_microcontroller_three_cycles_release_bounce_hold_and_rearm(self):
        # Only a local template with numeric constants is run, under simulated machine/time.
        channels=[dict(pin=8,drive=[50,400,1100,1800],sine_phase=0)]
        src=m6_control._source(channels,plan()["enable"])
        now=0
        samples={}
        class Pin:
            IN=1
            OUT=2
            PULL_UP=3
            def __init__(self,*args,**kw): pass
            def value(self):
                return not (now<70 or 120<=now<130 or 200<=now<260 or 400<=now<2000 or 2100<=now<3900)
        class PWM:
            def __init__(self,*args,**kw): pass
            def duty_u16(self,value): samples[now]=value
            def deinit(self): pass
        def step(ms):
            nonlocal now
            now+=ms
            if now>=4000:
                raise StopIteration
        fake_time=SimpleNamespace(ticks_diff=lambda a,b:a-b,ticks_ms=lambda:now,sleep_ms=step)
        scope={"__name__":"test"}
        with patch.dict(sys.modules,{"time":fake_time,"machine":SimpleNamespace(Pin=Pin,PWM=PWM)}):
            exec(compile(src,"<host control template>","exec"),scope)
            with self.assertRaises(StopIteration):
                scope["run"]()
        self.assertTrue(all(not value for t,value in samples.items() if t<230))
        for start in (230,2130):
            for t in range(0,1200,10):
                self.assertEqual(samples[start+t],scope["command"](scope["CHANNELS"][0],t%400))
            self.assertTrue(all(samples[start+t]==samples[start] for t in range(1200,1500,10)))
            self.assertEqual(samples[start+1500],0)
        self.assertFalse(any(value for t,value in samples.items() if 1730<=t<2130))
