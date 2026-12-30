"""Synthetic text groups, anchored only to public detail geometry."""
from dataclasses import replace
from unittest import TestCase

from test_desktop_selection import BOX, row
from desktop_option_groups import groups
from zhizao import m2_desktop_views as v


class MultipleGroups(TestCase):
    def setUp(self):
        self.head=row("微型轴承直线导轨套装",(821,221,1213,249))
        self.color=row("颜色分类",(831,412,910,434))
        self.a=row("原色款",(956,413,1011,434))
        self.b=row("深灰",(1052,412,1092,434))
        self.c=row("墨黑",(1137,412,1172,433))
        self.kit=row("套餐类型",(831,474,910,496))
        self.single=row("导轨及配对滑块含金属安装孔板",(956,474,1213,496))
        self.qty=row("数 量",(831,540,875,561))
        self.edit=row("",(954,526,1038,576),50004)
        self.previous=[row("颜色分类",(831,276,910,298)),row("可选三种",(943,276,1036,298)),
                       row("发货",(831,325,878,348)),row("运费",(831,368,878,389))]
        self.rest=[self.edit,row("1",(960,541,976,558)),row("有货",(1105,540,1154,560)),
                   row("立即购买",(935,610,1060,663),50000),row("加入购物车",(1075,610,1215,663),50000)]
        self.core=[self.color,self.a,self.b,self.c,self.kit,self.single]

    def screen(self,*nodes):
        return [self.head,*self.previous,*nodes,self.qty,*self.rest]

    def test_duplicate_attribute_three_choices_and_single_kit(self):
        rows=self.screen(self.color,row("",(927,397,1201,449),50026),self.a,self.b,self.c,
                         self.kit,row("",(938,460,1234,511),50026),self.single)
        result=groups(BOX,list(reversed(rows)),self.head)
        self.assertIsInstance(result,tuple)
        self.assertEqual([(label,options) for label,options,_ in result],
                         [(self.color,(self.a,self.b,self.c)),(self.kit,(self.single,))])
        self.assertFalse(v.overlap(result[0][2],result[1][2]))
        for label,opts,crop in result:
            for n in (label,*opts):
                self.assertTrue(v.visible(crop,n))
                self.assertGreaterEqual(min(n.box[1]-crop[1],crop[3]-n.box[3]),7)
            self.assertFalse(any(v.overlap(crop,n.box) for n in [*self.previous,self.qty,*self.rest]))

    def test_repeated_intro_heading_does_not_hide_one_complete_group(self):
        self.qty=replace(self.qty,box=(831,480,875,501))
        rows=self.screen(self.color,self.a,self.b,self.c)
        self.assertFalse(groups(BOX,rows,self.head))
        data=groups(BOX,rows,self.head,allow_single=True)
        self.assertEqual([(l,items) for l,items,_ in data],[(self.color,(self.a,self.b,self.c))])
        self.assertFalse(groups(BOX,self.screen(self.color,self.a),self.head,allow_single=True))
        self.assertFalse(groups(BOX,rows+[row("付款",self.c.box,50000)],self.head,allow_single=True))

    def test_three_groups_row_wrapping_numeric_and_utf8_punctuation(self):
        self.previous=[]
        self.qty=replace(self.qty,box=(831,650,874,672))
        self.rest=[]
        size=row("选择尺寸：",(831,585,912,605))
        n1=row("１４",(956,585,978,606))
        n2=row("16",(1012,585,1034,606))
        second=row("标准版",(956,524,1018,547))
        result=groups(BOX,self.screen(*self.core,second,size,n2,n1),self.head)
        self.assertEqual([items for _,items,_ in result],[(self.a,self.b,self.c),
                                                           (self.single,second),(n1,n2)])
        self.assertTrue(all(a[2][3]<=b[2][1] for a,b in zip(result,result[1:])))

    def test_numeric_singleton_must_align_with_first_group(self):
        digit=row("1",(957,474,969,496))
        result=groups(BOX,self.screen(*self.core[:-1],digit),self.head)
        self.assertEqual(result[1][1],(digit,))
        for node in (replace(digit,box=(1005,474,1016,496)),replace(digit,name="12345678901"),
                     replace(digit,name="12.00"),replace(digit,name="+"),replace(digit,name="2件优惠")):
            with self.subTest(node=node):
                self.assertFalse(groups(BOX,self.screen(*self.core[:-1],node),self.head))

    def test_heading_above_chips_in_both_groups(self):
        self.previous=[]
        self.rest=[]
        self.qty=replace(self.qty,box=(831,625,880,647))
        a=replace(self.a,box=(837,456,900,477))
        b=replace(self.b,box=(939,456,992,477))
        kit=replace(self.kit,box=(831,510,912,532))
        single=replace(self.single,box=(837,558,1137,580))
        self.assertEqual([items for _,items,_ in groups(BOX,self.screen(self.color,a,b,kit,single),self.head)],
                         [(a,b),(single,)])

    def test_labels_are_mandatory_unique_and_not_a_suffix_of_more_groups(self):
        for rows in (self.screen(*self.core[:-2]),self.screen(*self.core[:-1]),self.screen(*self.core[1:]),
                     self.screen(*self.core,self.qty),self.screen(*self.core,self.kit),
                     self.screen(*self.core,replace(self.kit,name="选择颜色分类")),
                     self.screen(*self.core,replace(self.a,name="原 色 款")),
                     self.screen(*self.core,replace(self.a,box=(939,493,977,511))),
                     self.screen(*self.core,self.head),self.screen(*self.core)[1:]):
            self.assertEqual(groups(BOX,rows,self.head),())
        self.previous=[]
        rows=[*self.screen(*self.core),row("材质",(830,281,921,305)),
              row("尺码",(831,301,874,322)),row("15",(956,301,986,322)),
              row("版本",(831,353,874,375)),row("标准",(956,353,996,375))]
        self.assertFalse(groups(BOX,rows,self.head))
        self.assertFalse(groups(BOX,[n for n in self.screen(*self.core) if n!=self.qty],self.head))

    def test_incomplete_covered_or_private_group_never_exposes_crops(self):
        for label in ("领券","立即购买","付款","花呗分期","购物车","下单","收 货 地 址","运费险",
                      "仅售￥18","优惠满100减2","配送","联系客服","选项…","订单","已售罄","更多","验证码"):
            with self.subTest(label=label):
                self.assertFalse(groups(BOX,self.screen(*self.core[:-1],replace(self.single,name=label)),self.head))
        for attrs in (dict(role=50000),dict(role=50005),dict(product="https://example.invalid/"),
                      dict(focused=True),dict(props="aria-disabled=true"),dict(props="selected=true"),
                      dict(props="hidden=true"),dict(box=(958,474,1548,496))):
            with self.subTest(attrs=attrs):
                self.assertFalse(groups(BOX,self.screen(*self.core[:-1],replace(self.single,**attrs)),self.head))
        for role in (50000,50004,50005,50020,50026,50032):
            with self.subTest(role=role):
                overlay=row("",(1000,466,1016,492),role)
                self.assertFalse(groups(BOX,self.screen(*self.core,overlay),self.head))
        self.assertFalse(groups(BOX,self.screen(*self.core,row("登录",(0,200,110,320),50032)),self.head))
        self.assertFalse(groups((0,80,1218,980),self.screen(*self.core),self.head))

    def test_quantity_input_only_consumes_spare_padding(self):
        self.rest=[replace(self.edit,box=(940,506,1050,582))]
        result=groups(BOX,self.screen(*self.core),self.head)
        self.assertGreaterEqual(result[1][2][3],self.single.box[3]+7)
        self.assertLess(result[1][2][3],self.rest[0].box[1])
        self.rest=[replace(self.edit,box=(940,500,1050,582))]
        self.assertFalse(groups(BOX,self.screen(*self.core),self.head))
        self.rest=[replace(self.edit,box=(940,490,1050,582))]
        self.assertFalse(groups(BOX,self.screen(*self.core),self.head))
