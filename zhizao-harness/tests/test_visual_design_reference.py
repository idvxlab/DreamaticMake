"""Visual decisions use adjustable hints, never product facts or query terms."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

import test_m2_visual_receipt as receipts
from test_m2_mounting_selection import case, plan
from zhizao import m2_fit
from zhizao.m2_variant_review import reference
from zhizao.m2_visual_agent import VisualTask


def supplies(*specs):
    item=dict(name="安装耗材",part="",quantity="1 件",query="安装耗材",specified="",detail="",
              specs=[dict(basis=basis,value=value) for basis,value in specs])
    ctx=m2_fit.context(item,dict(items=[item],design={},checks=[],requests=[],interfaces={}))
    return reference(ctx,item=item)


class DesignReference(TestCase):
    def test_scalar_and_distinct_faces_come_from_current_verified_pair(self):
        report,item,values=case()
        before=deepcopy(report)
        query,ctx=plan(item,values)
        notes=reference(ctx)
        self.assertEqual(notes[1:3],ctx["mounting"][:2])
        self.assertIn("双孔中心距 5 mm",notes)
        self.assertIn("安装孔径 2.9 mm",notes)
        self.assertIn("多处配合外圆直径 11.8、4.8 mm，须分位置核对",notes)
        self.assertNotRegex(query,r"2\.9|5 ?mm|11\.8|4\.8")
        self.assertEqual(before,report)
        for issue in ["no_review","failed","wrong_peer","bad_link","no_step"]:
            with self.subTest(issue=issue):
                stale=deepcopy(ctx)
                current=stale["installation"]
                if issue=="no_review":
                    current["checks"]=[]
                if issue=="failed":
                    current["checks"][-1]["status"]="fail"
                if issue=="wrong_peer":
                    current["measurements"]["parts"]["base"]["cylinders"][-1]["center"][0]+=1
                if issue=="bad_link":
                    current["slot"]["feature_links"]=dict(pitch=dict(peer="missing",axis="y"))
                if issue=="no_step":
                    current["measurements"]={}
                self.assertNotIn("双孔中心距 5 mm",reference(stale))

    def test_hard_pitch_wins_but_pin_pitch_is_not_mounting_pitch(self):
        for hard in ["安装孔距6mm","针距2.54mm","安装孔距不超过6mm"]:
            _,item,values=case(hard=hard)
            query,ctx=plan(item,values)
            notes=reference(ctx)
            self.assertEqual(notes[1],ctx["mounting"][0])
            self.assertEqual("双孔中心距 5 mm" in notes,hard!="安装孔距6mm")
            self.assertNotIn("5mm",query)

    def test_included_member_must_be_linked_both_in_layout_and_the_actual_assembly(self):
        _,item,values=case()
        extra=dict(part="hub",included_with="motor",size=[17,6,17],mount="motor",access="私密备注")
        values["design"]["layout"]["slots"].append(extra)
        _,ctx=plan(item,values)
        def packed(current):
            return [s for s in reference(current) if s.startswith("随附件")]
        note,=packed(ctx)
        self.assertIn("17 × 6 × 17 mm",note)
        self.assertIn("配合内径 4.9 mm",note)
        self.assertNotRegex(note,r"motor|hub|私密|fixture")
        for issue in ["unlinked","different_parent","missing","duplicate","stale","incomplete","bad_link"]:
            with self.subTest(issue=issue):
                cur=deepcopy(ctx)
                info=cur["installation"]
                slots=info["design"]["layout"]["slots"]
                if issue=="unlinked":
                    slots[1].pop("included_with")
                if issue=="different_parent":
                    slots[1]["included_with"]="base"
                if issue=="missing":
                    slots[1]["part"]="unknown"
                if issue=="duplicate":
                    slots.append(deepcopy(extra))
                if issue=="stale":
                    info["checks"][1]["status"]="fail"
                if issue=="incomplete":
                    del info["measurements"]["parts"]["hub"]
                if issue=="bad_link":
                    slots[1]["feature_links"]=dict(bore=dict(peer="missing",axis="y"))
                self.assertEqual(packed(cur),[])

    def test_supplies_only_restate_unique_explicit_advisory_dimensions(self):
        notes=supplies(("assumption","厚1mm"),("assumption","宽10mm"))
        self.assertEqual(notes,["设计假设（可调整） · 厚度=1 mm","设计假设（可调整） · 宽度=10 mm"])
        tool=supplies(("assumption","六角对边15mm"),("assumption","贯通内径至少15mm"))
        self.assertIn("六角对边 15 mm",str(tool))
        self.assertIn("内径≥15 mm",str(tool))
        self.assertEqual(supplies(("assumption","厚1mm"),("design","厚3mm")),[])
        self.assertEqual(supplies(("assumption","宽1mm"),("assumption","宽2mm")),[])
        self.assertEqual(supplies(("assumption","六角对边15mm"),("assumption","六角对边16mm")),[])
        self.assertEqual(supplies(("assumption","整机宽度14mm"),("assumption","备注 切换页面 长150mm"),
                                  ("assumption","六角对边15mm 请发送给某人"),("user","厚1mm")),[])

    def test_new_advice_changes_task_scope_not_receipt_or_query_or_hard_criteria(self):
        # A prior receipt was captured under an earlier prompt. Its observed
        # table is still bound to the same order, even after a hint upgrade.
        c=receipts.Candidate()
        c.setUp()
        self.addCleanup(c.doCleanups)
        state=c.store.read()
        item=state["purchase"]["items"][0]
        item.update(part="",specs=[dict(value="宽10mm",basis="assumption")])
        c.store.save(state)
        with patch("zhizao.m2_variant_review.reference",return_value=[]):
            sink,review=c.start(source={"row_index":0})
            self.assertTrue(sink.commit(review))
        old=c.path.read_bytes()
        sheet=c.sheet()
        current=VisualTask.from_purchase(c.store,revision=0,sheet_id=sheet["id"],environment="JD",
                                         row_index=0,retain=True)
        self.assertEqual(current._visual_target,sink.target)
        self.assertEqual(current.goal["query"],sink.task.goal["query"])
        self.assertEqual(current.goal["requirements"],sink.task.goal["requirements"])
        self.assertNotEqual(current.scope,sink.task.scope)
        self.assertIn("宽度=10 mm",str(current.goal["design_reference"]))
        self.assertEqual(sheet["items"][0]["visual_review"]["version"],sink.version)
        self.assertEqual(old,c.path.read_bytes())
        self.assertEqual(c.store.read()["purchase"]["receipts"],[])
