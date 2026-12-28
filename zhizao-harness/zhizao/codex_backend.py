"""Isolated, ephemeral domain-planning threads on the authenticated Codex app-server."""
import atexit
from base64 import b64encode
from collections import deque
import json
import os
from pathlib import Path
from queue import Queue, Empty
import subprocess
import tempfile
from threading import Lock, Thread
from time import monotonic, sleep


REASONING_EFFORT = "high"


def configured_model():
    """Use the same Harness model for planning, control crops and product review."""
    return os.environ.get("ZHIZAO_CODEX_MODEL","").strip() or "gpt-6.3-astra"


def quota_floor():
    """An explicitly scoped run may select a different stop threshold."""
    raw = os.environ.get("ZHIZAO_QUOTA_MIN", "")
    return int(raw) if raw.isascii() and raw.isdigit() and len(raw) <= 3 and 10 <= int(raw) <= 100 else 30


class Unavailable(RuntimeError):
    """No model turn has been dispatched. A compatible client can be tried."""


class QuotaUnavailable(RuntimeError):
    pass


_lock = Lock()
_server = None
_disabled_tools = ("plugins", "apps", "shell_tool", "view_image", "image_generation", "hooks",
                   "goals", "multi_agent_v2")


class _Server:
    def __init__(self, executable, *, track=None):
        # Own the workspace lifecycle explicitly. A TemporaryDirectory weakref
        # may otherwise finalize before the persistent server's atexit handler.
        self.workspace = Path(tempfile.mkdtemp(prefix="zhizao-planner-"))
        self.inbox = Queue()
        self.early = deque()
        self.seq = 0
        self.disabled_servers = set()
        args = [executable, "app-server", "--stdio", "--enable", "skip_host_skill_discovery",
                "-c", 'web_search="disabled"']
        for feature in _disabled_tools:
            args.extend(("--disable",feature))
        try:
            self.proc = subprocess.Popen(args, cwd=self.workspace, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            self.workspace.rmdir()
            raise
        if track:
            track(self.proc)
        Thread(target=self._read, daemon=True).start()
        try:
            end = monotonic()+12
            self.rpc("initialize", {"clientInfo":{"name":"zhizao_domain_planner","version":"1"},
                                    "capabilities":{"experimentalApi":True}}, end)
            self.send({"method":"initialized","params":{}})
            account = self.rpc("account/read", {"refreshToken":False}, end).get("account") or {}
            if account.get("type") not in ("chatgpt","chatgptAuthTokens"):
                raise QuotaUnavailable("需要本机已登录的 ChatGPT 账户")
        except Exception:
            self.close()
            raise

    def _read(self):
        try:
            for line in self.proc.stdout:
                try:
                    self.inbox.put(json.loads(line))
                except ValueError:
                    continue
        finally:
            self.inbox.put(None)

    def close(self):
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            self.proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        self.proc.stdout.close()
        for attempt in range(5):
            try:
                self.workspace.rmdir()
                break
            except PermissionError:
                if attempt == 4:
                    raise
                sleep(0.1)

    def send(self, message):
        self.proc.stdin.write(json.dumps(message,ensure_ascii=False,separators=(",",":"))+"\n")
        self.proc.stdin.flush()

    def take(self, end):
        try:
            packet = self.inbox.get(timeout=max(0,end-monotonic()))
        except Empty:
            raise TimeoutError("等待 Codex app-server 超时") from None
        if packet is None:
            raise OSError("Codex app-server 已退出")
        if "method" in packet and "id" in packet:
            self.send({"id":packet["id"],"error":{"code":-32601,"message":"This planner exposes no client tools."}})
            raise RuntimeError("规划线程请求了客户端操作，已拒绝")
        return packet

    def rpc(self, method, params, end):
        self.seq += 1
        ident = self.seq
        self.send({"id":ident,"method":method,"params":params})
        while True:
            m = self.take(end)
            if m.get("id") == ident:
                if "error" in m:
                    raise RuntimeError(f"{method} 返回协议错误 {m['error'].get('code')}")
                return m["result"]
            if m.get("method"):
                self.early.append(m)

    def remaining(self, end):
        q = self.rpc("account/rateLimits/read", {}, end)
        limits = (q.get("rateLimitsByLimitId") or {}).get("codex") or q.get("rateLimits") or {}
        used = [w["usedPercent"] for w in [limits.get("primary"),limits.get("secondary")]
                if w and type(w.get("usedPercent")) in (int,float)]
        if not used:
            raise QuotaUnavailable("当前无法读取 Codex 用量。")
        remaining = 100-max(used)
        if remaining <= quota_floor():
            raise QuotaUnavailable(f"Codex 用量剩余已达 {quota_floor()}% 停止线，已停止新模型调用。")
        return remaining

    def run(self, instructions, user, schema, *, image_png=None):
        # Engineering turns can include a complete multi-part program. Short
        # browser decisions keep their existing deadline and retry policy.
        full_design={"parts","systems","motion","plan"}<=set(schema.get("properties",{}))
        end = monotonic()+(720 if full_design else 120)
        before = self.remaining(min(end,monotonic()+20))
        config = {"cwd":str(self.workspace),"approvalPolicy":"never","sandbox":"read-only",
                  "ephemeral":True,"baseInstructions":instructions,"environments":[],
                  "runtimeWorkspaceRoots":[],"dynamicTools":[],"selectedCapabilityRoots":[],"modelProvider":"openai"}
        config["model"] = configured_model()
        # A user-configured MCP (including node_repl) can register even when
        # the thread has no environment. Disable each registration by name in
        # this thread only, then inspect the effective inventory before inference.
        for attempt in range(2):
            config["config"] = {"mcp_servers":{n:{"enabled":False} for n in sorted(self.disabled_servers)}}
            params = self.rpc("thread/start", config, min(end,monotonic()+20))
            tid = params["thread"]["id"]
            if (params["sandbox"]["type"] != "readOnly" or params["sandbox"].get("networkAccess")
                    or params.get("modelProvider") != "openai"):
                raise Unavailable("后台未确认只读、无网络的 OpenAI 规划会话")
            inventory = self.rpc("mcpServerStatus/list",{"threadId":tid,"limit":100,"detail":"toolsAndAuthOnly"},
                                 min(end,monotonic()+15))
            if inventory.get("nextCursor"):
                raise Unavailable("MCP 服务清单超出轻量规划器范围")
            servers = inventory["data"]
            unknown = {s["name"] for s in servers} - self.disabled_servers
            if not unknown:
                if any(s.get("tools") or s.get("resources") or s.get("resourceTemplates") for s in servers):
                    raise Unavailable("规划线程仍有可用 MCP 工具")
                break
            if attempt:
                raise Unavailable("规划线程的 MCP 注册在校验期间发生了变化")
            self.disabled_servers.update(unknown)
            self.rpc("thread/unsubscribe",{"threadId":tid},min(end,monotonic()+4))
        try:
            inputs = [{"type":"text","text":user,"text_elements":[]}]
            if image_png is not None:
                # A validated, redacted viewport crop. Never send a path, open
                # a remote URL or grant image turns access to client tools.
                inputs.append({"type":"image","detail":"original",
                               "url":"data:image/png;base64,"+b64encode(image_png).decode("ascii")})
            start = self.rpc("turn/start", {"threadId":tid,"input":inputs,
                             "effort":REASONING_EFFORT,"outputSchema":schema,"environments":[]},end)
            turn_id = start["turn"]["id"]
            text, usage = "", {}
            while True:
                m = self.early.popleft() if self.early else self.take(end)
                method, value = m.get("method"), m.get("params",{})
                if value.get("threadId") != tid:
                    continue
                if value.get("turnId") and value["turnId"] != turn_id:
                    continue
                if method in ("item/started","item/completed"):
                    item = value["item"]
                    if item["type"] not in ("userMessage","agentMessage","reasoning"):
                        raise RuntimeError("规划需要纯文本响应；后台返回了额外操作：" + item["type"])
                    if method=="item/completed" and item["type"]=="agentMessage" and item.get("phase")!="commentary":
                        text = item["text"]
                elif method == "thread/tokenUsage/updated":
                    last = value["tokenUsage"]["last"]
                    usage = {name:last.get(key,0) for name,key in (("input_tokens","inputTokens"),
                             ("cached_input_tokens","cachedInputTokens"),("cache_write_input_tokens","cacheWriteInputTokens"),
                             ("output_tokens","outputTokens"),("reasoning_output_tokens","reasoningOutputTokens"))}
                elif method == "turn/completed" and value["turn"]["id"] == turn_id:
                    if value["turn"]["status"] != "completed":
                        raise RuntimeError("Codex 规划未完成：" + value["turn"]["status"])
                    break
            decision = json.loads(text)
        except Exception as exc:
            # Dispatched turns must never be automatically replayed on another backend.
            raise _Dispatched(str(exc)) from exc
        try:
            self.rpc("thread/unsubscribe",{"threadId":tid},min(end,monotonic()+4))
        except (OSError,RuntimeError,TimeoutError):
            # A valid turn already completed. The next caller can recreate the host.
            if self is _server:
                _close_server()
        return decision,{"usage":usage,"quota_before":before,"model":params["model"],"effort":REASONING_EFFORT}


class _Dispatched(RuntimeError):
    pass


def _close_server():
    global _server
    if _server is not None:
        try:
            _server.close()
        finally:
            _server = None


atexit.register(_close_server)


def plan_once(executable, instructions, user, schema, *, image_png=None, track=None):
    """A long independent CAD decision must not occupy the browser's RPC lock."""
    server=_Server(executable,track=track)
    try:
        decision,metrics=server.run(instructions,user,schema,image_png=image_png)
        return decision,{**metrics,"backend":"app-server","server_reused":False}
    finally:
        server.close()


def plan_json(executable, instructions, user, schema, *, image_png=None):
    global _server
    with _lock:
        try:
            warm = _server is not None and _server.proc.poll() is None
            if not warm:
                _close_server()
                _server = _Server(executable)
            decision, metrics = _server.run(instructions,user,schema,image_png=image_png)
            return decision, {**metrics,"backend":"app-server","server_reused":warm}
        except (_Dispatched,QuotaUnavailable):
            _close_server()
            raise
        except (KeyError,ValueError,OSError,RuntimeError,TimeoutError) as exc:
            _close_server()
            raise Unavailable(str(exc)) from exc
