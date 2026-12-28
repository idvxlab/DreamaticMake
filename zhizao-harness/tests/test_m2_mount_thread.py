"""Installation thread, clearance hole and clamping range are independent."""
from unittest import TestCase

from zhizao import m2_fit as fit, m2_panel_fit as panel, m2_requirements as requirements
from zhizao import m2_variant_review as variant, m2_visual_assessment as visual
from test_m2_panel_fit import context
from test_m2_variant_followup import detail,fresh


def configured(thread="M12螺纹安装",basis="assumption"):
    ctx=context()
    item=dict(name="面板开关",part=ctx["part"],specs=[dict(value=thread,basis=basis),
              dict(value="可夹持3mm面板",basis="design")])
    ctx["requirements"]=requirements.build(item)["requirements"]
    return ctx


def inspect(ctx,*rows):
    ev,d=detail(*rows)
    return visual.assess(ev,ctx),fit.review(fresh(d),ctx)["choices"][0]["review"]


class MountingThread(TestCase):
    def test_assumption_does_not_become_a_hard_filter_or_drill_instruction(self):
        ctx=configured()
        self.assertIn("设计假设（可调整） · 安装螺纹 M12",variant.reference(ctx))
        for result in inspect(ctx,"安装螺纹：M16"):
            self.assertEqual(result["status"],"blocked")
            review=next(r for r in result["design_reviews"] if r["area"]=="panel")
            self.assertEqual(review["status"],"resize")
            signals={s["kind"]:s for s in review["signals"]}
            self.assertEqual(signals["mounting_thread"]["claimed"],dict(mount_thread_nominal=16))
            self.assertNotIn("claimed_mm",signals["cutout"])
            self.assertNotIn("barrel",signals)
            self.assertFalse(result.get("dimensions"))

    def test_explicit_pitch_is_checked_only_when_both_sides_specify_it(self):
        ctx=configured("安装螺纹M12×1.5","user")
        for result in inspect(ctx,"安装螺纹：M12×1"):
            self.assertEqual(result["status"],"mismatch")
            self.assertEqual([r["key"] for r in result["checks"] if r["status"]=="fail"],["mount_thread_pitch"])
        for result in inspect(ctx,"安装螺纹：M12"):
            self.assertEqual(result["status"],"blocked")
            self.assertFalse(any(r["status"]=="fail" for r in result["checks"]))
        for result in inspect(configured(basis="user"),"安装螺纹：M16"):
            self.assertEqual(result["status"],"mismatch")

    def test_separate_clamping_requirement_does_not_invent_a_panel_measurement(self):
        ctx=configured()
        for text in ("最大面板厚度：2mm","可夹持厚度：4～6mm"):
            for result in inspect(ctx,"安装螺纹：M12","安装孔径：12.6mm",text):
                self.assertEqual(result["status"],"mismatch")
                self.assertEqual([r["label"] for r in result["checks"] if r["status"]=="fail"],["可夹持3mm面板"])
        for text in ("面板开孔：2mm","面板厚度：2mm","安装螺纹：M12×2","最大面板厚度：5mm"):
            self.assertFalse(any(r["status"]=="fail" for r in inspect(ctx,text)[0]["checks"]))

    def test_thread_needs_explicit_unambiguous_installation_scope(self):
        ctx=configured()
        for rows in (["型号：M16"],["开孔：M16"],["安装孔径：16mm"],["安装螺纹：M16或M12"],
                     ["安装螺纹：M16","安装外螺纹：M12"],["安装螺纹：M16×1-6g"],["螺纹：M16"]):
            data=panel.review(dict(heading="A款",variant="A款",quotes=rows),ctx)
            self.assertFalse(any(s["kind"]=="mounting_thread" for s in data["signals"]),rows)
