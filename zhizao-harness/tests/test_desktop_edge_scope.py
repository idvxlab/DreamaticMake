"""Offline tests for borrowing one existing Edge shopping tab.

Replace desktop_native before loading the module, including on Windows, so the
tests cannot initialise user32, read a real window or dispatch any input.
"""
from importlib.util import module_from_spec, spec_from_file_location
from itertools import count
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch


class Hold(RuntimeError):
    pass


spec = spec_from_file_location("offline_edge", Path(__file__).resolve().parents[1] / "tools/desktop_edge.py")
edge = module_from_spec(spec)
with patch.dict(sys.modules, desktop_native=SimpleNamespace(Hold=Hold)):
    spec.loader.exec_module(edge)

HOME = "https://www.jd.com/"
RESULTS = "https://search.jd.com/Search?keyword=微动开关"
ITEM = "https://item.jd.com/123456.html"
OTHER = "https://item.jd.com/234567.html"
ORIGINAL, PRIVATE, NEW, EXTRA = (1,), (2,), (3,), (4,)


def tabs(active=ORIGINAL, keys=(ORIGINAL, PRIVATE)):
    return [(key, key == active, None) for key in keys]


class ScopeTests(TestCase):
    def setUp(self):
        self.scope = edge.Scope("JD", tabs(), HOME)

    def test_only_unambiguous_home_can_start(self):
        for listing in ([], tabs(None), tabs(keys=(ORIGINAL, ORIGINAL)),
                        tabs(keys=(ORIGINAL, ())), [(ORIGINAL, True, None), (PRIVATE, True, None)]):
            with self.subTest(listing=listing), self.assertRaisesRegex(Hold, "^edge_ambiguous$"):
                edge.Scope("JD", listing, HOME)
        for url in (RESULTS, ITEM, "https://www.taobao.com/", "https://www.jd.com.invalid/"):
            with self.subTest(url=url), self.assertRaisesRegex(Hold, "^edge_not_ready$"):
                edge.Scope("JD", tabs(), url)

    def test_same_tab_search_detail_variant_back_then_next_row(self):
        scope = self.scope
        home = scope.confirm(tabs(), HOME)
        scope.expect("results", "微动开关")
        results = scope.confirm(tabs(), RESULTS)
        scope.expect("detail")
        item = scope.confirm(tabs(), ITEM)
        scope.expect("variant")
        self.assertEqual(scope.confirm(tabs(), ITEM), item)  # in-page selection
        scope.expect("variant")
        variant = scope.confirm(tabs(), OTHER)
        path = [home, results, item, variant]
        for destination in (item, results, home):
            scope.allow_return(destination, path)
            scope.finish_return(tabs(), destination)
            self.assertEqual(scope.current, destination)
            path.pop()
        scope.expect("results", "蜂鸣器")
        with self.assertRaisesRegex(Hold, "^edge_scope$"):
            scope.check(tabs(), RESULTS)
        next_url = "https://search.jd.com/Search?keyword=蜂鸣器"
        self.assertEqual(scope.confirm(tabs(), next_url), (ORIGINAL, next_url))

    def test_new_detail_tab_pins_first_landing_and_only_returns_to_recorded_tab(self):
        scope = self.scope
        scope.expect("results", "微动开关")
        results = scope.confirm(tabs(), RESULTS)
        scope.expect("detail")
        keys = (ORIGINAL, PRIVATE, NEW)
        new = tabs(NEW, keys)
        self.assertEqual(scope.check(new, ITEM), (NEW, ITEM))
        for listing, url in ((new, OTHER), (tabs(ORIGINAL, keys), ITEM), (tabs(), RESULTS)):
            with self.subTest(url=url), self.assertRaisesRegex(Hold, "^edge_scope$"):
                scope.check(listing, url)
        item = scope.confirm(new, ITEM)
        with self.assertRaisesRegex(Hold, "^edge_scope$"):
            scope.check(tabs(ORIGINAL, keys), RESULTS)
        with self.assertRaisesRegex(Hold, "^edge_scope$"):
            scope.allow_return((PRIVATE, RESULTS), [results, item])
        scope.allow_return(results, [results, item])
        with self.assertRaisesRegex(Hold, "^edge_scope$"):
            scope.finish_return(tabs(PRIVATE, keys), results)
        scope.finish_return(tabs(ORIGINAL, keys), results)
        with self.assertRaisesRegex(Hold, "^edge_scope$"):
            scope.check(new, ITEM)

    def test_initial_tracking_redirect_discards_frame_and_stays_on_the_same_item(self):
        scope=self.scope
        scope.expect("results","微动开关")
        scope.confirm(tabs(),RESULTS)
        scope.expect("detail")
        scope.check(tabs(),ITEM+"?utm_source=test")
        with self.assertRaisesRegex(Hold,"edge_scope"):
            scope.check(tabs(),ITEM)
        for unsafe in (OTHER,ITEM+"?skuId=5",ITEM+"?sellerId=5",ITEM+"?itemId=5",
                       ITEM+"?redirect=https://example.org",ITEM+"#sku=5",ITEM+"?order=1"):
            with self.assertRaises(Hold):
                scope.check(tabs(),unsafe,observing=True)
        for url in (ITEM+"?pvid=t",ITEM):
            with self.assertRaisesRegex(Hold,"no_document"):
                scope.check(tabs(),url,observing=True)
        with self.assertRaisesRegex(Hold,"edge_scope"):
            scope.check(tabs(),ITEM+"?pvid=x",observing=True)
        self.assertEqual(scope.confirm(tabs(),ITEM),(ORIGINAL,ITEM))
        with self.assertRaisesRegex(Hold,"edge_scope"):
            scope.check(tabs(),ITEM+"?pvid=x",observing=True)
        scope.expect("variant")
        scope.check(tabs(),OTHER)
        with self.assertRaisesRegex(Hold,"edge_scope"):
            scope.check(tabs(),OTHER+"?pvid=x",observing=True)

    def test_taobao_intermediate_sku_gap_is_observation_only_until_first_landing(self):
        item="https://item.taobao.com/item.htm?id=567"
        old=item+"&skuId=7123"
        new=item+"&skuId=998"
        scope=edge.Scope("Taobao",tabs(),old,allow_detail=True)
        scope.at_entry=False
        scope.expect("variant")
        for transient in (item,item+"&skuId="):
            self.assertEqual(scope.check(tabs(),transient,observing=True),(ORIGINAL,transient))
            self.assertIsNone(scope.landing)
            with self.assertRaisesRegex(Hold,"edge_scope"):
                scope.confirm(tabs(),transient)
            self.assertEqual(scope.current,(ORIGINAL,old))
        self.assertEqual(scope.check(tabs(),new,observing=True),(ORIGINAL,new))
        for other in (item,old,item+"&skuId=111"):
            with self.assertRaisesRegex(Hold,"edge_scope"):
                scope.check(tabs(),other,observing=True)
        self.assertEqual(scope.confirm(tabs(),new),(ORIGINAL,new))
        with self.assertRaisesRegex(Hold,"edge_scope"):
            scope.check(tabs(),item,observing=True)

    def test_rejects_existing_tab_switch_missing_tab_and_multiple_new_tabs(self):
        for pending in (False, True):
            if pending:
                self.scope.expect("results", "微动开关")
            for listing in (tabs(PRIVATE), tabs(keys=(ORIGINAL,)),
                            tabs(NEW, (ORIGINAL, PRIVATE, NEW, EXTRA))):
                with self.subTest(pending=pending, listing=listing), self.assertRaisesRegex(Hold, "^edge_scope$"):
                    self.scope.check_tab(listing)

    def test_no_unrequested_navigation_or_premature_confirmation(self):
        with self.assertRaisesRegex(Hold, "^edge_scope$"):
            self.scope.check(tabs(), RESULTS)
        for kind in ("detail", "variant", "unrecognised"):
            with self.subTest(kind=kind), self.assertRaisesRegex(Hold, "^edge_scope$"):
                self.scope.expect(kind)
        self.scope.expect("results", "微动开关")
        with self.assertRaisesRegex(Hold, "^edge_scope$"):
            self.scope.confirm(tabs(), HOME)
        for url in (ITEM, RESULTS + "&keyword=其他", RESULTS.replace("开关", "电机")):
            with self.subTest(url=url), self.assertRaisesRegex(Hold, "^edge_scope$"):
                self.scope.check(tabs(), url)
        self.assertEqual(self.scope.current, (ORIGINAL, HOME))

    def test_blank_auth_challenge_and_offsite_are_never_accepted_as_results(self):
        self.scope.expect("results", "微动开关")
        for url, reason in (("about:blank", "no_document"), ("https://passport.jd.com/", "signin"),
                            ("https://verify.jd.com/", "verification"), ("https://evil.invalid/", "unknown_origin"),
                            ("https://s.taobao.com/search?q=微动开关", "unknown_origin"),
                            (RESULTS + "&action=buy", "unknown_origin")):
            with self.subTest(url=url), self.assertRaisesRegex(Hold, f"^{reason}$"):
                self.scope.check(tabs(), url)
        self.assertEqual(self.scope.confirm(tabs(), RESULTS), (ORIGINAL, RESULTS))


class AppPathsTests(TestCase):
    def test_only_local_registered_executable_without_flags(self):
        from contextlib import nullcontext
        from pathlib import PureWindowsPath
        reg=SimpleNamespace(HKEY_CURRENT_USER=1,HKEY_LOCAL_MACHINE=2,REG_SZ=1,REG_EXPAND_SZ=2,
                            OpenKey=lambda hive,key:nullcontext(hive))
        with patch.dict(sys.modules,winreg=reg):
            for bad in ('msedge.exe','X:/tools/other.exe','//server/share/msedge.exe',
                        'C:/Browser/msedge.exe --incognito','C:/fake/../msedge.exe'):
                reg.QueryValueEx=lambda h,n:('"C:/Daily Edge/msedge.exe"' if h==1 else bad,1)
                self.assertEqual(list(edge.registered_edge()),[PureWindowsPath('C:/Daily Edge/msedge.exe')])


class AttachTests(TestCase):
    def setUp(self):
        self.win = SimpleNamespace(Hold=Hold, u=SimpleNamespace(GetForegroundWindow=Mock(return_value=42)),
                                   owner=Mock(return_value=7), chrome_windows=Mock(return_value=[42]), front=Mock())
        self.process = Mock(return_value=True)
        self.check = Mock()
        self.window = Mock()
        self.window.reader.document.return_value = (None, None, HOME)
        self.window._tabs.return_value = tabs()
        self.factory = Mock(return_value=self.window)
        # One tick per poll, no waiting and no live COM import.
        for p in (patch.object(edge, "win", self.win), patch.object(edge, "os", SimpleNamespace(name="nt")),
                  patch.object(edge, "edge_process", self.process), patch.object(edge, "sleep"),
                  patch.object(edge, "monotonic", side_effect=count()),
                  patch.dict(sys.modules, comtypes=SimpleNamespace(COMError=type("COMError", (Exception,), {})))):
            p.start()
            self.addCleanup(p.stop)

    def attach(self, polls=1):
        return edge.attach(self.factory, "JD", self.check, timeout=polls + 1)

    def test_attaches_only_after_stable_foreground_home(self):
        self.assertIs(self.attach(), self.window)
        self.factory.assert_called_once_with(42, 7, "JD", self.check)
        self.win.front.assert_called_with(42, 7)
        self.window.guard.assert_called_once()
        self.assertIs(self.window.reader.single_document, True)
        self.assertIs(self.window.reader.authorize, self.window.authorize)
        self.assertIs(self.window.attached, True)
        self.assertEqual(self.window.edge.current, (ORIGINAL, HOME))
        self.assertEqual(self.window.return_path, [])
        self.assertEqual(self.window.reader.document.call_count, 2)
        self.window.reader.snapshot.assert_not_called()

    def test_foreign_process_and_background_window_are_not_opened(self):
        self.process.side_effect = [False, True]
        self.win.chrome_windows.return_value = [99]
        with self.assertRaisesRegex(Hold, "^edge_not_ready$"):
            self.attach(2)
        self.factory.assert_not_called()

    def test_other_documents_never_trigger_tab_or_content_reads(self):
        urls = ("https://private.invalid/", RESULTS, ITEM, "https://passport.jd.com/")
        self.window.reader.document.side_effect = [(None, None, url) for url in urls]
        with self.assertRaisesRegex(Hold, "^edge_not_ready$"):
            self.attach(len(urls))
        self.window._tabs.assert_not_called()
        self.window.reader.snapshot.assert_not_called()

    def test_retries_transient_focus_loss_but_rejects_changed_document(self):
        self.win.front.side_effect = [Hold("focus_changed"), None]
        self.window.reader.document.side_effect = [(None, None, HOME), (None, None, RESULTS)]
        with self.assertRaisesRegex(Hold, "^edge_scope$"):
            self.attach(2)
        self.assertEqual(self.win.front.call_count, 2)
        self.window.reader.snapshot.assert_not_called()

    def test_ambiguous_selection_and_cancellation_stop_without_retry(self):
        self.window._tabs.return_value = tabs(None)
        with self.assertRaisesRegex(Hold, "^edge_ambiguous$"):
            self.attach(3)
        self.check.side_effect = Hold("cancelled")
        with self.assertRaisesRegex(Hold, "^cancelled$"):
            self.attach(3)
        self.win.u.GetForegroundWindow.assert_called_once()
