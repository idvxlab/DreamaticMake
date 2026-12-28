"""Raw sheet screening, unchanged offline CAD cut requirements and SKU counts."""
from copy import deepcopy
import unittest

from zhizao import m2_fit as fit, m2_packs, m2_processing, m2_sheet_fit as sheet
from zhizao import m2_variant_review as options, m2_visual_assessment as visual


def sample(detail="裁出62×29mm整片，不拼条、不叠层。另裁两片16×18mm用于固定。",
           minimum="片材至少100×100mm", local=(62, 29, 1), basis="design"):
    item = dict(part="mat", name="绝缘泡棉胶片", quantity="1张", detail=detail, specs=[
        dict(value="厚1mm", basis="design"), dict(value=minimum, basis=basis)])
    data = dict(items=[item], design=dict(parts=[dict(id="mat")], layout={
        "slots": [dict(part="mat", size=[62, 29, 1])]}), checks=[], interfaces={}, requests=[],
        readback=dict(parts={"mat": dict(size=local, local_size=local)}) if local else {})
    return item, data


def context(**args):
    return fit.context(*sample(**args))


def review(lines, **args):
    return visual.assess(dict(heading="测试款", quotes=lines), context(**args))


def detail(lines):
    variants = ["小款", "大款"]
    current = variants[0]
    return dict(options=variants, selected=current, version="fixture", verdict="candidate",
                selection={"requested": current}, sku_review={"status": "confirmed", "groups": [
                    {"name": "款式", "selected": current, "options": variants}]},
                section=dict(heading=current, variant=current, table_digest="b"*64, rows=len(lines)),
                parameters=lines, fields=[], unknown=[])


class SheetFitTest(unittest.TestCase):
    def test_stock_is_the_public_requirement_not_the_mounted_piece(self):
        item, values = sample()
        before = deepcopy(item)
        ctx = fit.context(item, values)
        self.assertTrue(m2_processing.is_finish(item["detail"]))
        self.assertNotIn("62", m2_processing.stock_text(item["detail"]))
        self.assertNotIn("16×18", m2_processing.stock_text(item["detail"]))
        text = " ".join(options.reference(ctx, item=item))
        self.assertIn("100 × 100", text)
        self.assertNotIn("62", text)
        self.assertNotIn("预留空间", text)
        self.assertEqual(item, before)
        self.assertEqual(ctx["sheet_stock"]["design_status"], "matched")
        self.assertEqual(ctx["sheet_stock"]["cuts"][0]["part"], "mat")
        self.assertEqual(ctx["sheet_stock"]["cuts"][1]["count"], 2)
        self.assertFalse(fit._fit_gaps(ctx, {k: {"mm": v} for k, v in
                                           zip(("length", "width", "height"), (100, 100, 1))}, {}))
        self.assertIsNone(visual.reservation([100, 100, 1], ctx))

    def test_constructive_yield_does_not_buy_verify_or_estimate_by_area_alone(self):
        for lines in (["产品尺寸:100×100×1mm", "厚度:1mm"], ["长度:10cm", "宽度:100mm", "厚度:1mm"],
                      ["单片尺寸:10厘米×10厘米", "厚度:0.1cm"], ["长×宽×厚:100×100×1毫米"]):
            with self.subTest(lines=lines):
                result = review(lines)
                self.assertEqual(result["status"], "blocked")
                self.assertFalse(any(row["status"] == "pass" for row in result["checks"]))
                self.assertNotIn("reservation_check", result)
                check = result["sheet_check"]
                self.assertEqual((check["status"], check["sets_per_sheet"]), ("nominal_fit", 3))
                self.assertEqual([b["count"] for b in check["bands"]], [3, 6])
                end = 0
                for b in check["bands"]:
                    self.assertGreaterEqual(b["start_mm"], end)
                    end = b["start_mm"]+b["rows"]*b["height_mm"]
                    self.assertLessEqual(end, 100)
                    self.assertLessEqual(b["columns"]*b["width_mm"], 100)
                self.assertNotIn("pack_count", check)
                self.assertIn("零切缝", check["summary"])

    def test_explicit_sheet_minimum_even_when_primary_alone_would_fit(self):
        for text in ("50×25mm", "62×29mm", "200×99mm"):
            result = review(["单片尺寸:"+text, "厚度:1mm"])
            self.assertEqual(result["status"], "mismatch")
            failed = [c["label"] for c in result["checks"] if c["status"] == "fail"]
            self.assertEqual(failed, ["片材至少100×100mm"])
            self.assertNotIn("reservation_check", result)
        result = review(["单片尺寸:150×120mm", "厚度:2mm"])
        self.assertEqual(result["status"], "mismatch")
        self.assertEqual([c["key"] for c in result["checks"] if c["status"] == "fail"], ["thickness"])

    def test_disputed_or_ambiguous_dimensions_and_missing_readback_are_not_inferred(self):
        for labels in (["包装尺寸:120×120mm", "厚度:1mm"], ["产品尺寸:100×100×1mm"],
                       ["单片尺寸:120×120mm", "单片尺寸:60×60mm", "厚度:1mm"],
                       ["单片尺寸:120×120mm", "厚度:1mm", "厚度:2mm"],
                       ["单片尺寸:50×80mm或100×100mm", "厚度:1mm"]):
            result = review(labels)
            self.assertEqual((result["status"], result["sheet_check"]["status"]), ("blocked", "unknown"))
        result = review(["单片尺寸:120×120mm", "厚度:1mm"], local=None)
        self.assertEqual(result["sheet_check"]["status"], "unknown")

    def test_conflicting_published_stock_and_merchant_rows_hold_the_verdict(self):
        evidence = dict(heading="测试款", quotes=["单片尺寸:50×25mm", "厚度:1mm"])
        for other in (dict(published=[[100, 100, 1]]),
                      dict(facts=[dict(authoritative=True, key="width", value=100, unit="mm")])):
            result = visual.assess(evidence, context(), **other)
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["reservation_check"], "source_conflict")
            self.assertEqual(result["sheet_check"]["status"], "unknown")

    def test_unchanged_cutting_text_cannot_rebind_to_a_secondary_piece_after_a_revision(self):
        for local in ([55, 29, 1], [62, 29, 2], [16, 18, 1]):
            result = review(["单片尺寸:100×100mm", "厚度:1mm"], local=local)
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["sheet_check"]["status"], "design_conflict")
            self.assertTrue(fit._fit_gaps(context(local=local), {}, {}))
        result = review(["单片尺寸:100×100mm", "厚度:1mm"], local=[29, 62, 1])
        self.assertEqual(result["sheet_check"]["status"], "nominal_fit")

    def test_failed_banding_and_ambiguous_or_absent_cut_counts_are_not_sku_failures(self):
        for spec in ("裁出62×29mm。另裁一片90×72mm。", "裁出62×29mm，另裁若干小片。", "",
                     "裁出62×29mm或裁出65×30mm。", "裁出62×29mm和16×18mm各两片。"):
            result = review(["单片尺寸:100×100mm", "厚度:1mm"], detail=spec)
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["sheet_check"]["status"], "unknown")
            self.assertIsNone(result["sheet_check"]["sets_per_sheet"])
        self.assertNotIn("sheet_stock", context(basis="assumption"))
        self.assertNotIn("sheet_stock", context(minimum="成品尺寸100×100mm"))

    def test_only_an_explicitly_better_sibling_addresses_the_existing_conflict(self):
        table = dict(link="https://item.jd.com/2024.html", title="测试产品 小款", selected="小款",
                     options=["小款", "大款"], sections=[
                         dict(heading="小款", lines=["单片尺寸:50×25mm", "厚度:1mm"]),
                         dict(heading="大款", lines=["单片尺寸:110×100mm", "厚度:1mm"])])
        ctx = context()
        rules = [r["label"] for r in ctx["requirements"] if r["hard"]]
        result = options.screen(table, "JD", ctx, rules)
        self.assertEqual(result, dict(conflicts=["片材至少100×100mm"], alternatives=1, layout_or_control=[]))
        for lines in (["单片尺寸:120×100mm"], ["厚度:1mm"], ["单片尺寸:120×100mm", "厚度:2mm"]):
            table["sections"][1]["lines"] = lines
            self.assertEqual(options.screen(table, "JD", ctx, rules)["alternatives"], 0)

    def test_formal_candidate_replay_and_pack_units_are_independent(self):
        ctx = context()
        for width, expected in ((25, "mismatch"), (100, "blocked")):
            chosen = detail([f"单片尺寸:100×{width}mm", "厚度:1mm"])
            reviewed = fit._assess(dict(detail=chosen, url="https://item.jd.com/2024.html"), ctx, [], False)
            self.assertEqual(reviewed["status"], expected)
            self.assertIn("sheet_check", reviewed)
            self.assertNotIn("dimensions", reviewed)
            chosen["stale"] = True
            stale = fit._assess(dict(detail=chosen), ctx, [], False)
            self.assertNotIn("sheet_check", stale)
        pack = m2_packs.estimate(ctx["quantity"], dict(selected="每包2张", options=["每包2张"], version="test"))
        self.assertEqual((pack["pack_count"], pack["surplus_units"]), (1, 1))
        self.assertIsNone(m2_packs.estimate(ctx["quantity"], dict(selected="每包3片", options=["每包3片"], version="test")))

    def test_structured_cuts_are_separate_from_raw_stock_terms(self):
        item, values = sample(detail="")
        item["specs"].append(dict(basis="design", value="裁出62×29mm。另裁两片16×18mm。"))
        self.assertEqual(len(m2_processing.stock_specs(item)), 2)
        self.assertEqual(len(m2_processing.finish_specs(item)), 1)
        self.assertEqual(fit.context(item, values)["sheet_stock"]["design_status"], "matched")
        self.assertEqual(sheet._cuts(item)[1]["count"], 2)
