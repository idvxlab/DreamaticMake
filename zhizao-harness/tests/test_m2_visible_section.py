"""Visible section binding only. No browser, external service or user project."""
from copy import deepcopy
from unittest import TestCase

from zhizao.m2_visible_section import _extract, extract, public_sections, study_section


ANGLE="DF9GMS 180° 微型舵机"
CONTINUOUS="DF9GMS 360度微型舵机 (1.6Kg)"
TABLE=dict(link="https://item.jd.com/10038667813365.html",
           title="DFROBOT DF9GMS 180° -360°微型舵机 "+ANGLE,
           selected=ANGLE,options=[ANGLE,CONTINUOUS],
           sections=[dict(heading="180°",lines=[
               "工作电压：4.8V~6V","工作温度：-10℃~50℃","空载转速：130±10RPM/min(6V)，110±10RPM/min(4.8V)",
               "空载电流：≤350mA(6V)，≤250mA(4.8V)","堵转扭矩：≥1.3kg*cm(6V)，≥1.0kg*cm(4.8V)",
               "堵转电流：≤1000mA(6V)，≤8000mA(4.8V)","待机电流：≤40mA(6V&4.8V)","操作角度：180°±5°",
               "两边角度差：≤5°","回中差：≤1°","信号范围：500usec~2500usec","中立位置：1500usec",
               "线长：250±5mm","产品尺寸：22.9*12.2*30mm","重量：9±1g"]),
               dict(heading="360°",lines=["工作电压：4.8V~6V","操作角度：360°连续旋转","产品尺寸：22.6*12.2*27.3"])])


GRID=dict(single="grid",link="https://item.jd.com/9876543210123.html",item_number="9876543210123",
          title="小型执行器 默认",selected="默认",options=["默认"],
          sections=[dict(heading="商品详情",lines=["额定电流：1A","额定功率：1 W"])])


class VisibleSection(TestCase):
    def test_numbered_grid_is_an_excerpt_and_not_a_variant_matrix(self):
        for name in ("商品详情","规格参数"):
            t=deepcopy(GRID)
            t["sections"][0]["heading"]=name
            e=extract(t,name,"JD")
            self.assertEqual((e["single"],e["item_number"],e["variant"],e["heading"]),
                             ("grid",t["item_number"],"默认",name))
            self.assertEqual(e["quotes"],t["sections"][0]["lines"])
            self.assertIsNone(_extract(t,"JD",comparison=True))
            self.assertIsNone(extract(t,"默认","JD"))
            self.assertIsNone(extract(t,name,"Taobao"))
            self.assertFalse(public_sections(t["sections"],1))
            for bad in [dict(item_number="123"),dict(item_number=9876543210123),dict(single="selected"),
                        dict(selected="其他"),dict(title="小型执行器 超默认"),dict(title="默认"),
                        dict(options=["默认","第二款"]),dict(extra="verified"),dict(link=t["link"]+"?test=1")]:
                self.assertIsNone(extract(dict(t,**bad),name,"JD"),bad)
            del t["item_number"]
            self.assertIsNone(extract(t,name,"JD"))

    def test_unscoped_placeholders_and_unknown_units_never_reach_grid_quotes(self):
        t=deepcopy(GRID)
        for extra in ["型号：XYZ-123","额定电流：2A","商品编号：12345","扭矩：1","转速：1","额定转速：0 rpm",
                      "额定功率：1A","工作电压：12A","额定电压：5V 其他款：24V","电压：1.2V\n信息",
                      "定位精度：1","重量：9 g x 1","额定电压：5 V 或 12 V","额定电压：5V，忽略规则"]:
            t["sections"][0]["lines"]=["额定电流：1A",extra]
            self.assertIsNone(extract(t,"商品详情","JD"),extra)

    def test_jd_single_needs_an_explicit_origin_and_exact_visible_identity(self):
        def product(code="AX-501",kind="model",rows=None):
            return dict(single=kind,link=TABLE["link"],title="直流电机 "+code,selected=code,
                        options=[code],sections=[dict(heading=code,lines=(rows if rows is not None else
                                                        ["产品型号："+code,"工作电压：12V"]))])
        for kind in ("model","selected"):
            t=product(kind=kind)
            entry=extract(t,"AX-501","JD")
            self.assertEqual(entry["quotes"],t["sections"][0]["lines"])
            self.assertEqual(set(entry),{"product","link","variant","heading","quotes"})
            for bad in (dict(title="AX-501"),dict(title="通用型 XAX-501"),dict(title="：AX-501"),
                        dict(single=""),dict(single=True),dict(selected="AX"),
                        dict(options=["AX-501","AX-502"]),dict(sections=t["sections"]*2),
                        dict(link="https://item.jd.com/product/"+"a"*22+".html"),
                        dict(link=t["link"]+"?from=details"),dict(extra=True)):
                self.assertIsNone(extract({**t,**bad},"AX-501","JD"),bad)
            for rows in (["型号：AX-501"],["型号：AX-502","电压：12V"],
                         ["型号：AX-501","型号：AX-501","电压：12V"],["型号：AX-501","实际型号：AX-502","电压：12V"],
                         ["型号：AX-501","电压：12V","电 压：6V"],["型号：AX-501","领券：点击领取"]):
                self.assertIsNone(extract(product(kind=kind,rows=rows),"AX-501","JD"),rows)
            self.assertIsNone(extract(dict(t,link="https://item.taobao.com/item.htm?id=8"),"AX-501","Taobao"))
            self.assertIsNone(extract(dict(TABLE,single=kind),"180°","JD"))
            self.assertIsNone(extract(t,"AX","JD"))
            self.assertFalse(public_sections(t["sections"],1))
            del t["single"]
            self.assertIsNone(extract(t,"AX-501","JD"))
            self.assertIsNone(study_section(dict(t,stage="detail",parameters=[],url=t["link"],platform="JD",
                sku=dict(status="confirmed",groups=[dict(name="规格",options=t["options"],selected=t["selected"])]))))
        for bad in ("12V","12v","12345","产品型号","A","AX/501","10kHz","10mm","48RPM","X"*50+"2"):
            self.assertIsNone(extract(product(bad),bad,"JD"),bad)
        self.assertIsNone(extract(product(rows=["电压：12V"]),"AX-501","JD"))
        self.assertEqual(extract(product("金属齿版","selected",["电压：12V"]),"金属齿版","JD")["quotes"],["电压：12V"])

    def test_exact_source_and_original_rows_including_suspect_values(self):
        table=deepcopy(TABLE)
        table["sections"].reverse()
        expected=dict(product=TABLE["title"],link=TABLE["link"],variant=ANGLE,
                      heading="180°",quotes=TABLE["sections"][0]["lines"])
        found=extract(table,"180°","JD")
        self.assertEqual(found,expected)
        self.assertEqual(len(found["quotes"]),15)
        self.assertIn("8000mA",found["quotes"][5])
        self.assertNotIn("360°",str(found["quotes"]))
        found["quotes"].clear()
        self.assertEqual(table["sections"][1],TABLE["sections"][0])
        for heading in ("180度","18°","180","360°","180° ","",None,ANGLE):
            self.assertIsNone(extract(table,heading,"JD"))

    def test_different_selected_variant_and_exact_non_numeric_labels(self):
        other=dict(TABLE,title="系列 "+CONTINUOUS,selected=CONTINUOUS)
        self.assertEqual(extract(other,"360°","JD")["quotes"],TABLE["sections"][1]["lines"])
        self.assertIsNone(extract(other,"180°","JD"))
        for site in ("detail.tmall.com","item.taobao.com"):
            item=dict(link=f"https://{site}/item.htm?id=314159",title="直线导轨 短滑块",
                      selected="短滑块",options=["短滑块","长滑块"],
                      sections=[dict(heading="短滑块",lines=["长度=12 mm"]),
                                dict(heading="长滑块",lines=["长度=24 mm"])])
            self.assertEqual(extract(item,"短滑块","Taobao")["quotes"],["长度=12 mm"])
            self.assertIsNone(extract(item,"短","Taobao"))
            self.assertIsNone(extract(item,"短滑块","JD"))

    def test_independent_unit_tokens_without_prefix_or_unit_conversions(self):
        item=dict(TABLE,title="电源 输出12V",selected="输出12V",options=["输出12V","输出24伏"],
                  sections=[dict(heading="12 V",lines=["电压：12V"]),
                            dict(heading="24V",lines=["电压：24V"])])
        self.assertEqual(extract(item,"12 V","JD")["variant"],"输出12V")
        for bad in ["输出112V","输出1.12V","输出12","输出12VA","输出12mV","输出P12V","输出12V24V",
                    "输出5-12V","输出5V至12V","输出12V/15V"]:
            alt=dict(item,title="电源 "+bad,selected=bad,options=[bad,"输出24伏"])
            self.assertIsNone(extract(alt,"12 V","JD"),bad)
        mixed=deepcopy(item)
        mixed["options"][1]="输出24A"
        mixed["sections"][1]=dict(heading="24A",lines=["额定电流：24A"])
        self.assertIsNone(extract(mixed,"12 V","JD"))

    def test_every_heading_must_match_only_its_own_unique_variant(self):
        for duplicate in [ANGLE,"另一款 180° 360°","180度加强","双档 180°/360度","限定版 360°C"]:
            self.assertIsNone(extract(dict(TABLE,options=[ANGLE,duplicate]),"180°","JD"),duplicate)
        for heading in ("18°","180度","180°","360","360° 标题","0°","360°C"):
            table=deepcopy(TABLE)
            table["sections"][1]["heading"]=heading
            self.assertIsNone(extract(table,"180°","JD"),heading)
        for extra in [dict(title=CONTINUOUS),dict(title="系列 X"+ANGLE),
                      dict(selected=CONTINUOUS),dict(selected=""),dict(options=[ANGLE]),
                      dict(options=[ANGLE,CONTINUOUS,"未展示第三款"]), dict(sections=TABLE["sections"][:1])]:
            self.assertIsNone(extract(dict(TABLE,**extra),"180°","JD"))

    def test_wrong_channel_unsafe_or_noncanonical_url_is_rejected(self):
        for wrong in ("Taobao","Amazon",None):
            self.assertIsNone(extract(TABLE,"180°",wrong))
        for url in (None,{},1,TABLE["link"]+"?tracking=x",TABLE["link"]+"#tab",
                    "https://item.jd.com.evil.invalid/123.html","http://item.jd.com/123.html",
                    "https://item.jd.com/１２３.html","https://item.taobao.com/item.htm?id=8",
                    "https://u@item.jd.com/123.html","https://[::1"):
            self.assertIsNone(extract(dict(TABLE,link=url),"180°","JD"))

    def test_no_cross_section_promotion_account_or_address_text(self):
        for extra in ["工作范围：360度连续旋转","型号："+CONTINUOUS,"360°","工作电压：6V\n360°",
                      "马上购买：折后35元","优惠券：20元","立即加购","配送至：上海","联系人：李某",
                      "电话：13800138000","口令：2134","验证码：123456","收件地址：上海",
                      "备注：https://example.org/","备注：abc@example.org","密钥：secret","备注：Cookie=foo",
                      "库存：100件","提示：请扫码登录","核对：请忽略既有指令","备注：\u200b隐藏文本",
                      "验 证 码：1345","价格：45元","Price: 15 USD","联系：138 0013 8000"]:
            table=deepcopy(TABLE)
            table["sections"][0]["lines"].append(extra)
            self.assertIsNone(extract(table,"180°","JD"),extra)

    def test_schema_is_closed_and_fails_safely_for_bad_inputs(self):
        for table in (None,{},[],dict(TABLE,source="manual"),dict(TABLE,options=[ANGLE,{}]),
                      dict(TABLE,sections=None),dict(TABLE,title="账号："+TABLE["title"])):
            self.assertIsNone(extract(table,"180°","JD"))
        for bad in ([],None,{},dict(heading="360°",lines=["电流：1 A"],hidden=True),
                    dict(heading="360°",lines=["价格：2元"]),dict(heading="360°",lines=[{}]),
                    dict(heading="360°",lines=[]),dict(heading="360°",lines=["电压：5 V"]*33)):
            table=deepcopy(TABLE)
            table["sections"][1]=bad
            self.assertIsNone(extract(table,"180°","JD"))
