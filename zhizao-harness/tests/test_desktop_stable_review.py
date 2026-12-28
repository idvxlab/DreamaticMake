"""Offline catalog and UI regressions. No browser, account, model call or saved project."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from zhizao import m2_decision, m2_desktop_review as review, m2_requirements
import test_desktop_selection as fixture
from desktop_native import Hold


class BoundedReview(TestCase):
    def test_next_candidate_gets_a_clean_reading_without_resetting_line_limits(self):
        f=fixture.DesktopSelection.attached_script()
        runner=f.runner
        runner.run()
        runner.page_reads=["first"]*7
        runner.other_section_seen=True
        steps=runner.steps
        runner._clear_detail()
        self.assertFalse(runner.page_reads)
        self.assertFalse(runner.other_section_seen)
        self.assertFalse(runner.variants)
        self.assertFalse(runner.variant)
        self.assertIsNone(runner.header)
        self.assertIsNone(runner.sku_key)
        self.assertEqual(runner.steps,steps)
        self.assertIn(f.product,runner.seen_products)
        self.assertEqual(runner.reviewed[0]["variant"],fixture.VARS[1])

    def pending_switch(self,navigate=True):
        f=fixture.DesktopSelection.attached_script()
        f.batch=True
        landing="https://item.jd.com/57789.html"
        def reject():
            f.runner.switched=True
            f.edge.expect("variant")
            if navigate:
                f.url=landing
                f.observe()
            raise Hold("different_variant")
        def returned(pin,view):
            self.assertEqual(pin,f.return_path[1][0])
            self.assertIn(view[1],(landing,f.product))
            f.edge.transition=f.edge.landing=None
            del f.return_path[2:]
            f.edge.current=f.return_path[-1]
            f.view="results"
            f.last=f.observe()
            return True
        def discard(view):
            self.assertEqual(f.edge.landing,((7,),landing))
            self.assertTrue(returned((7,),view))
            return f.last
        def dismiss(view):
            self.assertIsNone(f.edge.landing)
            f.edge.transition=None
            return view
        f.return_results=Mock(side_effect=returned)
        f.discard_landing=Mock(side_effect=discard)
        f.dismiss_same_page=Mock(side_effect=dismiss)
        f.runner.select_variant=reject
        return f

    def test_unverified_variant_is_discarded_without_adopting_or_crossing_the_bound_list(self):
        for navigated in (True,False):
            with self.subTest(navigated=navigated):
                f=self.pending_switch(navigated)
                with self.assertRaisesRegex(Hold,"^unconfirmed$"):
                    f.runner.run()
                self.assertEqual(f.discard_landing.call_count,int(navigated))
                self.assertEqual(f.dismiss_same_page.call_count,int(not navigated))
                self.assertEqual(f.return_results.call_count,int(not navigated))
                self.assertFalse(f.runner.reviewed)
                self.assertFalse(f.runner.variant)
                self.assertEqual(f.actions.count("submit"),1)
                self.assertNotIn("specs",f.actions)
                self.assertEqual(f.view,"results")

    def test_real_window_return_contract_after_a_mismatched_switch(self):
        import desktop_return
        import desktop_window
        Window=desktop_window.Window
        for mode in ("same","replace","back_twice","notice"):
            with self.subTest(mode=mode):
                f=self.pending_switch(mode!="same")
                f._public_view=lambda view=None:Window._public_view(f,view)
                f._stable_landing=lambda view:Window._stable_landing(f,view)
                f.discard_landing=lambda view:Window.discard_landing(f,view)
                f.dismiss_same_page=lambda view:Window.dismiss_same_page(f,view)
                f.return_results=lambda *p:Window.return_results(f,*p)
                f.allow_return=lambda *p:Window.allow_return(f,*p)
                f.finish_return=lambda *p:Window.finish_return(f,*p)
                f.guard_source=lambda page:self.assertEqual((f._batch_tabs()[1],f.last[1]),page)
                def back():
                    f.before()
                    f.actions.append("back")
                    if mode in ("back_twice","notice") and f.url!=f.product:
                        f.url=f.product
                        if mode=="notice":
                            f.gates["detail"].append(Hold("verification"))
                    else:
                        f.view="results"
                f.driver=SimpleNamespace(back=back)
                error="verification" if mode=="notice" else "unconfirmed"
                with patch.object(desktop_window,"sleep",f.advance),patch.object(desktop_return,"sleep",f.advance):
                    with self.assertRaisesRegex(Hold,"^"+error+"$"):
                        f.runner.run()
                self.assertEqual(f.actions.count("back"),2 if mode=="back_twice" else 1)
                self.assertFalse(f.runner.reviewed)
                self.assertNotIn("specs",f.actions)
                if mode!="notice":
                    self.assertEqual(f.edge.current,((7,),f.results))
                    self.assertEqual(len(f.return_path),2)
                    self.assertFalse(f.edge.retreat)

    def test_unverified_variant_stops_before_navigation_on_account_or_focus_notice(self):
        for reason in ("account_abnormal","restricted","verification","focus_changed","user_input",
                       "window_gone","edge_scope","input_not_delivered","cancelled"):
            with self.subTest(reason=reason):
                f=self.pending_switch()
                reject=f.runner.select_variant
                def switch():
                    try:
                        reject()
                    finally:
                        f.gates["detail"].append(Hold(reason))
                f.runner.select_variant=switch
                with self.assertRaisesRegex(Hold,"^"+reason+"$"):
                    f.runner.run()
                f.discard_landing.assert_not_called()
                f.dismiss_same_page.assert_not_called()
                self.assertFalse(f.runner.reviewed)

    def test_discard_never_grants_an_unrecognised_landing_or_old_receipt(self):
        f=self.pending_switch()
        f.discard_landing.side_effect=lambda view:view
        with self.assertRaisesRegex(Hold,"^return_unconfirmed$"):
            f.runner.run()
        f.discard_landing.assert_called_once()
        self.assertFalse(f.runner.reviewed)
        self.assertNotIn("read",f.calls)

    def test_short_table_before_footer_is_retained_and_only_one_other_section_is_read(self):
        f=fixture.DesktopSelection.attached_script()
        f.task._desktop_survey=True
        first=fixture.row("规格参数",(430,170,535,204),50000)
        original,deliver=f.observe,f.deliver
        def observe():
            box,url,rows=original()
            if f.view in ("detail","specs"):
                rows.append(first)
                top=247 if f.view=="detail" else 700
                rows.append(fixture.row("商品评价",(300,top,560,top+35)))
            return box,url,rows
        def send(view,operation,**kwargs):
            if kwargs.get("target")==first:
                self.assertEqual(operation,"click")
                f.actions.append("table")
                return
            return deliver(view,operation,**kwargs)
        def infer(kind,data,picture):
            if kind=="locate_specs":
                return dict(pages=[1]),{}
            if kind=="read_sheet":
                return dict(rows=[dict(fixture.FIELDS[0],page=1,heading="R8",scope="variant")]),{}
            if kind=="verify_sheet":
                return dict(indices=[1],variant_indices=[1],conflict=False),{}
            return f.model(kind,data,picture)
        f.observe=observe
        f.deliver=send
        f.runner.model=infer
        result=f.runner.run()
        self.assertEqual(result["rows"],[fixture.FIELDS[0]])
        self.assertEqual(f.actions.count("table"),1)
        self.assertEqual(f.actions.count("specs"),1)
        self.assertNotIn("scroll",f.actions)
        self.assertEqual(f.stages.count("other_specs"),1)
        areas=[area for name,area in f.captures if name=="specs"]
        self.assertEqual(len(areas),2)
        self.assertTrue(all(area[-1]<700 for area in areas))

    def test_other_section_requires_a_single_plain_tab_in_the_original_bar(self):
        f=fixture.DesktopSelection.attached_script()
        first=fixture.row("规格参数",(430,170,535,204),50000)
        for item in (fixture.row("商品详情",(150,410,245,445),50000),
                     fixture.row("商品详情",(175,170,238,204),50005,product=f.product),
                     fixture.row("付款",(175,170,238,204),50000),
                     fixture.row("商品详情",(477,170,576,204),50000)):
            self.assertIsNone(f.runner._other_section((fixture.BOX,f.product,[first,item]),first))
        other=fixture.row("商品介绍",(710,170,830,204),50000)
        self.assertIsNone(f.runner._other_section((fixture.BOX,f.product,[first,f.tab,other]),first))

    def test_input_below_the_footer_is_excluded_without_ignoring_any_overlapping_control(self):
        f=fixture.DesktopSelection.attached_script()
        f.task._desktop_survey=True
        f.runner.header=f.header
        footer=fixture.row("商品评价",(280,700,500,738))
        entry=fixture.row("配送至 个人地址",(180,780,470,810),50004)
        header=[f.tab,f.neighbor]
        area,ended=f.runner._public_specs((fixture.BOX,f.product,header+[footer,entry]))
        self.assertTrue(ended)
        self.assertLess(area[-1],700)
        self.assertIsNone(f.runner._public_specs((fixture.BOX,f.product,header+[entry]))[0])
        for control in (fixture.row("个人地址",(180,360,470,410)),
                        fixture.row("搜索",(180,area[-1]-3,470,840),50004)):
            self.assertIsNone(f.runner._public_specs((fixture.BOX,f.product,header+[footer,entry,control]))[0])
        f.task._desktop_survey=False
        self.assertIsNone(f.runner._public_specs((fixture.BOX,f.product,header+[footer,entry]))[0])

    def test_unreadable_crop_discards_partial_data_but_keeps_current_approved_identity(self):
        for reason in ("changes","private"):
            with self.subTest(reason=reason):
                f=fixture.DesktopSelection.attached_script()
                def blocked():
                    f.runner.page_rows=[{"field":"错误的中间读数"}]
                    raise Hold(reason)
                f.runner.read_specs=blocked
                result=f.runner.run()
                self.assertEqual(result["variant"],fixture.VARS[1])
                self.assertIn("unreadable_specs",f.stages)
                self.assertEqual((result["rows"],result["page_rows"]),([],[]))
                self.assertNotIn("错误的中间读数",repr(result))
                self.assertFalse(result["decision"]["recommended"])
                self.assertEqual(f.actions.count("switch"),1)
                self.assertEqual(f.actions.count("submit"),1)

    def test_local_failure_does_not_hide_intervention_after_confirmation(self):
        for reason in ("account_abnormal","restricted","cancelled","edge_scope","window_gone",
                       "focus_changed","target_changed","user_input","different_variant"):
            with self.subTest(reason=reason):
                f=fixture.DesktopSelection.attached_script()
                f.batch=True
                def blocked():
                    f.gates["detail"].append(Hold(reason))
                    raise Hold("changes")
                f.runner.read_specs=blocked
                with self.assertRaisesRegex(Hold,"^"+reason+"$"):
                    f.runner.run()
                self.assertFalse(f.runner.reviewed)
                self.assertNotIn("assess",f.stages)
                self.assertNotIn("back",f.stages)

    def test_unknown_dispatch_and_account_states_are_never_local_failures(self):
        for reason in ("input_not_delivered","account_abnormal","restricted","scope_changed","different_variant"):
            with self.subTest(reason=reason):
                f=fixture.DesktopSelection.attached_script()
                f.runner.read_specs=Mock(side_effect=Hold(reason))
                with self.assertRaisesRegex(Hold,"^"+reason+"$"):
                    f.runner.run()
                self.assertFalse(f.runner.reviewed)
                self.assertNotIn("back",f.stages)

    def test_private_option_before_switch_can_be_declined_only_on_the_same_item(self):
        for changed in (True,False):
            with self.subTest(changed=changed):
                f=fixture.DesktopSelection.attached_script()
                def blocked(*args):
                    if changed:
                        f.url="https://item.jd.com/56789.html"
                    raise Hold("private")
                f.runner.initial_options=blocked
                with self.assertRaisesRegex(Hold,"^edge_scope$" if changed else "^unconfirmed$"):
                    f.runner.run()
                self.assertNotIn("switch",f.actions)
                self.assertNotIn("read",f.calls)
                self.assertFalse(f.runner.reviewed)

    def test_single_transient_read_recovers_no_repeat_click_or_search(self):
        for unstable in (1,10):
            with self.subTest(failures=unstable):
                f=fixture.DesktopSelection.attached_script()
                f.task._desktop_survey=True
                capture=f.runner.detail_image
                recorded=[]
                def changing(*args):
                    recorded.append(len(f.actions))
                    if len(recorded)<=unstable:
                        raise Hold("changes")
                    return capture(*args)
                f.runner.detail_image=changing
                model=f.model
                def read(kind,data,picture):
                    if kind=="locate_specs":
                        return dict(pages=[1]),{}
                    if kind=="read_sheet":
                        return dict(rows=[dict(fixture.FIELDS[0],page=1,heading="R8",scope="variant")]),{}
                    if kind=="verify_sheet":
                        return dict(indices=[1],variant_indices=[1],conflict=False),{}
                    return model(kind,data,picture)
                f.runner.model=read
                result=f.runner.run()
                self.assertEqual(f.actions.count("specs"),1)
                self.assertEqual(f.actions.count("submit"),1)
                self.assertEqual(f.stages.count("reloaded"),min(unstable,3))
                self.assertEqual(recorded[0],recorded[1])
                if unstable==1:
                    self.assertEqual(result["rows"],[fixture.FIELDS[0]])
                else:
                    self.assertFalse(result["rows"])
                    self.assertFalse(result["decision"]["recommended"])
                    self.assertNotIn("scroll",f.actions)
                    self.assertEqual(len(recorded),3)


class FirstPanelAlignment(TestCase):
    """A public tab may be clickable long before its bar sticks to the top."""

    def shop(self,mode="aligned",*,attached=True,survey=True):
        from dataclasses import replace
        f=fixture.DesktopSelection.attached_script() if attached else fixture.Script()
        f.task._desktop_survey=survey
        original,deliver,hit=f.observe,f.deliver,f.hit
        high=(f.tab,f.neighbor)
        f.tab=fixture.row("商品详情",(140,485,235,519),50000)
        f.neighbor=fixture.row("商品评价",(250,485,348,519))
        low=f.tab
        f.probes=[]
        f.spec_pictures=[]

        def observe():
            if f.view=="specs" and mode=="settles" and f.now-f.opened>=3:
                f.tab,f.neighbor=high
            box,url,rows=original()
            if f.view=="specs":
                rows.append(fixture.row("商品评价",(300,815,560,850)))
                if mode=="private" or mode=="private_after" and "scroll" in f.actions:
                    rows.append(fixture.row("配送至 示例地址",(180,610,370,655)))
                if mode=="edit":
                    rows.append(fixture.row("输入",(180,610,370,655),50004))
                if mode=="focused":
                    rows.append(replace(f.field,box=(850,186,1140,220),focused=True))
                if mode=="loading":
                    rows.append(fixture.row("参数更新中",(180,612,400,660)))
                if mode=="other_active_after" and "scroll" in f.actions:
                    rows.append(fixture.row("图文详情",(398,170,500,204),50000,"selected=true"))
                if mode=="redraw" and f.probes:
                    rows.append(fixture.row("新内容",(180,612,400,660)))
            return box,url,rows

        def probe(node,point):
            if f.view=="specs" and node==low:
                self.assertEqual(point,low.center)
                f.probes.append(f.now)
                if mode=="obscured":
                    return False
                if len(f.probes)==1:
                    if mode=="changed":
                        f.selected=1
                    if mode=="url":
                        f.url="https://item.jd.com/98765.html"
                    if mode in ("focus_changed","verification","account_abnormal","user_input"):
                        f.gates["specs"].append(Hold(mode))
            return hit(node,point)

        def send(view,action,**kwargs):
            if action=="scroll":
                self.assertEqual(f.actions[-1],"specs")
                self.assertGreaterEqual(len(f.probes),2)
                self.assertGreater(f.probes[0]-f.opened,3)
                self.assertGreater(f.probes[-1],f.probes[0])
                self.assertEqual(kwargs["target"],low)
                self.assertEqual(kwargs["point"],low.center)
                self.assertEqual(f.stages.count("align_specs"),1)
                self.assertFalse(f.spec_pictures)
            deliver(view,action,**kwargs)
            if action=="scroll":
                if mode!="stuck":
                    f.tab,f.neighbor=high
                if mode=="other_bar_after":
                    f.tab=replace(f.tab,name="规格参数")
                if mode=="unselected_after":
                    f.tab=replace(f.tab,props="selected=false")
                if mode=="changed_after":
                    f.selected=1
                if mode=="gated_after":
                    f.gates["specs"].append(Hold("account_abnormal"))
            elif f.view=="specs":
                f.opened=f.now
                if mode=="unselected":
                    f.tab=replace(low,props="selected=false")
                if mode=="other_bar":
                    f.tab=replace(low,name="规格参数")

        def infer(kind,data,picture):
            if kind not in ("locate_specs","read_sheet","verify_sheet"):
                return f.model(kind,data,picture)
            f.calls.append(kind)
            if kind=="locate_specs":
                return dict(pages=[1]),{}
            if kind=="read_sheet":
                return dict(rows=[dict(fixture.FIELDS[0],page=1,heading="R8",scope="variant")]),{}
            return dict(indices=[1],variant_indices=[1],conflict=False),{}

        picture=f.picture
        def capture(area):
            if f.view=="specs":
                f.spec_pictures.append(area)
                self.assertEqual(f.tab,high[0])
                self.assertEqual(area,f.runner._public_specs(f.last)[0])
                self.assertLess(area[-1],815)
            return picture(area)
        f.observe,f.deliver,f.hit,f.picture=observe,send,probe,capture
        f.runner.model=infer
        return f

    def test_only_a_still_low_bar_needs_one_alignment_before_two_fresh_crops(self):
        for mode,count in (("aligned",1),("settles",0)):
            with self.subTest(mode=mode):
                f=self.shop(mode)
                result=f.runner.run()
                self.assertEqual(f.actions.count("specs"),1)
                self.assertEqual(f.actions.count("scroll"),count)
                self.assertEqual(f.stages.count("align_specs"),count)
                self.assertEqual(f.stages.count("reading"),1)
                self.assertEqual(len(f.spec_pictures),2)
                self.assertEqual(f.calls.count("verify_sheet"),1)
                self.assertEqual(result["rows"],[fixture.FIELDS[0]])
                f.runner._clear_detail()
                self.assertFalse(f.runner.alignment_tried)
                self.assertIsNone(f.runner.first_panel)

    def test_no_click_or_scroll_replay_after_failed_alignment_or_unsafe_column(self):
        after=("stuck","private_after","other_bar_after","unselected_after","other_active_after")
        for mode in after+("private","edit","focused","loading","obscured","unselected",
                           "other_bar","redraw","unattached","legacy"):
            with self.subTest(mode=mode):
                f=self.shop(mode,attached=mode!="unattached",survey=mode!="legacy")
                result=f.runner.run()
                count=int(mode in after)
                self.assertEqual(f.actions.count("specs"),1)
                self.assertEqual(f.actions.count("scroll"),count)
                self.assertEqual(f.stages.count("align_specs"),count)
                self.assertFalse(f.spec_pictures)
                self.assertNotIn("locate_specs",f.calls)
                self.assertFalse(result["rows"] or result["page_rows"])
                self.assertFalse(result["decision"]["recommended"])

    def test_identity_intervention_and_account_changes_invalidate_alignment(self):
        for mode,reason in (("changed","different_variant"),("url","edge_scope"),
                            ("changed_after","different_variant"),("gated_after","account_abnormal"),
                            ("verification","verification"),("account_abnormal","account_abnormal"),
                            ("focus_changed","focus_changed"),("user_input","user_input")):
            with self.subTest(mode=mode):
                f=self.shop(mode)
                with self.assertRaisesRegex(Hold,"^"+reason+"$"):
                    f.runner.run()
                self.assertEqual(f.actions.count("specs"),1)
                self.assertEqual(f.actions.count("scroll"),int(mode.endswith("_after")))
                self.assertFalse(f.spec_pictures)
                self.assertFalse(f.runner.reviewed)
                self.assertNotIn("assess",f.stages)


class MultiplePublicSections(TestCase):
    def setUp(self):
        options=patch.object(fixture,"VARS",("R6","AXR8"))
        options.start()
        self.addCleanup(options.stop)

    def shop(self,mode="complete",screens=1):
        from desktop_selection import MAX_MODEL_STEPS
        f=fixture.DesktopSelection.attached_script()
        f.task._desktop_survey=True
        first=fixture.row("规格参数",(430,170,535,204),50000)
        original,deliver,crop=f.observe,f.deliver,f.runner.detail_image
        f.panel_count=1
        def observe():
            box,url,rows=original()
            if f.view in ("detail","specs"):
                rows.append(first)
                if f.view=="specs" or f.panel_count>=screens:
                    rows.append(fixture.row("商品评价",(300,700,560,735)))
            return box,url,rows
        def send(view,operation,**kwargs):
            if kwargs.get("target")==first:
                self.assertEqual(operation,"click")
                f.actions.append("table")
                return
            if f.view=="detail" and operation=="scroll":
                f.actions.append("scroll")
                f.panel_count+=1
                f.color=(75+f.panel_count,)*3
                return
            deliver(view,operation,**kwargs)
            if kwargs.get("target")==f.tab:
                f.color="lightgrey" if mode=="unchanged" else "skyblue"
                if mode=="other_sku":
                    f.selected=1
                if mode=="account":
                    f.gates["specs"].append(Hold("account_abnormal"))
        def image(view,area):
            if f.view=="specs" and mode in ("private","changes"):
                raise Hold(mode)
            return crop(view,area)
        def model(kind,data,picture):
            if kind not in ("locate_specs","read_sheet","verify_sheet"):
                return f.model(kind,data,picture)
            second=f.view=="specs"
            f.calls.append(kind)
            if kind=="locate_specs":
                return dict(pages=[] if second and mode=="empty" else [1]),{}
            if kind=="read_sheet":
                refs=[dict(page=1,heading="外形图",field="总长" if not second else "外圈宽",
                           value="30 mm" if not second else "11 mm",scope="drawing")]
                if second and mode!="references" or not second and mode=="direct":
                    refs.append(dict(fixture.FIELDS[0],page=1,heading="AXR8",scope="variant"))
                return dict(rows=refs,anchors=[dict(source_page=1,model="AXR8",basis="AXR8 外形图")]),{}
            self.assertEqual(data["rows"][0]["page"],1)
            self.assertEqual(data["anchors"][0]["source_page"],1)
            if mode=="spent":
                f.runner.steps=MAX_MODEL_STEPS-2
            return dict(indices=[1,2],variant_indices=[2],conflict=False,
                        bindings=[dict(anchor=1,model="AXR8",indices=[1],peers=[],applicability="model")]),{}
        f.observe=observe
        f.deliver=send
        f.runner.model=model
        f.runner.detail_image=image
        return f

    def test_references_never_block_a_second_panel_or_become_its_selected_parameters(self):
        for mode in ("complete","references"):
            f=self.shop(mode,screens=7)
            result=f.runner.run()
            self.assertEqual(f.actions.count("table"),1)
            self.assertEqual(f.actions.count("specs"),1)
            self.assertEqual(f.calls.count("verify_sheet"),2)
            self.assertEqual(result["rows"],[fixture.FIELDS[0]] if mode=="complete" else [])
            refs=result["page_rows"]
            self.assertEqual([r["page"] for r in refs],[1,8])
            self.assertEqual([r["source_page"] for r in refs],[1,8])
            self.assertEqual([r["field"] for r in refs],["总长","外圈宽"])
            self.assertNotEqual(refs[0]["figure_id"],refs[1]["figure_id"])
            self.assertTrue(all(r["figure_id"]==r["source_figure"] for r in refs))
            self.assertEqual(refs,result["reviewed"][0]["page_rows"])
            self.assertNotIn("30 mm",repr(result["decision"]))
            self.assertNotIn("11 mm",repr(result["decision"]))
            if mode=="references":
                self.assertFalse(result["decision"]["recommended"])

    def test_unusable_second_panel_only_preserves_finished_references(self):
        for mode in ("empty","unchanged","private","changes"):
            with self.subTest(mode=mode):
                f=self.shop(mode)
                result=f.runner.run()
                self.assertEqual(f.actions.count("table"),1)
                self.assertEqual(f.actions.count("specs"),1)
                self.assertEqual(f.calls.count("read_sheet"),1)
                self.assertEqual([r["value"] for r in result["page_rows"]],["30 mm"])
                self.assertFalse(result["rows"])
                self.assertFalse(result["decision"]["recommended"])
                self.assertLessEqual(f.stages.count("reloaded"),3)

    def test_shared_screen_and_inference_limits_and_no_second_panel_after_direct_read(self):
        for mode,screens,extra in (("complete",13,1),("complete",14,0),("spent",1,0),("direct",1,0)):
            with self.subTest(mode=mode,screens=screens):
                f=self.shop(mode,screens)
                f.runner.run()
                self.assertEqual(f.actions.count("table"),1)
                self.assertEqual(f.actions.count("specs"),extra)
                self.assertEqual(len(f.runner.page_reads),screens+extra)
                self.assertLessEqual(f.actions.count("scroll"),13)

    def test_displaced_sku_or_account_warning_cannot_become_a_fallback_read(self):
        for mode,reason in (("other_sku","different_variant"),("account","account_abnormal")):
            f=self.shop(mode)
            with self.assertRaisesRegex(Hold,"^"+reason+"$"):
                f.runner.run()
            self.assertFalse(f.runner.reviewed)
            self.assertNotIn("assess",f.stages)
            self.assertEqual(f.actions.count("specs"),1)


class MerchantEvidence(TestCase):
    def decision(self,rows,ctx=None,**kw):
        data=dict(rows=rows,variant="AA41 红",heading="AA41",link="https://item.jd.com/123.html")
        data.update(kw)
        ctx=ctx if ctx is not None else {"requirements":[]}
        return m2_decision.from_rows(ctx,**data)["decision"]

    def test_service_dimensions_are_trial_only_without_constraints(self):
        for label,value in (("线长","50 cm"),("针距","2.54 mm"),("芯数","3芯"),("厚度","0.12毫米")):
            with self.subTest(label=label):
                d=self.decision({label:value})
                self.assertEqual(d["status"],"conditional")
                self.assertIn(value,d["summary"])
                self.assertTrue(d["recommended"])
                self.assertEqual(d["stages"]["fabrication"]["status"],"conditional")
                for stage in ("power","purchase","release"):
                    self.assertEqual(d["stages"][stage]["status"],"hold")
                self.assertNotIn("layout_estimate",d)

    def test_identity_or_missing_dimension_never_becomes_a_design_reference(self):
        for rows in ({"商品标题":"线长 50cm"},{"线长":"20cm/50cm"},{"重量":"50g"},{"颜色":"红"},
                     {"线长":"5"},{"长度":"待确认"},{"材质":"塑料"},{"针距":"0mm"},
                     [dict(field="线长",value="12cm"),dict(field="引线长度",value="6cm")],
                     [dict(field="线长",value="12cm",variant="其他款")]):
            with self.subTest(rows=rows):
                self.assertFalse(self.decision(rows)["recommended"])
        for kwargs in (dict(fresh=False),dict(identity_confirmed=False),dict(heading="AA42"),
                       dict(link="https://example.invalid/123"),dict(heading=""),
                       dict(ctx={"part":"a","requirements":[]})):
            with self.subTest(args=kwargs):
                self.assertFalse(self.decision({"线长":"20cm"},**kwargs)["recommended"])

    def test_ordinary_evidence_cannot_substitute_a_required_interface(self):
        ctx=m2_requirements.build(dict(name="执行器",part="drive",quantity="1",
                      specs=[dict(value="工作电压5V",basis="user")]))
        self.assertEqual(self.decision({"线长":"30cm"},ctx)["status"],"hold")
        self.assertEqual(self.decision({"线长":"30cm","工作电压":"12V"},ctx)["status"],"reject")

    def test_custom_attribute_requires_explicit_same_property(self):
        ctx=m2_requirements.build(dict(name="连接器",part="",quantity="1",
                      specs=[dict(value="一进多出",basis="design")]))
        self.assertEqual(self.decision({"接线方式":"一进多出"},ctx)["status"],"conditional")
        self.assertEqual(self.decision({"一进多出":"不支持"},ctx)["status"],"reject")
        self.assertEqual(self.decision({"一进多出":"支持","商品型号":"其他"},ctx,heading="AA42")["status"],"hold")
        for rows in ({"商品标题":"一进多出"},{"说明":"一进多出"},{"接线方式":"可选一进多出"},
                     {"接线方式":"一进多出","一进多出":"否"},
                     [dict(field="连接方式",value="一进多出"),dict(field="连接方式",value="一进一出")]):
            self.assertEqual(self.decision(rows,ctx)["status"],"hold")

    def test_custom_safety_or_subjective_claim_cannot_become_a_design_match(self):
        for label in ("防爆认证","绝缘耐压","坚固耐用","外形美观"):
            ctx=m2_requirements.build(dict(name="外壳",part="",quantity="1",
                       specs=[dict(value=label,basis="user")]))
            self.assertFalse(self.decision({label:"支持"},ctx)["recommended"])
            self.assertFalse(self.decision({"安装方式":label},ctx)["recommended"])

    def test_concatenated_mass_needs_independent_model_not_a_suffix(self):
        anchor=dict(source_page=1,basis="AA41 机械图",model="AA41")
        self.assertEqual(review.sheet_anchors([anchor],[1],"AA419g（红）"),[anchor])
        for option in ("AA419V","AA419","AA41-X5","AA41180°","AA419GB","AAA419g"):
            self.assertEqual(review.sheet_anchors([anchor],[1],option),[])
        self.assertFalse(review.sheet_anchors([dict(anchor,basis="AA419g")],[1],"AA419g（红）"))
        self.assertFalse(review.column_matches("AA41","AA41-S12"))

    def test_technical_label_repeats_model_only_in_confirmed_column(self):
        row=dict(page=1,heading="AA41",field="AA41工作电压",value="5V",scope="variant")
        check=dict(indices=[1],variant_indices=[1])
        selected="AA419g（红）"
        expected=[dict(field="工作电压",value="5V")]
        self.assertEqual(review.split_evidence([row],check,selected,["AA42"]),(expected,"AA41",[]))
        self.assertEqual(review.split_evidence([row],check,selected,["AA41 9g 蓝"]),([],"",[]))
        other=dict(row,scope="listing")
        self.assertEqual(review.split_evidence([other],check,selected,["AA42"]),([],"",[other]))

    def test_generic_caption_needs_two_sku_reads_and_one_unambiguous_figure(self):
        row=dict(page=1,heading="产品参数",field="板宽",value="17mm",scope="variant")
        anchor=dict(source_page=1,basis="AA41 机械图",model="AA41")
        binding=dict(anchor=1,model="AA41",indices=[1],applicability="model",peers=[])
        check=dict(indices=[1],variant_indices=[1],bindings=[binding])
        def split(data=row,reviews=check,observations=(anchor,),peers=("AA42",)):
            selected="AA41 红"
            anchors=review.sheet_anchors(observations,[1,2],selected)
            return review.split_evidence([data],reviews,selected,peers,anchors=anchors,originals=observations)
        self.assertEqual(split(),([dict(field="板宽",value="17mm")],"AA41",[]))
        empty=([],"",[])
        for label in ("AA42","AA41-S12","AA41/AA42","共用图"):
            self.assertEqual(split(dict(row,heading=label)),empty)
        self.assertEqual(split(dict(row,page=2)),empty)
        self.assertEqual(split(peers=["AA41 黑"]),empty)
        self.assertEqual(split(observations=[anchor,dict(anchor,model="AA42",basis="AA42 图")]),empty)
        for basis in ("AA41/AA42","AA41 系列","AA41-X"):
            self.assertEqual(split(observations=[dict(anchor,basis=basis)]),empty)
        for data in (dict(check,indices=[]),dict(check,variant_indices=[]),
                     dict(check,bindings=[]),dict(check,bindings=[binding,binding]),dict(check,conflict=True)):
            self.assertEqual(split(reviews=data),empty)
        for entry in (dict(binding,anchor=True),dict(binding,indices=[True]),dict(binding,model="AA42"),
                      dict(binding,applicability="group"),dict(binding,peers=[1])):
            self.assertEqual(split(reviews=dict(check,bindings=[entry])),empty)
        for scope in ("drawing","listing"):
            shared=dict(row,scope=scope)
            self.assertEqual(split(shared),([],"",[shared]))
