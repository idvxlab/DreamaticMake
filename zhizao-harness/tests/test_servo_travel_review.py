"""Offline procurement checks for the travel of a fitted servo output."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from zhizao import m2_control_fit, m2_fit, m2_mates, m2_study_sources


class ServoTravel(TestCase):
    def setUp(self):
        self.item = dict(part="act",name="位置舵机",query="位置舵机",specs=[],quantity="1只")
        self.channel = dict(part="act",kind="servo",period_ms=1000,joint=0)
        self.joint = dict(parts=["hub","blade"],kind="rotate",axis=[0,0,-1],origin=[4,5,0],
                          range=[-24,40],cycles=3,law="sine",phase=0)
        self.slot = dict(part="hub",mount="act",included_with="act",size=[14,20,4])
        mate = dict(kind="shaft_fit",axis="z",count=1,a="act",b="hub",diameter_a=4,diameter_b=4.1,value=0)
        self.design = dict(parts=[dict(id=p,code="solid") for p in ("act","hub","blade")],mates=[mate],
                           motion=dict(joints=[self.joint],period_s=3),layout=dict(slots=[self.slot]),
                           systems=dict(control=dict(outputs=[self.channel])))
        self.shaft = dict(axis="z",center=[4,5,2],diameter=4,length=4,internal=False)
        self.bore = dict(self.shaft,diameter=4.1,internal=True)
        self.readback = dict(parts=dict(act=dict(cylinders=[self.shaft]),hub=dict(cylinders=[self.bore])))
        self.checks = m2_mates.verify(self.design,self.readback)
        self.checks.append(dict(id="motion/travel",parts=["act","hub","blade"],status="pass"))
        self.values = dict(design=self.design,items=[self.item],readback=self.readback,checks=self.checks,
                           requests=[],interfaces={})
        self.model = "SX-100"
        self.field = dict(name="总摆角",value="10",unit="°",variant=self.model,source="参数表",quote="总摆角 10°")
        self.choice = dict(url="https://item.taobao.com/item.htm?id=1",
                           detail=dict(selected=self.model,options=[self.model],version="choice1",
                                       verdict="candidate",unknown=[],fields=[
                                           dict(name="型号",value=self.model,variant=self.model,source="参数表",
                                                quote="型号 "+self.model),self.field]))

    def ctx(self):
        return m2_fit.context(self.item,self.values)

    def controlled(self):
        self.design["systems"]["control"]["controller"]="board"
        self.design["systems"]["components"]=[dict(part="act",role="actuator",v=5,peak_a=1.2)]
        self.channel.update(low_us=1150,high_us=1850,pin=15,port="PWM")
        self.design["layout"]["slots"].append(dict(part="act",size=[18,32,34],mount="base",role="actuator"))
        return dict(heading="180°",variant="EX-17 180° 定位款",
                    quotes=["信号范围：500usec~2500usec","操作角度：180°±5°","中立位置：1500usec"])

    def test_linear_span_is_a_bench_question_and_never_a_pulse_edit(self):
        evidence=self.controlled()
        for limits,span,estimate,low,high,short in (
            ((1150,1850),[-24,40],63,61.25,64.75,False),
            ((1200,1800),[-30,30],54,52.5,55.5,True),
            ((1200,1800),[30,-30],54,52.5,55.5,True)):
            with self.subTest(span=span):
                self.joint["range"]=span
                self.channel.update(low_us=limits[0],high_us=limits[1])
                before=deepcopy((self.values,evidence))
                review=m2_control_fit.review(evidence,self.ctx())
                self.assertEqual(review["status"],"check")
                row,=[s for s in review["signals"] if s["kind"]=="servo_scale"]
                self.assertEqual((row["target_deg"],row["estimate_deg"],row["low_deg"],row["high_deg"]),
                                 (abs(span[1]-span[0]),estimate,low,high))
                self.assertEqual((row["basis"],row["status"]),("linear_assumption","check"))
                self.assertIn("勿按估算扩大脉宽",review["summary"])
                self.assertEqual("可能达不到目标" in review["summary"],short)
                self.assertEqual((self.values,evidence),before)

    def test_scale_requires_direct_drive_proof_and_unambiguous_same_variant(self):
        evidence=self.controlled()
        ctx=self.ctx()
        def check_no_scale(e,context=ctx):
            review=m2_control_fit.review(e,context) or {}
            self.assertFalse(any(s["kind"]=="servo_scale" for s in review.get("signals",[])))
        for changes in [dict(heading="90°"),dict(variant="EX-17 180° 连续旋转"),
                        dict(quotes=evidence["quotes"][:1]),dict(quotes=evidence["quotes"][1:])]:
            check_no_scale(dict(evidence,**changes))
        for other in ["工作角度：180°","脉宽：800~2100us","类型：连续转动","用途：转速控制","方式：多圈"]:
            check_no_scale(dict(evidence,quotes=evidence["quotes"]+[other]))
        for angle in ["单侧90°","±90°","180°或270°","360°","180°±200°"]:
            check_no_scale(dict(evidence,quotes=[evidence["quotes"][0],"操作角度："+angle]))
        for key in ("checks","measurements"):
            check_no_scale(evidence,dict(ctx,installation={**ctx["installation"],key:None}))
        check_no_scale(evidence,dict(ctx,requirements=[]))
        self.shaft["center"]=[4.5,5,2]
        check_no_scale(evidence,self.ctx())

    def test_frame_or_pulse_conflict_has_priority_over_scale(self):
        evidence=self.controlled()
        for quotes in (evidence["quotes"]+["PWM帧频：300Hz"],["脉宽：1300–1900us","操作角度：180°"]):
            review=m2_control_fit.review(dict(evidence,quotes=quotes),self.ctx())
            self.assertEqual(review["status"],"resize")
            self.assertNotIn("servo_scale",[s["kind"] for s in review["signals"]])

    def assess(self,docs=()):
        return m2_fit._assess(self.choice,self.ctx(),docs,False)

    def travel(self,docs=()):
        check, = [row for row in self.assess(docs)["checks"] if row["key"]=="servo_travel"]
        return check["status"]

    def test_readback_gives_minimum_span_without_locking_the_query(self):
        before = deepcopy(self.values)
        ctx = self.ctx()
        rule, = [r for r in ctx["requirements"] if r["key"]=="servo_travel"]
        self.assertEqual((rule["hard"],rule["op"],rule["value"],rule["unit"]),(True,">=",64,"°"))
        self.assertNotIn("64",m2_fit.query(self.item,ctx))
        self.assertEqual(self.assess()["status"],"mismatch")
        self.assertTrue(m2_fit.needs_alternative([self.choice],ctx))
        self.assertEqual(self.values,before)
        self.joint["range"] = [25,5]
        self.assertIn("20",self.assess()["summary"])
        self.field.update(value="20",quote="总摆角 20°")
        self.assertEqual(self.travel(),"unknown")  # A seller can rule out, never verify.
        self.assertFalse(m2_fit.needs_alternative([self.choice],self.ctx()))

    def test_unqualified_angles_units_and_unselected_variants_do_not_reject(self):
        for change in (dict(name="摆角",quote="摆角 10°"),dict(name="单侧摆角",quote="单侧摆角 10°"),
                       dict(quote="总摆角 ±10°"),dict(quote="总摆角 10°/秒"),dict(quote="每侧总摆角 10°"),
                       dict(quote="总摆角 10°–20°"),dict(quote="总摆角 110°"),dict(quote="总摆角 10°C"),
                       dict(quote="总摆角 10°，另一款 180°"),dict(quote="机械总摆角 10°"),
                       dict(unit="mm"),dict(variant="OTHER"),dict(name="servo_travel"),dict(quote="")):
            with self.subTest(change=change),patch.dict(self.field,change):
                self.assertEqual(self.travel(),"unknown")
                self.assertEqual(self.assess()["status"],"blocked")
        with patch.dict(self.choice["detail"],selection=dict(requested="OTHER")):
            self.assertEqual(self.travel(),"unknown")

    def test_same_variant_document_or_measured_total_only(self):
        self.assertEqual(m2_study_sources.identity(self.choice["detail"]),self.model)
        evidence=dict(label="Total angular travel",values=[64],unit="°",locator="p1",
                      excerpt="Total angular travel: 64 degrees")
        doc=dict(choice_url=self.choice["url"],selected=self.model,model=self.model,
                 choice_version="choice1",matched=True,scope="manufacturer_specification",
                 version="sheet1",fields=[evidence])
        self.assertEqual(self.travel([doc]),"unknown")  # Conflicting merchant and manufacturer.
        self.field["name"]="摆角"
        self.assertEqual(self.travel([doc]),"pass")
        for change in (dict(choice_version="old"),dict(matched=False),dict(selected="OTHER")):
            with self.subTest(change=change),patch.dict(doc,change):
                self.assertEqual(self.travel([doc]),"unknown")
        with patch.dict(evidence,label="Operating angle",excerpt="Operating angle: 64 degrees"):
            self.assertEqual(self.travel([doc]),"unknown")
        self.values["interfaces"]["act"]=dict(kind="operator",version="test1",source="操作者实测",
             facts=dict(product_url=self.choice["url"],variant=self.model,servo_travel_deg=63))
        self.assertEqual(self.travel(),"fail")
        self.values["interfaces"]["act"]["facts"]["servo_travel_deg"]=64
        self.assertEqual(self.travel(),"pass")

    def test_no_implicit_ratio_or_old_geometry(self):
        for record,change in ((self.channel,dict(joint=None)),(self.channel,dict(period_ms=2000)),
                              (self.joint,dict(axis=[1,0,0])),(self.joint,dict(origin=[5,5,0])),
                              (self.joint,dict(parts=["blade"])),(self.joint,dict(gear_ratio=2)),
                              (self.slot,dict(included_with=None)),(self.slot,dict(mount="frame")),
                              (self.bore,dict(center=[4,5,25])),(self.shaft,dict(internal=True)),
                              (self.checks[0],dict(status="fail")),(self.checks[1],dict(status="fail")),
                              (self.values,dict(readback={})),(self.values,dict(checks=[]))):
            with self.subTest(change=change),patch.dict(record,change):
                ctx = self.ctx()
                self.assertFalse(any(r["key"]=="servo_travel" for r in ctx["requirements"]))
                self.assertIn(m2_fit._TRAVEL_GAP,self.assess()["gaps"])
                self.assertEqual(self.assess()["status"],"blocked")
        self.channel.pop("joint")
        self.assertTrue(self.ctx()["drive_target"])
        self.assertTrue(self.ctx()["travel_pending"])

    def test_recheck_rejects_an_old_span_or_an_incomplete_draft(self):
        self.field["name"]="摆角"
        self.values["interfaces"]["act"]=dict(kind="operator",version="measured",source="实测",
            facts=dict(product_url=self.choice["url"],variant=self.model,servo_travel_deg=70,position_control=True))
        study=dict(choices=[self.choice],stage="read",revision=1)
        m2_fit.review(study,self.ctx())
        self.assertTrue(study["verified"])
        self.assertFalse(m2_fit.release_gaps(self.ctx(),study,self.choice))
        self.joint["range"]=[-40,40]
        self.assertTrue(any("80" in gap for gap in m2_fit.release_gaps(self.ctx(),study,self.choice)))
        self.assertEqual(self.assess()["status"],"mismatch")
        report=dict(design=self.design,measurements=self.readback,checks=self.checks)
        work=dict(draft=self.design,ready=True,observations=[report,dict(checks=self.checks)])
        with patch("zhizao.m2_interfaces.resolve",return_value=self.values["interfaces"]):
            ctx=m2_fit.context(self.item,m2_fit.inputs(None,report,work,[self.item]))
        self.assertIn(m2_fit._TRAVEL_GAP,m2_fit.release_gaps(ctx,study,self.choice))
        m2_fit.review(study,ctx)
        self.assertEqual(study["review"]["status"],"blocked")
        self.assertIn("输出轴",study["review"]["next"])
