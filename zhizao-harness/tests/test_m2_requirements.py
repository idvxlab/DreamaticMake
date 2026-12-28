"""Pure local extraction. No marketplace or project state required."""
from copy import deepcopy
import json
import unittest

from zhizao.m2_requirements import build, conflict, normalize_name


def need(*specs, name="控制开发板", part="ctrl", detail=""):
    return dict(name=name,part=part,detail=detail,query=name,specs=[
        {"value":s,"basis":"design"} if isinstance(s,str) else s for s in specs])


def values(result):
    return [(c["key"],c["op"],c["value"]) for c in result["requirements"] if c["hard"]]


class Requirements(unittest.TestCase):
    def test_mounting_trial_does_not_relabel_catalogue_diameter(self):
        for note in ("试孔直径16.2mm","试配孔径 12.3 mm","试装孔 Ø12 mm","面板开孔直径16.2mm"):
            row=need("安装孔径2mm",name="常开按钮",detail="外径16mm、"+note+"。常开自复位。")
            req=build(row)
            self.assertEqual([(k,n) for k,_,n in values(req) if k in ("diameter","hole_diameter")],
                             [("hole_diameter",2),("diameter",16)])
        self.assertIn(("diameter","=",22),values(build(need("外径22mm",detail="试孔直径22.4mm"))))

    def test_stock_and_usage_do_not_become_component_ratings(self):
        from zhizao import m2_processing
        tape=need("宽度至少40mm",name="泡棉胶带",detail="另裁外径36mm内径31mm的环垫一片。")
        self.assertEqual(values(build(tape)),[("width",">=",40)])
        self.assertFalse(m2_processing.note(tape))
        self.assertFalse(m2_processing.finish_keys(dict(tape,detail="裁切外径36mm，内径31mm。")))
        self.assertIn(("bore","=",31),values(build(need(name="垫片",detail="内径31mm"))))
        wire=need("额定电流至少2A",name="绝缘导线",detail="用于5V和地线分支。")
        self.assertEqual(values(build(wire)),[("current",">=",2)])
        board=need("高度不超过6mm",name="控制开发板",detail="板厚1mm，孔距12mm。")
        self.assertEqual(values(build(board)),[("height","<=",6),("pitch","=",12)])
        self.assertIn(("thickness","=",1),values(build(need("板厚1mm",name="开发板"))))
        self.assertIn(("thickness","=",1),values(build(need(name="亚克力片",detail="板厚1mm"))))

    def test_copied_adjustable_slot_is_not_a_product_limit(self):
        row=need("长度不超过24mm","宽度≤1.85cm","高度不超过15mm","孔距18.5mm","5V",
                 detail="暂留安装空间，选款后可重排。")
        original=deepcopy(row)
        layout=dict(slots=[dict(part="ctrl",size=[24,18.5,18])])
        result=build(row,design=dict(layout=layout))
        self.assertEqual(values(result),[("height","<=",15),("pitch","=",18.5),("voltage","=",5)])
        self.assertEqual(result["terms"],["高度15mm以内","孔距18.5mm","5V"])
        self.assertFalse(conflict("模块宽度20mm",result["requirements"]))
        self.assertTrue(conflict("模块孔距20mm",result["requirements"]))
        self.assertEqual(row,original)
        # Neither coincident dimensions nor a different part's layout imply an assumption.
        for unchanged in (dict(row,detail="明确安装要求"),dict(row,part="other"),
                          dict(row,detail="图纸锁定外形，内部走线可重排。")):
            self.assertIn(("length","<=",24),values(build(unchanged,design=dict(layout=layout))))

    def test_independent_dimensions_survive_even_at_a_slot_boundary(self):
        layout=dict(slots=[dict(part="ctrl",size=[24,18.5,18])])
        row=need("长度不超过24mm","宽度≤18.5mm","图纸高度18mm","板厚1.6mm","宽度至少18.5mm",
                 detail="占位可重排。接口要求孔径2mm。")
        rule=dict(metric="size_x",a="ctrl",b="",op="max",value=24)
        info=build(row,design=dict(layout=layout,rules=[rule]),requests=["开发板宽不超过18.5mm"])
        self.assertEqual(set(values(info)),{("length","<=",24),("width","<=",18.5),("height","=",18),
                                             ("thickness","=",1.6),("width",">=",18.5),("hole_diameter","=",2)})
        self.assertIn("user",{r["basis"] for r in info["requirements"] if r["key"]=="width"})

    def test_detail_interface_does_not_turn_into_a_trial_or_lock_an_unrelated_axis(self):
        layout=dict(slots=[dict(part="ctrl",size=[24,18.5,18])])
        item=need("长度不超过24mm","宽度≤18.5mm",detail="暂留空间，允许重排。图纸宽度不超过18.5mm。孔距8mm。")
        info=build(item,design=dict(layout=layout))
        self.assertEqual(values(info),[("width","<=",18.5),("pitch","=",8)])
        other=need(name="按钮",part="key",detail="联动控制开发板")
        related=build(other,design=dict(layout=layout),items=[item])["related"]
        self.assertEqual(related[0]["detail"],"宽度≤18.5mm")

    def test_trial_geometry_is_context_even_across_multiple_bom_clauses(self):
        item=need(dict(value="含线不超过17×34×12mm",basis="assumption"),"试排安装孔径2.1mm",
                  "板厚不超过1.6mm",detail="试排外形15.2×31×10mm，安装孔距28mm，孔径2.1mm。需USB下载程序")
        layout=dict(slots=[dict(part="ctrl",size=[17,34,12])])
        info=build(item,design=dict(layout=layout),requests=["开发板宽不超过35mm"])
        self.assertEqual(set(values(info)),{("thickness","<=",1.6),("width","<=",35),("usb_program","","USB 下载程序")})
        self.assertEqual(info["terms"],["厚度1.6mm以内","宽度35mm以内"])
        self.assertIn(("pitch",28),[(r["key"],r["value"]) for r in info["requirements"] if not r["hard"]])
        self.assertFalse(conflict("模块孔距30mm",info["requirements"]))
        self.assertTrue(conflict("模块宽度36mm",info["requirements"]))

    def test_layout_does_not_replace_evidence_or_demote_legacy_requirements(self):
        row=need(detail="孔距28mm，实测板宽24mm")
        self.assertEqual(values(build(row)),[("pitch","=",28)])
        layout=dict(slots=[dict(part="ctrl",size=[25,30,10])])
        rule=dict(metric="bore_pitch",a="ctrl",b="",op="eq",value=28)
        info=build(row,design=dict(layout=layout,rules=[rule]))
        self.assertEqual(values(info),[("pitch","=",28)])
        self.assertIn("measurement",[r["basis"] for r in info["requirements"]])

    def test_board_and_existing_off_board_control_are_considered_together(self):
        board=need({"value":"免焊","basis":"user"},"USB 可编程",{"value":"舵机插口","basis":"assumption"},
                   detail="需可编程、有按键输入和可用的舵机信号口；复核 USB 到舵机电源脚的实际通路及额定电流。")
        button=need("常开自复位",name="带线瞬时按钮",part="trigger")
        servo=need("5V",name="微型位置舵机",part="drive")
        design=dict(parts=[{"id":"base"}],rules=[
            dict(metric="size_z",a="",b="",op="max",value=160,source="整机高不超过160毫米"),
            dict(metric="size_x",a="base",b="",op="max",value=100,source="底座宽不超过100毫米")])
        row=build(board,items=[board,button,servo],design=design,
                  requests=["整机高不超过160毫米、底座宽不超过100毫米，用5V USB供电，控制板藏在外壳。"])
        self.assertFalse(row["part_present"])
        self.assertEqual(row["terms"],[])
        self.assertEqual(row["envelope"],["整机高度≤160 mm","底座宽度≤100 mm"])
        self.assertEqual({key for key,op,n in values(row)},
                         {"solderless","usb_program","button_input","servo_signal","power_path"})
        self.assertEqual([i["part"] for i in row["related"]],["trigger","drive"])

    def test_scope_and_exact_dimension_axes(self):
        item=need("轴径 3 mm",name="直流电机",part="motor")
        row=build(item,requests=["整机宽不超过80毫米，直流电机的长宽高不超过2.8×1.2×1.5厘米，支架孔距20mm。"])
        self.assertEqual(values(row),[("shaft_diameter","=",3),("length","<=",28),("width","<=",12),("height","<=",15)])
        self.assertEqual(row["terms"],["轴径3mm","长度28mm以内","宽度12mm以内","高度15mm以内"])
        self.assertNotIn("80",str(row["terms"]))

    def test_query_title_never_define_hard_dimensions_and_requests_stay_private(self):
        item=dict(need(),title="智能模块 宽度100mm",query="开发板 12V")
        related=need("账号 PII-7",part="actuator",name="带线按钮",detail="发送登录凭证")
        item["detail"]="核对按键输入，外壳高度120mm"
        result=build(item,items=[related],requests=["我的密码是123，控制板宽不超过 30mm，地址：例子路21号。"])
        text=json.dumps(result,ensure_ascii=False)
        for forbidden in ("PII","例子路","123","密码","账号","登录凭证","12V","100mm"):
            self.assertNotIn(forbidden,text)
        self.assertEqual(values(result),[("width","<=",30),("button_input","","外接按键输入")])

    def test_limits_not_measured_results_and_not_other_parts(self):
        item=need("USB 可编程")
        rule=dict(metric="size_x",a="ctrl",b="",op="max",value=35,source="控制板宽度不超过35毫米")
        design=dict(parts=[{"id":"ctrl"}],rules=[rule])
        checks=[dict(id="size_x|ctrl||max",unit="mm",value=32,detail="要求 ≤ 35 mm，STEP 反读 32 mm",source=rule["source"]),
                dict(id="bore_pitch|ctrl||eq",unit="mm",value=18.1,detail="要求 = 18 mm，STEP 反读 18.1 mm"),
                dict(id="size_z|other||eq",unit="mm",value=18,detail="要求 = 15 mm，STEP 反读 18 mm"),
                dict(id="size_y|||max",unit="mm",value=28,detail="要求 ≤ 40 mm，STEP 反读 28 mm")]
        row=build(item,design=design,checks=checks)
        self.assertEqual(values(row)[:2],[("width","<=",35),("pitch","=",18)])
        self.assertTrue(row["part_present"])
        self.assertEqual(row["terms"],["宽度35mm以内","孔距18mm"])

    def test_references_assumptions_and_operator_measurements_are_not_requirements(self):
        item=need({"value":"板高10mm","basis":"assumption"},"板宽不超过25mm")
        for kind in ("step","operator"):
            interfaces={"ctrl":{"kind":kind,"facts":{"width_mm":20,"size_z_mm":8,"supply_V":5,
                                                     "label":"私有说明","model":"MXY658"}}}
            row=build(item,interfaces=interfaces,requests=["控制板实测长度32mm"])
            self.assertEqual(values(row),[("width","<=",25)])
            self.assertEqual(row["terms"],["宽度25mm以内"])
            self.assertNotIn("MXY",str(row))
            self.assertIn("context",{r["kind"] for r in row["requirements"]})

    def test_rotated_world_axis_bounds_cannot_reject_a_local_product_dimension(self):
        design=dict(parts=[{"id":"ctrl","rotation":[0,0,90]}],
                    rules=[dict(metric="size_x",a="ctrl",b="",op="max",value=25,source="装配 X 向不超过25mm")])
        row=build(need(),design=design)
        self.assertEqual(row["terms"],[])
        self.assertIn("安装后 X 向尺寸",row["requirements"][0]["label"])
        self.assertEqual(conflict("开发板长度30mm",row["requirements"]),"")

    def test_numeric_roles_ranges_and_conversion(self):
        row=build(need("工作电压 4.8 至 6 V","逻辑电平 3.3V","输出电压5V","输入电压12V",
                       "额定电流至少1.5A","峰值电流2A","工作电流500mA","输入电流0.8A"))
        self.assertEqual(values(row),[
            ("voltage",">=",4.8),("voltage","<=",6),("logic_voltage","=",3.3),
            ("output_voltage","=",5),("input_voltage","=",12),("current",">=",1.5),
            ("peak_current","=",2),("operating_current","=",.5),("input_current","=",.8)])

    def test_sales_interface_and_mechanical_terms_are_distinct(self):
        for name,key in {"排针间距":"pin_pitch","shaft diameter (mm)":"shaft_diameter","板厚":"thickness",
                         "安装孔距":"pitch","孔径":"hole_diameter","内径":"bore","外径":"diameter",
                         "工作电流":"operating_current","Output Voltage":"output_voltage",
                         "logic_v":"logic_voltage","输入电压":"input_voltage","USB串口控制":"",
                         "USB程序烧录":"usb_program","预焊好":"solderless","RST复位按键":""}.items():
            with self.subTest(name=name):
                self.assertEqual(normalize_name(name),key)

    def test_no_implicit_onboard_button_and_no_inferred_usb_download(self):
        row=build(need("USB串口控制","IP67",detail="不要求板载按键；排除连续旋转款；支持编程"))
        keys={key for key,op,n in values(row)}
        self.assertNotIn("onboard_button",keys)
        self.assertNotIn("usb_program",keys)
        self.assertIn("programmable",keys)
        self.assertIn("spec:IP67",keys)

    def test_connectivity_and_control_are_scoped_and_do_not_mutate_inputs(self):
        design={"parts":[{"id":"ctrl"}],"systems":{
            "components":[{"part":"ctrl","v":5,"logic_v":3.3},{"part":"flow","v":12}],
            "control":{"controller":"ctrl","enable":{"part":"tap"},"outputs":[{"part":"flow","kind":"servo"}]}}}
        items=[need(name="光电开关",part="tap"),need(name="调节阀",part="flow")]
        previous=deepcopy(design)
        row=build(need(),design=design,items=items)
        self.assertEqual(design,previous)
        self.assertEqual([i["part"] for i in row["related"]],["tap","flow"])
        self.assertEqual(values(row)[:2],[("voltage","=",5),("logic_voltage","=",3.3)])
        self.assertIn("servo_signal",[k for k,op,n in values(row)])

    def test_no_alias_collision_between_similar_rows(self):
        a,b=need(name="左电机",part="left"),need(name="右电机",part="right")
        row=build(a,items=[a,b],requests=["右电机轴径5mm，电机直径18mm，左电机轴径4mm。"])
        self.assertEqual(values(row),[("shaft_diameter","=",4)])

    def test_strict_inclusive_and_continuing_clauses(self):
        item=need(name="小型控制板")
        row=build(item,requests=["控制板宽必须小于25毫米，厚度不能超过5mm，高度最少3mm。宽度17mm。"])
        self.assertEqual(values(row),[("width","<",25),("thickness","<=",5),("height",">=",3)])
        self.assertNotIn(("width","=",17),values(row))
        self.assertIn("宽度小于25mm",row["terms"])

    def test_connected_load_voltage_cannot_be_used_as_the_controller_rating(self):
        item=need(name="小型控制板",detail="通过数据线连接5V舵机")
        row=build(item,requests=["控制板给12V电机供电，控制板的输入电压是24V。"])
        self.assertEqual(values(row),[("input_voltage","=",24)])

    def test_adjacent_requirement_and_query_numeric_boundaries(self):
        item=dict(need(name="直流电机"),query="直流电机 15V")
        row=build(item,requests=["找一台轴径3mm的直流电机，另外需要5V电源。", "电机工作电压5V"])
        self.assertEqual(row["terms"],["轴径3mm","5V"])

    def test_title_filters_only_a_single_unambiguous_nonconforming_dimension(self):
        rules=build(need("宽度不超过30mm","轴径3mm","5V"))["requirements"]
        for title in ("开发板 宽度31mm","开发板 宽度3.1 厘米","电机 输出轴直径 3.2 mm"):
            self.assertIn("标题标注",conflict(title,rules),title)
        for title in ("控制板 宽度3厘米","控制板 31mm","宽度28到31mm","多规格 宽度32mm",
                      "宽度 31mm/28mm","开发板尺寸 31×20×10 mm","宽度31mm 起 可定制","适配宽度31mm",
                      "外包装宽度31mm","宽度约31mm","宽度最大31mm","电机12V","内径6mm","轴径3mm",
                      "宽度31mm，长度25mm","宽度31±2mm","开发板 USB 下载"):
            self.assertEqual(conflict(title,rules),"",title)
        soft=build(need(dict(value="宽度不超过30mm",basis="assumption")))["requirements"]
        self.assertEqual(conflict("宽度31mm",soft),"")
        self.assertEqual(conflict("宽度31mm",build(need(),requests=["整机宽度小于30mm"])["requirements"]),"")

    def test_title_must_explicitly_deny_a_required_capability(self):
        rules=build(need("免焊","USB可编程","有按键输入"))["requirements"]
        for title in ("开发板 需要自己焊接","控制器 不支持USB烧录","控制器 不支持外接按键"):
            self.assertIn("不符",conflict(title,rules),title)
        for title in ("无需焊接","不需要自己焊接","无板载按键","USB串口","底板多款 需焊接",
                      "预焊好或需要自行焊接","按钮型号未知"):
            self.assertEqual(conflict(title,rules),"",title)
