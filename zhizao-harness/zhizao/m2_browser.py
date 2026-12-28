"""One lazy, read-only domestic browser per planning run. No browser state is serialized."""
import base64
from contextlib import contextmanager, suppress
from contextvars import ContextVar
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import shutil
import struct
import subprocess
from threading import Thread
from time import monotonic

from .codex_backend import QuotaUnavailable
from .m2_desktop_guard import PLATFORM_STOPS


_current = ContextVar("market_browser", default=None)
_TIMEOUT = 155
_MAX_ACTIONS = 4
_MAX_RETRIES = 3
_MAX_PNG = 1024 * 1024
_MAX_ENCODED = 4 * ((_MAX_PNG + 2) // 3)
_MAX_STUDY_LINE = 6 * 1024 * 1024
_STOP = {"action":"stop","x":0,"y":0}
_RECAPTURE = {"action":"recapture","x":0,"y":0}
_GATES = (*PLATFORM_STOPS, "site_challenge", "sign_in_requested", "site_throttled", "site_page_error",
          "page_interrupted", "listing_timeout", "project_profile_in_use")
_STATUSES = (*_GATES, "results_observed", "no_results", "no_extractable_listing", "site_http_error",
             "unexpected_destination", "product_page_unconfirmed", "unsupported_product_url",
             "timeout", "network_unavailable", "browser_unavailable",
             "cua_unavailable", "cua_stopped", "cua_target_changed",
             "project_profile_not_configured", "project_profile_unavailable")


def _configured_modes():
    return {site: "direct" if os.environ.get(key,"").strip().lower()=="direct" else "cua"
            for site,key in (("JD","ZHIZAO_JD_MODE"),("Taobao","ZHIZAO_TAOBAO_MODE"))}


def current():
    return _current.get()


def mode(platform):
    """Keep driver selection, browser flags and search receipts in sync for the run."""
    browser = current()
    return (browser.modes if browser else _configured_modes()).get(platform)


def jd_mode():
    return mode("JD")


def taobao_mode():
    return mode("Taobao")


def wait_for_user(platform):
    return platform=="JD" or mode(platform)=="cua"


@contextmanager
def session(*, check, on_gate, on_vision=None):
    browser = _Browser(check, on_gate, on_vision)
    token = _current.set(browser)
    try:
        yield browser
    finally:
        _current.reset(token)
        browser.close()


def _start():
    node = shutil.which("node")
    if not node:
        raise FileNotFoundError
    entry = Path(__file__).resolve().parents[1] / "tools" / "market-check.cjs"
    args = [node, str(entry), "--session", "--" + jd_mode()]
    if taobao_mode()=="direct":
        args.append("--taobao-direct")
    return subprocess.Popen(args, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _result(value, row):
    if (not isinstance(value, dict) or value.get("platform") != row["platform"]
            or value.get("query") != row["query"] or value.get("status") not in _STATUSES
            or not isinstance(value.get("candidates"), list)):
        return None
    # Keep page, profile and gate metadata out of tool results even on a malformed reply.
    # discovery.market additionally validates each URL, platform and requested product.
    hits = []
    if value["status"] == "results_observed":
        for item in value["candidates"][:10]:
            if isinstance(item, dict):
                hit={key:item[key] for key in ("url","title") if key in item}
                if isinstance(item.get("options"),list):
                    from .m2_study import product_label
                    hit["options"]=[v for v in item["options"][:16] if product_label(v,230)]
                hits.append(hit)
    return {"platform": row["platform"], "query": row["query"],
            "status": value["status"], "candidates": hits}


def _valid_frame(frame, row, *, card_selected=False, observe=False):
    # Reject malformed or misrouted crops before issuing a model call. The model
    # adapter additionally verifies PNG chunks, decodes pixels and strips metadata.
    if (set(frame) != {"event","platform","stage","width","height","png"}
            or frame["stage"] not in (("home_wait","list_wait","detail_wait") if observe else ("focus","submit","product"))
            or (frame["stage"] in ("product","detail_wait")) != bool(row.get("url") or card_selected)):
        return False
    width, height, png = frame["width"], frame["height"], frame["png"]
    if (type(width) is not int or type(height) is not int or not 1 <= width <= 1600
            or not 1 <= height <= 900 or not isinstance(png, str) or not 0 < len(png) <= _MAX_ENCODED):
        return False
    try:
        raw = base64.b64decode(png, validate=True)
    except ValueError:
        return False
    return (len(raw) <= _MAX_PNG and raw[:24] == b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II",width,height)
            and raw.endswith(b"\0\0\0\0IEND\xaeB\x60\x82"))


def _metrics(data):
    """Only usage metadata crosses the visual decision boundary."""
    safe = {k:data[k] for k in ("backend","model") if isinstance(data.get(k),str) and len(data[k]) <= 128}
    if data.get("effort") in ("minimal","low","medium","high","xhigh"):
        safe["effort"]=data["effort"]
    if type(data.get("server_reused")) is bool:
        safe["server_reused"] = data["server_reused"]
    for key in ("quota_before","seconds"):
        if type(data.get(key)) in (int,float) and 0 <= data[key] <= 1e7:
            safe[key] = data[key]
    usage = data.get("usage")
    if isinstance(usage, dict):
        safe["usage"] = {k:usage[k] for k in ("input_tokens","cached_input_tokens","cache_write_input_tokens",
                                              "output_tokens","reasoning_output_tokens")
                         if type(usage.get(k)) is int and usage[k] >= 0}
    return safe


def _decide(frame, replies):
    # The background thread checks the click bounds but has no browser access.
    # Only the session owner can forward an answer after checking cancellation.
    try:
        from . import m2_cua
        action, data = m2_cua.decide(frame["stage"],frame["png"],frame["width"],frame["height"])
        metrics = _metrics(data)
        from .codex_backend import quota_floor
        if metrics.get("quota_before",100) <= quota_floor():
            metrics["status"] = "quota_unavailable"
        elif isinstance(action,dict) and action.get("action") == "stop":
            metrics["status"] = "cua_target_changed" if data.get("declined") is False else "cua_stopped"
            if data.get("declined") is True and action==_STOP:
                replies.put(({**_STOP,"handoff":True},metrics))
                return
        elif (isinstance(action,dict) and set(action) == {"action","x","y"} and action["action"] == "click"
              and type(action["x"]) is int and 0 <= action["x"] < frame["width"]
              and type(action["y"]) is int and 0 <= action["y"] < frame["height"]):
            replies.put((action,metrics))
            return
        else:
            metrics["status"] = "cua_target_changed"
    except m2_cua.EmptyControlCrop:
        # Only host-side image validation can ask for another observation.
        # A model decision, failure, or quota stop must never take this path.
        replies.put((_RECAPTURE,{"status":"empty_control_crop"}))
        return
    except QuotaUnavailable:
        metrics = {"status":"quota_unavailable"}
    except Exception:
        # Never propagate the exception text, image or model output to a project.
        metrics = {"status":"cua_unavailable"}
    replies.put((_STOP,metrics))


def _observe(frame,replies):
    """Only public, redacted state crops enter this read-only path."""
    try:
        from . import m2_cua
        from .codex_backend import quota_floor
        result,stats=m2_cua.observe(frame["stage"],frame["png"],frame["width"],frame["height"])
        metrics=_metrics(stats)
        if metrics.get("quota_before",100)<=quota_floor():
            raise QuotaUnavailable("用量不足")
        if result not in m2_cua.OBSERVATIONS:
            result="unknown"
        replies.put((result,{**metrics,"observation":result}))
    except QuotaUnavailable:
        replies.put((None,{"status":"quota_unavailable"}))
    except Exception:
        replies.put(("unknown",{"status":"observation_unavailable"}))


def _review(need,event,replies):
    """Return only constrained decisions. Browser input remains on the session owner."""
    try:
        from . import m2_study_vision
        from .codex_backend import quota_floor
        decision,stats=m2_study_vision.decide(need,event)
        metrics=_metrics(stats)
        if metrics.get("quota_before",100)<=quota_floor():
            raise QuotaUnavailable("用量不足")
        replies.put((decision,metrics))
        return
    except QuotaUnavailable:
        error="quota_unavailable"
    except Exception:
        error="study_unavailable"
    replies.put((None,{"status":error}))


class _Browser:
    def __init__(self, check, on_gate, on_vision=None):
        self.check, self.on_gate, self.on_vision = check, on_gate, on_vision
        self.on_idle=None
        self.modes = _configured_modes()
        self.process = self.reader = None
        self.messages = Queue(maxsize=16)
        self.closed = False
        self.quota_stopped = False
        self.platform_stops = {}
        self.study = None

    def _read(self):
        # Windows anonymous pipes cannot be polled with select(). Only this thread
        # blocks on the pipe; the owner checks for cancellation while the user signs in.
        try:
            while True:
                line = self.process.stdout.readline(_MAX_STUDY_LINE+1)
                self.messages.put_nowait(line)
                if not line or not line.endswith(b"\n"):
                    break
        except (Full, OSError, ValueError):
            return

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.process is None:
            return
        # EOF also tells the helper to close a browser currently showing a login page.
        with suppress(OSError):
            self.process.stdin.close()
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.reader.join(timeout=1)
        self.process.stdout.close()

    def _fail(self, status):
        # Never reuse an unsynchronized pipe or silently retry a gated query.
        self.close()
        return {"status": status}

    def _vision(self, row, frame):
        return self._ask(row,frame,_decide,(frame,))

    def _ask(self,row,frame,worker,args):
        if self.on_vision:
            self.on_vision(row, frame["stage"], None)
        self.check()
        replies = Queue(maxsize=1)
        Thread(target=worker, args=(*args,replies), daemon=True).start()
        until = monotonic() + _TIMEOUT
        while True:
            self.check()
            try:
                action, metrics = replies.get(timeout=0.4)
                break
            except Empty:
                if monotonic() >= until or self.process.poll() is not None:
                    action, metrics = _STOP, {"status":"cua_unavailable"}
                    break
        self.check()
        self.quota_stopped = metrics.get("status") == "quota_unavailable"
        status = "cua_unavailable" if self.quota_stopped else metrics.get("status")
        if self.on_vision:
            self.on_vision(row, frame["stage"], metrics)
        return action, status

    def probe(self, row):
        if row["platform"] in self.platform_stops:
            return {"status":self.platform_stops[row["platform"]]}
        if self.closed or row["platform"] not in ("JD", "Taobao"):
            return {"status": "browser_unavailable"}
        self.check()
        if self.quota_stopped and self.modes[row["platform"]]=="cua":
            return {"status":"cua_unavailable"}
        study=self.study if self.modes[row["platform"]]=="cua" else None
        if study:
            row={**row,"study":True}
            if row.get("url"):
                row.update(visualSKU=True,refreshDetail=True)
        actions, stopped = 0, None
        terminal = None
        retries, manual = 0, False
        confirmed_product = False
        detail_identity = None
        refreshing = refreshed = False
        card_click_at = None
        offered_help = None
        assisted_focus = False
        deadline = monotonic() + _TIMEOUT
        waited_for_profile = False
        waiting_home = waiting_listings = False
        waiting_product = submitted = False
        gate_since=None
        observations={"home_wait":0,"list_wait":0,"detail_wait":0}
        def inspecting_specs():
            # The same item can mount the public specification panel only after
            # SKU selection. Never accept observations after submitting evidence.
            return bool(row.get("url") and study and (study.stages or refreshing) and
                        all(s in ("sku","variant") for s in study.stages))
        try:
            if self.process is None:
                self.process = _start()
                self.reader = Thread(target=self._read, daemon=True)
                self.reader.start()
            request={**row,"visualWait":True} if self.modes[row["platform"]]=="cua" else row
            self.process.stdin.write(json.dumps(request, ensure_ascii=False).encode("utf-8") + b"\n")
            self.process.stdin.flush()
        except OSError:
            return self._fail("browser_unavailable")
        while True:
            self.check()
            left = deadline - monotonic()
            if left <= 0:
                return self._fail(terminal or "timeout")
            try:
                line = self.messages.get(timeout=min(left, 0.4))
            except Empty:
                if not self.reader.is_alive() and self.messages.empty():
                    return self._fail(terminal or "browser_unavailable")
                if self.on_idle:
                    try:
                        self.on_idle(monotonic()-gate_since if gate_since is not None else 0)
                    except Exception:
                        # A response may already be on its way. Never let it be
                        # mistaken for a receipt for a later row after a stop.
                        self.close()
                        raise
                continue
            gate_since=None
            if not line:
                return self._fail(terminal or "browser_unavailable")
            try:
                event = json.loads(line) if line.endswith(b"\n") else None
            except (ValueError, RecursionError):
                event = None
            if terminal:
                # After an account notice accept only its final receipt. Never
                # dispatch a new model call or reuse a mismatched helper pipe.
                result = (_result(event.get("result"), row) if isinstance(event,dict)
                          and event.get("event")=="result" else None)
                if result and result["status"]==terminal:
                    return result
                return self._fail(terminal)
            if isinstance(event, dict):
                if event.get("event")=="refresh_detail":
                    if (not study or not row.get("refreshDetail") or stopped or self.quota_stopped
                            or refreshed or not detail_identity or not study.result
                            or study.stages[-1:]!=["detail"] or (manual and not confirmed_product)
                            or event!={"event":"refresh_detail","platform":row["platform"],"url":row["url"]}):
                        return self._fail("unexpected_response")
                    # Retire prior evidence before acknowledging a new read.
                    # Never merge page versions or replay option selection.
                    study.stages.pop()
                    study.supplement=study.result=None
                    study.observations.append(dict(state="unknown",action="observe",
                        reason="同款详情在审阅时有更新，已丢弃上一批内容并重新读取。"))
                    refreshing=refreshed=True
                    self.check()
                    self.on_gate(row,"refresh_detail")
                    try:
                        self.process.stdin.write(b'{"event":"refresh_detail","allow":true}\n')
                        self.process.stdin.flush()
                    except OSError:
                        return self._fail("browser_unavailable")
                    continue
                if event.get("event")=="confirmed_product":
                    if (not manual or stopped or confirmed_product or not study or study.stages
                            or not row.get("visualSKU") or not row.get("url")
                            or event!={"event":"confirmed_product","platform":row["platform"],"url":row["url"]}):
                        return self._fail("unexpected_response")
                    confirmed_product=True
                    continue
                if event.get("event")=="study":
                    from .m2_study import valid_event
                    if (not study or stopped or len(line)>_MAX_STUDY_LINE or
                            not valid_event(event,row,study.stages) or
                            event["stage"]=="supplement" and not study.can_supplement(event)):
                        return self._fail("unexpected_response")
                    if refreshing and (event["stage"]!="detail" or
                            any(event.get(k)!=v for k,v in detail_identity.items())):
                        return self._fail("cua_target_changed")
                    if event["stage"]=="detail":
                        refreshing=False
                        if "sections" in event and (not study.variant or study.variant["requested"]!=event["selected"]
                                or event["sku"]["groups"]!=[study.variant_group]):
                            return self._fail("cua_target_changed")
                        if (event.get("sku",{}).get("status") in ("confirmed","single") and event["selected"]
                                and (not study.variant or study.variant["requested"]==event["selected"])):
                            detail_identity={k:event[k] for k in ("url","title","selected","options","sku")}
                    if event["stage"]=="screen":
                        study.card_screen="card" in event["cards"][0]
                    start=monotonic()
                    if self.quota_stopped or (manual and (study.card_screen or
                            not confirmed_product and event["stage"] in ("variant","sku"))):
                        decision,status=None,"stopped"
                    else:
                        review_event=event
                        if event["stage"]=="supplement" and study.result["detail"].get("sku_review"):
                            review_event={**event,"sku":study.result["detail"]["sku_review"]}
                        decision,status=self._ask(row,event,_review,(study.need,review_event))
                    deadline+=monotonic()-start
                    index=-1
                    if status:
                        # Keep the evidence of a successful page read even if
                        # the model fails. Never click a fallback variant.
                        study.stages.append(event["stage"])
                    else:
                        index=study.accept(event,decision)
                    self.check()
                    try:
                        self.process.stdin.write(json.dumps({"event":"study","index":index}).encode()+b"\n")
                        self.process.stdin.flush()
                    except OSError:
                        return self._fail("browser_unavailable")
                    continue
                if event.get("event")=="observe":
                    stage=event.get("stage")
                    landed=bool(study and study.stages==["screen"] and study.pending_card and card_click_at==retries)
                    if (stopped or self.modes[row["platform"]]!="cua" or event.get("platform")!=row["platform"]
                            or (study and study.stages and not landed and not (stage=="detail_wait" and inspecting_specs()))
                            or not _valid_frame(event,row,card_selected=landed,observe=True)
                            or not (waiting_product if stage=="detail_wait" else waiting_listings if stage=="list_wait"
                                    else waiting_home and not (submitted or manual or waiting_listings or waiting_product))
                            or observations[stage]>=2):
                        return self._fail("unexpected_response")
                    observations[stage]+=1
                    start=monotonic()
                    prediction,status=self._ask(row,event,_observe,(event,))
                    deadline+=monotonic()-start
                    self.check()
                    if self.quota_stopped:
                        return self._fail("cua_unavailable")
                    reply={"event":"observation","state":prediction if not status else "unknown"}
                    if stage=="detail_wait" and study and row.get("url") and not status:
                        study.observed_detail(prediction)
                    try:
                        self.process.stdin.write(json.dumps(reply).encode()+b"\n")
                        self.process.stdin.flush()
                    except OSError:
                        return self._fail("browser_unavailable")
                    continue
                if event.get("event") == "vision":
                    if refreshed:
                        return self._fail("unexpected_response")
                    # Only the selected, pictured ID may request a click during a search.
                    card_selected=bool(study and study.stages==["screen"] and study.pending_card
                                       and not row.get("url") and event.get("stage")=="product"
                                       and card_click_at!=retries)
                    if (manual or stopped or (study and study.stages and not card_selected)
                            or (assisted_focus and event.get("stage")!="submit" and not card_selected)
                            or self.modes[row["platform"]]!="cua" or event.get("platform")!=row["platform"]):
                        return self._fail("unexpected_response")
                    if actions >= _MAX_ACTIONS + retries or not _valid_frame(event,row,card_selected=card_selected):
                        action, stopped = _STOP, "cua_stopped"
                    else:
                        actions += 1
                        start = monotonic()
                        action, stopped = self._vision(row,event)
                        deadline += monotonic() - start
                        if action==_RECAPTURE and stopped=="empty_control_crop":
                            stopped=None
                        if action.get("handoff"):
                            if card_selected:
                                action=_STOP
                            else:
                                offered_help="cua_focus_help" if event["stage"]=="focus" else "cua_visual_help"
                        if card_selected and not stopped and action.get("action")=="click":
                            card_click_at=retries
                        if event["stage"]=="submit" and not stopped and action.get("action")=="click":
                            submitted=True
                    self.check()
                    try:
                        self.process.stdin.write(json.dumps({"event":"action",**action}).encode() + b"\n")
                        self.process.stdin.flush()
                    except OSError:
                        return self._fail("browser_unavailable")
                    continue
                # Only inline PNGs need the larger line allowance.
                if len(line) > 128 * 1024:
                    return self._fail("unexpected_response")
                if event.get("event")=="progress":
                    landed=bool(study and study.stages==["screen"] and study.pending_card and card_click_at==retries)
                    if (event=={"event":"progress","platform":row["platform"],"stage":"waiting_home"}
                            and self.modes[row["platform"]]=="cua" and not row.get("url")
                            and not (stopped or manual or submitted or waiting_home or waiting_listings or waiting_product)
                            and not (study and study.stages)):
                        waiting_home=True
                        self.on_gate(row,"waiting_home")
                        continue
                    if (event=={"event":"progress","platform":row["platform"],"stage":"waiting_product"}
                            and not stopped and not waiting_product and self.modes[row["platform"]]=="cua"
                            and (landed or inspecting_specs() or row.get("url") and not (study and study.stages))):
                        waiting_product=True
                        self.on_gate(row,"waiting_product")
                        continue
                    if (not (study or submitted or manual) or row.get("url") or stopped or
                            (study and study.stages) or waiting_listings or
                            event!={"event":"progress","platform":row["platform"],"stage":"waiting_listings"}):
                        return self._fail("unexpected_response")
                    waiting_listings=True
                    self.on_gate(row,"waiting_listings")
                    continue
                if event.get("event")=="gate" and event.get("reason") in ("cua_focus_help","cua_visual_help"):
                    if (not offered_help or stopped!="cua_stopped" or manual or
                            event!={"event":"gate","platform":row["platform"],"reason":offered_help}):
                        return self._fail("unexpected_response")
                    self.on_gate(row,offered_help)
                    manual=offered_help=="cua_visual_help"
                    assisted_focus=not manual
                    offered_help=stopped=None
                    deadline=float("inf")
                    continue
                if event.get("event") == "retry":
                    if (stopped or manual or self.modes[row["platform"]] != "cua"
                            or event.get("platform") != row["platform"]
                            or set(event) != {"event", "platform", "attempt"}
                            or type(event["attempt"]) is not int or event["attempt"] != retries + 1
                            or retries >= _MAX_RETRIES):
                        return self._fail("unexpected_response")
                    retries += 1
                    # A moved submit target invalidates the proposed click,
                    # not a search that has already reached the results page.
                    if not waiting_listings and not waiting_product:
                        submitted=False
                    self.on_gate(row, f"cua_retry_{retries}")
                    continue
                if event == {"event":"gate", "platform":row["platform"], "reason":"cua_handoff"}:
                    if (stopped or manual or self.modes[row["platform"]] != "cua"
                            or retries != _MAX_RETRIES):
                        return self._fail("unexpected_response")
                    manual = True
                    deadline = float("inf")
                    self.on_gate(row, "cua_handoff")
                    continue
                if (event.get("event") == "gate" and event.get("platform") == row["platform"]
                        and event.get("reason") in _GATES):
                    if event["reason"] in PLATFORM_STOPS:
                        terminal = self.platform_stops[row["platform"]] = event["reason"]
                        deadline = monotonic() + 5
                        self.on_gate(row, terminal)
                        continue
                    if event["reason"]=="listing_timeout" and (
                            not waiting_listings or stopped or study and study.stages or set(event)!={"event","platform","reason"}):
                        return self._fail("unexpected_response")
                    if event["reason"]=="project_profile_in_use" and not waited_for_profile:
                        waited_for_profile = True
                        deadline += 60
                    if wait_for_user(row["platform"]) and event["reason"]!="project_profile_in_use":
                        # Human hand-off. Continue polling cancellation and helper EOF.
                        deadline = float("inf")
                        gate_since=monotonic()
                    self.on_gate(row, event["reason"])
                    continue
                if event.get("event") == "result":
                    result = _result(event.get("result"), row)
                    if result is not None:
                        if result["status"] in PLATFORM_STOPS:
                            self.platform_stops[row["platform"]] = result["status"]
                            return result
                        if refreshing and result.get("status")=="results_observed":
                            return self._fail("unexpected_response")
                        if (study and study.card_screen and not stopped and result["status"]=="results_observed"
                                and (card_click_at!=retries or not study.resolve_card(result))):
                            return self._fail("cua_target_changed")
                        return {"status":stopped} if stopped else result
            return self._fail("unexpected_response")
