"""Contract tests for positive declarations, inferred layers, and versioned decisions."""
import copy
from hashlib import sha256
from pathlib import Path
import unittest
from unittest.mock import patch

from zhizao import m1_integration as integration, m1_support as support, m1_user_envelope as envelope


def spec():
    return dict(strategy="parallel",reason="支撑优先",adjustable="支架",
                slots=[dict(part="sensor",role="sensor",size=[55,35,16],mount="holder",access="从后面装入")])


def seat(pid,x):
    return dict(part=pid,status="pass",reason="整面贴合。",mount=x["mount"],through=x["through"],size_mm=x["size_mm"],
                required_mm2=x["size_mm"][0]*x["size_mm"][1],missing_mm2=0,base_missing_mm2=0,mount_missing_mm2=0,
                through_top_missing_mm2=0,through_bottom_missing_mm2=0,gap_mm=1 if x["through"] else 0)


def edge(a,b,value=0):
    return dict(kind="gap",axis="z",a=a,b=b,value=value)


class Support(unittest.TestCase):
    def setUp(self):
        self.brief="传感器含接口的整个模块按长 48、宽 23、高 14 毫米设计，48×23 的平底要完整托住。"
        self.work=dict(revision=0,project="bench",layout=spec(),requests=[self.brief])
        self.report=dict(project="bench",revision=1,measurements={},checks=[],
                         requirements=[dict(revision=1,text=self.brief)],design=dict(
                             parts=[dict(id="sensor",name="传感器"),dict(id="holder"),dict(id="sheet")],
                             mates=[edge("sensor","holder",1),edge("sheet","sensor"),edge("holder","sheet")]))
        self.slots=copy.deepcopy(self.work["layout"]["slots"])
        self.slots[0]["local_mm"]=[48,23,14]
        envelope.check(self.work,self.report,None,self.slots[0],self.slots[0],[])
        self.patcher=patch.object(support.m1_support_solids,"screen_many",
                                  side_effect=lambda f,m,s:{pid:seat(pid,x) for pid,x in s.items()})
        self.worker=self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def review(self,active=None,stage=Path(".")):
        return support.review(self.work,self.report,self.slots,stage,active)

    def test_only_positive_explicit_rectangles(self):
        for clause in ("48×23×14 mm 的平底要完整托住","48×23 mm 的平底尽量完整托住",
                       "48×23 mm 的平底能否完全贴合？","预留 48×23 mm，平底尽量贴平",
                       "48×23 mm 的平底不要完整托住","48×23 mm 的平底无需完整托住","23×14 的平底要完整托住"):
            self.work["requests"]=[clause]
            self.assertEqual(([],[]),self.review(),clause)
        self.worker.assert_not_called()
        self.assertEqual([48.,23.],list(support._clauses("底面尺寸 4.8 x 2.3 cm 要整面承托"))[0][1])

    def test_readback_uses_bound_part_layer_and_mount(self):
        rows,tasks=self.review()
        self.assertFalse(tasks)
        self.assertEqual(self.worker.call_args.args[2],{"sensor":dict(mount="holder",through="sheet",gap_mm=1,size_mm=[48,23])})
        self.assertEqual((rows[0]["source_revision"],rows[0]["request_sha256"]),(1,sha256(self.brief.encode()).hexdigest()))
        self.assertEqual(self.report["checks"][0]["parts"],["sensor","sheet","holder"])
        self.assertEqual(self.report["checks"][0]["status"],"pass")

    def test_stale_pin_or_ambiguous_request_is_not_a_promise_by_a_random_slot(self):
        self.slots.append(copy.deepcopy(self.slots[0]))
        self.slots[1].update(part="other")
        self.slots[1]["user_envelope"]["part"]="other"
        rows,tasks=self.review()
        self.assertFalse(rows)
        self.assertEqual(tasks[0]["parts"],["other","sensor"])
        for slot in self.slots:
            slot["user_envelope"]["request_sha256"]="stale"
        rows,tasks=self.review()
        self.assertFalse(rows)
        self.assertTrue(tasks)
        self.worker.assert_not_called()

    def test_unknown_does_not_close_the_task(self):
        rows,tasks=self.review(stage=None)
        self.assertEqual(("unknown","support/sensor","pending"),(rows[0]["status"],tasks[0]["id"],self.report["checks"][0]["status"]))
        self.worker.assert_not_called()

    def test_projection_and_missing_area_require_real_repairs(self):
        self.report["design"]["mates"].pop()
        for state,missing in (("projected",0),("fail",18)):
            self.worker.side_effect=lambda f,m,s:{"sensor":dict(seat("sensor",s["sensor"]),status=state,gap_mm=1,missing_mm2=missing)}
            rows,tasks=self.review()
            self.assertIsNone(rows[0]["through"])
            self.assertEqual("support/sensor",tasks[0]["id"])
            self.assertNotEqual("pass",self.report["checks"][-1]["status"])
        self.assertIn("18 mm²",tasks[0]["summary"])

    def test_recheck_retains_requirement_without_copying_old_verdict(self):
        rows,_=self.review()
        active=dict(self.report,integration=dict(revision=1,project="bench",support_checks=rows))
        self.work.update(requests=["再核对原方案。"],revision=1)
        self.report["revision"]=2
        self.slots[0].pop("user_envelope")
        new,tasks=self.review(active,stage=None)
        self.assertEqual((2,1,"unknown"),(new[0]["revision"],new[0]["source_revision"],new[0]["status"]))
        self.assertTrue(tasks)
        self.assertEqual(([],[]),self.review(dict(active,project="foreign")))
        self.work["requests"]=["不再要求整面承托。"]
        self.assertEqual(([],[]),self.review(active))

    def test_invalid_or_contradictory_layer_and_size(self):
        for value in (dict(size_mm=[0,29]),dict(size_mm=[48,23,2]),dict(size_mm=[True,23]),
                      dict(size_mm=[48,23],through="sensor"),dict(size_mm=[48,23],through="holder"),
                      dict(size_mm=[48,23],status="pass")):
            raw=spec()
            raw["slots"][0]["base_support"]=value
            with self.assertRaises(ValueError):
                integration.normalize(raw)
        self.slots[0]["base_support"]=dict(size_mm=[44,23],through="sheet")
        rows,tasks=self.review()
        self.assertEqual([48,23],rows[0]["size_mm"])
        self.assertEqual("fail",rows[0]["status"])
        self.assertIn("用户要求",tasks[0]["summary"])

    def test_explicit_design_is_not_promoted_to_user_evidence(self):
        self.work["requests"]=["做个装置。"]
        raw=spec()
        raw["slots"][0]["base_support"]=dict(size_mm=[48,23],through="sheet")
        self.slots=integration.normalize(raw)["slots"]
        rows,tasks=self.review()
        self.assertFalse(tasks)
        self.assertEqual(("设计声明",None),(rows[0]["basis"],rows[0]["request_sha256"]))

    def test_reject_wrong_subject_or_inconsistent_pass(self):
        for extra in (dict(mount="someone"),dict(through=None),dict(required_mm2=1),dict(missing_mm2=3),
                      dict(gap_mm=0),dict(through_top_missing_mm2=1)):
            self.worker.side_effect=lambda f,m,s:{"sensor":dict(seat("sensor",s["sensor"]),**extra)}
            rows,tasks=self.review()
            self.assertEqual(("unknown",1),(rows[0]["status"],len(tasks)))
