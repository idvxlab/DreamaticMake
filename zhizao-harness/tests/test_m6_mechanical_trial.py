from copy import deepcopy
from unittest import TestCase
from zhizao import m6_trial, m6_workshop


class MechanicalExport(TestCase):
    def setUp(self):
        self.work=dict(revision=2,requests=["做一个可转动的机构"])
        self.report=dict(revision=3,base=2,project="rig",
            design=dict(parts=[dict(id="hub",name="外购件",code="asset:"+"a"*64),dict(id="base",name="基座",code="code")],
                        mates=[dict(a="base",b="hub")],systems=dict(prints=[dict(part="base")])),
            interfaces=dict(hub=dict(asset_id="a"*64,document="b"*64,kind="step",name="外购件 1")),
            systems=dict(prints=dict(base=dict(slice_status="pass"))),motion=dict(spec=dict(joints=[dict(parts=["hub"])])),
            workshop=dict(revision=3,status="pending"),checks=[dict(id="solids",status="pass")])

    def test_real_model_creates_local_need_not_an_offer(self):
        r=self.report
        r["mechanical_trial"]=m6_trial.mechanical_scope(r,self.work)
        self.assertEqual(m6_trial._validate(r,self.work,True),"")
        self.assertEqual(r["mechanical_trial"]["derived"],["hub"])
        buy,=m6_workshop._buy(self.work,2,r)
        self.assertEqual((buy["part"],buy["status"],buy["needed"]),("hub","pending","1 件"))
        self.assertFalse(buy["platforms"] or buy["pack_count"] or buy.get("variant"))
        self.assertEqual(buy["asset_id"],"a"*64)
        for key,change in (("document","c"*64),("asset_id","d"*64),("kind","simplified")):
            copy=deepcopy(r)
            copy["interfaces"]["hub"][key]=change
            self.assertTrue(m6_trial._validate(copy,self.work,True))
        r["checks"][0]["status"]="fail"
        self.assertTrue(m6_trial._validate(r,self.work,True))

    def test_mechanical_scope_cannot_replace_electrical_or_incomplete_check(self):
        r=self.report
        for field in ("firmware","circuit"):
            copy=deepcopy(r)
            copy["systems"][field]={"status":"pending"}
            self.assertFalse(m6_trial.mechanical_scope(copy,self.work))
        for change in (dict(assembly_tasks=["unresolved"]),dict(integration={"gaps":["missing"]}),
                       dict(interfaces={}),dict(motion={}),dict(systems={})):
            self.assertFalse(m6_trial.mechanical_scope(dict(r,**change),self.work))
        self.assertFalse(m6_trial.mechanical_scope(r,dict(self.work,requests=["做一个按钮控制转动的机构"])))
        item=dict(part="hub",name="轮毂",specs=[],quantity="2 件",detail="另备一件")
        work=dict(self.work,source_items=[item])
        self.assertEqual(m6_trial.mechanical_scope(r,work)["derived"],[])
        buy,=m6_workshop._buy(work,2,r)
        self.assertEqual(buy["needed"],"2 件")
        self.assertNotIn("asset_id",buy)
