"""Offline procurement checks for the contact bound to the current control input."""
from copy import deepcopy
from unittest import TestCase

import test_m2_manufacturer_ratings as ratings
from zhizao import m2_fit, m2_requirements, m2_sourcing, m2_visible_section
from zhizao.m2_visual_assessment import assess


def fixture():
    item=dict(part="trigger",name="常开自复位按钮",quantity="1个",query="常开自复位按钮",urls=[],specified="",
              specs=[dict(basis="design",value="常开瞬时型"),dict(basis="assumption",value="螺纹安装径12mm"),
                     dict(basis="assumption",value="可夹持5mm厚面板")],
              detail="黑色无源干接点，随附锁紧螺母1枚，含端子预留19×30×19mm。核对夹厚、按压力及NO、COM。")
    gate=dict(part="trigger",port="NO",pin=14,mode="once_low",cycles=3,dry_contact=True)
    control=dict(controller="controller",enable=gate,outputs=[dict(part="drive",port="PWM",pin=15,kind="servo")])
    systems=dict(control=control,components=[dict(part="controller",role="controller",v=5,logic_v=3.3)])
    design=dict(systems=systems,layout=dict(slots=[dict(part="trigger",size=[19,30,19],mount="panel")]))
    return item,dict(design=design,items=[item],requests=[],checks=[],interfaces={})


def hard(item,values):
    rows=m2_requirements.build(item,**values)["requirements"]
    return {r["key"]:r for r in rows if r["hard"]}


def replay(ctx,*rows):
    table=dict(link="https://item.jd.com/7654231.html",title="常开按钮 无源干接点 A款",
               options=["A款","B款"],selected="A款",
               sections=[dict(heading="B款",lines=["无源触点：否","常开自复位：否"]),
                         dict(heading="A款",lines=["常开自复位：是",*rows])])
    evidence=m2_visible_section.extract(table,"A款","JD")
    assert evidence
    return assess(evidence,ctx)


class DryContact(TestCase):
    def test_exact_input_adds_a_contact_check_without_copying_mechanical_assumptions(self):
        item,values=fixture()
        before=deepcopy((item,values))
        query,ctx=m2_sourcing.search_plan(item,values,{})
        self.assertNotRegex(query,r"12mm|5mm|19|30|GPIO|COM")
        self.assertCountEqual([r["key"] for r in ctx["requirements"] if r["hard"]],["switch_contact","dry_contact"])
        dry=hard(item,values)["dry_contact"]
        self.assertEqual((dry["label"],dry["source"],dry["basis"]),("无源触点","本版控制输入接线","design"))
        self.assertEqual((item,values),before)
        item["specs"].append(dict(value="干接点",basis="user"))
        self.assertEqual(hard(item,values)["dry_contact"]["basis"],"user")

    def test_no_inference_from_a_category_active_low_or_unrelated_component(self):
        item,values=fixture()
        for part in ("","controller","drive","trigger2"):
            with self.subTest(part=part):
                self.assertNotIn("dry_contact",hard(dict(item,part=part),values))
        for update in (dict(dry_contact=False),dict(dry_contact=1),dict(dry_contact="yes"),
                       dict(port="NC"),dict(mode="while_high"),dict(part="trigger2")):
            with self.subTest(update=update):
                changed=deepcopy(values)
                changed["design"]["systems"]["control"]["enable"].update(update)
                self.assertNotIn("dry_contact",hard(item,changed))
        systems=values["design"]["systems"]
        systems["components"].append(dict(part="trigger",role="sensor",logic_v=3.3))
        self.assertNotIn("dry_contact",hard(item,values))
        systems["components"].pop()
        del systems["control"]["enable"]["dry_contact"]
        self.assertNotIn("dry_contact",hard(item,values))

    def test_no_contact_does_not_imply_a_momentary_action_and_a_power_switch_is_separate(self):
        item,values=fixture()
        item.update(name="接点",detail="",specs=[])
        self.assertEqual(set(hard(item,values)),{"normally_open","dry_contact"})
        systems=values["design"]["systems"]
        systems["control"]={}
        for role,want in (("switch",{"dry_contact"}),("inline_switch",set()),("sensor",set())):
            with self.subTest(role=role):
                systems["components"]=[dict(role=role,part="trigger")]
                self.assertEqual(set(hard(item,values)),want)

    def test_negative_claims_reject_only_the_bound_variant_and_positive_claims_stay_unverified(self):
        item,values=fixture()
        ctx=m2_fit.context(item,values)
        for label in ("无源触点","干接点","无源干接点","干触点","Dry contact","Potential-free contact","Volt-free contact"):
            with self.subTest(label=label):
                quote=label+"：否"
                result=replay(ctx,quote)
                self.assertEqual(result["status"],"mismatch")
                failure,=[r for r in result["checks"] if r["status"]=="fail"]
                self.assertEqual((failure["key"],failure["quotes"]),("dry_contact",[quote]))
                self.assertIn("A款",failure["source"])
        result=replay(ctx,"干接点：是")
        self.assertEqual(result["status"],"blocked")
        self.assertTrue(all("仅有商家声明" in c["evidence"] for c in result["checks"]))

    def test_contact_position_cannot_hide_an_explicit_powered_output(self):
        item,values=fixture()
        ctx=m2_fit.context(item,values)
        for kind in ("NO","常开","NC","常闭"):
            with self.subTest(kind=kind):
                result=replay(ctx,"触点类型："+kind,"无源触点：否")
                self.assertEqual(result["status"],"mismatch")
                failure,=[r for r in result["checks"] if r["key"]=="dry_contact"]
                self.assertEqual(failure["quotes"],["无源触点：否"])

    def test_ambiguous_or_neighbouring_labels_are_not_contact_evidence(self):
        item,values=fixture()
        ctx=m2_fit.context(item,values)
        for rows in (("常开触点：是","触点类型：NO"),("兼容干接点输入：是",),("带灯：否",),
                     ("干接点：有源或无源可选",),("干触点：是","无源触点：否"),("NO：是","COM：是")):
            with self.subTest(rows=rows):
                result=replay(ctx,*rows)
                self.assertEqual(result["status"],"blocked")
                dry,=[r for r in result["checks"] if r["key"]=="dry_contact"]
                self.assertNotIn("仅有商家声明",dry["evidence"])

    def test_selected_manufacturer_evidence_must_cover_both_action_and_isolation(self):
        receipt=ratings.ManufacturerRatings()
        self.addCleanup(receipt.doCleanups)
        receipt.setUp()
        self.addCleanup(receipt.tearDown)
        item,values=fixture()
        systems=values["design"]["systems"]
        def status(*rows):
            report=receipt.observe(*rows)
            return receipt.purchase(report,"常开瞬时型",part=item["part"],systems=systems)["status"]
        action="Normally open momentary contact: yes"
        self.assertEqual(status(action),"blocked")
        self.assertEqual(status("Dry contact: yes"),"blocked")
        self.assertEqual(status(action,"Dry contact: no"),"mismatch")
        self.assertEqual(status(action,"Dry contact: yes"),"verified")
