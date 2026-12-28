"""The model can describe a cable pass on a cover placed after the terminals."""
from copy import deepcopy
from unittest import TestCase

from zhizao import m6_assembly, m6_workshop


class WireOrder(TestCase):
    def fixture(self,instruction,version=5,via=True):
        names={"switch":"开关","branch":"分线件","door":"活动侧板"}
        items=[dict(part=k,operation=action) for k,action in zip(names,[
            "先将开关线穿过面板。推入开关。","预接各支线并安装端子。",instruction])]
        paths=[{"id":f"insert{i}","part":p,"from":[0,0,10]} for i,p in enumerate(names)]
        seq=dict(status="ordered",paths=paths,steps=[
            dict(part=p,action="place",paths=[f"insert{i}"],installed=list(names)[:i],before=[])
            for i,p in enumerate(names)])
        data=dict(assembly_guide_version=version,status="pending",sequence=seq,
                  installation=dict(slots=[],gaps=[]),firmware={},
                  inventory=[dict(part=k,name=v,modeled=True) for k,v in names.items()],
                  assembly=[dict(check="motion/"+p["id"],action="沿轴试装。",kind="insert",
                                 parts=[p["part"]],status="pass") for p in paths])
        wiring=dict(components={"supply":{}},wire_plan=dict(segments=[
            {"from":"supply.pos","to":"branch","route":"via"}] if via else []))
        report=dict(design=dict(motion=dict(insertions=items)),
                    systems=dict(circuit=wiring,firmware=dict(signals=[["switch.NO","logic.in"]])))
        return data,report

    def test_feed_free_end_before_terminal_and_keep_later_dry_fit(self):
        data,report=self.fixture("先将电源散线端穿过侧板线孔并预留维修弯，扎带止拉；完成开盖试机后再合盖。")
        before=deepcopy((data,report))
        plan=m6_assembly.plan(data,report)
        self.assertEqual((data,report),before)
        prep,button,terminal,cover=plan["steps"]
        self.assertEqual(prep["overview"],["door"])
        self.assertEqual(prep["paths"],[])
        self.assertEqual(prep["kind"],"checkpoint")
        self.assertTrue(all(s["hold"] for s in (prep,terminal,cover)))
        self.assertIn("先将开关线穿过面板","".join(button["notes"]))
        self.assertIn("须已预穿",terminal["notes"][0])
        self.assertIn("复核已预穿",cover["notes"][0])
        data["walkthrough"]=plan
        out=[]
        m6_workshop._fit(out,data,report)
        guide="\n".join(out)
        self.assertEqual(guide.count("电源散线端穿过"),1)
        self.assertLess(guide.index("电源散线端穿过"),guide.index("预接各支线"))
        self.assertGreater(guide.index("完成开盖试机后再合盖"),guide.index("预接各支线"))

    def test_ready_made_plug_direct_wiring_and_legacy(self):
        for version in (3,4,5):
            data,report=self.fixture("将带插头的线缆穿过护套。",version,False)
            steps=m6_assembly.plan(data,report)["steps"]
            if version==5:
                self.assertEqual(len(steps),4)
                notes="".join(steps[0]["notes"])
                self.assertIn("核对插壳、卡扣和护套",notes)
                self.assertIn("勿剪线、退针或强拉",notes)
                self.assertIn("有散线端",notes)
                self.assertIn("带插头的线缆",notes)
                self.assertNotIn("设计动作 · ","".join(steps[-1]["notes"]))
            else:
                self.assertEqual(len(steps),3)
                self.assertIn("带插头的线缆","".join(steps[-1]["notes"]))

    def test_unrelated_or_mixed_instructions_are_not_moved(self):
        for text in ("断电后才能穿线并锁紧盖板。","开盖核对余量。","不可将线强行穿过面板。"):
            data,report=self.fixture(text)
            steps=m6_assembly.plan(data,report)["steps"]
            self.assertEqual(len(steps),3)
            self.assertIn(text,"".join(steps[-1]["notes"]))
        data,report=self.fixture("先将电缆穿过外壳。")
        report.pop("systems")
        steps=m6_assembly.plan(data,report)["steps"]
        self.assertEqual(len(steps),3)
        self.assertNotIn("接插件","".join(steps[0]["notes"]))
