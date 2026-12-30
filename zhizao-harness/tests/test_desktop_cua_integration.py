"""Production Window/Scope integration with inert document and input endpoints."""
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import quote

sys.path.append(str(Path(__file__).resolve().parents[1] / "tools"))
import desktop_native as win
from desktop_edge import Scope
from desktop_window import Window


HOME = "https://www.taobao.com/"
QUERY = "弹簧推杆"
RESULTS = "https://s.taobao.com/search?q=" + quote(QUERY)
ITEM = "https://item.taobao.com/item.htm?id=345"
DEFAULT = ITEM + "&skuId=901"
OTHER = ITEM + "&skuId=902"
BOX = (0, 80, 1400, 1000)
OPTION = win.Node(50000, "标准款", (810, 450, 915, 480), False, "pressed=false")
ORIGINAL, PRIVATE, DETAIL = (1,), (2,), (3,)


def tabs(active=DETAIL, keys=(ORIGINAL, PRIVATE, DETAIL)):
    return [(key, key == active, None) for key in keys]


class PageContinuity(TestCase):
    def setUp(self):
        self.enterContext(patch.object(win, "Reader"))
        self.enterContext(patch.object(win, "Driver"))
        self.enterContext(patch.object(win, "front"))
        self.enterContext(patch("desktop_window.sleep"))
        w = self.window = Window(123, 456, "Taobao", Mock())
        w.attached = True
        initial = tabs(ORIGINAL, (ORIGINAL, PRIVATE))
        w.edge = Scope(w.site, initial, HOME)
        w.edge.expect("results", QUERY)
        w.return_path = [w.edge.start, w.edge.confirm(initial, RESULTS)]
        w.edge.expect("detail")
        w.return_path.append(w.edge.confirm(tabs(), ITEM))
        w._tabs = Mock(return_value=tabs())
        w.return_report = Mock()
        w.loading_product = ITEM
        w.reader.authorize = w.authorize
        w.reader.hits_node.return_value = True
        self.sent = []

        def click(*point):
            w.guard()  # before hover
            w.guard()  # immediately before the simulated input
            self.sent.append(point)
        w.driver.click.side_effect = click

    def frames(self, *frames):
        # A real Reader authorizes both document endpoints, including the
        # second read after collecting rows from the accessibility tree.
        queue = iter(frames)
        def snapshot():
            start, rows, end = next(queue)
            self.window.reader.authorize(start)
            self.window.reader.authorize(end)
            return BOX, start, rows
        self.window.reader.snapshot.side_effect = snapshot

    def test_default_appears_during_snapshot_only_fresh_frame_is_published(self):
        w = self.window
        self.frames((ITEM, [], DEFAULT), (DEFAULT, [OPTION], DEFAULT))
        self.assertEqual(w.observe(), (BOX, DEFAULT, [OPTION]))
        self.assertEqual(w.reader.snapshot.call_count, 2)
        self.assertEqual(w.last, (BOX, DEFAULT, [OPTION]))
        self.assertFalse(w._observing)
        self.assertEqual(w.edge.current, (DETAIL, DEFAULT))
        self.assertEqual(w.return_path, [(ORIGINAL, HOME), (ORIGINAL, RESULTS), w.edge.current])
        self.assertEqual(w.edge.child_parent(w.return_path), (ORIGINAL, RESULTS))
        w.return_report.assert_called_once()
        self.assertEqual(w.return_report.call_args.args[0], "page_refresh")
        w.driver.click.assert_not_called()
        self.assertFalse(self.sent)

    def test_default_appears_after_hover_cannot_rebind_or_dispatch(self):
        w = self.window
        self.frames((ITEM, [OPTION], ITEM), (ITEM, [OPTION], DEFAULT))
        with self.assertRaisesRegex(win.Hold, "^edge_scope$"):
            w.deliver((BOX, ITEM, [OPTION]), "click", target=OPTION, point=OPTION.center)
        w.reader.hits_node.assert_called_once_with(OPTION, OPTION.center)
        self.assertEqual(w.reader.snapshot.call_count, 2)
        self.assertEqual(w.edge.current, (DETAIL, ITEM))
        self.assertEqual(w.return_path[-1], w.edge.current)
        self.assertIsNone(w.before)
        self.assertFalse(w._observing)
        self.assertFalse(self.sent)
        w.return_report.assert_not_called()

    def test_loading_permission_is_bound_to_the_current_product_only(self):
        w = self.window
        for loading in ("", ITEM + "7"):
            with self.subTest(loading=loading):
                w.loading_product = loading
                self.frames((DEFAULT, [OPTION], DEFAULT))
                with self.assertRaisesRegex(win.Hold, "^edge_scope$"):
                    w.observe()
                self.assertEqual(w.edge.current, (DETAIL, ITEM))
                self.assertIsNone(w.last)
                self.assertFalse(w._observing)
                w.return_report.assert_not_called()

    def test_late_default_does_not_permit_a_second_sku_or_a_different_tab(self):
        w = self.window
        self.frames((DEFAULT, [], DEFAULT), (DEFAULT, [OPTION], DEFAULT))
        locked = w.observe()
        for loading in (ITEM, ""):
            with self.subTest(loading=loading):
                w.loading_product = loading
                self.frames((OTHER, [OPTION], OTHER))
                with self.assertRaisesRegex(win.Hold, "^edge_scope$"):
                    w.observe()
                self.assertIs(w.last, locked)
                self.assertEqual(w.edge.current, (DETAIL, DEFAULT))
                self.assertEqual(w.return_path[-1], w.edge.current)
                self.assertFalse(w._observing)
        w.reader.snapshot.reset_mock()
        w._tabs.return_value = tabs(PRIVATE)
        with self.assertRaisesRegex(win.Hold, "^edge_scope$"):
            w.observe()
        w.reader.snapshot.assert_not_called()
        self.assertIs(w.last, locked)
        self.assertEqual(w.edge.current, (DETAIL, DEFAULT))
        w.return_report.assert_called_once()
        self.assertFalse(self.sent)

    def test_foreground_tab_changes_between_snapshot_and_dispatch(self):
        w = self.window
        self.frames((ITEM, [OPTION], ITEM))
        view = w.observe()
        w.reader.snapshot.reset_mock()
        w._tabs.return_value = tabs(ORIGINAL)
        with self.assertRaisesRegex(win.Hold, "^edge_scope$"):
            w.deliver(view, "click", target=OPTION, point=OPTION.center)
        w.reader.snapshot.assert_not_called()
        self.assertIsNone(w.before)
        self.assertFalse(self.sent)


class BrowserAddressSpelling(TestCase):
    def test_only_chinese_text_and_optional_https_prefix_are_display_variants(self):
        literal = "https://s.taobao.com/search?q=" + QUERY
        for display in (literal, RESULTS, literal.removeprefix("https://"),
                        RESULTS.removeprefix("https://")):
            with self.subTest(display=display):
                self.assertTrue(win.location_equal(RESULTS, display))
                self.assertTrue(win.location_equal(literal, display))
        self.assertTrue(win.location_equal(HOME, "www.taobao.com"))
        self.assertFalse(win.location_equal(RESULTS + "/", RESULTS))

    def test_no_decoding_reserved_bytes_or_origin_or_query_changes(self):
        for escaped, delimiter in (("%26", "&"), ("%2F", "/"), ("%23", "#"),
                                   ("%2B", "+"), ("%3D", "="), ("%20", "+")):
            with self.subTest(escape=escaped):
                left, right = RESULTS + escaped + "x", RESULTS + delimiter + "x"
                self.assertFalse(win.location_equal(left, right))
                self.assertFalse(win.location_equal(right, left))
        for value in (RESULTS.replace("https:", "http:"), RESULTS.replace(".com", ".com.example"),
                      RESULTS + "&page=2", RESULTS + "#x", RESULTS + " ", RESULTS + "\n",
                      RESULTS.replace("search", "search\\"), RESULTS + "杆", None):
            with self.subTest(value=value):
                self.assertFalse(win.location_equal(RESULTS, value))
