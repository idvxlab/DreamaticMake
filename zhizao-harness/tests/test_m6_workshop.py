"""Revision-bound user instructions, independent of any live marketplace or account."""
from copy import deepcopy
from datetime import datetime,timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from zhizao import kinematics, m2_study, m6_control, m6_systems, m6_workshop
from zhizao.m6_types import file_hash


class Workshop(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.stage=Path(temp.name)
        (self.stage/"assembly.step").write_bytes(b"test snapshot")
        self.work=dict(revision=2,order_id="receipt2",source_items=[],sourcing={})
        self.design=dict(title="旋转指示器",parts=[
            dict(id="arm",name="摆杆",offset=[0,0,0]),dict(id="frame",name="固定座",offset=[2,0,5]),
            dict(id="act",name="舵机",offset=[1,2,3])],mates=[
            dict(kind="shaft_fit",axis="z",a="act",b="arm",count=1,diameter_a=3,diameter_b=3.2,value=0),
            dict(kind="hole_pattern",axis="x",a="frame",b="act",count=4,diameter_a=2,diameter_b=2.1,value=0)])
        self.report=dict(revision=3,base=2,project="dial",design=self.design,interfaces={},
            impact={"physical_review":[dict(revision=1,parts=["frame"],text="旧实测") ]},
            requirements=[dict(revision=3,text="外购预算120元，只在淘宝核对")],
            checks=[dict(id="mate/0/shaft_fit/act/arm",name="轴孔",status="pass",value=0,unit="mm",parts=["act","arm"])],
            measurements={"parts":{p["id"]:dict(size=[2.1,3.4,5.6]) for p in self.design["parts"]}})
        self.design["motion"]=kinematics.normalize(dict(period_s=3,samples=19,
            joints=[dict(parts=["arm"],kind="rotate",axis=[0,0,1],origin=[0,0,0],cycles=3,range=[-30,40])],
            insertions=[dict(part="act",against=["frame"],**{"from":[0,0,-14]})],
            tools=[dict(part="frame",against=["arm"],at=[8,9,10],axis=[0,1,0],radius=3,length=18)]),
            self.design["parts"])

    def build(self):
        summary=m6_workshop.apply(self.stage,self.report,self.work)
        self.assertEqual(summary,self.report["workshop"])
        self.assertEqual(summary["artifacts"],["workshop.md","workshop.json"])
        return (self.stage/"workshop.md").read_text(encoding="utf-8"),json.loads((self.stage/"workshop.json").read_bytes())

    def electronics(self,fail=False):
        self.design["systems"]=dict(components=[
            dict(part="ps",role="supply",name="外置电源",v=5,a=.1 if fail else 3,peak_a=4,terminals={"pos":"输出正"}),
            dict(part="ctrl",role="controller",name="控制器",v=5,a=.1,peak_a=.2,logic_v=3.3),
            dict(part="act",role="actuator",v=5,a=.5,peak_a=1,logic_v=3.3)],
            wires=[["ps.pos","act.pos"],["ps.neg","act.neg"],["ps.pos","ctrl.pos"],["ps.neg","ctrl.neg"]],
            reserve_pct=20,solder=False,control=dict(controller="ctrl",available_pins=[4,8],
                outputs=[dict(part="act",port="SIG",pin=4,kind="servo",period_ms=1000,low_us=1100,high_us=1800)],
                enable=dict(part="key",pin=8,port="NO",dry_contact=True,mode="once_low",cycles=3)))
        with patch.object(m6_control,"_compiler",side_effect=FileNotFoundError):
            m6_systems.apply(self.stage,self.report)

    def order(self):
        item=dict(name="开关",part="key",line=0,query="开关",quantity="1 件",detail="",
                  specs=[dict(basis="design",value="常开")],specified="",urls=["https://invalid.local/a"])
        self.work["source_items"]=[item]
        study=dict(order="receipt2",revision=2,binding=m2_study.binding(item),stage="read",
                   verified=True,review=dict(status="verified"),
                   choices=[dict(review=dict(status="verified",checks=[dict(label="常开",status="pass",source="实测")]),
                   url="https://invalid.local/detail",detail=dict(version="e"*64,selected="NO 预接线",
                   observed_at=datetime.now(timezone.utc).isoformat()))])
        self.work["sourcing"]={"part:key":{"study":study,"attempts":[{"platform":"Taobao"}]}}
        return study

    def test_concrete_fit_instructions_and_no_physical_pass(self):
        text,data=self.build()
        self.assertEqual(data["assembly_sha256"],file_hash(self.stage/"assembly.step"))
        self.assertEqual([row["status"] for row in data["assembly"]],["pending","pass","pending","pending"])
        for line in ("偏移（0, 0, -14）","沿 Z 轴试配 1 组","轴径 3 mm、孔径 3.2 mm","全部 4 对孔",
                     "预留直径 6 mm","另查 r001","未指定制作方式","r003","预算参考 120 元"):
            self.assertIn(line,text)
        self.assertEqual(data["status"],"pending")
        self.assertTrue(all(t["status"]=="untested" for t in data["tests"]))
        self.assertNotIn("旧实测",text)
        self.assertIsNone(data["budget"]["total_cny"])

    def test_user_plate_is_not_a_print_and_wires_match_generated_firmware(self):
        self.order()
        self.electronics()
        text,data=self.build()
        for line in ("短按一次，实测恰好 3 个完整周期","长按不能连续重触发","GPIO4 → act.SIG","1100 至 1800 μs",
                     "key.COM","ctrl.GND","key.NO","ctrl.GPIO8","ps.输出正","含余量的持续供电需求为 0.72 A",
                     "尚未通过编译检查","NO 预接线","免焊","断开所有电源","实物"):
            self.assertIn(line,text)
        self.assertIn("BURST = 3",(self.stage/"main.py").read_text(encoding="utf-8"))
        self.assertEqual([x["part"] for x in data["inventory"] if x["source"]=="buy"],["act","key","ps","ctrl"])
        self.assertFalse(any("invalid.local" in f.read_text(encoding="utf-8") for f in self.stage.glob("workshop.*")))
        self.assertEqual(data["buy"][0]["status"],"verified")
        # A verified technical description plus a Taobao attempt is not a domestic listing.
        self.assertEqual(data["buy"][0]["platforms"],[])
        self.assertEqual(data["buy"][0]["supply_status"],"unverified")
        self.assertIn("大陆平台同款待查",text)
        self.assertIsNone(data["buy"][0]["pack_count"])
        self.assertEqual(data["physical_status"],"untested")

    def test_blocked_power_path_cannot_give_running_directions(self):
        self.electronics(fail=True)
        text,data=self.build()
        self.assertEqual(data["status"],"fail")
        self.assertIn("暂缓采购、加工与通电",text)
        self.assertIn("控制程序未生成",text)
        self.assertNotIn("备份原程序",text)
        self.assertFalse((self.stage/"main.py").exists())

    def test_no_recommendation_across_receipts_or_variants(self):
        study=self.order()
        variants=[{"binding":"other"},{"order":"bad"},{"revision":1},{"stage":"historical"},{"verified":False}]
        for patch_ in variants:
            self.work["sourcing"]["part:key"]["study"]={**study,**patch_}
            text,data=self.build()
            self.assertNotIn("NO 预接线",text)
            self.assertEqual(data["buy"][0]["status"],"pending")
        self.work["sourcing"]["part:key"]["study"]=study
        study["choices"][0]["detail"]["stale"]=True
        self.assertNotIn("NO 预接线",self.build()[0])
        study["choices"][0]["detail"].update(stale=False,observed_at="2001-01-01T00:00:00+00:00")
        self.assertNotIn("NO 预接线",self.build()[0])

    def test_space_reservation_stays_separate_from_step_readback(self):
        self.report["integration"]=dict(revision=3,project="dial",gaps=["需要扩充预留高度"],
            slots=[dict(part="act",mount="frame",size=[20,11,13],step_mm=[18,10,15],access="从底部拆装")])
        text,data=self.build()
        self.assertIn("act → frame|20 × 11 × 13|18 × 10 × 15|从底部拆装",text)
        self.assertIn("需要扩充预留高度",text)
        self.assertEqual(data["status"],"fail")
        self.report["integration"]["project"]="another"
        with self.assertRaisesRegex(ValueError,"项目或版号"):
            self.build()

    def test_offline_release_uses_actual_step_slice_and_version_manifest(self):
        from zhizao.m1 import execute
        from zhizao.m1_store import Store
        folder=self.stage/"paddle"
        part=dict(id="bar",name="摆杆",color="#337788",offset=[0,0,0],
                  code="result = cq.Workplane('XY').box(36,10,4).faces('>Z').workplane().hole(3)")
        actions=iter([dict(action="build",message="构建试件",title="摆杆试件",parts=[part],
                           systems=dict(prints=[dict(part="bar",material="PLA",up="-X")]),
                           rules=[],pending=[],assumptions=[]),dict(action="publish",message="完成")])
        result=execute(folder,"ask","离线生成一个试件",planner=lambda ctx:(next(actions),{}))
        self.assertEqual(result["status"],"published",result["message"])
        release=folder/result["active"]
        doc=json.loads((release/"workshop.json").read_bytes())
        guide=(release/"workshop.md").read_text(encoding="utf-8")
        self.assertIn("r001",guide)
        self.assertIn("print/bar/print.stl",guide)
        self.assertEqual(doc["assembly_sha256"],file_hash(release/"assembly.step"))
        printed=doc["inventory"][0]["print"]
        self.assertEqual(printed["stl_sha256"],file_hash(release/printed["print_stl"]))
        model=json.loads((release/"engineering.json").read_bytes())
        self.assertEqual(model["workshop"]["counts"]["print"],1)
        store=Store(folder)
        self.assertTrue(store.verify(store.read())["ok"])
        (release/"workshop.md").write_text("changed",encoding="utf-8")
        self.assertFalse(store.verify(store.read())["ok"])

    def test_printed_grid_provenance_and_estimates(self):
        self.report["systems"]={"revision":3,"prints":{"frame":dict(print_stl="print/frame/print.stl",
            source_sha256="abc",stl_sha256="def",material="PETG",up="-X",slice_status="pass",support_layers=13,
            estimates=dict(filament_g=12.3,duration="43m"),process=dict(layer_height=.2,nozzle_diameter=.4,
            fill_density="20%",perimeters=3))}}
        text,data=self.build()
        self.assertEqual(data["inventory"][1]["print"]["stl_sha256"],"def")
        self.assertIn("print/frame/print.stl",text)
        self.assertIn("12.3 g，43m",text)
        self.assertIn("无需再次旋转",text)
        self.assertIn("有 13 层支撑",text)
        self.assertIn("PETG，-X",text)
        self.report["systems"]["revision"]=2
        with self.assertRaisesRegex(ValueError,"版号不一致"):
            self.build()

    def test_untrusted_markdown_or_urls_not_activated(self):
        self.design.update(title="</table> # ![坏链](https://invalid.local/demo)",assumptions=["拒绝|<img />"])
        original=deepcopy(self.design)
        text,data=self.build()
        self.assertNotIn("https://",text)
        self.assertNotIn("<img",text)
        self.assertNotIn("</table>",text)
        self.assertEqual(self.design,original)

    def test_receipt_rows_follow_source_not_freeform_decision(self):
        self.order()
        self.work["purchase_items"]=[dict(name="未查同名件",part="key",quantity="6")]
        self.work["source_items"].insert(0,dict(part="",query="附件",name="附件",quantity="2 包"))
        text,data=self.build()
        self.assertEqual([r["line"] for r in data["buy"]],[1,2])
        self.assertEqual(data["buy"][0]["status"],"pending")
        self.assertEqual(data["buy"][1]["status"],"verified")
        self.assertNotIn("未查同名件",text)
        self.assertEqual(data["buy"][0]["needed"],"2 包")
        self.assertIsNone(data["buy"][0]["pack_count"])
