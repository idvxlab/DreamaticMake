"""Rebuild design advice from the current bound option. No model or live platform."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from zhizao import m1, m2_fit as fit, m2_resources, m2_sources, m2_study_sources as sources
from zhizao import m2_visual_catalog as tech, m2_visible_section as visible
from zhizao.m1_rules import digest
from test_m2_panasonic import CODE, OTHER, URL, sample
from test_m2_variant_review import context as capacitor
from test_m2_control_fit import context as controls


def detail(*rows,code=CODE):
    table=dict(link="https://item.jd.com/2024.html",title="参数测试 "+code,selected=code,
               options=[code,OTHER],sections=[dict(heading=code,lines=list(rows)),
               dict(heading=OTHER,lines=["说明：另一款"])])
    claims=visible.extract(table,code,"JD")
    assert claims
    data=dict(version=digest(claims),table_digest=digest(table),table=table)
    return claims,tech._detail(data,claims)


def fresh(d,**kw):
    return dict(revision=5,stage="read",choices=[dict(url="https://item.jd.com/2024.html",detail=d)],**kw)


class VariantFollowup(TestCase):
    def test_advice_is_local_bounded_and_contains_no_free_form_geometry_or_wiring_notes(self):
        from zhizao.m2_variant_review import reference
        ctx=controls("control")
        ctx["installation"]["slot"]["access"]="机密笔记"
        self.assertIn("GPIO7 PWM 输出",reference(ctx))
        self.assertIn("VSYS 供电 5 V",reference(ctx))
        self.assertNotIn("机密",str(reference(ctx)))
        servo=controls("motion")
        self.assertIn("舵机帧频 50 Hz",reference(servo))
        self.assertIn("控制脉宽 1050–1820 μs",reference(servo))
        cap=capacitor()
        self.assertEqual(reference(cap),["预留空间 10 × 10 × 16 mm"])
        cap["part"]="other"
        self.assertFalse(reference(cap))
        self.get.assert_not_called()

    def setUp(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        self.store=m1.Store(root/"switch")
        self.enterContext(patch.object(m2_resources,"library",return_value=root/"specs"))
        self.get=self.enterContext(patch.object(m2_sources,"fetch",return_value=sample().encode()))

    def test_maker_lookup_follows_readback_only_and_keeps_the_body_separate(self):
        ctx=capacitor()
        claims,d=detail("厂家料号："+CODE,"电容量：470μF")
        def collect(online):
            work=dict(revision=5,tool_history=[],offline=not online,readonly=True)
            return tech._collect(self.store,work,d,ctx,lambda:None,lambda **_:None)
        self.assertEqual(collect(False),[])
        self.get.assert_not_called()
        ptr,=collect(True)
        info,_=tech._verified(self.store,ptr,d,claims,ctx)
        self.assertEqual(info["status"],"matched")
        self.assertEqual(info["body_review"]["status"],"check")
        self.assertEqual([r["status"] for r in info["checks"]],["pass","pass"])
        for quote in ("本体直径：17mm","本体长：18mm","额定电压：25V","容量：1000μF"):
            other,offer=detail("厂家料号："+CODE,quote)
            check,_=tech._verified(self.store,ptr,offer,other,ctx)
            self.assertEqual(check["status"],"conflict",quote)
            self.assertNotIn("body_review",check)
        for extra in ("本体长：不详","本体外径：8mm"):
            other,offer=detail("厂家料号："+CODE,"本体直径：17mm",extra)
            check,_=tech._verified(self.store,ptr,offer,other,ctx)
            self.assertEqual(check["status"],"conflict",extra)
            self.assertNotIn("body_review",check)
        self.assertEqual(len(collect(False)),1)
        self.get.assert_called_once()
        self.assertEqual(self.get.call_args.args[0],URL)
        operation=sources._operation(self.store,ptr,("read","document"))
        doc=sources._evidence(operation,CODE)
        doc.update(matched=True,choice_url=claims["link"],choice_version=d["version"],selected=CODE)
        record=fresh(d)
        research=dict(revision=5,documents=[doc])
        result=fit.review(record,ctx,research)
        self.assertFalse(result["verified"])
        follow=result["review"]["design_followup"]
        self.assertEqual(follow["design_reviews"][0]["basis"],"manufacturer")
        self.assertFalse(follow["needs_geometry"])
        self.assertNotIn("dimensions",result["choices"][0]["review"])
        self.assertIn("电容引脚、绝缘和泄压空间",result["review"]["gaps"])
        other=fit.review(fresh(d),ctx,dict(revision=4,documents=[doc]))
        self.assertNotIn("design_reviews",other["review"]["design_followup"])
        self.assertTrue(all(c["status"]=="unknown" for c in other["choices"][0]["review"]["checks"]))

    def test_control_conflict_can_trigger_revision_only_for_current_unique_candidate(self):
        ctx=controls("control")
        _,d=detail("GPIO7 PWM输出：否",code="短款")
        result=fit.review(fresh(d),ctx)["review"]
        plan=result["design_followup"]
        self.assertTrue(plan["needs_control_review"])
        self.assertEqual(plan["choice_version"],d["version"])
        self.assertEqual(plan["design_reviews"][0]["basis"],"merchant")
        self.assertIn("GPIO7",result["next"])
        self.assertNotIn("GPIO7 PWM输出：否",str(plan))
        mutations=[dict(stale=True),dict(search_expired=True),dict(section="invalid"),dict(selection={"requested":"另一款"}),
                   dict(version=""),dict(section={**d["section"],"variant":"不同款"}),
                   dict(section={**d["section"],"rows":8}),dict(sku_review={})]
        for edit in mutations:
            with self.subTest(edit=edit):
                target=fresh({**deepcopy(d),**edit})
                self.assertNotIn("needs_control_review",fit.review(target,ctx)["review"]["design_followup"])
        two=fresh(d)
        two["choices"].append(deepcopy(two["choices"][0]))
        self.assertNotIn("design_reviews",fit.review(two,ctx)["review"]["design_followup"])

    def test_a_merchant_contradiction_cannot_be_lost_when_the_model_omits_a_field(self):
        ctx=capacitor()
        _,d=detail("电容量：470μF","额定电压：6.3V")
        self.assertTrue(all(f["name"]!="额定电压" for f in d["fields"]))
        result=fit.review(fresh(d),ctx)
        self.assertEqual(result["review"]["status"],"mismatch")
        self.assertTrue(any(c["key"]=="withstand_voltage" and c["status"]=="fail"
                            for c in result["choices"][0]["review"]["checks"]))
        self.get.assert_not_called()
