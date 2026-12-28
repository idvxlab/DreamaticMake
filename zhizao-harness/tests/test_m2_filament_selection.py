"""A printed design sets a material requirement, not a merchant verification."""
import unittest

from zhizao import m2_fit, m2_sources_fields, m2_visual_assessment, m2_variant_review, m6_filament


def context(color="橘色", planned="PLA"):
    item = dict(name="PLA打印耗材", quantity="橘色500g", part="",
                specs=[dict(value=color, basis="user"), dict(value="PLA", basis="assumption")])
    prints = [dict(part="shell", material=planned, filament_color=color)] if planned else []
    values = dict(items=[item], design=dict(systems=dict(prints=prints)), checks=[], requests=[], interfaces={})
    return m2_fit.context(item, values)


class FilamentSelection(unittest.TestCase):
    def test_color_and_print_grade_are_independent_print_profile_is_not_product_evidence(self):
        for color in ("橘色", "橙色", "蜜橘哑光色"):
            hard = {r["key"]: r for r in context(color)["requirements"] if r["hard"]}
            self.assertEqual(hard["filament_material"]["value"], "PLA")
            self.assertEqual(hard["filament_material"]["basis"], "design")
            if color != "蜜橘哑光色":
                self.assertEqual(hard["filament_color"]["value"], "橙色")
        for planned in (None, "PETG"):
            self.assertFalse(any(r["key"] == "filament_material" and r["hard"]
                                 for r in context(planned=planned)["requirements"]))

    def test_same_color_cannot_override_material_and_merchants_cannot_approve(self):
        for material, expected in (("PLA", "blocked"), ("PLA+", "mismatch"), ("PLA-CF", "mismatch"),
                                   ("PETG", "mismatch"), ("PLA/PETG", "blocked"), ("", "blocked")):
            lines = ["颜色:橘色"] + (["耗材材质:"+material] if material else [])
            result = m2_visual_assessment.assess(dict(heading="橘色", quotes=lines), context())
            self.assertEqual(result["status"], expected, material)
            self.assertFalse(any(c["status"] == "pass" for c in result["checks"]))
        for label in ("包装材质", "线盘材质", "适用材料"):
            result = m2_visual_assessment.assess(dict(heading="橘色", quotes=[label+":PETG"]), context())
            self.assertEqual(result["status"], "blocked")

    def test_selected_variant_bound_field_and_conflicting_option(self):
        ctx = context()
        for selected, variant, expected in (("橘色", "橘色", "mismatch"), ("橘色", "黑色", "blocked"),
                                            ("PETG", "黑色", "mismatch"), ("PLA", "黑色", "blocked")):
            field = dict(name="材质", value="PETG", unit="", quote="材质:PETG", source="款式", variant=variant)
            detail = dict(options=[selected], selected=selected, version="fixture", fields=[field], unknown=[])
            self.assertEqual(m2_fit._assess(dict(detail=detail), ctx, [], False)["status"], expected)
            if selected == variant:
                field["quote"] = "包装材质:PETG"
                self.assertEqual(m2_fit._assess(dict(detail=detail), ctx, [], False)["status"], "blocked")

    def test_authoritative_grade_and_color_are_separate_evidence(self):
        ctx = context()
        material = m2_sources_fields._rating("Filament material: PLA")
        color = m2_sources_fields._rating("Filament color: orange")
        facts = [dict(f, authoritative=True, source="测试厂家资料") for f in (material, color)]
        rules = [r for r in ctx["requirements"] if r["hard"]]
        self.assertEqual(len(rules), 2)
        self.assertEqual([m2_fit._check(r, facts)["status"] for r in rules], ["pass", "pass"])
        self.assertEqual(sum(m2_fit._check(r, facts[1:])["status"] == "pass" for r in rules), 1)
        self.assertFalse(m6_filament._lots([dict(name="PLA-CF打印耗材", quantity="橘色500g")]))

    def test_sibling_must_address_the_material_conflict(self):
        ctx = context()
        table = dict(link="https://item.jd.com/2024.html", title="测试产品 甲款", selected="甲款",
                     options=["甲款", "乙款"], sections=[
                         dict(heading="甲款", lines=["颜色:橘色", "材质:PETG"]),
                         dict(heading="乙款", lines=["颜色:橘色", "材质:PLA"])])
        hard = [r["label"] for r in ctx["requirements"] if r["hard"]]
        self.assertEqual(m2_variant_review.screen(table, "JD", ctx, hard)["alternatives"], 1)
        table["sections"][1]["lines"] = ["颜色:橘色"]
        self.assertEqual(m2_variant_review.screen(table, "JD", ctx, hard)["alternatives"], 0)
