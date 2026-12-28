from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from zhizao import m1_integration, m2_drawing as drawings, m2_fit, m2_interfaces as api
from zhizao.m1_store import Store
from zhizao.m1_rules import digest


def assembly(link):
    def wall(d, inside):
        return dict(center=[0,0,0], axis="z", diameter=d, length=4, internal=inside)
    return dict(interfaces={"plug":link}, design={"parts":[{"id":"plug"},{"id":"cover"}],
        "mates":[dict(kind="shaft_fit",a="plug",b="cover",count=1,axis="z",diameter_a=7,diameter_b=7.2)]},
        checks=[dict(id="mate/0/shaft_fit/plug/cover",status="pass",parts=["plug","cover"])],
        measurements={"parts":{"plug":dict(local_size=[12,10,14],size=[10,12,14],cylinders=[wall(7,False)]),
                               "cover":dict(cylinders=[wall(7.2,True)])}})


class DrawingTest(TestCase):
    def setUp(self):
        td=TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root=Path(td.name)
        self.store=Store(root/"project")
        source=root/"spec.pdf"
        source.write_bytes(b"%PDF-1.4\n"+b"X"*80)
        self.spec=dict(path=str(source),url="https://example.org/data/drawing.pdf",name="Plug B",
            locator="B 版图 2",scope="本体，端面朝上",local_mm=[12,10,14],notes="不含线束",
            fits=[dict(peer="cover",axis="z",shaft_mm=7,hole_mm=7.2)])
        self.link=drawings.prepare(self.store,self.spec)
        self.link["binding"]="example"

    def test_origin_is_not_a_purchase_or_a_measurement(self):
        work=dict(decision_pins={"plug":self.link})
        data=m1_integration.sizing(work)["plug"]
        self.assertEqual(data["status"],"drawing")
        self.assertEqual(data["dimensions"]["length"]["mm"],12)
        self.assertFalse(m2_fit.measured_interface(self.link))
        self.assertNotEqual(m1_integration.snapshot(work),m1_integration.snapshot({}))
        self.assertNotIn(self.spec["path"],str(self.link))
        self.assertEqual(drawings.sizing(dict(decision_pins={"deprecated":True})),{})

    def test_review_uses_local_axes_and_matching_round_surfaces(self):
        report=assembly(self.link)
        row=drawings.review(report)["plug"]
        self.assertEqual(row["physical"],"pending")
        self.assertEqual(row["status"],"pass")
        self.assertEqual(row["fits"][0]["status"],"pass")
        self.assertEqual(report["checks"][-1]["parts"],["plug","cover"])
        drawings.validate_report(report)
        for change in ("renamed","deleted","edited","shifted"):
            r=deepcopy(report)
            if change=="renamed": r["drawing_checks"]["plug"]["name"]="different"
            if change=="deleted": r["checks"].pop()
            if change=="edited": r["interfaces"]["plug"]["fits"][0]["shaft_mm"]=8
            if change=="shifted": r["measurements"]["parts"]["cover"]["cylinders"][0]["center"][0]=2
            with self.assertRaisesRegex(ValueError,"零件"):
                drawings.validate_report(r)

    def test_vendor_step_measured_and_axis_order_explicit(self):
        f=Path(self.spec["path"])
        f.write_bytes(b"ISO-10303-21;\n"+b" "*80+b"END-ISO-10303-21;")
        data={**self.spec,"local_mm":None}
        with self.assertRaisesRegex(ValueError,"轴向"):
            drawings.prepare(self.store,data)
        with patch("zhizao.m1_geometry._run_worker",return_value={"size":[12,14,10]}):
            link=drawings.prepare(self.store,{**data,"step_axes":"xzy"})
            self.assertEqual(link["local_mm"],[12,10,14])
            with self.assertRaisesRegex(ValueError,"厂家 STEP 读回"):
                drawings.prepare(self.store,{**self.spec,"step_axes":"xyz"})
        f.write_bytes(b"ISO-10303-21;\nREFERENCE;"+b" "*80+b"END-ISO-10303-21;")
        with self.assertRaisesRegex(ValueError,"外部引用"):
            drawings.prepare(self.store,{**data,"step_axes":"xyz"})

    def test_stale_pass_wrong_peer_wrong_size_or_no_overlap_are_rejected(self):
        for reason in ("position","diameter","missing","duplicate","axis","mate","depth","body","invalid","wrong_peer"):
            with self.subTest(reason=reason):
                r=assembly(self.link)
                hole=r["measurements"]["parts"]["cover"]["cylinders"][0]
                if reason=="position": hole["center"][0]=.25
                if reason=="diameter": hole["diameter"]=7.5
                if reason=="missing": r["checks"]=[]
                if reason=="duplicate": r["design"]["mates"]*=2
                if reason=="axis": hole["axis"]="x"
                if reason=="mate": r["checks"][0]["status"]="pending"
                if reason=="depth": hole["center"][2]=50
                if reason=="body": r["measurements"]["parts"]["plug"]["local_size"]=[10,12,14]
                if reason=="invalid": r["measurements"]["parts"]["plug"]["local_size"]=[12,10,float("nan")]
                if reason=="wrong_peer": r["design"]["mates"][0]["b"]="other"
                self.assertEqual(drawings.review(r)["plug"]["status"],"fail")

    def test_requires_clear_origin_and_unambiguous_dimensions(self):
        for delta in ({"url":"https://example.com/p?user=1"},{"url":"https://alice@example.org/spec"},
                      {"url":"file://bad"},{"local_mm":[False,1,2]},{"local_mm":[1,2]},
                      {"fits":self.spec["fits"]*2},{"fits":[dict(self.spec["fits"][0],hole_mm=6)]},
                      {"locator":""},{"private":"extra"}):
            with self.subTest(delta=delta),self.assertRaises(ValueError):
                drawings.prepare(self.store,{**self.spec,**delta})

    def test_only_matching_authorized_fit_can_replace_old_assertion(self):
        latest=assembly(self.link)["design"]["mates"][0]
        former=dict(latest,diameter_a=6,diameter_b=6.4)
        fixed=dict(kind="gap",a="plug",b="cover",value=0,axis="z",count=0)
        work={"decision_pins":{"plug":self.link}}
        baseline={"mates":[former,fixed]}
        new=drawings.revised_baseline(baseline,[latest],work)
        self.assertEqual(new["mates"],[latest,fixed])
        for other in (dict(latest,axis="y"),dict(latest,diameter_b=7.4),dict(latest,count=2),
                      dict(latest,b="unrelated"),dict(latest,diameter_a=6.8)):
            self.assertEqual(drawings.revised_baseline(baseline,[other],work),baseline)
        self.assertEqual(drawings.revised_baseline(baseline,[latest,latest],work),baseline)
        self.assertEqual(drawings.revised_baseline(baseline,[latest],{}),baseline)

    def test_repair_retains_each_real_obligation_and_only_drops_stale_failed_duplicate(self):
        current=assembly(self.link)["design"]["mates"][0]
        old=dict(current,diameter_a=6,diameter_b=6.4)
        before={"mates":[current,old]}
        after={"mates":[current]}
        active={"design":{"mates":[old]}}
        pins={"plug":self.link}
        checks=[dict(id="mate/0/shaft_fit/plug/cover",status="pass"),
                dict(id="mate/1/shaft_fit/plug/cover",status="fail"),
                dict(id="drawing/plug",status="pass")]
        w=dict(decision_pins=pins,built_pins=pins,repair_scope=before,
               cad_feedback={"design":digest(before)},observations=[{"checks":checks},{"error":"retry"}])
        self.assertEqual(drawings.repair_baseline(w,active,after),after)
        self.assertEqual(drawings.repair_baseline(w,active,{"mates":[]}),before)
        for override in (dict(built_pins={}),dict(cad_feedback={}),dict(observations=[])):
            self.assertEqual(drawings.repair_baseline({**w,**override},active,after),before)
        for i in range(3):
            changed=deepcopy(w)
            changed["observations"][0]["checks"][i]["status"]="pending"
            self.assertEqual(drawings.repair_baseline(changed,active,after),before)
        for project in (dict(active,interfaces=pins),{"design":{"mates":[old,current]}}):
            self.assertEqual(drawings.repair_baseline(w,project,after),before)

    def test_identical_repetition_is_not_a_second_section(self):
        a=assembly(self.link)["design"]["mates"][0]
        b=dict(a,diameter_a=4,diameter_b=4.2)
        c=dict(a,b="bracket")
        design={"mates":[a,b,deepcopy(a),c]}
        work={"decision_pins":{"plug":self.link},"repair_scope":design}
        self.assertEqual(drawings.canonical(design,work)["mates"],[a,b,c])
        self.assertEqual(drawings.repair_baseline(work,{},design)["mates"],[a,b,c])
        self.assertEqual(drawings.canonical(design,{}),design)
        self.assertEqual(len(design["mates"]),4)

    def test_hash_and_current_release_scope_are_required(self):
        drawings.verify(self.store,self.link)
        with self.assertRaises(ValueError):
            drawings.verify(self.store,dict(self.link,local_mm=[2,2,2]))
        with patch("zhizao.m1.current",return_value=assembly(self.link)):
            for part,rev,prev in (("other",0,""),("plug",1,""),("plug",0,"stale"),("plug",0,None)):
                with self.assertRaises(ValueError):
                    api.bind(self.store,part,drawing=self.spec,expected=rev,previous=prev)
            data=api.bind(self.store,"plug",drawing=self.spec,expected=0,previous="")
            work={"built_pins":deepcopy(data["pins"])}
            api.ensure_current(self.store,work,data["pins"])
            (self.store.meta/"drawings"/self.link["source_sha256"]).write_bytes(b"Y"*100)
            with self.assertRaisesRegex(ValueError,"图纸内容"):
                api.ensure_current(self.store,work,data["pins"])

    def test_additional_catalog_is_frozen_but_not_handled_as_code(self):
        src=self.store.base/"page.html"
        src.write_text("<html>"+("a"*80)+"</html>",encoding="utf8")
        link=drawings.prepare(self.store,{**self.spec,"catalog":dict(path=str(src),url="https://example.org/p")})
        drawings.verify(self.store,link)
        self.assertNotEqual(self.link["version"],link["version"])
        (self.store.meta/"drawings"/link["catalog_sha256"]).write_bytes(b"Y"*100)
        with self.assertRaisesRegex(ValueError,"规格页"):
            drawings.verify(self.store,link)
