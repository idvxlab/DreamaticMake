"""One speculative build during a human marketplace hand-off.

Only the original sourcing thread writes project state.  The worker gets a
frozen copy, a separate model connection and permission to stage one design.
"""
from copy import deepcopy
from functools import partial
from threading import Event,Thread

from . import codex_backend, m1, m1_agent, m1_completion, m1_integration, m2_browser
from . import m2_interfaces, m2_loop, m2_order, m2_sourcing

# Ignore short-lived gates. Reserve one further build for changed evidence.
WAIT_SECONDS=12
_DESIGN_KEYS="""attempt draft layout layout_history integration checked_shapes lessons
    checker_revision built_order built_pins decision_pins ready reference reserve_scope
    cad_feedback repair_scope cad_progress best_deviations review""".split()


class _Done(Exception):
    pass


class _Trial(m1.Session):
    draft_only=True

    def __init__(self,owner,state):
        self.cancelled=Event()
        self.child=None
        planner=owner.planner
        if planner is m1_agent.codex:
            planner=partial(planner,backend=partial(codex_backend.plan_once,track=self.track))
        super().__init__(owner.store,owner.token,planner)
        self.local=deepcopy(state)
        w=self.local["work"]
        self.initial=w["attempt"]
        self.starts={key:len(w[key]) for key in ("trace","observations")}
        self.event_start=len(state["events"])
        w["metrics"]={"calls":0,"tokens":{},"cad_s":0,"builds":0}
        w["remaining"]=1
        self.quota=None
        self.error=None
        self.thread=Thread(target=self._stage,name="gate-draft",daemon=True)

    def check(self):
        if self.cancelled.is_set():
            raise m1.Interrupted
        super().check()
        return self.local

    def track(self,child):
        # Model and CAD subprocesses run serially on this private worker.
        # Never signal the owner, the purchasing browser or its model server.
        self.child=child
        if self.cancelled.is_set() and child.poll() is None:
            child.kill()

    def stop(self):
        self.cancelled.set()
        if self.child is not None:
            try:
                self.track(self.child)
            except OSError:
                pass
        if self.thread.ident is not None:
            self.thread.join(2)

    def save(self,state):
        self.check()
        work=state["work"]
        if (work["attempt"]>self.initial and work["trace"][-1]["action"]=="inspect_step"):
            raise _Done

    def finish(self,status,message,*,release=False,ids=None):
        if release or ids is not None:
            raise ValueError("独立试排不能发布或改动现场记录")
        raise _Done

    def _stage(self):
        token=m1.m1_geometry._child_watcher.set(self.track)
        try:
            self.loop()
        except (_Done,m1.Interrupted):
            pass
        except codex_backend.QuotaUnavailable as exc:
            self.quota=exc
        except Exception as exc:
            # A speculative turn must not destroy a live browser session.
            self.error=type(exc).__name__
        finally:
            m1.m1_geometry._child_watcher.reset(token)

    def merge(self,state):
        work=state["work"]
        w=self.local["work"]
        cost=w["metrics"]
        totals=work["metrics"]
        m1.update_metrics(work,{"usage":cost["tokens"]})
        for view in cost.get("cad_views",[]):
            totals.setdefault("cad_views",[]).append({**view,"call":totals["calls"]+view["call"]})
        for key in ("calls","cad_s","builds"):
            totals[key]+=cost[key]
        work["remaining"]-=max(0,cost["calls"]-cost["builds"])
        status="未生成可用草稿"
        completed=(cost["builds"]==1 and w["trace"][-1]["action"]=="inspect_step")
        work.pop("gate_draft_reserved",None)
        work["attempt"]=w["attempt"]
        if (completed and work["order_id"]==w["order_id"] and work["source_items"]==w["source_items"]
                and work["revision"]==w["revision"] and state["facts"]==self.local["facts"]
                and w.get("decision_pins")==m2_interfaces.pins(self.store)):
            for key in _DESIGN_KEYS:
                if key in w:
                    work[key]=w[key]
                else:
                    work.pop(key,None)
            for key,start in self.starts.items():
                work[key].extend(w[key][start:])
            state["events"].extend(self.local["events"][self.event_start:])
            status="装配试排已检查" if work.get("ready") else "已记录试排问题"
        elif completed:
            status="试排依据已变，结果未采用"
        work["observations"].append({"notice":status+"。核对最新选型后再决定是否改版，不沿用未确认的款式。"})
        m1.log(state,"gate_draft_end",status=status,error=self.error,attempt=work["attempt"])
        return status


def source(owner,state,items,*,terminal):
    work=state["work"]
    browser=m2_browser.current()
    if (terminal or not browser or work.get("gate_draft_used") or work.get("ready")
            or work.get("manual") is not None or work.get("readonly") or work.get("offline")
            or work.get("pending_team") or not work.get("layout") or not items or not work.get("order_id")
            or work["remaining"]<2 or m1_completion.completion(work)["remaining_builds"]<2
            or not m2_order.link(dict(work),state.get("purchase"))):
        return m2_sourcing.run(owner,state,items,terminal=terminal)
    trial=None
    merged=False
    def poll(waited):
        nonlocal trial,merged
        if not trial and waited>=WAIT_SECONDS:
            owner.check()
            trial=_Trial(owner,state)
            work["gate_draft_used"]=True
            # A stopped owner cannot merge an old checkpoint into a resumed
            # task. Keep its slot charged until the worker reports actual use.
            work["gate_draft_reserved"]=True
            work["attempt"]+=1
            work["metrics"]["gate_draft_starts"]=work["metrics"].get("gate_draft_starts",0)+1
            work["step"]+="。等待期间同步试排装配"
            m1.log(state,"gate_draft_start",attempt=work["attempt"])
            owner.save(state)
            trial.thread.start()
        if trial and not merged and not trial.thread.is_alive():
            owner.check()
            merged=True
            status=trial.merge(state)
            work["step"]=work["step"].removesuffix("。等待期间同步试排装配")+"。"+status
            owner.save(state)
            if trial.quota:
                browser.quota_stopped=True
                raise trial.quota

    browser.on_idle=poll
    try:
        count=m2_sourcing.run(owner,state,items,terminal=terminal)
        if trial and trial.thread.is_alive():
            work["step"]="本轮检索已返回，正在核对并行装配草稿"
            owner.save(state)
            while trial.thread.is_alive():
                owner.check()
                trial.thread.join(.4)
        poll(0)
    except BaseException:
        if trial and trial.thread.is_alive():
            trial.stop()
        raise
    finally:
        browser.on_idle=None
    if trial:
        if work.get("ready"):
            m2_loop.snapshot(owner.store,work,m1.current(owner.store,state))
            fresh=work["built_order"]==m1._bill_version(state) and (
                work["integration"]["input_digest"]==m1_integration.snapshot(work))
            if not fresh:
                work["reference"]=work.pop("ready")
                if not work["integration"].get("gaps") and not m1_integration.recheck(work):
                    work["recheck_saved_draft"]=True
                work["observations"].append({"notice":"检索结果已更新。试排仅供参考，须按新依据复查后才可发布。"})
            owner.save(state)
    return count
