"""The same local feature must be compared at screening and formal selection."""
from copy import deepcopy
from unittest import TestCase

from zhizao import m2_fit as fit, m2_requirements as req
from zhizao import m2_variant_review as variants, m2_visual_assessment as visual
from test_m2_variant_followup import detail, fresh


ASK=("换成带绝缘底座的兼容控制板，含接口的整个模块按长 62、宽 29、高 18 毫米设计，"
     "62×29 的平底要完整托住，排针朝上。")
BOARD=dict(name="微控制板",part="controller",quantity="1",specs=[
    dict(value=x,basis="user") for x in ("含接口外形62×29×18mm","绝缘底座平底62×29mm","排针朝上")])
SWITCH=dict(name="自复位按钮",part="key",quantity="1",specs=[dict(value="引线长度至少150mm",basis="design")])


def context(item,requests=()):
    pid=item["part"]
    slot=dict(part=pid,role="controller" if pid=="controller" else "input",
              size=[62,29,18] if pid=="controller" else [18,30,18],mount="shell")
    design=dict(parts=[dict(id=pid,name=item["name"])],layout=dict(slots=[slot]))
    return fit.context(item,dict(items=[item],requests=list(requests),design=design,checks=[],interfaces={}))


def grade(ctx,*quotes):
    evidence,merchant=detail(*quotes)
    first=visual.assess(evidence,ctx)
    second=fit.review(fresh(merchant),ctx)["choices"][0]["review"]
    return first,second


class MeasurementScope(TestCase):
    def test_working_section_and_effective_reach_exclude_unsafe_geometry_only(self):
        item=dict(name="检修工具",part="",quantity="1",specs=[dict(value=s,basis="design") for s in
                  ("工作段外径不超过23mm","有效伸入长度至少70mm")])
        ctx=fit.context(item,dict(items=[item],design={},checks=[],interfaces={},requests=[]))
        keys={"working_outer_diameter","effective_reach"}
        self.assertEqual({r["key"] for r in ctx["requirements"] if r["hard"]},keys)
        for result in grade(ctx,"产品长度：120mm","有效伸入长度：35mm","外径：22mm","工作段外径：25mm"):
            self.assertEqual(result["status"],"mismatch")
            self.assertEqual({c["key"] for c in result["checks"] if c["status"]=="fail"},keys)
        for result in grade(ctx,"产品长度：120mm","有效伸入深度：8cm","外径：26mm","伸入段外径：Φ20mm"):
            self.assertEqual(result["status"],"blocked")
            self.assertFalse(any(c["status"]=="fail" for c in result["checks"]))
            self.assertFalse(result.get("dimensions"))
        for result in grade(ctx,"长度：35mm","外径：30mm","手柄外径：30mm","孔深：20mm"):
            self.assertTrue(all(c["status"]=="unknown" and not c["source"] for c in result["checks"]))
        self.assertFalse(req.conflict("总长35mm",ctx["requirements"]))
        self.assertTrue(req.conflict("有效伸入长度35mm",ctx["requirements"]))

    def test_lead_length_cannot_be_checked_against_switch_body(self):
        for value in ("引线长度至少150mm","导线长度不少于15厘米","引线长度至少0.15m"):
            ctx=context(dict(SWITCH,specs=[dict(value=value,basis="design")]))
            hard=[(r["key"],r["op"],r["value"]) for r in ctx["requirements"] if r["hard"]]
            self.assertEqual(hard,[("lead_length",">=",150.)])
            for result in grade(ctx,"整体尺寸(长×宽×高)：18×28×18mm","引线长度：200mm"):
                self.assertEqual(result["status"],"blocked")
                self.assertFalse(any(c["status"]=="fail" for c in result["checks"]))
                self.assertFalse(result.get("dimensions"))
            for result in grade(ctx,"产品长度：200mm","引线长度：10cm"):
                self.assertEqual(result["status"],"mismatch")
                self.assertEqual([c["key"] for c in result["checks"] if c["status"]=="fail"],["lead_length"])
        ev,_=detail("引线长度：0.1m")
        self.assertEqual(variants._observed(ev,ctx,[r for r in ctx["requirements"] if r["hard"]])[1],
                         {"引线长度≥150 mm"})

    def test_omitted_specs_cannot_erase_scoped_user_instruction(self):
        for specs in (BOARD["specs"],[],[dict(value="裸板尺寸51×21×10mm",basis="assumption")]):
            ctx=context(dict(BOARD,specs=specs),[ASK])
            hard={r["key"]:r["value"] for r in ctx["requirements"] if r["hard"]}
            self.assertEqual(hard,dict(length=62,width=29,height=18,base_length=62,base_width=29,headers_up="排针朝上"))
            self.assertFalse(any("平底" in term for term in ctx["terms"]))
        self.assertFalse(any(r["hard"] for r in context(dict(SWITCH,specs=[]),[ASK])["requirements"]))

    def test_board_body_and_footprint_are_not_whole_module_axes(self):
        ctx=context(BOARD)
        self.assertFalse(req.conflict("裸板 板宽21mm",ctx["requirements"]))
        for result in grade(ctx,"板长：51mm","板宽：21mm","板高：10mm","含接口外形：62×29×18mm",
                            "绝缘底座平底：29×62mm","排针朝向：向上"):
            self.assertEqual(result["status"],"blocked")
            self.assertFalse(any(c["status"] in ("pass","fail") for c in result["checks"]))
            self.assertFalse(result.get("dimensions"))
        for result in grade(ctx,"含接口外形(长×宽×高)：62×29×18mm","绝缘底座平底：45×20mm","排针方向：朝下"):
            self.assertEqual(result["status"],"mismatch")
            self.assertEqual({c["key"] for c in result["checks"] if c["status"]=="fail"},
                             {"base_length","base_width","headers_up"})
        for result in grade(ctx,"底面尺寸(宽×长)：29×62毫米","排针朝向：上或下","板长：51mm"):
            self.assertEqual(result["status"],"blocked")

    def test_unordered_whole_box_can_exclude_but_not_assign_axes(self):
        ctx=context(BOARD)
        for result in grade(ctx,"含接口外形：18×62×29mm"):
            self.assertEqual(result["status"],"blocked")
            self.assertFalse(result.get("dimensions"))
        for result in grade(ctx,"含接口外形：18×62×25mm"):
            self.assertEqual(result["status"],"mismatch")
            self.assertEqual([c["key"] for c in result["checks"] if c["status"]=="fail"],["width"])
        for result in grade(ctx,"板体尺寸：51×21×10mm","包装尺寸：120×60×40mm","安装空间：70×45×28mm"):
            self.assertEqual(result["status"],"blocked")
            self.assertFalse(result.get("dimensions"))

    def test_formal_field_keeps_quote_subject_and_variant(self):
        ctx=context(SWITCH)
        f=dict(name="长度",value="100",unit="mm",quote="引线长度：100mm",source="详情表",variant="A")
        choice=dict(detail=dict(selected="A",options=["A","B"],fields=[f,dict(f,variant="B",value="200")]))
        facts,selected=fit._facts(choice,ctx,[])
        self.assertTrue(selected)
        self.assertEqual([(r["key"],r["value"],r["authoritative"]) for r in facts],[("lead_length",100.,False)])
        self.assertFalse(fit._sizes(facts))
        self.assertEqual(fit._assess(choice,ctx,[],False)["status"],"mismatch")

    def test_unverified_measurements_never_change_cad_or_grant_approval(self):
        ctx=context(BOARD)
        choice=dict(url="https://item.jd.com/2024.html",detail=dict(selected="A",options=["A"],version="v1",fields=[]))
        ctx["interface"]=dict(kind="operator",version="rev",source="操作者实测",facts=dict(variant="A",product_url=choice["url"],
            board_length_mm=51,base_length_mm=62,base_width_mm=29,headers_up=True))
        facts,_=fit._facts(choice,ctx,[])
        self.assertEqual(fit._sizes(facts),{})
        result=fit._assess(choice,ctx,[],False)
        self.assertEqual({r["key"] for r in result["checks"] if r["status"]=="pass"},
                         {"base_length","base_width","headers_up"})
        self.assertEqual(result["status"],"blocked")
        old=deepcopy(ctx)
        old["interface"]["facts"]["variant"]="other"
        self.assertFalse(fit._facts(choice,old,[])[0])

    def test_local_requirements_and_unknown_scopes_stay_separate(self):
        self.assertEqual(req.dimension_keys("裸板尺寸51×21×10mm"),
                         {("board_length","=",51),("board_width","=",21),("board_height","=",10)})
        bare=context(dict(BOARD,specs=[dict(value="裸板尺寸51×21×10mm",basis="design")]))
        for result in grade(bare,"板体尺寸(宽×长×高)：21×50×10mm"):
            self.assertEqual([c["key"] for c in result["checks"] if c["status"]=="fail"],["board_length"])
            self.assertFalse(result.get("dimensions"))
        for label in ("机身底座尺寸","底座安装空间","相邻器件底面尺寸","外壳底座平底"):
            ctx=context(dict(BOARD,specs=[dict(value=label+"45×20mm",basis="design")]))
            self.assertFalse(any(r["key"].startswith("base_") for r in ctx["requirements"]))
        ctx=context(BOARD)
        for q in ("平底尺寸：约62×25mm","底面尺寸：62×25mm或62×29mm","排针方向：不确定",
                  "底座安装空间：62×25mm","引线长度：180mm"):
            result=visual.assess(dict(heading="标准款",variant="标准款",quotes=[q]),ctx)
            self.assertEqual(result["status"],"blocked")
