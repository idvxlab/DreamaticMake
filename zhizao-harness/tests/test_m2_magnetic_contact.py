"""Selected merchant actions have a physical reference. NO/NC alone do not."""
from copy import deepcopy
from unittest import TestCase

from test_m2_control_fit import context as wired
from zhizao import m2_decision, m2_desktop_review, m2_fit, m2_variant_review


def context(name="柜门干簧管",specs=()):
    design=deepcopy(wired("control")["installation"]["design"])
    design["systems"]["control"]["enable"].update(dry_contact=True,mode="once_low")
    design["parts"].append(dict(id="toggle",name=name))
    item=dict(part="toggle",name=name,specs=list(specs))
    return m2_fit.context(item,dict(items=[item],design=design,checks=[],requests=[],interfaces={}))


SKU="白色常闭型合并时导通（整套）"
ACTION="磁铁靠近开关时开关信号导通，磁铁离开时开关信号断开"


def assess(rows, *, ctx=None, variant=SKU, **kw):
    report=m2_decision.from_rows(ctx or context(),variant=variant,rows=rows,**kw)
    return report,{c["key"]:c for c in report["checks"]}


class MagneticContact(TestCase):
    def test_only_independently_bound_action_from_a_drawing_can_reach_the_decision(self):
        other="白色常开型合并时断开（整套）"
        sheet=m2_desktop_review.sheet_rows([
            dict(page=1,scope="variant",heading=SKU,field="工作原理",value=ACTION),
            dict(page=1,scope="variant",heading=other,field="工作原理",value="靠近断开、远离导通"),
            dict(page=2,scope="listing",heading="产品说明",field="触点类型",value="干接点"),
        ],[1,2])
        for verified,expected in (([1,2],"conditional"),([2],"hold"),([],"hold")):
            rows,heading,shared=m2_desktop_review.split_evidence(
                sheet,dict(indices=[1,2,3],variant_indices=verified),SKU,[other])
            self.assertEqual(len(shared),1)
            report,checks=assess(rows,heading=heading)
            self.assertEqual(report["decision"]["status"],expected)
            self.assertFalse(checks["dry_contact"].get("comparison"))

    def test_same_variant_two_states_outweigh_label_without_certifying_dry_contact(self):
        for ctx in (context(),context(specs=[dict(value="常开无源触点",basis="design")])):
            report,c=assess({"触点类型":"常闭","工作原理":ACTION},ctx=ctx)
            self.assertEqual(report["decision"]["status"],"conditional")
            self.assertFalse(report["decision"]["requirements_verified"])
            self.assertEqual(c["normally_open"]["comparison"],"merchant")
            self.assertEqual(c["normally_open"]["status"],"unknown")
            self.assertIn("靠近导通、远离断开",c["normally_open"]["evidence"])
            self.assertEqual(len(c["normally_open"]["quotes"]),1)
            self.assertFalse(c["dry_contact"].get("comparison"))

    def test_split_rows_and_partial_readings(self):
        near={"开关形式":"NC---常闭型: 门磁合并的时候是导通状态"}
        _,c=assess(near)
        self.assertIn("远离时通断待核实",c["normally_open"]["evidence"])
        self.assertNotIn("comparison",c["normally_open"])
        _,c=assess({**near,"磁铁移开时":"断开"})
        self.assertEqual(c["normally_open"]["comparison"],"merchant")
        self.assertEqual(len(c["normally_open"]["quotes"]),2)

    def test_wrong_action_is_a_mismatch_even_if_label_says_no(self):
        for rows in ({"开关形式":"NO---- 常开型：门磁合并的时候是断开状态"},
                     {"触点形式":"NO","磁铁靠近时":"不导通","磁铁离开时":"闭合"},
                     {"磁铁远离":"导通"}):
            report,c=assess(rows,variant="白色常开型")
            self.assertEqual(c["normally_open"]["status"],"fail")
            self.assertEqual(report["decision"]["status"],"reject")

    def test_conflicting_readings_do_not_promote_or_reject(self):
        for rows in ({"工作方式":ACTION,"磁铁分离时":"接通"},
                     {"通断状态":"靠近导通、靠近断开"}):
            _,c=assess(rows)
            self.assertEqual(c["normally_open"]["comparison"],"conflict")
            self.assertEqual(c["normally_open"]["status"],"unknown")

    def test_no_switch_name_title_neighbouring_sku_or_generic_diagram_as_proof(self):
        for kw in (dict(rows={"触点类型":"常闭","开关形式":"NC"}),
                   dict(rows={"触点形式":"常开","常开触点":"有"}),
                   dict(rows={"商品标题":ACTION,"款式名":SKU}),
                   dict(rows={"原理图示例":ACTION,"说明":ACTION}),
                   dict(rows={"工作方式":"可能靠近导通，远离断开"}),
                   dict(rows={"工作原理":ACTION,"款式":"另一款"}),
                   dict(rows={"工作原理":ACTION,"备注":"常开或常闭任选"}),
                   dict(rows={"工作原理":ACTION},heading="黑色常开型"),
                   dict(rows={"开关形式":"NO---常开型：靠近导通、远离断开"}),
                   dict(rows=[dict(field="工作原理",value=ACTION,variant="其他款")]),
                   dict(rows=[dict(field="工作原理",value=ACTION,scope="listing")]),
                   dict(rows={"工作原理":ACTION},fresh=False)):
            with self.subTest(kw=kw):
                _,c=assess(**kw)
                self.assertEqual(c["normally_open"]["status"],"unknown")
                self.assertNotIn("comparison",c["normally_open"])
                self.assertFalse(c["normally_open"]["source"])

    def test_bare_catalogue_position_and_nonmagnetic_regression(self):
        for name in ("柜门干簧管","复位按钮"):
            ctx=context(name)
            rule=next(r for r in ctx["requirements"] if r["key"]=="normally_open")
            for value in (True,False):
                fact=dict(key="normally_open",value=value,unit="",authoritative=True,source="触点类型")
                expected="unknown" if name=="柜门干簧管" else ("pass" if value else "fail")
                self.assertEqual(m2_fit._check(rule,[fact])["status"],expected)
        _,c=assess({"触点类型":"常闭","工作原理":ACTION},ctx=context("按钮"),variant="复位按钮")
        self.assertEqual(c["normally_open"]["status"],"fail")
        _,c=assess({"触点类型":"常开"},ctx=context("按钮"),variant="复位按钮")
        self.assertEqual(c["normally_open"]["comparison"],"merchant")

    def test_sku_ranking_and_detail_agree(self):
        ctx=context()
        rule=next(r for r in ctx["requirements"] if r["key"]=="normally_open")
        for text,covered,conflict in ((ACTION,True,False),("合并时导通",False,False),
                                      ("合并时断开",True,True),("合并时导通，合并时断开",False,False)):
            evidence=dict(heading=SKU,variant=SKU,quotes=["触点形式："+text])
            seen,rejected,_=m2_variant_review._observed(evidence,ctx,[rule])
            self.assertEqual(rule["label"] in seen,covered)
            self.assertEqual(rule["label"] in rejected,conflict)
        _,c=assess({"触点形式":ACTION,"触点类型":"干接点"})
        self.assertEqual(c["dry_contact"]["comparison"],"merchant")
