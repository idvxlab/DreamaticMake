"""Cross-check purchase criteria against the installed design, independently of seller text."""
from copy import deepcopy
import unittest

from zhizao import m2_fit as fit, m2_sourcing as sourcing

URL="https://item.taobao.com/item.htm?id=314"
ITEM=dict(part="module",name="驱动模块",quantity="1 件",detail="宽度不超过20mm，必须免焊",query="驱动模块",
          specs=[{"basis":"user","value":"免焊"}],specified="")
SLOT=dict(part="module",size=[40,20,12])
CHOSEN="带端子"
MEASURED=dict(kind="operator",source="操作者实测",version="2"*64,binding="pin",
              facts=dict(product_url=URL,variant=CHOSEN,width_mm=19,solderless=True))


def inputs(item,component=None,**overrides):
    design=dict(parts=[dict(id="module",rotation=[0,0,90])],layout=dict(slots=[SLOT]),
                systems=dict(components=[dict(component,part=item["part"])] if component else []))
    return dict(dict(items=[item],design=design,checks=[],requests=["只用淘宝"],
                     interfaces={},readback={"parts":{"module":dict(local_size=[36,19,10],size=[19,36,10])}}),**overrides)


def compare(ctx):
    choice=dict(url=URL,title="免焊 宽19mm",detail=dict(selected=CHOSEN,options=["裸板",CHOSEN],
                verdict="candidate",unknown=[],fields=[],version="3"*64,selection=None))
    study=fit.review(dict(choices=[choice],stage="read",revision=2),ctx)
    return study,study["choices"][0]["review"]


def rules(ctx):
    return {(r["key"],r["op"],r["value"]) for r in ctx["requirements"] if r["hard"]}


class DesignScope(unittest.TestCase):
    def test_signal_logic_is_not_a_second_supply_and_no_solder_is_preserved(self):
        for role,note in (("controller","确认VSYS可接5V、GPIO为3.3V"),
                          ("actuator","核对安装耳、臂长和3.3V控制兼容性")):
            item=dict(ITEM,detail=note,query="通用模块",specs=[])
            data=inputs(item,dict(role=role,min_v=4.8,max_v=6,logic_v=3.3))
            systems=data["design"]["systems"]
            systems["solder"]=False
            systems["components"].append(dict(part="psu",role="supply",v=5))
            systems["wires"]=[["psu.pos","module.pos"],["module.neg","psu.neg"]]
            q,ctx=sourcing.search_plan(item,data,{})
            self.assertEqual({r for r in rules(ctx) if r[1]},{("voltage","=",5),("logic_voltage","=",3.3)})
            self.assertIn(("solderless","","免焊连接"),rules(ctx))
            # Both levels stay in review. A seller need not put the design's
            # logic threshold in a searchable title.
            self.assertEqual(q,"驱动模块")
            self.assertEqual(ctx["public_need"]["query"],q)

    def test_approximate_length_does_not_weaken_independent_current_limit(self):
        item=dict(ITEM,part="",name="跳线",detail="每根约150mm、额定至少0.5A",specs=[])
        self.assertEqual(rules(fit.context(item,inputs(item))),{("current",">=",0.5)})
        item.update(detail="电源触点额定至少2A")
        self.assertEqual(rules(fit.context(item,inputs(item))),{("contact_current",">=",2)})

    def test_public_search_does_not_replay_wiring_prohibitions_or_provisional_size(self):
        item=dict(ITEM,name="主控开发板",detail="不将外电接入3V3，支持3.3V PWM信号",
                  query="主控开发板 3V 板宽19mm",specs=[dict(basis="design",value="5V供电，禁止接入3V3"),
                  dict(basis="assumption",value="板宽19mm")])
        data=inputs(item,dict(role="controller",v=5,logic_v=3.3))
        data["design"]["systems"]["control"]=dict(controller="module",outputs=[dict(part="motor",kind="servo")])
        original=deepcopy(item)
        query,ctx=sourcing.search_plan(item,data,{})
        self.assertEqual(item,original)
        self.assertEqual(query,ctx["public_need"]["query"])
        self.assertEqual(query,"单片机 开发板")
        self.assertNotRegex(query,"3V3|禁止|19mm")
        self.assertEqual({r for r in rules(ctx) if r[1]}, {("voltage","=",5),("logic_voltage","=",3.3)})
        self.assertIn("micropython",{r[0] for r in rules(ctx)})
        self.assertNotIn("installation",ctx["public_need"])

    def test_supply_is_not_its_load_or_an_installed_board(self):
        item=dict(ITEM,part="psu",name="外置电源",detail="额定输出至少2A，峰值负载估算1.45A，输入电压220V",specs=[])
        query,ctx=sourcing.search_plan(item,inputs(item,dict(role="supply",v=5,a=2)),{})
        self.assertNotIn("1.45",query)
        self.assertFalse(fit._requires_space(ctx))
        self.assertEqual(rules(ctx),{("input_voltage","=",220),("output_voltage","=",5),("output_current",">=",2)})

    def test_capacitor_rail_and_rating_are_distinct_and_units_convert(self):
        item=dict(ITEM,part="cap",name="电解电容",detail="正接5V电源侧",specs=[])
        ctx=fit.context(item,inputs(item,dict(role="polarized_capacitor",v=5,capacitance_uf=470,max_v=10)))
        self.assertEqual(rules(ctx),{("capacitance","=",470),("withstand_voltage",">=",10)})
        ctx["has_design"]=False
        ctx["interface"]=dict(MEASURED,facts=dict(product_url=URL,variant=CHOSEN,capacitance_nf=470000,withstand_voltage_v=16))
        self.assertTrue(compare(ctx)[0]["verified"])
        ctx["interface"]["facts"]["withstand_voltage_v"]=6.3
        self.assertEqual(compare(ctx)[1]["status"],"mismatch")

    def test_fastener_does_not_inherit_the_counterbore_drill_or_a_different_line(self):
        item=dict(ITEM,name="自攻螺钉",part="",detail="沉孔直径6mm，底孔直径2mm，螺柱高度12mm",specs=[],line=2)
        data=inputs(item)
        data["design"]["systems"]["fasteners"]=[dict(name=item["name"],line=1,kind="self_tap",
            diameter_mm=2.6,length_mm=8,head_diameter_mm=4.4,head_height_mm=1.6)]
        q,ctx=sourcing.search_plan(item,data,{})
        self.assertEqual(rules(ctx),{("diameter","=",2.6),("length","=",8),("head_diameter","=",4.4),
                                     ("head_height","=",1.6),("self_tapping","","自攻螺纹")})
        self.assertNotRegex(q,"4.4mm|沉孔|底孔")
        data["items"].insert(0,ITEM)
        self.assertFalse(rules(fit.context(item,data)))

    def test_panel_and_cable_slot_are_not_part_dimensions(self):
        item=dict(ITEM,part="",name="按钮",detail="适配3mm厚面板，常开瞬时型",specs=[])
        self.assertEqual({r for r in rules(fit.context(item,inputs(item))) if r[1]},{("panel_thickness","=",3)})
        item.update(name="扎带",detail="穿过宽度4mm的过线槽，厚度小于2mm")
        self.assertEqual(rules(fit.context(item,inputs(item))),{("thickness","<",2)})

    def test_partial_measurement_keeps_evidence_without_certifying_the_fit(self):
        data=inputs(ITEM,interfaces={"module":deepcopy(MEASURED)})
        report,result=compare(fit.context(ITEM,data))
        self.assertFalse(report["verified"])
        self.assertIn("对应款式含接口的外形长、高",result["gaps"])
        self.assertEqual(result["dimensions"]["width"]["mm"],19)
        data["interfaces"]["module"]["facts"].update(length_mm=36,height_mm=10)
        self.assertTrue(compare(fit.context(ITEM,data))[0]["verified"])
        data["readback"]["parts"]["module"]["local_size"]=[19,36,10]
        report,result=compare(fit.context(ITEM,data))
        self.assertEqual(result["status"],"blocked")
        self.assertTrue(report["review"]["design_followup"]["needs_geometry"])
        self.assertEqual(result["dimensions"]["length"]["mm"],36)
        data["readback"]={}
        self.assertIn("机内件 STEP 尺寸复核",compare(fit.context(ITEM,data))[1]["gaps"])
        data["interfaces"]["module"]["facts"]["variant"]="裸板"
        self.assertNotIn("dimensions",compare(fit.context(ITEM,data))[1])

    def test_holes_must_match_the_passed_pair_on_the_actual_part(self):
        data=inputs(ITEM,interfaces={"module":deepcopy(MEASURED)})
        facts=data["interfaces"]["module"]["facts"]
        facts.update(length_mm=36,height_mm=10)
        data["design"]["mates"]=[dict(kind="hole_pattern",a="module",b="case",axis="z",count=2,diameter_a=3)]
        r=compare(fit.context(ITEM,data))[1]
        self.assertEqual(len(r["installation_gaps"]),2)
        facts.update(hole_diameter_mm=3,pitch_mm=22)
        data["readback"]["parts"]["module"]["cylinders"]=[dict(axis="z",internal=True,diameter=3,center=[0,y,0]) for y in (0,22)]
        self.assertFalse(compare(fit.context(ITEM,data))[0]["verified"])
        data["checks"]=[dict(id="mate/0/hole_pattern/module/case",status="pass")]
        self.assertTrue(compare(fit.context(ITEM,data))[0]["verified"])
        facts["pitch_mm"]=23
        self.assertFalse(compare(fit.context(ITEM,data))[0]["verified"])

    def test_final_workshop_rechecks_actual_step_and_new_requirements(self):
        from datetime import datetime,timezone
        from zhizao import m2_study,m6_workshop
        data=inputs(ITEM,interfaces={"module":deepcopy(MEASURED)})
        data["interfaces"]["module"]["facts"].update(length_mm=36,height_mm=10)
        ctx=fit.context(ITEM,data)
        study,_=compare(ctx)
        study.update(binding=m2_study.binding(ITEM),order="same")
        study["choices"][0]["detail"]["observed_at"]=datetime.now(timezone.utc).isoformat()
        fit.review(study,ctx)
        work=dict(order_id="same",revision=2,source_items=[ITEM],sourcing={sourcing.key(ITEM):dict(study=study)})
        report=dict(design=data["design"],interfaces=data["interfaces"],checks=[],measurements=data["readback"],
                    integration=dict(layout=data["design"]["layout"]))
        def buy():
            return m6_workshop._buy(work,2,report)[0]
        self.assertEqual(buy()["variant"],CHOSEN)
        report["measurements"]["parts"]["module"]["local_size"]=[35,19,10]
        self.assertEqual(buy()["status"],"blocked")
        self.assertIsNone(buy()["variant"])
        report["measurements"]["parts"]["module"]["local_size"]=[36,19,10]
        report["design"]["systems"]["components"]=[dict(part="module",role="controller",v=5)]
        self.assertIn("工作电压=5 V",buy()["gaps"])
        self.assertTrue(study["verified"])
        data["interfaces"]["module"]["version"]="6"*64
        self.assertIn("款式或接口证据版本已变更",buy()["gaps"])
