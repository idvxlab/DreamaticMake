"""One set per build. A fit sample consumes material but is never a spare."""
from copy import deepcopy
from unittest import TestCase

from zhizao import m6_filament as filament


def record(key,material,mass,time,color=None):
    row=dict(part=key,material=material,slice_status="pass",estimates=dict(filament_g=mass,duration=time))
    if color:
        row["filament_color"]=color
    return row


def model():
    printed=dict(tray=record("tray","PLA",14.05,"1h 7m 48s","蓝色"),
                 top=record("top","PLA",2.65,"17m 10s","蓝色"),
                 hook=record("hook","PETG",1.2,"1d 2h 2s","蓝色"))
    sample=dict(number="01",part="tray",material="PLA",estimates=dict(filament_g=.6,duration="5m 0s"))
    return dict(revision=3,project="parts",design=dict(parts=[dict(id=k,color="#283438") for k in printed]),
                systems=dict(prints=printed),checks=[],fit_samples=dict(rows=[sample]))


def bill(qty="蓝色20克"):
    return [dict(name="PLA 打印耗材",quantity=qty),dict(name="PETG线材耗材",quantity="蓝色0.01 kg")]


class Plan(TestCase):
    def test_multiple_materials_coupon_and_time(self):
        r=model()
        original=deepcopy(r)
        p=filament.derive(r,bill())
        self.assertEqual(r,original)
        self.assertEqual((p["parts_g"],p["samples_g"],p["total_g"]),(17.9,.6,18.5))
        self.assertEqual(p["total_s"],(24+2+1)*3600+(7+17+5)*60+48+10+2)
        pla,pet=p["groups"]
        self.assertEqual((pla["parts"],pla["samples"],pla["line"]),(["tray","top"],["01"],1))
        self.assertEqual((pla["margin_g"],pet["margin_g"]),(2.7,8.8))
        self.assertIn("试样 01","\n".join(filament.guide(p)))

    def test_exact_amount_and_shortfall_including_sample(self):
        for qty,status in (("蓝色17.3g","pass"),("蓝色17.29克","fail")):
            r=model()
            filament.apply(r,dict(source_items=bill(qty)))
            self.assertEqual(r["checks"][0]["status"],status)
            self.assertEqual(r["checks"][0]["parts"],["top","tray"])
            self.assertEqual(r["checks"][1]["status"],"pass")

    def test_ambiguous_or_wrong_spool_is_not_used(self):
        for qty in ("一卷","20g","蓝色1袋","蓝色20米","蓝色1–20g","蓝色约20g","蓝色10g、蓝色20g","黑色20g","蓝色10g+赠5g"):
            self.assertNotIn("margin_g",filament.derive(model(),bill(qty))["groups"][0],qty)
        for name in ("PLA胶水","PLA+打印耗材","PLA、PETG打印耗材"):
            lot=bill()
            lot[0]["name"]=name
            self.assertNotIn("line",filament.derive(model(),lot)["groups"][0])
        for value in ("<a>","两种颜色/混合","蓝色\n白色","#123xyv",None):
            with self.assertRaises(ValueError):
                filament.color_label(value)

    def test_preview_fallback_cannot_approve_or_reject_colored_spool(self):
        r=model()
        for p in r["systems"]["prints"].values():
            p.pop("filament_color")
        r["design"]["parts"][1]["color"]="#FEFCFA"
        filament.apply(r,dict(source_items=bill("黑色5g、白色25g")))
        first,second,pet=r["filament"]["groups"]
        self.assertEqual((first["color"],second["color"],pet["color"]),("黑色","白色","#283438"))
        self.assertTrue(first["assumed"])
        self.assertEqual((first["margin_g"],second["margin_g"]),(-9.65,22.35))
        self.assertEqual([c["status"] for c in r["checks"]],["pending","pending"])

    def test_incomplete_receipt_and_unsupported_time_do_not_become_zero(self):
        r=model()
        r["systems"]["prints"]["top"]["slice_status"]="pending"
        r["systems"]["prints"]["hook"]["estimates"]["duration"]="未知"
        p=filament.derive(r,bill())
        self.assertEqual(p["missing"],["top"])
        self.assertIsNone(p["total_s"])
        self.assertIn("仅已试切部分",p["summary"])
        self.assertFalse(any("margin_g" in g for g in p["groups"]))
        r["fit_samples"]["rows"][0]["material"]="ABS"
        with self.assertRaises(ValueError):
            filament.derive(r,bill())
