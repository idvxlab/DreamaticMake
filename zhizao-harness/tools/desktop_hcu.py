"""Window-bound Microsoft HCU Windows actions. Use --prepare to build locally.

The stock GUI RPC captures every monitor, including unrelated applications.
We link a narrow entry point into the pinned, unmodified Microsoft provider and
use its actual NativeDesktop routines. No screenshot, AX observation, automatic
fallback, clipboard, hotkeys, or model is embedded here. Harness must inspect
the target window after each dispatch before claiming any UI success.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
from typing import Callable

VERSION = "1.0.1"
REVISION = "3dce91a97018837ea4bf5522924e6851ec2cb4a0"
_ROOT = Path(__file__).resolve().parents[1] / ".runs/cua26/hcu"
_HOST = _ROOT / "host/computer-use-windows-provider.exe"
_PROTOCOL = "hcu-window-v1"


def _child_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "SystemDrive", "COMSPEC")
           if k in os.environ}
    env.update(TEMP=str(_ROOT / "temp"), TMP=str(_ROOT / "temp"),
               DOTNET_BUNDLE_EXTRACT_BASE_DIR=str(_ROOT / "bundle"),
               DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_EnableDiagnostics="0")
    return env


def _start(hwnd: int) -> subprocess.Popen:
    if sys.platform != "win32" or not _HOST.is_file():
        raise RuntimeError("Microsoft HCU requires a local Windows x64 build. Run desktop_hcu.py --prepare")
    return subprocess.Popen([str(_HOST), str(hwnd)], cwd=_HOST.parent, env=_child_env(),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)


def _read_replies(stream, replies: queue.Queue) -> None:
    try:
        for raw in iter(stream.readline, b""):
            replies.put(raw.decode("ascii", errors="replace").strip())
    finally:
        replies.put("host_disconnected")


def _point(x: int, y: int) -> dict:
    if any(type(n) is not int or not -(2**31) <= n < 2**31 for n in (x, y)):
        raise ValueError("Invalid HCU screen point")
    return {"X": x, "Y": y}


class Driver:
    def __init__(self, hwnd: int, guard: Callable[[], None]):
        if type(hwnd) is not int or not 0 < hwnd < 2**63 or not callable(guard):
            raise ValueError("Invalid HCU target")
        self._guard = guard
        self._lock = threading.RLock()
        self._replies = queue.Queue()
        self.events = []
        self._child = _start(hwnd)
        self._thread = threading.Thread(target=_read_replies, args=(self._child.stdout, self._replies),
                                        name="hcu-ack", daemon=True)
        self._thread.start()
        self._expect(_PROTOCOL)

    def _expect(self, expected: str):
        try:
            ack = self._replies.get(timeout=22)
        except queue.Empty:
            ack = "timeout_unknown_state"
        if ack != expected:
            self.close()
            code = ack if re.fullmatch("[a-z_0-9]{1,96}", ack) else "bad_response"
            raise RuntimeError("HCU " + code)

    def _dispatch(self, op: str, **fields):
        packet = (json.dumps({"Op": op, **fields}, ensure_ascii=False) + "\n").encode("utf-8")
        with self._lock:
            if self._child is None or self._child.poll() is not None:
                raise RuntimeError("HCU closed")
            self._guard()
            try:
                self._child.stdin.write(packet)
                self._child.stdin.flush()
            except OSError:
                self.close()
                raise RuntimeError("HCU write_failed_unknown_state") from None
            self._expect("emitted")
            self.events.append(dict(tool=op, route="hcu_native_desktop", effect="emitted"))

    def click(self, x: int, y: int):
        self._dispatch("click", **_point(x, y))

    def type_text(self, text: str):
        if not isinstance(text, str) or not text.strip() or len(text) > 96 or not text.isprintable():
            raise ValueError("Invalid HCU query")
        self._dispatch("type", Text=text)

    def scroll(self, x: int, y: int, dy: int):
        if type(dy) is not int or not dy:
            raise ValueError("Invalid HCU scroll delta")
        ticks = max(1, min(5, round(min(abs(dy), 600) / 110)))
        self._dispatch("scroll", **_point(x, y), Dy=ticks * (120 if dy > 0 else -120))

    def close(self):
        with self._lock:
            child, self._child = self._child, None
            if child is None:
                return
            try:
                child.stdin.close()
            except OSError:
                pass
            try:
                child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)
            self._thread.join(timeout=1)
            child.stdout.close()


# The entry point is built next to upstream sources, so the original project's
# PMv2 setup, target architecture and internal method signatures are checked by
# the compiler. It adds no network listener and exposes no general-purpose RPC.
_BRIDGE = r'''using System.Drawing;
using System.Text;
using System.Text.Json;
using System.Windows.Forms;

namespace ComputerUse.Windows.Runtime;

// Narrow entry point compiled alongside the unmodified Microsoft HCU Windows provider.
// The public GUI protocol captures the full desktop. This host does no capture.
internal static class HarnessWindowHost
{
    private sealed record Command(string Op, int X = 0, int Y = 0, int Dy = 0, string Text = "");
    [STAThread]
    private static int Main(string[] args)
    {
        Console.InputEncoding = Console.OutputEncoding = new UTF8Encoding(false);
        if (!Application.SetHighDpiMode(HighDpiMode.PerMonitorV2))
            return 3;
        if (args is ["--probe"])
        {
            Console.WriteLine("hcu-window-v1");
            return 0;
        }
        if (args.Length != 1 || !long.TryParse(args[0], out var id) || id <= 0)
            return 2;
        var hwnd = (nint)id;
        if (!NativeDesktop.TryGetWindowProcessId(hwnd, out var pid)
            || NativeDesktop.RootWindow(hwnd) != hwnd)
            return 4;
        Console.WriteLine("hcu-window-v1");
        while (Console.ReadLine() is string line)
        {
            try
            {
                var cmd = JsonSerializer.Deserialize<Command>(line);
                if (cmd is null || cmd.Op is not ("click" or "scroll" or "type"))
                    return 5;
                if (cmd.Op == "type" && (string.IsNullOrWhiteSpace(cmd.Text)
                    || cmd.Text.Length > 512 || cmd.Text.Any(char.IsControl)))
                    return 6;
                if (!NativeDesktop.TryGetWindowProcessId(hwnd, out var currentPid) || currentPid != pid
                    || (cmd.Op != "type" && NativeDesktop.RootWindow(
                        NativeDesktop.WindowAtPoint(new Point(cmd.X, cmd.Y))) != hwnd)
                    || NativeDesktop.ForegroundWindow() != hwnd)
                {
                    Console.WriteLine("target_changed");
                    return 7;
                }
                switch (cmd.Op)
                {
                    case "click": NativeDesktop.Click(cmd.X, cmd.Y, "left", 1); break;
                    case "type": NativeDesktop.TypeText(cmd.Text, hwnd); break;
                    case "scroll": NativeDesktop.Scroll(cmd.X, cmd.Y, 0, cmd.Dy / 120.0); break;
                }
                Console.WriteLine("emitted");
            }
            catch (ProviderFailureException error)
            {
                Console.WriteLine(error.Code + (error.InputEventsEmitted || error.MutationUnknown
                    ? "_possibly_partial" : ""));
                return 8;
            }
            catch (Exception)
            {
                Console.WriteLine("provider_failed_unknown_state");
                return 9;
            }
        }
        return 0;
    }
}'''
_TARGETS = r'''<Project>
  <PropertyGroup>
    <StartupObject>ComputerUse.Windows.Runtime.HarnessWindowHost</StartupObject>
  </PropertyGroup>
  <ItemGroup>
    <Compile Include="$(MSBuildThisFileDirectory)HarnessWindowHost.cs" />
  </ItemGroup>
</Project>'''
_REPO = "https://github.com/microsoft/Hybrid-Computer-Use.git"
_SDK_URL = "https://builds.dotnet.microsoft.com/dotnet/Sdk/8.0.428/dotnet-sdk-8.0.428-win-x64.zip"
_SDK_HASH = ("cce1dc5cfb2c5b73ddd9d3658f6009deb85be3a58dbec44a6dfe3910bb32b044"
             "ad2fc6bb28c77aded70c73270a204d207fe790dcb82ffca6c7b42c1335b51c21")


def _probe(host: Path):
    result = subprocess.run([host, "--probe"], timeout=25, env=_child_env(),
                            creationflags=subprocess.CREATE_NO_WINDOW,
                            check=True, capture_output=True)
    if result.stdout.strip() != _PROTOCOL.encode("ascii"):
        raise RuntimeError("Unexpected HCU host version")


def _prepare(destination: Path = _HOST.parent):
    """Explicit local setup. The Windows action methods need only the .NET runtime project."""
    from hashlib import file_digest
    import shutil
    import tempfile
    from urllib.request import urlopen
    from zipfile import ZipFile

    if sys.platform != "win32":
        raise RuntimeError("HCU Windows actions require Windows x64")
    src = _ROOT / "src"
    for path in (_ROOT / "home", _ROOT / "temp", _ROOT / "bundle", destination):
        path.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, **_child_env(), GIT_TERMINAL_PROMPT="0", DOTNET_NOLOGO="1",
               DOTNET_SKIP_FIRST_TIME_EXPERIENCE="1", DOTNET_GENERATE_ASPNET_CERTIFICATE="0",
               DOTNET_CLI_HOME=str(_ROOT / "home"), APPDATA=str(_ROOT / "home"),
               DOTNET_ROOT=str(_ROOT / "dotnet"), NUGET_PACKAGES=str(_ROOT / "nuget"),
               NUGET_HTTP_CACHE_PATH=str(_ROOT / "nuget-http"),
               NUGET_PLUGINS_CACHE_PATH=str(_ROOT / "nuget-plug"))

    def git(*args: str) -> str:
        out = subprocess.run(["git", "-c", "credential.helper=", "-C", src, *args],
                             check=True, stdout=subprocess.PIPE, env=env,
                             creationflags=subprocess.CREATE_NO_WINDOW, timeout=240)
        return out.stdout.decode("utf-8", "replace").strip()

    src.mkdir(exist_ok=True)
    if not (src / ".git").is_dir():
        git("init")
    if not (src / "VERSION").exists():
        git("fetch", "--depth=1", _REPO, REVISION)
        git("checkout", "--detach", REVISION)
    if git("rev-parse", "HEAD") != REVISION or git("status", "--porcelain"):
        raise RuntimeError("HCU source is modified or on the wrong revision")
    archive = _ROOT / "dotnet.zip"
    with tempfile.TemporaryDirectory(dir=_ROOT) as td:
        staged = Path(td) / archive.name
        if not archive.exists():
            with urlopen(_SDK_URL, timeout=120) as download, staged.open("wb") as out:
                shutil.copyfileobj(download, out)
        with (archive if archive.exists() else staged).open("rb") as f:
            if file_digest(f, "sha512").hexdigest() != _SDK_HASH:
                raise RuntimeError("HCU .NET SDK archive failed its official SHA-512 check")
        if staged.exists():
            staged.replace(archive)
        sdk = _ROOT / "dotnet"
        if not sdk.exists():
            with ZipFile(archive) as package:
                package.extractall(Path(td) / "dotnet")
            (Path(td) / "dotnet").rename(sdk)
    (_ROOT / "HarnessWindowHost.cs").write_text(_BRIDGE + "\n", encoding="utf-8-sig")
    targets = _ROOT / "Host.targets"
    targets.write_text(_TARGETS + "\n", encoding="utf-8-sig")
    project = src / "computer-use/native/windows/ComputerUse.Windows.Runtime/ComputerUse.Windows.Runtime.csproj"
    subprocess.run([sdk / "dotnet.exe", "publish", project, "-o", destination,
                    "-r", "win-x64", "-c", "Release", "--self-contained", "true",
                    "-p:RuntimeIdentifiers=win-x64", "-p:NuGetAudit=false",
                    "-p:RestoreSources=https://api.nuget.org/v3/index.json",
                    "-p:UseSharedCompilation=false", f"-p:Version={VERSION}",
                    f"-p:CustomAfterMicrosoftCommonTargets={targets}", "-v", "quiet"],
                   check=True, env=env, creationflags=subprocess.CREATE_NO_WINDOW, timeout=420)
    _probe(destination / _HOST.name)


if __name__ == "__main__":
    if sys.argv[1:] == ["--prepare"]:
        _prepare()
    elif sys.argv[1:] == ["--probe"]:
        _probe(_HOST)
    else:
        raise SystemExit("Usage: python tools/desktop_hcu.py --prepare | --probe")
    print(f"HCU Windows action host {VERSION} ({REVISION}) ready")
