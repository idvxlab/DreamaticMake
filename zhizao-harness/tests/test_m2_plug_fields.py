"""A plug section must preserve its subject, orientation, units and full source row."""
from unittest import TestCase

from zhizao import m2_plug_fields as fields


LABEL = "设备端插头包胶（宽×高）"
ENGLISH = "Board-end plug overmold (W x H)"


def section(width=11, height=7):
    return dict(kind="plug_section", key="plug_overmold", value=[width, height], unit="mm")


class PlugSection(TestCase):
    def test_explicit_labels_and_axes_are_preserved(self):
        for label, value in (
            (LABEL, "11 × 7 mm"),
            ("板端插头包胶宽x高", "11毫米 x 7毫米"),
            ("控制板端插头包胶截面尺寸（宽×高）", "１１．０㎜×７．０㎜"),
            ("板端插头包胶", "宽11 mm × 高7 mm"),
            ("USB 设备端插头包胶", "11×7mm（宽×高）"),
            (ENGLISH, "11 mm x 7 mm"),
            ("Device plug overmould dimensions (width × height)", "11.0 × 7 mm"),
            ("USB device-end plug overmold", "W11mm x H7mm"),
            ("Device-side plug overmold", "11 x 7 mm (W x H)"),
        ):
            with self.subTest(label=label, value=value):
                self.assertEqual(fields.rating(label, value), section())
        self.assertEqual(fields.rating(ENGLISH, "7.25×11.5 mm"), section(7.25, 11.5))
        self.assertEqual(fields.rating(LABEL, "8×8 mm"), section(8, 8))

    def test_no_other_objects_or_uncertain_axes(self):
        for label in (
            "包装尺寸", "宽×高", "插头包胶（宽×高）", "设备端插头包胶", "板端插头包胶尺寸",
            "设备端插头包胶（高×宽）", "设备端插头金属壳（宽×高）", "板端插头屏蔽罩（宽×高）",
            "板端插头包胶开孔（宽×高）", "机壳侧孔（宽×高）", "主控板尺寸（宽×高）",
            "电脑端插头包胶（宽×高）", "板端线身（宽×高）", "弯头" + LABEL, LABEL + " L型",
            "设备端/电脑端插头包胶（宽×高）", "包装" + LABEL, "Device plug size (W x H)",
            "Device-end plug overmold (H x W)", "Plug overmold (W x H)",
            "Host plug overmold (W x H)", "Device-end plug shield (W x H)",
            "Device-end right-angle plug overmold (W x H)", "Device plug overmold",
        ):
            with self.subTest(label=label):
                self.assertIsNone(fields.rating(label, "11×7 mm"))

    def test_only_one_positive_pair_in_mm(self):
        for value in (
            "11×7", "11mm×7", "11cm×7mm", "11×7 cm", "11×7 mm²", "11×7±0.1 mm",
            "11 to 12 × 7 mm", "11(±1) × 7 mm", "约11×7mm", "≤11×7mm", "11×7×4mm",
            "11x7mm / 12x8mm", "11x7 mm (直头)", "L型 11×7mm", "11×7mm\n12×9mm",
            "1 1×7 mm", "1¹×7 mm", "11×−7mm", "0×7mm", "11×0.00mm", "11e1×7mm",
            "nan×7 mm", "9" * 350 + "×7 mm", "", [11, 7], None,
        ):
            with self.subTest(value=value):
                self.assertIsNone(fields.rating(LABEL, value))
        self.assertIsNone(fields.rating("板端插头包胶", "高7mm × 宽11mm"))

    def test_manufacturer_replays_and_matches_all_claim_fields(self):
        for sep in (": ", " | ", ": | ", "：", "="):
            row = ENGLISH + sep + "11 x 7 mm"
            with self.subTest(sep=sep):
                self.assertEqual(fields.from_line(row), section())
                self.assertEqual(fields.from_field(dict(section(), excerpt=row), manufacturer=True), section())
        original = dict(section(), excerpt=LABEL + "：11×7mm")
        for change in (
            dict(value=[7, 11]), dict(value=[1, 7]), dict(value=["11", "7"]), dict(unit="cm"),
            dict(kind="operating_range"), dict(key="width"), dict(excerpt=""),
            dict(excerpt=LABEL + "：11×7mm | 12×8mm"), dict(excerpt="包装：" + original["excerpt"]),
            dict(excerpt=LABEL + "：1×7mm", value=[True, 7]),
        ):
            with self.subTest(change=change):
                self.assertIsNone(fields.from_field({**original, **change}, manufacturer=True))
        self.assertIsNone(fields.from_field(original))

    def test_merchant_replays_whole_row_and_source_type(self):
        row = dict(name=LABEL, value="11×7", unit="mm", source="参数表第3行", quote=LABEL + "：11 × 7 mm")
        for source in ("参数表", "参数表第1行", "详情图2"):
            for sep in ("", " ", "：", " | ", "=", ": | "):
                with self.subTest(source=source, sep=sep):
                    self.assertEqual(fields.from_field(dict(row, source=source, quote=LABEL+sep+"11×7mm")), section())
        self.assertEqual(fields.from_field(dict(row, value="11×7mm", unit="")), section())
        self.assertIsNone(fields.from_field(row, manufacturer=True))
        for change in (
            dict(source="标题"), dict(source="详情图0"), dict(source="参数表第1行、详情图2"),
            dict(source="SKU选项"), dict(source=None), dict(name="插头包胶（宽×高）"),
            dict(value="11×8"), dict(unit="cm"), dict(unit=None), dict(unit=""), dict(quote="11×7mm"),
            dict(quote="电脑端插头包胶（宽×高）:11×7mm"), dict(quote=LABEL+"：1 1×7mm"),
            dict(quote=LABEL+"：11×7"), dict(quote=row["quote"]+"；另款 9×8mm"),
            dict(quote=row["quote"]+"（弯头）"), dict(quote="仅A款 "+row["quote"]),
        ):
            with self.subTest(change=change):
                self.assertIsNone(fields.from_field({**row, **change}))
