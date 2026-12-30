"""Offline, native-bound detail observation. No browser or account."""
from dataclasses import replace
import unittest
from test_desktop_selection import BOX, TITLE, Script, row, Hold, views
from desktop_detail import find_options
from desktop_navigation import Navigation


def setup(actions):
    f = Script("Taobao")
    f.view = "detail"
    job = f.runner
    job.attached, job.navigation = True, Navigation()
    job.product, job.header, job.title = f.product, f.header, TITLE
    f.more = row("展开规格",(900,425,1060,463),50000)
    f.rows = [f.header, f.more, row("配送至",(850,300,950,330)),
              row("测试地点",(960,300,1130,330)), row("立即购买",(990,710,1120,749),50000)]
    f.option = row("R8",(921,520,1001,555),50000,"pressed=true")
    f.observe = lambda:(BOX, f.url, list(f.rows))
    steps = iter(actions)
    def model(stage,data,image):
        assert stage == "navigate_options"
        f.calls.append((data,image))
        answer = next(steps)
        if callable(answer):
            answer = answer(f)
        return (answer if isinstance(answer,dict) else dict(action=answer)), {}
    job.model = model
    def deliver(view,action,*,target,point,dy=None,verify_wheel=None):
        assert target in view[2] and target.contains(*point)
        assert action=="click" and target==f.more or action=="scroll" and target.role==50020 and dy==110
        if action=="scroll":
            assert verify_wheel(view)
            assert not verify_wheel((BOX,f.url,f.rows+[row("操作",target.box,50000)]))
        f.actions.append(action)
        f.rows.append(f.option)
    f.deliver = deliver
    return f


class VisualDetail(unittest.TestCase):
    def test_selection_reaches_policy_when_native_group_is_absent(self):
        f=setup(["return"])
        f.runner.bound_card=f.card
        f.rows[1]=replace(f.more,name="展开全部规格",props="pressed=false")
        with self.assertRaisesRegex(Hold,"unconfirmed"):
            f.runner.select_variant()
        self.assertEqual(len(f.calls),1)
        self.assertIn("expand",f.calls[0][0]["allowed"])
        self.assertFalse(f.actions or f.runner.variant)

    def test_wrong_card_is_never_shown(self):
        f=setup(["expand"])
        f.runner.bound_card=replace(f.card,product=f.product+"7")
        with self.assertRaisesRegex(Hold,"unconfirmed"):
            find_options(f.runner)
        self.assertFalse(f.captures or f.actions or f.calls)

    def test_expand_returns_native_choices_but_does_not_select(self):
        f = setup(["expand"])
        view = find_options(f.runner)
        self.assertEqual(f.actions,["click"])
        self.assertEqual([c.name for c in views.choices(BOX,view[2],f.header)],["R8"])
        self.assertFalse(f.runner.variant or f.runner.switched)
        data, image = f.calls[0]
        self.assertNotIn("测试地点",str(data))
        self.assertNotIn("地址",str(data))
        l,t,r,b = f.captures[0][1]
        self.assertGreater(l,700)
        for x,y in ((1020,315),(1050,730)):
            self.assertEqual(image.getpixel((x-l,y-t)),(255,255,255))

    def test_scroll_restores_native_controls(self):
        f = setup(["wait","scroll"])
        self.assertTrue(find_options(f.runner))
        self.assertEqual(f.actions,["scroll"])
        self.assertEqual(f.runner.steps,2)
        self.assertEqual(f.calls[1][0]["previous"],"waited")

    def test_wheel_tolerates_only_unrelated_pixels_and_no_click(self):
        from desktop_detail import _area, _scroll_still_visible
        from PIL import Image
        f=setup([])
        l,t,r,b=_area(BOX,f.header)
        anchor=row("公开的款式说明",(920,470,1040,500))
        before=Image.new("RGB",(r-l,b-t),"white")
        current=before.copy()
        current.putpixel((100,145),(1,2,3))
        self.assertTrue(_scroll_still_visible(before,current,BOX,f.header,anchor))
        for node in (anchor,f.header):
            other=current.copy()
            other.putpixel((node.center[0]-l,node.center[1]-t),(1,2,3))
            self.assertFalse(_scroll_still_visible(before,other,BOX,f.header,anchor))

    def test_no_redundant_dispatch_if_controls_appear(self):
        def ready(f):
            f.rows.append(f.option)
            return "expand"
        f=setup([ready])
        self.assertTrue(find_options(f.runner))
        self.assertFalse(f.actions)

    def test_wheel_can_use_another_unchanged_anchor_after_a_ticker_moves(self):
        def tick(f):
            f.rows[-1]=replace(f.rows[-1],name="促销还有 18 秒")
            return "scroll"
        f=setup([tick])
        f.rows.append(row("促销还有 19 秒",(912,380,1075,401)))
        self.assertTrue(find_options(f.runner))
        self.assertEqual(f.actions,["scroll"])

    def test_blockers_override_the_model(self):
        for reason,notice in (("verification","请完成安全验证"),("account_abnormal","账号异常")):
            def blocked(f):
                f.rows.append(row(notice))
                return "expand"
            f=setup([blocked])
            with self.assertRaisesRegex(Hold,reason):
                find_options(f.runner)
            self.assertFalse(f.actions)

    def test_stale_frame_and_new_sku_never_clicked(self):
        def change(f):
            f.color="red"
            return "expand"
        f=setup([change,"return"])
        with self.assertRaisesRegex(Hold,"unconfirmed"):
            find_options(f.runner)
        self.assertFalse(f.actions)
        def new_sku(f):
            f.url+="&skuId=444"
            return "expand"
        f=setup([new_sku])
        with self.assertRaisesRegex(Hold,"different_variant"):
            find_options(f.runner)
        self.assertFalse(f.actions)

    def test_rejects_trade_actions_hidden_targets_and_injected_coordinates(self):
        for answer in ("expand","click","purchase",dict(action="scroll",x=123)):
            f=setup([answer])
            f.rows[1]=replace(f.more, name="展开规格并购买")
            with self.assertRaisesRegex(Hold,"unconfirmed"):
                find_options(f.runner)
            self.assertFalse(f.actions)
        f=setup(["expand"])
        f.rows.append(row("外部",(900,425,1060,463),50005))
        with self.assertRaisesRegex(Hold,"unconfirmed"):
            find_options(f.runner)
        self.assertFalse(f.actions)

    def test_only_limited_waits_and_no_repeated_expand(self):
        f=setup(["wait"]*3)
        with self.assertRaisesRegex(Hold,"unconfirmed"):
            find_options(f.runner)
        self.assertFalse(f.actions)
        self.assertEqual(f.runner.steps,2)
        self.assertNotIn("wait",f.calls[-1][0]["allowed"])
        f=setup(["expand"]*2)
        f.deliver=lambda *a,**kw:f.actions.append("expand")
        with self.assertRaisesRegex(Hold,"unconfirmed"):
            find_options(f.runner)
        self.assertEqual(f.actions,["expand"])
