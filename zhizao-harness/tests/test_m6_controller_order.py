"""Controller access must precede any irreversible installation instruction."""
from copy import deepcopy
from unittest import TestCase

from zhizao import m6_assembly, m6_workshop


class ControllerOrder(TestCase):
    def fixture(self):
        parts=["logic","terminal","cover"]
        insertions=[dict(part=p,operation=op) for p,op in zip(parts,[
            "斜面朝下，从检修孔送入后扣紧一次性卡环。","装上插座。","先将线缆穿过盖板线孔。试配盖板。"])]
        tools=[dict(part="logic",at=[0,1,2],axis=[1,0,0],radius=3,length=9,
                    operation="核实侧向工具空间。")]
        paths=[{"id":f"insert{i}","part":p,"from":[0,0,4]} for i,p in enumerate(parts)]
        paths.append(dict(id="tool0",part="logic"))
        steps=[dict(part=p,action="place",paths=[f"insert{i}"],installed=parts[:i],before=[])
               for i,p in enumerate(parts)]
        steps.insert(2,dict(part="logic",action="tool",paths=["tool0"],installed=parts[:2],before=["cover"]))
        data=dict(assembly_guide_version=6,status="pending",revision=8,assembly_sha256="receipt",
                  sequence=dict(status="ordered",paths=paths,steps=steps),
                  inventory=[dict(part=p,name=p,modeled=True) for p in parts],
                  installation=dict(slots=[],gaps=[]),firmware=dict(controller="logic"),
                  assembly=[dict(check="motion/"+p["id"],action="核对操作路径。",status="pass",
                                 parts=[p["part"]],kind="tool" if p["id"]=="tool0" else "insert") for p in paths])
        report=dict(design=dict(motion=dict(insertions=insertions,tools=tools)),
                    systems=dict(firmware=data["firmware"],circuit=dict(components={"logic":{}})))
        return data,report

    def test_postpone_whole_method_until_after_access_with_original_path_and_number(self):
        data,report=self.fixture()
        before=deepcopy((data,report))
        plan=m6_assembly.plan(data,report)
        self.assertEqual((data,report),before)
        prep,board,terminal,tool,gate,cover=plan["steps"]
        self.assertEqual([s["paths"] for s in plan["steps"]],
                         [[],["insert0"],["insert1"],["tool0"],[],["insert2"]])
        self.assertIn("断电预穿",prep["title"])
        self.assertIn("本步只试放","".join(board["notes"]))
        self.assertNotIn("一次性卡环","".join(board["notes"]))
        self.assertEqual(tool["before"],["cover"])
        self.assertEqual(gate["kind"],"checkpoint")
        self.assertTrue(all(s.get("hold") for s in (board,tool,gate)))
        self.assertEqual(gate["focus"],["logic"])
        self.assertEqual(gate["installed"],["logic","terminal"])
        self.assertFalse(gate["moving"])
        self.assertIn("按第 2 步","".join(gate["notes"]))
        self.assertIn("不可在当前状态强行取出","".join(gate["notes"]))
        data["walkthrough"]=plan
        out=[]
        m6_workshop._fit(out,data,report)
        guide="\n".join(out)
        self.assertEqual(guide.count("斜面朝下，从检修孔送入后扣紧一次性卡环。"),1)
        self.assertLess(guide.index("核实侧向工具空间"),guide.index("一次性卡环"))
        self.assertLess(guide.index("一次性卡环"),guide.index("试配盖板"))
        self.assertLess(guide.index("实际下载线"),guide.index("一次性卡环"))

    def test_does_not_invent_an_entry_or_a_controller_on_an_unrelated_project(self):
        data,report=self.fixture()
        data["sequence"]["steps"][0]["entry"]=dict(status="pending")
        steps=m6_assembly.plan(data,report)["steps"]
        self.assertIn("暂停试放","".join(steps[1]["notes"]))
        self.assertNotIn("offset_mm",steps[1])
        self.assertNotIn("本步只试放","".join(steps[1]["notes"]))
        report["systems"].pop("firmware")
        steps=m6_assembly.plan(data,report)["steps"]
        self.assertFalse(any("正式固定前" in s["title"] for s in steps))
        self.assertIn("一次性卡环","".join(steps[1]["notes"]))

    def test_legacy_walkthrough_and_no_tool_case(self):
        data,report=self.fixture()
        data["assembly_guide_version"]=5
        old=m6_assembly.plan(data,report)["steps"]
        self.assertEqual(len(old),5)
        self.assertIn("暂不固定控制板","".join(old[1]["notes"]))
        self.assertIn("一次性卡环","".join(old[1]["notes"]))
        data["assembly_guide_version"]=6
        data["sequence"]["steps"].pop(2)
        data["sequence"]["paths"].pop()
        report["design"]["motion"]["tools"]=[]
        steps=m6_assembly.plan(data,report)["steps"]
        self.assertEqual(steps[2]["kind"],"checkpoint")
        self.assertEqual(steps[2]["installed"],["logic"])
        self.assertEqual(steps[3]["part"],"terminal")

    def test_commissioning_can_be_later_than_the_last_tool(self):
        steps=[dict(kind="place",moving=["carrier","logic"],part="carrier",installed=["base"],
                    bench=None,paths=["insert2","insert3"],notes=[],offset_mm=[3,0,0]),
               dict(kind="checkpoint",moving=[],installed=["base","carrier","logic"],focus=["logic"],
                    bench=None,schedule=[["main.py","隔离","断开"]],notes=[])]
        m6_assembly._controller_order(steps,"logic",dict(insert2="整体移入。",insert3="固定卡环。"))
        self.assertTrue(steps[1]["schedule"])
        self.assertIn("正式固定前",steps[2]["title"])
        self.assertIn("整体移入。","".join(steps[2]["notes"]))
        self.assertIn("固定卡环。","".join(steps[2]["notes"]))
        self.assertEqual(steps[2]["installed"],["base","carrier","logic"])
