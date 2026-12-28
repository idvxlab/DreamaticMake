"""STEP references guide a click. Only variant-bound facts may trigger redesign."""
from copy import deepcopy
from json import dumps
from unittest import TestCase
from unittest.mock import patch

from test_m1_mounting_targets import drive, panel
from zhizao import m2_fit, m2_sourcing, m2_study, m2_study_vision, m6_workshop


def case(switch=False, hard=None):
    report=panel() if switch else drive()
    pid="switch" if switch else "motor"
    slot=dict(part=pid,size=[42,25,16],mount="cover" if switch else "base")
    layout=report["design"]["layout"]=dict(slots=[slot])
    report["integration"]=dict(layout=layout)
    item=dict(name="按钮" if switch else "位置舵机",part=pid,detail="查安装尺寸",quantity="1个",
              query="按钮" if switch else "位置舵机",specified="",
              specs=[dict(basis="user",value=hard)] if hard else [])
    values=dict(items=[item],design=report["design"],checks=report["checks"],requests=["查配套件"],
                interfaces={},readback=report["measurements"])
    return report,item,values


def plan(item,values):
    return m2_sourcing.search_plan(item,values,dict(requests=values["requests"]))


class Selection(TestCase):
    def test_consistent_public_hints_without_a_project_or_a_query_lock(self):
        report,item,values=case()
        old=deepcopy(report)
        query,ctx=plan(item,values)
        self.assertNotRegex(query,r"5|2\.9|4\.8|11\.8")
        self.assertFalse(any(r["key"]=="pitch" for r in ctx["requirements"]))
        self.assertEqual(ctx["mounting"][:2],["双孔中心距 5 mm","安装孔径 2.9 mm"])
        self.assertIn("多处配合外圆直径 11.8、4.8 mm",ctx["mounting"][-1])
        need=m2_study.Capture(dict(revision=4),item,context=ctx,search_query=query).need
        for stage in ("screen","variant","detail"):
            event=dict(stage=stage,platform="Taobao",title="位置舵机",cards=[dict(title="微型舵机")],
                       options=["A款","B款"],selected="A款")
            request,_=m2_study_vision._request(need,event)
            self.assertEqual(request["need"]["mounting"],ctx["mounting"])
            self.assertNotRegex(dumps(request),r"motor|fixture|hub|base|cylinders|slot|measurements")
        row,=m6_workshop._buy(dict(source_items=[item]),4,report)
        self.assertEqual(m2_fit.mounting_note(ctx),row["mounting_note"])
        self.assertIn("双孔中心距 5 mm",m6_workshop.buy_criteria(row))
        self.assertEqual(row["status"],"pending")
        self.assertEqual(old,report)

    def test_hard_pitch_overrides_previous_spacing_but_not_header_pitch(self):
        for rule,conflict in [("安装孔距6mm",True),("针距2.54mm",False),("安装孔距不超过6mm",False)]:
            _,item,values=case(hard=rule)
            query,ctx=plan(item,values)
            note=m2_fit.mounting_note(ctx)
            self.assertEqual("与硬性要求冲突" in note,conflict)
            self.assertEqual("双孔中心距 5 mm" in note,not conflict)
            if conflict:
                self.assertIn("6mm",query)
                self.assertNotIn("5mm",query)

    def test_partial_draft_does_not_mix_new_checks_with_old_readback(self):
        report,item,values=case(True)
        self.assertEqual(plan(item,values)[1]["mounting"],["配合外圆直径 12 mm"])
        work=dict(draft=report["design"],ready=True,observations=[report])
        with patch("zhizao.m2_interfaces.resolve",return_value={}):
            for row in ({"error":"failed"},{"checks":report["checks"]},{"measurements":report["measurements"]}):
                work["observations"]=[report,row]
                v=m2_fit.inputs(None,report,work,[item])
                self.assertNotIn("mounting",plan(item,v)[1])
            work["observations"]=[report,{"notice":"计划下一步"}]
            v=m2_fit.inputs(None,report,work,[item])
            self.assertEqual(plan(item,v)[1]["mounting"],["配合外圆直径 12 mm"])
            work.pop("ready")
            self.assertNotIn("mounting",plan(item,m2_fit.inputs(None,report,work,[item]))[1])

    def test_no_selected_product_proof_from_a_matching_label_or_model(self):
        _,item,values=case(True)
        ctx=plan(item,values)[1]
        detail=dict(selected="12mm款",options=["12mm款"],version="a"*64,verdict="candidate",
                    fields=[],unknown=[])
        study=m2_fit.review(dict(choices=[dict(detail=detail)],stage="read",revision=1),ctx)
        self.assertFalse(study["verified"])
        self.assertNotIn("features",study["choices"][0]["review"])
        self.assertNotIn("mounting_conflicts",study["review"]["design_followup"])

    def test_version_bound_conflict_reports_every_mate_without_auto_authorizing_edit(self):
        _,item,values=case(True)
        url="https://item.taobao.com/item.htm?id=314"
        values["interfaces"]["switch"]=dict(kind="operator",version="b"*64,binding="operator",
            source="操作者用卡尺实测实物",facts=dict(product_url=url,variant="B款",shaft_diameter_mm=11))
        ctx=plan(item,values)[1]
        choice=dict(url=url,title="按钮",detail=dict(selected="B款",options=["B款"],version="a"*64,
                    verdict="candidate",fields=[],unknown=[]))
        def check(choices,stage="read"):
            return m2_fit.review(dict(choices=deepcopy(choices),stage=stage,revision=1),ctx)
        study=check([choice])
        self.assertFalse(study["verified"])
        action=study["review"]["design_followup"]
        self.assertTrue(action["needs_geometry"])
        self.assertIn("调整简模",action["next"])
        self.assertEqual(action["choice_version"],"a"*64)
        row,=action["mounting_conflicts"]
        self.assertEqual((row["actual_mm"],row["expected_mm"],row["peers"]),([12],11,["cover","wall","nut"]))
        self.assertNotIn("mounting_conflicts",check([choice,choice])["review"]["design_followup"])
        self.assertNotIn("design_followup",check([choice],"historical")["review"])
        choice["detail"].update(selected="A款",options=["A款"])
        self.assertNotIn("mounting_conflicts",check([choice])["review"]["design_followup"])
