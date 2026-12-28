"""Offline regressions for SKU attribution and privacy of public crops."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from PIL import Image

from zhizao import m2_desktop_review as review


SG90 = "SG909g舵机（塑料齿）180°【电压5V】"


class ColumnOwnership(TestCase):
    def test_sheet_filters_invalid_pages_before_independent_review(self):
        shared=dict(page=4,scope="drawing",field="排距",value="25.400 mm",heading="尺寸图")
        same=dict(page=5,scope="variant",field="内径",value="8 mm",heading="R8")
        rows=review.sheet_rows([shared,same,dict(shared,page=2),dict(shared,scope="unknown"),
                                dict(shared,field="收货地址"),dict(shared,heading="请联系客服")],[4,5])
        self.assertEqual(rows,[shared,same])
        self.assertEqual(review.split_evidence(rows,dict(indices=[1,2],variant_indices=[1]),"R8",[]),([],"",[shared]))
        self.assertEqual(review.split_evidence(rows,dict(indices=[1,2],variant_indices=[1,2]),"R8",["R8 其它款"]),([],"",[shared]))
        self.assertEqual(review.split_evidence(rows,dict(indices=[1,2],variant_indices=[1,2],conflict=True),"R8",[]),([],"",[]))
        with self.assertRaises(ValueError):
            review.numbered_sheet([Image.new("RGB",(120,180))],[0])

    def test_adjacent_models_and_numbers_are_not_substrings(self):
        for left, right in (("5V版", "15V版"), ("5V", "1.5V"), ("LM8UU", "LM8UUL"),
                            ("MG90", "MG90S"), ("A123", "A1234"), ("S2", "S20"),
                            ("5V", "5V2"), ("SG90", "XSG90"), ("慢速版", "慢速版满配")):
            with self.subTest(left=left, right=right):
                self.assertFalse(review.column_matches(left, right))
                self.assertFalse(review.column_matches(right, left))
                self.assertFalse(review.column_matches(left, right, [left]))
                self.assertTrue(review.column_matches(right, right, [left]))

    def test_unique_model_and_compact_weight_remain_supported(self):
        self.assertTrue(review.column_matches("SG90", SG90, ["MG90S 金属齿", "SG90S"]))
        self.assertTrue(review.column_matches("ＳＧ－９０", SG90))
        self.assertTrue(review.column_matches("R8", "直线轴承 R8", ["R80", "R6"]))
        self.assertTrue(review.column_matches("MG90S", "MG90S 180° 金属齿", ["MG90 180°"]))
        self.assertFalse(review.column_matches("SG90", "SG900"))
        self.assertFalse(review.column_matches("SG90", "SG909ghz"))
        self.assertFalse(review.column_matches("SG9", SG90))

    def test_common_heading_does_not_settle_sibling_variants(self):
        for other in (SG90.replace("180°", "360°"), SG90.replace("5V", "6V"),
                      "SG90 360°", "SG90-6V", "SG90 金属齿", "SG90", "SG906V版", "SG90360°"):
            with self.subTest(other=other):
                self.assertFalse(review.column_matches("SG90", SG90, [other]))
        self.assertTrue(review.column_matches("SG90 180° 5V", "SG90 180° 5V", ["SG90 180° 6V"]))
        self.assertFalse(review.column_matches("SG90", "SG90", ["SG90 360°"]))
        self.assertFalse(review.column_matches("详细参数", "详细参数"))
        self.assertFalse(review.column_matches("规格型号", SG90))
        self.assertFalse(review.column_matches(" ", "R8"))
        self.assertFalse(review.column_matches("R8", "登录后查看 R8"))

    def test_second_read_cannot_authorize_an_ambiguous_family(self):
        answer = dict(heading="SG90", rows=[dict(field="电压", value="5 V")])
        check = dict(selectedColumn="SG90", indices=[1], conflict=False)
        self.assertEqual(review.verified(answer, check, SG90, ["SG90 360°"]), [])
        self.assertEqual(review.verified(answer, check, SG90, ["MG90S"]), answer["rows"])


BOX = (0, 80, 1440, 980)


def row(name, box, role=50020):
    return SimpleNamespace(name=name, role=role, box=box)


def fixture():
    return Mock(picture=Mock(side_effect=lambda area:Image.new("RGB", (area[2]-area[0], area[3]-area[1]), "blue")))


class ProtectedCrops(TestCase):
    def test_native_crops_share_one_frame_and_are_all_validated_first(self):
        class Native:
            def __init__(self):
                self.calls=[]
            def pictures(self,areas):
                self.calls.append(tuple(areas))
                return [Image.new("RGB",(r-x,b-y)) for x,y,r,b in areas]
        host=Native()
        cards=[row("轴承座", (150,300,360,346)),row("轴承套", (400,300,640,350))]
        review.picture_rows(host,BOX,cards,rows=cards)
        self.assertEqual(host.calls,[tuple(n.box for n in cards)])
        with self.assertRaises(review.UnsafeCrop):
            review.picture_rows(host,BOX,cards,rows=[*cards,row("立即购买",(420,320,567,341))])
        self.assertEqual(len(host.calls),1)

    def test_verified_pair_may_drop_empty_space_next_to_the_thumbnail(self):
        thumb=row("绿色 常开", (840,300,883,343), 50006)
        title=row(thumb.name, (897,308,1024,336))
        thumb.center=(861,321)
        title.center=(960,322)
        control=row("", (943,336,1027,364),50004)
        host=fixture()
        review.picture_rows(host,BOX,[thumb],True,rows=[thumb,title,control],labels=[title])
        area=host.picture.call_args.args[0]
        self.assertGreater(area[2],thumb.box[2])
        self.assertLess(area[2],title.box[0])
        self.assertLess(area[2],control.box[0])
        # The native browser can show only the left portion of the text at
        # its right edge. The full name must still match the visible image.
        clipped=fixture()
        review.picture_rows(clipped,(0,80,952,980),[thumb],True,rows=[thumb,title,control],labels=[title])
        self.assertEqual(clipped.picture.call_args.args[0],area)
        mismatch=row("其它款式",title.box)
        with self.assertRaises(review.UnsafeCrop):
            review.picture_rows(host,BOX,[thumb],True,rows=[thumb,mismatch,control],labels=[mismatch])
        for hidden in ((943,335,1027,364),(882,338,901,344),(888,336,1027,364)):
            host=fixture()
            with self.assertRaises(review.UnsafeCrop):
                review.picture_rows(host,BOX,[thumb],True,rows=[thumb,title,row("",hidden,50004)],labels=[title])
            host.picture.assert_not_called()

    def test_vertical_padding_clear_of_sticky_input_before_capture(self):
        option=row("开发板 焊针标准款",(840,300,883,343),50006)
        host=fixture()
        under=row("",(825,347,875,390),50004)
        review.picture_rows(host,BOX,[option],True,rows=[option,under])
        area=host.picture.call_args.args[0]
        self.assertLess(area[3],under.box[1])
        self.assertGreaterEqual(area[3],option.box[3])
        host=fixture()
        overlay=row("",(825,342,875,390),50004)
        with self.assertRaises(review.UnsafeCrop):
            review.picture_rows(host,BOX,[option],True,rows=[option,overlay])
        host.picture.assert_not_called()

    def test_risky_neighbour_in_padded_option_aborts_the_entire_sheet(self):
        options = [row("R6", (840, 300, 985, 340)), row("R8", (840, 356, 985, 396))]
        for name, role in (("收货地址", 50020), ("收 货 地 址", 50020), ("手机号", 50020),
                           ("138 1234 5678", 50020), ("", 50004), ("输入", 50003)):
            with self.subTest(name=name, role=role):
                host = fixture()
                private = row(name, (990, 355, 1064, 392), role)
                with self.assertRaisesRegex(review.UnsafeCrop, "^private$"):
                    review.picture_rows(host, BOX, options, True, rows=[*options, private])
                host.picture.assert_not_called()

    def test_overlapping_card_labels_are_filtered_before_capture(self):
        card = row("低噪声直线轴承", (150, 330, 490, 442))
        host = fixture()
        with self.assertRaisesRegex(review.UnsafeCrop, "^private$"):
            review.picture_rows(host, BOX, [card], rows=[card, row("立即购买", (250, 344, 340, 370))])
        host.picture.assert_not_called()

    def test_adjacent_but_nonoverlapping_personal_panel_allows_public_crop(self):
        card = row("低噪声直线轴承", (150, 330, 490, 442))
        host = fixture()
        picture = review.picture_rows(host, BOX, [card], rows=[card, row("收货地址", (490, 344, 610, 370))])
        host.picture.assert_called_once_with((150, 330, 490, 409))
        self.assertEqual(picture.size, (340, 88))
