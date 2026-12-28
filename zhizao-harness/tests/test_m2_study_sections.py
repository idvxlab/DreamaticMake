"""Offline replay of grouped seller data through the workbench's review contract."""
import json
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from zhizao import m2_fit, m2_study, m2_study_vision as vision
from test_m2_visible_section import TABLE

NEED=dict(part="servo",name="微型舵机",query="微型舵机",specs=[],quantity="1 件")


def observation(table):
    group=dict(name="规格",selected=table["selected"],options=table["options"])
    return dict(event="study",stage="detail",platform="JD",title=table["title"],url=table["link"],
                selected=group["selected"],options=group["options"],parameters=[],images=[],
                sku=dict(status="confirmed",groups=[group],actions=["kept"]),sections=deepcopy(table["sections"]))


def field(line=14,**change):
    item=dict(variant=TABLE["selected"],name="产品尺寸",value="22.9*12.2*30",unit="mm",
              quote=TABLE["sections"][0]["lines"][13],source=f"参数表第{line}行")
    return {**item,**change}


def answer(*fields):
    return dict(verdict="candidate",fields=list(fields),unknown=[],impact=[],reason="需要复核尺寸图")


class SectionReceipt(TestCase):
    def setUp(self):
        self.e=observation(TABLE)
        self.row=dict(platform="JD",url=self.e["url"],visualSKU=True)
        self.capture=m2_study.Capture(dict(revision=7,order_id="order"),NEED)
        self.capture.accept(dict(stage="variant",options=self.e["options"],group="规格",previous=[]),
                            dict(index=0,reason="需位置控制"))
        self.enterContext(patch.object(vision.shutil,"which",return_value="codex"))
        self.model=self.enterContext(patch.object(vision.codex_backend,"plan_json"))

    def review(self,*fields,event=None):
        event=event or self.e
        self.assertTrue(m2_study.valid_event(event,self.row,self.capture.stages))
        self.model.return_value=answer(*fields),{}
        result,_=vision.decide(NEED,event)
        self.request=json.loads(self.model.call_args.args[2])
        return result

    def test_real_public_rows_and_identical_values_in_two_sections(self):
        voltage=field(1,name="工作电压",quote="工作电压：4.8V~6V",value="4.8V~6",unit="V")
        review=self.review(field(),voltage)
        self.assertEqual(review["fields"],[field(),voltage])
        self.assertEqual(self.request["section"]["heading"],"180°")
        self.assertEqual(list(self.request["parameters"].values()),TABLE["sections"][0]["lines"])
        self.assertNotIn("22.6*12.2",str(self.request))
        self.assertNotIn("item.jd.com",str(self.request))
        self.capture.accept(self.e,review)
        d=self.capture.result["detail"]
        self.assertEqual(d["section"]["rows"],15)
        self.assertIn("8000mA",d["parameters"][5])
        self.assertNotIn("22.6*12.2",str(d))
        self.assertEqual(d["selection"]["requested"],TABLE["selected"])
        hit={k:self.e[k] for k in ("title","options","url")}
        output=dict(tool="market_read",status="ok",url=hit["url"],results=[hit])
        self.assertIn("study",self.capture.attach(output))
        for change in (dict(title="其它款式"),dict(options=hit["options"][::-1]),dict(options=[])):
            self.assertNotIn("study",self.capture.attach(dict(output,results=[dict(hit,**change)])))
        for change in (dict(cached=True),dict(stale=True),dict(status="blocked")):
            self.assertNotIn("study",self.capture.attach(dict(output,**change)))

    def test_no_transplant_to_an_image_invented_row_option_or_other_source(self):
        forged=[field(1),field(25),field(name="尺寸"),field(value="22.6*12.2*27.3"),
                field(1,name="工作电压",quote="工作电压：4.8V~6V",value="4.8",unit="V"),
                field(14,value="30"),field(6,name="堵转电流",value="1000",unit="mA",
                    quote=TABLE["sections"][0]["lines"][5]),
                field(quote="产品尺寸：22.6*12.2*27.3mm"),field(source="详情图1")]
        review=self.review(*forged)
        self.assertEqual(review["fields"],[])
        self.assertEqual(review["verdict"],"unknown")
        r=vision._evidence(field(source="详情图1"),dict(self.request,images=["详情图1"]))
        self.assertEqual(r["variant"],"")
        for variant in ("",TABLE["options"][1]):
            self.assertEqual(self.review(field(variant=variant))["fields"][0]["variant"],"")
        flat={k:v for k,v in self.e.items() if k!="sections"}
        flat["parameters"]=TABLE["sections"][0]["lines"]
        self.assertEqual(self.review(field(),event=flat)["fields"][0]["variant"],"")

    def test_ambiguous_match_or_mixed_sections_hide_the_rows_and_explain(self):
        bad=deepcopy(self.e)
        bad["sections"][1]["heading"]="180度"
        mixed=deepcopy(self.e)
        mixed["sections"][0]["lines"].append("操作角度：360度")
        for e in (bad,mixed,dict(self.e,title="未显示完整款式")):
            self.assertEqual(self.review(field(),event=e)["fields"],[])
            self.assertEqual(self.request["parameters"],{})
            self.assertNotIn("section",self.request)
        self.capture.accept(bad,answer(field()))
        data=self.capture.result["detail"]
        self.assertNotIn("section",data)
        self.assertEqual(data["fields"],[])
        self.assertEqual(data["verdict"],"unknown")
        self.assertIn("一一对应",data["reason"])

    def test_host_requires_verified_readback_and_public_bounded_data(self):
        e=self.e
        for bad in (dict(stage="supplement"),dict(parameters=["另表：12 mm"]),dict(sections=[]),
                    dict(sections=[e["sections"][0]]),dict(sku={**e["sku"],"status":"loading"}),
                    dict(sku={k:v for k,v in e["sku"].items() if k!="actions"}),
                    dict(heading="180°"),dict(selected=e["options"][1])):
            self.assertFalse(m2_study.valid_event({**e,**bad},self.row,["variant"]))
        for line in ("手机：13800138000","价格：200 元","备注：https://invalid.example/"):
            bad=deepcopy(e)
            bad["sections"][1]["lines"].append(line)
            self.assertFalse(m2_study.valid_event(bad,self.row,["variant"]))
        self.assertFalse(m2_study.valid_event(e,self.row,[]))
        self.assertFalse(m2_study.valid_event(e,dict(self.row,visualSKU=False),["variant"]))
        self.model.assert_not_called()

    def test_non_angle_part_claim_may_veto_but_cannot_pass_or_resize(self):
        table=dict(TABLE,title="滑块 短款",selected="短款",options=["短款","长款"],
                   sections=[dict(heading="长款",lines=["长度：32 mm"]),
                             dict(heading="短款",lines=["长度：18 mm"])])
        event=observation(table)
        f=field(1,variant="短款",name="长度",quote="长度：18 mm",value="18")
        r=self.review(f,event=event)
        self.assertEqual(r["fields"],[f])
        detail={**r,"selected":"短款","options":table["options"]}
        facts,_=m2_fit._facts(dict(detail=detail,url=event["url"]),{"interface":{}},[])
        self.assertTrue(facts)
        self.assertFalse(any(v["authoritative"] for v in facts))
        rule=dict(key="length",label="长度",kind="limit",hard=True,op="<=",value=20,unit="mm")
        self.assertEqual(m2_fit._check(rule,facts)["status"],"unknown")
        self.assertEqual(m2_fit._check(dict(rule,value=15),facts)["status"],"fail")
        self.assertFalse(m2_fit._sizes(facts))

    def test_32_rows_do_not_lose_the_last_source_or_expand_the_model_field_limit(self):
        e=deepcopy(self.e)
        e["sections"][0]["lines"]=[f"长度{i}：{i} mm" for i in range(1,33)]
        last=field(32,name="长度32",value="32",quote="长度32：32 mm")
        self.assertEqual(self.review(last,event=e)["fields"],[last])
        self.assertEqual(len(self.request["parameters"]),32)
        e["sections"][0]["lines"].append("额外：33 mm")
        self.assertFalse(m2_study.valid_event(e,self.row,["variant"]))
