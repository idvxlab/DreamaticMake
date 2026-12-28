from copy import deepcopy
from unittest import TestCase

from zhizao import m1_integration, m6_make_buy


def fixture():
    layout=dict(strategy="parallel",reason="复用承托",adjustable="保留原轴线",slots=[
        dict(part="axle",role="other",size=[4,20,4],mount="stand",access="侧面穿入"),
        dict(part="board",role="controller",size=[20,40,7],mount="stand",access="上面装入")])
    raw=deepcopy(layout)
    raw["slots"].pop(0)
    work=dict(revision=2,requests=["将 axle 从外购改成 PETG 打印件"],checked_shapes={"axle":"hash"},
              source_items=[dict(part="axle",name="销轴")],layout=layout)
    return work,raw


class MakeBuyTests(TestCase):
    def test_directed_conversion_keeps_identifier_and_requires_verified_slice(self):
        work,raw=fixture()
        snapshot=m1_integration.snapshot(work)
        m1_integration.update(work,raw)
        self.assertIn("axle",work["make_instead"])
        self.assertNotEqual(m1_integration.snapshot(work),snapshot)
        active=dict(revision=2,design={"mates":[dict(a="axle",b="stand",kind="shaft_fit",axis="y",count=2)]})
        report=dict(design=deepcopy(active["design"]),measurements=dict(parts=dict(axle={},stand={})))
        def blocked():
            gaps=[]
            m6_make_buy.review_conversion(work,active,report,gaps,[])
            return gaps
        self.assertTrue(blocked())
        report["systems"]={"prints":{"axle":{"slice_status":"pass"}}}
        self.assertTrue(blocked())  # Still in the purchasing list.
        work["source_items"]=[]
        self.assertFalse(blocked())
        report["design"]["mates"]=[]
        self.assertTrue(blocked())
        report["design"]=active["design"]
        active["facts"]=[dict(parts=["axle"])]
        self.assertTrue(blocked())

    def test_no_implicit_or_undirected_conversion(self):
        for message in ("改成打印件","将轴改为打印","将 axle2 改为打印件","不要将 axle 改为打印件",
                        "可以将 axle 改为打印件吗","继续外购 axle，支架改为打印件","例如将 axle 改为打印件"):
            work,raw=fixture()
            work["requests"]=[message]
            with self.subTest(message=message),self.assertRaisesRegex(ValueError,"保留器件 ID"):
                m1_integration.update(work,raw)
            self.assertNotIn("make_instead",work)

    def test_cannot_clear_measurement_drawing_kit_or_electrical_channel(self):
        for change in ("controller","drawing","measurement","kit","feature","reserve"):
            work,raw=fixture()
            slot=work["layout"]["slots"][0]
            if change=="controller":
                slot["role"]="controller"
            elif change=="drawing":
                work["decision_pins"]={"axle":{"kind":"drawing"}}
            elif change=="measurement":
                work["protected_interfaces"]=["axle"]
            elif change=="kit":
                slot["included_with"]="box"
            elif change=="feature":
                slot["feature_links"]=[{}]
            else:
                slot["require_box"]=True
            with self.subTest(case=change),self.assertRaisesRegex(ValueError,"保留器件 ID"):
                m1_integration.update(work,raw)
