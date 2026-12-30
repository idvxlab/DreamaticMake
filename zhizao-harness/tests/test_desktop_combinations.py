"""Model boundaries are scripted, the selection and observation checks are live code."""
from dataclasses import replace
import os
from types import SimpleNamespace
from unittest import TestCase, skipUnless

from test_desktop_selection import BOX, TITLE, Script, row, Hold


def setup(*,current=(1,1), target=(2,1)):
    f=Script("Taobao")
    job=f.runner
    f.view="detail"
    job.attached,job.navigation=True,True
    job.product,job.header,job.title,job.bound_card=f.product,f.header,TITLE,f.card
    f.url=f.product+"&skuId=345"
    f.option=row("带座",(1010,400,1060,420))
    f.raw=[f.header,row("颜色分类",(836,400,910,420)),row("普通",(931,400,968,420)),f.option,
           row("套餐类型",(836,464,910,484)),row("基本套装",(931,464,1035,484)),
           row("数量",(836,532,893,552)),row("加入购物车",(855,609,968,660),50000)]
    f.observe=lambda:(BOX,f.url,list(f.raw))
    f.record_page=lambda frame:f.actions.append("record")
    f.edge=SimpleNamespace(expect=lambda op:f.actions.append(op))
    def click(view,op,*,target,point,verify_group):
        assert op=="click" and target==f.option and target.contains(*point)
        assert verify_group(f.observe())
        assert not verify_group((BOX,f.url,f.raw+[row("付款",target.box,50000)]))
        f.actions.append(op)
        if not getattr(f,"unchanged",False):
            f.url=f.product+"&skuId=456"
    f.deliver=click
    f.answer=dict(action="inspect",current=list(current),target=list(target))
    f.reads=[dict(group="颜色分类",count=2,index=2,label="带座",marker="border"),
             dict(group="套餐类型",count=1,index=1,label="基本套装",marker="check")]
    def model(stage,data,img):
        f.calls.append(stage)
        if stage=="choose_groups":
            if getattr(f,"stale",None):
                f.stale()
            return f.answer,{}
        assert stage=="read_groups" and data=={}
        return dict(groups=f.reads),{}
    job.model=model
    return f


class CombinationTests(TestCase):
    @skipUnless(os.name=="nt" and os.getenv("ZHIZAO_TEST_REAL_VISUAL")=="1",
                "real visual decisions on an offline two-group fixture")
    def test_model_selects_and_independently_confirms_multiple_groups(self):
        from PIL import Image, ImageDraw, ImageFont
        from zhizao import m2_desktop_review as review
        f=setup()
        font=ImageFont.truetype(os.path.join(os.environ["WINDIR"],"Fonts","msyh.ttc"),34)
        def draw(area):
            l,t,r,b=area
            image=Image.new("RGB",(2*(r-l),2*(b-t)),"white")
            canvas=ImageDraw.Draw(image)
            for n in f.raw[1:6]:
                if not t<n.center[1]<b:
                    continue
                x,y,right,bottom=n.box
                selected=n==f.raw[5] or n==f.raw[3 if "click" in f.actions else 2]
                if n in (f.raw[2],f.raw[3],f.raw[5]):
                    canvas.rounded_rectangle((2*(x-l)-14,2*(y-t)-12,2*(right-l)+14,2*(bottom-t)+12),
                                             radius=8,fill="#ffefe1" if selected else "#f5f5f5",
                                             outline="#f84b00" if selected else "#aaaaaa",width=4 if selected else 1)
                canvas.text((2*(x-l),2*(y-t)),n.name,font=font,fill="#cb3200" if selected else "#131313")
            return image
        f.picture=draw
        job=f.runner
        job.goal=dict(query="直线轴承",fixed=["需要带座安装","基本套装"],adjustable=[],current_design=[])
        job.model=review.infer
        job.select_variant()
        self.assertEqual(f.actions,["click","variant","record"])
        self.assertEqual(job.variant,"带座 / 基本套装")

    def test_one_change_then_blind_confirmation(self):
        f=setup()
        f.runner.select_variant()
        self.assertEqual(f.runner.variant,"带座 / 基本套装")
        self.assertEqual(f.calls,["choose_groups","read_groups"])
        self.assertEqual(f.actions,["click","variant","record"])
        self.assertIn("selected",f.stages)
        self.assertFalse(f.runner.option_reference)

    def test_existing_combination_does_not_click(self):
        f=setup(current=(2,1))
        f.runner.select_variant()
        self.assertEqual(f.runner.variant,"带座 / 基本套装")
        self.assertFalse(f.actions)

    def test_late_default_discards_plan_and_reobserves_before_any_input(self):
        f=setup(current=(2,1))
        f.url=f.product
        f.stale=lambda:setattr(f,"url",f.product+"&skuId=901")
        f.runner.select_variant()
        self.assertEqual(f.calls,["choose_groups","choose_groups","read_groups"])
        self.assertEqual(f.runner.variant,"带座 / 基本套装")
        self.assertFalse(f.actions)

    def test_wrong_readback_or_missing_singleton_marker_rejected(self):
        for delta in (dict(marker="none"),dict(label="另一个"),dict(count=True),dict(group="未知"),dict(index=0)):
            f=setup()
            f.reads[1].update(delta)
            with self.assertRaisesRegex(Hold,"^unconfirmed$"):
                f.runner.select_variant()
            self.assertEqual(f.actions,["click","variant"])
            self.assertFalse(f.runner.variant)

    def test_no_fallback_to_partial_groups(self):
        for mixed in (False,True):
            f=setup()
            if mixed:
                for i in (2,3):
                    f.raw[i]=replace(f.raw[i],role=50000,props="pressed="+("true" if i==2 else "false"))
            else:
                f.raw.extend((row("接口种类",(836,342,910,362)),row("插针",(931,342,968,362)),
                              row("直焊",(1010,342,1060,362))))
            def reject(stage,data,picture):
                self.assertEqual(stage,"navigate_options")
                return {"action":"return"},{}
            f.runner.model=reject
            with self.assertRaisesRegex(Hold,"unconfirmed"):
                f.runner.select_variant()
            self.assertFalse(f.actions or f.runner.variant)

    def test_visual_marks_without_bound_sku_do_not_prove_a_combination(self):
        f=setup(current=(2,1))
        f.url=f.product
        with self.assertRaisesRegex(Hold,"unconfirmed"):
            f.runner.select_variant()
        self.assertFalse(f.actions or f.runner.variant)

    def test_changed_before_input_no_fallthrough(self):
        for reason in ("different_variant","verification","account_abnormal"):
            f=setup()
            def mutate():
                if reason=="different_variant":
                    f.raw[3]=replace(f.option,name="另一个")
                else:
                    f.raw.append(row("请完成安全验证" if reason=="verification" else "账号异常"))
            f.stale=mutate
            with self.assertRaisesRegex(Hold,"^"+reason+"$"):
                f.runner.select_variant()
            self.assertFalse(f.actions or f.runner.variant)

    def test_no_multi_click_invalid_action_or_unchanged_sku(self):
        for change in (dict(current=[0,0]),dict(target=[True,1]),dict(target=[3,1]),dict(action="pay"),dict(x=3)):
            f=setup()
            f.answer.update(change)
            with self.assertRaisesRegex(Hold,"^unconfirmed$"):
                f.runner.select_variant()
            self.assertFalse(f.actions or f.runner.variant)
        f=setup()
        f.unchanged=True
        with self.assertRaisesRegex(Hold,"different_variant"):
            f.runner.select_variant()
        self.assertEqual(f.actions,["click","variant"])
        self.assertFalse(f.runner.variant)
