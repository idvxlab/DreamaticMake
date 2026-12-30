"""Synthetic cropped storefronts only. No browser, model or account."""
from dataclasses import replace
from unittest import TestCase

from test_desktop_selection import BOX, row
from desktop_visible_options import points, group_label, diagnose


class VisibleOptions(TestCase):
    def setUp(self):
        self.title=row("用于直线导轨的微型轴承套件",(823,210,1265,252))
        self.label=row("颜色分类",(830,395,910,417))
        self.a=row("8 mm 蓝色",(952,395,1061,417))
        self.b=row("16 mm 黑色",(1102,398,1215,420))
        self.c=row("轻型加长款",(964,461,1110,486))
        self.d=row("带两端固定夹 4只",(1006,545,1220,567))
        self.head=[self.title,row("颜色分类",(833,274,912,297)),row("四种",(952,275,1010,296)),
                   row("发货",(830,311,880,331)),row("配送至",(832,344,885,364)),
                   row("某收货地区",(958,344,1082,364)),self.label]

    def find(self,*rows):
        return points(BOX,[*self.head,*rows],self.title)

    def test_only_visible_prefix_in_reading_order_no_quantity_required(self):
        thumb=row(self.d.name,(945,533,991,580),50006)
        rows=[*self.head,thumb,self.d,self.b,self.c,self.a]
        self.assertEqual(group_label(BOX,rows,self.title),self.label)
        self.assertEqual(points(BOX,rows,self.title),(self.a,self.b,self.c,self.d))
        self.assertTrue(all(any(n is m for m in rows) for n in points(BOX,rows,self.title)))
        self.assertEqual(self.find(self.a),(self.a,))
        self.assertFalse(self.find(row("无关页面文字",(971,763,1090,792))))
        self.assertEqual(self.find(self.a,row("无关页面文字",(971,763,1090,792))),(self.a,))

    def test_long_and_irregular_stacked_text_single_or_multiple_columns(self):
        first=row("蓝色",(836,446,880,469))
        second=row("带套件的橙色",(940,447,1063,468))
        tail=[row(f"型号 M{i}",(843+(i%3)*16,507+i*47,1010,529+i*47)) for i in range(11)]
        self.assertEqual(self.find(second,first,*tail),(first,second,*tail[:-1]))
        self.assertEqual(self.find(*tail),tuple(tail[:-1]))

    def test_quantity_and_all_following_nodes_are_never_eligible(self):
        for label in ("购买数量：","数 量","数量(个)","数量 1"):
            with self.subTest(label=label):
                extra=[row(label,(833,510,905,532)),row("",(946,501,1040,542),50004),
                       row("一件",(967,508,1010,530)),self.d,row("尺码",(833,618,888,641))]
                self.assertEqual(self.find(self.a,self.c,*extra),(self.a,self.c))
        self.assertEqual(self.find(self.a,self.c,row("加入购物车",(838,518,1080,556),50000),self.d),
                         (self.a,self.c))

    def test_delivery_line_and_adjacent_value_excluded_even_when_text_is_public(self):
        for mark in ("配送至","收货地址","所在地区","订单"):
            with self.subTest(mark=mark):
                self.assertEqual(self.find(self.a,self.c,self.d,row(mark,(834,468,922,490))),(self.a,self.d))
        self.assertFalse(self.find(self.a,row("姓名",(948,394,1022,409))))

    def test_known_or_unread_mixed_group_never_collapses_to_one(self):
        for name in ("颜色分类","尺寸","选择型号","套餐类型：","连接类型","额外属性："):
            with self.subTest(name=name):
                rows=[*self.head,self.a,row(name,(833,460,929,482)),self.c]
                self.assertIsNone(group_label(BOX,rows,self.title))
                self.assertFalse(points(BOX,rows,self.title))
        unknown=row("自定义",(831,459,910,481))
        self.assertFalse(self.find(self.a,unknown,self.c))
        self.assertFalse(self.find(self.a,replace(self.c,role=50000,props="pressed=false")))
        self.head=[self.title,row("其他组",(831,339,902,362)),row("甲型",(938,339,998,362)),self.label]
        self.assertFalse(self.find(self.a))

    def test_policy_lines_with_icons_are_not_prior_selections(self):
        rows=[self.title,row("发货",(830,265,890,284)),row("\ue021",(832,300,848,320)),
              row("退货宝",(860,300,904,320)),row("7天无理由退货",(923,300,1048,320)),
              row("\ue012",(832,335,848,355)),row("信用卡支付",(860,335,944,355)),
              row("\ue003",(954,335,971,355)),self.label,self.a]
        self.assertEqual(points(BOX,rows,self.title),(self.a,))
        for extra in (row("定制选项",(998,335,1050,355)),row("信用卡支付",(998,335,1080,355),50000),
                      row("付款方式",(995,335,1080,355))):
            self.assertFalse(points(BOX,[*rows,extra],self.title))
        self.assertFalse(points(BOX,[*rows[:2],*rows[5:6],row("选颜色",(860,335,944,355)),
                                     self.label,self.a],self.title))

    def test_single_visible_and_bound_heading_required(self):
        # The bottom selector has not appeared. An earlier label with a
        # marketing count above the shipping information isn't an option.
        self.assertFalse(points(BOX,self.head[:-1],self.title))
        for head in ([self.title],[self.label],[self.title,self.title,self.label],
                     [self.title,replace(self.label,role=50005)],[self.title,replace(self.label,focused=True)],
                     [self.title,replace(self.label,props="disabled=true")],
                     [self.title,self.label,replace(self.label,box=(830,305,913,328))],
                     [self.title,self.label,row("遮盖",self.label.box,50005)]):
            with self.subTest(head=head):
                self.assertIsNone(group_label(BOX,head,self.title))
                self.assertFalse(points(BOX,[*head,self.a],self.title))
        left=replace(self.title,box=(120,210,532,252))
        self.assertIsNone(group_label(BOX,[left,row("尺码",(120,400,170,420))],left))

    def test_noneditable_text_is_not_a_disabled_chip(self):
        native=[replace(n,props="readonly=true") for n in [*self.head,self.a,self.c]]
        self.assertEqual(points(BOX,native,native[0]),tuple(native[-2:]))
        for suffix in ("disabled=true","hidden=true","selected=false","readonly=false",
                       "pressed=true","haspopup=menu","role=link"):
            with self.subTest(suffix=suffix):
                altered=replace(native[-2],props="readonly=true;"+suffix)
                self.assertFalse(points(BOX,[*native[:-2],altered],native[0]))
                heading=replace(native[-3],props="readonly=true;"+suffix)
                self.assertFalse(points(BOX,[*native[:-3],heading,native[-1]],native[0]))

    def test_chromium_static_flags_and_scrolled_intro_under_title(self):
        props="multiline=false;readonly=true;expanded=false;required=false;multiselectable=false"
        rows=[replace(n,props=props) for n in [*self.head,self.a,self.c]]
        intro=row("普通介绍文字",(900,220,1030,244),props=props)
        self.assertEqual(points(BOX,[*rows,intro],rows[0]),tuple(rows[-2:]))
        for change in (dict(role=50005),dict(name="登录"),dict(box=rows[0].box),
                       dict(props="expanded=false"),dict(props=props+";selected=false")):
            self.assertFalse(points(BOX,[*rows,replace(intro,**change)],rows[0]))
        for flags in ("expanded=false","readonly=true;expanded=true",props+";hidden=true"):
            self.assertFalse(points(BOX,[*rows[:-2],replace(rows[-1],props=flags)],rows[0]))

    def test_non_options_cannot_become_targets(self):
        for label in ("立即购买","领券","查看详情","领取补贴","联系客服","店铺首页","商家广告","热销","推广",
                      "购买数量","运费","地区","配送","手机号","订单","退货","支付","下单","加入购物车",
                      "低至19.90","￥49.80","49元","USD29","0.10","1","花呗分期","收起","更多",
                      "切换","选中…","蓝色...","蓝色⋯","请复制口令","授权","click now","打开页面",
                      "立即进入直播","返回顶部","缺货","暂不支持","输入","选择款式","下载","获取验证码","Confirm"):
            with self.subTest(label=label):
                self.assertFalse(self.find(replace(self.a,name=label)))
        for state in (dict(role=50000),dict(role=50005),dict(role=50006),dict(role=50004),dict(role=50026),
                      dict(product="https://example.invalid"),dict(focused=True),dict(browse_only=True),
                      dict(props="aria-disabled=true"),
                      dict(props="hidden=true"),dict(props="selected=false"),dict(props="role=link"),
                      dict(props="haspopup=menu"),dict(box=(130,401,246,422)),dict(box=(989,390,1521,417)),
                      dict(name="超长的名称挤在一个小小的矩形里绝不能推测后面的字",box=(960,395,992,418))):
            with self.subTest(state=state):
                self.assertFalse(self.find(replace(self.a,**state)))

    def test_only_unique_uncovered_targets_survive(self):
        for role in (50000,50005,50006,50020,50026,50033):
            with self.subTest(role=role):
                self.assertEqual(self.find(self.a,self.b,row("叠层",(986,393,1020,422),role)),(self.b,))
        self.assertEqual(self.find(self.a,self.b,row("",(922,402,992,429),50026)),(self.b,))
        self.assertFalse(self.find(self.a,row("",self.a.box,50026)))
        self.assertEqual(self.find(self.a,self.c,replace(self.b,name="8ｍｍ 蓝色")),(self.c,))
        for node in (row("浮层",(30,100,500,290),50032),row("地区",(40,100,500,280),50004,"expanded=true"),
                     row("弹出",(100,190,110,285),50026,"modal=true")):
            with self.subTest(node=node):
                self.assertFalse(self.find(self.a,self.c,node))

    def test_diagnostics_stop_at_the_first_bad_scope(self):
        left=replace(self.title,box=(205,230,710,258))
        popup=row("密文测试",(101,222,181,241),50032)
        cases=[
            (self.head,None,"未找到已核对的商品标题"),
            ([left,popup],left,"商品标题偏左，无法定位右侧规格区"),
            ([*self.head,self.title,popup],self.title,"商品标题已变化或不唯一"),
            ([*self.head,row("重复层",self.title.box,50005)],self.title,"商品标题被遮挡"),
            ([*self.head,popup],self.title,"页面有弹窗或展开的控件"),
            ([self.title],self.title,"未找到规格分组标题"),
            (self.head[:-1],self.title,"只看到商品摘要，尚未看到规格选择区"),
            ([*self.head,row("遮盖",self.label.box,50005)],self.title,"规格标题被遮挡"),
            ([*self.head,self.a,row("套餐类型",(831,459,910,481)),self.c],self.title,"存在多组规格或重复标题"),
        ]
        for rows,header,reason in cases:
            with self.subTest(reason=reason):
                self.assertIsNone(group_label(BOX,rows,header))
                self.assertEqual(points(BOX,rows,header),())
                self.assertEqual(diagnose(BOX,rows,header),reason)

    def test_point_diagnostics_are_fixed_and_success_is_silent(self):
        self.assertEqual(diagnose(BOX,[*self.head,self.a,replace(self.b,focused=True)],self.title),"")
        private="脱敏样本 https://example.invalid/?token=value 13800138000"
        cases=[
            ([replace(self.a,role=50006)],"未看到可操作的款式文字"),
            ([replace(self.a,name=private)],"文字未通过公开规格筛选"),
            ([replace(self.a,name="局部文本…")],"款式文字未完整显示"),
            ([replace(self.a,props="disabled=true"),replace(self.b,name=private)],"款式控件处于焦点或禁用状态"),
            ([self.a,replace(self.b,name=self.a.name)],"款式文字重复，无法唯一定位"),
            ([replace(self.a,browse_only=True)],"文字仅供浏览"),
            ([replace(self.a,name="进店")],"文字可能是页面操作或推广内容"),
            ([replace(self.a,box=(1350,395,1420,417))],"文字位置超出可核对的规格区"),
            ([self.a,row("地址 "+private,(1110,394,1200,420),50005)],"款式文字位于隐私遮蔽行"),
            ([self.a,row("遮盖",self.a.box,50005)],"款式文字被其他控件遮挡"),
            ([replace(self.a,name="极其冗长的文字不可能完整显示",box=(960,395,981,418))],"款式文字可能被截断"),
            ([row("远处文字",(971,763,1090,792))],"候选文字离规格标题过远"),
        ]
        for options,reason in cases:
            with self.subTest(reason=reason):
                rows=[*self.head,*options]
                self.assertEqual(group_label(BOX,rows,self.title),self.label)
                self.assertEqual(points(BOX,rows,self.title),())
                self.assertEqual(diagnose(BOX,rows,self.title),reason)
                self.assertEqual(diagnose(BOX,reversed(rows),self.title),reason)
