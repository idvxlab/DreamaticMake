from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zhizao import m2_decision, m2_fit, m2_research, m2_sourcing, m2_resources, m1


def context(item,control):
    return m2_fit.context(item,dict(items=[item],design={"systems":{"control":control}},
                                   checks=[],interfaces={},requests=[]))


class Choice(TestCase):
    def test_information_source_restriction_does_not_disable_an_explicit_build(self):
        from zhizao import m2_purchase
        request="我想做一个小摆牌，请从通用开发板品类出发只查厂家资料，给我可打印的装配和试制包。"
        self.assertFalse(m1.consultation(request))
        self.assertEqual(m2_purchase.scope([request]),[])
        for other in ("只查厂家资料","先只查厂家资料，下一步给我试制包","只查厂家资料，能否给我设计安装位？",
                      "请设计一个夹具，只查厂家资料，先不要建模","只查厂家资料，告诉我怎么设计"):
            self.assertTrue(m1.consultation(other))

    def test_generic_board_queries_include_indexed_families_without_spreading_to_specific_queries(self):
        from zhizao import m2_sources as sources
        def entry(slug,sku,name):
            return (f"{sources.ARDUINO}/hardware/alpha/boards/{slug}/tech-specs.yml",f"Arduino {name} {sku}")
        index=[entry("alpha","A000001","Alpha"),entry("alpha-rev","A000002","Alpha Rev"),
               entry("alpha-shield","A000003","Alpha Shield")]
        for term in ("单片机 开发板","microcontroller board","development board","MCU"):
            hits=sources.discover("Arduino",term,lambda *_:index)
            self.assertEqual([row["catalog_model"] for _,row in hits],["A000001","A000002"])
        for term in ("servo", "development", "Nano", "MCU 12V", "microcontroller board rp2040"):
            self.assertFalse(sources.controller_category(term))
        with patch.object(m2_research,"read",return_value=dict(status="ok",version="a"*64,
                          model="A000002",fields=[dict(label="Width",values=[44])])):
            result=m2_research._inspect(None,[hits[0][1]],1,False)
            self.assertEqual(result["available"],0)
            self.assertNotIn("fields",result["documents"][0])

    def test_controller_runtime_follows_target_and_user_conditions_remain(self):
        item=dict(name="单片机开发板",quantity="1",part="board",specs=[])
        base=dict(controller="board",outputs=[dict(part="arm",kind="servo")])
        for fields in (dict(board="Arduino Nano A000005"),dict(target="arduino_avr_nano")):
            ctx=context(item,dict(base,**fields))
            self.assertEqual([c["key"] for c in ctx["requirements"]],["servo_signal"])
        ctx=context(item,base)
        data=dict(variant="A000005",rows={"支持MicroPython":"否","外形尺寸":"45 × 18 × 12 mm"})
        result=m2_decision.from_rows(ctx,**data)["decision"]
        self.assertEqual(result["status"],"revise")
        self.assertIn("编译",result["next"])
        self.assertEqual(result["stages"]["power"]["status"],"hold")
        item["specs"]=[dict(value="支持MicroPython",basis="user")]
        for board in ("Raspberry Pi Pico","Arduino Nano A000005"):
            ctx=context(item,dict(base,board=board))
            self.assertEqual(m2_decision.from_rows(ctx,**data)["decision"]["status"],"reject")

    def test_known_on_hand_is_not_a_new_sku_search(self):
        row=dict(part="board",name="单片机开发板",quantity="1",specs=[],specified="Arduino Nano A000005")
        request="我有原厂经典 Arduino Nano A000005（焊有排针），不联网采购。"
        work=dict(requests=[request],offline=True)
        self.assertEqual(m2_sourcing.need(row,work)["specified"],row["specified"])
        with self.assertRaises(ValueError):
            m2_sourcing.need(row,dict(work,offline=False))
        for s in ("假设"+request,"比如"+request,request+"请换掉",request.replace("000005","000005B"),
                  "资料上有 Arduino Nano A000005"):
            with self.assertRaises(ValueError):
                m2_sourcing.need(row,dict(work,requests=[s]))

    def test_button_action_color_and_contacts_are_independent(self):
        switch=dict(part="switch",name="按钮",quantity="1",
                    specs=[dict(value=v,basis="user") for v in ("常开自复位","绿色","无源触点")])
        ctx=context(switch,{})
        def check(**rows):
            result=m2_decision.from_rows(ctx,variant="ABC 标准款",rows=rows)["decision"]
            return result["status"],{r["key"]:r["status"] for r in result["constraints"]}
        status,claims=check(开关复位方式="自复位",按钮颜色="绿色")
        self.assertEqual(status,"hold")
        self.assertEqual(claims["spec:绿色"],"merchant")
        self.assertEqual(claims["switch_contact"],"unknown")
        self.assertEqual(claims["dry_contact"],"unknown")
        status,claims=check(触点类型="常开",开关复位方式="自复位",按钮颜色="绿色")
        self.assertEqual(status,"conditional")
        self.assertEqual(claims["switch_contact"],"merchant")
        self.assertEqual(claims["dry_contact"],"unknown")
        self.assertEqual(check(触点形式="常闭",开关复位方式="自复位")[0],"reject")
        self.assertEqual(check(触点形式="NO",开关复位方式="自锁")[0],"reject")
        self.assertEqual(check(触点形式="NO",触点类型="常闭",开关复位方式="自复位")[0],"hold")
        self.assertEqual(check(触点形式="NO",开关复位方式="自复位",按钮颜色="红色")[0],"reject")

    def test_catalogue_leads_and_documents_are_distinct(self):
        leads=[dict(url=f"https://www.pololu.com/product/{n}/specs",publisher="Pololu",title="example 20mm")
               for n in (1,2,3,4)]
        def read(root,url,**kwargs):
            if url==leads[0]["url"]:
                return dict(status="stale",fields=[dict(values=[20])])
            if url==leads[1]["url"]:
                raise OSError()
            return dict(url=url,status="ok",model="Part123",version="a"*64,links=[
                dict(url="https://www.pololu.com/file/0J5/model.step",kind="step",scope="family_candidate")],
                fields=[dict(id="ok",label="width",values=[12],unit="mm"),dict(conflict=True,values=[17])])
        with TemporaryDirectory() as d, patch.object(m2_research.sources,"search_all",return_value=(leads,[])), \
                patch.object(m2_research,"read",side_effect=read) as reader, \
                patch.object(m2_resources,"library",return_value=Path(d)):
            store=m1.Store(Path(d)/"demo")
            work={"revision":0,"requests":["查尺寸"]}
            result=m2_resources.invoke(store,work,"search",dict(query="wheel"))
            self.assertNotIn("documents",result)
            reader.assert_not_called()
            result=m2_resources.invoke(store,work,"search",dict(query="wheel",inspect=3))
            self.assertEqual((result["opened"],result["available"],reader.call_count),(3,1,3))
            ok,*invalid=result["documents"]
            self.assertTrue(ok["models"][0]["reference_only"])
            self.assertEqual([f["values"] for f in ok["fields"]],[[12]])
            self.assertTrue(all("fields" not in d for d in invalid))
            self.assertIn("Part123",m2_sourcing.known_models(work))
            for args in (dict(inspect=True),dict(inspect=11),dict(limit=21)):
                self.assertIn("error",m2_resources.invoke(store,work,"search",dict(query="wheel",**args)))
            work["offline"]=True
            self.assertIn("error",m2_resources.invoke(store,work,"search",dict(query="wheel",inspect=2)))
            self.assertEqual(reader.call_count,3)
