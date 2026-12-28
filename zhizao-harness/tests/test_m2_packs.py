"""Package arithmetic from selected marketplace evidence, through both exports."""
import csv
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import StringIO
import unittest

from zhizao import m2_fit, m2_packs, m2_study, m2_study_vision, m6_trial, m6_workshop


def detail(selected,**changes):
    value=dict(selected=selected,options=[selected],fields=[],verdict="candidate",unknown=[],
               observed_at=datetime.now(timezone.utc).isoformat(),version="a"*64,
               sku_review=dict(status="confirmed",groups=[dict(name="包装",selected=selected,options=[selected])]))
    value.update(changes)
    return value


class Packs(unittest.TestCase):
    def test_only_exact_units_and_whole_packages(self):
        for qty,label,expected in [
                ("12 颗","M3×8 5颗/包",(5,3,3,"包")),
                ("6颗","不锈钢（１０颗装）",(10,1,4,"包")),
                ("20 根","每袋含 10 根",(10,2,0,"袋")),
                ("3套","2套一盒",(2,2,1,"盒")),
                ("6颗","5颗",(5,2,4,"包"))]:
            with self.subTest(label=label):
                p=m2_packs.estimate(qty,detail(label))
                self.assertEqual(tuple(p[k] for k in ("units_per_pack","pack_count","surplus_units","pack_unit")),expected)
                self.assertEqual(p["source"],"页面所选款式")
        for qty in ("6个","5颗+2根","6盒","6","0颗","1.5颗","±2颗","1-3颗"):
            self.assertIsNone(m2_packs.estimate(qty,detail("10颗/袋")),qty)

    def test_individual_fastener_units_and_negative_evidence(self):
        p=m2_packs.estimate("6颗",detail("自攻螺钉 10枚装"))
        self.assertEqual((p["pack_count"],p["surplus_units"],p["piece_unit"]),(1,4,"枚"))
        for text in ("每包10颗，不含螺钉","10枚装 不包括螺丝","10枚装另购","不含配件 10颗/袋","空盒 每盒10颗"):
            self.assertIsNone(m2_packs.estimate("6颗",detail(text)))
        groups=[dict(name="内容",selected="需自备螺钉",options=["需自备螺钉"]),
                dict(name="包装",selected="10枚装",options=["10枚装"])]
        d=detail("内容=需自备螺钉 | 包装=10枚装",sku_review=dict(status="confirmed",groups=groups))
        self.assertIsNone(m2_packs.estimate("6颗",d))
        self.assertIsNone(m2_packs.estimate("6套",detail("10枚装")))

    def test_ambiguous_amounts_and_mixed_products(self):
        for label in ("M3×8","2×10颗/包","10颗/包×2","10颗/包 2包","5~10颗装","约10颗装","5-10颗/包",
                      "每包10颗或20颗","10颗装+赠2颗","10颗/袋 20颗/袋","10颗/袋起售","1,000颗装",
                      "10颗装 混装","10颗/袋 螺母5颗","10颗/包 另配螺母","5.5颗装","2包邮"):
            self.assertIsNone(m2_packs.estimate("6颗",detail(label)),label)

    def test_exact_multigroup_readback_and_compaction(self):
        groups=[dict(name="规格",selected="M3×8",options=["M3×8","M3×12"]),
                dict(name="包装",selected="10颗装",options=["10颗装","50颗装"])]
        d=detail("规格=M3×8 | 包装=10颗装",sku_review=dict(status="confirmed",groups=groups))
        self.assertEqual(m2_packs.estimate("14颗",d)["pack_count"],2)
        d.pop("options")
        self.assertEqual(m2_packs.estimate("14颗",d)["pack_count"],2)
        groups[1]["selected"]="50颗装"
        self.assertIsNone(m2_packs.estimate("14颗",d))

    def test_structured_fields_require_same_variant_source_and_unambiguous_quantity(self):
        row=dict(name="每袋数量",variant="加长型",value="10",unit="颗",source="参数表第1行",quote="加长型 每袋数量 10颗")
        request=dict(parameters={row["source"]:row["quote"]},images=[],selected="加长型",options=[{"label":"加长型"}])
        checked=m2_study_vision._evidence(row,request)
        d=detail("加长型",fields=[checked])
        res=m2_packs.estimate("15颗",d)
        self.assertEqual((res["pack_unit"],res["pack_count"],res["source"]),("袋",2,"参数表第1行"))
        for invalid in (dict(variant="标准版"),dict(variant=""),dict(name="库存"),dict(source="标题"),
                        dict(quote="加长型 每袋数量 110颗"),dict(quote="其他款 每袋数量 10颗"),dict(unit="枚")):
            self.assertIsNone(m2_packs.estimate("15颗",detail("加长型",fields=[dict(row,**invalid)])),invalid)
        d["fields"].append(dict(row,value="20",source="详情图2",quote="加长型 每袋数量 20颗"))
        self.assertIsNone(m2_packs.estimate("15颗",d))
        field=dict(row,variant="5颗/包",quote="5颗/包 每袋数量 10颗")
        self.assertIsNone(m2_packs.estimate("15颗",detail("5颗/包",fields=[field])))

    def test_no_title_search_other_variants_or_stale_proofs(self):
        d=detail("原色",options=["原色","10颗/包"],title="10颗/包",query="10颗/包",parameters=["包装 10颗/包"])
        self.assertIsNone(m2_packs.estimate("6颗",d))
        for invalid in (dict(selected=""),dict(options=["5颗装"]),dict(selection={"requested":"5颗装"}),
                        dict(stale=True),dict(search_expired=True),dict(verdict="reject"),dict(version=""),
                        dict(sku_review={"status":"unconfirmed"}),dict(unknown=["包装数量的数值有冲突"])):
            d=detail("10颗装")
            d.update(invalid)
            self.assertIsNone(m2_packs.estimate("6颗",d),invalid)

    def test_pack_never_verifies_an_interface_or_reuses_a_historical_result(self):
        item=dict(name="螺钉",part="screw",quantity="6颗",query="螺钉 80颗装",specs=[],detail="")
        ctx=m2_fit.context(item,dict(items=[item],interfaces={},checks=[],design={},requests=[]))
        for stage in ("read","historical"):
            study=dict(choices=[dict(title="标题写 50颗装",url="item",detail=detail("10颗装"))],stage=stage,revision=4)
            result=m2_fit.review(study,ctx)
            self.assertFalse(result["verified"])
            review=result["choices"][0]["review"]
            if stage=="read":
                self.assertEqual(review["package"]["surplus_units"],4)
                self.assertEqual(review["status"],"blocked")
            else:
                self.assertNotIn("package",review)

    def test_verified_workshop_and_csv_keep_required_units_distinct_from_packages(self):
        item=dict(name="扎带",part="tie",quantity="10条",query="扎带",specs=[],detail="")
        study=dict(order="test",revision=4,binding=m2_study.binding(item),stage="read",
                   verified=True,review={"status":"verified"},
                   platform="JD",version="3"*64,observed_at=datetime.now(timezone.utc).isoformat(),
                   choices=[dict(url="https://item.jd.com/314.html",review={"status":"verified"},detail=detail("5条/袋"))])
        work=dict(revision=4,order_id="test",source_items=[item],sourcing={"part:tie":{"study":m2_study.compact(study)}})
        rows=m6_workshop._buy(work,4)
        self.assertEqual((rows[0]["needed"],rows[0]["pack_count"],rows[0]["surplus_units"]),("10条",2,0))
        out=[]
        m6_workshop._materials(out,dict(inventory=[],buy=rows,budget={"status":"not_requested"}))
        self.assertIn("每袋 5 条，需 2 袋，余 0 条","".join(out))
        cells=next(csv.DictReader(StringIO(m6_trial._bill(rows).decode("utf-8-sig"))))
        self.assertEqual([cells[key] for key in ("用量","每包数量","包装数","余量","包装依据","单价（元）")],
                         ["10条","5 条/袋","2 袋","0 条","页面所选款式","待核价"])
        for key in ("age","batch","binding","pending"):
            other=deepcopy(work)
            study=other["sourcing"]["part:tie"]["study"]
            if key=="age":
                study["choices"][0]["detail"]["observed_at"]=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
            if key=="batch":
                other["order_id"]="another"
            if key=="binding":
                other["source_items"][0]["quantity"]="20条"
            if key=="pending":
                study["review"]["status"]="blocked"
            rows=m6_workshop._buy(other,4)
            self.assertIsNone(rows[0]["pack_count"],key)
            self.assertEqual(next(csv.DictReader(StringIO(m6_trial._bill(rows).decode("utf-8-sig"))))["包装数"],"待核对")
