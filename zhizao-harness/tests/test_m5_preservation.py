"""Version-bound appearance checks on small real STEP assemblies, without a browser or model."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import m1, m1_completion, m5, m5_preservation as keep, visual_input
from zhizao.m1_store import Store
from test_m5_geometry import part, fabricate


def assembly():
    return {"title":"夹层面板","rules":[],"assumptions":[],"pending":[],"parts":[
        part("case","result=cq.Workplane('XY').box(50,20,45).cut(cq.Workplane('XY').box(45,16,40))"),
        part("mark","result=cq.Workplane('XY').box(6,1,7)",[-10,-10.5,5],color="#000000"),
        part("inside","result=cq.Workplane('XY').box(5,3,3)"),
        part("trim","result=cq.Workplane('XY').box(50,1,1)",[0,-10.5,18])],
        "appearance":{"intent":"圆角标记面板"}}


class AppearanceRequest(unittest.TestCase):
    def test_shared_predicate_preserves_the_whole_product_in_either_order(self):
        active={"design":{"title":"挥挥小企鹅"},"requirements":[{"revision":1,"text":"设计一只桌面小企鹅"}]}
        for command in (
            "按刚才的 Pico 参考板和 11×7 毫米插头包胶，把这版小企鹅改到能从侧面直插，"
            "外观和动作保持不变，离线出一版可以试印的方案。",
            "按原来的插头包胶上限改到能插进去，外观和动作不变，先离线做",
            "外形与功能都保持原样", "动作、造型以及供电方式均不改", "外观及运动轨迹不要改变",
            "现有动作和原来的外观照旧", "保留功能、动作和原来的造型",
            "小企鹅的外观和动作保持不变", "这版小企鹅的外观和动作都不能改", "请保留小企鹅的造型",
            "整机外形和尺寸不动，只改内部布局", "只改内部但外观不变",
            "请把按钮挪近一点，造型和动作都别动"):
            work={"revision":24,"requests":[command]}
            visual_input.inherit_preservation(work,active)
            self.assertEqual(work.get("appearance_preservation"),dict(revision=24,color=True),command)
        self.assertEqual(keep.request(["r002 的造型与功能都保持不变，改成蓝色"],24),
                         dict(revision=2,color=False))
        with self.assertRaisesRegex(ValueError,"已发布版本"):
            keep.request(["r025 外形和动作保持不变"],24)

    def test_local_changes_negations_and_questions_are_not_global_instructions(self):
        for clause in ("背盖的外观和动作保持不变", "只要求正面造型及功能不变", "动作和右翅的外形不变",
                       "只保留正面外观和动作", "保留动作和造型的局部细节", "保留外观和动作的一部分",
                       "外观风格与动作不变", "外观改成圆形，动作保持不变",
                       "不要保留外观和动作", "不需要让外观和动作保持不变", "外观和动作不必保持原样",
                       "外观和动作尽量保持不变", "外观和动作保持不变吗", "外观和动作能否不变",
                       "如果外观和动作保持不变，能放下吗？"):
            self.assertIsNone(keep.request([clause],24),clause)
        before="外观和动作保持不变"
        for clause in ("功能与外观均允许调整", "外观和动作都可以改", "不用再保留动作及外观",
                       "外观和动作无需保持原样"):
            self.assertIsNone(keep.request([before,clause],24),clause)
        for clause in ("外观和动作都可以改吗", "能否不保留动作和外观？", "配色可以改吗？",
                       "如果外观和动作可以调整呢", "动作可调整，只改内部线路"):
            self.assertEqual(keep.request([before,clause],24),dict(revision=24,color=True),clause)

    def test_opening_scope_is_user_owned_and_unambiguous(self):
        original="保留原来的外观、动作和供电。"
        yes="允许透过背盖原有开孔看到的内部零件变化。外壳、背盖、开孔和配色保持不变。沿用刚才的方案重新检查，离线生成试制包。"
        parts=[dict(id="hatch",name="弧形检修背盖")]
        def permission(*texts,labels=parts):
            return (keep.request(texts,2,parts=labels) or {}).get("aperture")
        self.assertIsNone(permission(yes))
        rule=permission(original,yes)
        self.assertEqual((rule["view"],rule["part"]),("back","hatch"))
        self.assertEqual(len(rule["request_sha256"]),64)
        for text in ("不"+yes,"如果"+yes,"是否"+yes,yes.replace("开孔","扎带孔"),yes.replace("原有","新"),
                     "允许修改背盖上的孔。","可以改。","允许透过前盖原有开孔看到的内部零件变化。"):
            self.assertIsNone(permission(original,text),text)
        self.assertIsNone(permission(original,yes,"取消开孔授权。"))
        self.assertIsNone(permission(original,yes,labels=parts+[dict(id="other",name="备用背盖")]))
        base=dict(design=dict(parts=parts),requirements=[dict(revision=2,text=original),dict(revision=2,text=yes)])
        work=dict(requests=["离线复核 r002 原设计并更新试制资料，保留原有清单。"],revision=2,regenerate=True)
        visual_input.inherit_preservation(work,base)
        self.assertEqual(work["appearance_preservation"]["aperture"],rule)

    def test_allow_only_an_explicit_preservation_instruction_for_this_change(self):
        for text in ("保留造型和动作","请沿用这个版本的功能和造型","保留外观和原有动作，离线交付",
                     "外观不要变","不要改动外形","保持原有外观不变，不能改色"):
            self.assertEqual(keep.request([text],3),{"revision":3,"color":True},text)
        for text in ("保留原有清单","不用保留外观","不要保留原造型","不需要保持外形","尽量保留外观",
                     "如果保留造型会怎样","保留外观风格","保留正面造型","只保留外观的部分特征",
                     "这一版外观可以改变","把外形改成球形","能否保留外观？"):
            self.assertIsNone(keep.request([text],3),text)
        self.assertIsNone(keep.request(["保留外观"],0))
        self.assertIsNone(keep.request(["保留外形","外形可以改变"],3))
        self.assertFalse(keep.request(["保留外观，改成蓝色"],3)["color"])
        self.assertFalse(keep.request(["保留原造型","请改配色"],3)["color"])
        self.assertFalse(keep.request(["改成绿色，保持原来的造型"],3)["color"])
        self.assertTrue(keep.request(["不要改变外观，颜色不要改"],3)["color"])
        self.assertEqual(keep.request(["保留 r002 的造型"],4)["revision"],2)
        with self.assertRaisesRegex(ValueError,"已发布版本"):
            keep.request(["保留 r005 外观"],4)
        self.assertIsNone(keep.request(["保留外观","重新设计外形"],3))
        self.assertIsNone(keep.request(["保留外观，外形可以调整"],3))

    def test_named_product_is_grounded_in_title_and_original_request(self):
        active={"design":{"title":"摇摇小木马"},"requirements":[{"revision":1,"text":"做个桌面小木马"}]}
        for command in ("保持小木马的外观和原有功能","保留摇摇小木马的造型"):
            w={"revision":3,"requests":[command]}
            visual_input.inherit_preservation(w,active)
            self.assertEqual(w["appearance_preservation"],dict(revision=3,color=True))
        for command in ("保留小汽车的造型","尽量保留小木马的造型","保持正面的外观",
                        "不用保留小木马的外观","保留小木马的造型风格","保持木马的外观？"):
            w={"revision":3,"requests":[command]}
            visual_input.inherit_preservation(w,active)
            self.assertNotIn("appearance_preservation",w)

    def test_reissue_uses_original_request_and_not_an_earlier_unrelated_baseline(self):
        active={"requirements":[{"revision":i,"text":s} for i,s in enumerate((
            "设计产品","保留外观并修正内部","离线复核 r002 原设计并更新试制资料，保留原有清单。",
            "离线复核 r003 原设计并更新试制资料，保留原有清单。"),1)]}
        w={"revision":4,"regenerate":True,"requests":[]}
        visual_input.inherit_preservation(w,active)
        self.assertEqual(w["appearance_preservation"]["revision"],1)
        w={"revision":4,"requests":["重新设计外壳"]}
        visual_input.inherit_preservation(w,active)
        self.assertNotIn("appearance_preservation",w)
        w.update(regenerate=True)
        active["requirements"][-1]["text"]="请把外观换成星形"
        visual_input.inherit_preservation(w,active)
        self.assertNotIn("appearance_preservation",w)


class VisibleParts(unittest.TestCase):
    def test_permission_keeps_the_strict_result_and_only_counts_enclosed_rays_once(self):
        cover=part("panel","result=cq.Workplane('XY').box(40,40,2).faces('>Z').workplane().hole(9)",[0,0,15])
        shell=part("case","result=cq.Workplane('XY').box(40,40,14).faces('>Z').workplane().rect(34,34).cutThruAll()",[0,0,7])
        inside=part("inside","result=cq.Workplane('XY').box(28,28,2)",[0,0,5])
        before={"title":"检修仓","rules":[],"assumptions":[],"pending":[],"parts":[cover,shell,inside]}
        previous=self.root/"enclosed"
        fabricate(previous,before)
        old=m5._previous(previous)
        after=deepcopy(before)
        after["parts"][2]["offset"][2]=8
        revised=self.root/"moved"
        fabricate(revised,after)
        meshes,parts,hash_,_=m5._previous(revised)
        def check(permission=True):
            policy=dict(revision=1,color=True)
            if permission:
                policy.update(aperture=dict(view="top",part="panel",request_sha256="f"*64))
            return keep.review(policy,old,parts,meshes,hash_,lambda *a,**kw:None)
        self.assertEqual(check(False)["status"],"fail")
        proof=check()
        self.assertEqual(proof["status"],"pass")
        top=proof["views"]["top"]
        self.assertGreater(top["raw_changed"],0)
        self.assertEqual(proof["allowed_pixels"],top["raw_changed"])
        self.assertEqual(top["parts"]["inside"]["changed"],0)
        with patch("zhizao.m5_apertures.aperture_mask",side_effect=ImportError):
            self.assertEqual(check()["status"],"fail")
        parts["panel"]["color"]="#003300"
        self.assertEqual(check()["status"],"fail")

    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.prior=self.root/"before"
        self.design=assembly()
        fabricate(self.prior,self.design)

    def compare(self,change,*,color=True,locks=None):
        after=self.root/"after"
        design=deepcopy(self.design)
        change(design["parts"])
        return m5.review(after,design,fabricate(after,design),previous=self.prior,locks=locks,
                         preservation={"revision":1,"color":color,"_baseline":str(self.prior)})

    def test_mark_moved_despite_unchanged_outer_silhouettes(self):
        r=self.compare(lambda p:p[1].update(offset=[-4,-10.5,5]))
        self.assertEqual([v["previous_iou"] for v in r["views"].values()],[1.0]*4)
        self.assertEqual(r["status"],"fail")
        self.assertIn("mark",r["preservation"]["changed"])
        self.assertEqual(r["style_approval"],"pending")
        self.assertNotIn(str(self.root),str(r["preservation"]))
        mark=r["preservation"]["views"]["front"]["parts"]["mark"]
        for ranges,x in ((mark["before_mm"],-10),(mark["after_mm"],-4)):
            self.assertAlmostEqual(sum(ranges[0])/2,x,delta=.1)
            self.assertEqual(ranges[1],[-11.,-11.])
            self.assertAlmostEqual(sum(ranges[2])/2,5,delta=.1)
        check=next(row for row in r["checks"] if row["parts"]==["mark"] and row.get("criterion",{}).get("pixel_grid"))
        self.assertIn("装配坐标",check["detail"])
        self.assertGreater(check["value"],0)
        self.assertEqual("像素",check["unit"])

    def test_only_like_for_like_visible_differences_count_as_progress(self):
        work={"attempt":0}
        def measure(value,scale=.2,base="a"):
            work["attempt"]+=1
            c=dict(id="appearance/1",name="保留可见外观 · mark",status="fail",parts=["mark"],unit="像素",
                   value=value,criterion={"pixel_grid":{"front":[768,[0,0,0],scale]},"base_sha256":base})
            return m1_completion.assess(work,{"checks":[c]})
        self.assertFalse(measure(1200)["improved"])
        self.assertEqual(measure(840)["improved"],["appearance/1"])
        self.assertFalse(measure(700,scale=.3)["improved"])
        self.assertFalse(measure(610,base="b")["improved"])
        self.assertFalse(measure(None)["improved"])
        self.assertEqual(measure(410)["improved"],["appearance/1"])

    def test_unseen_new_internal_position_and_color_are_free(self):
        r=self.compare(lambda p:p[2].update(offset=[3,2,2],color="#0000FF"))
        self.assertEqual(r["preservation"]["status"],"pass")
        self.assertTrue(all("inside" not in v["parts"] for v in r["preservation"]["views"].values()))

    def test_allow_recolor_does_not_remove_an_explicit_manual_lock(self):
        r=self.compare(lambda p:p[1].update(color="#008877"),color=False,
                       locks=[dict(view="front",part="mark",color=True,min_iou=.99,revision=1)])
        self.assertEqual(r["preservation"]["status"],"pass")
        self.assertFalse(r["locks"][0]["color_kept"])
        self.assertEqual(r["status"],"fail")

    def test_resource_limits_cannot_claim_a_pass(self):
        with patch.object(keep,"compare",side_effect=MemoryError):
            r=self.compare(lambda p:None)
        self.assertEqual(r["status"],"pending")
        self.assertIn("预算",r["preservation"]["reason"])
        self.assertIn("尚待复核",r["summary"])

    def test_incomplete_angles_cannot_claim_a_pass(self):
        one={"front":{"parts":{"case":dict(moved=False)}}}
        for views in (one,None,{view:{"label":view,"parts":{"case":{}}} for view in keep.VIEWS}):
            with self.subTest(views=views),patch.object(keep,"compare",return_value=views):
                records=[]
                r=keep.review({"revision":1,"color":True},({},{},"old",{}),{},{},"new",
                              lambda *args,**kw:records.append(args[2]))
                self.assertEqual(records,["pending"])
                self.assertEqual(r["views"],{})

    def test_release_rejects_unrequested_recolor_then_validates_corrected_change(self):
        root=self.root/"project"
        normal=assembly()
        build=dict(normal,action="build",message="检查")
        end=dict(action="publish",message="提交")
        def plan(*steps):
            it=iter(steps)
            return lambda _:(next(it),{})
        first=m1.execute(root,"ask","制作夹层面板",planner=plan(build,end))
        self.assertEqual(first["status"],"published",first["message"])
        changed=deepcopy(build)
        changed["parts"][1]["color"]="#FF0000"
        fixed=deepcopy(build)
        fixed["parts"][2]["offset"]=[2,2,0]
        seen=[]
        sequence=plan(changed,fixed,end)
        def planner(ctx):
            seen.append(ctx)
            return sequence(ctx)
        result=m1.execute(root,"ask","调整内部零件，保留外观。",planner=planner)
        self.assertEqual(result["status"],"published",result["message"])
        self.assertEqual(seen[0]["appearance_preservation"]["revision"],1)
        self.assertTrue(any(c["status"]=="fail" and "配色" in c["detail"]
                            for c in seen[1]["observations"][-1]["checks"]))
        self.assertEqual(result["appearance"]["preservation"]["status"],"pass")
        self.assertEqual(result["appearance"]["preservation"]["release"],first["history"][0]["sha256"])
        self.assertTrue(Store(root).verify(Store(root).read())["ok"])
        self.assertFalse(result["visual"].get("locks"))
