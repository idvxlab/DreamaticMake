"""Read-only manufacturer layout advice, including the saved JD section boundary."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

import test_m2_visual_catalog as catalog
from zhizao import m1_integration, m2_research, m2_visual_layout as layout


def scenario(size, rotation=(0, 0, 0)):
    slot=dict(part="drive",size=list(size),mount="base",role="actuator",access="上方")
    design=dict(parts=[dict(id="drive",offset=[0,0,0],rotation=list(rotation))],layout=dict(slots=[slot]))
    return dict(part="drive",installation=dict(design=design,slot=slot))


def named(dims):
    return {key:dict(mm=n) for key,n in zip(("length","width","height"),dims)}


class Placement(TestCase):
    def test_rotation_uses_extrinsic_world_axes_and_never_infers_from_readback(self):
        for angles,expected in [((0,0,90),"YXZ"),((90,90,0),"ZXY"),((0,-90,90),"ZXY"),
                                ((180,0,-180),"XYZ"),((0,0,45),None)]:
            ctx=scenario([40]*3,angles)
            info=ctx["installation"]
            info["measurements"]=dict(parts=dict(drive=dict(local_size=[10,20,30],size=[30,20,10])))
            result=layout.compare(ctx,named([10,20,30]),[])
            self.assertEqual(result.get("current_map"),expected,angles)
            self.assertEqual(len(result["options"]),6)
            self.assertEqual(result["status"],"within_reservation" if expected else "orientation_check")
        ctx=scenario([15,25,35])
        p=ctx["installation"]["design"]["parts"][0]
        del p["rotation"]
        self.assertEqual(layout.compare(ctx,named([10,20,30]),[])["current_map"],"XYZ")
        for bad in [dict(mirror=True),dict(rotation=[0,0,True]),dict(matrix=[])]:
            other=deepcopy(ctx)
            other["installation"]["design"]["parts"][0].update(bad)
            self.assertNotIn("current_map",layout.compare(other,named([10,20,30]),[]))

    def test_overflow_options_keep_alternatives_without_assigning_unlabelled_axes(self):
        ctx=scenario([10,20,25])
        result=layout.compare(ctx,{},[[30,20,10]])
        self.assertEqual(result,dict(basis="manufacturer",axes="unlabelled",status="oversize",
                                     options=[{"over":["X"]},{"over":["Y"]},{"over":["Z"]}]))
        result=layout.compare(ctx,named([30,20,10]),[])
        self.assertEqual(result["current_over"],["X"])
        self.assertIn(dict(map="ZYX",over=["Z"]),result["options"])
        self.assertTrue(all(len(o["over"])==1 for o in result["options"]))
        self.assertLessEqual(len(result["options"]),6)

    def test_wrong_part_ambiguous_slot_partial_mixed_or_invalid_sizes_are_not_directions(self):
        ctx=scenario([30,20,10])
        for bad in [dict(ctx,part="another"),dict(ctx,sheet_stock=True),scenario([10,True,30])]:
            self.assertIsNone(layout.compare(bad,named([30,20,10]),[]))
        self.assertIsNone(layout.compare(ctx,named([30,20]),[]))
        self.assertIsNone(layout.compare(ctx,named([30,20,10]),[[10,20,40]]))
        ctx["installation"]["design"]["layout"]["slots"]*=2
        self.assertIsNone(layout.compare(ctx,named([30,20,10]),[]))


class Projection(TestCase):
    setUp=catalog.Technical.setUp
    start=catalog.Technical.start
    sheet=catalog.Technical.sheet
    request=catalog.Technical.request
    confirm=catalog.Technical.confirm
    check=catalog.Technical.check
    review=catalog.Technical.review
    hints=catalog.Technical.hints

    def mount(self,size,rotation=(0,0,0)):
        state=self.store.read()
        design=scenario(size,rotation)["installation"]["design"]
        state["work"]=dict(revision=0,order_id=self.order["batch"],requests=["预留舵机安装位置"],
                           draft=dict(parts=design["parts"]),layout=design["layout"],source_items=[self.item])
        self.store.save(state)

    def publication(self,length=22.9):
        self.pages[catalog.URL]=catalog.fixture(rows=["Operating Voltage: 4.8V~6V",
            "Operating Angle: 180°±5°",f"Length: {length} mm","Width: 12.2 mm","Height: 30 mm"]).encode()

    def test_reorient_is_advice_only_no_mutation_or_drawing_values_in_the_plan(self):
        self.mount([13,23,30])
        self.publication()
        before=self.store.path.read_bytes()
        prior=self.sheet()["id"]
        review=self.check("SER0006")
        self.assertEqual(review["layout_review"],dict(basis="manufacturer",axes="named",
            current_map="XYZ",current_over=["X"],status="reorient",options=[dict(map="YXZ",over=[])]))
        self.assertEqual(review["status"],"blocked")
        hints=self.hints()
        self.assertEqual(hints["layout_review"],review["layout_review"])
        self.assertNotIn("layout_note",hints)
        self.assertIn("长沿 Y 轴",review["layout_note"])
        self.assertIn("当前沿 X 轴超出预留",review["layout_note"])
        from zhizao import m2_purchase_check
        row=dict(issues=[])
        m2_purchase_check._visual(row,self.sheet()["items"][0]["visual_review"])
        self.assertEqual(row["status"],"revise")
        self.assertIn(review["layout_note"],row["issues"])
        self.assertIn("换向",row["action"])
        self.assertNotIn("selected",row)
        for token in ("22.9","12.2","SER0006","https:","DF9GMS","参数"):
            self.assertNotIn(token,str(hints))
        self.assertEqual(self.sheet()["id"],prior)
        self.assertEqual(before,self.store.path.read_bytes())
        self.assertNotIn("study",self.sheet()["items"][0])
        self.assertEqual(self.store.read()["purchase"]["receipts"],[])
        work=self.store.read()["work"]
        self.assertFalse(m1_integration.sizing(work))
        self.assertFalse(m1_integration.resize_targets(work))
        with patch.object(m2_research,"SPEC_TTL",0):
            self.assertNotIn("layout_review",self.hints())
        self.mount([13,23,30],(0,0,90))
        self.assertNotIn("visual_review",self.sheet()["items"][0])

    def test_unlabelled_cannot_be_recovered_from_model_or_page(self):
        self.mount([13,23,30],(0,0,90))
        result=self.check("SER0006")
        self.assertEqual(result["layout_review"],dict(basis="manufacturer",axes="unlabelled",
                                                     status="orientation_check",options=[]))

    def test_family_lead_cannot_supply_directions(self):
        self.mount([13,23,30])
        self.assertNotIn("layout_review",self.check())
        self.assertNotIn("layout_review",self.hints())

    def test_two_applicable_publications_or_an_unrelated_failure_withhold_directions(self):
        self.mount([13,23,30])
        self.publication()
        self.assertIn("layout_review",self.check("SER0006"))
        from zhizao import m2_visual_catalog as tech
        original=tech._report
        def ambiguous(*args):
            report,due=original(*args)
            report["documents"].append(deepcopy(report["documents"][0]))
            return report,due
        with patch.object(tech,"_report",side_effect=ambiguous):
            self.assertNotIn("layout_review",self.hints())
            self.assertNotIn("_layout",str(self.review()))
        def conflict(*args):
            report,due=original(*args)
            report["status"]=report["documents"][0]["status"]="conflict"
            return report,due
        with patch.object(tech,"_report",side_effect=conflict):
            self.assertNotIn("layout_review",self.hints())

    def test_same_variant_with_contradictory_envelope_keeps_only_conflict(self):
        self.mount([13,23,30])
        self.publication(25)
        self.assertEqual(self.check("SER0006")["layout_review"],
                         dict(basis="manufacturer",status="source_conflict"))
        self.assertEqual(self.hints()["layout_review"],dict(basis="manufacturer",status="source_conflict"))
