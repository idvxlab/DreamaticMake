"""Host comparisons use only versioned CAD evidence and current assembly requirements."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json

from zhizao import m1, m1_choices as choices, m1_integration as layout
from zhizao.m1_rules import digest
from zhizao.m1_store import Store


def sample(area=61,clear=1.0):
    sha=digest([area,clear])
    seat=dict(part="module",mount="shelf",status="measured",assembly_sha256=sha,
              area_mm2=area,reference_area_mm2=90.,gap_mm=1.,normal=[0,0,-1])
    row=dict(part="module",id="port",status="pass",section_mm=[8,5],nearest_other_mm=clear,
             candidate_clearance_mm=1.,assembly_sha256=sha,reference_seat=seat,
             baseline_seat=dict(seat,area_mm2=61,revision=2))
    checks=[dict(id="passage/port",status="pass",value=clear)]
    parts=[dict(id=p,offset=[0,0,0],color="#105170",code="cube") for p in ("module","shelf","gear")]
    tool=dict(part="module",radius=2,length=21,against=["gear","shelf"],at=[1,2,3],axis=[1,0,0])
    design=dict(parts=parts,rules=[],systems={},motion=dict(samples=5,joints=[],tools=[tool],insertions=[]),
                passages=[dict(id="port",part="module")])
    slot=dict(part="module",mount="shelf",size=[10,20,4],role="controller",access="侧插")
    plan=layout.normalize(dict(strategy="hardware_first",reason="为内部件定位",adjustable="板托",slots=[slot]))
    return dict(project="unit",base=2,revision=3,design=design,checks=checks,measurements={},
                appearance=dict(preservation=dict(status="pass",revision=2,release="locked")),
                motion_preservation=dict(status="pass",revision=2,release="locked"),trial=dict(available=True),
                integration=dict(layout=plan,bill_hash=layout._bill_hash([])),passage_checks=[row])


class Comparison(TestCase):
    def test_dominance_both_orders_and_mixed_objectives(self):
        a,b=sample(),sample(60,.99)
        self.assertEqual(choices.compare(a,b),"first")
        self.assertEqual(choices.compare(b,a),"second")
        self.assertEqual(choices.compare(a,sample(61+1e-10,1-1e-9)),"tie")
        self.assertEqual(choices.compare(a,sample(62,.9)),"tradeoff")
        b["passage_checks"][0]["candidate_clearance_mm"]=1.3
        self.assertEqual(choices.compare(a,b),"tradeoff")

    def test_incomparable_or_weaker_checks_cannot_win(self):
        for key,value in (("status","unknown"),("assembly_sha256","stale"),("normal",[0,-1,0]),
                          ("mount","other"),("gap_mm",2),("reference_area_mm2",100),
                          ("area_mm2",None),("area_mm2",float("inf"))):
            with self.subTest(key=key):
                b=sample()
                b["passage_checks"][0]["reference_seat"][key]=value
                self.assertEqual(choices.compare(sample(60,.99),b),"incompatible")
        for change in (lambda r:r["checks"].pop(),
                       lambda r:r["design"]["motion"]["tools"][0]["against"].pop(),
                       lambda r:r["design"]["motion"]["tools"][0].update(radius=1),
                       lambda r:r["design"]["parts"][2].update(offset=[0,2,0]),
                       lambda r:r["integration"]["layout"]["slots"][0].update(size=[10,20,3]),
                       lambda r:r["design"]["systems"].update(fasteners=["x"]),
                       lambda r:r["motion_preservation"].update(release="different")):
            b=sample()
            change(b)
            self.assertEqual(choices.compare(sample(60,.99),b),"incompatible")

    def test_paths_have_to_cover_the_original_volume_and_direction(self):
        a,b=sample(),sample(60,.99)
        for r in (a,b):
            r["design"]["motion"]["insertions"]=[{"part":"module","against":["shelf"],"from":[0,20,0]}]
        for key,delta in [("tools",dict(inner_radius=1.99)),("tools",dict(at=[5,2,3])),
                          ("tools",dict(axis=[0,1,0])),("insertions",{"from":[0,.01,0]}),
                          ("insertions",{"from":[0,-20,0]}),("insertions",{"from":[20,0,0]})]:
            bad=deepcopy(a)
            bad["design"]["motion"][key][0].update(delta)
            with self.subTest(delta=delta):
                self.assertEqual(choices.compare(bad,b),"incompatible")
                self.assertEqual(choices.compare(b,bad),"incompatible")
        a["design"]["motion"]["insertions"][0]["from"]=[0,25,0]
        a["design"]["parts"][0]["offset"]=[0,0,.2]
        # The same assembly-space path or a probe moving with the module.
        self.assertEqual(choices.compare(a,b),"first")
        a["design"]["motion"]["tools"][0]["at"]=[1,2,3.2]
        self.assertEqual(choices.compare(a,b),"first")
        a["design"]["parts"][0]["rotation"]=[90,0,0]
        self.assertEqual(choices.compare(a,b),"incompatible")

    def test_covering_same_part_twice_is_order_independent(self):
        a,b=sample(),sample(60,.99)
        for r in (a,b):
            tools=r["design"]["motion"]["tools"]
            tools.append(dict(tools[0],radius=3))
        a["design"]["motion"]["tools"].reverse()
        self.assertEqual(choices.compare(a,b),"first")
        a["design"]["motion"]["tools"][0]["radius"]=2.9
        self.assertEqual(choices.compare(a,b),"incompatible")

    def test_replay_scope_and_publication_binding(self):
        a,b=sample(),sample(60,.99)
        chosen=dict(ready=dict(id="a"),attempt=1,assembly_sha256=a["passage_checks"][0]["assembly_sha256"],
                    metrics=choices.dimensions(a))
        other=dict(ready=dict(id="b"),attempt=2,assembly_sha256=b["passage_checks"][0]["assembly_sha256"],
                   metrics=choices.dimensions(b))
        work=dict(trace=[],ready=chosen["ready"])
        choices._record(work,chosen,[chosen,other],"preferred","同版支承与净距")
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            (path/"run.json").write_text(json.dumps({"completion":{"layout_comparison":choices.context(work)}}))
            self.assertEqual(choices.published(path,a)["selected_attempt"],1)
            self.assertEqual(choices.published(path,b),{})
            wrong=deepcopy(a)
            wrong["passage_checks"][0]["nearest_other_mm"]=12.
            self.assertEqual(choices.published(path,wrong),{})
            work["ready"]=None
            self.assertEqual(choices.context(work),{})
        original=dict(requests=["同一任务"],revision=2,project="unit",source_items=[])
        state=dict(facts=[],purchase=dict(revision=2,batch="first"))
        for key in ("requests","seat_guard","team_bindings","passages","visual","built_pins"):
            self.assertNotEqual(choices.scope(original,state),choices.scope(dict(original,**{key:["new"]}),state))
        for delta in (dict(purchase=dict(revision=2,batch="next")),dict(facts=["observed"])):
            self.assertNotEqual(choices.scope(original,state),choices.scope(original,dict(state,**delta)))


class Switch(TestCase):
    """Two real staging folders with the full CAD validator covered by separate integration tests."""
    def setUp(self):
        tmp=self.enterContext(TemporaryDirectory())
        self.store=Store(Path(tmp)/"unit")
        self.state=dict(revision=2,work=dict(project="unit",attempt=0,revision=2,max_builds=2,passages=[{"id":"port"}],
                                  observations=[],trace=[],requests=["比较两稿"],metrics={"builds":2},
                                  plan=[dict(id="manual",status="open")],source_items=[]),facts=[])
        self.work=self.state["work"]
        self.enterContext(patch.object(layout,"outstanding",return_value=[]))
        self.enterContext(patch.object(m1,"checked_candidate",side_effect=self.check_candidate))
        self.enterContext(patch.object(choices.m1_head_options,"observe"))

    def check_candidate(self,store,state):
        temp=state["work"]
        stage=store._candidate(store.meta/"staging"/temp["ready"]["id"])
        report=json.loads((stage/"engineering.json").read_bytes())
        self.assertEqual(temp["draft"],report["design"])
        self.assertEqual(temp["layout"],report["integration"]["layout"])
        return stage,report

    def add(self,report):
        work=self.work
        work["attempt"]+=1
        report["design"]["parts"][1]["code"]="support"+str(work["attempt"])
        report["integration"]["layout"]["reason"]="方案"+str(work["attempt"])
        work.update(layout=report["integration"]["layout"],draft=report["design"],review={"state":"review"})
        report["integration"]["input_digest"]=layout.snapshot(work)
        work["observations"].append({k:report[k] for k in ("measurements","checks","passage_checks")})
        stage=self.store.stage()
        (stage/"engineering.json").write_text(json.dumps(report),"utf8")
        work["ready"]=dict(id=stage.name,digest=m1.footprint(stage))
        choices.observe(self.store,self.state,report)
        return stage

    def test_reselect_earlier_stage_and_observation_without_resetting_attempt_or_plan(self):
        first=self.add(sample())
        self.add(sample(60,.96))
        self.assertEqual(self.work["ready"]["id"],first.name)
        self.assertEqual(self.work["attempt"],2)
        self.assertEqual(self.work["metrics"]["builds"],2)
        self.assertEqual(self.work["draft"]["parts"][1]["code"],"support1")
        self.assertEqual(self.work["observations"][-1]["selected_attempt"],1)
        self.assertEqual(self.work["plan"][0]["status"],"open")
        self.assertEqual(choices.context(self.work)["status"],"preferred")
        with self.assertRaises(ValueError):
            choices.choose(self.store,self.state,["draft-2"],"未获许可")

    def test_tampered_stage_and_changed_facts_or_order_never_restore(self):
        first=self.add(sample())
        (first/"extra").write_text("unexpected")
        second=self.add(sample(60,.96))
        self.assertEqual(self.work["ready"]["id"],second.name)
        self.assertEqual(choices.context(self.work)["status"],"reduced")
        self.assertTrue(any(s["action"]=="exclude_layout" for s in self.work["trace"]))

    def test_tie_is_not_tradeoff_and_current_id_required(self):
        first=self.add(sample())
        self.add(sample(62,.96))
        self.assertEqual(choices.context(self.work)["alternative"],"draft-1")
        with self.assertRaises(ValueError):
            choices.choose(self.store,self.state,["draft-2"],"选旧版")
        with self.assertRaises(ValueError):
            choices.choose(self.store,self.state,["draft-1"],"   ")
        choices.choose(self.store,self.state,["draft-1"],"优先保留线缆进出余量")
        self.assertEqual(self.work["ready"]["id"],first.name)
        self.assertEqual(choices.context(self.work)["status"],"selected")
        self.assertNotIn("alternative",choices.context(self.work))

    def test_no_dominated_third_draft_can_replace_a_previous_tradeoff(self):
        first=self.add(sample(62,1))
        second=self.add(sample(64,.90))
        self.add(sample(61,.95))
        self.assertEqual(self.work["ready"]["id"],first.name)
        info=choices.context(self.work)
        self.assertEqual(info["alternative"],"draft-2")
        self.assertEqual([c["attempt"] for c in info["candidates"]],[1,2])
        choices.choose(self.store,self.state,["draft-2"],"优先支承投影")
        self.assertEqual(self.work["ready"]["id"],second.name)
        self.assertEqual(self.work["attempt"],3)

    def test_entire_tradeoff_set_remains_selectable_and_is_pruned(self):
        self.add(sample(61,1))
        second=self.add(sample(62,.95))
        self.add(sample(63,.90))
        self.assertEqual(choices.context(self.work)["alternatives"],["draft-1","draft-2"])
        self.add(sample(65,.94))
        self.assertEqual(choices.context(self.work)["alternatives"],["draft-1","draft-2"])
        with self.assertRaises(ValueError):
            choices.choose(self.store,self.state,["draft-3"],"该稿已全面落后")
        choices.choose(self.store,self.state,["draft-2"],"折中")
        self.assertEqual(self.work["ready"]["id"],second.name)
        self.assertEqual(len(choices.context(self.work)["candidates"]),3)
        self.assertNotIn("alternatives",choices.context(self.work))

    def test_evidence_changed_during_tradeoff(self):
        self.add(sample())
        current=self.add(sample(62,.96))
        self.state["facts"]=["新的现场观察"]
        with self.assertRaises(ValueError):
            choices.choose(self.store,self.state,["draft-1"],"沿用")
        self.assertEqual(self.work["ready"]["id"],current.name)
