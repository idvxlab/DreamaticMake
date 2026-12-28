"""M1 end-to-end tests: real CAD, scripted model decisions, no live inference."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zhizao.m1 import execute, READ_ONLY, consultation, FIELD
from zhizao import m1_agent, m2_resources
from zhizao.m1_rules import normalize_rules, evaluate
from zhizao.m1_store import Store


def part(key,program,offset=None):
    return dict(id=key, name=key, color="#147a72",offset=offset or [0,0,0],code=program)


def candidate(circle=False, width=30):
    outer = ("result = cq.Workplane('XY').circle(%s).circle(%s).extrude(64).translate((0,0,-32))"
             % (width/2,width/2-2)) if circle else (
        "outer = cq.Workplane('XY').box(30,30,64).edges('|Z').fillet(9)\n"
        "tool = cq.Workplane('XY').box(26,26,66).edges('|Z').fillet(7)\nresult = outer.cut(tool)")
    return {"action":"build","message":"生成候选","title":"截面",
            "parts":[part("housing",outer),part("core","result = cq.Workplane('XY').box(24,10,30)")],
            "rules":[],"pending":["现场核对"],"assumptions":[]}


def step(action):
    return {"action":action,"message":"结果 "+action}


def decisions(*sequence):
    actions = iter(sequence)

    def plan(payload):
        item = next(actions)
        return (item(payload) if callable(item) else item), {"model":"script","usage":{"input_tokens":100}}
    return plan


class RepairContext(unittest.TestCase):
    def test_old_receipts_cannot_confuse_the_latest_status(self):
        first=dict(checks=[dict(id="a",status="pass"),dict(id="b",status="fail")],
                   measurements={"parts":{"old":{}}},trial={"available":True},impact={"checks":["a"]})
        latest=dict(checks=[dict(id="b",status="pending")],measurements={"parts":{"new":{}}},
                    trial={"available":False},impact=dict(tasks=["expanded"],checks=["b"],
                    procurement_recheck={"part":"new"},physical_review=[dict(outcome="fail")]))
        observations=[first,latest,dict(notice="系统提示")]
        old,now,notice=m1_agent._observations(dict(observations=observations))
        self.assertEqual(old,dict(prior_readback=True,checks=[first["checks"][1]]))
        self.assertEqual(now["checks"],latest["checks"])
        self.assertEqual(now["measurements"],latest["measurements"])
        self.assertEqual(now["trial"],latest["trial"])
        self.assertEqual(now["impact"],dict(procurement_recheck={"part":"new"},physical_review=[dict(outcome="fail")]))
        self.assertIn("tasks",latest["impact"])
        self.assertTrue(first["trial"]["available"])
        self.assertEqual(notice,observations[2])

    def test_report_equal_visits_only_with_nested_prerequisites_during_a_cycle(self):
        local=dict(part="flange",against=["nut"],at=[1,2,3],axis=[1,0,0],radius=3,length=20)
        full=dict(local,against=["nut","wall"])
        paths=[full,local,dict(local,against=["spacer"]),dict(local,length=19)]
        work=dict(draft=dict(motion=dict(tools=paths)))
        self.assertEqual(m1_agent._repeated_paths(work),[])
        work["review"]=dict(issues=[dict(id="motion/sequence")])
        self.assertEqual(m1_agent._repeated_paths(work),[
            dict(part="flange",local_path="tool1",repeated_path="tool0",outside=["wall"])])


class TestM1(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name)
        self.store = Store(self.path)

    def request(self, text, *args, **kw):
        return execute(self.path,"ask",text,planner=decisions(*args), **kw)

    def baseline(self):
        result = self.request("实际建模。外壳与模块最小净距至少1 mm",candidate(),step("publish"),
                              expected=0,request_id="first")
        self.assertEqual(result["status"],"published",result["message"])
        self.assertEqual(result["revision"],1)
        return self.path / result["active"]

    def test_real_conflict_then_correction_and_context(self):
        first = self.baseline()
        question = self.request("先别改，只问净距",step("build"))
        self.assertEqual(question["revision"],1)
        self.assertEqual(question["status"],"answer")
        execute(self.path,"observe","外壳已经打印，试装前待测。",expected=1)
        refused = self.request("改成圆筒，其余不变",candidate(True),step("publish"),step("clarify"))
        self.assertEqual(refused["revision"],1)
        self.assertEqual(refused["status"],"waiting")
        obs = refused["work"]["observations"][0]
        self.assertAlmostEqual(obs["measurements"]["pairs"][0]["clearance"],0,places=6)
        self.assertEqual(obs["measurements"]["pairs"][0]["overlap"],0)
        self.assertTrue(any(c["status"]=="fail" and c["value"]==0 for c in obs["checks"]))
        self.assertTrue((first/"assembly.step").exists())
        def revise(p):
            self.assertEqual(p["published"]["facts"][0]["revision"],1)
            self.assertIn("改成圆筒",p["work_order"][0])
            return candidate(True,32)
        ok = self.request("同意改成32毫米外径",revise,step("publish"))
        self.assertEqual(ok["revision"],2,ok)
        self.assertEqual(ok["impact"]["reused"],["core"])
        self.assertEqual(ok["impact"]["physical_review"][0]["revision"],1)
        self.assertEqual((first/"core.stl").read_bytes(), (self.path/ok["active"]/"core.stl").read_bytes())
        self.assertTrue(execute(self.path,"verify",expected=1)["ok"])
        self.assertTrue(execute(self.path,"verify")["ok"])
        self.assertEqual(execute(self.path,"status")["revision"],2)

    def test_repair_loop_uses_executed_failure(self):
        bad = candidate()
        bad["parts"][0]["code"]="result = cq.Workplane('XY').box(4, 4, 4).edges().fillet(30)"
        def fix(p):
            self.assertIn("error",p["observations"][-1])
            self.assertIn("fillet",p["current_design"]["parts"][0]["code"])
            return candidate()
        result = self.request("最小净距1mm",bad,fix,step("publish"))
        self.assertEqual(result["metrics"]["builds"],2)
        self.assertEqual(result["revision"],1)
        self.assertTrue(any(e["name"]=="rejected" for e in result["events"]))

    def test_wait_only_after_independent_work_then_reuse_checked_source(self):
        measure = dict(id="size", task="量取安装位置", after=[], status="user", detail="需要现场内宽")
        body = dict(id="body", task="设计外壳", after=[], status="open", detail="")
        fit = dict(id="fit", task="确定配合", after=["size","body"], status="open", detail="")
        plan = [measure,body,fit]
        ask = {**step("clarify"), "plan":plan}
        def build(context):
            self.assertIn("设计外壳",context["observations"][-1]["notice"])
            self.assertEqual(context["plan"],plan)
            return {**candidate(),"plan":plan}
        checked = [measure,{**body,"status":"done","detail":"几何读回通过"},fit]
        first = self.request("制作一套壳体，内宽等我量",ask,build,{**ask,"plan":checked})
        self.assertEqual(first["status"],"waiting")
        self.assertEqual(first["metrics"]["builds"],1)
        self.assertEqual(first["revision"],0)
        draft = first["work"]["candidate"]
        self.assertEqual(len(draft["parts"]),2)
        measured = m2_resources.standalone(self.store,"measure",{"draft":True,"a":"housing"},0)
        self.assertEqual(measured["result"]["draft"],draft["id"])
        self.assertFalse(measured["result"]["published"])
        self.assertEqual("error",m2_resources.standalone(self.store,"check",{},0)["status"])
        self.request("只咨询，先别改",step("answer"))
        def follow_up(context):
            self.assertNotIn("publish",context["operations"])
            self.assertTrue(context["checked_draft"])
            self.assertEqual(context["plan"],checked)
            self.assertIn("previous_checks",context["observations"][0])
            self.assertEqual(context["current_design"]["parts"],candidate()["parts"])
            result = candidate()
            for part in result["parts"]:
                part["code"]=""
            result["plan"] = [{**item,"status":"open","detail":""} for item in checked]
            return result
        done = [{**item,"status":"done","detail":"已核对"} for item in checked]
        second = self.request("现在按已有外壳继续",follow_up,{**step("publish"),"plan":done})
        self.assertEqual(second["status"],"published",second["message"])
        self.assertEqual(second["revision"],1)
        self.assertEqual(second["plan"],done)
        self.assertIsNone(second["work"])

    def test_blocked_plan_cannot_publish_or_loop_forever(self):
        item = dict(id="input", task="查规格", after=[], status="blocked",detail="公开技术资料缺少接口尺寸")
        stop = self.request("制作底座",candidate(),{**step("publish"),"plan":[item]})
        self.assertEqual(stop["status"],"blocked")
        self.assertEqual(stop["revision"],0)
        self.assertIn(item["detail"],stop["message"])
        self.assertIsNotNone(stop["work"]["candidate"])
        retry = {**step("answer"),"plan":[{**item,"status":"open"}]}
        stalled = execute(self.path,"resume",planner=decisions(retry,retry))
        self.assertEqual(stalled["status"],"blocked")
        self.assertIn("已保存进度",stalled["message"])
        self.assertEqual(stalled["revision"],0)
        with self.assertRaisesRegex(ValueError,"循环"):
            m1_agent.check_plan([{**item,"after":["input"]}])
        with self.assertRaisesRegex(ValueError,"不存在"):
            m1_agent.check_plan([{**item,"after":["lost"]}])

    def test_threshold_only_and_replay(self):
        first = self.baseline()
        same = execute(self.path,"ask","实际建模。外壳与模块最小净距至少1 mm",expected=0,request_id="first")
        self.assertTrue(same["replayed"])
        with self.assertRaises(ValueError):
            self.request("新请求",expected=0)
        with self.assertRaises(ValueError):
            self.request("冲突",request_id="first")
        refused = self.request("最小净距提高到2 mm",candidate(),step("clarify"))
        self.assertEqual(refused["revision"],1)
        self.assertIn("要求 ≥ 2",refused["message"])
        self.assertTrue(refused["work"]["observations"][0]["impact"]["changed_rules"])
        self.assertEqual(refused["work"]["observations"][0]["impact"]["rebuilt"],[])
        self.assertEqual(refused["work"]["observations"][0]["impact"]["measurement_source"],1)
        (first/"core.stl").write_bytes(b"broken")
        self.assertFalse(execute(self.path,"verify")["ok"])
        with self.assertRaises(ValueError):
            self.request("再画一个")

    def test_pause_cancel_and_resume(self):
        def pause(p):
            execute(self.path,"pause")
            return step("answer")
        x = self.request("设计一个新物件",pause)
        self.assertEqual(x["work"]["status"],"paused")
        result = execute(self.path,"resume",planner=decisions(step("answer")))
        self.assertEqual(result["status"],"answer")
        self.request("再试一次",pause)
        result = execute(self.path,"cancel")
        self.assertIsNone(result["work"])
        self.assertIsNone(execute(self.path,"resume")["work"])

    def test_invalid_authorization_and_tampered_candidate(self):
        def corrupt(p):
            ready = self.store.read()["work"]["ready"]
            (self.store.meta/"staging"/ready["id"]/"core.stl").write_bytes(b"no")
            return step("publish")
        r = self.request("装配",candidate(),corrupt)
        self.assertEqual(r["revision"],0)
        self.assertIn("候选已变化",r["message"])
        rules = normalize_rules(candidate()["parts"],[],[],"净距1 mm",1)
        less = [{**rules[0],"value":0,"source":"0 mm"}]
        with self.assertRaises(ValueError):
            normalize_rules(candidate()["parts"],rules,less,"只换颜色",2)
        with self.assertRaises(ValueError):
            normalize_rules(candidate()["parts"][:1],rules,[],"换色",2)

    def test_rebuild_uses_source_and_rejects_a_missing_bore(self):
        body = part("spacer","result = cq.Workplane('XY').box(16,20,8)")
        design = {"title":"隔套","parts":[body],"rules":[
            dict(a="spacer",b="",metric="bore_diameter",op="eq",value=4,source="图纸直径 4")]}
        source = self.path/"fixture.json"
        source.write_text(json.dumps(design),encoding="utf-8")
        denied = execute(self.path,"rebuild",str(source))
        self.assertEqual(denied["status"],"blocked")
        self.assertIn("圆柱面",denied["message"])
        body["code"] += ".faces('>Z').workplane().hole(4)"
        source.write_text(json.dumps(design),encoding="utf-8")
        passed = execute(self.path,"rebuild",str(source))
        self.assertEqual(passed["revision"],1,passed["message"])
        self.assertEqual(passed["metrics"]["calls"],0)
        self.assertEqual(passed["checks"][-1]["value"],4)
        self.assertEqual(passed["impact"]["tasks"][-1]["status"],"pass")

    def test_observation_invalidates_paused_candidate(self):
        self.baseline()
        def stop(_):
            execute(self.path,"pause")
            return step("publish")
        paused = self.request("请把外壳改成蓝色",candidate(),stop)
        self.assertEqual(paused["work"]["status"],"paused")
        execute(self.path,"observe","外壳已经打印，另需复核")
        def confirm(p):
            self.assertNotIn("publish",p["operations"])
            self.assertEqual(p["published"]["facts"][-1]["revision"],1)
            return step("clarify")
        new = execute(self.path,"resume",planner=decisions(confirm))
        self.assertEqual(new["revision"],1)
        self.assertEqual(new["status"],"waiting")

    def test_refresh_design_preserves_old_rules_and_memory(self):
        self.baseline()
        blue = candidate()
        blue["parts"][0]["color"] = "#185dde"
        update = self.request("我希望外壳是蓝色",blue,step("publish"))
        self.assertEqual(update["revision"],2)
        self.assertEqual(update["impact"]["changes"]["color"],["housing"])
        self.assertEqual(update["impact"]["rebuilt"],[])
        self.assertEqual(update["impact"]["invalidated"],[])
        self.assertEqual(update["rules"][0]["value"],1)
        for _ in range(5):
            self.request("只咨询状态",step("answer"))
        def inspect(context):
            self.assertEqual(context["published"]["decision_history"][0]["kind"],"偏好")
            return step("answer")
        self.request("我之前喜欢什么颜色",inspect)

    def test_bore_pitch_and_chinese_count(self):
        parts = [part("shoe","")]
        msg = "两个孔，孔距48毫米"
        rules = normalize_rules(parts,[],[dict(metric=metric,a="shoe",b="",op="eq",value=v,source=msg)
                                         for metric,v in (("bore_count",2),("bore_pitch",48))],msg,1)
        data = {"parts":{"shoe":{"cylinders":[dict(axis="z",internal=True,center=pos)
                                              for pos in [[-24,0,3],[24,0,5]]]}}, "pairs":[]}
        checks = evaluate({"parts":parts,"rules":rules},data)
        self.assertEqual([c["value"] for c in checks],[1,2,48])
        self.assertTrue(all(c["status"]=="pass" for c in checks))

    def test_field_evidence_and_local_changes(self):
        self.assertFalse(FIELD.search("先在 CAD 建模实测一下"))
        self.assertTrue(FIELD.search("实测为 3.2 mm"))
        self.assertFalse(consultation("正面不要改，只把背面缩短 2 mm"))
        self.assertTrue(consultation("先别改，只想知道怎样缩短"))
        rules = normalize_rules(candidate()["parts"],[],[],"最小净距1 mm",1)
        for text in ("实测间隙为 0.3 mm","间隙小于 1 mm","此前最小净距为0.1mm"):
            self.assertEqual(normalize_rules(candidate()["parts"],rules,[],text,2),rules)

    def test_scoped_preservation_is_distinct_from_a_global_stop(self):
        for request in ("转向、幅度、时长、外观和硬件都别改，请离线改好并检查后给我试制包。",
                        "请帮我调整内部布局，别动外壳和接口", "请把固定孔加大半毫米，其他都不要改",
                        "外形不要改，只改安装孔", "安装孔别动，只把外壳加厚 1 mm"):
            with self.subTest(request=request):
                self.assertFalse(consultation(request))
        for request in ("别动外壳", "都别改，请离线改好", "什么都别改，只把背面缩短",
                        "整个工程不要改，请调整布局", "只想知道怎么改，外观别改，请调整描述",
                        "请修改内部布局，外形别动，先不要发布", "这次先别改，只把孔距改成多少合适？",
                        "外观和硬件都别改，请仅解释一下需要调整什么", "先不要建模，只把正面改成圆的",
                        "不要改设计，请调整说明", "只改外壳这句话是什么意思？先别动",
                        "这版先别改，请帮我修改说明", "不要改当前的工程，请调整文字"):
            with self.subTest(request=request):
                self.assertTrue(consultation(request))

    def test_only_consultation(self):
        for request in ("先别改","只想知道","不要建模","只查询","先不出图"):
            self.assertTrue(READ_ONLY.search(request))
        result = self.request("只查询，不要改",candidate(True))
        self.assertEqual(result["metrics"]["builds"],0)
        self.assertIsNone(result["active"])
