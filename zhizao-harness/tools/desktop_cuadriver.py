"""Windows actions through trycua's official, in-process Cua Driver SDK.

Prepare with the project's x64 Python on Windows:
    python tools/desktop_cuadriver.py --prepare

No service, browser debugging port, shell tool or full-desktop target is used.
The calling Harness owns target policy, redaction, observations and postchecks.
"""
from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
from hashlib import file_digest
import importlib
import json
from pathlib import Path
import re
import sys
from typing import Callable
from zipfile import ZipFile

VERSION = "0.79.3"
_ROOT = Path(__file__).resolve().parents[1] / ".runs/cua26/driver"
_PKG = _ROOT / "pkg"
_WHEEL = _ROOT / f"cua_driver-{VERSION}-py3-none-win_amd64.whl"
_URL = ("https://files.pythonhosted.org/packages/e5/16/"
        "bc62f930928692056ba914de714ad467ba31406892eac18c0805599f95d9/" + _WHEEL.name)
_DIGEST = "2e04b6e2ae801570ddce48a1d87fa900cc3c8c6bf87e35b46891ace6529e1b6d"


def _check_wheel(path: Path) -> None:
    with path.open("rb") as handle:
        if file_digest(handle, "sha256").hexdigest() != _DIGEST:
            raise RuntimeError("Cua Driver wheel failed the pinned PyPI SHA-256 check")


def _prepare() -> None:
    """Explicit opt-in only. Extract the pinned package locally, without pip or PATH changes."""
    import shutil
    import tempfile
    from urllib.request import urlopen

    _ROOT.mkdir(exist_ok=True, parents=True)
    if not _WHEEL.exists():
        with tempfile.TemporaryDirectory(dir=_ROOT) as temp:
            staged = Path(temp) / _WHEEL.name
            with urlopen(_URL, timeout=90) as source, staged.open("wb") as dest:
                shutil.copyfileobj(source, dest)
            _check_wheel(staged)
            staged.replace(_WHEEL)
    _check_wheel(_WHEEL)
    if not _PKG.exists():
        with tempfile.TemporaryDirectory(dir=_ROOT) as temp, ZipFile(_WHEEL) as archive:
            stage = Path(temp) / "pkg"
            archive.extractall(stage)
            stage.rename(_PKG)


def _load_sdk():
    if sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8:
        raise RuntimeError("Cua Driver experiment requires Windows x64")
    if not _WHEEL.is_file() or not _PKG.is_dir():
        raise RuntimeError("Run tools/desktop_cuadriver.py --prepare first")
    _check_wheel(_WHEEL)
    with ZipFile(_WHEEL) as archive:
        for entry in archive.namelist():
            if not entry.startswith("cua_driver/") or entry.endswith("/"):
                continue
            with archive.open(entry) as source, (_PKG / entry).open("rb") as installed:
                if file_digest(source, "sha256").digest() != file_digest(installed, "sha256").digest():
                    raise RuntimeError("Modified Cua Driver package")
    sys.path.insert(0, str(_PKG))
    try:
        sdk = importlib.import_module("cua_driver")
    finally:
        sys.path.remove(str(_PKG))
    if sdk.__version__ != VERSION or Path(sdk.__file__).resolve() != (_PKG / "cua_driver/__init__.py").resolve():
        raise RuntimeError("Unexpected Cua Driver package already loaded")
    return sdk


def _window(hwnd: int) -> tuple[int, tuple[int, int, int, int]]:
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.GetForegroundWindow.restype = wintypes.HWND
    user.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    prev = user.SetThreadDpiAwarenessContext(-4)  # PMv2, caller supplies physical coordinates.
    if not prev:
        raise RuntimeError("Cua Driver cannot establish physical window coordinates")
    try:
        pid, rect = wintypes.DWORD(), wintypes.RECT()
        if (not user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) or not pid.value
                or not user.GetWindowRect(hwnd, ctypes.byref(rect))
                or user.GetForegroundWindow() != hwnd):
            raise RuntimeError("Cua Driver target window changed or lost focus")
        return pid.value, (rect.left, rect.top, rect.right, rect.bottom)
    finally:
        user.SetThreadDpiAwarenessContext(prev)


def _safe_code(raw: str | None) -> str:
    return raw if isinstance(raw, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", raw) else "driver_error"


def _enum(val):
    return getattr(val, "name", "").lower()


class Driver:
    """One window, one native SDK instance. Never silently retry a possibly sent action."""
    def __init__(self, hwnd: int, guard: Callable[[], None]):
        if type(hwnd) is not int or hwnd <= 0 or not callable(guard):
            raise ValueError("Missing Cua Driver target or guard")
        self.hwnd, self.guard = hwnd, guard
        self._sdk = _load_sdk()
        self.guard()
        self.pid, _ = _window(hwnd)
        self.events: list[dict] = []
        self._runner = asyncio.Runner()
        self._driver = self._sdk.CuaDriver.create(embedded=True)

    def _ground(self, name, bounds, x, y):
        # Pixel tools require the SDK's own action frame, even when the caller
        # already observed the window. Never request the desktop or a file.
        wire = json.dumps(dict(pid=self.pid, window_id=self.hwnd, include_screenshot=True,
                               include_accessibility_tree=False, display_only=False,
                               max_image_dimension=0))
        self.guard()
        try:
            result = self._runner.run(self._driver.call_tool("get_window_state", wire))
            if result.is_error or result.error_code:
                raise RuntimeError("Cua Driver capture: " + _safe_code(result.error_code))
            state = json.loads(result.structured_json)
        except self._sdk.DriverError.Tool as exc:
            raise RuntimeError("Cua Driver capture: " + _safe_code(exc.error_code)) from None
        except (TypeError, ValueError):
            raise RuntimeError("Cua Driver missing window metadata") from None
        if (not isinstance(state, dict) or state.get("pid") != self.pid
                or state.get("window_id") != self.hwnd or not result.images
                or state.get("screenshot_frame_valid") is False or state.get("screenshot_file_path")
                or _window(self.hwnd) != (self.pid, bounds)):
            raise RuntimeError("Cua Driver invalid or changed window capture")
        # Windows may exclude an invisible resize border from the capture.
        # Translate from physical screen pixels using the delivered frame origin.
        frame = state.get("window_bounds")
        if not isinstance(frame, dict):
            raise RuntimeError("Cua Driver missing window bounds")
        origin_x, origin_y, w, h = (frame.get(k) for k in ("x", "y", "width", "height"))
        left, top, right, bottom = bounds
        if (not all(type(n) in (int, float) and float(n).is_integer() for n in (origin_x, origin_y, w, h))
                or not (left <= origin_x <= x < origin_x + w <= right
                        and top <= origin_y <= y < origin_y + h <= bottom)
                or (state.get("screenshot_width"), state.get("screenshot_height")) != (w, h)):
            raise RuntimeError("Cua Driver capture does not match native window pixels")
        args = dict(x=int(x - origin_x), y=int(y - origin_y))
        # 0.79.3 admits capture_id on click only. Scroll uses the fresh frame
        # registered for the exact (pid, window_id) in this SDK instance.
        if name == "click" and state.get("capture_id"):
            args["capture_id"] = state["capture_id"]
        return args

    def _send(self, name: str, *, point=None, **payload):
        if self._driver is None:
            raise RuntimeError("Cua Driver already closed")
        start = None
        for mode in ("background", "foreground"):
            pid, bounds = _window(self.hwnd)
            if pid != self.pid or (start is not None and bounds != start):
                raise RuntimeError("Cua Driver target changed")
            start = bounds
            args = dict(target=dict(kind="window", pid=pid, window_id=self.hwnd),
                        delivery_mode=mode, **payload)
            if point is not None:
                x, y = point
                left, top, right, bottom = bounds
                if type(x) is not int or type(y) is not int or not (left <= x < right and top <= y < bottom):
                    raise ValueError("Cua Driver input outside target")
                args.update(self._ground(name, bounds, x, y))
            wire = json.dumps(args, ensure_ascii=False)
            self.guard()
            try:
                result = self._runner.run(self._driver.call_tool(name, wire))
                act = result.action
                effect, committed = _enum(getattr(act, "effect", None)), _enum(getattr(act, "committed", None))
                code = result.error_code or getattr(getattr(act, "error", None), "code", None)
                failed = result.is_error or bool(code) or effect == "refused" or committed == "not_committed"
                route = _enum(getattr(act, "route", None))
            except self._sdk.DriverError.Tool as exc:
                code, failed, effect, committed, route = exc.error_code, True, "", "", ""
            except Exception as exc:
                raise RuntimeError("Cua Driver failure: " + type(exc).__name__) from None
            reason = _safe_code(code) if failed else ""
            self.events.append(dict(tool=name, mode=mode, route=route, effect=effect, committed=committed,
                                    error=reason))
            if not failed:
                # A dispatch is not proof of success. The Harness must inspect the resulting state.
                return
            # Official native SDK protocol. Only a refusal with no prior dispatch can be retried.
            if not (mode == "background" and reason == "background_unavailable"
                    and committed in ("", "not_committed") and effect in ("", "refused")):
                raise RuntimeError("Cua Driver " + name + " " + mode + ": " + reason)

    def click(self, x: int, y: int):
        self._send("click", point=(x, y), button="left", count=1)

    def type_text(self, text: str):
        if not isinstance(text, str) or not text.strip() or len(text) > 256 or not text.isprintable():
            raise ValueError("Cua Driver expects a single printable query")
        self._send("type_text", text=text, literal=True)

    def scroll(self, x: int, y: int, dy: int):
        if type(dy) is not int or not dy:
            raise ValueError("Cua Driver requires nonzero pixels for scrolling")
        self._send("scroll", point=(x, y), direction="down" if dy > 0 else "up", by="line",
                   amount=min(50, max(1, round(abs(dy) / 100))))

    def close(self):
        if self._driver is not None:
            driver, self._driver = self._driver, None
            try:
                self._runner.run(driver.shutdown())
            finally:
                self._runner.close()


async def _probe():
    sdk = _load_sdk()
    driver = sdk.CuaDriver.create(embedded=True)
    try:
        tools = json.loads(await driver.list_tools_json())["tools"]
        names = {t["name"] for t in tools}
        if not names.issuperset(("get_window_state", "click", "scroll", "type_text")):
            raise RuntimeError("Native tools unavailable")
        print(json.dumps(dict(version=sdk.__version__, wheel_sha256=_DIGEST, tools=len(tools))))
    finally:
        await driver.shutdown()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true", help="Download the official local Windows x64 SDK")
    if parser.parse_args().prepare:
        _prepare()
    asyncio.run(_probe())
