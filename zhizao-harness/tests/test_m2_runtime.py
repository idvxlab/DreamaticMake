"""Harness boundary tests. No remote model or manufacturer is needed."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import m1, m2_interfaces, m2_mates, m2_resources, m2_team, m2_research
from zhizao.m1_store import Store


class ResourceRuntimeTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name)/"work")

    def test_detach_keeps_history_but_does_not_reactivate_a_published_binding(self):
        from zhizao import m2_loop
        old=m2_interfaces.bind(self.store,"board",description=dict(name="控制器",source="卡尺实测",
                scope="外形",facts=dict(length_mm=25)),expected=0)["interface"]
        active=dict(interfaces={"board":old,"fixture":dict(version="step",kind="step")})
        work=dict(requests=["只复核装配"],selected={"nut":dict(version="catalog",kind="step")})
        self.assertEqual(m2_loop.snapshot(self.store,work,active)["board"],old)
        m2_interfaces.bind(self.store,"board",expected=0,previous=old["binding"])
        self.assertEqual(set(m2_interfaces.resolve(self.store,work,active)),{"fixture","nut"})
        self.assertEqual(set(m2_loop.snapshot(self.store,work,active)),{"fixture","nut"})
        self.assertEqual(work["decision_pins"],{})
        self.assertEqual(active["interfaces"]["board"],old)
        self.assertTrue((self.store.meta/"binding-history"/(old["binding"]+".json")).is_file())

    def test_discovery_budgets_and_independent_measurement(self):
        store = self.store
        query = m2_resources.standalone(store,"discover",{"query":"geometry"},0)
        self.assertEqual({"trial","measure","check","shape_exchange"},{t["name"] for t in query["result"]["tools"]})
        self.assertGreater(query["result"]["limits"]["step_bytes"],0)
        self.assertGreaterEqual(len(m2_resources.methods()),7)
        for op,params in [("measure",{"a":"../foo"}),("assets",{"url":"bad"}),
                          ("read",{"url":"http://example.net"}),("method",{"id":"missing"}),
                          ("asset",{"id":"a"*64,"page":True})]:
            failed = m2_resources.standalone(store,op,params,0)
            self.assertEqual(failed["status"],"error",failed)
            receipt = store.meta/"operations"/(failed["receipt"]["id"]+".json")
            self.assertEqual(json.loads(receipt.read_bytes())["input"],params)
        trial = m2_resources.standalone(store,"trial",{"code":"result=cq.Workplane('XY').box(8,6,4)"},0)
        self.assertEqual("ok",trial["status"],trial)
        self.assertAlmostEqual(192,trial["result"]["volume"])
        self.assertEqual(store.read()["revision"],0)
        with self.assertRaises(ValueError):
            m2_resources.standalone(store,"discover",{},1)

    def test_consultation_and_offline_tool_policy(self):
        evidence = []
        def decide(ctx):
            evidence.append(ctx)
            if len(evidence)==1:
                calls = [{"name":"method","arguments":'{"id":"dfm"}'},
                         {"name":"search","arguments":'{"query":"coupling"}'},
                         {"name":"trial","arguments":'{"code":"result=1"}'}]
                return {"action":"tools","calls":calls,"message":"核对范围"},{}
            return {"action":"answer","message":"资料不足。"},{}
        with patch("zhizao.m2_research.sources.fetch",side_effect=AssertionError("unexpected HTTP")):
            response=m1.execute(self.store.base,"ask","不需要联网，只问一下加工难度",planner=decide)
        self.assertEqual("answer",response["status"])
        self.assertEqual(0,response["revision"])
        self.assertIn("dfm",evidence[1]["methods"])
        self.assertTrue(evidence[1]["offline"])
        self.assertEqual(["ok","error","error"],[t["status"] for t in response["research"]["tools"]])
        self.assertEqual(3,response["metrics"]["tool_calls"])

    def test_operator_rebind_during_review_cannot_publish_old_candidate(self):
        def bind(v, previous=None):
            return m2_interfaces.bind(self.store,"piece",description={"name":"custom","scope":"fixture",
                 "source":"operator notes","facts":{"supply_V":v}},previous=previous,expected=0)
        old=bind(3.3)["interface"]
        count=0
        def plan(ctx):
            nonlocal count
            count+=1
            if count==1:
                return {"action":"build","message":"建模","title":"检查",
                        "parts":[{"id":"piece","name":"部件","offset":[0,0,0],"color":"#345678",
                                  "code":"result=cq.Workplane('XY').box(10,15,2)"}],"rules":[]},{}
            if count==2:
                self.assertIn("publish",ctx["operations"])
                bind(24,old["binding"])
                return {"action":"publish","message":"旧接口"},{}
            self.assertNotIn("publish",ctx["operations"])
            self.assertEqual(24,ctx["interfaces"]["piece"]["facts"]["supply_V"])
            return {"action":"clarify","message":"需按变更复核"},{}
        response = m1.execute(self.store.base,"ask","制作检验件",planner=plan)
        self.assertEqual(0,response["revision"])
        self.assertEqual("waiting",response["status"])
        with self.assertRaises(ValueError):
            bind(5,old["binding"])

    def test_unsupported_electrical_prose_is_rejected(self):
        facts = {"pcb":{"facts":{"width_mm":47,"supply_V":24}}}
        out = {"summary":"供电为5 V","claims":[{"interface":"pcb","field":"width_mm","value":"47"}],
               "assumptions":[],"gaps":[],"evidence":[],"impacts":[],"choices":[],"conflicts":[]}
        self.assertTrue(m2_team._review(out,facts))
        out["summary"]="供电为24 V"
        self.assertTrue(m2_team._review(out,facts))
        out["claims"].append({"interface":"pcb","field":"supply_V","value":"24"})
        self.assertFalse(m2_team._review(out,facts))

    def test_shaft_must_reach_its_bore_and_all_axes_match(self):
        fit={"a":"pin","b":"sleeve","kind":"shaft_fit","axis":"z","count":1,
             "diameter_a":6,"diameter_b":6.4,"value":0}
        design={"parts":[{"id":"pin","code":"..."},{"id":"sleeve","code":"..."}],"mates":[fit]}
        bore={"internal":True,"axis":"z","center":[0,0,1],"length":3,"diameter":6.4}
        pin={**bore,"internal":False,"diameter":6,"center":[0,0,0]}
        measured={"parts":{"pin":{"cylinders":[pin]},"sleeve":{"cylinders":[bore]}}}
        for point,status in [([0,0,1],"pass"),([0,0,4],"fail"),([.01,0,0],"fail")]:
            bore["center"]=point
            self.assertEqual(status,m2_mates.verify(design,measured)[0]["status"])

    def test_changed_supplier_dimension_requires_new_geometry_and_reopens_field_review(self):
        url="https://www.adafruit.com/product/900045"
        root=self.store.base.parent/"catalog"
        def read(width):
            raw=(f'<h1>test</h1>Product ID: <span>900045</span><section id="technical-details">'
                 f'<p>Width: {width} mm</p></section>').encode()
            with patch.object(m2_research.sources,"fetch",return_value=raw):
                return m2_research.read(root,url,refresh=True)
        def model(doc):
            field=doc["fields"][0]
            result=m2_resources.standalone(self.store,"model_asset",{
                "code":f"result=cq.Workplane('XY').box({field['values'][0]},10,3)",
                "document":doc["version"],"fields":[field["id"]],"name":"fixture",
                "simplifications":"width only","applicability":"static fit"},None)
            self.assertEqual("ok",result["status"],result)
            return result["result"]["code"]
        def submit(code):
            seq=iter([{"action":"build","message":"生成新尺寸","title":"试验夹具","rules":[],
                       "parts":[{"id":"fixture","name":"夹具","code":code,"color":"#367579","offset":[0,0,0]}]},
                      {"action":"publish","message":"查看数字验证结果"}])
            return m1.execute(self.store.base,"ask","按照新资料更新宽度",
                              planner=lambda p:(next(seq,{"action":"clarify","message":"资料待确认"}),{}))
        with patch.dict("os.environ",{"ZHIZAO_LIBRARY":str(root)}):
            first=read(22)
            old=model(first)
            self.assertEqual(1,submit(old)["revision"])
            m1.execute(self.store.base,"observe","夹具已试装")
            second=read(30)
            self.assertEqual("Width",second["changes"][0]["label"])
            failed=submit(old)
            self.assertIn("资料已更新",failed["message"])
            self.assertEqual(1,failed["revision"])
            revised=submit(model(second))
            self.assertEqual(2,revised["revision"],revised["message"])
            self.assertEqual(second["version"],revised["interfaces"]["fixture"]["document"])
            self.assertAlmostEqual(30,revised["parts"][0]["size"][0])
            self.assertEqual(1,revised["impact"]["physical_review"][0]["revision"])
            self.assertTrue(self.store.verify(self.store.read(),1)["ok"])
