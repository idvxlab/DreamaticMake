"""Unbound catalogue keys never verify a SKU, including on receipt replay."""
from copy import deepcopy
import json
from unittest import TestCase

import test_m2_study_sources as fixture
from zhizao import m2_fit, m2_sources, m2_study_sources as sources, m2_study_vision as vision


def product(code,*,label="整件型号",selected="",variant="",quote=None):
    item=fixture.candidate(code,selected=selected)
    detail=item["detail"]
    detail["fields"]=[dict(name=label,value=code,unit="",variant=variant,source="详情图1",quote=quote or code)]
    if selected:
        detail["sku_review"]=dict(status="confirmed",groups=[
            dict(name="套餐类型",selected=selected,options=[selected])],actions=["kept"],observations=[])
    return item


class ModelHints(TestCase):
    def host(self):
        # Reuse the isolated source fixture without duplicating its tests.
        case=fixture.StudySources()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_catalog_index_preserves_model_punctuation_only_in_the_exact_path(self):
        code="AB32-S3-Pico"
        url="https://www.waveshare.com/ab32-s3-pico.htm"
        markup="<loc>"+url+"</loc><loc>"+url.replace(".htm","-w.htm")+"</loc>"
        rows=list(m2_sources._index_rows("Waveshare",markup))
        self.assertEqual(rows[0][1],"ab32 s3 pico")
        hits=m2_sources.discover("Waveshare",code,lambda site,fetch:rows)
        self.assertEqual([r["url"] for _,r in hits if sources._lead(r,code)],[url])
        for target in (url.replace("-",""),url.replace(".htm","-pro.htm"),url+"?id=1",
                       url.replace("www.waveshare.com","www.waveshare.com.example")):
            self.assertFalse(sources._lead(dict(url=target,publisher="Waveshare",title=code),code))

    @staticmethod
    def catalog_page(title="AB32-S3-Pico",record=None,extra=""):
        data={"@type":"Product","sku":"12349","name":title,"brand":{"name":"Waveshare"}}
        data.update(record or {})
        return (f'<h1>{title}</h1><script type="application/ld+json">{json.dumps(data)}</script>{extra}'
                '<div>Specifications</div><table><tr><th>Width</th><td>20 mm</td>'
                '<th>Operating voltage</th><td>5 V</td></tr></table>').encode()

    def test_catalog_model_keeps_verified_sku_and_version_through_lookup_and_replay(self):
        case=self.host()
        code="AB32-S3-Pico"
        url="https://www.waveshare.com/ab32-s3-pico.htm"
        case.search.side_effect=None
        case.search.return_value=([dict(url=url,publisher="Waveshare",title="ab32 s3 pico")],[])
        case.fetch.side_effect=None
        case.fetch.return_value=self.catalog_page().replace(b"</table>",
            b"<tr><th>Model</th><td>AB32-S3-Pico</td><th>Length</th><td>35 mm</td></tr></table>")
        chosen=product(code,selected=code,variant=code)
        report=case.lookup(chosen)
        self.assertEqual(case.names(),["knowledge","search","read"])
        case.fetch.assert_called_once_with(url)
        doc=report["documents"][0]
        self.assertEqual((doc["model"],doc["catalog_model"],doc["url"]),(code,"Waveshare #12349",url))
        self.assertTrue(doc["matched"])
        self.assertEqual(doc["selected"],code)
        self.assertEqual(doc["choice_version"],chosen["detail"]["version"])
        case.state["work"]["offline"]=True
        unknown=product(code,selected="标准")
        unbound=case.lookup(unknown)
        self.assertEqual(case.names()[-2:],["knowledge","document"])
        self.assertEqual(unbound["documents"][0]["fields"],[])
        self.assertFalse(unbound["documents"][0]["matched"])
        pinned=case.lookup(chosen,interface={"document":doc["version"],"url":url})
        self.assertEqual(case.names()[-1],"document")
        self.assertEqual(pinned["documents"][0]["catalog_model"],"Waveshare #12349")
        ctx=m2_fit.context(dict(case.item,detail="工作电压5V，宽度不超过20mm"),
                           dict(items=[],design={},requests=[],checks=[],interfaces={}))
        def verdict(c,report):
            study=dict(stage="read",revision=3,choices=[deepcopy(c)])
            return m2_fit.review(study,ctx,report)["verified"]
        self.assertTrue(verdict(chosen,pinned))
        self.assertFalse(verdict(unknown,unbound))
        replay=sources.resolve(case.store,pinned)
        self.assertTrue(verdict(chosen,replay))
        changed=deepcopy(pinned)
        changed["receipts"][0]["selected"]="标准"
        self.assertFalse(sources.resolve(case.store,changed)["documents"])
        case.seed(self.catalog_page(record={"sku":"12350"}),url)
        self.assertFalse(sources.resolve(case.store,pinned)["documents"])
        case.web.assert_not_called()

    def test_catalog_slug_title_or_shared_chip_alone_cannot_bind_a_board(self):
        code="AB32-S3-Pico"
        url="https://www.waveshare.com/ab32-s3-pico.htm"
        for page in (
            self.catalog_page(title=code+"-W"),self.catalog_page(record={"@type":"Accessory"}),
            self.catalog_page(record={"name":"Other Board"}),self.catalog_page(record={"mpn":"B245"}),
            self.catalog_page(record={"isVariantOf":code}),self.catalog_page(record={"brand":{"name":"Other"}}),
            self.catalog_page(extra='<script>{"sku":"9999"}</script>'),
            self.catalog_page().replace(b'</table>',b'<tr><th>Model</th><td>AB32-S3-Pico-W</td></tr></table>'),
            self.catalog_page().replace(b'</table>',b'<tr><th>Model</th><td>AB32-S3-Pico</td><td>AB32-C2</td></tr></table>'),
            self.catalog_page().replace(b'</table>',b'<tr><th>Model</th><td>AB32-S3-Pico</td><td>AB32-C2</td><td>AB32-C3</td></tr></table>'),
            self.catalog_page().replace(b'</table>',b'<tr><th>SKU:</th><td>25583</td></tr></table>'),
            self.catalog_page().replace(b'<script',b'<!--<script').replace(b'</script>',b'</script>-->'),
            self.catalog_page(record={"brand":{}},extra='<script>{"brand":{"name":"Waveshare"}}</script>')):
            case=self.host()
            case.state["work"]["offline"]=True
            case.seed(page,url)
            self.assertFalse(case.lookup(product(code,selected=code,variant=code))["documents"])
            case.search.assert_not_called()
            case.web.assert_not_called()
        case=self.host()
        case.seed(self.catalog_page(),url.replace(".htm","-w.htm"))
        self.assertFalse(case.lookup(product(code,selected=code,variant=code),
                                     requests=["只在淘宝选购零件"])["documents"])

    def test_clear_product_code_without_a_selection_is_only_a_lookup_key(self):
        for name,code,quote in (
                ("开发板型号","AB32-C3 Super Mini","AB32-C3 Super Mini"),
                ("开发板型号丝印","AB32-S3-Pico","AB32-S3-Pico"),
                ("整件型号","AB32-S3-Pico","AB32-S3-Pico 是一款微控制器开发板。"),
                ("开发板型号","BX2350-USB-A","BX2350-USB-A 迷你开发板"),
                ("整件型号","X004","塑胶齿微型数码舵机X004-90度插头")):
            with self.subTest(name=name,code=code):
                d=product(code,label=name,quote=quote)["detail"]
                d["sku_review"]=dict(status="unavailable",groups=[])
                copy=deepcopy(d)
                self.assertEqual(sources.model_hint(d),code)
                self.assertEqual(sources.identity(d),"")
                self.assertEqual(d,copy)

    def test_default_package_does_not_bind_a_model_to_a_detail_or_replayed_document(self):
        case=self.host()
        case.seed()
        p=product(fixture.MODEL,label="开发板型号",selected="标准")
        detail=p["detail"]
        request=dict(parameters={},images=["详情图1"],selected="标准",options=[dict(label="标准")])
        # Even if a model volunteers the current option, the quotation must bind it.
        f=vision._evidence(dict(detail["fields"][0],variant="标准"),request)
        self.assertEqual(f["variant"],"")
        detail["fields"]=[f]
        self.assertEqual(sources.model_hint(detail),fixture.MODEL)
        self.assertFalse(sources.identity(detail))
        report=case.lookup(p,requests=["只在淘宝选购"])
        self.assertEqual(case.names(),["knowledge","document"])
        self.assertTrue(any("线索" in a for a in report["actions"]))
        self.assertEqual(report["documents"][0]["fields"],[])
        self.assertFalse(report["documents"][0]["matched"])
        report["documents"][0]["matched"]=True
        report["receipts"][0]["matched"]=True
        replay=sources.resolve(case.store,report)
        self.assertFalse(replay["documents"][0]["matched"])
        self.assertEqual(replay["documents"][0]["fields"],[])
        case.fetch.assert_not_called()
        case.search.assert_not_called()
        case.web.assert_not_called()

    def test_verified_same_variant_and_unbound_lead_can_share_lookup_not_authority(self):
        case=self.host()
        case.seed()
        a=product(fixture.MODEL,label="开发板型号",selected="普通型")
        b=product(fixture.MODEL,label="整件型号",selected="加长型",variant="加长型",
                  quote="加长型 整件型号 "+fixture.MODEL)
        b["url"]+="2"
        self.assertEqual(sources.identity(b["detail"]),fixture.MODEL)
        report=case.lookup(a,b)
        self.assertEqual(case.names(),["knowledge","document"])
        material={d["choice_url"]:d for d in report["documents"]}
        self.assertTrue(material[b["url"]]["matched"])
        self.assertTrue(material[b["url"]]["fields"])
        self.assertFalse(material[a["url"]]["matched"])
        self.assertFalse(material[a["url"]]["fields"])
        self.assertFalse(sources.identity(dict(b["detail"],stale=True)))
        self.assertFalse(sources.identity(dict(b["detail"],search_expired=True)))
        tampered=deepcopy(report)
        for receipt in tampered["receipts"]:
            receipt["selected"]="另一款"
        self.assertFalse(sources.resolve(case.store,tampered)["documents"])

    def test_ambiguous_or_secondary_codes_never_become_queries(self):
        case=self.host()
        products=[
            product("ZX02194",label="主控芯片型号"),
            product("ZX02194",label="主控模组",selected="ZX02194"),
            product("ZX02194",label="产品型号",quote="主控芯片型号 ZX02194",selected="ZX02194"),
            product("ZX02194",label="适配型号"),
            product("ZX02194",quote="兼容 ZX02194"),
            product("ZX02194",label="配件型号"),
            product("ZX02194",quote="ZX02194-B"),
            product("ZX02194",variant="其他款",selected="标准"),
            product("M3x8"),product("100uF"),product("24V"),product("ZX02194 任意文本"),
        ]
        conflict=product("ZX02194")
        conflict["detail"]["fields"]+=product("ZX02195")["detail"]["fields"]
        products.append(conflict)
        for p in products:
            with self.subTest(field=p["detail"]["fields"][0]):
                self.assertFalse(sources.model_hint(p["detail"]))
                self.assertFalse(sources.identity(p["detail"]))
                result=case.lookup(p)
                self.assertFalse(result["documents"])
                self.assertTrue(any("核对" in a or "铭牌" in a for a in result["actions"]))
        self.assertFalse(case.names())

    def test_failed_switch_or_unmatched_receipt_is_not_a_current_variant(self):
        for change in ("requested","readback","source","conflict"):
            p=product("ZX02194",selected="标准",variant="标准",quote="标准 整件型号 ZX02194")
            d=p["detail"]
            if change=="requested":
                d["selection"]={"requested":"升级版"}
            if change=="readback":
                d["sku_review"]["groups"][0]["selected"]="其他款"
            if change=="source":
                d["fields"][0]["source"]="商品标题"
            if change=="conflict":
                d["unknown"]=["整件型号的数值有冲突"]
            self.assertFalse(sources.model_hint(d),change)
            self.assertFalse(sources.identity(d),change)
