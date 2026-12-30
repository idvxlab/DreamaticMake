"""An explicit, foreground-only loan of one Edge or Chrome shopping tab.

No browser launch, profile discovery, cookies, DevTools, or titles. Only live
tab runtime ids and confirmed shopping addresses, in memory for this job.
"""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as w
import os
import re
from pathlib import Path, PureWindowsPath
from time import monotonic, sleep
from urllib.parse import parse_qsl, urlsplit

import desktop_native as win
from zhizao.m2_desktop_guard import classify, SAFE_PAGES
from zhizao.m2_desktop_views import matches_query, canonical, sku_identity, option_ids


def registered_edge():
    """Read App Paths only. Never execute the registry value or accept flags."""
    import winreg
    for root in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root,r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as key:
                value,kind=winreg.QueryValueEx(key,"")
            if kind not in (winreg.REG_SZ,winreg.REG_EXPAND_SZ) or not isinstance(value,str):
                continue
            if kind==winreg.REG_EXPAND_SZ:
                value=winreg.ExpandEnvironmentStrings(value)
            path=PureWindowsPath(value.removeprefix('"').removesuffix('"'))
            if (path.is_absolute() and len(path.drive)==2 and path.name.lower()=="msedge.exe"
                    and ".." not in path.parts and '"' not in str(path)):
                yield path
        except OSError:
            continue


def edge_process(pid):
    return browser_process(pid,"edge")


def browser_process(pid,browser):
    """Check only the foreground process image, never its command line."""
    if not pid or os.name!="nt":
        return False
    k=ct.WinDLL("kernel32",use_last_error=True)
    k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD]
    k.OpenProcess.restype=w.HANDLE
    k.QueryFullProcessImageNameW.argtypes=[w.HANDLE,w.DWORD,w.LPWSTR,ct.POINTER(w.DWORD)]
    k.CloseHandle.argtypes=[w.HANDLE]
    handle=k.OpenProcess(0x1000,False,pid)
    if not handle:
        return False
    try:
        path=ct.create_unicode_buffer(32768)
        length=w.DWORD(len(path))
        if not k.QueryFullProcessImageNameW(handle,0,path,ct.byref(length)):
            return False
        image=PureWindowsPath(path.value)
        if browser=="chrome":
            return any(image==Path(os.environ[key])/"Google/Chrome/Application/chrome.exe"
                       for key in ("ProgramFiles","ProgramFiles(x86)","LOCALAPPDATA") if os.environ.get(key))
        if browser!="edge" or image.name.lower()!="msedge.exe":
            return False
        standard=any(image==Path(os.environ[key])/"Microsoft/Edge/Application/msedge.exe"
                     for key in ("ProgramFiles","ProgramFiles(x86)","LOCALAPPDATA") if os.environ.get(key))
        # For an already running, user-presented browser only. The dedicated
        # launcher still uses only its own fixed installation locations.
        return standard or image in registered_edge()
    finally:
        k.CloseHandle(handle)


def selected(tabs):
    keys={k for k,_,_ in tabs if k}
    current=[k for k,active,_ in tabs if active]
    if len(keys)!=len(tabs) or len(current)!=1:
        raise win.Hold("edge_ambiguous")
    return current[0],keys


_ATTRIBUTION={"spm","pvid","scm","scm_id","scm-url","abbucket","algo_pvid",
              "utm_source","utm_medium","utm_campaign","ut_sk","track_id"}
_SEARCH_DEFAULTS={"page":{"1"},"tab":{"all"},"ie":{"utf8","utf-8"},"commend":{"all"},
                  "search_type":{"item"},"preLoadOrigin":{"https://www.taobao.com",
                  "https://www.taobao.com/","https://s.taobao.com","https://s.taobao.com/"}}
_SEARCH_TAGS={"clientPreloadId":r"preload[-_][0-9]{8,22}", "initiative_id":r"tbindex[a-z]?_[0-9]{8}",
              "sourceId":r"[A-Za-z0-9_.-]{0,96}", "ssid":r"[A-Za-z0-9_.-]{0,96}"}
_UNSAFE_KEY=re.compile(r"redirect|callback|target|returnurl|auth|account|password|token|verify|"
                       r"captcha|login|checkout|payment|order|purchase|trade|address|cart|buynow|action",re.I)


def _taobao_fields(url,kind):
    """Local parse for continuity only. Never disclose keys, values or links."""
    if classify(url,(),"Taobao")!=kind:
        return None
    p=urlsplit(url)
    if p.fragment or (kind=="results" and p.path!="/search") or re.search(r"%(?![0-9A-Fa-f]{2})",p.query):
        return None
    try:
        pairs=parse_qsl(p.query,keep_blank_values=True,strict_parsing=True,
                        errors="strict",max_num_fields=128)
    except ValueError:
        return None
    values={}
    known=set()
    for k,v in pairs:
        if (not re.fullmatch(r"[A-Za-z0-9._-]{1,96}",k) or k.lower() in known
                or _UNSAFE_KEY.search(k.replace("_","").replace("-",""))
                or not v.isprintable()):
            return None
        known.add(k.lower())
        if k=="spm":
            # Taobao can include one escaped separator in its source tag.
            # This is a query value, never a second URL or a target path.
            if (len(v)>512 or ".." in v or
                    not re.fullmatch(r"[A-Za-z0-9_~-][A-Za-z0-9_.~-]*(?:/[A-Za-z0-9_~-][A-Za-z0-9_.~-]*)?",v)):
                return None
        elif k in _ATTRIBUTION:
            if not re.fullmatch(r"[A-Za-z0-9_.~-]{1,512}",v):
                return None
        elif kind=="results" and k in _SEARCH_DEFAULTS:
            if v not in _SEARCH_DEFAULTS[k]:
                return None
        elif kind=="results" and k in _SEARCH_TAGS:
            if not re.fullmatch(_SEARCH_TAGS[k],v):
                return None
        elif k!="q" and ("://" in v or v.startswith("//") or "\\" in v):
            return None
        else:
            # Unknown marketing/merchant context can be present but must not
            # be added, removed or changed merely because the item ID matches.
            values[k]=v
    return values


def _search_change(before,after,query):
    left=_taobao_fields(before,"results")
    right=_taobao_fields(after,"results")
    if not left or not right:
        return "列表地址含无法确认的来源、页面或重复参数"
    if not query or left.get("q")!=query or right.get("q")!=query:
        return "列表检索词发生变化"
    if left!=right:
        return "列表筛选范围或附加条件发生变化"
    return ""


def same_taobao_results(before,after,query):
    """Same decoded term, filters and paging. Only defaults and attribution vary."""
    return not _search_change(before,after,query)


def _item_change(before,after,allow_default_sku):
    item=canonical(before,"Taobao")
    if not item or item!=canonical(after,"Taobao"):
        return "商品编号或商城来源变化"
    first=_taobao_fields(before,"detail")
    last=_taobao_fields(after,"detail")
    if not first or not last:
        return "商品地址含无法核对的参数"
    # A card can open a not-yet-populated skuId. During the first read
    # only, let the shop remove that placeholder or supply one concrete
    # default. A placeholder can never replace a concrete ID, select an
    # option, or appear as new information on the second frame.
    empty_origin=(allow_default_sku and first.get("skuId") in ("","undefined","null")
                  and len(sku_identity(before))==1)
    if empty_origin:
        del first["skuId"]
    for fields in (first,last):
        skus=[k for k in fields if k.casefold() in ("sku","sku_id","skuid")]
        if len(skus)>1:
            return "同一商品地址含多种款式编号"
        if any(not re.fullmatch(r"[0-9]{1,20}",fields[k]) for k in skus):
            return "商品款式编号为空或格式无法确认"
    original=() if empty_origin else sku_identity(before)
    if original!=sku_identity(after):
        if not allow_default_sku or original or "skuId" not in last:
            return "已确定的款式或规格参数发生变化"
        del last["skuId"]
    if first!=last:
        return "商品页面的其他参数变化"
    return ""


def same_taobao_item(before,after,*,allow_default_sku=False):
    return not _item_change(before,after,allow_default_sku)


def same_public_item(before,after):
    """Compare only public product identity. No navigation or URL persistence."""
    from urllib.parse import parse_qsl,urlsplit
    import re
    if (not canonical(before,"JD") or canonical(before,"JD")!=canonical(after,"JD")
            or any(classify(u,(),"JD")!="detail" for u in (before,after))
            or sku_identity(before)!=sku_identity(after)):
        return False
    def identity(url):
        p=urlsplit(url)
        # Retain all keys relevant to item, merchant or requested action.
        # Only a not-yet-confirmed landing may change the rest; it is
        # re-read and checked against the original card from scratch.
        values=parse_qsl(p.query,keep_blank_values=True,max_num_fields=128)
        keys=[(k.casefold(),v) for k,v in values if re.search(
            r"sku|item|seller|vendor|vender|model|spec|prop|product|shop|variant|color|size|style|version|login|auth|captcha|verify|redirect|url|action|trade|order|cart|pay|buy|account|callback|quantity|address|region|^id$",k,re.I)]
        return sorted(keys),p.fragment
    return identity(before)==identity(after)


class Scope:
    def __init__(self,site,tabs,url,*,allow_detail=False,resume_query="",allow_campaign=False):
        key,self.known=selected(tabs)
        # A tab already present when the browser was lent to this task is
        # never disposable. Only confirm() can establish a child relationship.
        self.borrowed=frozenset(self.known)
        self.children={}
        self.closing=None
        origin=classify(url,(),site)
        self.resume_query=resume_query if (origin=="results" and isinstance(resume_query,str)
                and resume_query and matches_query(url,site,resume_query)) else ""
        self.campaign=allow_campaign is True and origin=="campaign"
        self.store_search=False
        if origin!="home" and not self.campaign and not self.resume_query and not (allow_detail and origin=="detail" and canonical(url,site)):
            raise win.Hold("edge_not_ready")
        self.site=site
        self.current=(key,url)
        self.start=self.current
        # The original form keeps its own text even when a child list is
        # searched again. Never use a later term to clear the original form.
        self.list_query=self.resume_query
        self.at_entry=True
        self.returning_home=False
        self.transition=None
        self.landing=None
        self.returns=set()
        self.entry_return=False
        self.retreat=False
        self.stop_detail=""
        self.landing_updates=0
        self.confirmed_updates=0
        self.confirmed_kind=None

    def _mismatch(self,detail):
        # Only static reason text leaves the scope. Never log tab keys,
        # addresses, page titles or the contents of a user's search field.
        self.stop_detail=detail
        raise win.Hold("edge_scope")

    def expect(self,kind,query=""):
        origin=("home" if self.at_entry and self.current==self.start and not self.resume_query
                else classify(self.current[1],(),self.site))
        if ((self.campaign and not self.store_search) or self.retreat or self.transition or self.returns or kind not in ("results","detail","variant")
                or origin!={"results":"home","detail":"results","variant":"detail"}[kind]):
            raise win.Hold("edge_scope")
        self.transition=(kind,query)
        self.landing=None
        self.landing_updates=0

    def owns_list(self,path):
        """A results tab we opened from the store, never a borrowed landing."""
        return (self.site=="Taobao" and not self.resume_query and not self.campaign
                and not self.returning_home and not self.returns and not self.at_entry
                and classify(self.start[1],(),self.site)=="home"
                and len(path)==2 and self.child_parent(path)==self.start
                and classify(self.current[1],(),self.site)=="results"
                and bool(self.list_query) and matches_query(self.current[1],self.site,self.list_query))

    def expect_refresh(self,path,query):
        if not self.owns_list(path) or not query or query==self.list_query:
            raise win.Hold("edge_scope")
        self.transition=("results",query)
        self.landing_updates=0

    def check_tab(self,tabs):
        key,keys=selected(tabs)
        if self.closing:
            source,target=self.closing
            # During a single dispatched close, either the old tab is still
            # active or exactly that tab has gone and its parent is active.
            # Never read a browser-chosen neighbour or issue a second close.
            if ((key==source[0] and keys==self.known) or
                    (key==target[0] and keys==self.known-{source[0]})):
                return key
            self._mismatch("返回时活动标签与原检索路径不一致")
        if not self.known.issubset(keys) or len(keys-self.known)>1:
            self._mismatch("原有标签消失或同时出现多个新标签")
        if self.landing is not None:
            if self.landing[0]!=key or keys!=self.known|{key}:
                self._mismatch("商品或列表加载期间，活动标签或标签数量变化")
        elif self.transition:
            if self.transition[0]=="results" and not self.at_entry and (key!=self.current[0] or keys!=self.known):
                self._mismatch("原结果页换词后，活动标签或标签数量变化")
            if key!=self.current[0] and key in self.known:
                self._mismatch("跳转到了本次点击前已存在的其他标签")
        elif keys!=self.known or not (key==self.current[0] or any(k==key for k,_ in self.returns)):
            self._mismatch("没有待确认的跳转，但活动标签或标签数量变化")
        return key

    def _refresh_current(self,page,path,allow_default_sku):
        """Discard an observation of an equivalent, changed URL.

        Only the caller's existing path can be rebound, never an initial
        borrowed entry, return destination, action target or selected SKU.
        """
        if (self.site!="Taobao" or self.retreat or self.returns or self.closing
                or self.at_entry or page[0]!=self.current[0] or self.current==self.start
                or type(path) is not list or not 2<=len(path)<=4
                or path[0]!=self.start or path[-1]!=self.current or page in path[:-1]):
            self._mismatch("地址变化时无法核实原浏览路径")
        if self.confirmed_updates>=2:
            self._mismatch("页面确认后地址仍多次变化")
        if self.confirmed_kind=="results":
            reason=_search_change(self.current[1],page[1],self.list_query)
        elif self.confirmed_kind=="detail":
            reason=_item_change(self.current[1],page[1],allow_default_sku is True)
        else:
            self._mismatch("当前步骤不允许变更已确认的页面")
        if reason:
            self._mismatch(reason)
        self.confirmed_updates+=1
        self.current=path[-1]=page
        raise win.Hold("no_document")

    def check(self,tabs,url,*,observing=False,refresh_path=None,allow_default_sku=False):
        key=self.check_tab(tabs)
        if url in ("","about:blank","about:blank/"):
            raise win.Hold("no_document")
        state=classify(url,(),self.site)
        if self.campaign and (key,url)==self.start and state=="campaign":
            if self.landing is None and (self.current==self.start or self.start in self.returns):
                return self.start
            raise win.Hold("edge_scope")
        if state not in SAFE_PAGES:
            raise win.Hold(state if state in ("signin","verification") else "unknown_origin")
        page=(key,url)
        if self.returning_home:
            if key!=self.start[0] or (page!=self.start and state!="home"):
                raise win.Hold("edge_scope")
            return page
        if self.landing is not None:
            if page!=self.landing:
                if (observing and self.site=="Taobao" and self.transition
                        and self.transition[0] in ("results","detail")
                        and not self.retreat and not self.returns):
                    if self.landing_updates>=2:
                        self._mismatch("页面初次加载时地址多次变化")
                    if self.transition[0]=="results":
                        reason=_search_change(self.landing[1],url,self.transition[1])
                    else:
                        reason=_item_change(self.landing[1],url,True)
                    if reason:
                        self._mismatch(reason)
                    # check_tab has already pinned the active tab and tab set.
                    # No capture or input may use the intermediate document.
                    self.landing=page
                    self.landing_updates+=1
                    raise win.Hold("no_document")
                before=canonical(self.landing[1],self.site)
                if before and before==canonical(url,self.site):
                    # During the first load JD may rewrite attribution data
                    # on the exact same public product. Discard that frame.
                    # Never rebind on a click, a SKU switch or after confirm.
                    if (observing and self.site=="JD" and self.transition==("detail","")
                            and not self.retreat and not self.returns and self.landing_updates<2
                            and same_public_item(self.landing[1],url)):
                        self.landing=page
                        self.landing_updates+=1
                        raise win.Hold("no_document")
                    self._mismatch("同一商品加载期间，页面附加地址发生变化")
                self._mismatch("跳转尚未确认，页面地址再次变化")
            return page
        if page==self.current or page in self.returns:
            return page
        if not self.transition:
            if observing and refresh_path is not None:
                self._refresh_current(page,refresh_path,allow_default_sku)
            self._mismatch("未发出新的操作，但页面地址发生变化")
        kind,query=self.transition
        if kind=="results":
            if state!="results" or not matches_query(url,self.site,query):
                self._mismatch("列表地址与本轮检索词未能对应")
        elif state!="detail" or not canonical(url,self.site):
            self._mismatch("点击后到达的页面未能确认为公开商品详情")
        elif (kind=="variant" and self.site=="Taobao" and key==self.current[0]
              and canonical(url,self.site)==canonical(self.current[1],self.site)
              and option_ids(self.current[1]) and not option_ids(url)):
            # The original tab can momentarily drop skuId between two options.
            # Permit inspection for barriers, but never bind or act on this
            # intermediate frame. The first concrete landing is still pinned.
            if not observing:
                self._mismatch("切换款式期间缺少可核对的规格编号")
            return page
        self.landing=page
        return page

    def confirm(self,tabs,url):
        if self.retreat:
            raise win.Hold("edge_scope")
        page=self.check(tabs,url)
        key,keys=selected(tabs)
        if keys!=self.known|{key} or self.returns:
            raise win.Hold("edge_scope")
        if self.transition and self.transition[0]!="variant" and not self.landing:
            raise win.Hold("edge_scope")
        if self.transition and self.landing==page and key not in self.known:
            self.children[key]=self.current
        self.current=page
        if self.transition:
            self.confirmed_kind=self.transition[0]
            self.confirmed_updates=0
            if self.transition[0]=="results":
                self.list_query=self.transition[1]
            self.at_entry=False
        self.known=keys
        self.transition=self.landing=None
        return page

    def discard(self,tabs,url,path):
        """Pin an untrusted landing only as an origin for returning to the list."""
        if (not self.transition or self.returns or self.retreat or not self.landing or
                not path or path[-1]!=self.current or
                (self.transition[0],len(path)+int(bool(self.resume_query))) not in (("detail",2),("variant",3)) or
                self.check(tabs,url)!=self.landing or classify(url,(),self.site)!="detail"):
            raise win.Hold("edge_scope")
        self.current=self.landing
        self.known=selected(tabs)[1]
        self.transition=self.landing=None
        self.retreat=True
        return self.current

    def allow_return(self,page,path):
        if self.transition or page not in path[:-1] or len(self.returns)>=2:
            raise win.Hold("edge_scope")
        if page==self.start:
            self.entry_return=page==path[0] and page not in path[1:-1]
        self.returns.add(page)

    def child_parent(self,path):
        """Only the active, confirmed leaf can be removed, in reverse order."""
        if (not path or self.retreat or self.closing or self.landing or self.transition
                or path[0]!=self.start or self.current!=path[-1]):
            return None
        key=self.current[0]
        parent=self.children.get(key)
        if not parent or key in self.borrowed or key not in self.known or parent[0] not in self.known:
            return None
        previous=next((page for page in reversed(path[:-1]) if page[0]!=key),None)
        return parent if parent==previous else None

    def begin_close(self,tabs,source,target,path):
        if (source!=self.current or self.returns!={target} or self.child_parent(path)!=target
                or selected(tabs)!=(source[0],self.known) or len(self.known)<2):
            raise win.Hold("edge_scope")
        self.closing=(source,target)

    def finish_return(self,tabs,page):
        if page not in self.returns or self.check(tabs,page[1])!=page:
            raise win.Hold("edge_scope")
        if self.closing:
            source,target=self.closing
            if page!=target or selected(tabs)!=(target[0],self.known-{source[0]}):
                raise win.Hold("edge_scope")
            self.known.remove(source[0])
            del self.children[source[0]]
            self.closing=None
        self.current=page
        self.at_entry=page==self.start and self.entry_return
        self.confirmed_kind=None
        self.entry_return=False
        self.returns.clear()
        if classify(page[1],(),self.site)=="results":
            self.retreat=False


def home_hint(path):
    """Fixed categories only, even for URLs that might include account data."""
    import re
    if path in ("","/","/index.php","/index.htm","/index.html"):
        return "home_params"
    if re.fullmatch(r"/{2,8}|/+index\.(?:htm|html|php)/+|/(?:index|index\.shtml|home|home\.html)/?",path,re.I):
        return "home_alias"
    if re.match(r"^/(?:wow/)?(?:tbhome|taobaohome|homepage|newhome|home|taobao|index)(?:/|$)",path,re.I):
        return "storefront_section"
    if re.match(r"^/(?:markets?|wow|activity|event|campaign|promotion|go|shopping|app|pages?)/",path,re.I):
        return "campaign_section"
    if re.match(r"^/(?:login|my|member|account|cart|order|trade|buy|security|passport|redirect|error|sorry|user)(?:/|\.|$)",path,re.I):
        return "excluded_section"
    if re.match(r"^/(?:search|list|item|shop|category|product|detail|s)(?:/|\.|$)",path,re.I):
        return "listing_section"
    return "other_home"


def _single_result_url(url,site,query):
    """Allow exactly one unambiguous keyword on a public results page."""
    if not isinstance(query,str) or not query or classify(url,(),site)!="results":
        return False
    p=urlsplit(url)
    key="keyword" if site=="JD" else "q"
    try:
        fields=parse_qsl(p.query,keep_blank_values=True,max_num_fields=128,errors="strict")
    except ValueError:
        return False
    return not p.fragment and [(k,v) for k,v in fields if k.casefold()==key]==[(key,query)]


def attach(cls,site,check,timeout=25,*,browser="edge",report=None,resume=False,resume_query=""):
    """Wait for a user-presented homepage. Never pick a background window."""
    if os.name!="nt":
        raise win.Hold("unsupported_os")
    if browser not in ("edge","chrome"):
        raise win.Hold("browser_configuration")
    from comtypes import COMError
    until=monotonic()+timeout
    seen=set()
    def hint(reason):
        if not report or reason in seen:
            return
        seen.add(reason)
        messages={
            "foreground":"正在等待所选浏览器切到前台。",
            "other":"前台页未能确认为指定商城首页。未读取网页内容。",
            "detail":"当前是商品详情。请切到同一商城首页。",
            "results":"当前是商品列表。请切到同一商城首页。",
            "signin":"当前是登录页。请本人登录并切回商城首页。",
            "verification":"当前是验证页。请本人处理后切回商城首页。",
            "unknown_page":"已识别商城域名，当前路径尚未被确认是首页。",
            "home_params":"商城首页含无法确认的跳转参数，请在原窗口切到商城根首页。",
            "other_home":"当前为商城其他栏目，未识别到标准首页。",
            "home_alias":"当前是另一种首页路径。尚未确认该入口，未读取页面内容。",
            "storefront_section":"当前为商城首页相关栏目，尚未确认标准入口，未读取页面内容。",
            "campaign_section":"当前为商城活动或专题入口，请在同一窗口回到商城首页。",
            "excluded_section":"该栏目不在只读检索范围，已保留原页面，未读取正文。",
            "listing_section":"当前为商城列表或商品栏目，请在原窗口回到商城首页。",
            "other_search":"商城当前在非标准的搜索或推荐页面，未接入。",
            "other_item":"商城当前在非标准的商品页，未接入。",
            "no_document":"尚未识别到可见的浏览器主页面。",
            "no_url":"浏览器未提供可核实的页面地址，未读取页面内容。",
            "input_busy":"正在等待鼠标键或组合键松开。",
            "accessibility":"浏览器暂未提供稳定的辅助功能控件。"}
        if reason in messages:
            report("attach_"+reason,messages[reason])
    while monotonic()<until:
        check()
        h=win.u.GetForegroundWindow()
        pid=win.owner(h) if h else 0
        matches=edge_process(pid) if browser=="edge" else browser_process(pid,browser)
        if not matches or h not in win.chrome_windows(pid):
            hint("foreground")
            sleep(.3)
            continue
        try:
            instance=cls(h,pid,site,check)
            instance.reader.single_document=True
            # Until this check succeeds only the location of the active document
            # is examined. Do not enumerate labels from an unrelated document.
            win.front(h,pid)
            _,_,url=instance.reader.document()
            status=classify(url,(),site)
            # A single-line grant is strictly narrower than batch resume.
            # It never authorizes detail or storefront recovery.
            exact_list=status=="results" and resume_query and (
                matches_query(url,site,resume_query) if resume else _single_result_url(url,site,resume_query))
            if (status!="home" and not exact_list and not (resume and status=="campaign")
                    and not (resume and status=="detail" and canonical(url,site))):
                if status in ("unknown_page","campaign"):
                    from urllib.parse import urlsplit
                    p=urlsplit(url)
                    if p.hostname in ("www.taobao.com","www.jd.com"):
                        status=home_hint(p.path)
                    elif p.hostname in ("s.taobao.com","search.jd.com"):
                        status="other_search"
                    elif p.hostname in ("item.taobao.com","detail.tmall.com","item.jd.com"):
                        status="other_item"
                hint("no_url" if not url else "other" if status=="unknown_origin" else status)
                sleep(.35)
                continue
            instance.attached=True
            instance.edge=Scope(site,instance._tabs(),url,allow_detail=resume,allow_campaign=resume,
                                resume_query=resume_query if exact_list else "")
            instance.entry_detail=status=="detail"
            instance.return_path=[]
            instance.reader.authorize=instance.authorize
            sleep(1.2)
            instance.guard()
            _,_,actual=instance.reader.document()
            if url!=actual:
                raise win.Hold("edge_scope")
            check()
            return instance
        except win.Hold as exc:
            if str(exc) not in ("no_document","user_input","input_busy","focus_changed"):
                raise
            hint(str(exc))
        except (COMError,OSError):
            hint("accessibility")
        sleep(.25)
    raise win.Hold("edge_not_ready" if browser=="edge" else "chrome_not_ready")
