"""Head selection geometry, without access to any user design or purchase record."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_m6_fasteners import fixture
from zhizao import m6_fasteners
from zhizao.m6_head_limits import bill_limits, contains, group_limits


def group(pid="lug",bore=2.9,edge=2.,diameter=4.4,rod=2.6,number=1,count=1):
    def hole(x):
        outside=diameter/2>edge
        return dict(center=[x,0.,0.],profiles={pid:[dict(diameter_mm=bore,length_mm=2.5)],
                    "block":[dict(diameter_mm=1.7,length_mm=6)]},
                    directions={pid:"+Z","block":"−Z"},recess_mm=0,
                    mouth_probes={pid:dict(method="box_clear",limit_mm=12)},
                    head_seat=dict(method="step_plane_ring",status="pending" if outside else "pass",
                                   reason="overhang" if outside else None,center_mm=[x,0.,2.5],
                                   bore_diameter_mm=bore,head_diameter_mm=diameter,
                                   edge_distance_mm=edge,edge_margin_mm=edge-diameter/2))
    return dict(head=pid,other="block",line=3,axis="z",mate=number,kind="self_tap",
                count=count,diameter_mm=rod,head_diameter_mm=diameter,
                holes=[hole(i*20.) for i in range(count)])


class HeadLimits(unittest.TestCase):
    def test_shared_stock_uses_all_holes_and_preserves_ties(self):
        rows=[group(count=2),group("cover",3.1,9,number=5,count=4)]
        original=deepcopy(rows)
        result=bill_limits(rows,3)
        json.dumps(result,allow_nan=False)
        self.assertEqual(rows,original)
        self.assertEqual((result["holes"],result["measured"],result["groups"]),(6,6,2))
        n,s=result["nominal"],result["offset_screen"]
        self.assertEqual((n["min_mm"],n["max_mm"]),(3.1,4))
        self.assertEqual((s["min_mm"],s["max_mm"]),(3.6,3.7))
        self.assertEqual([x["head"] for x in n["lower_by"]],["cover"]*4)
        self.assertEqual([x["hole"] for x in n["upper_by"]],[1,2])
        self.assertEqual(s["upper_by"][0]["offset_mm"],.15)
        self.assertEqual(s["lower_by"][0]["offset_mm"],.25)
        self.assertIn("仅供复核",result["summary"])

    def test_float_edges_are_open_below_and_closed_above(self):
        s=group_limits(group())["offset_screen"]
        self.assertFalse(s["min_inclusive"])
        self.assertTrue(s["max_inclusive"])
        self.assertFalse(contains(s,3.2))
        self.assertTrue(contains(s,math.nextafter(3.2,math.inf)))
        self.assertTrue(contains(s,3.7))
        self.assertFalse(contains(s,math.nextafter(3.7,math.inf)))
        for value in (True,"3.5",math.inf,math.nan,None):
            self.assertIsNone(contains(s,value))
        self.assertIsNone(contains(None,3.5))

    def test_nearest_opening_uses_signed_gap_not_nominal_head_size(self):
        g=group(edge=6)
        g["holes"][0]["head_seat"].update(neighbor_margin_mm=-.15,reason="neighbor",status="pending")
        n=group_limits(g)["nominal"]
        self.assertEqual((n["max_mm"],n["upper_by"][0]["feature"]),(4.1,"neighbor"))
        g["holes"][0]["head_seat"].pop("neighbor_margin_mm")
        self.assertEqual(group_limits(g)["status"],"unknown")

    def test_two_coplanar_heads_can_be_tighter_than_either_opening(self):
        g=group(edge=9,count=2)
        h=g["holes"][1]
        h["center"][0]=h["head_seat"]["center_mm"][0]=5
        for item in g["holes"]:
            item["head_seat"]["neighbor_margin_mm"]=1.35
        result=group_limits(g)
        self.assertEqual(result["nominal"]["max_mm"],5)
        self.assertEqual(result["offset_screen"]["max_mm"],4.7)
        self.assertEqual(result["nominal"]["upper_by"][0]["feature"],"peer_head")
        h["directions"]["lug"]="−Z"
        self.assertEqual(group_limits(g)["nominal"]["max_mm"],7.1)
        h["directions"]["lug"]="+Z"
        h["center"][0]=h["head_seat"]["center_mm"][0]=0
        self.assertEqual(group_limits(g)["status"],"unknown")

    def test_missing_agreement_does_not_make_a_partial_bill_limit(self):
        for mode in ("partial","legacy","washer","nonfinite","duplicate","stale"):
            with self.subTest(mode=mode):
                bad=group("top")
                seat=bad["holes"][0]["head_seat"]
                if mode=="partial":
                    bad["count"]=2
                elif mode=="legacy":
                    bad["holes"][0].pop("head_seat")
                elif mode=="washer":
                    seat.update(method="unverified",reason="washer")
                elif mode=="nonfinite":
                    seat["edge_distance_mm"]=math.nan
                elif mode=="duplicate":
                    bad["holes"].append(deepcopy(bad["holes"][0]))
                else:
                    bad["head_diameter_mm"]=3.6
                result=bill_limits([group(),bad],3)
                self.assertEqual(result["status"],"unknown")
                self.assertIsNone(result["nominal"])
                self.assertIsNone(result["offset_screen"])
                self.assertTrue(result["unknown"])
        for line in (None,0,False,4):
            self.assertEqual(bill_limits([group()],line)["status"],"unknown")

    def test_offset_is_not_inferred_from_a_pilot_or_unverified_shank(self):
        for mode in ("missing","no_span","blocked","large_rod","no_rod"):
            with self.subTest(mode=mode):
                g=group()
                h=g["holes"][0]
                if mode=="missing":
                    del h["profiles"]["lug"]
                elif mode=="no_span":
                    h["center"][2]=.5
                elif mode=="blocked":
                    h["mouth_probes"]["lug"].update(method="box_possible",part="lug")
                elif mode=="large_rod":
                    g["diameter_mm"]=3.1
                else:
                    del g["diameter_mm"]
                result=group_limits(g)
                self.assertEqual(result["status"],"known")
                self.assertIsNone(result["offset_screen"])
                self.assertTrue(result["offset_unknown"])
        g=group()
        g["holes"][0]["mouth_probes"]["lug"].update(method="step_axis",part="lug",distance_mm=0)
        self.assertEqual(group_limits(g)["status"],"unknown")

    def test_same_line_has_no_common_diameter_even_at_coinciding_endpoints(self):
        n=bill_limits([group(),group("cover",4.,5.)],3)["nominal"]
        self.assertEqual(n["status"],"empty")
        self.assertFalse(contains(n,4.))
        result=group_limits(group(edge=1.6))
        self.assertEqual((result["status"],result["offset_screen"]["status"]),("known","empty"))

    def test_rod_conflict_blocks_only_the_offset_screen(self):
        other=group("top",rod=2.3)
        result=bill_limits([group(),other],3)
        self.assertEqual(result["status"],"known")
        self.assertIsNone(result["offset_screen"])
        other["bom"]=dict(nominals=[dict(field="diameter_mm",mm=2.5)])
        self.assertIsNone(group_limits(other)["offset_screen"])

    def test_finished_stock_is_not_a_raw_stock_requirement(self):
        finished=group(diameter=3.6)
        finished["head_processing"]=dict(min_mm=3.5,max_mm=3.6,status="pass")
        result=group_limits(finished)
        self.assertEqual(result["scope"],"finished")
        self.assertEqual((result["nominal"]["min_mm"],result["nominal"]["max_mm"]),(2.9,4.))
        self.assertIn("不可作为毛坯",result["summary"])
        result=bill_limits([finished,group("cover")],3)
        self.assertEqual((result["status"],result["scope"]),("unknown","mixed"))
        self.assertIsNone(result["nominal"])

    def test_counterbore_and_blind_receiver_read_from_actual_step(self):
        with TemporaryDirectory() as stage:
            report=fixture(Path(stage),tapped=True,blind=True)
            result=m6_fasteners.evaluate(Path(stage),report,{"source_items":[dict(name="连接件",quantity="1套")]},[])
            g=result["groups"][0]
            limits=group_limits(g)
            n,s=limits["nominal"],limits["offset_screen"]
            self.assertEqual((n["min_mm"],n["max_mm"]),(3,6))
            self.assertEqual((s["min_mm"],s["max_mm"]),(3.4,5.6))
            self.assertEqual(s["lower_by"][0]["offset_mm"],.2)
            self.assertEqual({row["feature"] for row in n["upper_by"]},{"entry","edge"})


if __name__=="__main__":
    unittest.main()
