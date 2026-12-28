"""Offline contract between a bill, its marketplace query and visual review."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from zhizao import m1, m2_fit, m2_market_terms, m2_purchase, m2_sourcing, m2_study
from zhizao.m2_visual_agent import VisualTask


def part(*specs, name="微型电机", specified=""):
    return dict(name=name, part="drive", quantity="1件", detail="", specified=specified, urls=[],
                specs=[dict(value=v,basis="design") for v in specs],
                query=" ".join([name,*specs,specified]).strip())


class SearchVocabulary(TestCase):
    def test_first_search_ignores_reference_choice_across_categories_and_versions(self):
        values=dict(items=[],design={},requests=["按用途选型"],checks=[],interfaces={})
        for name,expected in (("弹簧复位电磁推杆","弹簧电磁推杆"),("压电泵","压电泵"),
                              ("微控制器裸板","单片机 开发板"),("双轴步进电机","双轴步进电机")):
            row=part("1.1A","5V","行程3mm","ZX-9931B",name=name)
            row.update(query=name+" ForeignMaker ZX-9931B 1.1A 5V 行程3mm",detail="取自旧技术参考商品")
            original=deepcopy(row)
            for new_order in (True,False):
                with self.subTest(name=name,new_order=new_order):
                    public,ctx=m2_sourcing.search_plan(row,values,{},new_order=new_order)
                    self.assertEqual(public,expected)
                    self.assertEqual(ctx["public_need"]["specs"],row["specs"][:-1])
                    routes=m2_market_terms.desktop_queries(row,public,ctx)
                    self.assertEqual(routes[0],expected)
                    self.assertNotRegex(str(routes),"ForeignMaker|ZX-9931B|1.1A|行程3mm")
                    self.assertEqual(row,original)

    def test_review_cannot_read_a_previous_model_as_a_selection_instruction(self):
        item=part("工作电压5V","ZX-9931B",name="Adafruit 2776 弹簧电磁推杆")
        item.update(detail="自备Adafruit 2776，参照旧款 ZX-9931B；保持通风。")
        values=dict(items=[item],design={},requests=["换平台查通用件"],checks=[],interfaces={})
        original=deepcopy(item)
        query,ctx=m2_sourcing.search_plan(item,values,{})
        capture=m2_study.Capture(dict(revision=2),item,context=ctx,search_query=query)
        self.assertEqual(capture.need["name"],"弹簧电磁推杆")
        self.assertEqual(capture.need["detail"],"保持通风")
        self.assertEqual(capture.need["specs"],item["specs"][:1])
        self.assertNotRegex(str(capture.need),r"Adafruit|2776|ZX-9931B")
        self.assertEqual(capture.scope["binding"],m2_study.binding(original))
        self.assertEqual(item,original)

    def test_legacy_names_and_unknown_models_cannot_seed_a_second_search(self):
        for name,expected in (("Adafruit 2776 弹簧电磁推杆","弹簧电磁推杆"),
                              ("Pico 主控板","主控板"),("NewMaker QZ-X190 直流电机 12V","直流电机"),
                              ("A000005 开发板","开发板"),("SUS304 M3x12 螺钉","SUS304 M3x12 螺钉"),
                              ("NEMA17步进电机","NEMA17步进电机"),("USB-C 数据线","USB-C 数据线")):
            with self.subTest(name=name):
                self.assertEqual(m2_market_terms.safe_category(name),expected)
        with self.assertRaises(ValueError):
            m2_market_terms.safe_category("Adafruit #2776")
        self.assertEqual(list(m2_market_terms.model_tokens("500 mA 1500 rpm 200 mm 200 g 500 Hz")),[])

    def test_free_text_bill_keeps_original_receipts_but_checks_lock_provenance(self):
        row=part(name="直流电机")
        row.pop("specs")
        row["query"]="ForeignMaker ZX-9931B 24V 电机"
        for specified,expected in (("","直流电机"),("ZX-9931B","")):
            row["specified"]=specified
            original=deepcopy(row)
            with TemporaryDirectory() as td:
                store=m1.Store(Path(td)/"fixture")
                state=store.read()
                state["purchase"]=dict(revision=0,source_revision=0,batch="b"*32,items=[row],
                                       platforms=["JD"],entry=0,notes=[],receipts=[])
                view=m2_purchase.view(store,state,{})[1]["items"][0]
                self.assertEqual(view["next_query"],expected)
                self.assertEqual(view["query"],original["query"])
                self.assertEqual(row,original)
        values=dict(items=[row],design={},requests=["只搜 ZX-9931B"],checks=[],interfaces={})
        self.assertEqual(m2_sourcing.search_plan(row,values,{})[0],"直流电机 ZX-9931B")

    def test_secondary_rating_requires_a_unique_hard_supply(self):
        item=part("12V",name="直流电机")
        rule=dict(hard=True,key="voltage",op="=",value=12,unit="V")
        for rules,expected in (([rule],("直流电机","直流电机 12V")),
                               ([dict(rule,hard=False)],("直流电机",)),
                               ([rule,dict(rule,value=5)],("直流电机",))):
            self.assertEqual(m2_market_terms.desktop_queries(item,"直流电机",dict(requirements=rules)),expected)

    def test_panel_thread_requires_both_an_explicit_spec_and_a_matching_drawing(self):
        from unittest.mock import patch
        item=part("M12×1螺纹",name="常开瞬时按钮")
        item["specs"].append({"basis":"user","value":"蓝色"})
        approved="常开瞬时按钮 蓝色"
        fits=[dict(peer="cover",shaft_mm=12,hole_mm=12.4)]
        ctx=dict(interface=dict(kind="drawing",fits=fits),installation=dict(slot=dict(mount="cover")))
        broad=m2_market_terms.discovery_queries(item,approved)
        query=m2_market_terms.desktop_queries
        with patch("zhizao.m2_panel_fit.reference",return_value={"barrel":12,"cutout":12.4}):
            self.assertEqual(query(item,approved,ctx),(approved+" 12mm",*broad))
            self.assertEqual(query(dict(item,specified="锁定"),approved,ctx),(approved,))
            self.assertEqual(query(item,approved,{}),broad)
            for spec in (dict(value="M12×1螺纹",basis="assumption"),dict(value="M10螺纹",basis="design")):
                self.assertEqual(query(dict(item,specs=[spec,item["specs"][1]]),approved,ctx),broad)
            fits[0]["hole_mm"]=12.6
            self.assertEqual(query(item,approved,ctx),broad)

    def test_legacy_software_choice_is_not_a_marketplace_identity(self):
        item=part("MicroPython","3.3V",name="微控制器开发板")
        item["detail"]="拟参考某型号，与选型无关"
        approved=item["query"]
        routes=m2_market_terms.discovery_queries(item,approved)
        self.assertEqual(routes[:2],("单片机 开发板","微控制器开发板"))
        self.assertNotIn(approved,routes)
        self.assertNotRegex(" ".join(routes),"MicroPython|3[.]3V")
        self.assertNotIn(item["detail"],str(routes))
        self.assertEqual(m2_market_terms.discovery_queries(dict(item,specified="已指定"),approved),(approved,))
        self.assertEqual(m2_market_terms.discovery_queries(item,"其他已审批检索词"),("其他已审批检索词",))
        item["specs"][0]["basis"]="user"
        self.assertIn("MicroPython",m2_market_terms.discovery_queries(item,approved)[0])

    def test_software_and_pin_choices_stay_local_even_for_empty_or_stock_looking_rows(self):
        for name in ("单片机开发板","带排针的控制板","输出模块"):
            for words in ((),("引脚GPIO15","支持MicroPython","工作电压5V","PWM")):
                with self.subTest(name=name,words=words):
                    row=part(*words,name=name)
                    design=dict(systems=dict(components=[dict(role="controller",part="drive",logic_v=3.3,v=5)],
                                             control=dict(controller="drive",outputs=[dict(part="motor",kind="servo")])))
                    values=dict(items=[row],design=design,requests=["按用途选型"],checks=[],interfaces={})
                    original=deepcopy(row)
                    for rebuild in (True,False):
                        first,ctx=m2_sourcing.search_plan(row,values,{},new_order=not rebuild,rebuild=rebuild)
                        routes=m2_market_terms.desktop_queries(dict(row,query=first),first,ctx)
                        self.assertNotRegex(" ".join((first,*routes)),"3[.]3V|5V|GPIO|MicroPython|PWM")
                        self.assertIn("logic_voltage",{r["key"] for r in ctx["requirements"]})
                        self.assertIn("micropython",{r["key"] for r in ctx["requirements"]})
                        self.assertEqual(row,original)

    def test_specific_board_requirements_are_not_approximated_by_substrings(self):
        row=part("GPIO1","5V","MicroPython",name="控制板")
        row["specs"].extend([dict(basis="user",value="GPIO15"),dict(basis="user",value="15V")])
        approved="控制板 GPIO1 5V MicroPython GPIO15 15V"
        self.assertEqual(m2_market_terms.discovery_queries(row,approved)[0],"控制板 GPIO15 15V")
        ctx=dict(requirements=[dict(hard=True,basis="design",key="voltage",op="=",value=5,unit="V")])
        self.assertEqual(m2_market_terms.desktop_queries(row,"控制板",ctx),("控制板",))
        ctx["requirements"][0].update(basis="user",value=15)
        self.assertEqual(m2_market_terms.desktop_queries(row,"控制板",ctx),("控制板","控制板 15V"))
        self.assertEqual(m2_market_terms.desktop_queries(dict(row,specified="用户指定"),approved,ctx),(approved,))

    def test_program_keywords_do_not_remove_product_categories_or_other_confirmed_ratings(self):
        for name in ("PWM调速器","GPIO扩展板","USB-C 数据线","逻辑电平转换模块"):
            row=part(name=name)
            self.assertEqual(m2_market_terms.desktop_queries(row,name,{}),(name,))
        row=part("12V",name="直流电机")
        rating=dict(hard=True,basis="design",key="voltage",op="=",value=12,unit="V")
        self.assertIn("直流电机 12V",m2_market_terms.desktop_queries(row,"直流电机",dict(requirements=[rating])))
        rating["recheck_after_change"]=True
        self.assertEqual(m2_market_terms.desktop_queries(row,"直流电机",dict(requirements=[rating])),("直流电机",))

    def test_embedded_legacy_pin_is_not_a_category_but_stock_terms_remain(self):
        for category in ("GPIO15 开发板","支持MicroPython的单片机开发板","控制板 逻辑电平3.3V"):
            row=part(name=category)
            routes=m2_market_terms.desktop_queries(row,category,{})
            self.assertNotRegex(" ".join(routes),r"GPIO|MicroPython|逻辑电平|3[.]3V")
            self.assertIn("板",routes[0])
            self.assertEqual(row["name"],category)
        cable=part("USB-C","1m",name="开发板数据线")
        self.assertEqual(m2_market_terms.desktop_queries(cable,cable["query"],{})[0],cable["query"])

    def test_desktop_constraints_do_not_turn_a_design_choice_into_a_user_lock(self):
        item=part("支持MicroPython","3.3V GPIO","工作电压5V",name="微控制器开发板")
        item["specs"][2]["basis"]="user"
        with TemporaryDirectory() as td:
            store=m1.Store(Path(td)/"fixture")
            state=store.read()
            state["purchase"]=dict(revision=0,source_revision=0,batch="b"*32,items=[item],
                                   platforms=["JD"],entry=0,notes=[],receipts=[])
            store.save(state)
            sheet=m2_purchase.view(store,state,{})[1]
            task=VisualTask.from_purchase(store,revision=0,sheet_id=sheet["id"],environment="JD",part="drive")
            self.assertIn("支持MicroPython",task._desktop_criteria["current_design"])
            self.assertIn("工作电压=5 V",task._desktop_criteria["fixed"])
            self.assertIn("逻辑电平=3.3 V",task._desktop_criteria["current_design"])
            self.assertEqual(set(task.goal["requirements"]),
                             {label for labels in task._desktop_criteria.values() for label in labels})

    def test_new_order_uses_only_user_ratings_and_preserves_legacy_receipt_scope(self):
        values=dict(items=[],design={},requests=[],checks=[],interfaces={})
        row=part("MicroPython","3.3V",name="微控制器开发板")
        historical=m2_sourcing.search_plan(row,values,{})[0]
        first,context=m2_sourcing.search_plan(row,values,{},new_order=True)
        self.assertEqual(first,"单片机 开发板")
        self.assertEqual(context["public_need"]["specs"],row["specs"])
        self.assertEqual(historical,first)
        self.assertEqual(row["query"],"微控制器开发板 MicroPython 3.3V")
        self.assertEqual(m2_sourcing.search_plan(dict(row,query=first),values,{})[0],first)
        row=part("5V","支持3.3V PWM控制",name="微型位置舵机")
        row["specs"][0]["basis"]="user"
        first=m2_sourcing.search_plan(row,values,{},new_order=True)[0]
        self.assertEqual(first,"微型位置舵机 5V")
        self.assertIn("5V",m2_market_terms.discovery_queries(row,row["query"])[0])

    def test_bill_without_layout_uses_same_plan_and_keeps_the_row(self):
        item=part("5V供电","外形不超过30×20×20mm","峰值电流1.5A以内")
        with TemporaryDirectory() as td:
            store=m1.Store(Path(td)/"fixture")
            state=store.read()
            record=state["purchase"]=dict(revision=0,source_revision=0,batch="b"*32,items=[item],
                                            platforms=["JD"],entry=0,notes=[],receipts=[])
            store.save(state)
            frozen=store.path.read_bytes()
            original=deepcopy(item)
            view=m2_purchase.view(store,state,{})[1]
            inputs=m2_fit.project_inputs(store,state,{},record)
            query,ctx=m2_sourcing.search_plan(item,inputs,{})
            self.assertEqual(query,"微型电机")
            self.assertEqual(ctx["public_need"]["query"],query)
            self.assertEqual(ctx["public_need"]["specs"],item["specs"])
            row=view["items"][0]
            self.assertEqual(row["next_query"],query)
            self.assertEqual(row["query"],original["query"])
            task=VisualTask.from_purchase(store,revision=0,sheet_id=view["id"],environment="JD",
                                          part="drive",decide=lambda *_:self.fail("offline"))
            self.assertEqual(task.goal["query"],query)
            self.assertIn("工作电压=5 V",task.goal["requirements"])
            self.assertTrue(any("1.5" in s for s in task.goal["requirements"]))
            self.assertEqual(item,original)
            self.assertEqual(store.path.read_bytes(),frozen)

    def test_short_and_standard_terms_survive(self):
        for row in (part("M3×8","内六角",name="圆柱头螺钉"),part("外径2.6mm","长度10mm",name="自攻螺钉"),
                    part("24AWG","红黑",name="双芯线"),part("5V","2.4A","USB-A",name="USB电源适配器")):
            with self.subTest(query=row["query"]):
                self.assertEqual(m2_market_terms.compact(row,{},row["query"]),row["query"])

    def test_separate_bound_and_signal_from_supply(self):
        row=part("12 V供电","兼容3.3 V PWM信号","外形 不超过 30×20×20 mm","峰值电流 1.5 A 以内")
        self.assertEqual(m2_market_terms.compact(row,{},row["query"]),"微型电机 12V")

    def test_only_unique_supported_ratings(self):
        rule=dict(hard=True,key="output_voltage",op="=",value=5,unit="V")
        current=dict(hard=True,key="output_current",op=">=",value=2.4,unit="A")
        row=part("固定5V输出","单口持续电流至少2.4A","USB-A输出",name="USB电源适配器")
        ctx=dict(requirements=[rule,current])
        self.assertEqual(m2_market_terms.compact(row,ctx,row["query"]),"USB电源适配器 5V 2.4A USB-A")
        for invalid in ([current,dict(current,value=3)],[dict(current,unit="V")],[dict(current,op="<=")],
                        [dict(current,hard=False)]):
            ctx["requirements"]=[rule,*invalid]
            self.assertEqual(m2_market_terms.compact(row,ctx,row["query"]),"USB电源适配器 5V USB-A")

    def test_oversized_bill_preserves_explicit_identity_and_local_checks(self):
        row=part("12V供电","含传动轴在内外形不超过34×14×33mm","启动电流不超过2A",
                 "含带线端子在内外形不超过36×14×42mm","兼容3.3V控制信号",
                 "含安装支座在内外形不超过54×20×46mm",specified="OtherMaker #81234")
        self.assertGreater(len(row["query"]),96)
        work=dict(requests=["只找 OtherMaker #81234"])
        checked=m2_sourcing.need(row,work)
        self.assertEqual(checked["query"],"微型电机 12V OtherMaker #81234")
        self.assertEqual(checked["specs"],row["specs"])
        with self.assertRaises(ValueError):
            m2_sourcing.need(row,dict(requests=["买电机"]))

    def test_assumed_model_does_not_return_when_query_shortens(self):
        row=part("12V供电","兼容控制信号","含安装脚外形不超过36×14×42mm")
        row["specs"].append(dict(value="LX909",basis="assumption"))
        approved=m2_sourcing.need(row,dict(requests=["找电机"]))
        self.assertEqual(approved["specs"],row["specs"])
        self.assertEqual(m2_market_terms.compact(approved,{},approved["query"]),"微型电机 12V")
