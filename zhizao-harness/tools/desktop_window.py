"""A single user-visible procurement window, with no CDP, profile reads or clipboard."""
from __future__ import annotations
from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import subprocess
from time import monotonic,sleep

import desktop_native as win
from zhizao.m2_desktop_views import (canonical, matches_query, search_pair, same_search_field,
                                     scroll_targets, SECTION_LABELS, section_witness)
from zhizao.m2_desktop_guard import classify, SAFE_PAGES

ROOT=Path(__file__).resolve().parents[1]
HOMES={"JD":"https://www.jd.com/","Taobao":"https://www.taobao.com/"}


@contextmanager
def exclusive():
    if os.name!="nt":
        raise win.Hold("unsupported_os")
    k=ct.WinDLL('kernel32',use_last_error=True)
    k.CreateMutexW.argtypes=[ct.c_void_p,w.BOOL,w.LPCWSTR]
    k.CreateMutexW.restype=w.HANDLE
    k.CloseHandle.argtypes=[w.HANDLE]
    k.ReleaseMutex.argtypes=[w.HANDLE]
    ct.set_last_error(0)
    handle=k.CreateMutexW(None,True,"Local\\ZhizaoHarness.ReadOnlyDesktop")
    if not handle or ct.get_last_error()==183:
        if handle:
            k.CloseHandle(handle)
        raise win.Hold("busy")
    try:
        yield
    finally:
        k.ReleaseMutex(handle)
        k.CloseHandle(handle)


def configuration(site):
    if site not in HOMES:
        raise win.Hold("unsupported_site")
    root=os.environ.get("ZHIZAO_WEB_STATE") or str(Path(os.environ["LOCALAPPDATA"])/"ZhizaoHarness/preflight/web")
    script="""const {resolveBrowser}=require('./tools/market-browser.cjs');
    resolveBrowser(process.argv[1],process.argv[2]).then(x=>console.log(JSON.stringify(x))).catch(()=>process.exit(1))"""
    try:
        return json.loads(subprocess.check_output(["node","-e",script,root,site],cwd=ROOT,
                 timeout=12,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW))
    except (OSError,ValueError,subprocess.SubprocessError):
        raise win.Hold("browser_configuration") from None


def dedicated_pids(config):
    # A second launch can be forwarded to an already open, dedicated process.
    # Only retrieve PID(s) for the signed installation + exact profile switch.
    # Personal browsers cannot match. No process command lines are returned.
    script=r"""
    $exe=$env:ZZ_BROWSER_EXE
    $name=[IO.Path]::GetFileName($exe)
    $profileArg='--user-data-dir='+$env:ZZ_BROWSER_PROFILE
    $quotedProfile='--user-data-dir="'+$env:ZZ_BROWSER_PROFILE+'"'
    Get-CimInstance Win32_Process -Filter "Name='$name'" | Where-Object {
        $_.ExecutablePath -eq $exe -and $_.CommandLine -notmatch '\s--type=' -and
        (($_.CommandLine+' ').Contains(' '+$quotedProfile+' ') -or
         ($_.CommandLine+' ').Contains(' "'+$profileArg+'" ') -or
         ($_.CommandLine+' ').Contains(' '+$profileArg+' '))
    } | ForEach-Object { $_.ProcessId }
    """
    env=dict(os.environ,ZZ_BROWSER_EXE=config["executable"],ZZ_BROWSER_PROFILE=config["profile"])
    cmd=[str(Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"),
         "-NoProfile","-NonInteractive","-Command",script]
    try:
        pids=subprocess.check_output(cmd,env=env,timeout=12,stderr=subprocess.DEVNULL,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
        return [int(v) for v in pids.splitlines() if v.isdigit()]
    except (OSError,subprocess.SubprocessError):
        raise win.Hold("browser_configuration") from None


class Window:
    attached=False
    entry_detail=False

    @classmethod
    def attach(cls,site,check,browser="edge",report=None,resume=False,resume_query=""):
        import desktop_edge
        return desktop_edge.attach(cls,site,check,browser=browser,report=report,resume=resume,resume_query=resume_query)

    def resume_results(self,query):
        """Bind a previously submitted, exact public query without touching its edit field."""
        if (not self.attached or not query or self.home or self.return_path or self.entry_detail
                or self.edge.resume_query!=query or self.edge.start!=self.edge.current):
            raise win.Hold("edge_scope")
        view,status=self._public_view()
        if (status!="results" or not matches_query(view[1],self.site,query)
                or self.edge.confirm(self._tabs(),view[1])!=self.edge.start):
            raise win.Hold("edge_scope")
        self.home=(*self.edge.start,query)
        self.return_path=[self.edge.start]

    def entry_page(self,url,status):
        return (status=="home" or self.entry_detail and status=="detail"
                and self.edge.at_entry and self.edge.start==self.edge.current and self.edge.start[1]==url)

    def store_hit_point(self,node):
        """Check inside this control only, staying clear of icons at edit edges."""
        x,y=node.center
        l,t,r,b=node.box
        points=[(x,y)]
        if node.role in (50003,50004):
            points.extend([((2*l+r)//3,y),((l+2*r)//3,y)])
        else:
            points.extend([((3*l+r)//4,y),((l+3*r)//4,y),(x,(3*t+b)//4),(x,(t+3*b)//4)])
        for point in dict.fromkeys(points):
            if node.contains(*point) and self.hit(node,point):
                return point
        return None

    def bind_store_search(self):
        """Only a stable, unambiguous public search form on the original store tab."""
        if (not self.attached or self.site!="Taobao" or not self.edge.campaign or self.home
                or self.return_path or self.edge.current!=self.edge.start or self.edge.transition):
            raise win.Hold("edge_scope")
        from zhizao.m2_desktop_views import SEARCH,visible
        first=None
        self.store_hint=""
        for _ in range(2):
            view=self.observe()
            status=classify(view[1],view[2],self.site)
            if status!="campaign" or view[1]!=self.edge.start[1]:
                raise win.Hold(status if status not in SAFE_PAGES else "edge_scope")
            pair=search_pair(view[0],view[2])
            if not pair:
                inputs=sum(n.role in (50003,50004) and visible(view[0],n) for n in view[2])
                controls=sum(n.role in (50000,50005,50020) and n.name.replace(" ","") in SEARCH
                             and visible(view[0],n) for n in view[2])
                self.store_hint=f"可见输入控件 {inputs} 个，明确标记的搜索按钮或文字 {controls} 个，未能确认唯一组合。"
                return False
            self.check_store_focus(view[0],view[1],pair[0])
            if not self.store_hit_point(pair[0]):
                self.store_hint="搜索框的可见区域无法核实。请收起遮挡搜索框的内容，未点击或提交。"
                raise win.Hold("store_field_obscured")
            if not self.store_hit_point(pair[1]):
                role={50020:"文字",50000:"按钮",50005:"链接"}.get(pair[1].role,"控件")
                kind=self.reader.store_hit_kind(pair[1])
                self.store_hint=f"搜索框可用，但搜索{role}的可见区域命中了{kind}。未点击，也未切换页面。"
                raise win.Hold("store_button_obscured")
            if first and not same_search_field(first,view):
                self.store_hint="两次读到的搜索区位置不同。"
                raise win.Hold("field_changed")
            first=view
            sleep(.75)
        self.check_store_focus(view[0],view[1],pair[0])
        self.edge.store_search=True
        return True

    def check_store_focus(self,bounds,url,field):
        """Never blur an unknown edit to start a search on a public storefront."""
        focus=self.reader.a.GetFocusedElement()
        if not focus or focus.CurrentControlType not in (50003,50004) or not focus.CurrentHasKeyboardFocus:
            return
        rect=getattr(focus,"CurrentBoundingRectangle",None)
        if rect is None:
            raise win.Hold("entry_input_focused")
        if rect.bottom<=bounds[1]:
            # A preceding, interrupted return can leave the fixed store root
            # in the toolbar. Never submit, edit or follow an address here.
            reason=self.reader.location_status((url,HOMES[self.site]),bounds[1],focus=focus)
            if reason=="matched":
                return
            self.location_refusal="editing"
            self.location_detail=reason
            raise win.Hold("location_unconfirmed")
        if (rect.left,rect.top,rect.right,rect.bottom)!=field.box:
            raise win.Hold("entry_input_focused")
        self.reader.focused_edit(field.box)

    def public_kind(self,view):
        status=classify(view[1],view[2],self.site)
        if (status=="campaign" and self.attached and self.edge.store_search
                and self.edge.start[1]==view[1] and search_pair(view[0],view[2])):
            return "home"
        return status

    def _focused_result_query(self,view,query):
        """A storefront can autofocus the query it has just displayed."""
        box,url,rows=view
        if (not query or classify(url,rows,self.site)!="results" or
                not matches_query(url,self.site,query)):
            return False
        pair=search_pair(box,rows)
        if not pair:
            return False
        try:
            return self.reader.focused_edit(pair[0].box)==(pair[0].box,query)
        except win.Hold as exc:
            if str(exc) in ("not_search_field","field_focus_changed","unknown_input"):
                return False
            raise

    def restore_storefront(self):
        """Return a confirmed detail, resumed list or public campaign to the store.

        No arbitrary address, history traversal, new window or clipboard. A
        field outside the browser toolbar is never allowed to receive text.
        """
        if (not self.attached or
                not self.edge.at_entry or self.edge.start!=self.edge.current or self.edge.transition
                or self.edge.landing or self.edge.returns or self.edge.retreat or self.edge.returning_home):
            raise win.Hold("edge_scope")
        origin=self.edge.start
        from_results=bool(self.edge.resume_query)
        campaign=self.edge.campaign
        if from_results:
            if (self.return_path!=[origin] or self.home!=(*origin,self.edge.resume_query)
                    or self.entry_detail or not self.line_tab):
                raise win.Hold("edge_scope")
        elif not (self.entry_detail or campaign) or self.home or self.return_path:
            raise win.Hold("edge_scope")
        if campaign:
            view=self.observe()
            status=classify(view[1],view[2],self.site)
            if status!="campaign":
                raise win.Hold(status if status not in SAFE_PAGES else "edge_scope")
            if not self._store_signs(view):
                raise win.Hold("campaign_unconfirmed")
        else:
            view,status=self._public_view()
        if origin[1]!=view[1] or not (
                status=="results" and from_results and matches_query(view[1],self.site,self.edge.resume_query)
                or status=="campaign" and campaign
                or status=="detail" and not from_results and canonical(view[1],self.site)):
            raise win.Hold("edge_scope")
        # The search bar can arrive between the last poll and this read. Let
        # search() revalidate the field and its contents before any typing.
        pair=search_pair(view[0],view[2])
        if not campaign and not from_results and pair and self.hit(pair[0],pair[0].center):
            return False
        dest=HOMES[self.site]
        before=self.reader.a.GetFocusedElement()
        if (before and before.CurrentControlType in (50003,50004) and before.CurrentHasKeyboardFocus
                and not (from_results and self._focused_result_query(view,self.edge.resume_query))):
            raise win.Hold("entry_input_focused")
        def ensure(expected=None):
            self.guard_source(origin)
            if expected and not self.reader.location_matches(expected,view[0][1]):
                self.location_refusal="source" if expected==origin[1] else "destination"
                raise win.Hold("location_unconfirmed")
        try:
            self.before=ensure
            self.driver.focus_location()
            sleep(.8)
            self.before=lambda:ensure(origin[1])
            self.driver.type_text(dest)
            sleep(.8)
            self.before=lambda:ensure(dest)
            self.driver.accept_location()
        finally:
            self.before=None
        prior=self.edge
        prior.returning_home=True
        try:
            self._await_storefront(origin)
        finally:
            prior.returning_home=False
        if from_results:
            self.home=(*self.edge.start,"")
            self.previous_query=""
            self.return_path=[self.edge.start]
        return True

    @staticmethod
    def _store_signs(view):
        box,_,rows=view
        # Do not type or click anything inside a promotion. An entry must
        # visibly identify as a shop, even before the browser-toolbar guard.
        labels={n.name.strip() for n in rows if n.role in (50000,50005,50020)}
        return bool(search_pair(box,rows) or len(labels & {
            "淘宝首页","淘宝网","天猫","天猫超市","聚划算","淘宝直播","淘工厂","淘宝闪购","猜你喜欢","搜索"})>=2)

    def _await_storefront(self,origin):
        from desktop_edge import Scope,selected
        if (not self.attached or not (self.entry_detail or self.edge.resume_query or self.edge.campaign) or not self.edge.returning_home
                or not self.edge.at_entry or self.edge.start!=origin or self.edge.current!=origin):
            raise win.Hold("edge_scope")
        until=monotonic()+22
        stable=None
        while monotonic()<until:
            sleep(.6)
            self.guard()
            # Keep the same tab and verified browser. Check the destination
            # address before any accessibility labels on the new page.
            try:
                _,_,url=self.reader.document()
                self.edge.check(self._tabs(),url)
                # Do not bind the new scope while a document is empty or
                # being replaced. The old item can display a gate as well.
                view=self.observe()
            except win.Hold as exc:
                if str(exc)=="no_document":
                    stable=None
                    continue
                raise
            _,actual,rows=view
            state=classify(actual,rows,self.site)
            if state=="campaign" and self.edge.campaign and actual==origin[1]:
                stable=None
                continue
            if state not in SAFE_PAGES:
                raise win.Hold(state)
            tabs=self._tabs()
            page=self.edge.check(tabs,actual)
            if selected(tabs)!=(origin[0],self.edge.known):
                raise win.Hold("edge_scope")
            if actual!=url or actual==origin[1] or not rows:
                stable=None
                continue
            if state!="home":
                raise win.Hold("edge_scope")
            if page!=stable:
                stable=page
                continue
            self.edge=Scope(self.site,tabs,actual)
            self.entry_detail=False
            return
        raise win.Hold("return_unconfirmed")

    def __init__(self,h,pid,site,check):
        self.h,self.pid,self.site,self.check=h,pid,site,check
        self.reader=win.Reader(h,lambda url:canonical(url,site))
        self.reader.platform=site
        self.search_label_changed=False
        self.before=None
        self.last=None
        self.home=None
        self.reuse_form=None
        self.previous_query=""
        self.line_tab=None
        self._observing=False
        self.loading_product=""
        self.return_report=None
        self.driver=win.Driver(h,self.guard)

    @classmethod
    def launch(cls,site,check):
        import comtypes.client
        config=configuration(site)
        previous=dedicated_pids(config)
        old={(pid,w) for pid in previous for w in win.chrome_windows(pid)}
        check()
        foreground=win.u.GetForegroundWindow()
        proc=subprocess.Popen([config["executable"],"--user-data-dir="+config["profile"],
               "--disable-sync","--new-window",HOMES[site]],stdin=subprocess.DEVNULL,
               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,close_fds=True)
        until=monotonic()+16
        while monotonic()<until:
            check()
            pids=previous+([proc.pid] if proc.poll() is None else [])
            targets=[(pid,h) for pid in pids for h in win.chrome_windows(pid) if (pid,h) not in old]
            if len(targets)==1:
                pid,h=targets[0]
                if win.owner(h)==pid and pid in dedicated_pids(config):
                    check()
                    win.present_new(h,pid,foreground)
                    return cls(h,pid,site,check)
            sleep(.25)
        raise win.Hold("browser_window")

    def guard(self):
        self.check()
        win.front(self.h,self.pid)
        if self.attached:
            self.edge.check_tab(self._tabs())
        if self.before:
            self.before()

    def bind_dedicated_home(self,view):
        """After normal startup/login, borrow the dedicated tab just like Edge."""
        from desktop_edge import Scope
        if self.attached or self.home or self.before or not view:
            raise win.Hold("edge_scope")
        self.reader.single_document=True
        current,kind=self._public_view(view)
        if kind!="home":
            raise win.Hold("edge_scope")
        self.attached=True
        self.edge=Scope(self.site,self._tabs(),current[1])
        self.return_path=[]
        self.reader.authorize=self.authorize
        self._public_view(current)

    def authorize(self,url):
        self.check()
        win.front(self.h,self.pid)
        observing=getattr(self,"_observing",False) is True and self.before is None
        path=getattr(self,"return_path",None) if observing else None
        loading=getattr(self,"loading_product","")
        prior=self.edge.current
        try:
            self.edge.check(self._tabs(),url,observing=observing,refresh_path=path,
                allow_default_sku=bool(path and loading and canonical(prior[1],self.site)==loading))
        except win.Hold as exc:
            if (str(exc)=="no_document" and self.edge.current!=prior
                    and getattr(self,"return_report",None)):
                self.return_report("page_refresh","同一页面加载了新信息，已丢弃旧画面，重新核对目标。")
            raise

    def observe(self):
        navigating=(self.attached and not self.before and
                    (self.edge.transition or self.edge.returning_home or self.edge.returns))
        for attempt in range(4):
            previous=getattr(getattr(self,"edge",None),"current",None)
            try:
                self.guard()
                self._observing=True
                try:
                    result=self.reader.snapshot()
                finally:
                    self._observing=False
                self.guard()
            except win.DocumentReplaced:
                if navigating:
                    self.guard()
                    raise win.Hold("no_document") from None
                raise
            except win.Hold as exc:
                if (str(exc)=="no_document" and previous and previous!=self.edge.current
                        and not self.before and attempt<3):
                    # Scope explicitly re-bound a late, equivalent URL. Do not
                    # leak a stale frame, even to callers outside wait().
                    self.check()
                    sleep(.35)
                    continue
                # Only a previously dispatched transition can temporarily
                # expose zero/two selected tabs or main documents. Never
                # interact with them or choose a side of a split view.
                if not navigating or str(exc)!="edge_ambiguous" or attempt==3:
                    raise
                self.check()
                win.front(self.h,self.pid)
                sleep(.45*(attempt+1))
                continue
            self.last=result
            return result

    def restriction_delay(self):
        from zhizao.m2_desktop_guard import cooldown_seconds
        return cooldown_seconds(self.last[2]) if self.last else 3600

    def picture(self,area):
        return self.pictures([area])[0]

    def listing_preview(self,area,verify):
        """A proposal-only public listing crop. Other screenshots stay exact."""
        if not self.attached or self.last is None or self.before is not None:
            raise win.Hold("target_changed")
        def guard():
            self.guard()
            live=self.reader.snapshot()
            code=classify(live[1],live[2],self.site)
            if code!="results":
                raise win.Hold(code)
            if live[:2]!=self.last[:2]:
                raise win.Hold("target_changed")
            verify(live)
            self.guard()
        return win.window_crops(self.h,[area],guard)[0]

    def pictures(self,areas):
        if self.last is None:
            raise win.Hold("target_changed")
        from zhizao.m2_desktop_views import overlap
        areas=tuple(areas)
        def local(rows):
            return [(n.role,n.name,n.box,n.props,n.product) for n in rows if any(overlap(a,n.box) for a in areas)]
        expected,address,nodes=self.last
        def guard():
            self.guard()
            bounds,url,rows=self.reader.snapshot()
            code=classify(url,rows,self.site)
            if code not in SAFE_PAGES:
                raise win.Hold(code)
            if bounds!=expected or url!=address or local(nodes)!=local(rows):
                raise win.Hold("changes")
            self.guard()
        return win.window_crops(self.h,areas,guard)

    def hit(self,node,point):
        self.guard()
        win.hit(self.h,*point)
        return self.reader.hits_node(node,point)

    def focused(self):
        if self.attached:
            pair=self.last and search_pair(self.last[0],self.last[2])
            if not pair:
                raise win.Hold("not_search_field")
            for attempt in range(3):
                try:
                    return self.reader.focused_edit(pair[0].box)
                except win.Hold as exc:
                    if str(exc)!="field_focus_changed" or attempt==2:
                        raise
                    sleep(.4)
                    # No new input. Repeat only a read on the same bound page.
                    win.front(self.h,self.pid)
                    self.check()
        return self.reader.focused_edit()

    def _tabs(self):
        return [(key,active,select) for key,active,select,_ in self._browser_tabs()]

    def _browser_tabs(self):
        """Browser chrome only. Avoid page tabs and never inspect unrelated titles."""
        from comtypes.client import GetModule
        m=GetModule("UIAutomationCore.dll")
        api=self.reader.a
        root=api.ElementFromHandle(self.h)
        elements=root.FindAll(4,api.CreatePropertyCondition(30003,50019))
        if elements.Length>80:
            return []
        walker=api.ControlViewWalker
        result=[]
        for i in range(elements.Length):
            tab=elements.GetElement(i)
            if not self.attached and (tab.CurrentIsOffscreen or not tab.CurrentIsEnabled):
                continue
            ancestor=tab
            for _ in range(20):
                ancestor=walker.GetParentElement(ancestor)
                if not ancestor or ancestor.CurrentControlType==50030:
                    break
                if api.CompareElements(ancestor,root):
                    pattern=tab.GetCurrentPattern(m.UIA_SelectionItemPatternId)
                    if pattern:
                        select=pattern.QueryInterface(m.IUIAutomationSelectionItemPattern)
                        result.append((tuple(tab.GetRuntimeId()),bool(select.CurrentIsSelected),select,tab))
                    elif self.attached:
                        raise win.Hold("edge_ambiguous")
                    break
        return result

    def _tab_close_command(self,key):
        """Only a native button directly under this selected browser tab.

        Do not search the page, use coordinates, invoke the tab itself or
        infer a close action from an icon. Not all browser views expose one.
        """
        from comtypes.client import GetModule
        m=GetModule("UIAutomationCore.dll")
        tabs=self._browser_tabs()
        if [(k,active) for k,active,_,_ in tabs if active or k==key]!=[(key,True)]:
            raise win.Hold("target_changed")
        tab=next(control for k,_,_,control in tabs if k==key)
        if tab.CurrentIsOffscreen or not tab.CurrentIsEnabled:
            return None
        api=self.reader.a
        children=tab.FindAll(2,api.CreatePropertyCondition(30003,50000))
        if children.Length>12:
            return None
        matches=[]
        for i in range(children.Length):
            button=children.GetElement(i)
            if button.CurrentIsOffscreen or not button.CurrentIsEnabled:
                continue
            label=(button.CurrentName or "").strip().casefold()
            for suffix in ("(ctrl+w)","（ctrl+w）"):
                label=label.removesuffix(suffix).rstrip()
            if label not in ("关闭标签页","关闭标签","关闭选项卡","关闭","close tab","close"):
                continue
            if not api.CompareElements(tab,api.ControlViewWalker.GetParentElement(button)):
                return None
            matches.append(button)
        if len(matches)!=1:
            return None
        pattern=matches[0].GetCurrentPattern(m.UIA_InvokePatternId)
        if not pattern:
            return None
        return pattern.QueryInterface(m.IUIAutomationInvokePattern).Invoke

    def close_child(self,source,target):
        """Release a single task-created tab. The caller verifies the arrival."""
        if not self.attached or self.edge.child_parent(self.return_path)!=target:
            return False
        self.guard_source(source)
        # Closing a selected list does not guarantee that the browser will
        # activate its opener. When another tab could be selected, the final
        # release must explicitly select the pinned home via the usual return
        # path. Between lines we still use the same owned list and close its
        # detail children normally. Never address an inactive close button.
        keep_list=(getattr(self,"_releasing_home",False) is True and self.site=="Taobao"
                   and self.return_path==[target,source] and self.edge.start==target
                   and self.edge.returns=={target} and len(self.edge.known)>2
                   and classify(target[1],(),self.site)=="home"
                   and classify(source[1],(),self.site)=="results"
                   and matches_query(source[1],self.site,self.edge.list_query))
        invoke=None if keep_list else self._tab_close_command(source[0])
        if not invoke and not keep_list:
            if getattr(self,"return_report",None):
                self.return_report("kept_tab","无法确认本次新标签的关闭按钮，保留该页，仅切回原标签。")
            return False
        focus=self.reader.a.GetFocusedElement()
        if (focus and focus.CurrentHasKeyboardFocus and focus.CurrentControlType in (50003,50004)
                and not (self.last and self.last[1]==source[1] and
                         Window._focused_result_query(self,self.last,self.edge.list_query))):
            raise win.Hold("entry_input_focused")
        if keep_list:
            if getattr(self,"return_report",None):
                self.return_report("kept_tab","关闭结果页可能切到其他标签。保留该页，直接切回本次检索的原首页。")
            return False
        self.edge.begin_close(self._tabs(),source,target,self.return_path)
        self.guard_source(source)
        invoke()
        return True

    def _batch_tabs(self):
        from comtypes import COMError
        self.guard()
        try:
            tabs=self._tabs()
        except (COMError,ValueError,TypeError,OSError):
            return [],None
        selected=[key for key,current,_ in tabs if current and key]
        return (tabs,selected[0]) if len(selected)==1 else ([],None)

    def _public_view(self,expected=None):
        view=self.observe()
        status=Window.public_kind(self,view)
        if status not in SAFE_PAGES:
            raise win.Hold(status)
        if not view[2] or (expected and view[:2]!=expected[:2]):
            raise win.Hold("target_changed")
        return view,status

    def pin_home(self,view,query):
        """Record only the tab that contains our own confirmed search text."""
        _,key=self._batch_tabs()
        current,status=self._public_view(view)
        pair=search_pair(current[0],current[2])
        if not pair or self.focused()!=(pair[0].box,query):
            raise win.Hold("target_changed")
        if self.attached and getattr(self,"reuse_form",None):
            if (status!="results" or self.reuse_form!=(key,view[1]) or not self.edge.owns_list(self.return_path)
                    or self.edge.check(self._tabs(),view[1])!=self.reuse_form):
                raise win.Hold("edge_scope")
            self.previous_query=""
            return
        if not Window.entry_page(self,view[1],status):
            raise win.Hold("target_changed")
        if self.attached:
            if self.edge.confirm(self._tabs(),view[1])!=(key,view[1]):
                raise win.Hold("edge_scope")
            self.return_path=[(key,view[1])]
        self.home=(key,view[1],query)
        self.previous_query=""

    def record_page(self,view):
        self.guard()
        if not self.return_path or view[:2]!=self.last[:2]:
            raise win.Hold("edge_scope")
        if getattr(self,"reuse_form",None):
            if (self.return_path!=[self.edge.start,self.reuse_form] or self.edge.current!=self.reuse_form
                    or not self.edge.transition or self.edge.transition[0]!="results"
                    or self.edge.landing!=(self.reuse_form[0],view[1])):
                raise win.Hold("edge_scope")
            self.return_path[1]=self.edge.confirm(self._tabs(),view[1])
            self.reuse_form=None
            return
        page=self.edge.confirm(self._tabs(),view[1])
        if page!=self.return_path[-1]:
            if len(self.return_path)>=4:
                raise win.Hold("edge_scope")
            self.return_path.append(page)

    def allow_return(self,key,url):
        self.edge.allow_return((key,url),self.return_path)

    def _stable_landing(self,view):
        if not self.attached or not view or not self.edge.transition or not self.return_path:
            raise win.Hold("edge_scope")
        for _ in range(2):
            sleep(.6)
            current,status=self._public_view(view)
            if status!="detail":
                raise win.Hold("edge_scope")
        return current

    def discard_landing(self,view):
        from desktop_return import return_results
        current=self._stable_landing(view)
        page=self.edge.discard(self._tabs(),current[1],self.return_path)
        self.return_path.append(page)
        base=0 if self.edge.resume_query else 1
        Window._return_to(self,return_results,self.return_path[base][0],current)
        if self.edge.retreat or len(self.return_path)!=base+1:
            raise win.Hold("return_unconfirmed")
        return self.last

    def dismiss_same_page(self,view):
        current=self._stable_landing(view)
        if (self.edge.transition[0]!="variant" or self.edge.landing or
                self.edge.current!=self.return_path[-1] or self.edge.returns):
            raise win.Hold("edge_scope")
        if self.edge.check(self._tabs(),current[1])!=self.edge.current:
            raise win.Hold("edge_scope")
        self.edge.transition=None
        return current

    def finish_return(self,key,url):
        closing=self.edge.closing
        self.edge.finish_return(self._tabs(),(key,url))
        if closing and getattr(self,"return_report",None):
            self.return_report("tab_closed","已关闭本次检索打开的标签，并确认已回到原页面。")

    def guard_source(self,source):
        """An allowed destination is never a valid origin for a second Back."""
        self.check()
        win.front(self.h,self.pid)
        box,url,rows=self.reader.snapshot()
        status=classify(url,rows,self.site)
        if status=="campaign" and self.edge.campaign and self.edge.start==source:
            if not self._store_signs((box,url,rows)):
                raise win.Hold("campaign_unconfirmed")
        elif status not in SAFE_PAGES:
            raise win.Hold(status)
        if not rows:
            raise win.Hold("no_document")
        if (self.edge.check_tab(self._tabs()),url)!=source:
            raise win.Hold("target_changed")
        self.check()
        win.front(self.h,self.pid)

    def _return_to(self,action,*args):
        # A stalled Back must never be replayed. Keep explicit platform and
        # account notices intact rather than reporting a generic timeout.
        try:
            return action(self,*args)
        except win.Hold as exc:
            if str(exc) in ("timeout","target_changed","no_document"):
                raise win.Hold("return_unconfirmed") from None
            raise

    def confirm_line(self):
        # No input here. In particular an account warning that appeared while
        # the model examined a screenshot must beat even a normal "no match".
        _,self.line_tab=self._batch_tabs()
        self._public_view(self.last)

    def release_home(self,check):
        """Return for the next design round and clear only our exact last query."""
        if not self.attached or not self.home or not self.previous_query and not self.line_tab:
            raise win.Hold("return_unconfirmed")
        self._releasing_home=True
        try:
            self.next_line(check,reuse=False)
        finally:
            self._releasing_home=False
        for _ in range(12):
            self.check()
            view,state=self._public_view()
            if not Window.entry_page(self,view[1],state) or view[1]!=self.home[1]:
                raise win.Hold("return_unconfirmed")
            pair=search_pair(view[0],view[2])
            if pair and (point:=self.store_hit_point(pair[0])):
                break
            sleep(.35)
        else:
            raise win.Hold("return_unconfirmed")
        field=pair[0]
        self.check_store_focus(view[0],view[1],field)
        self.deliver(view,"click",target=field,point=point)
        current,_=self._public_view(view)
        edit=self.focused()
        if edit[0]!=field.box or edit[1] not in ("",self.previous_query):
            raise win.Hold("unknown_input")
        if edit[1]:
            self.deliver(current,"clear_previous",text="",edit=edit)
        self._public_view(current)
        if self.focused()!=(field.box,""):
            raise win.Hold("return_unconfirmed")
        self.previous_query=""

    def next_line(self,check,*,reuse=True):
        """Reuse the bound path. Never launch a fresh tab for the next row."""
        if self.attached:
            from desktop_return import next_line
            for _ in range(8):
                check()
                sleep(.25)
            return Window._return_to(self,next_line,check,reuse)
        self.check=check
        self.previous_query=""
        self.guard()
        if not self.home:
            raise win.Hold("target_changed")
        pin,url,query=self.home
        tabs,selected=self._batch_tabs()
        current,status=self._public_view(self.last)
        if self.line_tab and selected!=self.line_tab:
            raise win.Hold("target_changed")
        if pin and pin!=selected:
            targets=[item for key,active,item in tabs if key==pin and not active]
            if len(targets)==1:
                self.guard()
                targets[0].Select()
                sleep(.45)
                tabs,selected=self._batch_tabs()
                current,status=self._public_view()
                if selected!=pin or status=="detail":
                    raise win.Hold("target_changed")
        if status=="home":
            if not pin or pin!=selected or current[1]!=url:
                raise win.Hold("target_changed")
            self.previous_query=query
            return
        # A legacy caller without a scoped history may reuse an intact
        # home tab above, but must not navigate a consumed tab or launch one.
        self._public_view(current)
        raise win.Hold("return_unconfirmed")

    def _replace_previous(self,view,edit,text):
        """Replace only our exact previous text in the pinned store or list form."""
        from comtypes.client import GetModule
        m=GetModule("UIAutomationCore.dll")
        _,selected=self._batch_tabs()
        pair=search_pair(view[0],view[2])
        if self.attached and getattr(self,"reuse_form",None):
            owned=(bool(text) and self.reuse_form==(selected,view[1]) and self.edge.owns_list(self.return_path)
                   and self.previous_query==self.edge.list_query)
        else:
            owned=self.home==(selected,view[1],self.previous_query)
        if (not self.home or not selected or not owned
                or not pair or pair[0].box!=edit[0] or not self.previous_query or edit[1]!=self.previous_query):
            raise win.Hold("unknown_input")
        field=self.reader.a.GetFocusedElement()
        pattern=field.GetCurrentPattern(m.UIA_ValuePatternId) if field else None
        if not pattern:
            raise win.Hold("input_unreadable")
        value=pattern.QueryInterface(m.IUIAutomationValuePattern)
        if value.CurrentIsReadOnly:
            raise win.Hold("input_readonly")
        if value.CurrentValue!=edit[1]:
            raise win.Hold("unknown_input")
        self.guard()
        if not self.reader.a.CompareElements(field,self.reader.a.GetFocusedElement()):
            raise win.Hold("field_focus_changed")
        if value.CurrentValue!=edit[1]:
            raise win.Hold("query_changed")
        value.SetValue(text)

    def pin_results(self,view):
        """Only pin an already selected results tab in this one dedicated HWND."""
        from comtypes import COMError
        self.guard()
        try:
            selected=[key for key,current,_ in self._tabs() if current and key]
        except (COMError,ValueError,TypeError,OSError):
            return None
        if len(selected)!=1:
            return None
        _,url,rows=self.observe()
        if url==view[1] and classify(url,rows,self.site)=="results":
            return selected[0]
        return None

    def return_results(self,pin,view):
        """Return to the bound results without opening or resubmitting a search."""
        if self.attached:
            from desktop_return import return_results
            return Window._return_to(self,return_results,pin,view)
        from comtypes import COMError
        self.guard()
        try:
            tabs=self._tabs()
            selected=[key for key,current,_ in tabs if current]
            targets=[select for key,current,select in tabs if not current and key==pin]
            if len(selected)!=1 or len(targets)!=1:
                return False
            bounds,url,rows=self.observe()
            status=classify(url,rows,self.site)
            if status!="detail":
                raise win.Hold(status)
            if url!=view[1] or bounds!=view[0]:
                raise win.Hold("target_changed")
            self.guard()
            targets[0].Select()
            sleep(.45)
            return True
        except (COMError,ValueError,TypeError,OSError):
            return False

    def deliver(self,view,operation,*,target=None,point=None,text=None,edit=None,dy=None,
                verify_group=None,verify_wheel=None):
        """Re-read the document and hit-test immediately before every input.
        Refusals have no side effect. We never retry an ambiguous dispatch."""
        self.listing_refusal=""
        if getattr(target,"browse_only",False) and operation!="scroll":
            raise win.Hold("target_changed")
        if self.attached and self.edge.retreat:
            raise win.Hold("edge_scope")
        bounds,url,_=view
        section=None
        if (operation=="click" and target and target.name in SECTION_LABELS
                and classify(url,(),self.site)=="detail"):
            status=classify(url,view[2],self.site)
            if status!="detail":
                raise win.Hold(status)
            section=section_witness(bounds,view[2],target)
            if not section or point!=target.center:
                raise win.Hold("changes")
        def verify():
            current,address,rows=self.reader.snapshot()
            status=classify(address,rows,self.site)
            if status=="campaign" and self.attached and self.edge.store_search and address==self.edge.start[1]:
                pair=search_pair(current,rows)
                if (not pair or operation not in ("click","input","replace_previous","clear_previous")
                        or operation=="click" and (not target or not any(
                            (n.role,n.box,n.product)==(target.role,target.box,target.product) for n in pair))
                        or operation!="click" and (not edit or edit[0]!=pair[0].box)):
                    raise win.Hold("edge_scope")
                if operation=="click" and target.role in (50003,50004):
                    self.check_store_focus(current,address,pair[0])
                status="home"
            if status not in SAFE_PAGES:
                raise win.Hold(status)
            if bounds!=current or url!=address:
                raise win.Hold("target_changed")
            if section and (status!="detail" or section_witness(current,rows,target)!=section):
                raise win.Hold("changes")
            if operation=="click" and any(getattr(n,"browse_only",False) and n.contains(*point)
                                          for n in rows):
                raise win.Hold("obscured")
            if verify_group is not None:
                if status!="detail" or operation!="click" or not verify_group((current,address,rows)):
                    raise win.Hold("changes")
            if (status=="results" and operation=="click" and target and target.role==50020
                    and any(n.role==50005 and not n.product and n.contains(*point) for n in rows)):
                raise win.Hold("obscured")
            scroll_node=None
            if operation=="scroll" and target is not None:
                if verify_wheel is not None:
                    if (status!="detail" or target.role!=50020 or point!=target.center
                            or target not in view[2] or target not in rows
                            or not verify_wheel((current,address,rows))):
                        raise win.Hold("changes")
                    scroll_node=target
                # Both list browsing and detail alignment must survive the
                # hover recheck, including focus and variant state.
                if status=="results" and (target.product or getattr(target,"browse_only",False)):
                    from desktop_screen import verified_screen_scroll
                    scroll_node=verified_screen_scroll(current,view[2],rows,target,point,self.site)
                if getattr(target,"browse_only",False) and scroll_node is None:
                    raise win.Hold("changes")
                if status not in ("detail","results") or scroll_node is None and rows!=view[2]:
                    raise win.Hold("changes")
                if status=="results" and scroll_node is None and (target,point) not in scroll_targets(current,rows):
                    from desktop_screen import screen_scroll_targets
                    if (target,point) not in screen_scroll_targets(current,rows):
                        raise win.Hold("target_changed")
            if scroll_node is not None:
                if not self.reader.hits_node(scroll_node,point):
                    raise win.Hold("obscured")
            elif self.attached and operation=="click" and target and target.role in (50003,50004):
                previous=search_pair(bounds,view[2])
                updated=same_search_field(view,(current,address,rows))
                if not previous or previous[0]!=target or not updated:
                    raise win.Hold("field_changed")
                if not self.reader.hits_node(updated,point):
                    raise win.Hold("obscured")
                if updated.name!=target.name:
                    self.search_label_changed=True
            elif operation=="click" and status=="results" and target and target.product and target not in rows:
                from desktop_screen import link_after_hover
                reasons=[]
                actual=link_after_hover(target,rows,point,self.site,reasons) if target in view[2] else None
                if not actual or not self.reader.hits_node(actual,point):
                    self.listing_refusal=reasons[0] if reasons else "悬停后未命中同一商品"
                    raise win.Hold("obscured")
            elif target and (not any((n.role,n.name,n.box,n.product)==(target.role,target.name,target.box,target.product)
                                      for n in rows) or not self.reader.hits_node(target,point)):
                raise win.Hold("obscured")
            if edit:
                actual=self.focused()
                if actual[0]!=edit[0]:
                    raise win.Hold("field_changed")
                if actual[1]!=edit[1]:
                    raise win.Hold("query_changed")
            self.check()
            win.front(self.h,self.pid)
        if self.attached:
            # Fixed, cancellable settling intervals. Always recheck before
            # dispatch, including after hovering a target.
            for _ in range(4):
                self.check()
                sleep(.2)
        self.before=verify
        try:
            if operation=="click":
                if target is None or not target.contains(*point):
                    raise win.Hold("target_changed")
                self.driver.click(*point)
            elif operation=="input" and edit and edit[1]=="":
                self.driver.type_text(text)
            elif operation=="replace_previous" and edit and text and text.isprintable() and len(text)<=96:
                self._replace_previous(view,edit,text)
            elif operation=="clear_previous" and self.attached and edit and text=="":
                self._replace_previous(view,edit,text)
            elif operation=="scroll" and dy and bounds[0]<point[0]<bounds[2] and bounds[1]<point[1]<bounds[3]:
                self.driver.scroll(*point,dy)
            else:
                raise win.Hold("target_changed")
        finally:
            self.before=None
        sleep(1.05 if self.attached else .35)
