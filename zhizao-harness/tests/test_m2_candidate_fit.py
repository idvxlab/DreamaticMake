"""Offline replacement trials, evidence boundaries and stale-project protection."""
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock

import cadquery as cq

from zhizao import m1, m1_geometry as geo, m2_assets as assets, m2_interfaces as interfaces
from zhizao import m2_candidate_fit as fit, m2_resources as resources, m2_research as research
from zhizao import m6_candidate_clearance as clearance


ARCHIVE=("https://pip-assets.raspberrypi.com/categories/100-raspberry-pi-pico/"
         "documents/RP-123456-DS-3-Board-step.zip")
META=dict(name="供应商部件",version="1",source=ARCHIVE,evidence="已下载",applicability="装配",simplifications="无")
HASH="ab"*32


class Placement(unittest.TestCase):
    def test_all_rotations_match_cadquery_without_reflections(self):
        actual=set()
        for rotation,order in fit._turns():
            point=cq.Vertex.makeVertex(2,3,5).moved(cq.Location(0,0,0,*rotation)).Center().toTuple()
            self.assertEqual([round(v) for v in point],fit._transform([2,3,5],order))
            actual.add(order)
        self.assertEqual(len(actual),24)

    def test_preserve_axis_order_when_the_replacement_is_much_thinner(self):
        old=cq.Workplane().box(62,29,18).val().translate((7,26,18))
        new=cq.Workplane().box(21,3.73,52.3).val()
        poses,tied=fit._poses(old,new)
        self.assertGreaterEqual(tied,2)
        self.assertLessEqual(len(poses),4)
        for p in poses:
            size=geo._measure(new.moved(cq.Location(*p["offset"],*p["rotation"])))["size"]
            self.assertEqual([round(v,3) for v in size],[52.3,21,3.73])
        self.assertEqual(poses[0]["datum"]["axis"],"-Z")

    def test_no_flat_reference_is_only_a_center_guess(self):
        s=cq.Workplane().sphere(3).val()
        poses,tied=fit._poses(s.translate((4,5,6)),s)
        self.assertEqual(tied,24)
        self.assertEqual(len(poses),4)
        self.assertEqual(poses[0]["datum"]["method"],"bounds_center")
        self.assertEqual(poses[0]["offset"],[4,5,6])

    def test_probe_checks_replacement_and_neighbours_not_old_volume(self):
        a=cq.Solid.makeBox(2,2,2)
        b=a.translate((8,0,0))
        new=a.translate((4,0,0))
        world=clearance._World("a",HASH,{"a":(a,geo._measure(a)),"b":(b,geo._measure(b))},
                               clearance.reserve._Budget())
        def probe(lo,hi):
            return fit._probe(cq,clearance,world,new,[lo,0,0,hi,2,2])
        self.assertEqual(probe(0,2)["status"],"clear")
        self.assertEqual(probe(2,4)["contacts"],["a"])
        self.assertEqual(probe(2,4)["nearest_other_mm"],4)
        blocked=probe(5,9)
        self.assertTrue(blocked["assumption"])
        self.assertEqual(blocked["checked_parts"],2)
        self.assertEqual(blocked["blockers"],["a","b"])
        for p in blocked["pairs"]:
            self.assertAlmostEqual(p["intersection_mm3"],4)
        world.attempts=24
        self.assertFalse(probe(0,2)["complete"])

    def test_partial_pose_parameters_stale_version_and_invalid_spaces(self):
        for args in (dict(b="b"),dict(page=0),dict(rotation=[0]*3),dict(offset=[0]*3),
                     dict(rotation=[True,0,0],offset=[1,2,3])):
            with self.assertRaises(ValueError):
                fit._arguments(args)
        for box in ([0,0,0,1,1], [0]*6, [0,0,0,-1,2,3],[False,0,0,1,1,1],[0,0,0,1,math.inf,2]):
            with self.assertRaises(ValueError):
                fit._bounds(box)
        with self.assertRaisesRegex(ValueError,"同时指定"):
            fit.compare(None,{},None,b"",dict(a="a",probe=[0,0,0,1,2,3]))
        with self.assertRaisesRegex(ValueError,"唯一"):
            fit.compare(None,{"design":{"parts":[]}},None,b"",dict(a="missing"))

    def test_separate_gap_contact_size_assumptions_from_approval(self):
        row=dict(comparison=dict(complete=True,blockers=[],contacts=[]),tools=[],separations=[])
        self.assertEqual(fit._assessment(row)[0],"position_unverified")
        row["comparison"]["contacts"]=["pad"]
        self.assertEqual(fit._assessment(row)[0],"contact")
        row["separations"]=[dict(status="short")]
        self.assertEqual(fit._assessment(row)[0],"insufficient_gap")
        row.update(reserve=dict(status="over"))
        self.assertEqual(fit._assessment(row)[0],"over_reservation")
        row["comparison"]["blockers"]=["piece"]
        self.assertEqual(fit._assessment(row)[0],"interference")
        row["whole_part"]=dict(status="different")
        self.assertEqual(fit._assessment(row)[0],"whole_part_mismatch")
        row["comparison"]["complete"]=False
        self.assertEqual(fit._assessment(row)[0],"unknown")

    def test_local_hard_envelope_uses_original_pose(self):
        original=dict(old_rotation=[0,0,90],old_offset=[10,20,30],
                      slot=dict(size=[3,8,3],user_envelope=dict(local_mm=[8,3,2],source_revision=7)))
        box=cq.Solid.makeBox(8,3,2).moved(cq.Location(10,20,30,0,0,90))
        result=fit._requirements(original,box,geo._measure(box),cq)
        self.assertEqual(result["whole_part"]["status"],"same_size")
        self.assertEqual(result["reserve"]["status"],"within_size")


class Provenance(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lib=self.root/"library"
        self.enterContext(patch.dict(os.environ,ZHIZAO_LIBRARY=str(self.lib)))
        self.store=m1.Store(self.root/"design")

    def test_family_cannot_be_promoted_by_renaming_or_using_the_code_directly(self):
        path=self.root/"component.step"
        cq.Solid.makeBox(7,4,3).exportStep(str(path))
        record=assets.import_step(self.lib,path,**META)
        self.assertTrue(assets.reference_only(record))
        self.assertTrue(resources.standalone(self.store,"assets",{},0)["result"]["assets"][0]["reference_only"])
        self.assertTrue(assets.reference_only(dict(kind="step",source="another",
            evidence=json.dumps({"variant_confirmed":False}))))
        with self.assertRaisesRegex(ValueError,"同系列"):
            interfaces.from_asset(record)
        work={"revision":0}
        response=resources.invoke(self.store,work,"select",dict(id=record["id"],part="plate"))
        self.assertIn("同系列",response["error"])
        self.assertEqual(work["tool_history"][-1]["summary"]["label"],"仅可试排")
        self.assertNotIn("selected",work)
        new=interfaces.import_file(self.store,path,name="New name",source="local operator")["asset"]
        self.assertTrue(new["reference_only"])
        with self.assertRaisesRegex(ValueError,"同系列"):
            interfaces.bind(self.store,"plate",asset_id=new["id"],expected=0)
        folder=self.root/"stage"
        folder.mkdir()
        design=dict(parts=[dict(id="plate",code=new["code"])])
        with self.assertRaisesRegex(ValueError,"同系列"):
            interfaces.stage(self.store,work,{},design,folder,None)
        self.assertEqual(interfaces.pins(self.store),{})
        (self.lib/record["id"]/"model.step").write_bytes(path.read_bytes().replace(b"HEADER",b"HeADER"))
        with self.assertRaisesRegex(ValueError,"摘要"):
            assets._packet(self.lib,record["id"])

    def test_no_length_fields_means_geometry_is_assumed_even_with_real_electrical_field(self):
        url="https://www.adafruit.com/product/900031"
        page=(b'<h1>Test board</h1>Product ID: <span>900031</span>'
              b'<section id="technical-details"><p>Voltage: 5 V</p></section>')
        with patch.object(research.sources,"fetch",return_value=page):
            doc=research.read(self.lib,url)
        result=resources.standalone(self.store,"model_asset",{
            "code":"result=cq.Workplane().box(17,11,4)","document":doc["version"],
            "fields":[doc["fields"][0]["id"]],"name":"part","applicability":"full",
            "simplifications":"box"},0)
        self.assertTrue(result["result"]["geometry_assumed"])
        self.assertEqual(result["receipt"]["summary"]["label"],"设计假设")
        reread=resources.standalone(self.store,"asset",{"id":result["result"]["id"]},0)
        self.assertEqual(reread["receipt"]["summary"]["label"],"设计假设")
        item=interfaces.from_asset(result["result"])
        self.assertIn("设计假设",item["basis"])
        self.assertEqual(item["evidence"][0]["unit"],"V")

    def test_revision_and_draft_are_revalidated_after_trial(self):
        store=Mock()
        store.meta=self.root
        state=dict(revision=3,work={"revision":3})
        store.read.side_effect=[state,state,{**state,"revision":4},state,state]
        args=dict(a="p",candidate=HASH,draft=True)
        report=dict(measurements={},revision=4)
        with patch.object(m1,"checked_candidate") as read, \
             patch.object(assets,"_packet",return_value=({},{"model.step":b"step"})), \
             patch.object(fit,"compare",return_value={}),patch.object(resources,"asset_folder",return_value=self.root):
            read.side_effect=[(Path("one"),report)]*3+[(Path("two"),report)]
            with self.assertRaisesRegex(ValueError,"过期"):
                resources._geometry(store,"measure",args,2)
            with self.assertRaisesRegex(ValueError,"版本改变"):
                resources._geometry(store,"measure",args,3)
            with self.assertRaisesRegex(ValueError,"装配已变更"):
                resources._geometry(store,"measure",args,3)
