"""Offline technical rows -> versioned receipts -> exact selected option -> fit."""
from copy import deepcopy
from unittest import TestCase

import test_m2_study_sources as fixture
from zhizao import m2_fit, m2_research, m2_requirements, m2_sources_fields as parser, m2_study_sources as sources


class ManufacturerRatings(TestCase):
    def setUp(self):
        self.case=fixture.StudySources()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.case.state["work"]["offline"]=True
        self.choice=fixture.candidate()

    def tearDown(self):
        self.case.fetch.assert_not_called()
        self.case.search.assert_not_called()
        self.case.web.assert_not_called()

    def observe(self,*rows):
        document=self.case.seed(fixture.PAGE.split(b"  Width:")[0]+
                                "".join("  "+line+"\n" for line in rows).encode())
        m2_research.verify_snapshot(document,document["version"])
        receipt=self.case.lookup(self.choice)
        return sources.resolve(self.case.store,receipt)

    def assess(self,report,clause,choice=None):
        item=dict(self.case.item,detail=clause)
        ctx=m2_fit.context(item,dict(items=[item],design={},requests=[],checks=[],interfaces={}))
        study=dict(choices=[deepcopy(choice or self.choice)],stage="read",revision=3)
        return m2_fit.review(study,ctx,report)["choices"][0]["review"]

    def purchase(self,report,*specs,part="",systems=None):
        item=dict(part=part,name="测试产品",detail="",specs=[dict(value=s,basis="design") for s in specs])
        ctx=m2_fit.context(item,dict(items=[item],design={"systems":systems or {}},requests=[],checks=[],interfaces={}))
        study=dict(choices=[deepcopy(self.choice)],stage="read",revision=3)
        return m2_fit.review(study,ctx,report)["choices"][0]["review"]

    def test_explicit_control_interfaces_can_pass_together_and_replay(self):
        report=self.observe("Supported programming languages: C/C++, MicroPython",
                            "External button input: Yes","Servo PWM output: Supported","Logic voltage: 3.3 V",
                            "Operating voltage range: 4.8V – 6.0 V")
        result=self.assess(report,"支持MicroPython，外接按键输入，舵机信号接口，逻辑电平3.3V，工作电压5V")
        self.assertEqual(result["status"],"verified")
        self.assertEqual(len(result["checks"]),5)
        for check in result["checks"]:
            self.assertEqual(check["status"],"pass")
            self.assertIn("YAML line",check["source"])
        self.assertTrue(all(f["id"] and f["excerpt"] for f in report["documents"][0]["fields"]))
        report["documents"][0]["fields"]=[]
        restored=sources.resolve(self.case.store,report)
        self.assertEqual(self.assess(restored,"支持MicroPython")["status"],"verified")

    def test_all_capabilities_require_an_explicit_statement(self):
        cases={"MicroPython":"micropython","External button input":"button_input",
               "Programmable onboard button":"onboard_button","Servo signal output":"servo_signal",
               "Position control":"position_control","Programming via USB":"usb_program",
               "Programmable":"programmable","Solderless connection":"solderless",
               "Data transfer":"data","USB power path to load":"power_path",
               "Normally open momentary contact":"switch_contact"}
        for name,key in cases.items():
            for statement,expected in (("Yes",True),("Not supported",False)):
                row=parser._rating(name+" | "+statement)
                self.assertEqual((row["kind"],row["key"],row["value"]),("capability",key,expected))
        for row in ("PWM: yes","USB: yes","Chip MicroPython: Yes","MicroPython: optional",
                    "External button input: Yes via adapter","MicroPython: yes | other board: no",
                    "Programming languages: MicroPython coming soon","Button: Yes","Control mode: speed"):
            self.assertIsNone(parser._rating(row))

    def test_negative_or_conflicting_capability_is_not_certified(self):
        no=self.observe("MicroPython: No")
        self.assertEqual(self.assess(no,"支持MicroPython")["status"],"mismatch")
        both=self.observe("MicroPython: Yes","MicroPython support: Not supported")
        result=self.assess(both,"支持MicroPython")
        self.assertEqual(result["status"],"blocked")
        self.assertIn("冲突",result["checks"][0]["evidence"])
        self.assertFalse(sources.resolve(self.case.store,no)["documents"])

    def test_output_current_still_required_for_load_power(self):
        report=self.observe("USB power path to load: Supported","Output current: 2 A")
        self.assertEqual(self.assess(report,"供电通路")["status"],"blocked")
        self.assertEqual(self.assess(report,"供电通路，输出电流至少2A")["status"],"verified")

    def test_not_promoted_from_seller_inferred_variant_or_another_url(self):
        report=self.observe("MicroPython support: Yes")
        for key,value in (("selected","另一款"),("choice_version","0"*64),("choice_url",fixture.MARKET+"1"),
                          ("matched",False),("model","ZX0001"),("scope","supplier_specification")):
            changed=deepcopy(report)
            changed["documents"][0][key]=value
            self.assertEqual(self.assess(changed,"支持MicroPython")["status"],"blocked")
        other=fixture.candidate(selected="标准")
        other["detail"]["fields"][0]["variant"]=""
        other["detail"]["fields"].append(dict(name="支持MicroPython",value="是",variant="标准",source="参数表"))
        unbound=self.case.lookup(other)
        self.assertFalse(unbound["documents"][0]["matched"])
        self.assertEqual(unbound["documents"][0]["fields"],[])
        self.assertEqual(self.assess(unbound,"支持MicroPython",other)["status"],"blocked")

    def test_closed_interval_is_not_a_pair_of_nominal_voltages(self):
        report=self.observe("Operating voltage: 4.8-6 V")
        fields=report["documents"][0]["fields"]
        self.assertEqual(len(fields),1)
        self.assertEqual(fields[0]["value"],[4.8,6])
        self.assertNotIn("values",fields[0])
        for text in ("工作电压4.8V","工作电压5V","工作电压6V","工作电压5–5.5V"):
            with self.subTest(text=text):
                result=self.assess(report,text)
                self.assertEqual(result["status"],"verified")
                self.assertIn("4.8–6 V",result["checks"][0]["evidence"])
        for text in ("工作电压3.3V","工作电压4–5V","工作电压5–7V"):
            self.assertEqual(self.assess(report,text)["status"],"mismatch")
        for text in ("工作电压至少5V","输出电压5V","逻辑电平5V","耐压5V"):
            self.assertEqual(self.assess(report,text)["status"],"blocked")

    def test_no_implicit_interval_from_discrete_or_ambiguous_values(self):
        for row in ("Operating voltage: 5 / 12 V","Operating voltage: 5 V or 12 V",
                    "Absolute maximum voltage: 3–6 V","Output voltage: 3–6 V","Operating voltage: 6–3 V",
                    "Supply voltage: approximately 3 to 6 V","Operating voltage: 4.8–6 V for A only"):
            self.assertIsNone(parser._rating(row))
        report=self.observe("Input voltage range: 4.8 to 6 V")
        self.assertEqual(self.assess(report,"输入电压5V")["status"],"verified")
        self.assertEqual(self.assess(report,"工作电压5V")["status"],"blocked")

    def test_adjacent_same_domain_min_max_bound_to_both_fields(self):
        report=self.observe("Minimum operating voltage: 2.2 V","Maximum operating voltage: 20 V")
        lo,hi,rating=report["documents"][0]["fields"]
        self.assertEqual(rating["field_ids"],[lo["id"],hi["id"]])
        self.assertIn(lo["locator"],rating["locator"])
        self.assertIn(hi["locator"],rating["locator"])
        self.assertEqual(self.assess(report,"工作电压5V")["status"],"verified")
        self.assertEqual(self.assess(report,"工作电压24V")["status"],"mismatch")
        for rows in (("Minimum operating voltage: 2.2 V",),
                     ("Minimum operating voltage: 2.2 V","Maximum input voltage: 20 V"),
                     ("Minimum operating voltage: 2.2 V","Rail: B","Maximum operating voltage: 20 V")):
            self.assertEqual(self.assess(self.observe(*rows),"工作电压5V")["status"],"blocked")

    def test_capacitance_rating_and_servo_angle(self):
        for unit in ("uF","µF","μF","nF"):
            report=self.observe("Rated capacitance: "+("470000" if unit=="nF" else "470")+unit,
                                "Voltage rating: 16 V")
            self.assertEqual(self.assess(report,"电容量470μF，耐压至少10V")["status"],"verified")
            self.assertEqual(self.assess(report,"电容量470μF，耐压至少25V")["status"],"mismatch")
        report=self.observe("Control mode: Position","Rotation angle: 180 degrees")
        self.assertEqual(self.assess(report,"位置控制，摆角180°")["status"],"verified")
        self.assertEqual(self.assess(report,"位置控制，摆角270°")["status"],"mismatch")

    def test_non_manufacturer_text_cannot_support_a_capability(self):
        for scope in ("supplier_specification","pdf_text_only","publisher_guidance"):
            self.assertEqual(parser.manufacturer_ratings(dict(scope=scope,ratings=[dict(value=True)])),[])
        for locator in ("description line 2","PDF p.1 line 3","title","article line 1"):
            doc=dict(scope="manufacturer_specification",fields=[],
                     snippets=[dict(locator=locator,excerpt="MicroPython: Yes")])
            self.assertEqual(parser.manufacturer_ratings(doc),[])

    def test_nested_or_external_accessory_rows_do_not_describe_the_board(self):
        report=self.observe("Accessory:","  MicroPython: Yes","  Minimum operating voltage: 3 V",
                            "  Maximum operating voltage: 6 V","  Rotation angle: 180°","  Capacitance: 470 uF")
        result=self.assess(report,"支持MicroPython，工作电压5V，摆角180°，电容量470μF")
        self.assertEqual([c["status"] for c in result["checks"]],["unknown"]*4)

    def test_old_complete_table_requires_a_real_technical_row_and_scoped_pair(self):
        doc=dict(scope="manufacturer_specification",fields=[],
                 snippets=[dict(locator="specifications line 3",excerpt="Servo PWM output: | Yes")])
        self.assertEqual(parser.manufacturer_ratings(doc)[0]["key"],"servo_signal")
        self.assertEqual(parser.manufacturer_ratings(dict(doc,limited=True)),[])
        self.assertEqual(parser.manufacturer_ratings(dict(doc,snippets=[
            dict(locator="YAML line 3",excerpt="Servo PWM output: Yes")])),[])

    def test_html_specs_ignore_hidden_controls_and_allow_only_explicit_physical_capabilities(self):
        url="https://www.waveshare.com/ab32-mini.htm"
        body=('<h1>AB32-Mini</h1><script type="application/ld+json">'
              '{"@type":"Product","name":"AB32-Mini","brand":{"name":"Waveshare"},"sku":"8555"}'
              '</script><div>Specifications</div><table>'
              '<tr><th>External button input</th><td>Yes</td><th>Servo signal output</th><td>Yes</td></tr>'
              '<tr hidden><th>MicroPython</th><td>Yes</td></tr>'
              '<tr><th>Operating voltage</th><td>4.8–6 V</td></tr></table>').encode()
        doc=self.case.seed(body,url)
        self.assertEqual([r["key"] for r in parser.manufacturer_ratings(doc)],
                         ["button_input","servo_signal","voltage"])

    def test_connector_requires_count_mechanical_keying_and_current_per_contact(self):
        expected=("两芯防反插","每触点额定电流至少2A")
        correct=("Number of contacts: 2","Keyed connector: yes","Current rating per contact: 2 A")
        result=self.purchase(self.observe(*correct),*expected)
        self.assertEqual(result["status"],"verified")
        self.assertEqual({c["key"] for c in result["checks"]},{"contact_count","polarized_connector","contact_current"})
        for row,replace,status in ((0,"Number of contacts: 3","mismatch"),(1,"Keyed connector: no","mismatch"),
                                   (2,"Current rating per contact: 1.5 A","mismatch"),(2,"Rated current: 5 A","blocked"),
                                   (1,"Reverse polarity protection: yes","blocked"),(0,"Number of positions: 2","blocked"),
                                   (1,"Keyed connector: optional","blocked"),(0,"Contact count: 2 / 3","blocked")):
            fields=list(correct)
            fields[row]=replace
            with self.subTest(replace=replace):
                self.assertEqual(self.purchase(self.observe(*fields),*expected)["status"],status)

    def test_three_pin_connector_and_conflicting_sku(self):
        expected=("三芯防反插","电源触点额定电流至少2A")
        fields=("Number of poles: 3","Connector polarization: supported","Rated current per contact: 2000 mA")
        self.assertEqual(self.purchase(self.observe(*fields),*expected)["status"],"verified")
        for label in ("2芯防反插","无防反插"):
            self.choice=fixture.candidate(selected=label)
            self.assertNotEqual(self.purchase(self.observe(*fields),*expected)["status"],"verified")
        for text in ("3芯或4芯","2×3针","3针脚距2.54mm","32位双芯片","约2芯","2~3极"):
            self.assertIsNone(m2_requirements.contact_count(text))
        row=dict(name="连接器",specs=[dict(value="极数：3",basis="design")])
        rules=m2_requirements.build(row)["requirements"]
        self.assertTrue(m2_requirements.conflict("两芯防反插",rules))
        self.assertFalse(m2_requirements.conflict("两芯或三芯",rules))
        self.assertFalse(m2_requirements.conflict("3芯",rules))

    def test_named_output_needs_a_unique_explicit_manufacturer_socket(self):
        system={"components":[dict(part="supply",role="supply",v=5,a=2)]}
        for lines,wanted in [(("Output port: USB-A",),"verified"),
                             (("Power output connector: USB Type-C",),"mismatch"),
                             (("USB power output: Yes",),"blocked"),
                             (("Output port: USB-A","Output port: USB-C"),"blocked"),
                             (("Input connector: USB-A",),"blocked")]:
            report=self.observe("Output voltage: 5 V","Output current: 2 A",*lines)
            review=self.purchase(report,"USB供电","USB-A输出",part="supply",systems=system)
            self.assertEqual(review["status"],wanted,lines)
            if wanted=="verified":
                proof=next(c for c in review["checks"] if c["key"]=="usb_a_output")
                self.assertIn("厂家资料",proof["source"])
                changed=deepcopy(self.choice)
                changed["detail"]["version"]="a"*64
                self.assertNotEqual(self.assess(report,"USB-A输出",changed)["status"],"verified")

    def test_usb_power_input_is_not_a_power_supply_output(self):
        system={"components":[dict(part="supply",role="supply",v=5,a=2)]}
        def assess(interface):
            report=self.observe("Output voltage: 5 V","Output current: 2 A",interface)
            return self.purchase(report,"USB供电",part="supply",systems=system)
        for port in ("Power output connector: USB Type-C","Output port: USB-A","USB power output: Yes"):
            self.assertEqual(assess(port)["status"],"verified")
        for port in ("Power input connector: USB Type-C","USB: Yes","Output port: barrel jack",
                     "Power output connector: USB-A via adapter","USB programming: Yes"):
            self.assertEqual(assess(port)["status"],"blocked")
        self.assertEqual(assess("USB power output: No")["status"],"mismatch")
        # The same phrase on a device is about its input, never a promise
        # that its output can power the rest of the circuit.
        consumer=self.purchase(self.observe("USB power output: Yes"),"USB供电")
        self.assertEqual(consumer["status"],"blocked")
        self.assertNotIn("usb_output",{c["key"] for c in consumer["checks"]})

    def test_compatible_substrate_is_not_the_material_of_the_product(self):
        report=self.observe("Compatible materials: ABS, PLA, PETG")
        for material in ("ABS","PLA","PETG"):
            self.assertEqual(self.purchase(report,"适用"+material)["status"],"verified")
        for material in ("PLA+","PLA-CF","POM"):
            self.assertEqual(self.purchase(report,"适用"+material)["status"],"blocked")
        for line in ("Material: PLA","Compatible materials: PLA+","Suitable substrates: PLA only with primer",
                     "Compatible materials: PLA / not ABS","Product name: PLA adhesive"):
            self.assertEqual(self.purchase(self.observe(line),"适用PLA")["status"],"blocked")
        no=self.observe("Incompatible materials: PLA, PETG")
        self.assertEqual(self.purchase(no,"适用PLA")["status"],"mismatch")
        both=self.observe("Compatible materials: PLA","Incompatible substrates: PLA")
        self.assertEqual(self.purchase(both,"适用PLA")["status"],"blocked")

    def test_fitting_dimensions_do_not_prove_self_tapping_threads(self):
        system={"fasteners":[dict(line=1,name="测试产品",kind="self_tap",diameter_mm=2.6,length_mm=8,
                                  head_diameter_mm=4.4,head_height_mm=1.6)]}
        dimensions=("Diameter: 2.6 mm","Length: 8 mm","Head diameter: 4.4 mm","Head height: 1.6 mm")
        def status(*thread):
            return self.purchase(self.observe(*dimensions,*thread),systems=system)["status"]
        self.assertEqual(status(),"blocked")
        self.assertEqual(status("Thread type: machine screw"),"mismatch")
        self.assertEqual(status("Thread type: self-tapping"),"verified")
        self.assertEqual(status("Thread type: machine or self-tapping"),"blocked")
        self.choice=fixture.candidate(selected="机牙十字盘头10枚装")
        self.assertEqual(status(),"mismatch")
        self.assertEqual(status("Thread type: self-tapping"),"blocked")

    def test_new_fields_still_require_whole_product_and_current_sku_receipt(self):
        report=self.observe("Compatible substrates: PLA","Pole count: 2","Keyed connector: Yes")
        specs=("适用PLA","两芯防反插")
        self.assertEqual(self.purchase(report,*specs)["status"],"verified")
        for key,value in (("model","ZX02194-PLUS"),("selected","另一款"),("choice_version","7"*64),
                          ("choice_url",fixture.MARKET+"9"),("matched",False)):
            altered=deepcopy(report)
            altered["documents"][0][key]=value
            self.assertEqual(self.purchase(altered,*specs)["status"],"blocked")
        changed=deepcopy(report)
        changed["receipts"][0]["selected"]="另一款"
        self.assertEqual(sources.resolve(self.case.store,changed)["documents"],[])

    def test_distinguishes_header_contacts_conductors_and_ports(self):
        for spec,rows in [
                ("预焊2.54mm排针",["Header pitch: 2.54 mm","Pre-soldered headers: yes"]),
                ("三线PWM位置控制",["Conductor count: 3","PWM input: yes","Control mode: position"]),
                ("常开无源触点",["Contact type: normally open","Dry contact: yes"]),
                ("双芯预剥线",["Number of conductors: 2","Pre-stripped leads: yes"]),
                ("三孔共通",["Wire port count: 3","All ports electrically common: yes"])]:
            with self.subTest(spec=spec):
                self.assertEqual(self.purchase(self.observe(*rows),spec)["status"],"verified")
                self.assertEqual(self.purchase(self.observe(*rows[:-1]),spec)["status"],"blocked")

    def test_connector_pitch_does_not_prove_contact_count_or_gender(self):
        for spec,rows in [
                ("2.54mm单孔母头转剥线",["Pin pitch: 2.54 mm","Number of contacts: 1","Connector gender: female",
                                        "Pre-stripped leads: yes"]),
                ("2.54mm三针舵机公插",["Pin pitch: 2.54 mm","Number of contacts: 3","Servo connector: male"])]:
            with self.subTest(spec=spec):
                self.assertEqual(self.purchase(self.observe(*rows),spec)["status"],"verified")
                self.assertEqual(self.purchase(self.observe(*rows[:-1]),spec)["status"],"blocked")

    def test_clamp_must_accept_the_entire_stranded_copper_range(self):
        for wire,status in (("Stranded copper wire cross section: 0.1–0.75 mm²","verified"),
                            ("Stranded copper wire cross section: 0.2–0.75 mm²","mismatch"),
                            ("Solid copper wire cross section: 0.1–0.75 mm²","blocked")):
            self.assertEqual(self.purchase(self.observe(wire),"适配0.14至0.52平方毫米多股铜线")["status"],status)

    def test_filament_color_cannot_prove_material_or_override_sku(self):
        def status(*fields):
            report=self.observe(*fields)
            item=dict(name="PLA打印耗材",part="",specs=[dict(value="蓝色",basis="user")])
            ctx=m2_fit.context(item,dict(items=[item],design={},checks=[],requests=[],interfaces={}))
            study=dict(choices=[deepcopy(self.choice)],stage="read",revision=3)
            return m2_fit.review(study,ctx,report)["review"]["status"]
        self.assertEqual(status("Filament color: blue"),"blocked")
        self.assertEqual(status("Filament color: blue","Filament material: PLA"),"verified")
        self.assertEqual(status("Filament color: blue","Filament material: PETG"),"mismatch")
        self.choice=fixture.candidate(selected="白色")
        self.assertEqual(status("Filament color: blue","Filament material: PLA"),"blocked")
