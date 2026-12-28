"""From outside the previously installed solids to the declared insertion stroke."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import cadquery as cq

from zhizao import kinematics as kin, m1_integration, m6_assembly, m6_workshop, m6_wire_lengths as wires


def move(pid,anchor,delta,**more):
    return {"part":pid,"against":[anchor],"from":delta,**more}


def box(start,size=(1,1,1)):
    return cq.Solid.makeBox(*size,start)


class FromOutside(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage=Path(tmp.name)
        (self.stage/"assembly.step").write_bytes(b"revision under test")
        self.blank=box((-6,-6,-6),(12,12,12))
        self.open=self.blank.cut(box((-5,-5,-5),(10,10,12)))
        self.case={"shell":self.open,"arm":box((0,0,0))}
        self.paths=[move("arm","shell",[2,0,0])]

    def review(self,world=None,paths=None,**more):
        world=world or self.case
        parts=[dict(id=k) for k in world]
        spec=kin.normalize(dict(samples=5,insertions=paths or self.paths,**more),parts)
        receipt=kin.review(self.stage,spec,world,cq)
        report={"motion":receipt,"design":dict(parts=parts,motion=spec)}
        data={"sequence":receipt["sequence"],"assembly_sha256":receipt["source_sha256"],
              "inventory":[dict(part=k,name=k,modeled=True) for k in world],
              "assembly_guide_version":2,"assembly":m6_workshop._assembly(report,{c["id"]:c for c in receipt["checks"]})}
        return data,report

    def test_turn_is_measured_and_appears_in_the_guide(self):
        data,r=self.review()
        step=m6_assembly.plan(data,r)["steps"][-1]
        self.assertEqual(step["entry_mm"],[2,0,8])
        self.assertEqual(step["offset_mm"],[2,0,0])
        self.assertIn("上方沿−Z",step["action"])
        self.assertIn("右侧沿−X",step["action"])
        self.assertIn("仅为末段",step["notes"][-1])
        self.assertEqual(r["motion"]["spec"]["insertions"],self.paths)
        self.assertEqual(list(wires._moves(r["motion"]))[0][2],[2,0,8])
        maximum,_,p=wires._prewired("arm","shell",{
            "shell":dict(min=[-6]*3,max=[6]*3),"arm":dict(min=[0]*3,max=[1]*3)},
            list(wires._moves(r["motion"])),0)
        self.assertEqual(maximum,2)
        self.assertEqual(p["offset_mm"],[2,0,8])

    def test_air_route_cannot_be_replayed_with_wrong_parts_start_or_revision(self):
        data,r=self.review()
        for field,value in (("start_mm",[2,0,77]),("moving",["shell"]),("installed",[]),("via_mm",[3,0,0])):
            packet,report=deepcopy((data,r))
            packet["sequence"]["steps"][-1]["entry"][field]=value
            with self.assertRaisesRegex(ValueError,"装入起点"):
                m6_assembly.plan(packet,report)
            self.assertFalse(list(wires._moves(report["motion"])))
        r["motion"]["source_sha256"]="wrong"
        self.assertFalse(list(wires._moves(r["motion"])))
        with self.assertRaisesRegex(ValueError,"装入起点"):
            m6_assembly.plan(data,r)

    def test_sealed_shell_never_shows_a_reachable_move(self):
        self.case["shell"]=self.blank.cut(box((-5,-5,-5),(10,10,10)))
        data,r=self.review()
        checks={c["id"]:c for c in r["motion"]["checks"]}
        self.assertEqual(checks["motion/insert0"]["status"],"pass")
        self.assertEqual(checks["motion/entry/insert0"]["status"],"pending")
        task,=m1_integration.design_tasks(r)
        self.assertEqual(task["id"],"motion/entry/insert0")
        self.assertIn("开口",task["action"])
        self.assertIn("包络重叠",checks["motion/entry/insert0"]["detail"])
        step=m6_assembly.plan(data,r)["steps"][-1]
        self.assertTrue(step["hold"])
        self.assertNotIn("entry_mm",step)
        self.assertNotIn("offset_mm",step)
        self.assertFalse(list(wires._moves(r["motion"])))

    def test_whole_group_has_one_start_local_stroke_keeps_its_own_context(self):
        self.case["clip"]=box((0,2,0))
        paths=[move("clip","arm",[0,3,0]),*self.paths,move("clip","shell",[2,0,0])]
        data,r=self.review(paths=paths)
        steps=m6_assembly.plan(data,r)["steps"]
        self.assertEqual(steps[1]["bench"],"arm")
        self.assertNotIn("entry_mm",steps[1])
        self.assertEqual(steps[-1]["moving"],["arm","clip"])
        self.assertEqual(steps[-1]["entry_mm"],[2,0,8])
        self.assertEqual(steps[-1]["installed"],["shell"])
        self.assertEqual(len(list(wires._moves(r["motion"]))),5)

    def test_previous_obstacle_and_future_lid_do_not_switch_roles(self):
        self.case["lid"]=box((-6,-6,6),(12,12,1))
        data,r=self.review(paths=[*self.paths,move("lid","arm",[0,0,10])])
        self.assertEqual(m6_assembly.plan(data,r)["steps"][1]["entry_mm"],[2,0,8])
        self.assertEqual(data["sequence"]["steps"][1]["installed"],["shell"])
        # lid as another unpathed reference is already present for insertion.
        data,r=self.review()
        self.assertEqual(data["sequence"]["steps"][-1]["entry"]["status"],"pending")

    def test_thin_stop_between_uniform_samples_blocks_or_changes_the_order(self):
        for sign in (1,-1):
            world={"part":box((0,0,0),(.2,1,1)),"stop":box((7.5*sign,0,0),(.2,1,1))}
            delta=[60*sign,0,0]
            _,r=self.review(world,[move("part","stop",delta)])
            record=r["motion"]["worst"][0]
            self.assertEqual(record["comparisons"],6)
            self.assertAlmostEqual(record["fraction"],.875)
            self.assertEqual(r["motion"]["checks"][0]["status"],"fail")
            world["base"]=box((0,10,0))
            data,r=self.review(world,[move("part","base",delta)])
            self.assertEqual(data["sequence"]["paths"][0]["obstructed_by"],["stop"])
            self.assertEqual(data["sequence"]["steps"][-1]["part"],"stop")

    def test_action_is_per_path_and_legacy_steps_remain_readable(self):
        tool=dict(part="arm",against=["shell"],at=[0,0,1],axis=[0,0,1],radius=.5,length=8,
                  operation="核对插头能拔出，不通电。")
        data,r=self.review(paths=[dict(self.paths[0],operation="先穿线。")],tools=[tool])
        data["installation"]={"slots":[dict(part="arm",mount="shell",access="靠挡边定位。")]}
        r["measurements"]={"parts":{"arm":dict(min=[0]*3,max=[1]*3),"shell":dict(min=[-6]*3,max=[6]*3)}}
        steps=m6_assembly.plan(data,r)["steps"]
        self.assertEqual(steps[-1]["action"],tool["operation"])
        self.assertNotIn("operation",steps[-1]["tool"])
        text=" ".join(steps[-2]["notes"])
        for expected in ("先穿线","靠挡边定位","Z +6.50"):
            self.assertIn(expected,text)
        with self.assertRaisesRegex(ValueError,"operation"):
            self.review(tools=[dict(tool,operation=" "*10)])
        old,report=self.review(paths=[move("arm","shell",[0,0,10])],tools=[{k:v for k,v in tool.items() if k!="operation"}])
        old.pop("assembly_guide_version")
        legacy=m6_assembly.plan(old,report)["steps"]
        self.assertNotIn("entry_mm",legacy[-2])
        self.assertEqual(legacy[-1]["action"],"核对操作空间，移开工具后再继续。")

    def test_stock_holds_only_for_the_mapped_tool_and_new_guide(self):
        from zhizao import m6_stock_limits
        tool=dict(part="arm",against=["shell"],at=[0,0,1],axis=[0,0,1],radius=.5,length=8)
        data,r=self.review(tools=[tool])
        note=m6_stock_limits.fit_note(dict(specs=[
            dict(basis="design",value="头径3.5至3.6mm"),dict(basis="design",value="头高不超过1.6mm")]))
        data["buy"]=[dict(line=2,stock_fit_note=note),dict(line=5,processing_note="另一种加工件。")]
        data["fasteners"]=dict(groups=[dict(status="pass",line=2,head="arm",name="螺钉",
            diameter_mm=2.6,length_mm=8,a="arm",b="shell",axis="z",holes=[
                dict(tools=dict(arm=dict(path="tool0")),center=[0,0,0],status="pass",insert_toward="−Z")])])
        for version in (2,3,4):
            data["assembly_guide_version"]=version
            step=m6_assembly.plan(data,r)["steps"][-1]
            self.assertIn("清单第 2 项",step["action"])
            self.assertNotIn("加工件",step["action"])
            self.assertEqual(step.get("hold",False),version==4)
            self.assertEqual("先核对成品" in step["action"],version==4)
        self.assertIn("头径 3.5～3.6 mm、头高不超过 1.6 mm",step["action"])

    def test_stock_labels_preserve_user_wording_and_incomplete_intervals(self):
        source=dict(value="头径3.5至3.6mm",basis="design")
        row=dict(criteria=["头部直径≥3.5 mm"],requirements=[source],stock_fit_note="核对尺寸")
        self.assertIn("头径3.5至3.6mm",m6_workshop.buy_criteria(row))
        row["criteria"].append("头部直径≤3.6 mm")
        self.assertNotIn("头径3.5至3.6mm",m6_workshop.buy_criteria(row))
        source["basis"]="user"
        self.assertIn("用户要求 头径3.5至3.6mm",m6_workshop.buy_criteria(row))
