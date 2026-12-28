"""One opt-in browser connection. Each purchase row gets its own key and review."""
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
from queue import Empty, Full
import secrets
import subprocess
import sys
from threading import Thread
from time import monotonic


ORIGIN = "chrome-extension://obphfkhmiejoggfgedkdnhaekhomajmd"
ROUTES = ("/pair", "/step", "/poll", "/stop", "/hold", "/check", "/confirm", "/waiting", "/next", "/empty", "/recover", "/continue")
_WAITING = frozenset(("loading", "layout", "unknown", "ready", "detail_wait"))
_RETURNS = ("item_unavailable","detail_not_loaded")
_HOLDS = frozenset(("focus", "site_challenge", "sign_in_requested", "outside_scope", "private",
                    "unexpected_query", "not_ready", "page_interrupted", "site_throttled",
                    "site_page_error", *_RETURNS, "frame", "resumed", "loading_timeout", "unsupported_layout","action_pending"))
_HERE = Path(__file__).resolve().parent


def _launch(port):
    """The existing local policy selects the dedicated profile and executable."""
    subprocess.run(
        ["node", "-e", "require('./market-open.cjs').openVisualStart(Number(process.argv[1]))"
         ".catch(()=>{process.exitCode=1})", str(port)],
        cwd=_HERE, timeout=15, check=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _batch_minutes(count):
    """Derived from the frozen, displayed list. Only a new batch can obtain this grant."""
    if type(count) is not int or not 2<=count<=64:
        raise ValueError("连续选型需要两至六十四行物料")
    return min(120,20+4*(count-1))


def _start_page(nonce, query, *, retaining=False, queries=(), minutes=None):
    scope = f"准备查找「{escape(query)}」"
    sequence = ""
    duration = "任务最长 20 分钟"
    attributes = ""
    if minutes is not None:
        if type(minutes) is not int or minutes!=_batch_minutes(len(queries)) or not retaining:
            raise ValueError("请重新核对本次授权的物料和时长")
        attributes = f' data-minutes="{minutes}"'
        duration = f"点击后连续查本批，整批最长 {minutes} 分钟，每项最多 20 分钟"
    if len(queries)>1:
        scope = f"依次查找 {len(queries)} 项物料"
        sequence = ("<p>本次点击授权在同一标签页依次查询下列项目。每项回读确认后自动进入下一项。"
                    f'中断时保留已保存的候选，回到工作台可继续查询。</p><ol id="zhizao-batch"{attributes}>' +
                    "".join("<li>"+escape(q)+"</li>" for q in queries)+"</ol>")
    policy = ("同一页面再次核对无误后，将在本项目保留所选款式的商品链接及商家参数，供工程复查。"
              if retaining else "试查结果仅供本页查看，不写入采购单。")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="zhizao-pair" content="{nonce}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>智造 · 只读选型</title>
<style>
body{{margin:0;background:#f3f6f5;color:#162d2b;font:16px/1.8 system-ui,sans-serif}}
main{{max-width:38rem;margin:9vh auto;padding:2.5rem;background:white;border-radius:20px}}
h1{{font-size:1.55rem;line-height:1.4}} b{{color:#006758}} ol{{padding-left:1.5rem}}
li{{margin:.65rem 0}} details,p{{font-size:.9rem;color:#465c57}}
summary{{cursor:pointer}} code{{overflow-wrap:anywhere}}
</style></head><body><main>
<b>京东 · 只读选型</b>
<h1>{scope}</h1>
<ol><li>在这个专用窗口的工具栏中点击扩展 <b>智造 · 只读选型</b> 启动。</li>
<li>遇到登录或验证，请本人完成。切换窗口或标签页后，请回到原标签页，再点扩展恢复。</li>
<li>运行中再次点击扩展可停止。{duration}，连续 6 分钟没有有效操作会结束。</li></ol>
<p>模型会查看本标签页内经过遮挡处理的公开商品画面。{policy}确认商品已下架，或等待后详情页仍只有空白区域时，系统可在原标签页自动返回同一搜索词的列表一次，继续查看其他候选。遇到验证或页面报错仍会暂停。选型不会加购或下单。</p>
{sequence}
<details><summary>工具栏里找不到扩展？</summary>
先检查浏览器的扩展列表。首次使用请在专用浏览器中手动加载本地扩展目录
<code>{escape(str(_HERE/'visual-extension'))}</code>。装好后回到本页面点击扩展。</details>
</main></body></html>"""


def _matches(value, expected):
    return isinstance(value, str) and value.isascii() and secrets.compare_digest(value, expected)


class Session:
    """Serialize step and poll on one HTTP thread, independently of inference."""
    def __init__(self, task, review, *, idle=360, lifetime=1200, wait=.1, confirm=None, batch=None, continuous=False):
        if (review.task is not task or task._source.get("environment") != "JD"
                or task._source.get("simulated") is not False):
            raise ValueError("扩展需要本项目当前京东采购行")
        if confirm is not None and not callable(confirm):
            raise ValueError("候选保存需要有效的本地回调")
        self.task, self.review = task, review
        self.nonce = secrets.token_urlsafe(32)
        self.key = None
        self.worker = None
        self.pending = self.finished = False
        self.poll_gap = False
        self.failure = None
        self.delivered = None
        self.confirm = confirm
        self.retained = False
        self.scope = task.scope
        self.hold_epoch = self.seen_epoch = 0
        self.held = False
        self.unavailable_click = None
        self.return_mode = None
        self.readback = self.challenge = None
        self.report = lambda **data: None
        self.response_serial = 0
        self.last = monotonic()
        self.end = self.last + lifetime
        self.idle, self.wait = idle, wait
        self.batch = batch
        self.queries = batch.queries if batch else ()
        self.handoff = None
        self.grid_grant = None
        self.empty_check = None
        self.deadline = self.end
        if batch and (not confirm or not 1<=len(self.queries)<=64 or batch.position<1
                      or self.queries[batch.position-1]!=task.goal["query"]):
            raise ValueError("批次和物料不匹配")
        if type(continuous) is not bool or continuous and (not batch or batch.position!=1 or not confirm):
            raise ValueError("连续选型仅能从新批次第一项启动")
        self.minutes=_batch_minutes(len(self.queries)) if continuous else None
        self.row_lifetime=min(1200,lifetime)

    def _begin(self):
        self.nonce = None
        self.key = secrets.token_urlsafe(32)
        self.last = monotonic()
        if self.minutes is not None:
            if self.batch.position==1:
                self.deadline=self.last+self.minutes*60
            self.end=min(self.deadline,self.last+self.row_lifetime)
        self.row_end=self.end
        self.poll_gap = False
        self.worker = Thread(target=self.review.run, daemon=True)
        self.worker.start()
        reply = {"key":self.key,"query":self.task.goal["query"]}
        if len(self.queries)>1:
            reply["batch"]={"count":len(self.queries),"position":self.batch.position}
            if self.minutes is not None:
                reply["batch"]["minutes"]=self.minutes
        elif self.batch:
            reply["empty_final"]=True
        return reply

    def check_polling(self):
        # A genuine long inference still receives /poll throughout. A gap is
        # informational only. It never resends an input, touches the idle
        # deadline, cancels an inference or overrides an explicit user hold.
        if (self.pending and not self.poll_gap and not self.held and not self.finished
                and not self.expired() and monotonic()-self.last >= 20):
            self.poll_gap = True
            self.report(waiting="poll_gap")

    def _next(self,packet):
        # Only a double-checked receipt or a confirmed empty results page
        # grants a one-use handoff. An empty page never creates a receipt.
        # The browser supplies neither a URL nor the identity of the next part.
        self.finished=True
        nonce,self.handoff=self.handoff,None
        if (not nonce or set(packet)!={"nonce"} or not _matches(packet["nonce"],nonce)
                or self.held or not self._scope_ok() or self.review.cancelled.is_set()):
            return 409, {}
        try:
            task,review,confirm=self.batch.next_row()
            task.check()
        except Exception:
            return 409, {"status":"stale_scope"}
        # The final outbox message can be consumed just before Review.run
        # returns. Never make a second model call on this row while it exits.
        self.worker.join(timeout=.25)
        if (self.expired() or self.worker.is_alive() or not self._scope_ok()
                or task is self.task or review is self.review or task.scope==self.scope
                or review.task is not task or task.goal["query"]!=self.queries[self.batch.position-1]):
            return 409, {}
        self.task,self.review,self.confirm,self.scope=task,review,confirm,task.scope
        self.readback=self.challenge=self.delivered=None
        self.response_serial=self.hold_epoch=self.seen_epoch=0
        self.unavailable_click=None
        self.return_mode=None
        self.retained=self.pending=self.held=self.finished=False
        self.end=self.deadline
        return 200,dict(self._begin(),status="next")

    def _can_check_empty(self,result):
        if (not self.batch or getattr(self.task,"_grid_step",None) is not None
                or not 1<=self.batch.position<=len(self.queries) or self.held
                or self.seen_epoch!=self.hold_epoch or self.review.cancelled.is_set()
                or result.get("status")!="incomplete" or result.get("reason")!="empty"):
            return False
        trace=self.task.trace
        if (not trace or any(row.get("result") in _RETURNS for row in trace)
                or trace[-1].get("action")!="stop" or trace[-1].get("state")!="empty"
                or trace[-1].get("result")!="stopped"):
            return False
        applied=[row["action"] for row in trace if row["result"]=="applied"]
        return "input_query" in applied and "click" in applied[applied.index("input_query")+1:]

    def _pending_listing_click(self):
        # The project guard may take time. Recheck both deadlines and the
        # review worker after it returns, before issuing any navigation grant.
        return (not self.held and not self.pending and not self.challenge and self._scope_ok()
                and not self.expired() and not self.review.done and not self.review.cancelled.is_set()
                and self.review.pending_listing_click() and self.response_serial==self.review.serial)

    def _recover(self,packet):
        """Bind a return to the exact dispatched listing click and its observed cause.

        No model-chosen route, URL, query or item ID. A hold since the
        observation disqualifies automatic navigation even after a resume.
        """
        if (set(packet)!={"serial","version","reason"} or type(packet["serial"]) is not int
                or packet["reason"] not in _RETURNS or not isinstance(packet["version"],str)):
            return 400,{}
        if (self.unavailable_click or not self._pending_listing_click()
                or packet["serial"]!=self.review.serial or not _matches(packet["version"],self.review.pending)):
            return 409,{}
        self.unavailable_click=(self.review.serial,self.review.pending,packet["reason"])
        self.return_mode="return_once" if self.seen_epoch==self.hold_epoch else "manual"
        if self.return_mode=="return_once":
            self.report(waiting=packet["reason"]+"_return")
        return 200,dict(status=self.return_mode,serial=self.review.serial,version=self.review.pending)

    def _empty(self,packet):
        self.finished=True
        nonce,self.empty_check=self.empty_check,None
        terminal=self.batch.position==len(self.queries)
        keys={"serial","nonce","terminal"} if terminal else {"serial","nonce"}
        if (set(packet)!=keys or terminal and packet.get("terminal") is not True
                or type(packet["serial"]) is not int
                or packet["serial"]!=self.response_serial or not _matches(packet["nonce"],nonce)
                or not self._can_check_empty(self.review.outcome or {}) or not self._scope_ok()):
            return 409,{}
        self.batch.note_empty()
        if terminal:
            return 200,dict(status="empty_final",serial=self.response_serial)
        self.finished=False
        self.handoff=secrets.token_urlsafe(32)
        self.end=min(self.row_end,monotonic()+15)
        return 200,dict(status="empty",serial=self.response_serial,next=self.handoff)

    def expired(self):
        now = monotonic()
        return now >= self.end or now - self.last >= self.idle

    def close(self):
        self.finished = True
        self.nonce = self.key = None
        if self.worker and self.worker.is_alive():
            self.review.cancel()
            self.worker.join(timeout=.2)

    def _scope_ok(self):
        try:
            self.task.check()
            if self.task.scope == self.scope:
                return True
        except Exception:
            pass
        # No stale or unreadable project may authorize another action.
        self.finished = True
        return False

    def _challenge(self, result):
        # The browser must receive the candidate before making a separate,
        # single-use readback in the original, continuously active document.
        if (not self.readback or self.held or self.seen_epoch != self.hold_epoch
                or self.review.cancelled.is_set() or not result.get("frame_sha256")):
            self.finished = True
            return 200, {"status":"stale_scope", "serial":self.response_serial}
        self.end = min(self.end, monotonic() + 15)
        self.challenge = dict(nonce=secrets.token_urlsafe(32), serial=self.response_serial,
                              version=self.readback["version"], frame_sha256=result["frame_sha256"])
        return 200, dict(self.challenge, status="confirm")

    def _confirm(self, packet):
        from zhizao.m1_rules import digest
        if not self.challenge:
            return 409, {}
        # Consume even a malformed attempt. Never retry a write if its
        # response is lost. A receipt arriving after a hold is not current.
        self.finished = True
        expected, self.challenge = self.challenge, None
        more="more_products" in packet
        if more:
            if (packet.get("more_products") is not True or not isinstance(packet.get("table"),dict)
                    or packet["table"].get("single")!="grid"):
                return 409, {}
            packet={k:v for k,v in packet.items() if k!="more_products"}
        if (set(packet) != set(expected) | {"table"} or type(packet.get("serial")) is not int
                or packet["serial"] != expected["serial"] or not isinstance(packet["table"], dict)
                or not all(_matches(packet[k], expected[k]) for k in ("version", "nonce", "frame_sha256"))):
            return 409, {}
        try:
            same = digest(packet["table"]) == self.readback["digest"]
        except (TypeError, ValueError, RecursionError):
            same = False
        if (not same or self.held or self.seen_epoch != self.hold_epoch or self.review.cancelled.is_set()
                or not self._scope_ok() or self.expired()):
            return 409, {}
        self.delivered = expected["frame_sha256"]
        self.retained = self.confirm() is True
        result={"status":"candidate","serial":self.response_serial,"retained":self.retained}
        if (more and self.retained and getattr(self.review,"sink",None) and self.review.sink.excerpt
                and self.task._grid_step is None and not self.task._specified
                and self.task.screening.last_click and self.task.limit-self.task.budget_used>=3
                and not self.expired() and self._scope_ok()):
            self.grid_grant=secrets.token_urlsafe(32)
            self.end=min(self.row_end,monotonic()+15)
            self.finished=False
            return 200,dict(status="excerpt_saved",serial=self.response_serial,nonce=self.grid_grant)
        if (self.retained and self.batch and self.batch.position<len(self.queries)
                and not self.expired() and self._scope_ok()):
            self.finished=False
            self.handoff=secrets.token_urlsafe(32)
            self.end=min(self.row_end,monotonic()+15)
            result["next"]=self.handoff
        return 200,result

    def _continue_grid(self,packet):
        """Redeem one confirmed excerpt on the existing row. Never navigate here."""
        nonce,self.grid_grant=self.grid_grant,None
        self.finished=True
        if (not nonce or set(packet)!={"nonce","serial"} or type(packet["serial"]) is not int
                or packet["serial"]!=self.response_serial or not _matches(packet["nonce"],nonce)
                or self.held or self.seen_epoch!=self.hold_epoch or not self._scope_ok()
                or self.review.cancelled.is_set() or not self.retained):
            return 409,{}
        self.worker.join(timeout=.25)
        if self.worker.is_alive() or self.expired():
            return 409,{}
        try:
            self.review.continue_grid()
        except Exception:
            return 409,{"status":"stale_scope"}
        if self.expired() or not self._scope_ok():
            return 409,{}
        self.end=self.row_end
        self.pending=self.retained=self.finished=False
        self.readback=self.delivered=None
        self.last=monotonic()
        self.worker=Thread(target=self.review.run,daemon=True)
        self.worker.start()
        self.report(excerpt_continued=True)
        return 200,dict(status="observed",serial=self.response_serial)

    def dispatch(self, path, auth, packet):
        if self.finished or self.expired() or not isinstance(packet, dict):
            return 400, {}
        if path == "/pair":
            if (self.key is not None or auth is not None or set(packet) != {"nonce"}
                    or not _matches(packet["nonce"], self.nonce)):
                return 403, {}
            if not self._scope_ok():
                return 409, {"status": "stale_scope"}
            return 200,self._begin()

        if not self.key or not _matches(auth, "Bearer " + self.key):
            return 403, {}
        if self.grid_grant:
            if path=="/continue":
                return self._continue_grid(packet)
            if path=="/check" and not packet and self._scope_ok():
                return 200,{"status":"active"}
            self.grid_grant=None
            self.finished=True
            if path=="/stop" and not packet:
                return 200,{"status":"stopped"}
            return 409,{}
        if path=="/continue":
            return 409,{}
        if self.handoff or self.empty_check:
            if path=="/empty" and self.empty_check:
                return self._empty(packet)
            if path=="/next" and self.handoff:
                return self._next(packet)
            if path=="/check" and not packet and self._scope_ok():
                return 200,{"status":"active"}
            self.finished=True
            self.handoff=self.empty_check=None
            if path=="/stop" and not packet:
                return 200,{"status":"stopped"}
            return 409,{}
        if path in ("/next","/empty"):
            return 409,{}
        if path=="/recover":
            return self._recover(packet)
        if path == "/waiting":
            if set(packet)!={"reason"} or not isinstance(packet["reason"],str) or packet["reason"] not in _WAITING:
                return 400, {}
            if not self.held and not self.pending and not self.challenge and not self.review.done:
                self.report(waiting=packet["reason"])
            return 200, {"status":"noted"}
        if path == "/hold":
            if set(packet)!={"reason"} or not isinstance(packet["reason"],str) or packet["reason"] not in _HOLDS:
                return 400, {}
            if packet["reason"] in _RETURNS:
                # Bind the hold to one delivered listing click, not an
                # inference in progress, a variant read or a later row.
                grant=(self.review.serial,self.review.pending,packet["reason"])
                if not self._pending_listing_click() or self.unavailable_click not in (None,grant):
                    return 409, {}
                self.unavailable_click=grant
                self.return_mode="manual_hold"
            self.hold_epoch += 1
            self.poll_gap = False
            self.held = packet["reason"] != "resumed"
            if self.challenge:
                self.finished = True
            self.report(hold=packet["reason"])
            return 200, {"status":"noted"}
        if path == "/confirm":
            return self._confirm(packet)
        if path not in ROUTES or (path != "/step" and packet):
            return 400, {}
        if path == "/check":
            # A status probe never extends the idle deadline and cannot
            # consume a proposal while the browser is waiting for a user.
            if self.review.done or not self._scope_ok():
                return 409, {"status":"stopped"}
            return 200, {"status":"active"}
        if path == "/stop":
            self.review.cancel()
            self.finished = True
            return 200, {"status":"stopped"}
        if self.challenge:
            return 409, {}
        if (self.pending and path == "/step") or (not self.pending and path == "/poll"):
            return 409, {}
        if path == "/step":
            self.response_serial = self.review.serial + int(self.review.pending is None)
            if self.review.done:
                self.finished = True
                if self.confirm is not None and self.review.outcome.get("status") == "candidate":
                    return 409, {}
                return 200, dict(self.review.outcome, serial=self.response_serial)
            if not self._scope_ok():
                return 200, {"status":"stale_scope", "serial":self.response_serial}
            if self.unavailable_click or packet.get("result") in _RETURNS:
                if (self.held or not self.unavailable_click or self.return_mode not in ("return_once","manual_hold") or
                        self.unavailable_click!=(packet.get("serial"),packet.get("version"),packet.get("result"))):
                    return 409, {}
            try:
                self.review.submit(packet)
            except (ValueError, TypeError, KeyError, Full):
                return 400, {}
            self.unavailable_click=None
            self.return_mode=None
            if "result" not in packet:
                self.seen_epoch = self.hold_epoch
                self.readback = None
                if not self.held and "gate" not in packet:
                    self.report(waiting="deciding")
            self.pending = True
        if self.poll_gap:
            self.poll_gap = False
            if not self.held:
                self.report(waiting="poll_restored")
        self.last = monotonic()
        # A slow model never holds the extension's fetch until Chrome kills
        # the service worker. Polling only drains the original result.
        try:
            result = self.review.outbox.get(timeout=self.wait)
        except Empty:
            if not self.review.done:
                return 200, {"status":"pending"}
            result = self.review.outcome
        self.pending = False
        status = result["status"]
        if status in ("proposal", "candidate") and not self._scope_ok():
            return 200, {"status":"stale_scope", "serial":self.response_serial}
        if self.expired():
            self.finished = True
            return 200, {"status":"interrupted", "reason":"expired", "serial":self.response_serial}
        if self._can_check_empty(result) and self._scope_ok():
            self.empty_check=secrets.token_urlsafe(32)
            self.end=min(self.row_end,monotonic()+15)
            if self.batch.position==len(self.queries):
                return 200,dict(status="empty_final_check",serial=self.response_serial,nonce=self.empty_check,terminal=True)
            return 200,dict(status="empty_check",serial=self.response_serial,nonce=self.empty_check)
        if self.confirm is not None:
            if (status == "proposal" and result["command"]["action"] == "read_section"
                    and self.review.table_digest and not self.held and self.seen_epoch == self.hold_epoch):
                self.readback = dict(version=result["command"]["version"], digest=self.review.table_digest)
            if status == "candidate":
                return self._challenge(result)
        if status not in ("proposal", "observe_again", "observed"):
            self.finished = True
            result = dict(result, serial=self.response_serial)
        return 200, result


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _origin(self):
        return self.headers.get_all("Origin") == [ORIGIN]

    def _host(self):
        return (self.headers.get_all("Host") == [f"127.0.0.1:{self.server.server_port}"]
                and "Transfer-Encoding" not in self.headers and "Content-Encoding" not in self.headers)

    def reply(self, code, data=None, *, html=False):
        body = (data if html else json.dumps(data or {}, ensure_ascii=False)).encode()
        self.send_response(code)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        if self._origin():
            self.send_header("Access-Control-Allow-Origin", ORIGIN)
            if self.command == "OPTIONS":
                self.send_header("Access-Control-Allow-Methods", "POST")
                self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        session = self.server.session
        if (self.path != "/start" or not self._host() or "Origin" in self.headers
                or self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin")
                or self.headers.get("Sec-Fetch-Dest", "document") != "document"
                or not session.nonce or session.expired()):
            return self.reply(403)
        self.reply(200, _start_page(session.nonce, session.task.goal["query"],
                                    retaining=session.confirm is not None,queries=session.queries,
                                    minutes=session.minutes), html=True)

    def do_OPTIONS(self):
        if (not self._host() or not self._origin() or self.path not in ROUTES
                or self.headers.get("Access-Control-Request-Method") != "POST"):
            return self.reply(403)
        self.reply(200)

    def do_POST(self):
        if (not self._host() or not self._origin() or self.path not in ROUTES
                or self.headers.get_all("Content-Type") != ["application/json"]
                or len(self.headers.get_all("Authorization", [])) > 1
                or len(self.headers.get_all("Content-Length", [])) != 1):
            # A rejected short control packet may still be in flight on
            # Windows. Drain only unambiguously framed bytes, never decode
            # or dispatch them. Keep the refusal independent of the payload.
            lengths=self.headers.get_all("Content-Length", [])
            if (len(lengths)==1 and "Transfer-Encoding" not in self.headers and
                    len(lengths[0])<=3 and lengths[0].isascii() and lengths[0].isdecimal()
                    and 0<int(lengths[0])<=200):
                self.connection.settimeout(.15)
                try:
                    self.rfile.read(int(lengths[0]))
                except OSError:
                    pass
            return self.reply(403)
        try:
            length = self.headers["Content-Length"]
            if not length.isascii() or not length.isdecimal():
                raise ValueError
            size = int(length)
            if not 1 <= size <= 1_405_000:
                raise ValueError
            if size>200 and self.path not in ("/step","/confirm"):
                # A frame accidentally sent to a control route is never
                # decoded or dispatched. Drain the bounded body first so
                # Windows does not reset the connection before the 400.
                self.rfile.read(size)
                return self.reply(400)
            packet = json.loads(self.rfile.read(size).decode("utf-8"), object_pairs_hook=_unique_fields)
        except (ValueError, RecursionError):
            return self.reply(400)
        session=self.server.session
        code,result=session.dispatch(self.path, self.headers.get("Authorization"), packet)
        self.reply(code,result)
        if (code==200 and self.path in ("/step","/poll") and session.finished
                and result.get("status")=="candidate" and session._scope_ok()):
            session.delivered=result.get("frame_sha256")


class Loopback(HTTPServer):
    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(1.2)
        return sock, addr

    def handle_error(self, request, client_address):
        # Ignore dropped connections. Fail closed on application errors
        # without printing a request or its credentials in a traceback.
        error = sys.exc_info()[1]
        if not isinstance(error, OSError):
            self.session.finished = True
            self.session.failure = type(error).__name__


def serve_extension(task, review, log, *, confirm=None, batch=None, continuous=False):
    session = Session(task, review, confirm=confirm,batch=batch,continuous=continuous)
    session.report = log
    try:
        with Loopback(("127.0.0.1", 0), Handler) as server:
            server.timeout = .2
            server.session = session
            _launch(server.server_port)
            log(mode="extension", scope=task.scope, **task._source)
            # The task can finish between a pending response and its final poll.
            while not session.finished and not session.expired():
                server.handle_request()
                session.check_polling()
            if not session.finished:
                log(extension="expired")
            elif session.failure:
                log(extension="interrupted", reason=session.failure)
            elif session.retained:
                # The write itself can advance the project generation.
                log(extension="delivered",frame_sha256=session.delivered)
                log(extension="retained",frame_sha256=session.delivered)
                return True
            elif session.delivered and session._scope_ok():
                log(extension="delivered",frame_sha256=session.delivered)
    finally:
        session.close()
