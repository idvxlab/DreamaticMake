"""No browser or network. All controls and model responses are synthetic."""
from base64 import b64decode, b64encode
from collections import deque
from io import BytesIO
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from PIL import Image, PngImagePlugin

from zhizao import codex_backend as backend, m2_cua as cua


def synthetic():
    image = Image.new("RGBA",(60,30),(40,50,60,255))
    image.putpixel((0,0),(127,77,43,0))
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("Comment","irrelevant private annotation")
    data = BytesIO()
    image.save(data,format="PNG",pnginfo=metadata)
    return b64encode(data.getvalue()).decode("ascii")


class Decisions(unittest.TestCase):
    def setUp(self):
        self.raw = synthetic()
        self.enterContext(patch.object(cua.shutil,"which",return_value="codex"))
        self.plan = self.enterContext(patch.object(backend,"plan_json"))
        self.plan.return_value = ({"action":"click","x":59,"y":29},{"usage":{"input_tokens":30}})

    def test_pixels_only_and_fixed_tasks(self):
        for stage in ("focus","submit","product"):
            with self.subTest(stage=stage):
                choice,info = cua.decide(stage,self.raw,60,30)
                self.assertEqual(choice,{"action":"click","x":59,"y":29})
                self.assertEqual(info["usage"]["input_tokens"],30)
                self.assertNotIn(self.raw,str(info))
                self.assertNotIn(self.raw,str(self.plan.call_args.args))
                png = self.plan.call_args.kwargs["image_png"]
                with Image.open(BytesIO(png)) as clean:
                    self.assertEqual(clean.getpixel((0,0)),(255,255,255))
                    self.assertEqual(clean.getpixel((1,0)),(40,50,60))
                    self.assertFalse(clean.info)
        self.assertEqual(self.plan.call_count,3)

    def test_bad_inputs_rejected_before_inference(self):
        damaged = bytearray(b64decode(self.raw))
        damaged[damaged.index(b"IDAT")+4] ^= 1
        for args in (("login",self.raw,60,30),("focus",self.raw,True,30),
                     ("submit",self.raw,59,30),("product",self.raw,1601,1),
                     ("submit","https://example.org",60,30),
                     ("submit",self.raw[:-32],60,30),
                     ("focus",b64encode(damaged).decode(),60,30),
                     ("focus","A"*(2*1024*1024),60,30)):
            with self.assertRaises(ValueError):
                cua.decide(*args)
        self.plan.assert_not_called()

    def test_status_observation_can_return_no_action_or_private_metadata(self):
        for stage in ("home_wait","list_wait","detail_wait"):
            for state in cua.OBSERVATIONS:
                self.plan.return_value=({"state":state},{"usage":{"input_tokens":12}})
                result,stats=cua.observe(stage,self.raw,60,30)
                self.assertEqual(result,state)
                self.assertEqual(stats["usage"],{"input_tokens":12})
                self.assertEqual(set(self.plan.call_args.args[3]["properties"]),{"state"})
                self.assertNotIn(self.raw,str(self.plan.call_args.args))
                with Image.open(BytesIO(self.plan.call_args.kwargs["image_png"])) as clean:
                    self.assertFalse(clean.info)
                    self.assertEqual(clean.getpixel((0,0)),(255,255,255))
        for reply in ({"state":"click"},{"state":"loading","url":"bad"},{"x":0,"action":"click"},None):
            self.plan.return_value=reply,{}
            self.assertEqual(cua.observe("list_wait",self.raw,60,30)[0],"unknown")
        with self.assertRaises(ValueError):
            cua.observe("login",self.raw,60,30)
        with self.assertRaises(ValueError):
            cua.observe("detail_wait",self.raw,61,30)
        self.plan.side_effect=backend.QuotaUnavailable("floor")
        with self.assertRaises(backend.QuotaUnavailable):
            cua.observe("list_wait",self.raw,60,30)

    def test_empty_search_control_crops_do_not_consume_model_turns(self):
        for rgba in ((255,255,255,255),(0,0,0,255),(40,50,60,0)):
            out=BytesIO()
            Image.new("RGBA",(531,53),rgba).save(out,format="PNG")
            for stage in ("focus","submit"):
                with self.assertRaises(cua.EmptyControlCrop):
                    cua.decide(stage,b64encode(out.getvalue()).decode("ascii"),531,53)
        self.plan.assert_not_called()

    def test_ambiguous_or_illegal_output_never_clicks(self):
        for invalid in ({"action":"stop","x":7,"y":2},{"action":"move","x":5,"y":1},
                        {"action":"click","x":5,"y":3,"type":"password"},
                        {"action":"click","x":5.5,"y":3},{"action":"click","x":5,"y":True},
                        {"action":"click","x":60,"y":3},{"action":"click","x":-1,"y":3},
                        {"action":"click","x":5,"y":30},None,["submit"]):
            self.plan.return_value = invalid,{}
            choice,metrics=cua.decide("submit",self.raw,60,30)
            self.assertEqual(choice,{"action":"stop","x":0,"y":0})
            self.assertFalse(metrics["declined"])
        self.plan.return_value={"action":"stop","x":0,"y":0},{}
        self.assertTrue(cua.decide("focus",self.raw,60,30)[1]["declined"])

    def test_no_retry_or_data_echo_and_quota_propagates(self):
        self.plan.side_effect = RuntimeError("data:image/png;base64,"+self.raw)
        with self.assertRaises(RuntimeError) as exc:
            cua.decide("focus",self.raw,60,30)
        self.assertNotIn(self.raw,str(exc.exception))
        self.plan.assert_called_once()
        self.plan.side_effect = backend.QuotaUnavailable("30%")
        with self.assertRaises(backend.QuotaUnavailable):
            cua.decide("focus",self.raw,60,30)


class ImageProtocol(unittest.TestCase):
    def test_planning_and_vision_share_default_but_allow_a_developer_override(self):
        with patch.dict("os.environ",{"ZHIZAO_CODEX_MODEL":""}):
            self.assertEqual(backend.configured_model(),"gpt-6.3-astra")
        with patch.dict("os.environ",{"ZHIZAO_CODEX_MODEL":" example "}):
            self.assertEqual(backend.configured_model(),"example")

    def test_ephemeral_turn_receives_inline_image_only_when_requested(self):
        raw = b64decode(synthetic())
        for image in (None,raw):
            server = backend._Server.__new__(backend._Server)
            server.workspace = Path(".")
            server.remaining = Mock(return_value=45)
            server.disabled_servers = set()
            server.rpc = Mock(side_effect=[
                {"thread":{"id":"t"},"sandbox":{"type":"readOnly"},"model":"test","modelProvider":"openai"},
                {"data":[]},{"turn":{"id":"n"}},{}])
            server.early = deque([
                {"method":"item/completed","params":{"threadId":"t","turnId":"n",
                 "item":{"type":"agentMessage","text":"{}"}}},
                {"method":"turn/completed","params":{"threadId":"t","turn":{"id":"n","status":"completed"}}}])
            _,metrics=server.run("instructions","task",{},image_png=image)
            self.assertEqual(metrics["effort"],"high")
            server.remaining.assert_called_once()
            config = server.rpc.call_args_list[0].args[1]
            self.assertEqual(config["model"],backend.configured_model())
            self.assertTrue(config["ephemeral"])
            self.assertEqual(config["dynamicTools"],[])
            self.assertEqual(config["sandbox"],"read-only")
            turn = server.rpc.call_args_list[2].args[1]
            self.assertEqual(turn["effort"],"high")
            self.assertEqual(turn["input"][0],{"type":"text","text":"task","text_elements":[]})
            if image:
                self.assertEqual(turn["input"][1],{"type":"image","detail":"original",
                                 "url":"data:image/png;base64,"+b64encode(raw).decode()})
            else:
                self.assertEqual(len(turn["input"]),1)


if __name__=="__main__":
    unittest.main()
