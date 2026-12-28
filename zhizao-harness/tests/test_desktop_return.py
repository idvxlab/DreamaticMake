"""Pure state-machine tests. No real browser, keyboard, marketplace or account."""
from collections import deque
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT), str(ROOT / "tools"), *sys.path]):
    import desktop_return as nav
    import desktop_window as native
    from desktop_edge import Scope
    from desktop_native import Hold, Node

A, B, C, OTHER = (1,), (2,), (3,), (7,)
HOME = "https://www.jd.com/"
LIST = "https://search.jd.com/Search?keyword=abc"
PRODUCT = "https://item.jd.com/123.html"
VARIANT = "https://item.jd.com/124.html"
BOX = (0, 72, 1400, 800)


def page(url, text="商品"):
    return BOX, url, [Node(50020, text, (12, 150, 300, 190), False, "")]


class FakeWindow:
    """Navigation is possible only via a staged response to a single permitted action."""
    def __init__(self, path, site="JD"):
        self.return_path = list(path)
        self.site, self.attached = site, True
        self.home = (*path[0], "abc")
        self.previous_query = ""
        self.line_tab, url = self.return_path[-1]
        self.selected, self.last = self.line_tab, page(url)
        self.pages = {key: page(url) for key, url in path}
        self.pages[OTHER] = page("https://unrelated.invalid/")
        self.history = deque()
        self.allowed = set()
        self.done = []
        self.actions = []
        self.check = Mock()
        self.driver = SimpleNamespace(back=self.back)
        self._open_home_tab = Mock(side_effect=AssertionError("never open a tab"))
        self.interrupt = None

    def guard(self):
        self.check()

    def guard_source(self,source):
        self.guard()
        if (self.selected,self.last[1])!=source:
            raise Hold("target_changed")

    def observe(self):
        self.guard()
        if self.interrupt:
            self.interrupt()
        self.last = self.pages[self.selected]
        if isinstance(self.last, Exception):
            raise self.last
        return self.last

    def _batch_tabs(self):
        self.guard()
        return [(k, k == self.selected, SimpleNamespace(Select=lambda k=k: self.select(k)))
                for k in self.pages], self.selected

    def _public_view(self, expected=None):
        view = self.observe()
        status = nav.classify(view[1], view[2], self.site)
        if status not in nav.SAFE_PAGES:
            raise Hold(status)
        if not view[2] or expected and view[:2] != expected[:2]:
            raise Hold("target_changed")
        return view, status

    def allow_return(self, key, url):
        self.allowed.add((key, url))

    def finish_return(self, key, url):
        assert (key, url) in self.allowed
        self.allowed.clear()
        self.done.append((key, url))

    def select(self, key):
        assert key != self.selected and key != OTHER
        self.actions.append(("select", key))
        self.selected = key

    def back(self):
        self.actions.append(("back", self.selected))
        if self.history:
            dest = self.history.popleft()
            self.pages[self.selected] = page(dest) if isinstance(dest, str) else dest


class Return(TestCase):
    def setUp(self):
        self.clock = 0
        def advance(delta):
            self.clock += delta
        self.enterContext(patch.object(nav, "sleep", advance))
        self.enterContext(patch.object(nav, "monotonic", lambda: self.clock))

    def scoped(self,path):
        """The native close is mocked. Keep actual ownership and return guards."""
        w=FakeWindow(path[:1])
        w.edge=Scope(w.site,w._batch_tabs()[0],HOME)
        w._tabs=lambda:w._batch_tabs()[0]
        w.h=w.pid=1
        w.reader=SimpleNamespace(a=SimpleNamespace(GetFocusedElement=lambda:None))
        w.interrupt=lambda:w.edge.check(w._tabs(),w.pages[w.selected][1])
        w.allow_return=lambda *page:w.edge.allow_return(page,w.return_path)
        w.finish_return=lambda *page:w.edge.finish_return(w._tabs(),page)
        w.close_child=lambda *a:native.Window.close_child(w,*a)
        self.enterContext(patch.object(native.win,"front",lambda *args:None))
        def command(key):
            def invoke():
                assert key==w.selected and key not in (OTHER,A)
                w.actions.append(("close",key))
                del w.pages[key]
                w.selected=w.edge.children[key][0]
            return invoke
        w._tab_close_command=command
        for i,(key,url) in enumerate(path[1:]):
            w.edge.expect(("results","detail","variant")[i],"abc")
            w.line_tab=w.selected=key
            w.pages[key]=w.last=page(url)
            w.return_path.append(w.edge.confirm(w._tabs(),url))
        return w

    def test_close_confirmed_children_leaf_first_preserve_all_original_tabs(self):
        sku=(4,)
        for path,events in (
                ([(A,HOME),(B,LIST),(C,PRODUCT),(sku,VARIANT)],
                 [("close",sku),("close",C),("close",B)]),
                ([(A,HOME),(B,LIST),(C,PRODUCT),(C,VARIANT)],[("close",C),("close",B)]),
                ([(A,HOME),(B,LIST),(B,PRODUCT)],[("close",B)]),
                ([(A,HOME),(A,LIST),(B,PRODUCT),(B,VARIANT)],[("close",B),("back",A)])):
            with self.subTest(path=path):
                w=self.scoped(path)
                w.history.append(HOME)
                nav.next_line(w,Mock())
                self.assertEqual(w.actions,events)
                self.assertEqual(w.edge.known,{A,OTHER})
                self.assertEqual(set(w.pages),{A,OTHER})
                self.assertEqual(w.edge.current,(A,HOME))
                self.assertEqual(w.edge.children,{})
                self.assertEqual(w.previous_query,"abc")
                self.assertFalse(w.edge.closing)
                w._open_home_tab.assert_not_called()

    def test_multiple_items_and_candidates_never_accumulate_owned_tabs(self):
        w=self.scoped([(A,HOME)])
        for _ in range(11):
            w.edge.expect("results","abc")
            w.selected=B
            w.pages[B]=w.last=page(LIST)
            w.return_path.append(w.edge.confirm(w._tabs(),LIST))
            for __ in range(3):
                w.edge.expect("detail")
                w.selected=C
                w.pages[C]=w.last=page(PRODUCT)
                w.return_path.append(w.edge.confirm(w._tabs(),PRODUCT))
                self.assertTrue(nav.return_results(w,B,w.last))
                self.assertEqual(w.edge.known,{A,B,OTHER})
            w.line_tab=B
            nav.next_line(w,Mock())
            self.assertEqual(w.edge.known,{A,OTHER})
        self.assertEqual(w.actions.count(("close",C)),33)
        self.assertEqual(w.actions.count(("close",B)),11)
        self.assertEqual(len(w.actions),44)

    def test_no_close_control_keeps_tab_and_selects_only_the_recorded_parent(self):
        w=self.scoped([(A,HOME),(B,LIST),(C,PRODUCT)])
        w._tab_close_command=lambda key:None
        w.return_report=Mock()
        nav.return_results(w,B,w.last)
        self.assertEqual(w.actions,[("select",B)])
        self.assertEqual(w.edge.known,{A,B,C,OTHER})
        self.assertFalse(w.edge.closing)
        self.assertEqual(w.return_report.call_args.args[0],"kept_tab")

    def test_only_one_enabled_close_button_on_the_exact_selected_native_tab(self):
        uia=SimpleNamespace(UIA_InvokePatternId=3,IUIAutomationInvokePattern=object())
        self.enterContext(patch.dict(sys.modules,{"comtypes.client":SimpleNamespace(GetModule=lambda _:uia)}))
        for mode in ("explicit","shortcut","inactive","other_parent","duplicate","purchase",
                     "disabled","offscreen","no_pattern","wrong_tab","ambiguous"):
            with self.subTest(mode=mode):
                w=object.__new__(native.Window)
                tab=Mock(CurrentIsEnabled=True,CurrentIsOffscreen=False)
                button=Mock(CurrentIsEnabled=mode!="disabled",CurrentIsOffscreen=mode=="offscreen",
                            CurrentName={"shortcut":"Close tab (Ctrl+W)","purchase":"关闭后下单"}.get(mode,"关闭选项卡"))
                buttons=tab.FindAll.return_value
                buttons.Length=2 if mode=="duplicate" else 1
                buttons.GetElement.return_value=button
                command=button.GetCurrentPattern.return_value.QueryInterface.return_value.Invoke
                if mode=="no_pattern":
                    button.GetCurrentPattern.return_value=None
                w.reader=Mock()
                w.reader.a.CompareElements.return_value=mode!="other_parent"
                forbidden=Mock()
                w._browser_tabs=lambda:[(A,mode=="ambiguous",None,forbidden),
                    (C if mode!="wrong_tab" else B,mode!="inactive",None,tab)]
                if mode in ("inactive","wrong_tab","ambiguous"):
                    with self.assertRaisesRegex(Hold,"target_changed"):
                        w._tab_close_command(C)
                else:
                    invoke=w._tab_close_command(C)
                    if mode in ("explicit","shortcut"):
                        invoke()
                        command.assert_called_once()
                    else:
                        self.assertIsNone(invoke)
                        command.assert_not_called()
                    self.assertEqual(tab.FindAll.call_args.args[0],2)
                forbidden.FindAll.assert_not_called()

    def test_preexisting_tab_and_failed_landing_are_never_disposable(self):
        w=self.scoped([(A,HOME),(A,LIST)])
        self.assertFalse(w.close_child((A,LIST),(A,HOME)))
        w.edge.expect("detail")
        w.selected=C
        w.pages[C]=w.last=page(PRODUCT)
        w.edge.check(w._tabs(),PRODUCT)
        w.return_path.append(w.edge.discard(w._tabs(),PRODUCT,w.return_path))
        self.assertTrue(nav.return_results(w,A,w.last))
        self.assertEqual(w.actions,[("select",A)])
        self.assertIn(C,w.pages)
        self.assertFalse(w.edge.children)

    def test_interrupted_return_or_unverified_edit_never_closes(self):
        for problem in ("focus","account","edit","verification","select","new_tab","changed"):
            with self.subTest(problem=problem):
                w=self.scoped([(A,HOME),(B,LIST),(C,PRODUCT)])
                original=w._tab_close_command
                def guard(source):
                    w._public_view(w.last)
                    if (w.selected,w.last[1])!=source:
                        raise Hold("target_changed")
                w.guard_source=guard
                def command(key):
                    if problem=="focus":
                        w.guard_source=Mock(side_effect=Hold("focus_changed"))
                    if problem=="account":
                        w.pages[key]=page(PRODUCT,"账号异常")
                    if problem=="verification":
                        w.pages[key]=page(PRODUCT,"请完成验证")
                    if problem=="select":
                        w.selected=B
                    if problem=="new_tab":
                        w.pages[(99,)]=page(PRODUCT)
                    if problem=="changed":
                        w.pages[key]=page(VARIANT)
                    if problem=="edit":
                        w.reader.a.GetFocusedElement=lambda:SimpleNamespace(
                            CurrentHasKeyboardFocus=True,CurrentControlType=50004)
                    return original(key)
                w._tab_close_command=command
                with self.assertRaises(Hold):
                    nav.next_line(w,Mock())
                self.assertFalse(w.actions)
                self.assertIn(C,w.pages)

    def test_ambiguous_close_never_triggers_a_second_command_or_reads_an_unrelated_tab(self):
        for problem in ("no_change","unrelated","missing","selected","wrong_query","gate"):
            with self.subTest(problem=problem):
                w=self.scoped([(A,HOME),(B,LIST),(C,PRODUCT)])
                def command(key):
                    def invoke():
                        w.actions.append(("close",key))
                        if problem=="no_change":
                            return
                        if problem!="selected":
                            del w.pages[key]
                        w.selected=OTHER if problem=="unrelated" else B
                        if problem=="missing":
                            del w.pages[OTHER]
                        if problem=="wrong_query":
                            w.pages[B]=page(LIST+"2")
                        if problem=="gate":
                            w.pages[B]=page(LIST,"请完成验证")
                    return invoke
                w._tab_close_command=command
                check=w.interrupt
                def guard():
                    w.edge.check_tab(w._tabs())
                    self.assertNotEqual(w.selected,OTHER)
                    check()
                w.interrupt=guard
                with self.assertRaises(Hold):
                    nav.next_line(w,Mock())
                self.assertEqual(w.actions,[("close",C)])

    def test_same_tab_returns_between_cards_then_reuses_own_search_form(self):
        w = FakeWindow([(A, HOME), (A, LIST), (A, PRODUCT)])
        w.history.extend([LIST, HOME, "https://unrelated.invalid/"])
        self.assertTrue(nav.return_results(w, A, w.last))
        self.assertEqual(w.return_path, [(A, HOME), (A, LIST)])
        self.assertEqual(w.previous_query, "")
        nav.next_line(w, Mock())
        self.assertEqual(w.actions, [("back", A)] * 2)
        self.assertEqual(w.done, [(A, LIST), (A, HOME)])
        self.assertEqual(list(w.history), ["https://unrelated.invalid/"])
        self.assertEqual(w.return_path, [(A, HOME)])
        self.assertEqual(w.previous_query, "abc")
        w._open_home_tab.assert_not_called()

    def test_sku_push_and_replace_history_entries(self):
        for history in ([PRODUCT, LIST], [LIST]):
            with self.subTest(history=history):
                w = FakeWindow([(A, HOME), (A, LIST), (A, PRODUCT), (A, VARIANT)])
                w.history.extend(history)
                self.assertTrue(nav.return_results(w, A, w.last))
                self.assertEqual(w.actions, [("back", A)] * len(history))
                self.assertEqual(w.return_path[-1], (A, LIST))
                self.assertFalse(w.allowed)

    def test_edge_scope_tracks_real_return_permissions_and_clears_them(self):
        w = FakeWindow([(A, HOME), (A, LIST), (A, PRODUCT), (A, VARIANT)])
        tabs = lambda: w._batch_tabs()[0]
        scope = Scope(w.site, tabs(), HOME)
        for kind, url in (("results", LIST), ("detail", PRODUCT), ("variant", VARIANT)):
            scope.expect(kind, "abc")
            scope.confirm(tabs(), url)
        w.interrupt = lambda: scope.check(tabs(), w.pages[w.selected][1])
        w.allow_return = lambda *page: scope.allow_return(page, w.return_path)
        w.finish_return = lambda *page: scope.finish_return(tabs(), page)
        w.history.extend([LIST, HOME])
        nav.next_line(w, Mock())
        self.assertEqual(scope.current, (A, HOME))
        self.assertEqual(w.return_path, [(A, HOME)])
        self.assertFalse(scope.returns)
        with self.assertRaisesRegex(Hold, "edge_scope"):
            scope.check(tabs(), LIST)

    def test_opened_tabs_select_only_pinned_results_and_original_home(self):
        w = FakeWindow([(A, HOME), (B, LIST), (C, PRODUCT)])
        self.assertTrue(nav.return_results(w, B, w.last))
        w.line_tab = B
        nav.next_line(w, Mock())
        self.assertEqual(w.actions, [("select", B), ("select", A)])
        self.assertEqual(w.previous_query, "abc")
        self.assertEqual(len(w.pages), 4)

    def test_same_tab_results_new_detail_needs_one_back_only(self):
        w = FakeWindow([(A, HOME), (A, LIST), (B, PRODUCT), (B, VARIANT)])
        w.history.append(HOME)
        nav.next_line(w, Mock())
        self.assertEqual(w.actions, [("select", A), ("back", A)])
        self.assertEqual(w.done, [(A, LIST), (A, HOME)])

    def test_search_opened_new_tab_skips_intervening_products(self):
        w = FakeWindow([(A, HOME), (B, LIST), (B, PRODUCT)])
        nav.next_line(w, Mock())
        self.assertEqual(w.actions, [("select", A)])
        self.assertEqual(w.return_path, [(A, HOME)])

    def test_already_home_never_goes_back(self):
        w = FakeWindow([(A, HOME)])
        nav.next_line(w, Mock())
        self.assertEqual(w.previous_query, "abc")
        self.assertFalse(w.actions)

    def test_taobao_and_tmall_own_exact_result_and_sku(self):
        home = "https://www.taobao.com/"
        results = "https://s.taobao.com/search?q=abc"
        w = FakeWindow([(A, home), (A, results), (A, "https://detail.tmall.com/item.htm?id=42&skuId=1"),
                        (A, "https://detail.tmall.com/item.htm?id=42&skuId=2")], "Taobao")
        w.history.extend([results, home])
        nav.next_line(w, Mock())
        self.assertEqual(w.done, [(A, results), (A, home)])

    def test_stale_page_wrong_query_or_unconfirmed_tab_never_dispatches(self):
        for name in ("switch", "manual", "query", "unconfirmed", "scope", "missing", "pin",
                     "unbound", "bad_site", "changed", "missing_home", "duplicate"):
            with self.subTest(name=name):
                w = FakeWindow([(A, HOME), (B, LIST), (C, PRODUCT)])
                if name == "switch": w.selected = B
                if name == "manual": w.pages[C] = page(VARIANT)
                if name == "query": w.return_path[1] = (B, LIST + "2")
                if name == "unconfirmed": w.return_path.pop()
                if name == "scope": w.check.side_effect = Hold("scope_changed")
                if name == "missing": del w.pages[B]
                if name == "unbound": w.attached = False
                if name == "bad_site": w.return_path[1] = (B, "https://s.taobao.com/search?q=abc")
                if name == "changed": w.return_path[2] = (A, PRODUCT)
                if name == "missing_home": w.home = None
                if name == "duplicate": w.return_path.append((C, PRODUCT))
                with self.assertRaises(Hold):
                    nav.return_results(w, OTHER if name == "pin" else B, w.last)
                self.assertFalse(w.actions)

    def test_recheck_guards_before_first_dispatch(self):
        for reason in ("focus_changed", "user_input", "scope_changed", "cancelled"):
            with self.subTest(reason=reason):
                w = FakeWindow([(A, HOME), (A, LIST)])
                w.interrupt = Mock(side_effect=[None, Hold(reason)])
                with self.assertRaisesRegex(Hold, reason):
                    nav.next_line(w, Mock())
                self.assertEqual(w.actions, [])

    def test_late_failure_or_unexpected_destination_never_invites_another_back(self):
        for dest, reason in ((page(LIST, "您的账号异常"), "account_abnormal"),
                             (page(LIST, "访问过于频繁"), "restricted"),
                             (page(LIST, "当前页面异常"), "page_error"),
                             (page(LIST, "请完成验证"), "verification"),
                             ("https://passport.jd.com/login","signin"),
                             ("https://unrelated.invalid/", "unknown_origin"),
                             (LIST + "&page=3", "target_changed"),
                             (HOME, "target_changed"), (VARIANT, "target_changed"),
                             (Hold("focus_changed"), "focus_changed")):
            with self.subTest(dest=dest):
                w = FakeWindow([(A, HOME), (A, LIST), (A, PRODUCT)])
                w.history.extend([dest, HOME])
                with self.assertRaisesRegex(Hold, reason):
                    nav.next_line(w, Mock())
                self.assertEqual(w.actions, [("back", A)])
                self.assertEqual(w.previous_query, "")
                self.assertFalse(w.done)

    def test_owner_changed_since_confirm_or_account_warning(self):
        for case in ("lost", "notice", "other"):
            with self.subTest(case=case):
                w = FakeWindow([(A, HOME), (B, LIST)])
                if case == "lost": w.line_tab = None
                if case == "notice": w.pages[B] = page(LIST, "账号异常")
                if case == "other": w.line_tab = OTHER
                with self.assertRaises(Hold):
                    nav.next_line(w, Mock())
                self.assertEqual(w.actions, [])

    def test_stale_background_tab_never_used_for_input(self):
        w = FakeWindow([(A, HOME), (B, LIST), (C, PRODUCT)])
        w.pages[B] = page(LIST + "2")
        with self.assertRaisesRegex(Hold, "target_changed"):
            nav.return_results(w, B, w.last)
        self.assertEqual(w.actions, [("select", B)])
        self.assertFalse(w.done)

    def test_never_retries_a_back_if_page_stays_or_is_loading(self):
        for stuck in (None, "about:blank", Hold("no_document")):
            w = FakeWindow([(A, HOME), (A, LIST)])
            if stuck:
                w.history.append(stuck)
            with self.assertRaisesRegex(Hold, "timeout"):
                nav.next_line(w, Mock())
            self.assertEqual(w.actions, [("back", A)])
