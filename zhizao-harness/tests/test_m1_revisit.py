"""Recheck only the saved proposal. No user project, browser or model backend."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from zhizao import m1, m1_integration, m1_revisit, visual_input
from zhizao.m1_store import Store
from test_m5_geometry import part


FOLLOWUP=("允许透过背盖原有开孔看到的内部零件变化。外壳、背盖、开孔和配色保持不变。"
          "沿用刚才的方案重新检查，离线生成试制包。")


def build(y):
    cover=part("lid","result=cq.Workplane('XY').box(40,2,40).faces('>Y').workplane().hole(10)",[0,15,0])
    cover["name"]="可拆检修背盖"
    shell=part("body","result=cq.Workplane('XY').box(40,16,40).cut(cq.Workplane('XY').box(34,16,34).translate((0,2,0)))",[0,6,0])
    inside=part("module","result=cq.Workplane('XY').box(28,2,28)",[0,y,0])
    return dict(action="build",message="核对检修仓",title="检修仓",parts=[cover,shell,inside],
                rules=[],assumptions=[],pending=[],appearance=dict(intent="背盖开孔"))


def scripted(*steps):
    calls=iter(steps)
    return lambda context:(next(calls),{})


class Revisit(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root=Path(tmp.name)/"unit"
        first=m1.execute(cls.root,"ask","离线制作检修仓。",
                         planner=scripted(build(5),dict(action="publish",message="提交初版")))
        assert first["status"]=="published",first["message"]
        plan=[dict(id="visible",task="核对开孔外观",status="user",after=[],detail="需要确认背盖开孔可见范围。"),
              dict(id="release",task="复查试制包",status="open",after=["visible"],detail="")]
        change=m1.execute(cls.root,"ask","离线调整内部零件，保留原有外观。",
                          planner=scripted(build(8),dict(action="clarify",plan=plan,message="背盖开孔内可见差异，是否接受？")))
        assert change["status"]=="waiting",change["message"]
        cls.store=Store(cls.root)
        cls.state=cls.store.read()
        cls.active=m1.current(cls.store,cls.state)

    def new(self,text=FOLLOWUP):
        state=deepcopy(self.state)
        prior=state["work"]
        work=dict(revision=state["revision"],requests=[*prior["requests"],text],observations=[],
                  attempt=0,offline=True,readonly=False,manual=None,visual={})
        visual_input.inherit_preservation(work,self.active)
        return state,work

    def apply(self,state,work):
        m1_revisit.inherit(self.store,state,self.active,work,bill_version=m1._bill_version(state),
                           offline_order=m1._same_offline_draft(state["work"],state.get("purchase")))
        return work.get("recheck_saved_draft",False)

    def test_skip_extra_instructions_ambiguous_consent_and_negation(self):
        for text in ("允许透过背盖原有开孔看到的内部零件变化。","沿用刚才的方案重新检查。",
                     FOLLOWUP+"顺便修改安装位置。",FOLLOWUP+"再加一个灯。",FOLLOWUP+"去京东查价。",
                     FOLLOWUP.replace("沿用","不要沿用"),FOLLOWUP.replace("允许","是否允许"),
                     FOLLOWUP.replace("原有","新开"),FOLLOWUP.replace("刚才的方案","上一版的包装")):
            with self.subTest(text=text):
                state,work=self.new(text)
                self.assertFalse(self.apply(state,work))
                self.assertNotIn("draft",work)

    def test_no_receipts_or_archive_are_reused(self):
        state,work=self.new()
        prior=state["work"]
        prior_copy=deepcopy(prior)
        self.assertTrue(self.apply(state,work))
        self.assertEqual(prior,prior_copy)
        self.assertIsNot(prior["draft"],work["draft"])
        self.assertEqual(prior["draft"],work["draft"])
        self.assertFalse(set(work)&{"ready","reference","integration","built_order","built_pins","checker_revision","checked_shapes"})
        self.assertEqual(work["attempt"],0)

    def test_skip_other_failures_changed_input_and_wrong_identity(self):
        for target,field,value in [
            ("work","offline",False),("prior","status","blocked"),("prior","revision",2),("prior","project","other"),
            ("prior","built_pins",{"module":"pin"}),("state","facts",[{"text":"新记录"}]),
            ("state","active","other"),("work","visual",{"locks":[{}]}),("prior","ready",{"id":"some"}),
            ("observation","error","another failure"),("observation","assembly_tasks",[{"id":"other"}]),
            ("check","name","保留可见外观以外的检查"),("check","id","motion/1"),("criterion","release","older"),
            ("trace","design","stale"),("draft","title","changed"),("prior","layout",{"slots":[]}),
            ("grant","part","other"),("grant","request_sha256","tampered")]:
            state,work=self.new()
            prior=state["work"]
            last=prior["observations"][-1]
            check=next(c for c in last["checks"] if c["status"]=="fail")
            subject=dict(work=work,prior=prior,state=state,observation=last,check=check,criterion=check["criterion"],
                         draft=prior["draft"],grant=work["appearance_preservation"]["aperture"],
                         trace=next(t for t in reversed(prior["trace"]) if t["action"]=="inspect_step"))[target]
            subject[field]=value
            with self.subTest(target=target,field=field):
                self.assertFalse(self.apply(state,work))

    def test_integrated_bill_and_readback_must_still_match(self):
        state,work=self.new()
        prior=state["work"]
        row=dict(name="模组",quantity="1",part="module",query="模组",specs=[],specified="")
        layout=dict(slots=[dict(part="module",role="other",size=[28,2,28],mount="body")])
        for target in (prior,work):
            target.update(order_id="local",source_items=[deepcopy(row)],layout=deepcopy(layout))
        state["purchase"]=dict(revision=1,batch="local",items=[deepcopy(row)],offline=True,
                               platforms=m1.m2_sourcing.channels(prior))
        prior["built_order"]=m1._bill_version(state)
        prior["integration"]=dict(project="unit",revision=2,layout=deepcopy(layout),offline=True,gaps=[],
            design_tasks=[],input_digest=m1_integration.snapshot(prior),bill_hash=m1_integration._bill_hash([row]))
        prior["observations"][-1]["integration"]=deepcopy(prior["integration"])
        work["integration"]=deepcopy(prior["integration"])
        self.assertTrue(self.apply(state,deepcopy(work)))
        for target in ("order","new_layout","prior_layout","bill","check","snapshot"):
            st,w=deepcopy(state),deepcopy(work)
            old=st["work"]
            if target=="order":
                st["purchase"]["items"][0]["quantity"]="2"
            elif target=="bill":
                w["source_items"][0]["name"]="别的模组"
            elif target=="new_layout":
                w["layout"]["slots"][0]["size"][0]=80
            elif target=="prior_layout":
                old["layout"]["slots"][0]["size"][0]=80
            elif target=="check":
                old["integration"]["gaps"].append("尚未核对")
            else:
                old["integration"]["input_digest"]="old"
            with self.subTest(target=target):
                self.assertFalse(self.apply(st,w))

    def test_followup_rebuilds_before_planner_and_requires_explicit_review(self):
        archive=self.root/self.state["work"]["observations"][-1]["archive"]
        # The only design input is in saved work, even without a rejected folder.
        hidden=archive.with_name("unavailable")
        self.assertEqual(archive.resolve().parent,(self.root/".m1"/"rejected").resolve())
        archive.rename(hidden)
        self.addCleanup(hidden.rename,archive)
        events=[]
        sim=m1.simulate
        def simulate(store,state,active,candidate,stage,**kw):
            events.append("simulate")
            self.assertEqual(state["revision"],1)
            self.assertEqual(candidate,self.state["work"]["draft"])
            self.assertIsNone(state["work"].get("ready"))
            self.assertFalse(state["work"].get("reference"))
            self.assertEqual(state["work"]["appearance_preservation"]["aperture"]["part"],"lid")
            return sim(store,state,active,candidate,stage,**kw)
        def review(context):
            events.append("review")
            self.assertEqual(events,["simulate","review"])
            self.assertEqual(self.store.read()["revision"],1)
            self.assertEqual(context["engineering_review"]["state"],"review")
            self.assertTrue(self.store.read()["work"].get("ready"))
            plan=self.store.read()["work"]["plan"]
            self.assertEqual([p["id"] for p in plan],["visible","release"])
            return dict(action="publish",plan=[dict(p,status="done",detail="本次复核通过") for p in plan],
                        message="本次复核通过，保存新版。"),{}
        with patch.object(m1,"simulate",side_effect=simulate):
            result=m1.execute(self.root,"ask",FOLLOWUP,planner=review,max_builds=1)
        self.assertEqual(events,["simulate","review"])
        self.assertEqual(result["status"],"published",result["message"])
        self.assertEqual(result["revision"],2)
        final=m1.current(self.store,self.store.read())
        self.assertEqual([r["text"] for r in final["requirements"] if r["revision"]==2],
                         [*self.state["work"]["requests"],FOLLOWUP])
        self.assertEqual(final["appearance"]["preservation"]["status"],"pass")
