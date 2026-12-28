"""An identical coaxial cap must not erase, or manufacture, a real shaft fit."""
import unittest
from copy import deepcopy

from zhizao import m1_mounting as mounting, m2_mates as mates


def cylinder(d,start,end,inside=False):
    return dict(diameter=d,axis="z",direction=[0,0,-1],center=[2,5,(start+end)/2],
                length=end-start,internal=inside)


def joint():
    data=dict(parts=dict(pin=dict(cylinders=[cylinder(10,20,21)],cylindrical_bands=[cylinder(10,0,15)]),
                         ring=dict(cylinders=[cylinder(10.3,8,11,True)]),
                         plate=dict(cylinders=[cylinder(10.6,11,15,True)])))
    design=dict(parts=[dict(id=k,code="fixture") for k in data["parts"]],
                mates=[dict(kind="shaft_fit",a="pin",b=k,axis="z",diameter_a=10,diameter_b=d,
                            count=1,value=0) for k,d in (("ring",10.3),("plate",10.6))])
    return dict(design=design,measurements=data)


def verify(r):
    r["checks"]=mates.verify(r["design"],r["measurements"])
    return r["checks"]


class SharedSections(unittest.TestCase):
    def test_two_distinct_peers_locate_one_continuous_segment(self):
        r=joint()
        before=deepcopy(r)
        rows=verify(r)
        self.assertTrue(all(c["status"]=="pass" for c in rows))
        proof=rows[0]["shared_section"]
        self.assertEqual(proof,rows[1]["shared_section"])
        self.assertEqual(proof["axial_range"],[0,15])
        self.assertEqual(proof["surface"],1)
        self.assertEqual(proof["bore_ranges"],[[8,11],[11,15]])
        self.assertEqual(proof["other_ranges"],[dict(surface=0,axial_range=[20,21])])
        self.assertEqual(mounting.targets(dict(part="pin"),r)[0]["peers"],["ring","plate"])
        self.assertEqual(mounting.targets(dict(part="plate"),r)[0]["mm"],10.6)
        self.assertEqual(before["measurements"],r["measurements"])
        self.assertEqual(before["design"],r["design"])

    def test_unresolved_or_ambiguous_repeated_diameters_still_fail(self):
        for defect in ("single","duplicate","multi","duplicate_bore","short","split","touch","overlap",
                       "off_axis","other_axis_line","wrong_direction","tight","two_spans"):
            with self.subTest(defect=defect):
                r=joint()
                pairs=r["design"]["mates"]
                parts=r["measurements"]["parts"]
                cap=parts["pin"]["cylinders"][0]
                bore=parts["plate"]["cylinders"][0]
                if defect=="single": pairs.pop()
                if defect=="duplicate": pairs[1]=dict(pairs[0])
                if defect=="multi": pairs[1]["count"]=2
                if defect=="duplicate_bore": parts["plate"]["cylinders"].append(dict(bore))
                if defect=="short": bore["center"][2]+=.1
                if defect=="split": bore.update(cylinder(10.6,20,21,True))
                if defect=="touch": cap.update(cylinder(10,15,17))
                if defect=="overlap": cap.update(cylinder(10,14,16))
                if defect=="off_axis": bore["center"][0]+=.1
                if defect=="other_axis_line": cap["center"][0]+=.1
                if defect=="wrong_direction": cap["direction"]=[0,1,0]
                if defect=="tight": bore["diameter"]=pairs[1]["diameter_b"]=9.9
                if defect=="two_spans": cap.update(cylinder(10,5,20))
                rows=verify(r)
                self.assertTrue(all(c["status"]=="fail" and "shared_section" not in c for c in rows))
                self.assertEqual(mounting.targets(dict(part="pin"),r),[])

    def test_one_stale_proof_blocks_projection_for_each_peer(self):
        for defect in ("change","missing","status","tamper","duplicate","removed_cap"):
            with self.subTest(defect=defect):
                r=joint()
                rows=verify(r)
                if defect=="change": r["measurements"]["parts"]["pin"]["cylinders"][0]["center"][2]+=2
                if defect=="missing": rows.pop()
                if defect=="status": rows[-1]["status"]="fail"
                if defect=="tamper": rows[-1].pop("shared_section")
                if defect=="duplicate": rows.append(deepcopy(rows[-1]))
                if defect=="removed_cap": r["measurements"]["parts"]["pin"]["cylinders"].clear()
                for pid in ("pin","ring","plate"):
                    self.assertEqual(mounting.targets(dict(part=pid),r),[])
