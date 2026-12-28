"""The companion can describe a candidate, never grant authority to manufacture it."""
from copy import deepcopy
from datetime import timedelta
from unittest import TestCase
from unittest.mock import patch
import json

import test_m2_visual_receipt as fixture
from zhizao import m1, m2_purchase_check as check, m2_visual_receipt as receipt, m1_integration


class Companion(TestCase):
    def test_trial_numbers_follow_whole_book_and_include_review_sources(self):
        report = {"design": {"mates": []}}
        book = dict(tests=[dict(id="sample/01", parts=["a"]),
                           dict(id="passage/abcd", parts=["board", "a"]),
                           dict(id="rotary_face/3/servo/horn/low", parts=["servo", "horn"]),
                           dict(id="support/board", parts=["board"]),
                           dict(id="travel/0", parts=["horn"], review_sources=["servo"])])
        self.assertEqual(check._effects(report, book, 1, "board"),
                         ["试制包核对项 2 · 插拔通道试配、4 · 支承面试放。"])
        self.assertEqual(check._effects(report, book, 2, "servo"),
                         ["试制包核对项 3 · 旋转端面间隙、5 · 断电检查行程。"])

    def test_calibration_hint_only_on_current_unique_unloaded_channel(self):
        from copy import deepcopy
        channel=dict(part="axis",controller="pico",pin=12,range_deg=[-30,30],limits_us=[1200,1800])
        report=dict(motion=dict(source_sha256="a"*64))
        book=dict(assembly_sha256="a"*64, tests=[dict(id="unloaded",parts=["axis","pico"])])
        bound=(report,book,"","b"*64)
        scale=dict(kind="servo_scale",basis="linear_assumption",target_deg=60,low_deg=52.5,high_deg=55.5)
        pulse=dict(kind="servo_pulse",status="check",required_min=1200,required_max=1800)
        controls=dict(area="control",status="check",signals=[pulse,scale])
        offer=dict(version="c"*64)
        row=dict(part="axis",line=2,status="check",offer=offer)
        review=dict(status="blocked",design_reviews=[controls])
        item=dict(part="axis",visual_review=dict(version=offer["version"],review=review))
        def check_hints(b=bound,r=row,i=item):
            return check._servo_rechecks(b,[r],[i])
        before=deepcopy((bound,row,item))
        with patch("zhizao.m1_servo.channels",return_value=[channel]) as channels:
            hint,=check_hints()
            self.assertEqual((hint["pin"],hint["version"],hint["part"],hint["line"]),(12,"c"*64,"axis",2))
            self.assertIn("可能摆动不足",hint["text"])
            self.assertIn("52.5–55.5°",hint["text"])
            self.assertEqual((bound,row,item),before)
            self.assertFalse(check_hints(None))
            self.assertFalse(check_hints((report,book,"draft","b"*64)))
            self.assertFalse(check_hints((report,dict(book,assembly_sha256="d"*64),"","b"*64)))
            self.assertFalse(check_hints((report,dict(book,tests=[]),"","b"*64)))
            self.assertFalse(check_hints(i=dict(item,part="another")))
            self.assertFalse(check_hints(i=dict(item,study=dict(choices=[{}]))))
            self.assertFalse(check_hints(r=dict(row,selected="other")))
            self.assertFalse(check_hints(r=dict(row,status="conflict")))
            self.assertFalse(check_hints(r=dict(row,offer=dict(version="e"*64))))
            self.assertFalse(check._servo_rechecks(bound,[row,row],[item,item]))
            for change in (dict(status="mismatch"),dict(technical=dict(status="conflict")),
                           dict(reservation_check="source_conflict"),dict(design_reviews=[])):
                self.assertFalse(check_hints(i=dict(item,visual_review=dict(
                    version=offer["version"],review={**review,**change}))))
            for change in (dict(controller="other"),dict(limits_us=[1100,1800]),dict(range_deg=[0,70])):
                channels.return_value=[dict(channel,**change)]
                self.assertFalse(check_hints())
            channels.return_value=[channel,dict(channel,pin=13)]
            self.assertFalse(check_hints())

    def setUp(self):
        self.capture = fixture.Candidate()
        self.addCleanup(self.capture.doCleanups)
        self.capture.setUp()
        self.store = self.capture.store

    def get(self):
        return m1.view(self.store, self.store.read())["purchase_check"]

    def test_scoped_visual_offer_changes_download_only(self):
        before = self.get()
        initial = self.store.path.read_bytes()
        self.assertEqual(before["scope"], "order")
        self.assertEqual(before["rows"][0]["status"], "unsearched")
        visual = self.capture.saved()
        after = self.get()
        self.assertEqual(after, self.get())
        self.assertEqual(before["sheet"], after["sheet"])
        self.assertNotEqual(before["version"], after["version"])
        row = after["rows"][0]
        self.assertEqual(row["offer"]["variant"], visual["variant"])
        self.assertEqual(row["offer"]["heading"], visual["product"])
        self.assertEqual(row["offer"]["section"], visual["heading"])
        self.assertEqual(row["offer"]["version"], visual["version"])
        self.assertEqual(row["offer"]["quotes"], visual["quotes"])
        self.assertEqual(row["status"], "check")
        self.assertNotIn("selected", row)
        self.assertEqual(after["expires_at"], visual["expires_at"])
        self.assertEqual(self.store.path.read_bytes(), initial)
        with patch.object(receipt, "_now", return_value=receipt._now()+timedelta(days=2)):
            expired = self.get()
        self.assertNotIn("item.jd.com", str(expired))
        self.assertNotIn("offer", expired["rows"][0])
        self.assertIn("重新检索", expired["rows"][0]["action"])
        self.assertNotEqual(expired["version"], after["version"])

    def test_historical_comparison_is_separate_from_a_live_offer(self):
        visual=self.capture.saved()
        initial=self.get()
        before=self.capture.path.read_bytes()
        at=receipt.datetime.fromisoformat(visual["observed_at"])
        with patch.object(receipt,"_now",return_value=at+timedelta(seconds=899)):
            self.assertEqual(self.get(),initial)
        for delta in (timedelta(seconds=900),timedelta(hours=23)):
            with patch.object(receipt,"_now",return_value=at+delta):
                current=self.capture.sheet()["items"][0]
                self.assertNotIn("visual_review",current)
                history=current["visual_history"]
                self.assertEqual(history["status"],"history")
                self.assertEqual(history["quotes"],visual["quotes"])
                self.assertEqual(history["version"],visual["version"])
                self.assertNotIn("link",history)
                self.assertNotIn("review",history)
                self.assertEqual(receipt.datetime.fromisoformat(history["expires_at"]),at+timedelta(days=1))
                bounded=self.get()
                self.assertNotEqual(initial["version"],bounded["version"])
                row=bounded["rows"][0]
                self.assertEqual(row["status"],"check")
                self.assertIn("历史选项",str(row["issues"]))
                self.assertNotIn("offer",row)
                self.assertNotIn("item.jd.com",str(bounded))
                self.assertNotIn(visual["quotes"][0],str(bounded))
                work=dict(revision=0,order_id="b"*32,source_items=[self.capture.item])
                self.assertEqual(receipt.guidance(self.store,self.store.read(),{},work),[])
        with patch.object(receipt,"_now",return_value=at+timedelta(hours=24)):
            self.assertNotIn("visual_history",self.capture.sheet()["items"][0])
            self.assertNotIn(visual["variant"],str(self.get()))
            self.assertEqual(self.get()["rows"][0]["status"],"unsearched")
        self.assertEqual(before,self.capture.path.read_bytes())

    def test_old_conflict_is_only_a_queue_hint_and_rechecks_current_scope(self):
        state=self.store.read()
        state["purchase"]["items"][0].update(specs=[dict(value="工作电压 3.3V",basis="user")],query="微型舵机 3.3V")
        self.store.save(state)
        self.capture.saved()
        with patch.object(receipt,"_now",return_value=receipt._now()+timedelta(hours=1)):
            row=self.capture.sheet()["items"][0]
            self.assertEqual(row["visual_history"]["conflicts"],["工作电压=3.3 V"])
            self.assertEqual(self.get()["rows"][0]["status"],"check")
            state["purchase"]["items"][0]["quantity"]="2 件"
            self.assertNotIn("visual_history",self.capture.sheet(state)["items"][0])
            item=json.loads(self.capture.path.read_bytes())
            item["table"]["sections"][0]["lines"][0]="工作电压：3.3V"
            self.capture.path.write_text(json.dumps(item),encoding="utf-8")
            self.assertNotIn("visual_history",self.capture.sheet()["items"][0])

    def test_current_hard_conflict(self):
        state = self.store.read()
        state["purchase"]["items"][0].update(specs=[dict(value="工作电压 3.3V",basis="user")], query="微型舵机 3.3V")
        self.store.save(state)
        self.capture.saved()
        out = self.get()["rows"][0]
        self.assertEqual(out["status"], "conflict")
        self.assertIn("3.3 V", str(out["issues"]))
        self.assertNotIn("selected", out)

    def test_merchant_geometry_is_advice_not_a_design_edit(self):
        v = self.capture.saved()
        for placement, technical, expected in [
                ("orientation_check", "", "check"), ("oversize", "", "revise"),
                ("oversize", "conflict", "check"), ("source_conflict", "", "check")]:
            review = dict(v["review"], reservation_check=placement, technical=dict(status=technical))
            result = dict(issues=[])
            check._visual(result, dict(v, review=review))
            self.assertEqual(result["status"], expected)
            self.assertNotIn("只有换方向", str(result))
            self.assertNotIn("selected", result)

    def test_sheet_advice_never_promotes_one_sheet_to_a_pack_or_a_verified_part(self):
        v = self.capture.saved()
        for status, technical, expected in [
                ("nominal_fit","","check"), ("design_conflict","","revise"),
                ("nominal_fit","conflict","check")]:
            sheet=dict(summary="零切缝，每张可排至少 3 套。",status=status)
            review=dict(v["review"],sheet_check=sheet,technical=dict(status=technical))
            result=dict(issues=[])
            check._visual(result,dict(v,review=review))
            self.assertEqual(result["status"],expected)
            self.assertEqual(sheet["summary"] in result["issues"],not technical)
            if not technical and status=="nominal_fit":
                self.assertIn("每包张数",result["action"])
            self.assertNotIn("selected",result)
            self.assertNotIn("pack_count",result)
        detail=dict(version="a"*64,selected="单片")
        study=dict(stage="read",review=dict(status="blocked"),
                   choices=[dict(review=dict(sheet_check=sheet),detail=detail)])
        raw=self.capture.item
        for stale in (False,True):
            result=check._row(1,dict(raw,study=dict(study,offer_stale=stale)),raw,None)
            self.assertEqual(sheet["summary"] in result["issues"],not stale)

    def test_formal_study_must_be_single_current_and_verified(self):
        hit = dict(review=dict(status="verified"), detail=dict(version="e"*64,selected="180° A"))
        study = dict(stage="read", review=dict(status="verified"), choices=[hit])
        self.assertEqual(check._selected(study), "180° A")
        for override in (dict(offer_stale=True), dict(screen_stale=True), dict(stage="historical"),
                         dict(choices=[hit,hit]), dict(choices=[dict(hit,detail=dict(hit["detail"],stale=True))])):
            self.assertFalse(check._selected(dict(study, **override)))
        item = dict(self.capture.item, study=study, visual_review=self.capture.saved())
        result = check._row(1,item,self.capture.item,None)
        self.assertEqual(result["selected"], "180° A")
        self.assertEqual(result["offer"]["variant"], item["visual_review"]["variant"])
        self.assertEqual(result["status"], "check")
        self.assertIn("未替换", result["issues"][0])

    def test_different_listing_does_not_replace_a_verified_choice_or_supply_its_link(self):
        visual = self.capture.saved()
        raw = self.capture.item
        detail = dict(version="e"*64, selected=visual["variant"], options=[visual["variant"]])
        choice = dict(url="https://item.jd.com/42.html", review=dict(status="verified"), detail=detail)
        study = dict(stage="read", review=dict(status="verified"), choices=[choice])
        baseline = check._row(1, dict(raw, study=study), raw, None)
        for url in ("https://item.jd.com/42.html", "https://item.taobao.com/item.htm?id=42"):
            choice["url"] = url
            for change in ({}, dict(reservation_check="oversize"),
                           dict(status="mismatch", checks=[dict(status="fail", label="工作电压")]),
                           dict(technical=dict(status="conflict"))):
                candidate = dict(visual, review=dict(visual["review"], **change))
                item = dict(raw, study=study, visual_review=candidate)
                before = deepcopy(item)
                result = check._row(1, item, raw, None)
                self.assertEqual(item, before)
                self.assertEqual(result["status"], "verified")
                for key in ("selected", "action", "quantity"):
                    self.assertEqual(result[key], baseline[key])
                self.assertNotIn("offer", result)
                self.assertNotIn(visual["link"], str(result))
                self.assertIn("未替换正式选型", result["issues"][0])
                if change.get("status") == "mismatch":
                    self.assertTrue(any("另查候选" in s and "工作电压" in s for s in result["issues"]))

    def test_same_or_uncertain_item_reopens_review_and_visible_sibling_is_separate(self):
        v = self.capture.saved()
        raw = self.capture.item
        candidate = dict(v, review=dict(v["review"], status="mismatch",
                                         checks=[dict(status="fail", label="工作电压")]))
        def assess(link, selected, options, visual=candidate):
            detail = dict(version="e"*64, selected=selected, options=options)
            choice = dict(url=link, review=dict(status="verified"), detail=detail)
            study = dict(stage="read", review=dict(status="verified"), choices=[choice])
            return check._row(1, dict(raw, study=study, visual_review=visual), raw, None)
        variant = v["variant"]
        options = [variant, "另一款"]
        for link, selected, choices in [
            (v["link"], variant, options), (v["link"]+"?tracking=1", variant, options),
            (v["link"], "另一款", ["另一款"]), (v["link"], "另一款", options+[variant]),
            (v["link"], variant.replace(" ", ""), options),
            ("https://item.jd.com/product/"+"a"*22+".html", variant, options),
            ("", "另一款", options), ("https://example.org/item", "另一款", options)
        ]:
            row = assess(link, selected, choices)
            self.assertEqual(row["status"], "conflict")
            self.assertEqual(row["selected"], selected)
            self.assertIn("工作电压", str(row["issues"]))
        self.assertEqual(assess(v["link"], variant, options, v)["status"], "check")
        sibling = assess(v["link"], "另一款", options)
        self.assertEqual(sibling["status"], "verified")
        self.assertEqual(sibling["selected"], "另一款")
        self.assertNotIn("offer", sibling)

    def test_companion_counts_only_formal_choice_and_preserves_its_own_geometry_warning(self):
        visual = self.capture.saved()
        original = self.store.path.read_bytes()
        sheet = self.capture.sheet()
        choice = dict(url="https://item.jd.com/42.html", review=dict(status="verified"),
                      detail=dict(version="e"*64, selected="已核实的规格"))
        sheet["items"][0]["study"] = dict(stage="read", review=dict(status="verified"), choices=[choice])
        def project():
            return check.project(self.store, self.store.read(), {}, sheet, None)
        result = project()
        self.assertIn("1 项规格已核对", result["summary"])
        self.assertNotIn(visual["link"], str(result))
        choice["review"]["sheet_check"] = dict(status="design_conflict", summary="正式款式的排样与设计冲突")
        self.assertEqual(project()["rows"][0]["status"], "revise")
        self.assertEqual(self.store.path.read_bytes(), original)

    def test_unbound_order_does_not_copy_old_geometry(self):
        raw = self.capture.item
        row = dict(raw, mounting_note="模型11.8", drive_target="旧版行程", seat_note="旧版承面",
                   filament_notes=["旧版估算"], stock_fit_note="旧版毛坯")
        out = check._row(1,row,raw,None)
        self.assertEqual(out["effects"], [])
        self.assertNotIn("旧版", str(out))
        self.assertNotIn("模型11.8", str(out))

    def test_no_transfer_between_identical_accessory_lines(self):
        report = dict(design=dict(mates=[dict(a="base",b="bracket"),dict(a="base",b="drive")]))
        book = dict(fasteners=dict(groups=[dict(line=3,mate=1,a="drive",b="base")]),
                    fit_samples=dict(rows=[dict(number="01",mate=0),dict(number="02",mate=1)]),
                    walkthrough=dict(steps=[dict(part="bracket"),dict(part="drive")]))
        out = check._effects(report,book,3,"")
        self.assertIn("试样 02", str(out))
        self.assertNotIn("01", str(out))
        self.assertIn("第 2 步", str(out))
        self.assertFalse(check._effects(report,book,4,""))

    def test_active_and_draft_check_project_bill_and_current_footprint(self):
        state = self.store.read()
        order = state["purchase"]
        state.update(revision=1, facts={})
        order["revision"] = 1
        sheet = dict(self.capture.sheet(),revision=1)
        folder = self.store.meta / "book"
        folder.mkdir()
        draft = dict(title="装置",mates=[])
        buy = dict(line=1,name="微型舵机",part="drive",needed="1 件")
        def report(rev):
            header = dict(project="fixture", revision=rev)
            (folder/"workshop.json").write_text(json.dumps(dict(**header,buy=[buy])),encoding="utf-8")
            return dict(**header,design=draft,interfaces={},facts={},trial=dict(available=True,revision=rev,sha256="d"*64),
                        integration=dict(**header,bill_hash=m1_integration._bill_hash(order["items"])))
        active = report(1)
        def snap(preview=None):
            return check.project(self.store,state,active,sheet,preview)
        with patch.object(self.store,"folder",return_value=folder):
            self.assertEqual(snap()["scope"], "release")
            state["facts"] = {"new":True}
            self.assertEqual(snap()["scope"], "order")
            state["facts"] = {}
            altered = deepcopy(order["items"])
            altered[0]["detail"] = "替换要求"
            original = order["items"]
            order["items"] = altered
            self.assertEqual(snap()["scope"], "order")
            order["items"] = original
            state["work"] = dict(order_id=order["batch"],revision=1,draft=draft)
            self.assertEqual(snap()["scope"], "order")
            preview = dict(id=folder.name,previous=False,trial=dict(available=True))
            with patch.object(m1,"checked_candidate",return_value=(folder,report(2))):
                self.assertEqual(snap(preview)["scope"], "candidate")
                self.assertEqual(snap(dict(preview,previous=True))["scope"], "order")
                self.assertEqual(snap(dict(preview,id="other"))["scope"], "order")
                buy["part"] = "other"
                report(2)
                self.assertEqual(snap(preview)["scope"], "order")
            with patch.object(m1,"checked_candidate",side_effect=ValueError):
                self.assertEqual(snap(preview)["scope"], "order")
