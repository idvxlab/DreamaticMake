"""Synthetic public cards and drawings, with no model, shopping profile, or network."""
from base64 import b64encode
from io import BytesIO
import json
import unittest
from unittest.mock import patch

from PIL import Image, PngImagePlugin

from zhizao import codex_backend, m2_study_vision as vision


def crop(i, color="white"):
    panel = Image.new("RGB",(100,65),color)
    meta = PngImagePlugin.PngInfo()
    meta.add_text("Comment","do not send metadata")
    raw = BytesIO()
    panel.save(raw,format="PNG",pnginfo=meta)
    return {"index":i,"width":100,"height":65,"png":b64encode(raw.getvalue()).decode("ascii")}


NEED = {"name":"调速板","query":"调速板 5V","detail":"核对供电和安装孔","part":"ctrl",
        "specs":[{"value":"5V","basis":"design"}],"private":"do not send project context"}
CARDS = [{"title":"调速板 5V","url":"https://item.taobao.com/item.htm?id=12"},
         {"title":"支架","url":"https://item.taobao.com/item.htm?id=11"}]
SCREEN = {"event":"study","stage":"screen","platform":"Taobao","cards":CARDS,"images":[]}
CHOOSE = {"index":0,"reason":"标有目标供电电压，可查详情。"}
VARIANT = {"stage":"variant","platform":"Taobao","options":["短款","长款"],**CARDS[0]}
DETAIL = {**VARIANT,"stage":"detail","selected":"短款","parameters":["短款 额定电压 5 V","长款 额定电压 15 V"],
          "images":[]}
VOLTAGE = {"name":"额定电压","value":"5","unit":"V","source":"参数表第1行",
           "quote":"短款 额定电压 5 V","variant":"短款"}


def assess(*fields):
    return {"verdict":"candidate","reason":"可作为候选，需复核。","unknown":["接口待核实"],
            "impact":["复核安装孔和电源。"],"fields":list(fields)}


class Study(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(vision.shutil,"which",return_value="codex"))
        self.model = self.enterContext(patch.object(codex_backend,"plan_json"))

    def result(self, event, answer):
        self.model.return_value = answer,{"model":"test","usage":{"input_tokens":32},"ignored":"secret"}
        return vision.decide(NEED,event)

    def test_single_numbered_sheet_with_safe_projection_and_index_mapping(self):
        screen = {**SCREEN,"images":[crop(1,"red"),crop(0,"blue")],"account":"do not send account data"}
        expected = {"choices":[CHOOSE],"rejected":[{"index":1,"reason":"仅售配件"}]}
        review,stats = self.result(screen,expected)
        self.assertEqual(review,expected)
        self.assertEqual(stats["usage"]["input_tokens"],32)
        self.assertNotIn("ignored",stats)
        self.model.assert_called_once()
        request = json.loads(self.model.call_args.args[2])
        self.assertEqual(request["cards"][1],{"index":1,"title":"支架"})
        self.assertEqual(request["images"],[0,1])
        self.assertEqual(request["need"]["specs"],NEED["specs"])
        self.assertNotIn("do not send",str(request))
        self.assertNotIn("https://",str(request))
        self.assertNotIn(screen["images"][0]["png"],str(request))
        self.assertNotIn("png",str(review))
        with Image.open(BytesIO(self.model.call_args.kwargs["image_png"])) as sheet:
            self.assertEqual(sheet.getpixel((15,45)),(0,0,255))
            self.assertEqual(sheet.getpixel((121,45)),(255,0,0))
            self.assertFalse(sheet.info)

    def test_text_only_review_and_option_skip(self):
        none = {"choices":[],"rejected":[]}
        self.assertEqual(self.result(SCREEN,none)[0],none)
        self.assertIsNone(self.model.call_args.kwargs["image_png"])
        self.assertEqual(self.result(VARIANT,CHOOSE)[0],CHOOSE)
        skip = {"index":-1,"reason":"缺少对应款式"}
        self.assertEqual(self.result(VARIANT,skip)[0],skip)
        # The receipt adapter represents missing optional need fields as null.
        self.assertEqual(vision.decide({"query":"调速板","detail":None,"specified":None,
                                       "quantity":None,"specs":None},VARIANT)[0],skip)

    def test_bad_indices_and_channel_injection_are_not_actions(self):
        for index in (True,0.5,2,-2,"0"):
            with self.subTest(index=index),self.assertRaises(ValueError):
                self.result(VARIANT,{**CHOOSE,"index":index})
        for result in ({"choices":[CHOOSE,CHOOSE],"rejected":[]},
                       {"choices":[CHOOSE],"rejected":[CHOOSE]},
                       {"choices":[{**CHOOSE,"url":"https://example.org/"}],"rejected":[]},
                       {"choices":[{**CHOOSE,"index":-1}],"rejected":[]},
                       {"choices":[],"rejected":[],"action":"buy"}):
            with self.assertRaises(ValueError):
                self.result(SCREEN,result)

    def test_invalid_input_never_reaches_the_model(self):
        for event in ({**SCREEN,"images":[crop(4)]},
                      {**SCREEN,"images":[crop(1),crop(1)]},
                      {**SCREEN,"images":[{**crop(1),"width":12}]},
                      {**SCREEN,"cards":[{"title":"收件人及收货地址"}]},
                      {**DETAIL,"parameters":["https://example.org/"]},
                      {**VARIANT,"options":["12399990001"]},
                      {**DETAIL,"images":[crop(i) for i in range(5)]},
                      {**DETAIL,"stage":"login"}):
            with self.assertRaises(ValueError):
                vision.decide(NEED,event)
        self.model.assert_not_called()

    def test_exact_table_and_figure_claims_only(self):
        event = {**DETAIL,"images":[crop(0)]}
        diameter = {"source":"详情图1","quote":"短款 孔径 3 mm","value":"3",
                    "name":"孔径","unit":"mm","variant":"短款"}
        result,_ = self.result(event,assess(VOLTAGE,diameter))
        self.assertEqual(result["fields"],[VOLTAGE,diameter])
        self.assertEqual(result["verdict"],"candidate")
        self.assertIn("视觉转录"," ".join(result["unknown"]))
        self.assertNotIn("verified",result)
        self.assertNotIn("png",str(result))
        request = json.loads(self.model.call_args.args[2])
        self.assertEqual(request["images"],["详情图1"])
        self.assertEqual(request["parameters"]["参数表第1行"],VOLTAGE["quote"])

    def test_no_title_or_options_or_invented_evidence(self):
        for fields in ([],[{**VOLTAGE,"source":"详情图1"}],[{**VOLTAGE,"source":"商品标题"}],
                       [{**VOLTAGE,"source":"参数表第3行"}],[{**VOLTAGE,"quote":"5 V"}],
                       [{**VOLTAGE,"unit":"mV"}],[{**VOLTAGE,"value":"150"}],
                       [{**VOLTAGE,"name":"最大电压"}],
                       [{**VOLTAGE,"source":"参数表第2行","quote":"长款 额定电压 15 V"}]):
            with self.subTest(fields=fields):
                result,_ = self.result(DETAIL,assess(*fields))
                self.assertEqual(result["fields"],[])
                self.assertEqual(result["verdict"],"unknown")
                self.assertIn("缺少可追溯"," ".join(result["unknown"]))

    def test_commercial_claims_and_other_columns_are_not_design_parameters(self):
        for row in ({"name":"单价","value":"5","unit":"元","quote":"短款 单价 5 元"},
                    {"quote":"短款 额定电压 12 V；输出电压 5 V"},
                    {"quote":"短款 额定电压 15 V，输出电压 5 V"}):
            result,_ = self.result({**DETAIL,"parameters":[row["quote"]]},assess({**VOLTAGE,**row}))
            self.assertEqual(result["fields"],[])
            self.assertEqual(result["verdict"],"unknown")

    def test_ambiguous_variant_does_not_persist_as_a_match(self):
        for event in ({**DETAIL,"selected":""},{**DETAIL,"selected":"长款"},{**DETAIL,"selected":"不存在"}):
            result,_ = self.result(event,assess(VOLTAGE))
            self.assertEqual(result["fields"][0]["variant"],"")
            self.assertEqual(result["verdict"],"unknown")
        # Confirmed option alone does not bind an unlabeled drawing.
        event = {**DETAIL,"parameters":["额定电压 5V"]}
        result,_ = self.result(event,assess({**VOLTAGE,"quote":"额定电压 5V"}))
        self.assertEqual(result["fields"][0]["variant"],"")
        self.assertEqual(result["verdict"],"unknown")

    def test_conflicting_parameters_not_returned_as_design_inputs(self):
        other = {**VOLTAGE,"source":"详情图1","quote":"短款 额定电压 9 V","value":"9"}
        result,_ = self.result({**DETAIL,"images":[crop(0)]},assess(VOLTAGE,other))
        self.assertEqual(result["fields"],[])
        self.assertEqual(result["verdict"],"unknown")
        self.assertIn("冲突"," ".join(result["unknown"]))
        self.assertIn("参数表第1行"," ".join(result["unknown"]))
        self.assertIn("详情图1"," ".join(result["unknown"]))

    def test_variant_requires_a_separate_unambiguous_label(self):
        for options,quote in ((["5V","6V"],"额定电压 5V"), (["Z7","Z77"],"Z77 额定电压 5V"),
                              (["短款","长款"],"短款和长款 额定电压 5V")):
            event = {**DETAIL,"options":options,"selected":options[0],"parameters":[quote]}
            result,_ = self.result(event,assess({**VOLTAGE,"quote":quote,"variant":options[0]}))
            self.assertEqual(result["fields"][0]["variant"],"")
            self.assertEqual(result["verdict"],"unknown")

    def test_no_retry_on_model_error_or_quota_stop(self):
        self.model.side_effect = RuntimeError("do not send image or exception")
        with self.assertRaises(RuntimeError) as exc:
            vision.decide(NEED,SCREEN)
        self.assertNotIn("do not send",str(exc.exception))
        self.model.assert_called_once()
        self.model.side_effect = codex_backend.QuotaUnavailable("30%")
        with self.assertRaises(codex_backend.QuotaUnavailable):
            vision.decide(NEED,SCREEN)


if __name__=="__main__":
    unittest.main()
