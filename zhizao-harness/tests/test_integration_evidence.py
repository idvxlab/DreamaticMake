"""Version-bound package sizing, layout and mechanical repair regressions."""
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import m1, m1_completion, m1_integration as sync, m2_fit, m2_study
from zhizao.m1_store import Store
from test_integrated_build import LAYOUT, ASK, proposal


def sized():
    work={"revision":3,"requests":[ASK],"order_id":"job","draft":proposal()}
    sync.update(work,LAYOUT)
    item={"part":"cpu","name":"控制器","quantity":"1","query":"控制器","specs":[]}
    work["source_items"]=[item]
    stamp=datetime.now(timezone.utc).isoformat()
    binding=dict(binding=m2_study.binding(item),order="job",revision=3,screen="site")
    link="https://item.taobao.com/item.htm?id=7103"
    screen=dict(**binding,stage="screen",choices=[dict(url=link,title="微型板")],images=[],rejected=[])
    detail=dict(**binding,stage="detail",url=link,detail=dict(verdict="candidate",reason="核对机内安装",selected="小款",options=["小款"],fields=[],unknown=[],impact=[]))
    events=[dict(study=data,query="控制器",platform="Taobao",observed_at=stamp,
                 url=link,status="ok",version=key) for key,data in [("search",screen),("product",detail)]]
    study=m2_study.project(events,item,3,"job")
    ctx={"interface":dict(kind="operator",version="pin1",source="操作者实测",
         facts=dict(variant="小款",product_url=link,length_mm=6.5)), "requirements":[]}
    m2_fit.review(study,ctx)
    work["sourcing"]={"part:cpu":dict(study=m2_study.compact(study))}
    work["integration"]={"slots":[dict(part="cpu",local_mm=[5,5,4])]}
    return work


class Evidence(unittest.TestCase):
    def test_pre_scope_choice_cannot_resize_a_part_even_without_pin_collection(self):
        w=sized()
        study=w["sourcing"]["part:cpu"]["study"]
        self.assertIn("cpu",sync.sizing(w))
        study["review"]["choice_basis"]=m2_fit.digest(["installed-parts-v2",study["order"],
            m2_fit.proof_key(study),[c["detail"]["selected"] for c in study["choices"]]])
        self.assertNotIn("cpu",sync.sizing(w))

    def test_supplemental_evidence_expires_even_without_fitted_dimensions(self):
        w=sized()
        w["decision_pins"]={}
        self.assertFalse(sync.sizing(w))
        study=w["sourcing"]["part:cpu"]["study"]
        study["verified"]=True
        expected=sync.snapshot(w)
        for field,value in (("stage","historical"),("verified",False),("version","another")):
            with self.subTest(field=field),patch.dict(study,{field:value}):
                self.assertNotEqual(sync.snapshot(w),expected)
        detail=study["choices"][0]["detail"]
        for field,value in (("selected","另一款"),("version","another"),("observed_at","2000-01-01T00:00:00+00:00")):
            with self.subTest(field=field),patch.dict(detail,{field:value}):
                self.assertNotEqual(sync.snapshot(w),expected)
        with patch.dict(detail,price="¥10"):
            self.assertEqual(sync.snapshot(w),expected)

    def test_local_pinned_dimensions_and_withdrawal_follow_their_mounts(self):
        w=sized()
        pin=dict(kind="operator",version="r2",binding="local",scope="当前实物",
                 source="操作者实测",facts=dict(size_x_cm=.65,height_mm=4))
        w["decision_pins"]=dict(cpu=pin)
        self.assertEqual(sync.resize_targets(w),{"cpu":[6.5,5,4]})
        ref=sync.sizing(w)["cpu"]
        self.assertEqual(ref["status"],"measured")
        self.assertEqual(ref["dimensions"]["length"]["mm"],6.5)
        active=dict(integration=dict(layout=LAYOUT,slots=[dict(part="cpu",reference=ref,local_mm=[5,5,4])]),
                    design=dict(mates=[dict(a="cpu",b="cover")]))
        next_work=dict(requests=["保留壳体"],revision=4,decision_pins={})
        sync.inherit(next_work,active,None)
        changed=sync.recheck(next_work)["cpu"]
        self.assertEqual(changed["parts"],["base","cover","cpu"])
        self.assertEqual(changed["before"],ref)
        self.assertIsNone(changed["after"])
        self.assertFalse(sync.context(next_work)["current"])
        pin["facts"]["length_mm"]=6.1
        self.assertNotIn("length",sync.sizing(w)["cpu"]["dimensions"])
        for field in ("model","variant","product_url"):
            pin["facts"][field]="x"
            self.assertFalse(sync.sizing(w))
            del pin["facts"][field]
        pin["source"]="假设外包络，待实测"
        self.assertFalse(sync.sizing(w))

    def test_no_detached_market_evidence_or_old_planner_rows(self):
        from zhizao import m2_sourcing
        w=sized()
        self.assertTrue(sync.sizing(w))
        w["decision_pins"]={}
        self.assertFalse(sync.sizing(w))
        item=w["source_items"][0]
        old=w["sourcing"]["part:cpu"]
        old.update(item)
        w["sourcing"]["line:1"]=dict(old)
        self.assertEqual(list(m2_sourcing.current_rows(w)),["part:cpu"])
        w["order_id"]="different"
        self.assertFalse(m2_sourcing.current_rows(w))
        w["order_id"]="job"
        item["query"]="另一尺寸"
        self.assertFalse(m2_sourcing.current_rows(w))
        self.assertEqual(len(w["sourcing"]),2)

    def test_design_revision_keeps_trigger_and_channel_but_not_verified_links(self):
        from zhizao import m2_sourcing
        items=[dict(name="按钮",part="push",query="按钮",urls=["old"],quantity="1",specs=[],specified="")]
        active={"integration":dict(layout=LAYOUT,offline=True,expected_cycles=3,bill_hash=sync._bill_hash(items)),
                "requirements":[{"text":ASK+"，以后只在淘宝买"}],"design":proposal()}
        w=dict(revision=1,requests=["把外壳加高一点"])
        sync.inherit(w,active,dict(items=items,revision=1))
        self.assertTrue(w["offline"])
        self.assertEqual(w["source_items"][0]["urls"],[])
        self.assertEqual(m2_sourcing.channels(w),["Taobao"])
        self.assertEqual(sync.expected_cycles(w),3)
        w["requests"].append("去京东选型，改成挥五次")
        self.assertEqual(m2_sourcing.channels(w),["JD"])
        self.assertEqual(sync.expected_cycles(w),5)
        other=dict(revision=1,requests=["外壳改薄"])
        sync.inherit(other,active,dict(items=[dict(items[0],quantity="2")],revision=1))
        self.assertNotIn("source_items",other)

    def test_checked_revision_reports_final_repair_without_forging_a_physical_pass(self):
        w=sized()
        sync.observe(w,dict(checks=[dict(id="shaft",status="fail")],integration=dict(gaps=[])))
        w["draft"]["parts"][1]["offset"]=[22,0,3]
        old=deepcopy(w["layout_history"])
        report=dict(design=w["draft"],measurements=dict(parts={},pairs=[]),revision=4,
                    project="sample",checks=[dict(id="shaft",status="pass")])
        final=sync.review(w,report)
        self.assertEqual(final["decisions"][-1]["resolved"],["shaft"])
        self.assertEqual(final["decisions"][-1]["changed_parts"],["drive"])
        self.assertEqual(final["physical"],"pending")
        self.assertEqual(w["layout_history"],old)

    def test_projected_observation_supplies_axes_only_for_correct_order(self):
        w=sized()
        self.assertEqual(sync.resize_targets(w),{"cpu":[6.5,5,4]})
        self.assertEqual(sync.recheck(w)["cpu"]["parts"],["base","cpu"])
        w["integration"].update(input_digest=sync.snapshot(w),gaps=[])
        self.assertEqual(sync.outstanding(w),[])
        choice=w["sourcing"]["part:cpu"]["study"]["choices"][0]
        original=choice["detail"]["observed_at"]
        choice["detail"]["observed_at"]=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
        self.assertFalse(sync.sizing(w))
        self.assertTrue(sync.outstanding(w))
        choice["detail"]["observed_at"]=original
        for field,value in [("order_id","other"),("revision",4)]:
            self.assertFalse(sync.sizing({**w,field:value}))
        w["sourcing"]["part:cpu"]["study"]["choices"].append(deepcopy(choice))
        self.assertFalse(sync.sizing(w))

    def test_merchant_alone_or_conflict_is_not_evidence(self):
        seller=dict(key="width",value=5,unit="mm",source="商品声明",authoritative=False)
        self.assertEqual(m2_fit._sizes([seller]),{})
        measured=dict(seller,value=6,source="实测",authoritative=True)
        self.assertEqual(m2_fit._sizes([seller,measured]),{})
        self.assertEqual(m2_fit._sizes([measured])["width"]["mm"],6)

    def test_only_affected_axis_can_change(self):
        w=sized()
        original=w["repair_scope"]=deepcopy(w["draft"])
        new=deepcopy(original)
        new["parts"][2]["code"]="result=cq.Workplane('XY').box(6.5,5,4)"
        with self.assertRaisesRegex(ValueError,"外部件"):
            m1_completion.protect_repair(original,new)
        m1_completion.protect_repair(original,new,resize=sync.resize_targets(w))
        measured={"parts":{"cpu":{"local_size":[6.5,5,4]}}}
        sync.validate_resize(w,new,measured)
        measured["parts"]["cpu"]["local_size"][2]=2
        with self.assertRaisesRegex(ValueError,"局部 XYZ"):
            sync.validate_resize(w,new,measured)
        original["parts"][2]["code"]="asset:reference"
        with self.assertRaisesRegex(ValueError,"外部件"):
            m1_completion.protect_repair(original,new,resize=sync.resize_targets(w))

    def test_resolved_means_actually_passed(self):
        w=sized()
        def record(*pairs):
            sync.observe(w,dict(integration=dict(gaps=[]),checks=[dict(id=k,status=v) for k,v in pairs]))
        record(("mount","fail"),("wire","fail"))
        sync.observe(w,{"error":"kernel failed"})
        record(("mount","pass"),("wire","pending"))
        self.assertEqual(w["layout_history"][-1]["resolved"],["mount"])

    def test_duplicate_kits_are_flagged_and_self_bundles_are_invalid(self):
        w=sized()
        bad=deepcopy(LAYOUT)
        bad["slots"][1]["included_with"]="drive"
        with self.assertRaises(ValueError):
            sync.normalize(bad)
        w["layout"]["slots"][1]["included_with"]="cpu"
        w["source_items"].append(dict(part="push",name="按钮"))
        parts={p["id"]:dict(size=[4,4,4],local_size=[4,4,4]) for p in w["draft"]["parts"]}
        report=dict(design=w["draft"],measurements=dict(parts=parts,pairs=[]),revision=4,project="sample")
        info=sync.review(w,report)
        self.assertFalse(any("清单需" in g or "随附件" in g for g in info["gaps"]))
        self.assertTrue(any("套餐" in g for g in info["risks"]))
        w["source_items"].append(dict(part="drive",name="驱动"))
        self.assertTrue(any("重复采购" in g for g in sync.review(w,report)["gaps"]))

    def test_windows_busy_archive_retries_only_sharing_violations(self):
        with TemporaryDirectory() as t:
            store=Store(Path(t)/"busy")
            with store.lock():
                stage=store.stage()
            error=PermissionError("in use")
            error.winerror=32
            with patch.object(Path,"rename",side_effect=[error,Path("ok")]) as rename,patch("zhizao.m1_store.sleep"):
                self.assertEqual(store.archive(stage),Path("ok"))
                self.assertEqual(rename.call_count,2)
            with patch.object(Path,"rename",side_effect=PermissionError("denied")):
                with self.assertRaises(PermissionError):
                    store.archive(stage)

    def test_final_comment_cannot_replace_checked_parts(self):
        with TemporaryDirectory() as t:
            d=proposal()
            d["parts"][2].update(rotation=[0,90,0],offset=[-20,0,4])
            base=Path(t)/"trial"
            bill=[dict(name=k,part=k,detail="已核清单",quantity="1",specs=[],specified="",urls=[]) for k in ("drive","push","cpu")]
            actions=iter([dict(action="source",message="准备",layout=d["layout"],purchases=bill),d,
                dict(action="publish",message="报告",purchases=[dict(bill[0],quantity="10",detail="复述")])])
            result=m1.execute(base,"ask",ASK,planner=lambda c:(next(actions),{}))
            self.assertEqual(result["status"],"published",result["message"])
            self.assertEqual(result["metrics"]["builds"],1)
            row=result["integration"]["slots"][0]
            self.assertEqual(row["local_mm"],[5,5,4])
            self.assertEqual(row["step_mm"],[4,5,5])
            self.assertEqual(result["workshop"]["counts"]["buy"],3)
