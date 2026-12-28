"""Host-side action boundaries. No device input, window inspection or network."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from tools import desktop_cuadriver as adapter


class StubError(Exception):
    def __init__(self, code):
        self.error_code = code


class HarnessBoundary(TestCase):
    def setUp(self):
        self.win = Mock(return_value=(78, (-300, 20, 480, 600)))
        self.sent, self.outcomes = [], []
        self.frames = []
        self.metadata = dict(pid=78, window_id=25, window_bounds=dict(x=-296, y=20, width=772, height=576),
                             screenshot_width=772, screenshot_height=576, screenshot_frame_valid=True)
        self.shutdown_calls = 0

        async def shutdown():
            self.shutdown_calls += 1

        async def dispatch(name, wire):
            if name == "get_window_state":
                self.frames.append(json.loads(wire))
                return SimpleNamespace(is_error=False, error_code=None, images=[b"not logged"],
                                       structured_json=json.dumps(dict(self.metadata, capture_id=f"cap-{len(self.frames)}")))
            self.sent.append((name, json.loads(wire)))
            if self.outcomes:
                answer = self.outcomes.pop(0)
                if isinstance(answer, Exception):
                    raise answer
                return answer
            return SimpleNamespace(is_error=False, error_code=None, action=None)

        engine = SimpleNamespace(call_tool=dispatch, shutdown=shutdown)
        sdk = SimpleNamespace(CuaDriver=SimpleNamespace(create=Mock(return_value=engine)),
                              DriverError=SimpleNamespace(Tool=StubError))
        self.guard = Mock()
        for replacement in (patch.object(adapter, "_load_sdk", return_value=sdk),
                            patch.object(adapter, "_window", self.win)):
            replacement.start()
            self.addCleanup(replacement.stop)
        self.driver = adapter.Driver(25, self.guard)
        self.addCleanup(self.driver.close)
        self.guard.reset_mock()

    def test_exact_window_coordinates_text_scroll_and_minimal_trace(self):
        self.driver.click(-120, 125)
        self.driver.type_text("控制板 5 V")
        self.driver.scroll(0, 125, -240)
        self.assertEqual(self.guard.call_count, 5)
        click, typing, scroll = self.sent
        self.assertEqual([name for name, _ in self.sent], ["click", "type_text", "scroll"])
        for _, payload in self.sent:
            self.assertEqual(payload["target"], {"kind": "window", "pid": 78, "window_id": 25})
            self.assertEqual(payload["delivery_mode"], "background")
        self.assertEqual(self.frames, [dict(pid=78, window_id=25, include_screenshot=True,
                                          include_accessibility_tree=False, display_only=False,
                                          max_image_dimension=0)] * 2)
        self.assertEqual((click[1]["x"], click[1]["y"]), (176, 105))
        self.assertEqual(click[1]["capture_id"], "cap-1")
        self.assertEqual((scroll[1]["x"], scroll[1]["y"]), (296, 105))
        self.assertNotIn("capture_id", scroll[1])
        self.assertEqual(typing[1]["text"], "控制板 5 V")
        self.assertEqual(scroll[1]["direction"], "up")
        self.assertNotIn("控制板", str(self.driver.events))
        self.assertNotIn("not logged", str(self.driver.events))

    def test_pixel_refusal_refreshes_context_before_second_attempt(self):
        self.outcomes.append(StubError("background_unavailable"))
        self.driver.click(100, 100)
        self.assertEqual([p["capture_id"] for _, p in self.sent], ["cap-1", "cap-2"])
        self.assertEqual([p["delivery_mode"] for _, p in self.sent], ["background", "foreground"])

    def test_reject_stale_wrong_or_scaled_capture(self):
        for field, invalid in (("pid", 90), ("window_id", 26), ("screenshot_frame_valid", False),
                               ("screenshot_width", 240), ("window_bounds", None)):
            with self.subTest(field=field), patch.dict(self.metadata, {field: invalid}):
                with self.assertRaises(RuntimeError):
                    self.driver.click(10, 90)
        with self.assertRaises(RuntimeError):
            self.driver.click(-298, 28)  # Inside HWND but outside the image.
        self.assertFalse(self.sent)

    def test_explicit_refusal_allows_one_revalidated_foreground_delivery(self):
        self.outcomes.append(StubError("background_unavailable"))
        self.driver.type_text("传感器")
        self.assertEqual(self.guard.call_count, 2)
        self.assertEqual([v["delivery_mode"] for _, v in self.sent], ["background", "foreground"])
        self.assertEqual(self.driver.events[0]["error"], "background_unavailable")
        self.assertFalse(self.driver.events[1]["error"])

    def test_never_replay_if_action_might_have_been_sent(self):
        for state in ("COMMITTED", "UNPROVEN"):
            act = SimpleNamespace(effect=SimpleNamespace(name="PARTIAL"), committed=SimpleNamespace(name=state))
            self.outcomes.append(SimpleNamespace(is_error=True, error_code="background_unavailable", action=act))
            with self.assertRaises(RuntimeError):
                self.driver.click(100, 100)
        self.assertEqual(len(self.sent), 2)

    def test_guard_rechecks_each_attempt_and_can_stop_it(self):
        self.outcomes.append(StubError("background_unavailable"))
        self.guard.side_effect = [None, None, RuntimeError("active tab changed")]
        with self.assertRaisesRegex(RuntimeError, "active tab"):
            self.driver.scroll(2, 34, 180)
        self.assertEqual(len(self.sent), 1)

    def test_reject_changed_window_or_moved_target(self):
        self.win.return_value = (999, self.win.return_value[1])
        with self.assertRaises(RuntimeError):
            self.driver.click(0, 99)
        self.assertFalse(self.sent)
        self.win.side_effect = [(78, (-300, 20, 480, 600)), (78, (25, 35, 425, 435))]
        with self.assertRaises(RuntimeError):
            self.driver.click(100, 100)
        self.assertFalse(self.sent)

    def test_invalid_input_or_window_closure(self):
        for text in ("", "xyz\r\n", "a\tb", " " * 8, "x" * 257):
            with self.assertRaises(ValueError):
                self.driver.type_text(text)
        with self.assertRaises(ValueError):
            self.driver.click(480, 100)
        with self.assertRaises(ValueError):
            self.driver.scroll(5, 5, 0)
        self.driver.close()
        self.driver.close()
        self.assertEqual(self.shutdown_calls, 1)
        with self.assertRaises(RuntimeError):
            self.driver.click(0, 40)
        self.assertFalse(self.sent)
