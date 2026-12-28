"""Visual SKU review stays local to one approved read and verified group sequence."""
from base64 import b64encode
from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import patch

from PIL import Image
from zhizao import m2_study, m2_study_vision as vision

URL="https://item.taobao.com/item.htm?id=73"
ROW={"platform":"Taobao","url":URL,"visualSKU":True}
BASE={"event":"study","platform":"Taobao","title":"金属联轴器","url":URL}
NEED={"part":"motor","name":"联轴器","query":"联轴器 3mm","specs":[],"quantity":"1 件"}
GROUPS=[{"name":"外形","options":["短款","长款"],"selected":"长款"},
        {"name":"包装","options":["裸装","含插头"],"selected":"含插头"}]
SELECTED="外形=长款 | 包装=含插头"
DETAIL={**BASE,"stage":"detail","images":[],"options":[SELECTED],"selected":SELECTED,
        "parameters":["长款 含插头 内径 3 mm"],"sku":{"groups":GROUPS,"status":"confirmed"}}
CHOICE={"index":1,"reason":"符合所需配置"}
DECISION={"verdict":"candidate","reason":"可进一步核对","unknown":[],"impact":[],"fields":[]}


def crop(index):
    buf=BytesIO()
    Image.new("RGB",(75,23),"blue").save(buf,format="PNG")
    return dict(index=index,width=75,height=23,png=b64encode(buf.getvalue()).decode("ascii"))


def variant(i):
    return {**BASE,"stage":"variant","options":GROUPS[i]["options"],"group":GROUPS[i]["name"],
            "previous":[dict(name=g["name"],selected=g["selected"])for g in GROUPS[:i]],"images":[crop(1)]}


class VisualSku(TestCase):
    def setUp(self):
        self.capture=m2_study.Capture(dict(revision=2),NEED)
        self.enterContext(patch.object(vision.shutil,"which",return_value="codex"))
        self.model=self.enterContext(patch.object(vision.codex_backend,"plan_json"))

    def test_one_approved_group_per_action_then_full_readback(self):
        for i in range(2):
            event=variant(i)
            self.assertTrue(m2_study.valid_event(event,ROW,self.capture.stages))
            self.assertFalse(m2_study.valid_event(event,{**ROW,"visualSKU":False},self.capture.stages))
            self.model.return_value=CHOICE,{}
            review,_=vision.decide(NEED,event)
            req=json.loads(self.model.call_args.args[2])
            self.assertNotIn("url",req)
            self.assertNotIn("png",str(req))
            self.assertEqual(req["images"],[1])
            self.assertIsNotNone(self.model.call_args.kwargs["image_png"])
            self.assertEqual(self.capture.accept(event,review),1)
        self.assertTrue(m2_study.valid_event(DETAIL,ROW,self.capture.stages))
        for actions,allowed in [(["clicked","kept"],True),(["clicked"],False),(["clicked","arbitrary"],False)]:
            sample={**DETAIL,"sku":{**DETAIL["sku"],"actions":actions}}
            self.assertEqual(m2_study.valid_event(sample,ROW,self.capture.stages),allowed)
        self.capture.accept(DETAIL,DECISION)
        result=self.capture.result["detail"]
        self.assertEqual(result["selection"]["requested"],SELECTED)
        self.assertEqual(result["sku_review"]["groups"],GROUPS)
        self.assertEqual(len(result["sku_review"]["observations"]),2)
        self.assertNotIn("png",str(result))

    def test_previous_group_cannot_be_silently_swapped(self):
        self.capture.accept(variant(0),CHOICE)
        other=variant(1)
        other["previous"][0]["selected"]="短款"
        self.assertEqual(self.capture.accept(other,CHOICE),-1)
        for bad in (dict(selected="长款"),dict(options=["长款"]),
                    dict(sku=dict(groups=GROUPS,status="unconfirmed")),
                    dict(sku=dict(groups=GROUPS,status="single")),
                    dict(sku=dict(groups=GROUPS,status="confirmed",redirect=URL))):
            self.assertFalse(m2_study.valid_event({**DETAIL,**bad},ROW,["variant","variant"]))

    def test_non_product_metadata_cannot_reach_a_model_or_receipt(self):
        from zhizao import m2_browser
        for value in ("测试甲市 乙 丙区 丁镇","退货包运费","88VIP会员服务","无理由退换","不含票","普票","专票","配送区域"):
            self.assertFalse(m2_study.valid_event(dict(variant(0),options=[value]),ROW,[]))
            self.assertFalse(m2_study.valid_event(dict(variant(0),group=value),ROW,[]))
            with self.assertRaises(ValueError):
                vision.decide(NEED,dict(variant(0),options=[value]))
            forged=dict(name="规格",selected=value,options=[value])
            bad={**DETAIL,"options":[value],"selected":value,"sku":{"groups":[forged],"status":"confirmed"}}
            self.assertFalse(m2_study.valid_event(bad,ROW,["variant"]))
            result=m2_browser._result(dict(platform="Taobao",query="测试",status="results_observed",
                candidates=[dict(url=URL,title="商品",options=[value,"基础套餐A5"])]),dict(ROW,query="测试"))
            self.assertEqual(result["candidates"][0]["options"],["基础套餐A5"])
        self.model.assert_not_called()

    def test_loading_expansion_limit_and_invalid_model_action(self):
        e={**BASE,"stage":"sku","attempt":1,"images":[crop(0)],"indicators":["展开规格"]}
        for n,state in enumerate(("loading","expand","failed")):
            e["attempt"]=n+1
            self.assertTrue(m2_study.valid_event(e,ROW,self.capture.stages))
            self.model.return_value={"state":state,"reason":"观察到公开区域"},{}
            decision,_=vision.decide(NEED,e)
            self.assertEqual(self.capture.accept(e,decision),[0,2,1][n])
        self.assertFalse(m2_study.valid_event({**e,"attempt":4},ROW,self.capture.stages))
        self.assertFalse(m2_study.valid_event({**e,"attempt":1,"indicators":["收货地址"]},ROW,[]))
        self.model.return_value={"state":"expand","reason":"猜测","x":1},{}
        with self.assertRaises(ValueError):
            vision.decide(NEED,e)

    def test_only_all_unambiguous_options_can_bind_to_product_claim(self):
        for quote,ok in (("长款 含插头 内径 3 mm",True),("长款 内径 3 mm",False),
                         ("长款 含插头 或裸装 内径 3 mm",False),("短款 含插头 内径 3 mm",False)):
            self.model.return_value={**DECISION,"fields":[dict(name="内径",value="3",unit="mm",quote=quote,
                                        source="参数表第1行",variant=SELECTED)]},{}
            result,_=vision.decide(NEED,{**DETAIL,"parameters":[quote]})
            self.assertEqual(result["fields"][0]["variant"],SELECTED if ok else "")

    def test_only_acknowledged_single_option_can_appear_as_selected(self):
        only=dict(name="规格",selected="预焊版",options=["预焊版"])
        event={**DETAIL,"options":["预焊版"],"selected":"预焊版","sku":dict(groups=[only],status="single")}
        self.assertTrue(m2_study.valid_event(event,ROW,[]))
        self.assertFalse(m2_study.valid_event({**event,"sku":dict(groups=[],status="single")},ROW,[]))
