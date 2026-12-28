"""Adversarial tests of the model boundary. No browser or remote requests."""
import base64
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PIL import Image
from zhizao import m1, m2_purchase, m2_visual_agent as vision

SCOPE="1"*64
REQUEST="角度舵机 5V"
VARIANT="P10 薄壳"
LINES=[VARIANT+" "+s for s in ("控制方式 位置控制","接线方式 免焊插头","机身厚度 12 mm")]
png=BytesIO()
Image.new("RGB",(160,80),"ivory").save(png,format="PNG")
FRAME=dict(width=160,height=80,png=base64.b64encode(png.getvalue()).decode(),
           meta=dict(scope=SCOPE,public=True,version="r5",product="rotary",selected=VARIANT,settled=True,
                     parameter_rows=[dict(variant=VARIANT,text=text) for text in LINES]))


def choice(action="click", state="ready", **fields):
    return {**dict(action=action,state=state,x=0,y=0,quotes=[],variant=""),**fields}


class Surface:
    def __init__(self, results=()):
        self.results=iter(results)
        self.frame=deepcopy(FRAME)
        self.commands=[]

    def observe(self):
        return deepcopy(self.frame)

    def act(self, cmd):
        self.commands.append(cmd)
        return {"result":next(self.results,"applied")}


class VisualTaskTests(TestCase):
    def test_backend_identity_is_limited_to_progress_not_merchant_input_or_saved_trace(self):
        verified=dict(backend="app-server",model="gpt-6.3-astra",effort="high",
                      usage=dict(input_tokens=123),unrelated="do not repeat")
        for metadata in (verified,{},dict(verified,backend="fixture"),dict(verified,usage={}),
                         dict(verified,model="https://example.invalid/secret"),dict(verified,effort="secret")):
            with self.subTest(metadata=metadata):
                log=[]
                task=vision.VisualTask(scope=SCOPE,query=REQUEST,constraints=[],
                    decide=lambda request,png:(choice("click",x=30,y=10),metadata),limit=1,progress=log.append)
                host=Surface()
                host.frame["meta"]["vision"]=dict(model="gpt-123",effort="high")
                result=task.run(host)
                self.assertEqual(len(log),1)
                self.assertEqual(log[0].get("vision"),
                    dict(model="gpt-6.3-astra",effort="high") if metadata is verified else None)
                self.assertNotIn("vision",result["trace"][0])
                self.assertNotIn("secret",str(log))
                self.assertNotIn("do not repeat",str(log))
                self.assertNotIn("vision",host.commands[0])

    def task(self, *answers, **kw):
        self.requests=[]
        queue=iter(answers)
        def decide(request,pixels):
            self.assertTrue(pixels.startswith(b"\x89PNG"))
            self.requests.append(request)
            return next(queue),{"usage":{"input_tokens":200,"output_tokens":10}}
        return vision.VisualTask(scope=SCOPE,query=REQUEST,constraints=["供电 5 V"],decide=decide,**kw)

    def test_numbered_merchant_grid_cannot_satisfy_a_lock_or_fall_back_to_loose_lines(self):
        from test_m2_visible_section import GRID
        for locked,action in [("默认",choice("read_section",variant="商品详情")),
                              ("小型执行器",choice("read_section",variant="商品详情")),
                              ("",choice("read",variant=VARIANT,quotes=LINES))]:
            task=self.task(action,limit=1)
            task._source["environment"]="JD"
            task._specified=locked
            host=Surface()
            host.frame["meta"]["table"]=deepcopy(GRID)
            out=task.run(host)
            self.assertFalse(host.commands)
            self.assertNotIn("evidence",out)
            request,=self.requests
            self.assertEqual(bool(request.get("grid_excerpt")),not locked)
            self.assertNotIn(GRID["item_number"],str(request))
            self.assertNotIn("额定电流",str(request))

    def test_model_can_decide_action_order_without_receiving_any_dom_or_answers(self):
        actions=["scroll_down","back","input_query","wait","click","scroll_up"]
        task=self.task(*(choice(k) for k in actions),choice("read",variant=VARIANT,quotes=LINES))
        host=Surface(["applied","applied","applied","stale"])
        out=task.run(host)
        self.assertEqual(out["status"],"candidate")
        self.assertEqual(out["evidence"]["quotes"],LINES)
        self.assertEqual([c["action"] for c in host.commands],actions+["read"])
        self.assertEqual(out["tokens"]["input_tokens"],1400)
        self.assertEqual(host.commands[2]["query"],REQUEST)
        self.assertNotIn("query",host.commands[0])
        self.assertTrue(all(c["scope"]==SCOPE and c["version"]=="r5" for c in host.commands))
        self.assertNotIn(VARIANT,str(self.requests))
        self.assertNotIn("r5",str(self.requests))
        self.assertNotIn("png",str(out))

    def test_handoff_never_routes_sensitive_frames_and_resumes_on_the_same_scope(self):
        for key in vision._GATES:
            host=Surface()
            host.frame={"meta":{"scope":SCOPE,"gate":key}}
            task=self.task(choice("read",variant=VARIANT,quotes=LINES))
            self.assertEqual(task.run(host)["status"],"waiting_user")
            self.assertEqual(self.requests,[])
            host.frame=deepcopy(FRAME)
            host.frame["meta"]["scope"]="2"*64
            self.assertEqual(task.run(host)["status"],"stale_scope")
            self.assertFalse(host.commands)
            host.frame=deepcopy(FRAME)
            self.assertEqual(task.run(host)["status"],"candidate")

    def test_no_credentials_checkout_or_freeform_text_even_from_a_model(self):
        hostile=[choice("checkout"),choice("input_query",query="new"),choice(x=-1),choice(y=80),
                 choice(x=True),choice("scroll_up",x=1),choice("wait",variant="X"),
                 choice("read",variant=VARIANT,quotes=[VARIANT+" 收货地址 某市"]),
                 choice("read",variant=VARIANT,quotes=[VARIANT+" 密码 000"]),
                 choice("read",variant=VARIANT,quotes=[VARIANT+" 13800138000"]),
                 choice("read",variant=VARIANT,quotes=[VARIANT+" https://taobao.com"])]
        for action in hostile:
            with self.subTest(action=action["action"]):
                host=Surface()
                self.assertEqual(self.task(action).run(host)["status"],"invalid_action")
                self.assertFalse(host.commands)

    def test_wrong_sku_unsettled_or_forged_line_is_never_evidence(self):
        for bad in (dict(selected="P11"),dict(settled=False),dict(parameter_rows=[]),
                    dict(parameter_rows=[dict(variant=VARIANT,text=VARIANT+" 机身厚度 15 mm")])):
            host=Surface()
            host.frame["meta"].update(bad)
            out=self.task(choice("read",variant=VARIANT,quotes=LINES),limit=1).run(host)
            self.assertEqual(out["status"],"waiting_user")
            self.assertEqual(out["trace"][0]["result"],"not_grounded")
            self.assertNotIn("evidence",out)
            self.assertFalse(host.commands)

    def test_common_prefix_or_unattributed_table_cannot_prove_a_variant(self):
        host=Surface()
        host.frame["meta"]["selected"]="P10"
        for rows in (host.frame["meta"]["parameter_rows"], LINES, None):
            host.frame["meta"]["parameter_rows"]=rows
            out=self.task(choice("read",variant="P10",quotes=LINES),limit=1).run(host)
            self.assertNotIn("evidence",out)
            self.assertFalse(host.commands)

    def test_recheck_at_commit_prevents_stale_evidence_or_replayed_clicks(self):
        host=Surface(["stale","denied"])
        out=self.task(choice("read",variant=VARIANT,quotes=LINES),choice("click"),choice("handoff")).run(host)
        self.assertEqual([r["result"] for r in out["trace"]],["stale","denied","handoff"])
        self.assertNotIn("evidence",out)
        self.assertEqual(out["status"],"waiting_user")

    def test_cancel_during_vision_sends_no_action(self):
        host=Surface()
        def guard():
            if self.requests:
                raise InterruptedError
        with self.assertRaises(InterruptedError):
            self.task(choice(),check=guard).run(host)
        self.assertFalse(host.commands)

    def test_failure_or_loading_cannot_become_click_or_empty_result(self):
        host=Surface()
        task=self.task(choice("stop","loading"),choice("click","loading"),choice("click","failed"))
        out=task.run(host)
        self.assertEqual(out["status"],"waiting_user")
        self.assertEqual(out["reason"],"failed")
        self.assertFalse(host.commands)
        self.assertEqual(self.task(*[choice("wait","loading")]*5).run(host)["reason"],"no_progress")
        self.assertEqual(len(host.commands),4)

    def test_same_loading_artwork_has_a_new_wait_budget_only_after_observed_navigation(self):
        png=BytesIO()
        Image.new("RGB",(160,80),"teal").save(png,format="PNG")
        listing=base64.b64encode(png.getvalue()).decode()
        wait=choice("wait","loading")
        for action,ack,changed,reset in (("click","applied",True,True), ("back","applied",True,True),
                                        ("input_query","applied",True,True), ("click","applied",False,False),
                                        ("click","stale",True,False), ("click","denied",True,False),
                                        ("click","unchanged",True,False), ("scroll_down","applied",True,False)):
            with self.subTest(action=action,ack=ack,changed=changed):
                class TwoPages(Surface):
                    def observe(self):
                        frame=super().observe()
                        if changed and len(self.commands)==4:
                            frame["png"]=listing
                        frame["meta"]["version"]=str(len(self.commands))
                        return frame
                host=TwoPages(["unchanged"]*4+[ack])
                task=self.task(*([wait]*4+[choice(action)]+[wait]*5))
                out=task.run(host)
                self.assertEqual(out["reason"],"no_progress")
                self.assertEqual(len(host.commands),9 if reset else 5)
                self.assertEqual(len(out["trace"]),len(host.commands)+1)
                self.assertEqual(out["tokens"]["input_tokens"],200*len(out["trace"]))

    def test_second_detail_can_finish_after_identical_loading_or_pause_for_verification(self):
        def pixels(color):
            stream=BytesIO()
            Image.new("RGB",(160,80),color).save(stream,format="PNG")
            return base64.b64encode(stream.getvalue()).decode()
        for verify in (False,True):
            class Listings(Surface):
                def observe(self):
                    n=len(self.commands)
                    if n==7 and verify:
                        return dict(meta=dict(scope=SCOPE,gate="site_challenge"))
                    frame=super().observe()
                    if n<7:
                        frame["meta"]=dict(public=True,scope=SCOPE,version=str(n))
                        frame["png"]=pixels("teal" if n==4 else "white")
                    return frame
            host=Listings()
            wait=choice("wait","loading")
            task=self.task(*([wait]*3+[choice("back"),choice("click",x=35,y=20),wait,wait,
                               choice("read",variant=VARIANT,quotes=LINES)]))
            result=task.run(host)
            if verify:
                self.assertEqual((result["status"],result["reason"]),("waiting_user","site_challenge"))
                self.assertEqual(len(self.requests),7)
                self.assertNotIn("evidence",result)
            else:
                self.assertEqual(result["status"],"candidate")
                self.assertEqual(result["evidence"]["quotes"],LINES)
                self.assertEqual(len(host.commands),8)

    def test_repeated_wait_across_pages_preserves_click_safety_and_total_limit(self):
        image=BytesIO()
        Image.new("RGB",(160,80),"seagreen").save(image,format="PNG")
        class Toggle(Surface):
            def observe(self):
                frame=super().observe()
                if len(self.commands)%2:
                    frame["png"]=base64.b64encode(image.getvalue()).decode()
                return frame
        wait=choice("wait","loading")
        host=Toggle()
        out=self.task(*([choice("click",x=20,y=10),wait]*3)).run(host)
        self.assertEqual((out["reason"],len(host.commands)),("no_progress",4))
        host=Toggle()
        out=self.task(*([choice("back"),wait]*2),limit=4).run(host)
        self.assertEqual((out["reason"],len(host.commands)),("action_limit",4))

    def test_model_does_not_run_on_private_or_malformed_screens(self):
        host=Surface()
        host.frame["meta"]["public"]=False
        self.assertEqual(self.task().run(host)["reason"],"private")
        self.assertFalse(self.requests)
        host.frame["meta"]["public"]=True
        host.frame["width"]=161
        with self.assertRaises(ValueError):
            self.task().run(host)
        self.assertFalse(self.requests)


class VisualPurchaseTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=m1.Store(Path(tmp.name)/"drive")
        state=self.store.read()
        item=dict(name="角度舵机",query=REQUEST,part="drive",quantity="1 件",detail="待确认",
                  specified="",urls=[],specs=[dict(value="5V供电",basis="design"),
                    dict(value="直插连接",basis="user"),dict(value="9g",basis="assumption")])
        state["purchase"]=dict(revision=0,source_revision=0,platforms=["JD"],batch="a"*32,entry=0,
                               items=[item],receipts=[],notes=[])
        self.store.save(state)
        self.args=dict(revision=0,sheet_id=self.sheet_id(),part="drive",environment="simulation")

    def sheet_id(self):
        return m2_purchase.view(self.store,self.store.read(),{})[1]["id"]

    def task(self,**kw):
        return vision.VisualTask.from_purchase(self.store,**{**self.args,**kw})

    def test_project_task_has_local_identity_and_read_only_result(self):
        original=self.store.path.read_bytes()
        def decide(request,png):
            self.assertEqual(request["requirements"],["工作电压=5 V","直插连接"])
            self.assertEqual(request["query"],"角度舵机 直插连接")
            self.assertNotRegex(request["query"],"5V|9g")
            self.assertNotIn("sheet_id",request)
            return choice("read",variant=VARIANT,quotes=LINES),{}
        task=self.task(decide=decide)
        host=Surface()
        host.frame["meta"]["scope"]=task.scope
        result=task.run(host)
        self.assertEqual(result["status"],"candidate")
        self.assertTrue(result["simulated"])
        self.assertEqual(result["sheet_id"],self.args["sheet_id"])
        self.assertEqual(original,self.store.path.read_bytes())
        self.assertEqual(self.task(environment="JD").run(host)["status"],"stale_scope")

    def test_changed_draft_or_interface_while_deciding_discards_action(self):
        for external in (False,True):
            with self.subTest(external=external):
                def decide(request,png):
                    if external:
                        (self.store.meta/"bindings.json").write_text('{"drive":"new"}')
                    else:
                        state=self.store.read()
                        state["work"]={"layout":{"slots":[]}}
                        self.store.save(state)
                    return choice("click",x=15),{"usage":{"input_tokens":20}}
                task=self.task(decide=decide)
                host=Surface()
                host.frame["meta"]["scope"]=task.scope
                result=task.run(host)
                self.assertEqual(result["status"],"stale_scope")
                self.assertEqual(result["tokens"]["input_tokens"],20)
                self.assertFalse(host.commands)

    def test_desktop_first_pass_is_category_first_for_old_cad_and_unbound_lines(self):
        state=self.store.read()
        record=state["purchase"]
        record["platforms"]=["JD","Taobao"]
        record["items"]=[
            dict(name="Adafruit 2776 弹簧复位电磁推杆",part="coil",quantity="1 套",
                 query="Adafruit 2776 弹簧电磁推杆 1.1A",detail="历史设计参考 ZX-442",specified="",urls=[],
                 specs=[dict(value="工作电压5V",basis="user"),dict(value="1.1A",basis="design"),
                        dict(value="行程3mm",basis="assumption")]),
            dict(name="XY012 安装配件",part="",quantity="1 个",query="旧货号 3096",
                 detail="设计示例，曾用 ZX-442",urls=[])]
        self.store.save(state)
        original=self.store.path.read_bytes()
        for site in ("JD","Taobao"):
            with self.subTest(site=site):
                coil=self.task(sheet_id=self.sheet_id(),part="coil",environment=site)
                self.assertEqual(coil._desktop_queries[0],"弹簧电磁推杆")
                self.assertIn("工作电压=5 V",coil._desktop_criteria["fixed"])
                self.assertIn("额定电流=1.1 A",coil._desktop_criteria["current_design"])
                accessory=self.task(sheet_id=self.sheet_id(),part=None,row_index=1,environment=site)
                self.assertEqual(accessory._desktop_queries[0],"安装配件")
                for task in (coil,accessory):
                    self.assertNotRegex(str(task._desktop_queries),r"2776|3096|Adafruit|ZX-442|XY012|旧货号")
                    self.assertNotRegex(task.goal["query"],r"2776|3096|Adafruit|ZX-442|XY012|旧货号")
                    self.assertLessEqual(len(task._desktop_queries),3)
        self.assertEqual(self.store.path.read_bytes(),original)

    def test_explicit_model_stays_locked_without_broader_fallback(self):
        state=self.store.read()
        state["entries"]=[dict(role="user",text="只找 LX911"),dict(role="assistant",text="收到")]
        state["purchase"].update(entry=1,items=[
            dict(name="电磁推杆",query="电磁推杆 LX911",part="drive",quantity="1 个",
                 detail="用户点名",urls=[],specified="LX911",specs=[])])
        self.store.save(state)
        task=self.task(sheet_id=self.sheet_id(),environment="JD")
        self.assertTrue(task.goal["identity_locked"])
        self.assertEqual(task.goal["locked_identity"],"LX911")
        self.assertEqual(task._desktop_queries,("电磁推杆 LX911",))

    def test_never_start_with_wrong_channel_job_sheet_part_or_ambiguous_row(self):
        for bad in (dict(revision=1),dict(part="motor"),dict(sheet_id="bad"),dict(environment="Taobao")):
            with self.assertRaises(ValueError):
                self.task(**bad)
        state=self.store.read()
        state["purchase_job"]={"status":"running"}
        self.store.save(state)
        with self.assertRaisesRegex(ValueError,"并发"):
            self.task()
        state["purchase_job"]=None
        state["purchase"]["items"]*=2
        self.store.save(state)
        with self.assertRaisesRegex(ValueError,"唯一"):
            self.task(sheet_id=self.sheet_id())

    def test_consumables_pin_an_exact_order_row_without_inventing_a_cad_part(self):
        state=self.store.read()
        item=dict(name="安装线材",query="柔性导线",part="",quantity="1 件",detail="待确认",
                  specified="",urls=[],specs=[])
        state["purchase"]["items"].extend([item,dict(item)])
        self.store.save(state)
        def by_row(n,part=None):
            return self.task(sheet_id=self.sheet_id(),part=part,row_index=n)
        first,second=by_row(1),by_row(2)
        self.assertNotEqual(first.scope,second.scope)
        self.assertEqual(first._source["line"],2)
        self.assertIsNone(first._source["part"])
        self.assertEqual(first.goal["query"],"安装线材")
        self.assertEqual(self.store.read()["purchase"]["items"][1]["query"],"柔性导线")
        for bad in (0,-1,3,True,1.0,"1"):
            with self.assertRaises(ValueError):
                by_row(bad)
        with self.assertRaises(ValueError):
            by_row(1,"drive")
        state=self.store.read()
        state["purchase"]["items"][1]["query"]="跳线"
        self.store.save(state)
        self.assertEqual(first.run(Surface())["status"],"stale_scope")

    def test_moving_space_is_not_a_hard_requirement(self):
        state=self.store.read()
        record=state["purchase"]
        record["items"][0]["specs"].extend(dict(value=v,basis="design") for v in
            ("暂定长度24mm","建议厚度12mm","实测长度 12mm","验证码 2134","机身厚度不超过14mm"))
        state["work"]=dict(revision=0,order_id=record["batch"],layout={"slots":[]})
        self.store.save(state)
        goal=self.task(sheet_id=self.sheet_id()).goal
        self.assertEqual(goal["requirements"],["工作电压=5 V","直插连接"])
        self.assertEqual(goal["check_only"],["厚度≤14 mm"])
        self.assertNotIn("2134",str(goal))
