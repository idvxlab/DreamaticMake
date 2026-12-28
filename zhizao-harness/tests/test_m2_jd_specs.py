"""No external UI, model, account, persistent crops or project."""
from dataclasses import replace
import os
from unittest import TestCase
from unittest.mock import patch

import test_desktop_selection as fixture
from desktop_native import Hold
from zhizao import m2_jd_specs as jd


NUMBER="100892351247"
PRODUCT="https://item.jd.com/"+NUMBER+".html"
AREA=(110,222,797,700)
TAB=fixture.row("规格参数",(140,170,235,204),50000,"selected=true")
NEAR=fixture.row("商品评价",(250,170,348,204))
CELLS=(("商品编号",NUMBER),("款式","R8"),("内径","8 mm"))
ANSWER=dict(layout="single_table",number_field="商品编号",number="",
            option_field="款式",option="R8",rows=[dict(field="内径",value="8 mm")])


def table_rows(pairs=CELLS):
    items=[]
    for i,(key,value) in enumerate(pairs):
        y=245+40*i
        items.extend([fixture.row(key,(140,y,235,y+24)),fixture.row(value,(288,y,586,y+24))])
    return items


def observe(pairs=CELLS,*,url=PRODUCT,product=PRODUCT,variant="R8",options=("R6","R8"),rows=None,tab=TAB):
    nodes=[tab,NEAR,*(table_rows(pairs) if rows is None else rows)]
    return jd.observe((fixture.BOX,url,nodes),AREA,product,variant,options)


class NativeScreen(TestCase):
    def test_number_and_same_table_option_and_parameter_are_all_necessary(self):
        self.assertTrue(observe().masked)
        for cells in (CELLS[1:],CELLS[:1]+CELLS[2:],CELLS[:2],
                      (("货号",NUMBER),*CELLS[1:]),(("商品编号","100892351248"),*CELLS[1:]),
                      (CELLS[0],("款式","R6"),CELLS[2]),(CELLS[0],("款式","R8 黑色"),CELLS[2]),
                      (CELLS[0],("商品标题","R8"),CELLS[2]),(*CELLS,("商品编号",NUMBER)),
                      (*CELLS,("规格","R8")),(*CELLS,("型号","R6")),(*CELLS,("内径","9 mm"))):
            with self.subTest(cells=cells):
                self.assertIsNone(observe(cells))
        self.assertIsNone(observe(options=("R8",)))
        self.assertIsNone(observe(options=("R6","R8","R8")))
        self.assertIsNone(observe(options=("R8","R8 另一款")))

    def test_rejects_other_sites_opaque_links_short_or_placeholder_ids_and_changed_sku_queries(self):
        for number in ("1","000001","1111111111","abcde08","123456789012345678901"):
            product="https://item.jd.com/"+number+".html"
            self.assertIsNone(observe((("商品编号",number),*CELLS[1:]),product=product,url=product))
        for url in ("https://item.jd.com/product/abcdefghij1234567890aa.html",
                    "https://item.taobao.com/item.htm?id="+NUMBER,"https://www.jd.com/",
                    PRODUCT+"?skuId=100892351240",PRODUCT+"?skuId="+NUMBER+"&skuId="+NUMBER,
                    PRODUCT+"?sku_properties=12",PRODUCT+"?buyNow=1"):
            self.assertIsNone(observe(url=url))
        self.assertIsNone(observe(product=PRODUCT+"?skuId="+NUMBER))
        self.assertIsNotNone(observe(url=PRODUCT+"?skuId="+NUMBER))

    def test_mixed_columns_occlusion_clipping_tab_ambiguity_and_displaced_rows_are_refused(self):
        rows=table_rows()
        for changed in (replace(rows[3],box=(660,285,796,309)),replace(rows[3],box=(298,474,620,507)),
                        replace(rows[3],box=(288,285,1010,309)),replace(rows[3],role=50005),
                        replace(rows[3],product=PRODUCT),replace(rows[3],focused=True)):
            self.assertIsNone(observe(rows=[*rows[:3],changed,*rows[4:]]))
        for other in (fixture.row("遮挡",(300,286,520,300),50006),fixture.row("搜索",(140,310,480,341),50004),
                      fixture.row("正在加载",(293,301,448,329)),fixture.row("账号异常",(700,320,730,350)),
                      fixture.row("第二栏",(671,284,722,308)),fixture.row("商品编号",(300,684,440,722))):
            self.assertIsNone(observe(rows=[*rows,other]))
        for tab in (replace(TAB,name="商品详情"),replace(TAB,props="selected=false"),replace(TAB,product=PRODUCT)):
            self.assertIsNone(observe(tab=tab))
        self.assertIsNone(observe(rows=[*rows,fixture.row("商品详情",(406,169,524,206),50000,"selected=true")]))

    def test_placeholders_mixed_units_packaging_and_unbound_values_are_not_parameters(self):
        for key,value in (("内径","1"),("芯数","1"),("芯数","１"),("工作电压","1"),("工作电压","5/12V"),
                          ("工作电压","0V"),("长度","10-20mm"),("板长","未知"),("材质","详见详情"),
                          ("商品毛重","1kg"),("商品标题","内径8mm"),("包装尺寸","30x20mm"),("颜色","红色")):
            self.assertIsNone(observe((*CELLS[:2],(key,value))))
        table=observe((*CELLS,("型号别称","1")))
        self.assertIsNone(table)
        table=observe((*CELLS,("长度","1"),("额定电压","5 V")))
        self.assertEqual(table.cells,(("内径","8 mm"),("额定电压","5 V")))

    def test_visual_consensus_cannot_replace_a_missing_ui_field_or_move_between_screens(self):
        table=observe()
        self.assertEqual(jd.confirm(table,ANSWER,dict(ANSWER)),ANSWER["rows"])
        for wrong in (None,{},dict(ANSWER,number=NUMBER),dict(ANSWER,layout="other"),dict(ANSWER,option="R6"),
                      dict(ANSWER,page=2),
                      dict(ANSWER,number_field="商品货号"),dict(ANSWER,option_field="规格"),
                      dict(ANSWER,rows=[]),dict(ANSWER,rows=[dict(field="内径",value="1")]),
                      dict(ANSWER,rows=[dict(field="内径",value="9 mm")]),
                      dict(ANSWER,rows=[dict(field="外径",value="8 mm")]),
                      dict(ANSWER,rows=[dict(field="内径",value="8 mm",page=2)]),
                      dict(ANSWER,rows=ANSWER["rows"]*2)):
            with self.subTest(wrong=wrong):
                self.assertFalse(jd.confirm(table,ANSWER,wrong))
                self.assertFalse(jd.confirm(table,wrong,wrong))
        # Even a correct SKU visible in a non-masked cell has to be read
        # independently by both image readers.
        sku="59123456"
        link="https://item.jd.com/"+sku+".html"
        short=observe((("商品编号",sku),*CELLS[1:]),url=link,product=link)
        self.assertFalse(short.masked)
        good=dict(ANSWER,number=sku)
        self.assertFalse(jd.confirm(short,good,ANSWER))
        self.assertFalse(jd.confirm(short,good,dict(good,number="59123457")))
        self.assertEqual(jd.confirm(short,good,good),ANSWER["rows"])


class SurveyBinding(TestCase):
    def setUp(self):
        folder=patch.dict(os.environ,{"ZHIZAO_DESKTOP_EVIDENCE_ROOT":""})
        folder.start()
        self.addCleanup(folder.stop)

    def script(self,mode="ok"):
        f=fixture.DesktopSelection.attached_script()
        f.task._desktop_survey=True
        f.url=f.product=PRODUCT
        f.card=replace(f.card,product=PRODUCT)
        f.tab=TAB
        old=f.observe
        f.reads=0
        f.blind=[]
        def observe_page():
            box,url,rows=old()
            if f.view=="specs":
                cells=CELLS
                if mode=="mismatch":
                    cells=(CELLS[0],("款式","R6"),CELLS[2])
                if mode=="incomplete":
                    cells=CELLS[:2]
                if mode=="different" and f.reads:
                    cells=(CELLS[0],("款式","R6"),CELLS[2])
                rows.extend(table_rows(cells))
                rows.append(fixture.row("商品评价",(300,700,560,735)))
            return box,url,rows
        capture=f.picture
        def picture(area):
            image=capture(area)
            if f.view=="specs":
                f.reads+=1
                if mode=="pixel" and f.reads==2:
                    image.putpixel((0,0),(209,209,209))
            return image
        def model(stage,data,image):
            if stage=="jd_table":
                self.assertEqual(data,{})
                # Source is grey. The already-existing privacy mask remains
                # white on the long numeric value, never on the option text.
                left,top,_,_=f.captures[-1][1]
                self.assertEqual(image.getpixel((345-left,251-top)),(255,255,255))
                self.assertNotEqual(image.getpixel((345-left,290-top)),(255,255,255))
                f.blind.append(image)
                if mode=="gate":
                    f.gates["specs"].append(Hold("account_abnormal"))
                if mode=="changed":
                    f.color="red"
                if mode=="abstain" or mode=="disagree" and len(f.blind)==2:
                    return dict(ANSWER,layout="other"),{}
                return dict(ANSWER),{}
            if stage=="locate_specs":
                f.calls.append(stage)
                return dict(pages=[]),{}
            return f.model(stage,data,image)
        f.observe=observe_page
        f.picture=picture
        f.runner.model=model
        return f

    def test_two_distinct_masked_captures_and_blind_reads_use_existing_proof_channel(self):
        f=self.script()
        result=f.runner.run()
        self.assertEqual(len(f.blind),2)
        self.assertIsNot(f.blind[0],f.blind[1])
        self.assertEqual(result["rows"],ANSWER["rows"])
        self.assertEqual(result["heading"],"R8")
        self.assertEqual(result["reviewed"][0]["rows"],ANSWER["rows"])
        self.assertFalse(result["verified"])
        self.assertNotIn("locate_specs",f.calls)
        self.assertNotIn("商品编号",repr(result["rows"]))
        self.assertIn("jd_table_confirmed",f.stages)
        event=next(e for e in f.events if e["stage"]=="jd_table_confirmed")
        self.assertIn("遮罩",event["message"])
        self.assertEqual(len(event["figure_id"]),64)
        self.assertEqual(f.actions.count("submit"),1)
        self.assertEqual(f.actions.count("specs"),1)

    def test_missing_native_evidence_or_disagreement_does_not_change_the_generic_protocol(self):
        for mode,n in (("mismatch",0),("different",0),("incomplete",0),("pixel",0),("abstain",1),("disagree",2)):
            with self.subTest(mode=mode):
                f=self.script(mode)
                result=f.runner.run()
                self.assertEqual(len(f.blind),n)
                self.assertEqual(f.calls.count("locate_specs"),1)
                self.assertEqual(result["rows"],[])
                self.assertNotIn("jd_table_confirmed",f.stages)
                self.assertFalse(result["decision"]["recommended"])

    def test_change_after_read_or_gate_cannot_become_a_confirmation(self):
        f=self.script("changed")
        result=f.runner.run()
        self.assertFalse(result["rows"])
        self.assertEqual(len(f.blind),1)
        self.assertNotIn("jd_table_confirmed",f.stages)
        f=self.script("gate")
        with self.assertRaisesRegex(Hold,"^account_abnormal$"):
            f.runner.run()
        self.assertFalse(f.runner.reviewed)
        self.assertEqual(len(f.blind),1)

    def test_inadequate_budget_keeps_original_survey_without_optional_model_calls(self):
        from desktop_selection import MAX_MODEL_STEPS
        f=self.script()
        original=f.runner.read_specs
        def limited():
            f.runner.steps=MAX_MODEL_STEPS-4
            return original()
        f.runner.read_specs=limited
        result=f.runner.run()
        self.assertEqual(f.blind,[])
        self.assertEqual(f.calls.count("locate_specs"),1)
        self.assertEqual(result["rows"],[])
