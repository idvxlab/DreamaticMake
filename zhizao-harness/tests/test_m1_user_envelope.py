"""A larger reservation alone cannot satisfy a user's revised component size."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cadquery as cq

from zhizao import m1_completion, m1_integration as sync, m1_user_envelope as envelope
from test_integrated_build import proposal


ASK=("橘猫想换成带绝缘底座的兼容控制板，含接口的整个模块按长 62、宽 29、高 18 毫米设计，"
     "62×29 的平底要完整托住，排针朝上。保留原来的外观、招手动作和供电，"
     "家里只有普通工具和 3D 打印机，请离线把设计和试制资料一起改好。")
OLD=[52,21,14]
NEW=[62,29,18]


def fixture(text=ASK):
    design=proposal()
    slot=dict(part="cpu",role="controller",size=NEW,mount="base",access="排针朝上")
    work=dict(requests=[text],revision=2,project="bench",draft=design,offline=True,
              layout={"slots":[slot]},source_items=[dict(part="cpu",name="微控制板",
              specs=[dict(basis="design",value="板体51×21mm")],quantity="1")])
    parts={p["id"]:dict(size=OLD,local_size=OLD) for p in design["parts"]}
    report=dict(project="bench",revision=3,design=design,measurements=dict(parts=parts,pairs=[]))
    return work,report


def inspect(work,report,local=OLD,active=None):
    slot=work["layout"]["slots"][0]
    record=dict(slot,local_mm=local)
    gaps=[]
    envelope.check(work,report,active,slot,record,gaps)
    return record.get("user_envelope"),gaps


class UserEnvelope(TestCase):
    def test_real_revision_instruction_survives_bom_omission_and_demoting_to_guess(self):
        w,r=fixture()
        for specs in ([],[dict(basis="design",value="外形62×29×18mm")],[dict(basis="user",value="板体51×21mm")]):
            w["source_items"][0]["specs"]=specs
            pin,gaps=inspect(w,r)
            self.assertEqual(pin["status"],"mismatch")
            self.assertEqual(pin["local_mm"],NEW)
            self.assertEqual(pin["source_revision"],3)
            self.assertEqual(pin["request_sha256"],sha256(ASK.encode()).hexdigest())
            self.assertIn("52×21×14",gaps[0])
            self.assertEqual(sync.sizing(w),{})
        w["source_items"]=[]
        self.assertEqual(inspect(w,r)[0]["local_mm"],NEW)

    def test_old_readback_blocks_even_with_room_then_correct_step_clears(self):
        w,r=fixture()
        w["integration"]=sync.review(w,r)
        task=next(t for t in w["integration"]["design_tasks"] if t["id"]=="user_envelope/cpu")
        self.assertIn(task["summary"],sync.outstanding(w))
        self.assertEqual(task["parts"],["cpu"])
        self.assertEqual(sync.resize_targets(w),{"cpu":NEW})
        # A rotated assembly and larger reserve do not change local axes.
        with TemporaryDirectory() as folder:
            path=str(Path(folder)/"corrected.step")
            cq.exporters.export(cq.Workplane("XY").box(*NEW),path)
            box=cq.importers.importStep(path).val().BoundingBox()
        w["layout"]["slots"][0]["size"]=[31,70,20]
        r["measurements"]["parts"]["cpu"]=dict(size=[29,62,18],local_size=[box.xlen,box.ylen,box.zlen])
        w["integration"]=sync.review(w,r)
        row=w["integration"]["slots"][0]
        self.assertEqual(row["user_envelope"]["status"],"pass")
        self.assertNotIn(task["summary"],sync.outstanding(w))
        self.assertFalse(envelope.tasks([row]))
        self.assertEqual(sync.resize_targets(w),{})

    def test_never_promote_bom_guesses_partial_dimensions_limits_or_space(self):
        for text in ("只换颜色","控制板板体长62、宽29、高18毫米","控制板的底座62×29×18mm",
                     "控制板安装空间按62×29×18mm","先按控制板尺寸62×29×18mm",
                     "控制板整件尺寸不超过62×29×18mm","控制板至少62×29×18mm",
                     "控制板外形62×29×18mm以内","控制板外形62×29×18mm左右",
                     "控制板外形62×29×18mm为上限","控制板整件62×29×18mm作为参考",
                     "原来的控制板62×29×18mm，新的还不知道尺寸","安装空间按控制板尺寸62×29×18毫米",
                     "控制板外形62×29×18mm±1mm","暂定控制板外形62×29×18mm",
                     "实测控制板外形62×29×18mm","给控制板预留62×29×18mm",
                     "控制板外形62×29×18mm的安装空间","控制板有62×29毫米的平底",
                     "控制板保留，外壳尺寸62×29×18mm","驱动器尺寸为62×29×18mm",
                     "控制板整个模块按长62、宽29、高18设计","other_cpu尺寸62×29×18mm"):
            with self.subTest(text=text):
                w,r=fixture(text)
                w["source_items"][0]["specs"]=[dict(basis="user",value="整件外形62×29×18mm")]
                self.assertEqual(inspect(w,r),(None,[]))

    def test_generic_names_ids_and_units(self):
        for text in ("水泵外形6.2 × 2.9 × 1.8厘米","cpu 长度6.2cm，宽度29mm，高度18毫米",
                     "水泵尺寸为６２Ｘ２９Ｘ１８ｍｍ"):
            w,r=fixture(text)
            w["source_items"][0]["name"]="水泵"
            w["layout"]["slots"][0]["role"]="actuator"
            pin,gaps=inspect(w,r,NEW)
            self.assertEqual((pin["status"],gaps),("pass",[]))

    def test_ambiguous_role_is_not_a_binding_and_conflicts_are_reported(self):
        w,r=fixture()
        w["layout"]["slots"].append(dict(part="second",role="controller"))
        self.assertEqual(inspect(w,r),(None,[]))
        w,r=fixture("控制板整件62×29×18mm，控制板整件61×28×18mm")
        pin,gaps=inspect(w,r)
        self.assertIsNone(pin)
        self.assertIn("澄清",gaps[0])
        w,r=fixture()
        pin,gaps=inspect(w,r,None)
        self.assertEqual(pin["status"],"missing")
        self.assertIn("缺少",gaps[0])
        self.assertEqual(inspect(w,r,[62,None,18])[0]["status"],"missing")

    def test_replay_same_part_and_project_without_requiring_old_bom_label(self):
        w,r=fixture("水泵尺寸62×29×18mm")
        w["layout"]["slots"][0]["role"]="actuator"
        w["source_items"][0]["name"]="水泵"
        pin,_=inspect(w,r,NEW)
        r["requirements"]=[dict(revision=3,text=w["requests"][0])]
        r["integration"]=dict(project="bench",revision=3,slots=[dict(w["layout"]["slots"][0],user_envelope=pin)])
        w.update(revision=3,requests=["换颜色"],source_items=[])
        later=dict(r,revision=4)
        actual,_=inspect(w,later,active=r)
        self.assertEqual(actual["source_revision"],3)
        self.assertEqual(actual["status"],"mismatch")
        for stale in (dict(r,project="other"),dict(r,revision=2),dict(r,requirements=[])):
            self.assertEqual(inspect(w,later,active=stale),(None,[]))
        w["requests"]=["cpu整件改为52×21×14毫米"]
        self.assertEqual(inspect(w,later,active=r)[0]["status"],"pass")
        w["requests"]=["只换颜色"]
        w["layout"]["slots"][0]["part"]="drive"
        self.assertEqual(inspect(w,later,active=r),(None,[]))

    def test_scoped_repair_obeys_all_axes_and_fixed_asset(self):
        w,r=fixture()
        w["repair_scope"]=before=deepcopy(w["draft"])
        w["integration"]=sync.review(w,r)
        current=deepcopy(before)
        current["parts"][2]["code"]="result=cq.Workplane('XY').box(62,29,18)"
        m1_completion.protect_repair(before,current,resize=sync.resize_targets(w))
        sync.validate_resize(w,current,dict(parts={"cpu":{"local_size":NEW}}))
        with self.assertRaisesRegex(ValueError,"局部 XYZ"):
            sync.validate_resize(w,current,dict(parts={"cpu":{"local_size":[62,29,17]}}))
        before["parts"][2]["code"]="asset:immutable"
        with self.assertRaisesRegex(ValueError,"外部件"):
            m1_completion.protect_repair(before,current,resize=sync.resize_targets(w))

    def test_do_not_override_incompatible_evidence_or_reuse_stale_grant(self):
        w,r=fixture()
        w["integration"]=sync.review(w,r)
        with patch.object(sync,"sizing",return_value={"cpu":dict(dimensions={"length":dict(mm=60)})}):
            self.assertEqual(sync.resize_targets(w),{})
        with patch.object(sync,"sizing",return_value={"cpu":dict(dimensions={"length":dict(mm=62)})}):
            self.assertEqual(sync.resize_targets(w),{"cpu":NEW})
        for change in (dict(project="elsewhere"),dict(revision=1),dict(requests=["控制板外形改为58×29×18mm"])):
            self.assertEqual(sync.resize_targets(dict(w,**change)),{})
