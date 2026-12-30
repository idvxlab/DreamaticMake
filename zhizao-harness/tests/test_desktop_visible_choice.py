"""The worker must re-bind the target and independently prove an actual selection."""
from dataclasses import replace
import os
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from test_desktop_selection import BOX, Script, row, Hold
from desktop_navigation import Navigation


def scenario(state="available"):
    f=Script("Taobao")
    j=f.runner
    f.view="detail"
    j.navigation,j.attached,j.bound_card=Navigation(),True,f.card
    j.product,j.title,j.header=f.product,f.header.name,f.header
    f.url=f.product+"&skuId=34"
    f.a=row("R8 5V",(950,405,1040,427))
    f.b=row("R8 3.3V",(956,472,1062,494))
    f.rows=[f.header,row("颜色分类",(835,405,913,427)),f.a,f.b]
    f.observe=lambda:(BOX,f.url,list(f.rows))
    f.edge=SimpleNamespace(expect=lambda op:f.actions.append(op))
    f.record_page=lambda view:f.actions.append("record")
    f.answer=dict(action="inspect",state=state,index=2,label=f.b.name)
    f.read=dict(group="颜色分类",label=f.b.name,marker="check")
    def deliver(frame,op,*,target,point,verify_group):
        assert op=="click" and target is f.b
        assert verify_group(f.observe())
        assert not verify_group((BOX,f.url,f.rows+[row("立即付款",target.box,50000)]))
        f.actions.append(op)
        if not getattr(f,"unchanged",False):
            f.url=f.product+"&skuId=35"
    f.deliver=deliver
    def model(stage,data,image):
        f.calls.append(stage)
        if stage=="inspect_visible_options":
            assert data["options"]==[f.a.name,f.b.name]
            if getattr(f,"mutate",None):
                f.mutate()
            return f.answer,{}
        assert stage=="read_visible_option" and data=={}
        return f.read,{}
    j.model=model
    return f


class TestVisibleChoice(TestCase):
    @skipUnless(os.name=="nt" and os.getenv("ZHIZAO_TEST_REAL_VISUAL")=="1",
                "offline partial SKU screenshot with live visual decisions")
    def test_live_model_selects_visible_text_and_blind_reads(self):
        from PIL import Image, ImageDraw, ImageFont
        from zhizao import m2_desktop_review as review
        f=scenario()
        title="微型传感器模块 低功耗 R8 多种电压可选"
        f.runner.title=title
        f.runner.bound_card=replace(f.card,name=title)
        f.rows[0]=f.runner.header=replace(f.header,name=title)
        font=ImageFont.truetype(os.path.join(os.environ["WINDIR"],"Fonts","msyh.ttc"),34)
        def draw(area):
            l,t,r,b=area
            image=Image.new("RGB",(2*(r-l),2*(b-t)),"white")
            canvas=ImageDraw.Draw(image)
            for n in f.rows[1:]:
                x,y,right,bottom=n.box
                selected=n==(f.b if "click" in f.actions else f.a)
                if n in (f.a,f.b):
                    canvas.rounded_rectangle((2*(x-l)-14,2*(y-t)-12,2*(right-l)+14,2*(bottom-t)+12),
                        radius=8,fill="#fff0e3" if selected else "#f7f7f7",
                        outline="#ff5000" if selected else "#cccccc",width=5 if selected else 1)
                canvas.text((2*(x-l),2*(y-t)),n.name,font=font,fill="#dd4300" if selected else "#111111")
            return image
        f.picture=draw
        f.runner.goal=dict(query="传感器模块",fixed=["供电必须为 3.3V"],adjustable=[],current_design=[])
        f.runner.model=review.infer
        f.runner.select_variant()
        self.assertEqual(f.runner.variant,f.b.name)
        self.assertEqual(f.actions,["click","variant","record"])
        self.assertEqual(f.runner.usage["model_calls"],2)

    def test_one_click_fresh_sku_blind_read_no_option_proof(self):
        f=scenario()
        f.runner.select_variant()
        self.assertEqual(f.calls,["inspect_visible_options","read_visible_option"])
        self.assertEqual(f.actions,["click","variant","record"])
        self.assertEqual(f.runner.variant,f.b.name)
        self.assertTrue(f.runner.visible_subset)
        self.assertIsNone(f.runner.option_reference)
        f.runner.read_specs=lambda:([dict(field="直径",value="8 mm")],"R8")
        self.assertEqual(f.runner.assess()["rows"],[])
        f.runner._clear_detail()
        self.assertFalse(f.runner.visible_subset)

    def test_no_reclick_already_selected(self):
        f=scenario("selected")
        f.runner.select_variant()
        self.assertEqual(f.runner.variant,f.b.name)
        self.assertEqual(len(f.calls),2)
        self.assertFalse(f.actions)

    def test_untrusted_intent_never_dispatched(self):
        for change in (dict(index=True),dict(index=3),dict(label="R8"),dict(index=1),
                       dict(state="unknown"),dict(action="checkout"),dict(x=38)):
            f=scenario()
            f.answer.update(change)
            with self.assertRaisesRegex(Hold,"unconfirmed"):
                f.runner.select_variant()
            self.assertFalse(f.runner.variant or f.actions)

    def test_confirmation_requires_same_sku_and_visible_mark(self):
        for change in (dict(marker="ambiguous"),dict(group="型号"),dict(label="R8")):
            f=scenario()
            f.read.update(change)
            with self.assertRaisesRegex(Hold,"unconfirmed"):
                f.runner.select_variant()
            self.assertEqual(f.actions,["click","variant"])
            self.assertFalse(f.runner.variant)
        f=scenario()
        f.unchanged=True
        with self.assertRaisesRegex(Hold,"different_variant"):
            f.runner.select_variant()
        self.assertFalse(f.runner.variant)
        self.assertEqual(f.actions.count("click"),1)

    def test_overlay_changes_and_account_gates(self):
        for message,reason in (("账号异常","account_abnormal"),("请完成安全验证","verification"),
                                ("其他操作","changes")):
            f=scenario()
            f.mutate=lambda:f.rows.append(row(message,f.b.box,50000))
            with self.assertRaisesRegex(Hold,reason):
                f.runner.select_variant()
            self.assertFalse(f.actions or f.runner.variant)
