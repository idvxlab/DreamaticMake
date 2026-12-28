"""Local wall clearances are measured on fresh STEP assemblies, not global extents."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zhizao import m1_geometry, m1_rules, m2_mates


def mate(**changes):
    return {"kind":"side_gap","a":"core","b":"frame","axis":"z","value":.4,
            "diameter_a":0,"diameter_b":0,"count":4,**changes}


PARTS=[{"id":name,"code":"local"} for name in ("core","frame")]


class SideRules(unittest.TestCase):
    def test_each_side_is_not_whole_clearance(self):
        for request,expected in [
            ("每侧留 0.3 mm 间隙",(.3,"side_gap",2)),
            ("四周间隙 0.4 mm",(.4,"side_gap",4)),
            ("四侧各留0.25毫米间隙",(.25,"side_gap",4)),
            ("单边间隙至少 0.2 cm",(2,"side_min",2)),
            ("每侧留出至少0.2mm间隙",(.2,"side_min",2)),
            ("侧隙为0.15 mm",(.15,"side_gap",2)),
            ("单边配合间隙为0.16 mm",(.16,"side_gap",2)),
            ("左右各留0.4 mm 间隙",(.4,"side_gap",2)),
            ("clearance 0.45 mm per side",(.45,"side_gap",2)),
            ("per side clearance 0.25 mm",(.25,"side_gap",2))]:
            with self.subTest(request=request):
                self.assertEqual(m1_rules.side_requirements(request),[expected])
                self.assertEqual(m1_rules.gap_values(request),[])
                self.assertEqual(m1_rules.normalize_rules(PARTS,[],[],request,1),[])
        for text in ("实测每侧间隙为0.1mm","此前单侧间隙为2mm","侧壁为 2 mm","四面为20 mm"):
            self.assertEqual(m1_rules.side_requirements(text),[])

    def test_explicit_whole_minimum_survives(self):
        request="四周留 0.4 mm 间隙，整件最小净距 0.1 mm"
        rules=m1_rules.normalize_rules(PARTS,[],[],request,1)
        self.assertEqual([(r["metric"],r["value"]) for r in rules],[("clearance",.1)])
        self.assertEqual(m1_rules.normalize_rules(PARTS,rules,[],"把每侧间隙改为0.3mm",2),rules)
        self.assertEqual(m1_rules.normalize_rules(PARTS,rules,[],"实测每侧间隙为0.05mm",2),rules)
        changed=m1_rules.normalize_rules(PARTS,rules,[],"整件最小净距改为0.2mm",2)
        self.assertEqual(changed[0]["previous"]["value"],.1)
        self.assertEqual(changed[0]["previous"]["revision"],1)

    def test_no_global_relabel_or_unsupported_relaxation(self):
        request="每侧留 0.4 mm 间隙"
        wrong={"metric":"clearance","a":"core","b":"frame","value":.4,"op":"min","source":"0.4 mm"}
        with self.assertRaisesRegex(ValueError,"单侧"):
            m1_rules.normalize_rules(PARTS,[],[wrong],request,1)
        with self.assertRaisesRegex(ValueError,"side_gap"):
            m2_mates.inherit(PARTS,{},{},[mate(kind="gap",value=0,count=0)],request)
        with self.assertRaisesRegex(ValueError,"至少 4"):
            m2_mates.inherit(PARTS,{},{},[mate(count=2)],"四周间隙 0.4mm")
        with self.assertRaisesRegex(ValueError,"side_min"):
            m2_mates.inherit(PARTS,{},{},[mate()],"每侧至少留 0.4 mm 间隙")

    def test_keep_original_pair_and_axis_until_user_edit(self):
        other=mate(kind="gap",value=0,count=0)
        old={"parts":PARTS,"mates":[mate(),other]}
        for message in ("更换颜色","更换轴孔","实测每侧间隙为0.1mm"):
            result=m2_mates.inherit(PARTS,old,old,[mate(value=.1)],message,message)
            self.assertIn(mate(),result)
        change="把每侧间隙改为0.2mm"
        missing=m2_mates.inherit(PARTS,old,old,[mate(value=.2,count=2)],change,change)
        self.assertIn(mate(),missing)
        authorized=m2_mates.inherit(PARTS,old,old,[mate(value=.2)],change,change)
        self.assertEqual(authorized,[mate(value=.2),other])

    def test_request_before_clarification_is_still_required(self):
        request="四周各留0.4mm间隙\n材料改用另一种颜色"
        with self.assertRaisesRegex(ValueError,"side_gap"):
            m2_mates.inherit(PARTS,{},{},[],request)
        self.assertEqual(m2_mates.inherit(PARTS,{},{},[mate()],request),[mate()])
        change="每侧间隙改为0.22mm"
        old={"parts":PARTS,"mates":[mate()]}
        self.assertIn(mate(),m2_mates.inherit(PARTS,old,old,[mate(value=.22)],change+"\n继续",change))
        self.assertEqual(m2_mates.inherit(PARTS,old,old,[mate(value=.22)],request+"\n"+change,change),
                         [mate(value=.22)])

    def test_host_proposal_keeps_side_requirement_across_clarification(self):
        from zhizao.m1 import proposal
        work={"revision":0,"requests":["每侧留0.4mm间隙，肩面贴合","使用我补充的颜色"]}
        decision={"title":"测试件","parts":[dict(p,name=p["id"],offset=[0,0,0],color="#008899")
                                            for p in PARTS],"mates":[mate(kind="gap",value=0,count=0)]}
        with self.assertRaisesRegex(ValueError,"side_gap"):
            proposal(work,{},decision,False)
        decision["mates"].append(mate())
        design=proposal(work,{},decision,False)
        self.assertEqual(design["rules"],[])
        self.assertEqual(design["mates"],decision["mates"])


class SideFit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import cadquery as cq
        cls.cq=cq
        box=lambda *size:cq.Workplane("XY").box(*size)
        cls.frame=box(24,16,4).cut(box(12,8,6))
        cls.core=box(11.2,7.2,4).union(box(16,12,2).translate((0,0,3)))
        cls.data=cls.inspect(cls.frame,cls.core)

    @classmethod
    def inspect(cls,frame,core,position=(0,0,0),rotation=(0,0,0)):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"assembly.step"
            assembly=cls.cq.Assembly(name="local_fit")
            assembly.add(frame,name="frame",loc=cls.cq.Location(0,0,0,*rotation))
            assembly.add(core,name="core",loc=cls.cq.Location(*position,*rotation))
            assembly.export(str(path))
            return m1_geometry.inspect_step(path)

    def check(self,data,**changes):
        return m2_mates.verify({"parts":PARTS,"mates":[mate(**changes)]},data)[0]

    def test_touching_stop_and_four_clearances(self):
        self.assertEqual(self.data["pairs"][0]["clearance"],0)
        row=self.check(self.data)
        self.assertEqual(row["status"],"pass",row)
        self.assertEqual([s["side"] for s in row["sides"]],["-X","+X","-Y","+Y"])
        self.assertEqual([s["min_mm"] for s in row["sides"]],[.4]*4)
        request="每侧留0.4mm间隙，整件最小净距0.1mm"
        design={"parts":PARTS,"mates":[mate()],"rules":m1_rules.normalize_rules(PARTS,[],[],request,1)}
        rows=m1_rules.evaluate(design,self.data)
        self.assertEqual(next(c for c in rows if c["id"].startswith("clearance|"))["status"],"fail")
        self.assertEqual(next(c for c in rows if c["id"].startswith("mate/"))["status"],"pass")

    def test_both_sides_not_just_average(self):
        data=self.inspect(self.frame,self.core,(.16,0,0))
        row=self.check(data)
        self.assertEqual(row["status"],"fail")
        self.assertEqual([s["min_mm"] for s in row["sides"]],[.56,.24,.4,.4])
        self.assertEqual(self.check(data,kind="side_min",value=.24)["status"],"pass")
        self.assertEqual(self.check(data,kind="side_min",value=.3)["status"],"fail")

    def test_wrong_axis_or_swapped_parts_not_accepted(self):
        for axis in ("x","y"):
            self.assertEqual(self.check(self.data,axis=axis,count=2)["status"],"fail")
        self.assertEqual(self.check(self.data,a="frame",b="core")["status"],"fail")
        rotated=self.inspect(self.frame,self.core,rotation=(0,90,0))
        self.assertEqual(self.check(rotated,axis="x")["status"],"pass")
        self.assertEqual(self.check(rotated,axis="z",count=2)["status"],"fail")

    def test_missing_windows_or_axial_engagement_is_failure(self):
        data=deepcopy(self.data)
        data["parts"]["frame"].pop("side_profile_version")
        self.assertEqual(self.check(data)["status"],"fail")
        data=self.inspect(self.frame,self.core,(0,0,4))
        self.assertEqual(self.check(data,count=2)["status"],"fail")
        data=deepcopy(self.data)
        for face in data["parts"]["frame"]["planes"]:
            if face["axis"]=="x" and face["normal"][0]>0:
                face.pop("windows",None)
        self.assertEqual(self.check(data)["status"],"fail")

    def test_open_guide_only_covers_two_sides(self):
        box=lambda *size:self.cq.Workplane("XY").box(*size)
        open_guide=box(24,16,5).translate((0,0,-.5)).cut(box(12,24,6).translate((0,0,1)))
        data=self.inspect(open_guide,self.core)
        self.assertEqual(self.check(data,count=2)["status"],"pass")
        self.assertEqual(self.check(data,count=4)["status"],"fail")

    def test_disjoint_windows_and_open_holes_cannot_be_paired(self):
        # The left wall ends where the right wall starts. Their face extents
        # alone do not provide a common opposing wall section.
        box=lambda *size:self.cq.Workplane("XY").box(*size)
        frame=(box(24,16,1).translate((0,0,-2.5))
               .union(box(6,8,4).translate((-9,-4,0)))
               .union(box(6,8,4).translate((9,4,0))))
        data=self.inspect(frame,self.core)
        self.assertEqual(self.check(data,count=2)["status"],"fail")
