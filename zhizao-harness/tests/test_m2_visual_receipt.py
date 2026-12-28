"""Exercise the project boundary with a local public table and scripted decisions."""
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from test_m2_visible_section import TABLE, GRID
from test_m2_visual_agent import choice
from test_supervised_visual import live, screen
from zhizao import m1, m2_leads, m2_order, m2_purchase, m2_visual_receipt as receipt
from zhizao.m1_rules import digest
from zhizao.m2_visual_agent import VisualTask


class Candidate(TestCase):
    def setUp(self):
        td=TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.store=m1.Store(Path(td.name)/"fixture")
        state=self.store.read()
        self.item=dict(name="微型舵机",part="drive",quantity="1 件",detail="位置控制",specified="",urls=[],
                       query="微型舵机 5V",specs=[dict(value="工作电压 5V",basis="design")])
        self.order=dict(revision=0,source_revision=0,batch="b"*32,items=[self.item],platforms=["JD"],entry=0,
                        notes=[],receipts=[])
        state["purchase"]=self.order
        self.store.save(state)
        self.enterContext(patch.object(live,"log"))
        self.path=self.store.meta/"visual-candidates/1.json"

    def sheet(self,state=None):
        return m2_purchase.view(self.store,state or self.store.read(),{})[1]

    def start(self,*,store=None,source=None,variant="180°",table=None):
        store=store or self.store
        if table is None:
            table=TABLE
        task=VisualTask.from_purchase(store,revision=0,sheet_id=self.sheet()["id"],environment="JD",retain=True,
                  limit=1,decide=lambda *_:(choice("read_section",variant=variant),{}),
                  **(source or {"part":"drive"}))
        sink=receipt.Pending(store,task)
        review=live.Review(task,timeout=2)
        self.addCleanup(review.cancel)
        worker=Thread(target=review.run,daemon=True)
        worker.start()
        command=review.accept(dict(screen(0),table=deepcopy(table)))
        self.assertEqual(command["status"],"proposal")
        response=review.accept(dict(serial=command["serial"],version=command["command"]["version"],
                                    result="applied",table=deepcopy(table)))
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(response["status"],"candidate")
        return sink,review

    def saved(self):
        sink,review=self.start()
        self.assertTrue(sink.commit(review))
        return self.sheet()["items"][0]["visual_review"]

    def test_numbered_grid_survives_only_as_a_short_lived_separate_excerpt(self):
        original=self.store.path.read_bytes()
        sink,review=self.start(variant="商品详情",table=GRID)
        self.assertTrue(sink.commit(review))
        self.assertTrue(sink.excerpt)
        self.assertFalse(self.path.exists())
        with patch("zhizao.m2_visual_catalog.enrich",side_effect=AssertionError("catalog")), \
             patch("zhizao.m2_fit._operator",side_effect=AssertionError("operator")), \
             patch("zhizao.m2_visual_assessment.assess",side_effect=AssertionError("assessment")):
            row=self.sheet()["items"][0]
        self.assertEqual(row["visual_excerpt"]["status"],"excerpt")
        self.assertNotIn("visual_review",row)
        self.assertNotIn("review",row["visual_excerpt"])
        self.assertEqual(row["visual_excerpt"]["quotes"],GRID["sections"][0]["lines"])
        with patch.object(receipt,"_now",return_value=receipt._now()+timedelta(minutes=16)):
            row=self.sheet()["items"][0]
            self.assertFalse(set(row)&{"visual_excerpt","visual_review","visual_history","visual_refresh_due"})
        self.assertEqual(self.store.path.read_bytes(),original)

    def test_grid_never_replaces_a_candidate_or_its_catalog_link(self):
        candidate=self.saved()
        before=self.path.read_bytes()
        sink,review=self.start(variant="商品详情",table=GRID)
        self.assertTrue(sink.commit(review))
        self.assertEqual(before,self.path.read_bytes())
        item=self.sheet()["items"][0]
        self.assertEqual(item["visual_review"],candidate)
        self.assertNotEqual(item["visual_excerpt"]["version"],candidate["version"])
        other=self.path.with_name("1.excerpt.json")
        other.write_bytes(b"{}")
        item=self.sheet()["items"][0]
        self.assertEqual(item["visual_review"],candidate)
        self.assertNotIn("visual_excerpt",item)

    def test_grid_rejects_changed_witnesses_conflicting_captures_and_wrong_file(self):
        a,review=self.start(variant="商品详情",table=GRID)
        b,later=self.start(variant="商品详情",table=GRID)
        self.assertTrue(a.commit(review))
        self.assertFalse(b.commit(later))
        c,wrong=self.start(variant="商品详情",table=GRID)
        wrong.checked_table["item_number"]="2"
        self.assertFalse(c.commit(wrong))
        raw=self.path.with_name("1.excerpt.json").read_bytes()
        self.path.write_bytes(raw)
        row=self.sheet()["items"][0]
        self.assertNotIn("visual_review",row)
        self.assertIn("visual_excerpt",row)
        with patch.object(receipt,"_now",return_value=receipt._now()+timedelta(minutes=17)):
            row=self.sheet()["items"][0]
            self.assertNotIn("visual_refresh_due",row)
            self.assertNotIn("visual_history",row)

    def test_only_a_replayed_single_section_may_produce_an_unverified_candidate(self):
        code="XT-071"
        lines=["型号："+code,"工作电压：4.8V~6V"]
        table=dict(title="位置舵机 "+code,link=TABLE["link"],single="model",options=[code],
                   selected=code,sections=[dict(heading=code,lines=lines)])
        original=self.store.path.read_bytes()
        sink,review=self.start(variant=code,table=table)
        review.checked_table["single"]="selected"
        self.assertFalse(sink.commit(review))
        self.assertFalse(self.path.exists())
        sink,review=self.start(variant=code,table=table)
        self.assertTrue(sink.commit(review))
        row=self.sheet()["items"][0]["visual_review"]
        self.assertEqual(row["variant"],code)
        self.assertEqual(row["quotes"],lines)
        self.assertEqual(row["review"]["status"],"blocked")
        self.assertEqual(original,self.store.path.read_bytes())
        saved=json.loads(self.path.read_bytes())
        self.assertEqual(saved["table"]["single"],"model")
        del saved["table"]["single"]
        saved["table_digest"]=digest(saved["table"])
        saved["version"]=digest({k:v for k,v in saved.items() if k!="version"})
        with self.assertRaises(ValueError):
            receipt._claims(saved)

    def test_retain_does_not_mint_a_search_receipt_or_promote_an_interface(self):
        before=self.sheet()
        state=self.store.path.read_bytes()
        sink,review=self.start()
        self.assertEqual(self.sheet(),before)
        self.assertTrue(sink.commit(review))
        self.assertFalse(sink.commit(review))
        self.assertEqual(state,self.store.path.read_bytes())
        after=self.sheet()
        row=after["items"][0]
        visual=row.pop("visual_review")
        self.assertEqual(visual["review"]["status"],"blocked")
        self.assertTrue(visual["retained"])
        self.assertEqual(visual["version"],sink.version)
        self.assertEqual(visual["link"],TABLE["link"])
        self.assertEqual(visual["variant"],TABLE["selected"])
        self.assertEqual(visual["quotes"],TABLE["sections"][0]["lines"])
        self.assertNotIn("22.6*12.2",json.dumps(visual))
        self.assertNotIn("dimensions",visual["review"])
        self.assertEqual(after.pop("next_expiry"),visual["expires_at"])
        self.assertEqual(after,before)
        self.assertEqual(self.store.read()["purchase"]["receipts"],[])
        self.assertNotIn("png",self.path.read_text(encoding="utf8"))
        self.assertNotIn("study",row)
        self.assertNotIn("sku",visual)

    def test_planner_gets_only_bound_hard_gaps_and_conflicts(self):
        state=self.store.read()
        item=state["purchase"]["items"][0]
        item.update(specs=[dict(value="工作电压 3.3V",basis="user")],query="微型舵机 3.3V")
        self.store.save(state)
        v=self.saved()
        self.assertEqual(v["review"]["status"],"mismatch")
        work=dict(revision=0,order_id=m2_order.identity(self.order),source_items=[deepcopy(item)])
        hints=receipt.guidance(self.store,state,{},work)
        self.assertEqual(hints[0]["conflicts"],["工作电压=3.3 V"])
        self.assertNotIn("DF9GMS",str(hints))
        self.assertNotIn("item.jd.com",str(hints))
        self.assertNotIn("参数",str(hints))
        work["source_items"][0]["quantity"]="20"
        self.assertEqual(receipt.guidance(self.store,state,{},work),[])

    def test_saved_sheet_to_planner_and_purchase_report_only_until_expiry(self):
        from test_m2_sheet_fit import sample
        state=self.store.read()
        row=dict(self.item,**sample()[0])
        row.update(part="",query="绝缘泡棉胶片 厚1mm")
        order=state["purchase"]
        order["items"]=[row]
        self.store.save(state)
        original=self.store.path.read_bytes()
        options=["标准款","小款"]
        table=dict(link="https://item.jd.com/2024.html",title="绝缘泡棉胶片 标准款",selected=options[0],
            options=options,sections=[dict(heading=o,lines=["单片尺寸："+size,"厚度：1mm"])
                for o,size in zip(options,["100×100mm","50×25mm"])])
        sink,review=self.start(source=dict(row_index=0),variant=options[0],table=table)
        self.assertTrue(sink.commit(review))
        work=dict(revision=0,order_id=m2_order.identity(order),source_items=[deepcopy(row)])
        def guidance():
            return receipt.guidance(self.store,state,{},work)
        hint=guidance()[0]
        self.assertEqual((hint["status"],hint["sheet_check"]["sets_per_sheet"]),("blocked",3))
        self.assertNotIn("标准款",str(hint))
        self.assertNotIn("item.jd.com",str(hint))
        companion=m1.view(self.store,state)["purchase_check"]["rows"][0]
        self.assertIn("零切缝",str(companion["issues"]))
        self.assertNotIn("selected",companion)
        self.assertNotIn("pack_count",companion)
        with patch.object(receipt,"_now",return_value=receipt._now()+timedelta(hours=1)):
            self.assertEqual(guidance(),[])
        self.assertEqual(self.store.path.read_bytes(),original)

    def test_sheet_yield_is_bounded_and_never_forwards_supplier_text_or_pack_count(self):
        sheet=dict(status="nominal_fit",design_status="matched",min_size_mm=[100,100],
                   required_thickness_mm=1,sets_per_sheet=3,pack_count=88,summary="不可信描述")
        review=dict(status="blocked",sheet_check=sheet)
        self.assertEqual(receipt._sheet_signal(review)["sheet_check"],
            dict(status="nominal_fit",design_status="matched",min_size_mm=[100,100],
                 required_thickness_mm=1,sets_per_sheet=3,zero_kerf=True,rotation_allowed=True))
        self.assertEqual(receipt._sheet_signal(dict(review,technical=dict(status="conflict"))),{})
        for override in (dict(status="mismatch"),dict(sheet_check=dict(sheet,sets_per_sheet=True)),
                         dict(sheet_check=dict(sheet,status="unknown",min_size_mm=["商家",3]))):
            safe=receipt._sheet_signal(dict(review,**override))
            self.assertNotIn("sets_per_sheet",str(safe))
            self.assertNotIn("商家",str(safe))

    def test_cable_rows_are_not_bound_by_duplicate_label(self):
        state=self.store.read()
        state["purchase"]["items"]=[dict(self.item,part="")]*2
        self.store.save(state)
        sink,review=self.start(source={"row_index":1})
        self.assertTrue(sink.commit(review))
        rows=self.sheet()["items"]
        self.assertNotIn("visual_review",rows[0])
        self.assertIn("visual_review",rows[1])
        self.assertFalse(self.path.exists())

    def test_read_scope_excludes_wrong_batch_sheet_interface_or_candidate_design(self):
        self.saved()
        state=self.store.read()
        for mutate in ("batch","revision","platforms","quantity","refresh","layout"):
            s=deepcopy(state)
            order=s["purchase"]
            if mutate=="batch": order["batch"]="c"*32
            if mutate=="revision":
                s["revision"]=1
                order["revision"]=1
            if mutate=="platforms": order["platforms"]=["Taobao"]
            if mutate=="quantity": order["items"][0]["quantity"]="2 件"
            if mutate=="refresh": order["refresh_due"]={"part:drive":["JD"]}
            if mutate=="layout": s["work"]=dict(revision=0,order_id=order["batch"],requests=["改布局"],
                 layout=dict(slots=[dict(part="drive",size=[20,12,30],mount="mount",role="actuator",access="上方")]))
            with self.subTest(mutate=mutate):
                self.assertNotIn("visual_review",self.sheet(s)["items"][0])
        with patch.object(receipt.m2_interfaces,"pins",return_value={"drive":"changed"}):
            self.assertNotIn("visual_review",self.sheet()["items"][0])

    def test_expiry_no_future_no_tampered_rows_or_cached_verdict(self):
        self.saved()
        original=json.loads(self.path.read_bytes())
        now=receipt._now()
        for offset in (m2_leads.TTL["market_read"]+1,-2):
            with patch.object(receipt,"_now",return_value=now+timedelta(seconds=offset)):
                self.assertNotIn("visual_review",self.sheet()["items"][0])
        for mode in ("other_variant","bad_hash","verdict","bad_time","not_a_table","bad_site"):
            data=deepcopy(original)
            if mode=="other_variant": data["heading"]="360°"
            if mode=="bad_hash": data["table"]["sections"][0]["lines"][0]="工作电压：3.3V"
            if mode=="verdict": data["review"]={"status":"verified"}
            if mode=="bad_time": data["observed_at"]="2025-12-01"
            if mode=="not_a_table": data["table"]={}
            if mode=="bad_site": data["table"]["link"]="https://example.com/123.html"
            if mode!="bad_hash":
                data["table_digest"]=digest(data["table"])
                data["version"]=digest({k:v for k,v in data.items() if k!="version"})
            self.path.write_text(json.dumps(data),encoding="utf8")
            self.assertNotIn("visual_review",self.sheet()["items"][0],mode)
        self.path.write_text("{}",encoding="utf8")
        self.assertNotIn("visual_review",self.sheet()["items"][0])

    def test_stale_overwrite_and_same_line_concurrent_capture(self):
        a,ra=self.start()
        b,rb=self.start()
        self.assertTrue(b.commit(rb))
        saved=self.path.read_bytes()
        self.assertFalse(a.commit(ra))
        self.assertEqual(self.path.read_bytes(),saved)
        c,rc=self.start()
        self.store.save(self.store.read())
        self.assertFalse(c.commit(rc))
        self.assertEqual(self.path.read_bytes(),saved)

    def test_stopped_or_forged_final_readback_cannot_be_saved(self):
        for mode in ("cancel","quote","frame","table","wrong_task"):
            sink,review=self.start()
            if mode=="cancel": review.cancel()
            if mode=="quote": review.outcome["evidence"]["quotes"][0]="电压：5V"
            if mode=="frame": review.outcome["frame_sha256"]="0"*64
            if mode=="table": review.checked_table["options"].reverse()
            if mode=="wrong_task": review.task=object()
            self.assertFalse(sink.commit(review),mode)
            self.assertFalse(self.path.exists())

    def test_only_opted_in_project_bound_extension_task(self):
        for site in ("JD","simulation"):
            task=VisualTask.from_purchase(self.store,revision=0,sheet_id=self.sheet()["id"],part="drive",environment=site)
            with self.assertRaises(ValueError):
                receipt.Pending(self.store,task)
        with self.assertRaises(ValueError):
            VisualTask.from_purchase(self.store,revision=0,sheet_id=self.sheet()["id"],part="drive",
                                     environment="simulation",retain=True)
