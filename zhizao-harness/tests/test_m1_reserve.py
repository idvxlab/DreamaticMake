"""World-space rectangular reserve, joint allocation and version boundaries."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cadquery as cq

from zhizao import m1_agent, m1_completion, m1_geometry, m1_integration as sync, m1_reserve as reserve
from zhizao import m1_reserve_solids


def slot(pid, required=False):
    return dict(part=pid, mount="frame", role="controller", size=[4,2,2], access="侧面插入",
                require_box=required)


def layout(*slots):
    return dict(strategy="parallel", reason="以安装面和外形共同试排", adjustable="支撑", slots=list(slots))


def trial_worker(root, task):
    with patch.object(Path, "cwd", return_value=root):
        return m1_reserve_solids.worker(task)


class Allocation(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage=Path(tmp.name)
        worker=patch.object(m1_geometry, "_run_worker", side_effect=trial_worker)
        self.run_worker=worker.start()
        self.addCleanup(worker.stop)

    def fixture(self, **positions):
        assembly=cq.Assembly(name="m1_assembly")
        parts={}
        for p,x in positions.items():
            shape=cq.Workplane("XY").box(2,2,2).val()
            pose=cq.Location((x,0,0))
            cq.exporters.export(shape,str(self.stage/(p+".step")))
            assembly.add(shape,name=p,loc=pose)
            parts[p]=m1_geometry._measure(shape.moved(pose))
        assembly.export(str(self.stage/"assembly.step"))
        design=dict(parts=[dict(id=p,name=p,offset=[x,0,0]) for p,x in positions.items()])
        return dict(project="test",revision=4,design=design,measurements=dict(parts=parts,pairs=[]),
                    checks=[dict(id="fixture",status="pass",parts=["a"],name="读回")])

    def test_chain_of_three_requires_moving_a_previously_uncontested_reserve(self):
        report=self.fixture(frame=-3.5,a=0,b=3.5,c=7.5,far=40)
        before=deepcopy(report)
        rows=reserve.inspect(self.stage,report,[slot(p,True) for p in ("c","a","b","far")])
        self.assertEqual(before,report)
        self.assertEqual(self.run_worker.call_count,2)
        self.assertEqual(set(self.run_worker.call_args.args[1]["reservations"]),{"a","b","c"})
        self.assertEqual(reserve.tasks(rows),[])
        by_id={r["part"]:r for r in rows}
        self.assertEqual(by_id["a"]["rebalanced_with"],["b"])
        self.assertEqual(by_id["b"]["rebalanced_with"],["a"])
        self.assertTrue(by_id["c"]["redistributed"])
        self.assertEqual(by_id["c"]["best"]["min_mm"],[6.5,-1,-1])
        self.assertFalse(any("shared_with" in r for r in rows))
        self.assertNotIn("joint_trials",by_id["far"])

    def test_centered_boxes_contact_does_not_run_another_cad_process(self):
        report=self.fixture(frame=-6,a=0,b=4)
        rows=reserve.inspect(self.stage,report,[slot("a"),slot("b")])
        self.assertEqual([r["status"] for r in rows],["clear","clear"])
        self.assertEqual(self.run_worker.call_count,1)
        self.assertFalse(any("shared_with" in r for r in rows))

    def test_unavoidable_shared_allowance_must_not_be_promised_twice(self):
        report=self.fixture(frame=-3.5,a=0,b=3.5,stop=7)
        rows=reserve.inspect(self.stage,report,[slot("a",True),slot("b",True)])
        self.assertEqual(rows[0]["shared_with"],["b"])
        self.assertEqual(rows[1]["shared_with"],["a"])
        self.assertEqual({t["id"] for t in reserve.tasks(rows)},{"reserve_box/a","reserve_box/b"})
        rows[0]["required"]=False
        self.assertFalse(reserve.tasks(rows))
        self.assertEqual(reserve.compact(rows)[0]["shared_with"],["b"])

    def test_search_bound_keeps_the_auditable_baseline(self):
        boxes={k:[dict(min_mm=[0,0,0],max_mm=[1,1,1])] for k in "ab"}
        best,trials,done=reserve._choose(boxes,set(),limit=1)
        self.assertEqual(trials,1)
        self.assertFalse(done)
        self.assertEqual(reserve._pairs(best),[("a","b")])

    def test_design_feedback_cannot_outlive_geometry_appearance_or_build_failure(self):
        r=self.fixture(frame=-2,a=0)
        w=dict(project="test",revision=3,attempt=1,requests=["固定外观"],draft=r["design"])
        sync.update(w,layout(slot("a")))
        data=sync.review(w,r,stage=self.stage)
        obs=dict(checks=r["checks"],integration=data)
        sync.observe(w,obs)
        ctx=sync.context(w)
        self.assertTrue(ctx["current"])
        self.assertEqual(ctx["reserve_checks"][0]["extra_max_mm"],[2,0,0])
        self.assertEqual(ctx["decisions"][-1]["reserve_revision"],4)
        for change in ("offset","rotation","locks","policy","project","revision","pin","size","error"):
            with self.subTest(change=change):
                changed=deepcopy(w)
                if change in ("offset","rotation"):
                    changed["draft"]["parts"][0][change]=[0,0,1]
                elif change=="locks":
                    changed["visual"]={"locks":[{"revision":1}]}
                elif change=="policy":
                    changed["appearance_preservation"]={"revision":1}
                elif change=="project":
                    changed["project"]="different"
                elif change=="revision":
                    changed["revision"]+=1
                elif change=="pin":
                    changed["decision_pins"]={"frame":{"version":"new"}}
                elif change=="size":
                    changed["layout"]["slots"][0]["size"][0]=5
                else:
                    sync.observe(changed,{"error":"timeout"})
                cx=sync.context(changed)
                self.assertFalse(cx["current"])
                self.assertEqual(cx["reserve_checks"],[])
        trace=m1_agent._observations(dict(observations=[obs,dict(error="timeout")]))
        self.assertNotIn("integration",trace[0])
        self.assertIn("reserve_checks",obs["integration"])

    def test_ordinary_shape_is_advisory_but_box_promise_requires_repair(self):
        r=self.fixture(frame=-2,a=0,stop=2)
        for required in (False,True):
            w=dict(project="test",revision=3,attempt=1,requests=["做一套装配"],draft=r["design"])
            sync.update(w,layout(slot("a",required)))
            data=sync.review(w,r,stage=self.stage)
            obs=dict(checks=r["checks"],integration=data)
            self.assertEqual(data["reserve_checks"][0]["status"],"obstructed")
            self.assertEqual(bool(data["design_tasks"]),required)
            result=m1_completion.assess(w,obs)
            self.assertEqual(result["state"],"repair" if required else "review")
            if required:
                self.assertEqual(result["issues"][0]["id"],"reserve_box/a")
                improved=self.fixture(frame=-2,a=0,stop=5)
                w["draft"]=improved["design"]
                followup=sync.review(w,improved,stage=self.stage)
                self.assertFalse(followup["design_tasks"])
                self.assertEqual(m1_completion.assess(w,dict(checks=r["checks"],integration=followup))["state"],"review")

    def test_unreadable_missing_or_inconsistent_evidence_stays_unknown(self):
        r=self.fixture(frame=-2,a=0)
        raw=reserve.inspect(self.stage,r,[slot("a",True)])[0]
        raw["best"]["min_mm"][0]-=1
        for bad in ({}, {"a":raw}, {"a":dict(raw,part="other")}, {"a":dict(raw,tested=0)}):
            with patch.object(reserve,"_screen",return_value=bad):
                row=reserve.inspect(self.stage,r,[slot("a",True)])[0]
                self.assertEqual(row["status"],"unknown")
                self.assertIsNone(row["best"])
                self.assertTrue(reserve.tasks([row]))
        with patch.object(m1_reserve_solids,"screen_many",side_effect=TimeoutError):
            self.assertEqual(reserve.inspect(self.stage,r,[slot("a")])[0]["status"],"unknown")
        self.assertEqual(reserve.inspect(self.stage,r,[slot("missing")])[0]["status"],"unknown")

    def test_repair_cannot_remove_or_shrink_a_promise_or_coerce_a_string(self):
        w=dict(revision=0,requests=["为板子留整块空间"])
        first=layout(slot("a",True))
        sync.update(w,first)
        for value in (False, "true", 1, None):
            with self.assertRaises(ValueError):
                sync.update(w,layout(dict(slot("a"),require_box=value)))
        with self.assertRaises(ValueError):
            sync.update(w,layout(dict(slot("a",True),size=[3,2,2])))
        self.assertEqual(w["layout"]["slots"][0]["size"],[4,2,2])
        w["requests"].append("取消整块长方体要求，保留可调的器件预留")
        sync.update(w,layout(slot("a")))
        self.assertNotIn("require_box",w["layout"]["slots"][0])
