"""Replay a selected fastener's own visible section, without web or model calls."""
from copy import deepcopy
from unittest import TestCase

from zhizao import m2_fit, m2_visible_section
from zhizao.m2_visual_assessment import assess


def context(*,machined=False):
    item=dict(name="窄头自攻螺钉",part="",quantity="2颗",specs=[])
    if machined:
        item["specs"]=[dict(value="毛坯头径4.4mm",basis="design"),
                       dict(value="加工后头径3.5至3.6mm",basis="design")]
    hardware=dict(name=item["name"],line=1,kind="self_tap",diameter_mm=2.6,length_mm=8,
                  head_diameter_mm=3.6 if machined else 4.4,head_height_mm=1.6)
    design=dict(systems=dict(fasteners=[hardware]),layout={"slots":[]})
    return m2_fit.context(item,dict(items=[item],design=design,requests=[],checks=[],interfaces={}))


def replay(*lines,variant="小盘头 ST2.6×8"):
    other="另一款 6号"
    table=dict(link="https://item.jd.com/7654231.html",title="多规格紧固件 "+variant,
               options=[variant,other],selected=variant,
               sections=[dict(heading=other,lines=["头径：10mm","头高：5mm","螺纹类型：机牙"]),
                         dict(heading=variant,lines=list(lines))])
    result=m2_visible_section.extract(table,variant,"JD")
    assert result is not None
    return result


def by_key(review):
    return {c["key"]:c for c in review["checks"]}


class FastenerVisual(TestCase):
    def test_all_five_features_are_scoped_and_cited_without_granting_approval(self):
        quotes=["型号：ST2.6×8","头部直径（mm）：4.4","头高：0.16cm","杆径：Φ2.6mm",
                "头下长度：8毫米","螺纹类型：自攻牙","每包数量：50颗"]
        evidence,ctx=replay(*quotes),context()
        frozen=deepcopy((evidence,ctx))
        result=assess(evidence,ctx)
        self.assertEqual((evidence,ctx),frozen)
        self.assertEqual(result["status"],"blocked")
        self.assertEqual(len(result["gaps"]),5)
        checks=by_key(result)
        for i,key in enumerate(("head_diameter","head_height","diameter","length","self_tapping"),1):
            check=checks[key]
            self.assertEqual(check["status"],"unknown")
            self.assertEqual(check["quotes"],[quotes[i]])
            self.assertIn("仅有商家声明",check["evidence"])
            self.assertIn(f"第{i+1}行",check["source"])
        self.assertNotIn("10mm",str(result))

    def test_mismatches_cite_the_selected_value_and_signed_difference(self):
        for key,row,difference in (("head_diameter","头径：4.9mm","偏大 0.5 mm"),
                                   ("head_height","螺钉头高：1.4mm","偏小 0.2 mm"),
                                   ("diameter","螺纹公称直径(mm)：3","偏大 0.4 mm"),
                                   ("length","头下长度:0.6cm","偏小 2 mm"),
                                   ("self_tapping","螺纹类型：机牙","机牙"),
                                   ("self_tapping","是否自攻：否","是否自攻：否")):
            with self.subTest(row=row):
                result=assess(replay(row),context())
                self.assertEqual(result["status"],"mismatch")
                self.assertIn(difference,result["summary"])
                self.assertEqual(by_key(result)[key]["quotes"],[row])
                self.assertEqual(by_key(result)[key]["status"],"fail")

    def test_no_claim_from_packing_promotions_codes_other_dimensions_or_mixed_variants(self):
        for row in ("每包长度：40mm","箱装尺寸：10×30×40mm","总长：9.6mm","螺纹长度：5mm",
                    "外形尺寸（长×宽×高）：12×5×5mm","轴径：3mm","光杆直径：4mm",
                    "贴合孔径：2.1mm","螺帽对边：7mm","推荐头径：5mm","广告：自攻强度高",
                    "螺纹类型：机牙/自攻牙","头径：4.9mm或5mm","头高：约2.4mm",
                    "头径(mm)：0.5cm","头下长度：6","头径：5mm±0.2mm","型号：ST2.6×8",
                    "加工后头径：3.6mm","毛坯头径：5.4mm"):
            with self.subTest(row=row):
                result=assess(replay(row),context())
                self.assertEqual(result["status"],"blocked")
                self.assertFalse(any("仅有商家声明" in r["evidence"] for r in result["checks"]))
        for extra in ("型号：ST2.6×12","规格：ST2.6×10","对应型号：A23","备注：多种规格随机发","说明：尺寸仅供参考",
                      "测量对象：包装","规格：M2.6×6/8"):
            with self.subTest(extra=extra):
                result=assess(replay("头径：4.9mm",extra),context())
                self.assertEqual(result["status"],"blocked")
                self.assertTrue(result["notes"])
                self.assertFalse(any(c["quotes"] for c in result["checks"]))
        for variant in ("混装自攻钉","多规格任选","ST2.6×8/ST2.6×10","毛坯 2.6×8","宣传示例"):
            self.assertEqual(assess(replay("头径：4.9mm",variant=variant),context())["status"],"blocked")

    def test_one_ambiguous_dimension_does_not_hide_an_independent_conflict(self):
        result=assess(replay("头径：4.9mm","头部直径：4.4mm","头下长度：6mm","螺纹类型：机牙",
                             "自攻螺纹：是"),context())
        checks=by_key(result)
        self.assertEqual(checks["head_diameter"]["status"],"unknown")
        self.assertEqual(checks["self_tapping"]["status"],"unknown")
        self.assertEqual(checks["length"]["status"],"fail")
        self.assertEqual(result["status"],"mismatch")
        self.assertEqual(len(checks["head_diameter"]["quotes"]),2)

    def test_purchase_stock_is_not_the_post_machining_acceptance_interval(self):
        ctx=context(machined=True)
        result=assess(replay("毛坯头径：4.4mm","加工后头径：3.6mm","毛坯杆径：2.6mm"),ctx)
        head=by_key(result)["head_diameter"]
        self.assertEqual(head["label"],"头部直径=4.4 mm")
        self.assertEqual(head["quotes"],["毛坯头径：4.4mm"])
        self.assertEqual(result["status"],"blocked")
        self.assertIn("3.5～3.6 mm","".join(result["notes"]))
        self.assertIn("逐件实测","".join(result["notes"]))
        self.assertEqual(assess(replay("毛坯头径：3.6mm"),ctx)["status"],"mismatch")
        self.assertFalse(by_key(assess(replay("加工后头径：3.8mm"),ctx))["head_diameter"]["quotes"])
        result=assess(replay("头径：3.6mm","测量对象：加工后成品"),ctx)
        self.assertEqual(result["status"],"blocked")
        self.assertFalse(by_key(result)["head_diameter"]["quotes"])

    def test_assumptions_are_not_hard_requirements(self):
        ctx=context()
        for r in ctx["requirements"]:
            r.update(hard=False,basis="assumption")
        result=assess(replay("头径：8mm","螺纹类型：机牙"),ctx)
        self.assertEqual(result["status"],"blocked")
        self.assertEqual(result["checks"],[])
