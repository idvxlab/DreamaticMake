"""Verify the HCU wire and guard without starting HCU or touching any windows."""
import io
import json
import subprocess
from unittest import TestCase
from unittest.mock import Mock, patch

from tools import desktop_hcu as hcu


class DeviceBoundary(TestCase):
    def start(self, responses=("hcu-window-v1",), guard=None):
        child = self.child = Mock()
        child.stdin, child.stdout = io.BytesIO(), io.BytesIO(("\r\n".join(responses) + "\r\n").encode())
        child.poll.return_value = None
        with patch.object(hcu, "_start", return_value=child) as launch:
            driver = hcu.Driver(123, guard or Mock())
        launch.assert_called_once_with(123)
        self.addCleanup(driver.close)
        return driver

    def test_physical_point_text_and_scroll_guards(self):
        positions = []
        driver = self.start(["hcu-window-v1"] + ["emitted"] * 4,
                            lambda: positions.append(len(self.child.stdin.getvalue().splitlines())))
        driver.click(-511, 235)
        driver.type_text("M3 小螺钉")
        driver.scroll(-513, 238, 330)
        driver.scroll(-513, 238, -240)
        self.assertEqual(positions, [0, 1, 2, 3])
        self.assertEqual(list(map(json.loads, self.child.stdin.getvalue().splitlines())), [
            {"Op": "click", "X": -511, "Y": 235},
            {"Op": "type", "Text": "M3 小螺钉"},
            {"Op": "scroll", "X": -513, "Y": 238, "Dy": 360},
            {"Op": "scroll", "X": -513, "Y": 238, "Dy": -240},
        ])
        self.assertNotIn("螺钉", str(driver.events))

    def test_guard_refusal_sends_nothing(self):
        driver = self.start(guard=Mock(side_effect=RuntimeError("cancelled")))
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            driver.click(2, 3)
        self.assertEqual(self.child.stdin.getvalue(), b"")

    def test_invalid_requests_never_sent(self):
        with patch.object(hcu, "_start") as launch:
            for invalid in [0, -1, None, True]:
                with self.assertRaises(ValueError):
                    hcu.Driver(invalid, Mock())
            launch.assert_not_called()
        driver = self.start()
        for invalid in ("", "  ", "\n", "mouse\r", "two\tfields", "a" * 97, "a\x00b"):
            with self.assertRaises(ValueError):
                driver.type_text(invalid)
        with self.assertRaises(ValueError):
            driver.scroll(1, 2, 0)
        with self.assertRaises(ValueError):
            driver.click(1.0, 3)
        with self.assertRaises(ValueError):
            driver.click(2**31, 4)
        self.assertEqual(self.child.stdin.getvalue(), b"")

    def test_target_change_or_partial_input_is_terminal(self):
        for reason in ("target_changed", "desktop_input_failed_possibly_partial"):
            driver = self.start(["hcu-window-v1", reason])
            with self.assertRaisesRegex(RuntimeError, reason):
                driver.click(5, 3)
            with self.assertRaisesRegex(RuntimeError, "closed"):
                driver.click(5, 3)
            self.child.wait.assert_called_once()
            self.assertFalse(driver.events)

    def test_crash_or_invalid_handshake_closes_host(self):
        with self.assertRaisesRegex(RuntimeError, "bad_response"):
            self.start(["sensitive diagnostic details"])
        self.child.wait.assert_called_once()
        driver = self.start()
        with self.assertRaisesRegex(RuntimeError, "host_disconnected"):
            driver.type_text("12V")
        self.child.wait.assert_called_once()

    def test_cleanup_idempotent_after_timeout(self):
        driver = self.start()
        self.child.wait.side_effect = [subprocess.TimeoutExpired("host", 1), 0]
        driver.close()
        driver.close()
        self.child.kill.assert_called_once()
        self.assertTrue(self.child.stdin.closed)
        self.assertTrue(self.child.stdout.closed)
