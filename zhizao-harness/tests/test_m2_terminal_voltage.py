"""Keep the controller's external power path separate from the chip and GPIO ratings."""
from unittest import TestCase

import test_m2_study_sources as fixture
from test_usb_pair_review import document,field
from zhizao import m2_fit, m2_sources_fields, m2_variant_review, m2_visual_assessment


GOOD="VSYS输入电压范围：1.8V~5.5V"
LOW="VSYS输入电压：1.8V~3.6V"
LOGIC="逻辑电平：3.3V"


def context(*,pin="VSYS",other=None,role="controller",specs=(),connected=True):
    board=dict(part="unit",role=role,v=5,logic_v=3.3,basis="参考板用VSYS供电")
    if other:
        board["terminals"]={"pos":other}
    systems=dict(components=[dict(part="src",role="supply",v=5),board],
                 control=dict(controller="unit",outputs=[]),
                 isolation=[dict(part="unit",pins=dict(pos=pin,neg="GND"))] if pin else [],
                 wires=[["src.pos","unit.pos"],dict(to="src.neg",**{"from":"unit.neg"})] if connected else [])
    design=dict(parts=[dict(id="unit")],layout=dict(slots=[dict(part="unit",size=[50,20,8])]),systems=systems)
    item=dict(part="unit",name="开发板",query="开发板",specs=[dict(value="可由5V系统电源输入供电",basis="design"),*specs])
    return m2_fit.context(item,dict(items=[item],design=design,checks=[],interfaces={},requests=[]))


def result(ctx,*lines):
    evidence=dict(heading="甲款",variant="甲款",quotes=list(lines))
    checked=m2_visual_assessment.assess(evidence,ctx)
    return {c["key"]:c for c in checked["checks"]}


def hint(ctx,first,second):
    table=dict(title="开发板 甲款",link="https://item.jd.com/456710.html",selected="甲款",options=["甲款","乙款"],
               sections=[dict(heading="甲款",lines=first),dict(heading="乙款",lines=second)])
    hard=[r["label"] for r in ctx["requirements"] if r["hard"]]
    return m2_variant_review.screen(table,"JD",ctx,hard)


class TerminalVoltage(TestCase):
    def test_catalog_compares_the_same_selected_terminal_across_original_rows(self):
        from test_m2_variant_followup import detail
        from zhizao import m2_visual_catalog as catalog

        case=fixture.StudySources()
        self.addCleanup(case.doCleanups)
        case.setUp()
        snapshot=case.seed(fixture.PAGE.split(b"  Width:")[0]+
                           b"  VSYS input voltage range: 1.8 V to 5.5 V\n  Logic voltage: 3.3 V\n")
        ctx=context()
        def selected(*rows):
            return detail("厂家料号："+fixture.MODEL,*rows,code=fixture.MODEL)
        _,offer=selected(GOOD)
        work=dict(revision=3,tool_history=[],offline=True,readonly=True)
        pointer,=catalog._collect(case.store,work,offer,ctx,lambda:None,lambda **_:None)
        self.assertEqual(pointer["version"],snapshot["version"])
        for expected,rows in (
            ("conflict",(LOW,)),
            ("conflict",("VSYS输入电压范围：2.5–5.5V",)),  # Both ranges allow 5 V, but disagree.
            ("conflict",("VSYS：禁止输入",)),
            ("conflict",("VSYS：仅限输出",)),
            ("conflict",("供电方式：仅支持VBUS供电",)),
            ("matched",(GOOD,)),
            ("matched",("VSYS输入电压范围：1800–5500 mV",)),
            ("matched",("工作电压：3.3V",)),
            ("matched",(GOOD,"工作电压：3.3V","VIN输入电压：1.8–3.6V")),
        ):
            with self.subTest(rows=rows):
                claims,offer=selected(*rows)
                info,_=catalog._verified(case.store,pointer,offer,claims,ctx)
                self.assertTrue(info["same_variant"])
                self.assertEqual(info["status"],expected)
                # Isolate the cross-source check from a failed manufacturer rating.
                rail,=[c for c in info["checks"] if c["key"]=="terminal_voltage"]
                self.assertEqual(rail["status"],"pass")
                if expected=="conflict":
                    self.assertIn("电源输入端子",info["summary"])
        case.fetch.assert_not_called()
        case.search.assert_not_called()
        case.web.assert_not_called()

    def test_supply_spec_and_direct_wires_make_one_rule_without_pinning_discovery(self):
        ctx=context()
        self.assertEqual([r["key"] for r in ctx["requirements"] if r["hard"]],["terminal_voltage","logic_voltage"])
        self.assertNotIn("VSYS",str(ctx["terms"]))
        checks=result(ctx,"工作电压：3.3V",GOOD,LOGIC)
        rail=checks["terminal_voltage"]
        self.assertEqual(rail["status"],"unknown")
        self.assertEqual(rail["quotes"],[GOOD])
        self.assertIn("仅有商家声明",rail["evidence"])
        self.assertIn("VSYS 输入需支持 5 V",rail["label"])
        self.assertIsNone(hint(ctx,["工作电压：3.3V",GOOD,LOGIC],["工作电压：5V",LOGIC]))
        self.assertEqual(result(ctx,"工作电压：5V",LOW,LOGIC)["terminal_voltage"]["status"],"fail")
        self.assertEqual(result(ctx,GOOD,"逻辑电平：5V")["logic_voltage"]["status"],"fail")

    def test_only_an_explicit_improvement_can_prompt_switching(self):
        ctx=context()
        for reason in (LOW,"VSYS：仅限输出","供电方式：仅支持VBUS供电","供电方式：仅USB供电"):
            with self.subTest(reason=reason):
                screen=hint(ctx,[reason,LOGIC],[GOOD,LOGIC])
                self.assertEqual(screen["conflicts"],["VSYS 输入需支持 5 V"])
                self.assertEqual(screen["alternatives"],1)
                for unclear in ("工作电压：5V","VBUS输入电压：1.8–6V","输入电压：2–6V","VSYS输入电压：5V"):
                    self.assertEqual(hint(ctx,[reason,LOGIC],[unclear,LOGIC])["alternatives"],0)
        self.assertEqual(hint(ctx,[LOW,LOGIC],[GOOD,"VSYS：禁止输入",LOGIC])["alternatives"],0)
        self.assertEqual(hint(ctx,[LOW,LOGIC],[GOOD,LOW,LOGIC])["alternatives"],0)
        self.assertEqual(hint(ctx,[LOW,LOGIC],[GOOD,"逻辑电平：5V"])["alternatives"],0)
        self.assertEqual(hint(ctx,[LOW,LOGIC],[GOOD,"输入电压：5V"])["alternatives"],0)

    def test_explicit_working_voltage_is_still_a_distinct_constraint(self):
        for basis in ("user","design"):
            ctx=context(specs=[dict(value="工作电压3.3V",basis=basis)])
            checks=result(ctx,GOOD,"工作电压：5V",LOGIC)
            self.assertEqual(checks["voltage"]["status"],"fail")
            self.assertEqual(checks["terminal_voltage"]["status"],"unknown")
            self.assertEqual(checks["logic_voltage"]["status"],"unknown")

    def test_no_pins_from_prose_other_rails_or_other_components(self):
        for ctx in (context(pin=None),context(pin="pos"),context(other="VIN"),context(pin="mystery")):
            check=result(ctx,LOW,LOGIC,"输入电压：3.3V")["terminal_voltage"]
            self.assertEqual(check["status"],"unknown")
            self.assertIn("端子待核",check["label"])
            self.assertFalse(check["quotes"])
        self.assertEqual(result(context(pin="VIN"),LOW,"VIN 输入电压：3–4V")["terminal_voltage"]["status"],"fail")
        self.assertFalse(result(context(pin="VBUS"),"供电方式：仅支持VBUS供电")["terminal_voltage"]["quotes"])
        for ctx in (context(role="actuator"),context(connected=False)):
            checks=result(ctx,GOOD,"工作电压：3.3V")
            self.assertNotIn("terminal_voltage",checks)
            self.assertEqual(checks["voltage"]["status"],"fail")

    def test_malformed_and_mixed_readings_are_unresolved(self):
        for quotes in ((GOOD,LOW),(LOW,"备注：多款共用参数"),("VSYS输入电压：2.5至3.6",),
                       ("VSYS输入电压：2 0~3 0 V",),("VSYS输入电压：2~3 MV",),("VSYS绝对最大输入电压：1–3V",),
                       ("VSYS输入电压：3.3V",),("供电方式：VBUS或VSYS供电",),("VSYS：仅限输出","VSYS：支持")):
            with self.subTest(quotes=quotes):
                self.assertEqual(result(context(),*quotes)["terminal_voltage"]["status"],"unknown")

    def test_only_replayed_same_sku_interval_is_authoritative(self):
        ctx=context()
        rule=next(r for r in ctx["requirements"] if r["key"]=="terminal_voltage")
        choice=fixture.candidate()
        def compare(*fields):
            facts,_=m2_fit._facts(choice,ctx,[document(choice,*fields)])
            return m2_fit._check(rule,facts)["status"]
        proof=field("VSYS input voltage range: 1.8 V to 5.5 V")
        self.assertEqual(compare(proof),"pass")
        self.assertEqual(compare(field("VSYS input voltage | 1800–3600 mV")),"fail")
        for rejected in (field("Input voltage: 1.8–5.5 V"),field("VIN input voltage: 1.8–5.5 V"),
                         dict(proof,terminal="vbus"),dict(proof,value=[1,6]),dict(proof,unit="mV"),
                         dict(proof,excerpt=LOW),dict(proof,id=""),dict(proof,conflict=True)):
            self.assertEqual(compare(rejected),"unknown")
        self.assertIsNone(m2_sources_fields._rating("VSYS input absolute maximum: 2-3 V"))
        merchant=dict(name="VSYS输入电压",value="1.8V~3.6",unit="V",source="参数表",variant=fixture.MODEL,quote=LOW)
        choice["detail"]["fields"].append(merchant)
        self.assertEqual(compare(),"fail")
        self.assertEqual(compare(proof),"unknown")
        for key,value in (("variant","另一款"),("source","标题"),("value","2V~4")):
            choice["detail"]["fields"]=[{**merchant,key:value}]
            self.assertEqual(compare(),"unknown")
        choice["detail"]["fields"]=[dict(merchant,name="VSYS",value="仅限输出",unit="",quote="VSYS：仅限输出")]
        self.assertEqual(compare(),"fail")
        self.assertEqual(compare(proof),"unknown")
