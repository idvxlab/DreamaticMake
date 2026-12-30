"""Offline text SKU tests. No marketplace, account, native input or model."""
from dataclasses import replace
from unittest import TestCase

from test_desktop_selection import BOX, Script, row, Hold
from zhizao import m2_desktop_views as view, m2_desktop_review as review


class TextOptions(TestCase):
    def setUp(self):
        self.f=Script("Taobao")
        self.head=replace(self.f.header,name="微型直线轴承 平稳滑动 导轨用")
        self.label=row("颜色分类：",(835,405,918,426))
        self.a=row("R6",(950,405,995,426))
        self.b=row("R8",(1030,406,1075,427))
        self.qty=row("数 量",(835,460,901,482))
        self.actions=[row("配送至 测试地址",(840,330,1110,360)),
                      row("",(940,457,1020,485),50004),
                      row("加入购物车",(840,510,1010,550),50000),
                      row("立即购买",(1030,510,1240,550),50000)]

    def group(self,*items):
        rows=[self.head,self.label,*items,self.qty,*self.actions]
        return view.choices(BOX,rows,self.head)

    def test_row_order_is_visual_and_has_no_assumed_selection(self):
        options=self.group(self.b,self.a)
        self.assertEqual([o.control for o in options],[self.a,self.b])
        self.assertEqual(view.active(options),0)
        self.assertTrue(all(o.control is o.text for o in options))

    def test_wrapped_rows_and_stacked_label(self):
        self.actions=[]
        self.qty=replace(self.qty,box=(835,565,888,588))
        self.label=replace(self.label,name="选择规格")
        options=self.group(row("加长款",(836,512,918,534)),row("标准型",(835,461,920,483)),
                           row("短款",(965,462,1006,484)))
        self.assertEqual([o.name for o in options],["标准型","短款","加长款"])
        self.assertFalse(self.group(row("短款",(835,461,920,483)),row("加长款",(930,512,990,534))))

    def test_missing_or_multiple_boundaries_and_overlapping_labels_fail_closed(self):
        for rows in ([self.label,self.a,self.b],[self.a,self.b,self.qty],
                     [self.label,self.a,self.b,self.qty,replace(self.label,name="版本")],
                     [self.label,self.a,self.b,self.qty,self.qty],
                     [self.label,replace(self.a,box=(904,405,990,426)),self.b,self.qty],
                     [self.label,self.a,self.b,replace(self.qty,box=(1140,480,1170,510))],
                     [self.label,self.a,self.b,replace(self.qty,box=(835,645,890,664))]):
            self.assertFalse(view.choices(BOX,[self.head,*rows],self.head))
        self.assertFalse(self.group(self.a))
        self.assertFalse(self.group(self.a,replace(self.b,name="Ｒ ６")))
        self.assertFalse(self.group(self.a,replace(self.b,box=(1004,404,1060,427))))

    def test_reject_the_entire_group_on_unrelated_or_disabled_content(self):
        for label in ("20元","￥ 14.20","立即 购 买","领优惠券","领券","花呗分期","降价提醒",
                      "退换无忧","收货地址","电话","到货通知","客服","赠品","配送","规格参数",
                      "加购","版本","点击查看","零件…","正在加载","2","已售罄","无货","加入购物车"):
            with self.subTest(label=label):
                self.assertFalse(self.group(self.a,replace(self.b,name=label)))
        for props in ("disabled=true","aria-disabled=true","selected=false","hidden=true"):
            with self.subTest(props=props):
                self.assertFalse(self.group(self.a,replace(self.b,props=props)))
        self.assertFalse(self.group(self.a,replace(self.b,product=self.f.product)))
        self.assertFalse(self.group(self.a,replace(self.b,focused=True)))
        for role in (50000,50003,50004,50005,50006,50013,50020,50032):
            with self.subTest(role=role):
                self.assertFalse(self.group(self.a,self.b,row("其它",(1032,410,1080,452),role)))

    def test_every_crop_is_bound_to_one_whole_text_option(self):
        rows=[self.head,self.label,self.a,self.b,self.qty,*self.actions]
        opts=view.choices(BOX,rows,self.head)
        image=review.picture_rows(self.f,BOX,[self.a,self.b],True,rows=rows,labels=[self.a,self.b])
        self.assertEqual(image,review.full_option_sheet(self.f,BOX,rows,opts))
        self.assertEqual(len(self.f.captures),4)
        for (_,area),node in zip(self.f.captures,[self.a,self.b]*2):
            self.assertEqual([n for n in rows if view.overlap(area,n.box)],[node])
            self.assertTrue(view.visible(area,node))
        self.f.captures.clear()
        private=rows+[row("地址",(1022,396,1100,406))]
        self.assertIsNone(review.full_option_sheet(self.f,BOX,private,opts))
        self.assertIsNone(review.full_option_sheet(self.f,BOX,rows,opts[::-1]))
        with self.assertRaises(review.UnsafeCrop):
            review.picture_rows(self.f,BOX,[self.a,self.b],True,rows=private,labels=[self.a,self.b])
        with self.assertRaises(review.UnsafeCrop):
            review.picture_rows(self.f,BOX,[self.a],True,rows=rows,labels=[self.a])
        self.assertFalse(self.f.captures)

    def test_trading_chip_cannot_masquerade_as_native_toggle(self):
        for label in ("花呗分期","信用卡免息","￥ 99","99 元","订购","Pay now","领 券","抢购"):
            with self.subTest(label=label):
                overlay=row(label,self.b.box,50000,"pressed=false")
                self.assertFalse(self.group(self.a,self.b,overlay))
        self.assertFalse(self.group(self.a,self.b,row("R8",self.b.box,50000,"disabled=true;pressed=false")))

    def test_hover_guard_checks_surrounding_controls_and_group_before_click(self):
        f=self.f
        f.view="detail"
        job=f.runner
        job.product,job.title,job.header=f.product,f.header.name,f.header
        job.bound_card,job.attached,job.navigation=f.card,True,True
        rows=[f.header,self.label,self.a,self.b,self.qty,*self.actions]
        f.observe=lambda:(BOX,f.url,rows)
        job.model=lambda *a:(dict(index=2,current=1,marker="border"),{})
        calls=[]
        def check(view,action,*,target,point,verify_group):
            self.assertEqual((action,target,point),("click",self.b,self.b.center))
            self.assertTrue(verify_group(view))
            for changed in (rows+[row("马上购买",self.b.box,50000)],
                            [replace(n,props="disabled=true") if n is self.b else n for n in rows],
                            [n for n in rows if n!=self.qty]):
                self.assertFalse(verify_group((BOX,f.url,changed)))
            calls.append("refused")
            raise Hold("changes")
        f.deliver=check
        with self.assertRaisesRegex(Hold,"changes"):
            job.select_variant()
        self.assertEqual(calls,["refused"])
        self.assertFalse(job.switched or job.variant)

    def test_real_selection_path_needs_independent_matching_readback(self):
        for result in ("ok","missing_marker","wrong_index","wrong_label"):
            with self.subTest(result=result):
                f=Script("Taobao")
                f.view="detail"
                job=f.runner
                job.product,job.title,job.header=f.product,self.head.name,self.head
                rows=[self.head,self.label,self.a,self.b,self.qty,*self.actions]
                f.observe=lambda:(BOX,f.url,rows)
                def model(stage,data,image):
                    f.calls.append(stage)
                    if stage=="choose":
                        self.assertEqual(data["options"],["R6","R8"])
                        return dict(index=2,current=f.selected,
                                    marker="none" if result=="missing_marker" else "border"),{}
                    self.assertEqual(stage,"read_selection")
                    self.assertEqual(data,{})
                    return dict(count=2,index=1 if result=="wrong_index" else 2,
                                marker="border",label="R80" if result=="wrong_label" else "R8"),{}
                job.model=model
                if result=="ok":
                    job.select_variant()
                    self.assertEqual(job.variant,"R8")
                    self.assertIn("choice_visual_confirmed",f.stages)
                else:
                    with self.assertRaisesRegex(Hold,"^unconfirmed$"):
                        job.select_variant()
                    self.assertFalse(job.variant)
                self.assertEqual(f.actions,["switch"])
                self.assertEqual(f.calls.count("read_selection"),int(result!="missing_marker"))
