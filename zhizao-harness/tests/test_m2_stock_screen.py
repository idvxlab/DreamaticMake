"""Offline replay of direct-purchase head limits and the selected variant's own parameters."""
from copy import deepcopy
from unittest import TestCase

from zhizao import m2_fit, m2_processing, m2_requirements, m2_sourcing, m2_visible_section
from zhizao.m2_visual_assessment import assess


def fixture(*, machined=False):
    # Reproduce line 17 of the small-head design, with a separate line 10 for the larger head.
    name="小头塑料自攻螺钉"
    specs=["直径2.6mm","头下长度8mm","头径3.5至3.6mm","头高不超过1.6mm","十字平底小头"]
    detail=("A1、A2仅用于舵机上下安装耳。选原厂成形的十字平底小头、短尖或钝尾成品，按PH0手动批头试配。"
            "头径上限用于承面复核，下限用于保证覆盖2.9mm耳孔。头下计长，核实有效牙长和2.1mm打印底孔配合。"
            "不得用沉头、原4.4mm大头、临时垫片或自行磨削替代。离线设计选型，未核实现货。")
    if machined:
        name="塑料自攻螺钉毛坯"
        specs=specs[:2]+["毛坯头径4.4mm","毛坯头高1.6mm","加工后头径3.5至3.6mm","加工后头高1.6mm"]
        detail="加工后逐件实测成品头径3.5至3.6mm，并检查余下槽深。"
    item=dict(name=name,quantity="2颗",query=" ".join([name,*specs]),part="",detail=detail,urls=[],
              specs=[dict(value=x,basis="design") for x in specs],specified="")
    items=[dict(name=f"附件{n}",part="",quantity="1套",detail="",specs=[],urls=[],specified="",query=f"附件{n}")
           for n in range(1,17)]+[item]
    items[9].update(name="塑料自攻螺钉",query="塑料自攻螺钉",specs=[dict(value="头径4.4mm",basis="design")])
    hardware=dict(mate=23,head="servo",kind="self_tap",line=17,name=name,diameter_mm=2.6,length_mm=8,
                  head_diameter_mm=3.6,head_height_mm=1.6,min_engagement_mm=3.9,
                  head_tool="PH0细长十字手动螺丝刀，杆径≤4.6mm，伸出≥60mm，按成品槽型试配",
                  note="A1下耳、A2上耳仅用第17行两颗原厂成形平底小头成品，头径3.5至3.6mm，头高不超过1.6mm，按上限检查。"
                       if not machined else detail)
    other=dict(name=items[9]["name"],line=10,kind="self_tap",diameter_mm=2.6,length_mm=8,
               head_diameter_mm=4.4,head_height_mm=1.6)
    design=dict(layout={"slots":[]},systems=dict(fasteners=[other,hardware]))
    return item,dict(items=items,design=design,requests=[],checks=[],interfaces={})


def replay(ctx,diameter,height):
    variant="窄头 A"
    other="普通 B"
    table=dict(link="https://item.jd.com/7654231.html",title="多规格紧固件 "+variant,
               options=[variant,other],selected=variant,
               sections=[dict(heading=other,lines=["头径：4.4mm","头高：1.8mm"]),
                         dict(heading=variant,lines=[f"头径：{diameter}mm",f"头高：{height}mm",
                                                     "螺纹公称直径：2.6mm","头下长度：8mm","螺纹类型：自攻牙"])])
    return assess(m2_visible_section.extract(table,variant,"JD"),ctx)


class DirectStockScreen(TestCase):
    def test_query_is_short_and_the_hard_limits_survive_rebuilding_the_context(self):
        item,values=fixture()
        before=deepcopy((item,values))
        built=m2_requirements.build(item,**values)
        context=m2_fit.context(item,values)
        query,planned=m2_sourcing.search_plan(item,values,dict(requests=["离线核对紧固件"]))
        self.assertEqual(query,"小头塑料自攻螺钉 外径2.6mm 长度8mm")
        self.assertEqual(planned["public_need"],dict(query=query,specs=item["specs"]))
        self.assertFalse(m2_processing.note(item))
        for ctx in (built,context,planned):
            self.assertFalse(ctx.get("processing"))
            self.assertFalse(ctx.get("finish_head"))
            self.assertEqual(set(ctx["stock_limits"]),{"head_diameter","head_height"})
            dims=[(r["key"],r["op"],r["value"]) for r in ctx["requirements"] if r["hard"] and r["unit"]=="mm"]
            self.assertCountEqual(dims,[("diameter","=",2.6),("length","=",8),
                                       ("head_diameter",">=",3.5),("head_diameter","<=",3.6),
                                       ("head_height","<=",1.6)])
            self.assertTrue({"十字平底小头","自攻螺纹"}<={r["label"] for r in ctx["requirements"] if r["hard"]})
        self.assertEqual((item,values),before)

    def test_endpoints_and_interior_values_support_both_limits_without_authorizing_a_purchase(self):
        item,values=fixture()
        _,ctx=m2_sourcing.search_plan(item,values,{})
        head=[r for r in ctx["requirements"] if r["key"] in ("head_diameter","head_height")]
        self.assertEqual(len(head),3)
        for diameter,height in ((3.5,1.6),(3.55,1.5),(3.6,1.6)):
            with self.subTest(diameter=diameter,height=height):
                facts=[dict(key=key,value=value,unit="mm",authoritative=True,source="同款图纸")
                       for key,value in (("head_diameter",diameter),("head_height",height))]
                self.assertEqual([m2_fit._check(r,facts)["status"] for r in head],["pass"]*3)
                result=replay(ctx,diameter,height)
                self.assertEqual(result["status"],"blocked")
                checks=[c for c in result["checks"] if c["key"] in ("head_diameter","head_height")]
                self.assertCountEqual([c["label"] for c in checks],[r["label"] for r in head])
                for c in checks:
                    self.assertEqual(c["status"],"unknown")
                    self.assertIn("仅有商家声明",c["evidence"])
                    self.assertIn("窄头 A",c["source"])
                    self.assertEqual(c["quotes"],[f"头径：{diameter}mm" if c["key"]=="head_diameter" else f"头高：{height}mm"])

    def test_each_incompatible_value_identifies_its_own_limit_and_difference(self):
        item,values=fixture()
        _,ctx=m2_sourcing.search_plan(item,values,{})
        for d,h,label,difference in ((3.4,1.6,"头部直径≥3.5 mm","偏小 0.1 mm"),
                                     (4.0,1.6,"头部直径≤3.6 mm","偏大 0.4 mm"),
                                     (3.55,1.7,"头部高度≤1.6 mm","偏大 0.1 mm")):
            with self.subTest(diameter=d,height=h):
                result=replay(ctx,d,h)
                self.assertEqual(result["status"],"mismatch")
                failed=[c for c in result["checks"] if c["status"]=="fail"]
                self.assertEqual([c["label"] for c in failed],[label])
                self.assertIn(difference,result["summary"])
                self.assertIn("窄头 A",failed[0]["source"])

    def test_an_identical_finished_range_on_a_machined_item_does_not_screen_the_blank(self):
        direct,values=fixture()
        _,stock=m2_sourcing.search_plan(direct,values,{})
        item,values=fixture(machined=True)
        query,blank=m2_sourcing.search_plan(item,values,{})
        self.assertTrue(blank["processing"])
        self.assertFalse(blank.get("stock_limits"))
        self.assertEqual((blank["finish_head"]["min_mm"],blank["finish_head"]["max_mm"]),(3.5,3.6))
        self.assertEqual(blank["public_need"]["specs"],item["specs"][:4])
        self.assertNotRegex(query,r"加工后|成品|3\.5|3\.6")
        self.assertEqual([(r["op"],r["value"]) for r in blank["requirements"]
                          if r["key"]=="head_diameter" and r["hard"]],[("=",4.4)])
        for d,direct_status,blank_status in ((3.55,"blocked","mismatch"),(4.4,"mismatch","blocked")):
            with self.subTest(diameter=d):
                self.assertEqual(replay(stock,d,1.6)["status"],direct_status)
                result=replay(blank,d,1.6)
                self.assertEqual(result["status"],blank_status)
                self.assertIn("采购毛坯","".join(result["notes"]))
