"""Changed evidence is compared with the last release, not the last draft."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import m1, m1_integration as sync, m1_rules, m6_workshop
from zhizao.m1_store import Store
from test_integrated_build import ASK, LAYOUT, proposal


def fixture():
    d=proposal()
    slots=[dict(part="drive",reference=dict(version="same",selected="A",dimensions={},
                                            features={"pitch_mm":20}))]
    prior=dict(project="rig",revision=4,design=d,interfaces={},
               integration=dict(project="rig",revision=4,slots=slots,layout=LAYOUT))
    now=deepcopy(prior)
    now.update(base=4,revision=5)
    now["integration"]["revision"]=5
    return prior,now


class ReleaseImpact(unittest.TestCase):
    def test_motion_only_change_reopens_drive_checks_without_marking_geometry_changed(self):
        prior,now=fixture()
        for source,seconds in ((prior,.38),(now,.25)):
            source["systems"]=dict(firmware=deepcopy(source["design"]["systems"]["control"]),
                drive_load=dict(channels=[dict(part="drive",pin=8,joint=0,seconds_per_60deg=seconds)]))
        now["design"]["motion"]["joints"][0]["time_law"]="rest_ends"
        changes=sync.release_recheck({},prior,now,set())
        self.assertEqual(set(changes),{"drive"})
        change=changes["drive"]
        self.assertEqual(change["parts"],["arm","base","drive"])
        self.assertEqual(change["before"],change["after"])
        self.assertEqual(change["drive_before"]["time_law"],"uniform")
        self.assertEqual(change["drive_after"]["time_law"],"rest_ends")
        self.assertIn("0.25 秒",change["reasons"][0])
        checks=[dict(id="system/"+key,status="pass",parts=["cpu"]) for key in
                ("compile","virtual_io","bench","timing/8","burst/8","travel/8","drive_load/8","heat/cpu")]
        ids=[p["id"] for p in now["design"]["parts"]]
        measured=dict(parts={pid:dict(reused=True) for pid in ids})
        facts=[dict(revision=4,parts=["drive"],outcome="pass",text="此前空载动作正常")]
        impact=m1_rules.graph(now["design"],measured,checks,prior["design"],facts,procurement_recheck=changes)
        self.assertEqual(impact["physical_review"][0]["review_sources"],["drive"])
        self.assertEqual(impact["rebuilt"],[])
        self.assertEqual(impact["invalidated"],[r["id"] for r in checks[:-1]])
        self.assertEqual(impact["changes"]["specifications"],["motion"])
        # A new sampling resolution alone does not change the servo requirement.
        now["design"]["motion"]=dict(deepcopy(prior["design"]["motion"]),samples=31)
        now["systems"]=deepcopy(prior["systems"])
        self.assertEqual(sync.release_recheck({},prior,now,set()),{})

    def test_feature_change_and_reversion_not_confused_with_last_draft(self):
        prior,now=fixture()
        work=dict(project="rig",revision=4,draft=now["design"],layout=LAYOUT)
        old=deepcopy(prior)
        slot=now["integration"]["slots"][0]
        slot["reference"]["features"]["pitch_mm"]=24
        expected=sync.release_recheck(work,prior,now,set())
        self.assertEqual(expected["drive"]["parts"],["arm","base","drive"])
        self.assertEqual(expected["drive"]["before"]["features"],{"pitch_mm":20})
        self.assertEqual(expected["drive"]["after"]["features"],{"pitch_mm":24})
        with patch.object(sync,"sizing",return_value={"drive":slot["reference"]}):
            for _ in range(3):
                sync.observe(work,dict(checks=[dict(id="solid",status="pass")],integration=now["integration"]))
                self.assertEqual(sync.recheck(work),{})
                self.assertEqual(sync.release_recheck(work,prior,now,set()),expected)
        self.assertEqual(prior,old)
        slot["reference"]["features"]["pitch_mm"]=20
        self.assertEqual(sync.release_recheck(work,prior,now,set()),{})
        self.assertEqual(sync.release_recheck(work,{},now,set()),{})
        with self.assertRaises(ValueError):
            sync.release_recheck(work,dict(prior,project="other"),now,set())
        with self.assertRaises(ValueError):
            sync.release_recheck(work,dict(prior,revision=3),now,set())

    def test_interface_change_is_not_a_reason_to_retest_the_whole_assembly(self):
        prior,now=fixture()
        prior["interfaces"]={"drive":{"version":"before"}}
        now["interfaces"]={"drive":{"version":"after"}}
        changes=sync.release_recheck({},prior,now,{"drive"})
        self.assertEqual(changes["drive"]["interface_after"],"after")
        d=now["design"]
        ids=[p["id"] for p in d["parts"]]
        measured=dict(parts={pid:{} for pid in ids})
        checks=[dict(id="solids",parts=ids,status="pass"),dict(id="pending-0",parts=ids,status="pending")]
        checks.extend(dict(id="overlap|drive|"+pid,parts=["drive",pid],status="pass") for pid in ids if pid!="drive")
        facts=[dict(revision=4,text=pid,parts=[pid],outcome="pass") for pid in ids]
        result=m1_rules.graph(d,measured,checks,d,facts,{"drive"},procurement_recheck=changes)
        self.assertEqual({row["text"] for row in result["physical_review"]},{"drive","base","arm"})
        self.assertEqual(result["changes"]["interfaces"],["drive"])
        self.assertIn("solids",result["rechecked"])
        self.assertTrue(all(r["review_sources"]==["drive"] for r in result["physical_review"]))
        # An unrelated later release cannot silently turn a changed specimen into a successful retest.
        later=m1_rules.graph(d,measured,checks,d,facts,previous_review=result["physical_review"])
        inventory=m6_workshop._inventory(dict(now,impact=later,measurements=measured),[])
        self.assertEqual({r["part"] for r in inventory if r.get("review_sources")},{"drive","arm","base"})

    def test_two_builds_after_withdrawal_keep_release_inventory_guide_and_scoped_observation(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)/"rig"
            store=Store(root)
            def run(*builds):
                actions=iter([*builds,dict(action="publish",message="完成")])
                return m1.execute(root,"ask",ASK,planner=lambda ctx:(next(actions),{}))
            ref=dict(version="former",selected="A",status="verified",dimensions={},features={})
            with patch.object(sync,"sizing",return_value={"drive":ref}):
                first=run(proposal())
            self.assertEqual(first["status"],"published",first["message"])
            state=store.read()
            trial=dict(revision=1,release=state["history"][0]["sha256"],test_id="travel/0",
                       text="只在第一版手动核对了摆臂",operator="测试人员",outcome="pass")
            m1.execute(root,"trial_record",json.dumps(trial),expected=1,request_id="trial-real-001")
            second=run(proposal(),proposal())
            self.assertEqual(second["status"],"published",second["message"])
            self.assertEqual(second["metrics"]["builds"],2)
            state=store.read()
            report=m1.current(store,state)
            self.assertEqual(report["impact"]["changes"]["interfaces"],[])
            self.assertEqual(report["impact"]["changes"]["code"],[])
            expected=["arm","base","drive"]
            self.assertEqual(report["integration"]["recheck"]["drive"]["parts"],expected)
            self.assertIsNone(report["impact"]["procurement_recheck"]["drive"]["after"])
            self.assertEqual(second["physical_review"][0]["test_id"],"travel/0")
            folder=store.folder(state)
            book=json.loads((folder/"workshop.json").read_bytes())
            self.assertEqual(book["review_prior"][0]["revision"],1)
            self.assertEqual(book["installation"]["recheck"]["drive"]["parts"],expected)
            self.assertEqual(sorted(p["part"] for p in book["inventory"] if p.get("review_sources")),expected)
            test=next(t for t in book["tests"] if t["id"]=="travel/0")
            self.assertEqual(test["review_sources"],["drive"])
            self.assertEqual(test["status"],"untested")
            guide=(folder/"workshop.md").read_text(encoding="utf8")
            self.assertIn("因 drive 变更须复测",guide)
            self.assertIn("另查 r001 的实物记录 · travel/0",guide)
            retest=dict(trial,revision=2,release=state["history"][1]["sha256"],
                        supersedes=second["physical_review"][0]["fact_id"],text="在第二版重新检查摆臂")
            result=m1.execute(root,"trial_record",json.dumps(retest),expected=2,request_id="trial-real-002")
            self.assertEqual(result["physical_review"],[])
            self.assertEqual(len(result["facts"]),2)
            self.assertTrue(store.verify(state,1)["ok"])
            self.assertTrue(store.verify(state,2)["ok"])

    def test_common_assembly_observation_keeps_the_correct_cause_per_part(self):
        prior,now=fixture()
        d=now["design"]
        measured=dict(parts={p["id"]:{} for p in d["parts"]})
        facts=[dict(revision=4,parts=list(measured["parts"]),text="之前全部试装过")]
        changes=sync.release_recheck({},prior,now,{"drive","cpu"})
        result=m1_rules.graph(d,measured,[],d,facts,procurement_recheck=changes)
        later=m1_rules.graph(d,measured,[],d,facts,previous_review=result["physical_review"])
        inventory=m6_workshop._inventory(dict(now,impact=later,measurements=measured),[])
        causes={r["part"]:r["review_sources"] for r in inventory if r.get("review_sources")}
        self.assertEqual(causes,{"arm":["drive"],"drive":["drive"],"cpu":["cpu"],"base":["cpu","drive"]})


if __name__=="__main__":
    unittest.main()
