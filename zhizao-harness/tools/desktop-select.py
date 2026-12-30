"""Workbench JSONL child. No domain, input text or click target comes from stdin."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import sys
import threading
from time import monotonic,sleep

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"tools")]
from desktop_native import Hold
from desktop_window import Window,exclusive
from desktop_selection import Selection,NOTICES,approved_routes
from zhizao import m1,codex_backend
from zhizao.m2_visual_agent import VisualTask,_StaleScope


LINE_STOPS=frozenset(("no_match","unconfirmed","review_limit","contradiction","not_supported","query"))
STOP_NOTICES={
    "focus_changed":"采购窗口已失去焦点，已停止整单选型，未切回窗口或重试。",
    "target_changed":"原采购页面或标签已变化，已停止整单选型，未继续操作。",
    "user_input":"检查时输入状态发生变化，整单已停止。没有覆盖原内容。",
    "signin":"换件前发现需要登录，已停止整单选型。请在原窗口处理登录。",
    "verification":"换件前发现需要验证，已停止整单选型。请在原窗口处理验证。",
}


class Control:
    def __init__(self,batch=False):
        self.batch=batch
        self.reason=None
        self.resume=threading.Event()
        self._condition=threading.Condition()
        self._waiting=False
        self._next=None
        self.return_home=False

    def check(self):
        if self.reason:
            raise Hold(self.reason)

    def prepare(self):
        # Arm the hand-off before flushing the result. Never enqueue another
        # search while the preceding one is still interacting with the page.
        with self._condition:
            self.check()
            self._waiting=True
            self.resume.clear()

    def next_item(self):
        with self._condition:
            if not self._condition.wait_for(lambda:self.reason or self._next is not None,timeout=120):
                raise Hold("timeout")
            self.check()
            item,self._next=self._next,None
            return item

    def receive(self,message):
        with self._condition:
            if self.reason:
                return False
            action=message.get("command") if isinstance(message,dict) else None
            if action=="account_abnormal":
                self.reason="account_abnormal"
            elif action=="resume" and set(message)=={"command"}:
                if not self._waiting:
                    self.resume.set()
                return True
            elif self.batch and self._waiting and action in ("finish","return_home") and set(message)=={"command"}:
                self._next=()
                self.return_home=action=="return_home"
                self._waiting=False
            elif self.batch and self._waiting and action=="next" and not set(message)-{"command","part","row_index"}:
                part,index=message.get("part"),message.get("row_index")
                if isinstance(part,str) and part.strip():
                    self._next=(part,None)
                elif part in (None,"") and type(index) is int and index>=0:
                    self._next=(None,index)
                else:
                    self.reason="scope_changed"
                self._waiting=False
            else:
                self.reason="cancelled"
            self._condition.notify_all()
            return not self.reason and action=="next"

    def listen(self):
        buffer=b""
        try:
            while True:
                block=os.read(sys.stdin.fileno(),4096)
                if not block:
                    break
                buffer+=block
                if len(buffer)>8192:
                    break
                while b"\n" in buffer:
                    line,buffer=buffer.split(b"\n",1)
                    if not self.receive(json.loads(line)):
                        return
        except (OSError,ValueError,KeyError,TypeError):
            pass
        self.receive({"command":"cancel"})


def emit(record):
    print(json.dumps(record,ensure_ascii=False,separators=(",",":")),flush=True)


def finish(args,job,result):
    if job and result.get("reviewed"):
        from zhizao.m2_desktop_proof import record
        try:
            record(m1.Store(args.project.resolve(strict=True)),job.task,result)
        except (_StaleScope,Hold) as exc:
            result=stopped("scope_changed" if isinstance(exc,_StaleScope) else str(exc))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # Never synthesize a recovery receipt when the original is absent.
            pass
    emit(result)


def stopped(reason,job=None):
    if not reason.isascii() or not reason.replace("_","").isalnum():
        reason="worker_error"
    status={"cancelled":"cancelled","no_match":"no_match","worker_error":"failed"}.get(reason,"stopped")
    message=NOTICES.get(reason,"选型中断，未将本次观察用作推荐。请核对原窗口和工作台状态。")
    if os.environ.get("ZHIZAO_DESKTOP_NO_HANDOFF")=="1" and reason in (
            "signin","verification","obscured","browser_prompt","target_changed","focus_changed","user_input","page_error"):
        message="本次无人值守检查遇到需要人工确认的页面，已停止，未继续点击或提交搜索。"
    if reason=="no_match" and job and not job.usage.get("model_calls") and getattr(job,"grid_seen",True):
        message="本页未提取到能交给 AI 比较的商品卡片。没有进入详情，不能据此判断商城无货。"
    return dict(type="result",status=status,stage=reason,
                message=message,
                scope=getattr(getattr(job,"task",None),"scope",None),
                reviewed=getattr(job,"reviewed",[]) if reason in (
                    "identity","obscured","review_limit","unconfirmed","different_variant","changes","private",
                    "comparison_return_unconfirmed") else [],
                usage=job.usage if job else {})


def add_cooldown(event,window):
    if event.get("stage")=="restricted":
        delay=window.restriction_delay() if isinstance(window,Window) else 3600
        event["retry_after_seconds"]=delay
        event["message"]=f"平台限制了访问，已停止本次操作。至少等待 {(delay+59)//60} 分钟并遵守商城提示。"
    return event


def entry_focus_message(window):
    cause={
        "label":"网页上方的输入控件名称与已知地址栏不符，未读取输入值。",
        "control":"网页上方有输入焦点，控件类型或位置未能确认为地址栏。",
        "outside":"未能确认当前输入框属于原浏览器的工具栏。",
        "changed":"核对工具栏时输入焦点发生变化。",
        "unreadable":"已识别地址栏，但浏览器未提供可核对的值。",
        "empty":"已识别地址栏，回读为空，未提交地址。",
        "different":"已识别地址栏，回读内容与当前页面及商城首页均不一致。",
    }.get(getattr(window,"location_detail",None),"未能确认浏览器工具栏当前的输入状态。")
    return cause+"请保留需要的文字，退出编辑，点一下商城页面空白处。无需手动搜索。"


def ready_storefront(window,ctrl,*,clock=monotonic,delay=sleep):
    """Read-only wait before the first action. Never repeat a browser navigation."""
    reasons={
        "location_unconfirmed":None,
        "entry_input_focused":"另一个输入框仍有焦点。请点一下商城页面空白处，系统会重新检查。",
        "store_field_obscured":"未能确认搜索框的可见区域。若有遮挡请移开，无需手动搜索。",
        "store_button_obscured":"未能确认搜索按钮的可见区域。若有遮挡请移开，无需手动搜索。",
    }
    end=clock()+480
    shown=None
    while True:
        ctrl.check()
        if shown and clock()>=end:
            raise Hold(shown)
        try:
            bound=window.bind_store_search()
            if not shown:
                return bound
            if bound:
                ctrl.resume.clear()
                emit(dict(type="progress",stage="resumed",message="已重新确认原窗口、搜索框和搜索按钮，继续原任务。"))
                return True
            # Once a handoff starts, losing the search form is not a reason
            # to enter the toolbar or send navigation keys.
        except Hold as exc:
            reason=str(exc)
            if shown and reason in ("focus_changed","input_busy"):
                pass
            elif (reason not in reasons or not ctrl.batch or os.environ.get("ZHIZAO_DESKTOP_NO_HANDOFF")=="1"
                  or reason=="location_unconfirmed" and getattr(window,"location_refusal","")!="editing"):
                raise
            elif reason!=shown:
                shown=reason
                emit(dict(type="handoff",stage=reason,message=reasons[reason] or entry_focus_message(window)))
        # Never switch focus. Even after Resume a fresh pair of trusted
        # observations must be obtained in this exact tab and window.
        for _ in range(8):
            ctrl.check()
            delay(.5)


def run(args,ctrl):
    reason="unavailable"
    browser=getattr(args,"browser","dedicated")
    attached=browser in ("edge","chrome")
    label={"chrome":"Chrome","edge":"Edge"}.get(browser,"专用窗口")
    job=window=None
    selector=(args.part,args.row_index)
    seen=set()
    previous_check=ctrl.check
    try:
        with exclusive():
            while selector:
                ctrl.check()
                if selector in seen:
                    raise Hold("scope_changed")
                seen.add(selector)
                try:
                    task=VisualTask.from_purchase(m1.Store(args.project.resolve(strict=True)),revision=args.revision,
                        sheet_id=args.sheet,part=selector[0],row_index=selector[1],environment=args.platform,
                        check=ctrl.check,retain=False)
                except (ValueError,FileNotFoundError):
                    raise Hold("scope_changed") from None
                # A new in-memory task must not silently absorb a project edit
                # made while the parent was recording the last line.
                previous_check()
                task.check()
                previous_check=task.check
                try:
                    if not task._fit_context or task._specified:
                        raise Hold("not_supported")
                    # Both one-line and batch operations must use the host's
                    # scoped routes. Never replay an old receipt as a query.
                    query=approved_routes(task)[0]
                    def hint(stage,message):
                        emit(dict(type="progress",stage=stage,route="Windows 原生",message=message))
                    if window is None and attached:
                        site="京东" if args.platform=="JD" else "淘宝"
                        from zhizao.m2_desktop_proof import resumable_query,refine_after_mismatch,single_resumable_query
                        store=m1.Store(args.project.resolve(strict=True))
                        prior="" if ctrl.batch else single_resumable_query(store,task,query,browser)
                        entry=f"「{query}」的原搜索结果页或空白搜索框的首页" if prior else "首页，留空搜索框"
                        emit(dict(type="progress",stage="launch",route="Windows 原生",query=query,
                                  message=f"请在 25 秒内切到已打开的 {label} {site}{entry}并保持前台。不会新开浏览器。"))
                        if ctrl.batch and refine_after_mismatch(store,task):
                            query=approved_routes(task)[0]
                            emit(dict(type="progress",stage="refine",route="Windows 原生",query=query,
                                      message=f"按本行已有检索条件继续查「{query}」，不沿用旧商品型号。"))
                        if ctrl.batch:
                            prior=resumable_query(store,task,query)
                        window=Window.attach(args.platform,task.check,browser,hint,resume=ctrl.batch,resume_query=prior)
                        if ctrl.batch and getattr(window.edge,"campaign",False) is True:
                            hint("storefront_check","正在核对当前公开栏目是否有唯一可用的商城搜索框。")
                            if ready_storefront(window,ctrl):
                                hint("storefront_ready","已核对原标签的商城搜索框和搜索按钮，不再跳转首页。")
                            else:
                                hint("return_home",window.store_hint+"正在核对能否回到首页。")
                                window.restore_storefront()
                        entry="公开商品页，正在核实是否有可用的空搜索框" if window.entry_detail is True else "首页"
                        if getattr(window.edge,"store_search",False) is True:
                            entry="公开商城检索入口"
                        if prior and window.edge.resume_query==prior:
                            entry="原搜索结果页"
                        emit(dict(type="progress",stage="attached",route="Windows 原生",query=query,
                                  message=f"已接入前台 {label} 的{site}{entry}，仅在本次检索范围内操作。"))
                    elif window is None:
                        emit(dict(type="progress",stage="launch",route="Windows 原生",query=query,
                                  message="正在打开采购专用窗口。请保持该窗口在前台，遇到登录或验证会暂停。"))
                        window=Window.launch(args.platform,task.check)
                    else:
                        emit(dict(type="progress",stage="back" if attached else "launch",route="Windows 原生",query=query,
                                  message=f"正在返回原 {label} 搜索框，准备检索下一件。" if attached else
                                          "正在核对原采购窗口和本行要求，准备检索下一件。"))
                        window.next_line(task.check)
                    # On a single-line list retry read the screen from scratch,
                    # without even the previous unresolved ranking hints.
                    from zhizao.m2_desktop_proof import recent_unresolved
                    fresh_list=not ctrl.batch and attached and getattr(window.edge,"resume_query","")==query
                    task._desktop_recent=() if fresh_list else recent_unresolved(m1.Store(args.project.resolve(strict=True)),task)
                    task.check()
                    window.return_report=hint
                    job=Selection(task,window,emit,ctrl)
                    if not attached:
                        # Preserve the regular startup/login handoff, then
                        # bind the exact visible tab before any search input.
                        window.bind_dedicated_home(job.wait("home"))
                        attached=job.attached=True
                    result=job.run()
                except Hold as exc:
                    if str(exc) not in LINE_STOPS:
                        raise
                    result=stopped(str(exc),job)
                task.check()
                if not ctrl.batch:
                    if (job and getattr(job,"submitted",False) is True and attached and
                            result.get("status") in ("candidate","no_match")):
                        window.confirm_line()
                        # The reviewed object belongs to the verified pages,
                        # not the tab the browser activates during cleanup.
                        # Never turn a return failure into a new observation.
                        task.check()
                        ctrl.check()
                        hint("back","本件查阅结束，沿原路径返回搜索入口。")
                        try:
                            window.release_home(task.check)
                        except Hold as exc:
                            if (str(exc) not in ("edge_scope","return_unconfirmed","location_unconfirmed")
                                    or result.get("status")!="candidate" or result.get("stage")!="assessed"
                                    or not result.get("reviewed")):
                                raise
                            ctrl.check()
                            task.check()
                            warning="未确认已返回原检索入口，已停止浏览。保留返回前核对的候选。"
                            hint("return_unconfirmed",warning)
                            # The workbench validates message length in UTF-16
                            # code units. Keep the decision itself unchanged.
                            summary=result.get("message","")
                            combined=warning+summary
                            result=dict(result,message=combined if len(combined.encode("utf-16-le"))<=1040 else warning)
                        else:
                            task.check()
                            hint("home_ready","已回到原检索入口，未打开新窗口。")
                        ctrl.check()
                        task.check()
                    finish(args,job,result)
                    return 0
                if job:
                    window.confirm_line()
                ctrl.prepare()
                finish(args,job,result)
                job=None
                selector=ctrl.next_item()
                if not selector and ctrl.return_home:
                    try:
                        if not attached or window is None:
                            raise Hold("return_unconfirmed")
                        previous_check()
                        window.release_home(previous_check)
                    except Exception as exc:
                        reason=str(exc) if isinstance(exc,Hold) and str(exc) in NOTICES else "return_unconfirmed"
                        emit(add_cooldown(dict(type="return_failed",stage=reason,message=NOTICES[reason]),window))
                        return 3
                    emit(dict(type="returned",stage="home_ready",message="已回到本次检索入口，搜索框为空。"))
        return 0
    except _StaleScope:
        reason="scope_changed"
    except Hold as exc:
        reason=str(exc)
    except ImportError:
        reason="missing_driver"
    except codex_backend.QuotaUnavailable:
        reason="quota"
    except codex_backend.Unavailable:
        reason="unavailable"
    except Exception as exc:
        # Never put raw navigation URLs, browser labels or server errors in the journal.
        reason="worker_error"
        info=sys.exc_info()[2]
        while info.tb_next:
            info=info.tb_next
        print(type(exc).__name__,Path(info.tb_frame.f_code.co_filename).name,info.tb_lineno,file=sys.stderr)
    result=stopped(ctrl.reason or reason,job)
    add_cooldown(result,window)
    detail=getattr(getattr(window,"edge",None),"stop_detail","")
    if result["stage"]=="edge_scope" and isinstance(detail,str) and detail:
        result["message"]=detail+"。已停止，未接管其他页面。"
    if result["stage"]=="location_unconfirmed" and window is not None:
        reason=getattr(window,"location_refusal","")
        if reason=="source":
            result["message"]="浏览器地址栏未能与原商城页面相互确认，没有输入新地址。"
        elif reason=="destination":
            result["message"]="地址栏未能确认是预定的商城首页，未按回车，也未提交搜索。"
        elif reason=="editing":
            result["message"]=entry_focus_message(window)
    if result["stage"]=="store_button_obscured" and getattr(window,"store_hint",""):
        result["message"]=window.store_hint
    if result["stage"]=="obscured" and getattr(window,"listing_refusal",""):
        result["message"]=window.listing_refusal+"。未点击商品，已保留原结果页。"
    if ctrl.batch and result["stage"] in STOP_NOTICES:
        result["message"]=STOP_NOTICES[result["stage"]]
    finish(args,job,result)
    return 1 if result["status"]=="failed" else 0


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--project",required=True,type=Path)
    p.add_argument("--revision",required=True,type=int)
    p.add_argument("--sheet",required=True)
    p.add_argument("--batch",action="store_true")
    p.add_argument("--browser",choices=("edge","chrome","dedicated"),default="dedicated")
    item=p.add_mutually_exclusive_group(required=True)
    item.add_argument("--part")
    item.add_argument("--row-index",type=int)
    p.add_argument("--platform",required=True,choices=("JD","Taobao"))
    args=p.parse_args()
    ctrl=Control(args.batch)
    threading.Thread(target=ctrl.listen,daemon=True).start()
    return run(args,ctrl)


if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
