"""STEP-based assembly precedence and receipt/guide regressions."""
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import cadquery as cq

from zhizao import kinematics as kin, m6_workshop as guide, m1_integration as integration, m6_fasteners
from test_integrated_build import ASK, LAYOUT, proposal


class AssemblyOrder(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage=Path(tmp.name)
        (self.stage/"assembly.step").write_bytes(b"fixture")
        self.bodies={"plate":cq.Solid.makeBox(5,5,1,(-2,-2,-1)),
                     "motor":cq.Solid.makeBox(2,2,2,(-1,-1,0)),
                     "lid":cq.Solid.makeBox(5,5,1,(-2,-2,6))}
        self.design=dict(parts=[dict(id=k,name=k) for k in self.bodies],title="测试装配")
        self.spec=kin.normalize(dict(samples=9,
                 insertions=[{"part":"motor","against":["plate"],"from":[0,0,10]},
                             {"part":"lid","against":["plate"],"from":[0,0,6]}],
                 tools=[dict(part="motor",at=[0,0,2],axis=[0,0,1],radius=.4,length=12,against=["plate"])]),
                 self.design["parts"])
        self.design["motion"]=self.spec

    def review(self):
        return kin.review(self.stage,self.spec,self.bodies,cq)

    def test_unlisted_obstacle_requires_open_case_and_matches_guide(self):
        data=self.review()
        seq=data["sequence"]
        self.assertEqual(seq["status"],"ordered")
        byid={path["id"]:path for path in seq["paths"]}
        self.assertEqual(byid["insert0"]["obstructed_by"],["lid"])
        self.assertEqual(byid["tool0"]["obstructed_by"],["lid"])
        tool=next(s for s in seq["steps"] if s["action"]=="tool")
        self.assertEqual(tool["installed"],["plate","motor"])
        self.assertEqual(seq["steps"][-1]["part"],"lid")
        report=dict(design=self.design,motion=data)
        rows=guide._assembly(report,{c["id"]:c for c in data["checks"]})
        out=[]
        guide._fit(out,dict(installation=dict(slots=[],gaps=[]),status="pending",inventory=[
            dict(part=k,name=k,modeled=True,offset_mm=[0,0,0],rotation_deg=[0,0,0]) for k in self.bodies],
            firmware={},sequence=seq,assembly=rows),report)
        text="\n".join(out)
        self.assertLess(text.index("工具空间。实物"),text.index("**lid"))
        self.assertIn("按检查类型分组",text)
        self.assertIn("再装 lid",text)

    def test_preinstalled_obstacle_fails_and_cycle_has_no_partial_guide(self):
        self.spec["tools"][0]["against"].append("lid")
        self.assertIn("motion/tool0",[r["id"] for r in self.review()["checks"] if r["status"]=="fail"])
        self.spec["tools"][0]["against"].remove("lid")
        self.spec["insertions"][0]["against"].append("lid")
        self.spec["insertions"][1]["against"].append("motor")
        data=self.review()
        self.assertEqual(data["sequence"]["steps"],[])
        self.assertIn("motion/sequence",[r["id"] for r in data["checks"] if r["status"]=="fail"])

    def test_equal_periodic_poses_only(self):
        joint=dict(law="sine",cycles=3,phase=0)
        times=[Fraction(i,36) for i in range(37)]
        self.assertEqual(len({kin._pose_key(joint,t) for t in times}),7)
        self.assertEqual(len({kin._pose_key(dict(law="linear"),t) for t in times}),37)
        self.assertNotEqual(kin._pose_key(joint,times[1]),kin._pose_key(joint,times[1]+Fraction(1,10**12)))

    def test_local_and_joint_insertion_need_both_paths(self):
        def move(index,part,against,delta,obstacles):
            return dict(id=f"insert{index}",part=part,against=against,obstructed_by=obstacles,
                        **{"from":[0,0,delta]})
        ids=["post","ring","lid","base"]
        paths=[move(0,"post",["lid"],8,[]),move(1,"ring",["post","lid"],-25,["base"]),
               move(2,"lid",["base"],20,["post"]),move(3,"post",["base"],20,[]),
               move(4,"ring",["base"],20,["lid","post"])]
        result=kin._assembly_order(ids,paths)
        self.assertEqual(result["status"],"ordered")
        self.assertEqual(result["steps"][-1]["paths"],["insert2","insert3","insert4"])
        self.assertEqual([s["part"] for s in result["subassemblies"][0]["steps"]],["lid","post","ring"])
        self.assertEqual(kin._assembly_order(ids,paths[:-1])["status"],"fail")
        paths[-1]["from"][2]=19.99
        self.assertEqual(kin._assembly_order(ids,paths)["status"],"fail")

    def test_root_tool_needs_a_real_local_prerequisite_and_feasible_order(self):
        def move(index,part,against,delta):
            return dict(id=f"insert{index}",part=part,against=against,obstructed_by=[],
                        **{"from":[0,0,delta]})
        paths=[move(0,"post",["lid"],8),move(1,"ring",["post"],-10)]
        paths.extend(move(i,k,["base"],20) for i,k in enumerate(("lid","post","ring"),2))
        tool=dict(id="tool0",part="lid",against=[],obstructed_by=[])
        self.assertNotIn("tool0",kin._subassemblies(paths+[tool])[0]["local"])
        tool["against"]=["ring"]
        self.assertIn("tool0",kin._subassemblies(paths+[tool])[0]["local"])
        # The post has to precede the ring, but blocks the required visit.
        tool["obstructed_by"]=["post"]
        self.assertFalse(kin._subassemblies(paths+[tool]))
        self.assertEqual(kin._assembly_order(["base","lid","post","ring"],paths+[tool])["status"],"fail")

    def test_prior_bench_and_duplicate_insertion_can_strengthen_external_coverage(self):
        from zhizao.m1_completion import protect_paths
        self.bodies["frame"]=cq.Solid.makeBox(1,1,1,(18,0,-2))
        self.bodies["lid"]=cq.Solid.makeBox(1,1,1,(10,0,-2))
        parts=[dict(id=key) for key in self.bodies]
        common=[dict(part=p,against=["frame","lid"],**{"from":[0,0,15]}) for p in ("plate","motor")]
        local=dict(part="motor",against=["plate"],**{"from":[0,0,8]})
        spec=kin.normalize(dict(insertions=[local,*common]),parts)
        after=dict(motion=spec)
        report=dict(design=after,motion=kin.review(self.stage,spec,self.bodies,cq))
        old=deepcopy(after)
        for p in old["motion"]["insertions"][1:]:
            p["against"]=["frame"]
        old["motion"]["insertions"].append({**local,"against":["plate","frame"]})
        self.assertEqual(protect_paths(old,after,report=report,stage=self.stage),
                         [dict(path="insert0",part="motor",checked_on_insertion=["frame"])])
        old["motion"]["insertions"][-1]["against"].append("missing")
        with self.assertRaisesRegex(ValueError,"不能减少"):
            protect_paths(old,after,report=report,stage=self.stage)

    def test_bench_bolt_and_root_counterhold_share_the_same_step_assembly(self):
        from test_m6_fasteners import fixture
        from zhizao import m1_geometry, m6_assembly

        # A bracket blocks the axial socket after mounting. The two plates
        # must be secured together first, then moved along a shared path.
        report=fixture(self.stage,blocked=True)
        design=report["design"]
        _,world=m1_geometry._inspect(self.stage/"assembly.step",cq)
        moves=[{"part":"plate","against":["receiver"],"from":[0,0,8]}]
        moves.extend({"part":pid,"against":["bracket"],"from":[0,0,20]} for pid in ("receiver","plate"))
        tools=[dict(part="plate",against=["receiver"],at=[0,0,4],axis=[0,0,1],radius=2.6,length=40),
               dict(part="receiver",against=["plate"],at=[0,0,-2],axis=[0,0,-1],radius=3,length=30),
               dict(part="receiver",against=["plate","bracket"],at=[8,0,-1],axis=[1,0,0],radius=.4,length=5)]
        spec=design["motion"]=kin.normalize(dict(insertions=moves,tools=tools),design["parts"])
        data=report["motion"]=kin.review(self.stage,spec,world,cq)
        self.assertFalse([c for c in data["checks"] if c["status"]=="fail"])
        seq=data["sequence"]
        bench,=seq["subassemblies"]
        self.assertEqual(bench["root"],"receiver")
        self.assertEqual(bench["local"],["insert0","tool0","tool1"])
        paths={p["id"]:p for p in seq["paths"]}
        self.assertEqual(paths["tool1"]["obstructed_by"],["bracket"])
        self.assertEqual(seq["steps"][-2]["paths"],["insert1","insert2"])
        self.assertEqual(seq["steps"][-2]["installed"],["bracket"])
        self.assertEqual(seq["steps"][-1]["paths"],["tool2"])
        self.assertEqual(set(seq["steps"][-1]["installed"]),set(world))

        from zhizao.m1_completion import protect_paths
        original=deepcopy(design)
        original["motion"]["insertions"][0]["against"].append("bracket")
        original["motion"]["tools"][0]["against"].append("bracket")
        # Repeated old and new scopes for the same physical visit should
        # not force the user to tighten again once the bracket is in place.
        duplicate=deepcopy(original)
        for field in ("tools","insertions"):
            duplicate["motion"][field].append(deepcopy(spec[field][0]))
        for source in (original,duplicate):
            with self.assertRaisesRegex(ValueError,"不能减少"):
                protect_paths(source,design)
            moved=protect_paths(source,design,report=report,stage=self.stage)
            self.assertEqual([r["path"] for r in moved],["insert0","tool0"])
            self.assertTrue(all(r["checked_on_insertion"]==["bracket"] for r in moved))
        for key in ("sequence","insert0","insert1","insert2","tool0","source"):
            invalid=deepcopy(report)
            if key=="source":
                invalid["motion"]["source_sha256"]=""
            else:
                next(c for c in invalid["motion"]["checks"] if c["id"]=="motion/"+key)["status"]="fail"
            with self.assertRaisesRegex(ValueError,"不能减少"):
                protect_paths(original,design,report=invalid,stage=self.stage)
        for field,value in (("axis",[0,1,0]),("at",[0,0,5]),("radius",3.4),("length",80)):
            changed=deepcopy(original)
            changed["motion"]["tools"][0][field]=value
            with self.assertRaisesRegex(ValueError,"不能减少"):
                protect_paths(changed,design,report=report,stage=self.stage)
        for field in ("insertions","tools"):
            changed=deepcopy(original)
            changed["motion"][field].append(deepcopy(changed["motion"][field][0]))
            with self.assertRaisesRegex(ValueError,"不能减少"):
                protect_paths(changed,design,report=report,stage=self.stage)

        work=dict(source_items=[dict(name="连接件",quantity="1套")])
        hardware=m6_fasteners.evaluate(self.stage,report,work,[])
        self.assertEqual(hardware["status"],"pass",hardware["issues"])
        hole=hardware["groups"][0]["holes"][0]
        for part,path in (("plate","tool0"),("receiver","tool1")):
            evidence=hole["tools"][part]
            self.assertEqual(evidence["path"],path)
            self.assertEqual(evidence["subassembly"],"receiver")
            self.assertEqual(evidence["installed"],["plate","receiver"])
            self.assertEqual(bench["steps"][evidence["step"]-1]["paths"],[path])

        rows=guide._assembly(report,{c["id"]:c for c in report["checks"]+data["checks"]})
        packet=dict(assembly=rows,fasteners=hardware,sequence=seq,status="pending",
                    installation=dict(slots=[],gaps=[]),firmware={},
                    inventory=[dict(part=k,name=k,modeled=True,offset_mm=[0,0,0],rotation_deg=[0,0,0])
                               for k in world])
        steps=m6_assembly.plan(packet,report)["steps"]
        visits=[s for s in steps if s["kind"]=="tool"]
        self.assertEqual([(s["paths"][0],s["bench"]) for s in visits],
                         [("tool0","receiver"),("tool1","receiver"),("tool2",None)])
        out=[]
        guide._fit(out,packet,report)
        text="\n".join(out).split("### 几何检查清单")[0]
        for i,step in enumerate(steps,1):
            self.assertIn(f"{i}. **{step['title']}**",text)
        self.assertLess(text.index("机外操作 · receiver"),text.index("整体移入"))
        self.assertLess(text.index("整体移入"),text.index("**receiver（receiver）**"))

        # A shared insertion cannot suppress collisions with the bracket.
        for move in spec["insertions"][1:]:
            move["from"]=[0,0,-20]
        blocked=kin.review(self.stage,spec,world,cq)
        self.assertEqual({c["id"] for c in blocked["checks"] if c["status"]=="fail"},
                         {"motion/insert1","motion/insert2"})

    def test_annular_tool_does_not_erase_real_wall_intersection(self):
        self.bodies["stem"]=cq.Solid.makeCylinder(.18,2,(0,0,2))
        tool=self.spec["tools"][0]
        tool["against"].append("stem")
        def tool_result():
            return next(c["status"] for c in self.review()["checks"] if c["id"]=="motion/tool0")
        self.assertEqual(tool_result(),"fail")
        tool["inner_radius"]=.2
        self.assertEqual(tool_result(),"pass")
        self.bodies["stem"]=cq.Solid.makeCylinder(.22,2,(0,0,2))
        self.assertEqual(tool_result(),"fail")
        with self.assertRaisesRegex(ValueError,"内半径"):
            kin.normalize(dict(tools=[dict(tool,inner_radius=.4)]),[dict(id=k) for k in self.bodies])

    def test_working_position_clear_but_full_access_crosses_a_required_lid(self):
        tool=self.spec["tools"][0]
        tool["length"]=1  # z=2..3. The cover is farther away at z=6..7.
        data=self.review()
        path=next(p for p in data["sequence"]["paths"] if p["id"]=="tool0")
        self.assertEqual(path["sweep"]["working_overlap_mm3"],{})
        self.assertGreater(path["sweep"]["swept_overlap_mm3"]["lid"],.5)
        self.assertEqual(path["obstructed_by"],["lid"])
        self.assertNotIn("lid",next(s for s in data["sequence"]["steps"] if s["action"]=="tool")["installed"])
        tool["against"].append("lid")
        data=self.review()
        check=next(c for c in data["checks"] if c["id"]=="motion/tool0")
        self.assertEqual(check["status"],"fail")
        self.assertIn("沿轴插拔",check["detail"])
        self.assertIn("lid",check["detail"])

    def test_preinstall_nut_but_leave_a_second_tool_visit_until_after_mounting(self):
        def disk(r,z,h):
            return cq.Solid.makeCylinder(r,h,(0,0,z))
        self.bodies={"base":disk(4,-1,1),"lid":disk(4,10,1).cut(disk(.2,9,3)),
                     "button":disk(.15,6,6),"nut":disk(.8,8,2).cut(disk(.2,7,4))}
        def move(part,against,delta):
            return {"part":part,"against":against,"from":[0,0,delta]}
        moves=[move("button",["lid"],10),move("nut",["lid","button"],-12)]
        moves+=[move(k,["base"],15) for k in ("lid","button","nut")]
        tools=[dict(part="nut",against=["lid","button"],at=[0,0,8],axis=[0,0,-1],radius=.9,
                    inner_radius=.2,length=2),
               dict(part="nut",against=["lid","base"],at=[.8,0,9],axis=[1,0,0],radius=.2,length=2)]
        self.design["parts"]=[dict(id=k,name=k) for k in self.bodies]
        self.spec=self.design["motion"]=kin.normalize(dict(insertions=moves,tools=tools),self.design["parts"])
        data=self.review()
        seq=data["sequence"]
        self.assertEqual(seq["status"],"ordered")
        group=seq["subassemblies"][0]
        self.assertEqual(group["root"],"lid")
        self.assertEqual(group["local"],["insert0","insert1","tool0"])
        local=group["steps"][-1]
        self.assertEqual((local["action"],local["part"],local["installed"]),("tool","nut",["lid","button","nut"]))
        after=seq["steps"][-1]
        self.assertEqual((after["action"],after["part"],after["paths"]),("tool","nut",["tool1"]))
        self.assertEqual(set(after["installed"]),set(self.bodies))
        self.assertEqual(seq["steps"][-2]["part"],"lid")
        self.assertEqual(seq["paths"][-2]["obstructed_by"],["base"])
        report=dict(design=self.design,motion=data)
        evidence={row["path"]:row for _,row in m6_fasteners._receipt(self.stage,report)[1]}
        self.assertEqual(evidence["tool0"]["subassembly"],"lid")
        self.assertNotIn("base",evidence["tool0"]["installed"])
        self.assertIn("base",evidence["tool1"]["installed"])
        rows=guide._assembly(report,{c["id"]:c for c in data["checks"]})
        out=[]
        guide._fit(out,dict(installation=dict(slots=[],gaps=[]),status="pending",inventory=[
            dict(part=k,name=k,modeled=True,offset_mm=[0,0,0],rotation_deg=[0,0,0]) for k in self.bodies],
            firmware={},sequence=seq,assembly=rows),report)
        text="\n".join(out).split("### 几何检查清单")[0]
        self.assertLess(text.index("机外操作 · nut"),text.index("整体移入"))
        self.assertLess(text.index("整体移入"),text.index("**nut（nut）**"))
        self.assertEqual(text.count("预留直径"),2)
        from zhizao import m6_assembly
        packet=dict(sequence=seq,status="pending",assembly=rows,revision=4,inventory=[
            dict(part=k,name=k,modeled=True) for k in self.bodies])
        steps=m6_assembly.plan(packet,report)["steps"]
        self.assertEqual([step["kind"] for step in steps],
                         ["reference","place","place","tool","reference","place","tool"])
        self.assertEqual(steps[3]["bench"],"lid")
        self.assertEqual(steps[3]["tool"]["inner_radius"],.2)
        self.assertGreater(steps[3]["tool"]["withdrawal_mm"],0)
        self.assertNotIn("base",steps[3]["installed"])
        self.assertEqual(steps[4]["installed"],[])
        self.assertEqual(steps[5]["moving"],["button","lid","nut"])
        self.assertEqual(steps[5]["offset_mm"],[0,0,15])
        self.assertEqual(steps[-1]["part"],"nut")
        self.assertIsNone(steps[-1]["bench"])
        self.assertEqual(m6_assembly.plan(dict(packet,status="fail"),report),{})
        self.assertEqual(m6_assembly.plan(dict(packet,sequence=dict(status="fail")),report),{})
        with self.assertRaisesRegex(ValueError,"不匹配"):
            m6_assembly.plan(dict(packet,sequence=dict(seq,steps=seq["steps"][:-1])),report)
        # The same socket is impossible once the base is explicitly required.
        self.spec["tools"][0]["against"].append("base")
        data=self.review()
        self.assertIn("motion/tool0",[r["id"] for r in data["checks"] if r["status"]=="fail"])
        self.assertNotIn("tool0",data["sequence"]["subassemblies"][0]["local"])

    def test_diagonal_exit_remains_hollow_beyond_the_working_position(self):
        axis=(.6,0,-.8)
        path=dict(part="nut",at=[0,0,0],axis=axis,radius=.8,inner_radius=.3,length=1)
        self.bodies={"nut":cq.Solid.makeBox(1,1,1),
                     "stem":cq.Solid.makeCylinder(.2,1,(3,0,-4),axis),
                     "rim":cq.Solid.makeCylinder(.1,1,(3,.6,-4),axis)}
        bounds={k:s.BoundingBox() for k,s in self.bodies.items()}
        _,proof=kin._tool_sweep(path,self.bodies,bounds,cq)
        self.assertFalse(proof["working_overlap_mm3"])
        self.assertEqual(set(proof["swept_overlap_mm3"]),{"rim"})
        self.assertGreaterEqual(proof["withdrawal_mm"],6)

    def test_connection_text_is_validated_before_geometry(self):
        from zhizao import m1, m6_systems
        from unittest.mock import patch
        text="接线检查"*140
        self.assertEqual(m6_systems.connection_note(dict(connection=text)),text)
        with patch.object(m1.m1_geometry,"build",side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError,"systems.connection"):
                m1.simulate(None,{}, {},dict(systems=dict(connection=text*3)),self.stage)
        self.assertFalse((self.stage/"design.json").exists())

    def test_legacy_bill_must_match_every_line_of_the_verified_release(self):
        item=dict(part="drive",name="驱动器",quantity="1套",query="不应沿用",detail="含转轴",urls=["old"],
                  specified="旧型号",specs=[dict(basis="assumption",value="小型")])
        order=dict(revision=1,source_revision=0,items=[item])
        active=dict(integration=dict(layout=LAYOUT),project="demo",revision=1,base=0)
        workshop=dict(project="demo",revision=1,buy=guide._buy(dict(source_items=[item]),0))
        def check(bill,doc=workshop):
            work=dict(requests=[ASK],revision=1)
            integration.inherit(work,active,bill,workshop=doc)
            return work.get("source_items",[])
        clean=check(order)[0]
        self.assertEqual((clean["query"],clean["specified"],clean["urls"]),("驱动器","",[]))
        for change in (dict(quantity="2套"),dict(part="dc"),dict(name="其他"),dict(specs=[]),dict(detail="不含转轴")):
            self.assertFalse(check(dict(order,items=[dict(item,**change)])))
        self.assertFalse(check(order,dict(workshop,project="another")))
        self.assertFalse(check(order,dict(workshop,revision=2)))
        self.assertFalse(check(order,None))

    def test_kit_counts_and_omitted_electrolytic(self):
        design=proposal()
        layout=deepcopy(LAYOUT)
        layout["slots"].append(dict(part="axis",role="other",size=[5,5,5],mount="drive",
                                    access="沿轴装",included_with="drive"))
        work=dict(revision=0,requests=[ASK],layout=layout,source_items=[])
        report=dict(design=design,measurements=dict(parts={},pairs=[]),revision=1,project="demo",checks=[])
        row=dict(part="drive",quantity="1",name="舵机套装")
        for records in ([row,row],[dict(row,quantity="0套")],[row,dict(row,part="axis")]):
            work["source_items"]=records
            self.assertIn("唯一的主件",str(integration.review(work,report)["gaps"]))
        work["source_items"]=[row,dict(part="smoothing",name="电解电容",quantity="1")]
        gaps=str(integration.review(work,report)["gaps"])
        self.assertIn("smoothing",gaps)
        self.assertNotIn("唯一的主件",gaps)
