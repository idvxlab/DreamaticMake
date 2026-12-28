"""Pure merchant-label extraction, with no desktop, catalog or model calls."""
from unittest import TestCase

from zhizao.m2_option_specs import explicit_rows


class OptionAnnotations(TestCase):
    def check(self,label,*expected):
        with self.subTest(label=label):
            rows=explicit_rows(label)
            self.assertEqual(rows,[dict(field=k,value=v) for k,v in expected])
            self.assertEqual(explicit_rows(label),rows)
            self.assertTrue(all(row["value"] in label for row in rows))
            if rows:
                rows[0]["value"]="changed outside parser"
                self.assertEqual(explicit_rows(label)[0]["value"],expected[0][1])

    def test_axes_remain_separate_and_keep_their_source_units(self):
        self.check("长度40mm宽20mm厚0.6mm",("长度","40mm"),("宽度","20mm"),("厚度","0.6mm"))
        self.check("外形边长：50 毫米",("外形边长","50 毫米"))
        self.check("AA-90【板长 2.50 cm，板宽 １６ ｍｍ】",("板长","2.50 cm"),("板宽","１６ ｍｍ"))
        self.check("10mm长 2mm厚",("长度","10mm"),("厚度","2mm"))
        self.check("内径 5mm 外径 8mm",("内径","5mm"),("外径","8mm"))
        self.check("蓝色【安装孔中心距 45.2 毫米】",("安装孔中心距","45.2 毫米"))

    def test_wire_pitch_and_core_count_are_not_electrical_or_connector_ratings(self):
        self.check("线长 20 cm 3芯",("线长","20 cm"),("芯数","3芯"))
        self.check("2.54mm间距",("间距","2.54mm"))
        self.check("２.００ｍｍ针距",("针距","２.００ｍｍ"))
        self.check("3芯线",("芯数","3芯"))
        self.check("导线芯数:3",("导线芯数","3"))
        self.check("导线长度 ３０　ｍｍ",("线长","３０　ｍｍ"))
        self.check("3.3V 线长15cm",("线长","15cm"))
        self.check("线长: 1.50  M  芯数: ３芯",("线长","1.50  M"),("芯数","３芯"))

    def test_material_grades_and_part_qualifiers_are_literal(self):
        self.check("材质:PA66 线长1m",("材质","PA66"),("线长","1m"))
        self.check("外壳材质：304不锈钢",("外壳材质","304不锈钢"))
        self.check("线芯材质：纯铜",("线芯材质","纯铜"))
        self.check("材质：pEtG",("材质","pEtG"))
        self.check("材料：ABS  厚度: 1.25毫米",("材料","ABS"),("厚度","1.25毫米"))
        for label in ("材质:PLA+","材质:PLA-CF","材质:铜包铝","材质:不锈钢色","材质:ABS或PC","材质:ABS/PETG"):
            self.check(label)

    def test_dimensions_preserve_one_tuple_without_assigning_axes(self):
        self.check("外形尺寸 30 × 40 × 25 mm",("外形尺寸","30 × 40 × 25 mm"))
        self.check("产品尺寸:20mmx10mm",("产品尺寸","20mmx10mm"))
        self.check("板体尺寸 6*9 厘米",("板体尺寸","6*9 厘米"))
        for label in ("M4×20mm","25×30×3mm","尺寸 1x2x3","尺寸1mm×2cm","尺寸 30×20×0mm",
                      "尺寸 20mm×10×4mm","尺寸3x4x5x6mm","包装尺寸 20×40mm","尺寸 45×20 mm x2"):
            self.check(label)

    def test_nominal_angle_is_not_a_control_mode_or_a_computed_span(self):
        self.check("AA41【旋转180°】",("标称转角","180°"))
        self.check("AA41带限位0-180度仓直发",("标称转角","0-180度"))
        self.check("标称转角：0° 至 90°",("标称转角","0° 至 90°"))
        self.check("公称转角 180 °",("标称转角","180 °"))
        for label in ("AA41180°","AA41 180°","90度弯头","转角 ±90°","旋转180°/s","连续旋转 180°",
                      "旋转 360°","转速 180度每秒","标称转角 0°","摆角90-180度","旋转 180° 270°",
                      "旋转速度 3转","转角 180度左右","限位 180","温度180度","旋转180° 另购附件"):
            self.check(label)

    def test_ambiguous_multiple_negative_or_bundled_readings_are_not_salvaged(self):
        self.check("线长20cm 线长20cm",("线长","20cm"))
        for label in ("线长20cm 线长30cm","线长20cm 30cm","总长30mm 长20mm",
                      "外形尺寸30x40mm 尺寸20x10mm","材质 ABS 材料 PC",
                      "型号:长度20mm","标题:产品 线长20mm","搜索词 线长20cm",
                      "AA-41 长25mm BB-22 宽15mm","20/30mm厚","长10~20mm","线长 20cm ±1cm",
                      "产品 线长20cm 2根装","线长20cm 2件","线长 20cm+转接头","线长1米/2米","线长20cm任选",
                      "组合装 厚度3mm","本体和配件 厚度1mm","套餐A 长度10mm","不带线 线长20cm",
                      "线长 20cm（参考）","线长20cm 无插头","线长 0cm","线长 0.00000m","长度 30",
                      "适配板 宽度15mm","尺寸待定","厚度0.05mm²","厚度2mm以上"):
            self.check(label)

    def test_identifiers_quantity_and_unlabelled_numbers_cannot_supply_interfaces(self):
        for label in ("AA-1234","RX20mm","XH2.54-3P","SM2.54端子","3P","2芯片","AX34芯",
                      "24AWG","5V 3A 15W","额定电流2A 供电电压12V","12V常开右出线",
                      "螺丝 M3×12","直径4","轴长20mm","适用孔距32mm","铜色","高强度","红色"):
            self.check(label)

    def test_bad_input_cannot_be_cast_to_a_string_or_leak_private_material(self):
        for label in (None,3,True,[],{},{"title":"线长15cm"},{"variant":"线长15cm"},""," ",
                      "线长1m\n红色","线长 2m\t蓝色","地址 线长3米","线长3米 付款","线长3米 https://example.org",
                      "线长1米 13311112222","线长1m\u200b","线长1m"+" "*126,
                      "长1mm宽2mm高3mm厚4mm线长5mm针距6mm内径7mm外径8mm板长9mm"):
            self.assertEqual(explicit_rows(label),[])
