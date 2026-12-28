import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from zhizao import m2_desktop_review as review


class PublicReferenceTests(unittest.TestCase):
    def setUp(self):
        self.variant="ZX-54B【无排针】"
        self.others=["ZX54B 已焊接","ZX-54B2 套件","ZX-54B-01 无排针"]
        self.row=dict(page=3,heading="板身图",field="板宽",value="13 mm",scope="drawing")
        self.anchor=dict(source_page=3,basis="ZX-54B 机械尺寸",model="ZX-54B")
        self.bind=dict(anchor=1,model="ZX54B",indices=[1],peers=[1],applicability="group")
        self.figures={i:str(i)*64 for i in (2,3,4,5)}

    def apply(self,*,anchor=None,binding=None,row=None,extras=(),conflict=False):
        row=row or self.row
        anchors=review.sheet_anchors([anchor or self.anchor],list(self.figures),self.variant)
        check=dict(indices=[1],variant_indices=[1],bindings=[binding or self.bind,*extras],conflict=conflict)
        matched,heading,listing=review.split_evidence([row],check,self.variant,self.others)
        self.assertEqual((matched,heading),([],""))
        checked=review.page_evidence(listing,[row],anchors,check,self.variant,self.others,self.figures)
        return checked[0] if checked else {}

    def test_public_group_retains_independent_evidence_and_never_approves_sku(self):
        self.assertEqual(self.apply(),dict(**self.row,**self.anchor,selected=self.variant,
                         applicability="group",peer_variants=self.others[:1],
                         figure_id="3"*64,source_figure="3"*64))
        self.assertEqual(self.apply(binding=dict(self.bind,applicability="model",peers=[]))["applicability"],"model")
        self.assertEqual(self.apply(conflict=True),{})

    def test_anchor_must_be_visible_in_figure_and_full_selected_model(self):
        for changes in (dict(model="ZX54"),dict(basis="仅有尺寸线"),dict(basis="ZX54B-01"),
                        dict(model="ZX-54B2",basis="ZX-54B2"),dict(source_page=True),dict(source_page=11),
                        dict(basis="ZX-54B 账号:abc"),dict(model="16mm",basis="16mm")):
            with self.subTest(changes=changes):
                got=self.apply(anchor=dict(self.anchor,**changes))
                self.assertEqual(got["applicability"],"listing")
                self.assertNotIn("model",got)

    def test_unverified_or_wrong_sibling_remains_listing(self):
        for changes in (dict(peers=[]),dict(peers=[2]),dict(peers=[1,3]),dict(peers=[True]),
                        dict(peers=[0]),dict(peers=[9]),dict(model="ZX-54"),dict(anchor=True),
                        dict(applicability="variant"),dict(indices=[2]),dict(indices=[True])):
            with self.subTest(changes=changes):
                self.assertEqual(self.apply(binding=dict(self.bind,**changes))["applicability"],"listing")
        other=dict(self.bind,applicability="model",peers=[])
        self.assertEqual(self.apply(extras=[other])["applicability"],"listing")

    def test_next_screen_alone_does_not_bind_a_drawing(self):
        self.assertEqual(self.apply(row=dict(self.row,page=4))["applicability"],"listing")
        same=self.apply(row=dict(self.row,page=4,heading="ZX-54B 尺寸图"))
        self.assertEqual(same["applicability"],"group")
        self.assertNotEqual(same["source_figure"],same["figure_id"])
        self.assertEqual(self.apply(row=dict(self.row,page=5,heading="ZX-54B 尺寸图"))["applicability"],"listing")

    def test_sibling_spelling_variations_do_not_create_unique_sku(self):
        self.assertFalse(review.column_matches("ZX-54B",self.variant,self.others))
        self.assertFalse(review.column_matches("ZX54B","ZX54B 套件",["ZX-54B 已焊"]))
        self.assertTrue(review.column_matches("ZX54B","ZX54B 套件",["ZX54B2 套件"]))

    def test_title_requires_full_identifier_before_skipping_visual_readback(self):
        self.assertTrue(review.full_option_in_title("系列 【ZX-54B】焊针版","ZX-54B"))
        for title in ("ZX-54B2","ZX-54B-R2","AZX-54B","ZX-54B.2"):
            self.assertFalse(review.full_option_in_title(title,"ZX-54B"))

    def test_hash_only_by_default_and_opt_in_public_figure_matches(self):
        import sys
        with patch.object(sys,"path",[str(Path(__file__).resolve().parents[1]/"tools"),*sys.path]):
            from desktop_selection import reference_figures
        frames=[Image.new("RGB",(8,12),color) for color in ("navy","green")]
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{"ZHIZAO_DESKTOP_EVIDENCE_ROOT":""}):
            first=reference_figures(frames,[2])
            self.assertEqual(set(first),{2})
            self.assertEqual(list(Path(folder).iterdir()),[])
            os.environ["ZHIZAO_DESKTOP_EVIDENCE_ROOT"]=folder
            self.assertEqual(first,reference_figures(frames,[2,2]))
            saved=list(Path(folder).iterdir())
            self.assertEqual(len(saved),1)
            self.assertEqual(saved[0].name,first[2]+".png")
            self.assertEqual(hashlib.sha256(saved[0].read_bytes()).hexdigest(),first[2])
