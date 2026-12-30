"""Narrow Windows desktop primitives. No clipboard, CDP or browser profile access.

The caller binds an HWND/PID and supplies an additional live guard. Coordinates
are absolute physical screen pixels. A missing target never resolves to another
window and neither focus nor user changes trigger automatic reactivation.
"""
from __future__ import annotations
import ctypes as ct
from ctypes import wintypes as w
from dataclasses import dataclass
import os
from time import sleep

if os.name == "nt":
    u = ct.WinDLL("user32", use_last_error=True)
    u.SetThreadDpiAwarenessContext(ct.c_void_p(-4))
    u.GetForegroundWindow.restype = u.GetAncestor.restype = u.WindowFromPoint.restype = w.HWND
    u.GetAncestor.argtypes = [w.HWND, w.UINT]
    u.WindowFromPoint.argtypes = [w.POINT]
    u.GetWindowThreadProcessId.argtypes = [w.HWND, ct.POINTER(w.DWORD)]
    u.SetForegroundWindow.argtypes=[w.HWND]
    u.GetWindowRect.argtypes = [w.HWND, ct.POINTER(w.RECT)]
    u.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ct.c_int]
    u.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ct.c_int]
    u.EnumWindows.argtypes = [ct.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM), w.LPARAM]


class Hold(RuntimeError):
    """Stop without sending more input. Arguments are publishable reason codes."""


class DocumentReplaced(Hold):
    """Both document endpoints passed the caller's guard, but the frame tore."""


def owner(h):
    v = w.DWORD()
    u.GetWindowThreadProcessId(h, ct.byref(v))
    return v.value


def title(h):
    buf = ct.create_unicode_buffer(512)
    u.GetWindowTextW(h, buf, len(buf))
    return buf.value


def window_rect(h):
    box = w.RECT()
    if not u.GetWindowRect(h, ct.byref(box)):
        raise Hold("window_gone")
    return box.left, box.top, box.right, box.bottom


def chrome_windows(pid):
    """PID is provided by the dedicated browser launcher, never by the model."""
    out = []
    @ct.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(h, _):
        if owner(h) == pid and u.IsWindowVisible(h):
            buf = ct.create_unicode_buffer(80)
            u.GetClassNameW(h, buf, len(buf))
            if buf.value == "Chrome_WidgetWin_1":
                out.append(h)
        return True
    u.EnumWindows(each, 0)
    return out


def front(h, pid):
    if not pid or owner(h) != pid or not u.IsWindowVisible(h):
        raise Hold("window_gone")
    foreground=u.GetForegroundWindow()
    if foreground and foreground!=h and owner(foreground)==pid and u.GetAncestor(foreground,3)==h:
        raise Hold("browser_prompt")
    if u.IsIconic(h) or foreground != h:
        raise Hold("focus_changed")
    if any(u.GetAsyncKeyState(key) & 0x8000 for key in (1, 2, 4, 16, 17, 18, 27, 91, 92)):
        raise Hold("input_busy")


def present_new(h,pid,previous):
    """One normal Windows foreground request, only for the newly launched window.
    Do not disturb the user's new focus or dismiss any prompts. Windows can refuse.
    """
    if (owner(h)==pid and u.IsWindowVisible(h) and not u.IsIconic(h) and
            previous and previous!=h and u.GetForegroundWindow()==previous):
        u.SetForegroundWindow(h)


def hit(h, x, y):
    if u.GetAncestor(u.WindowFromPoint(w.POINT(x, y)), 2) != h:
        raise Hold("obscured")


def window_image(h, bounds, guard):
    return window_crops(h,[bounds],guard)[0]


def window_crops(h, areas, guard):
    """One frame for an entire vetted set of crops. Never return the window."""
    from PIL import Image
    guard()
    rect=window_rect(h)
    x,y,r,b=rect
    width,height=r-x,b-y
    if (not areas or not 0<width*height<18000000
            or any(not (x<=l<right<=r and y<=t<bot<=b) for l,t,right,bot in areas)):
        raise Hold("invalid_crop")
    gdi=ct.WinDLL("gdi32",use_last_error=True)
    for dll,fun,restype,args in (
        (u,"GetWindowDC",w.HDC,[w.HWND]), (u,"ReleaseDC",ct.c_int,[w.HWND,w.HDC]),
        (u,"PrintWindow",w.BOOL,[w.HWND,w.HDC,w.UINT]),
        (gdi,"CreateCompatibleDC",w.HDC,[w.HDC]), (gdi,"DeleteDC",w.BOOL,[w.HDC]),
        (gdi,"CreateCompatibleBitmap",w.HANDLE,[w.HDC,ct.c_int,ct.c_int]),
        (gdi,"SelectObject",w.HANDLE,[w.HDC,w.HANDLE]),(gdi,"DeleteObject",w.BOOL,[w.HANDLE]),
        (gdi,"GetDIBits",ct.c_int,[w.HDC,w.HANDLE,w.UINT,w.UINT,ct.c_void_p,ct.c_void_p,w.UINT])):
        f=getattr(dll,fun)
        f.argtypes=args
        f.restype=restype
    source=u.GetWindowDC(h)
    memory=gdi.CreateCompatibleDC(source)
    bitmap=gdi.CreateCompatibleBitmap(source,width,height)
    try:
        if not source or not memory or not bitmap:
            raise Hold("capture_unavailable")
        old=gdi.SelectObject(memory,bitmap)
        ok=u.PrintWindow(h,memory,2)
        gdi.SelectObject(memory,old)
        guard()
        if not ok or window_rect(h)!=rect:
            raise Hold("capture_changed")
        header=(ct.c_int32*10)(40,width,-height,1|(32<<16))
        data=ct.create_string_buffer(width*height*4)
        if gdi.GetDIBits(memory,bitmap,0,height,data,header,0)!=height:
            raise Hold("capture_failed")
        with Image.frombytes("RGB",(width,height),data.raw,"raw","BGRX") as frame:
            return [frame.crop((l-x,t-y,right-x,bot-y)) for l,t,right,bot in areas]
    finally:
        if bitmap: gdi.DeleteObject(bitmap)
        if memory: gdi.DeleteDC(memory)
        if source: u.ReleaseDC(h,source)


@dataclass(frozen=True)
class Node:
    role: int
    name: str
    box: tuple
    focused: bool
    props: str
    product: str = ""
    browse_only: bool = False

    @property
    def center(self):
        l,t,r,b = self.box
        return ((l+r)//2, (t+b)//2)

    def contains(self, x, y):
        l,t,r,b = self.box
        return l <= x < r and t <= y < b


def promoted_surface(value,platform):
    """Only a category, never retain, decode, request or follow a tracking URL."""
    if platform!="Taobao" or not isinstance(value,str):
        return False
    return value.startswith(("https://click.simba.taobao.com/cc_im?",
                             "https://mclick.simba.taobao.com/cc_im?"))


def location_equal(expected,display):
    """Compare Chrome's display spelling without decoding structural escapes.

    A Chinese UTF-8 search term can be displayed literally in the address
    field. Do not treat an encoded slash, '&', '+' or '#' as a delimiter.
    """
    from urllib.parse import quote
    if not expected.startswith("https://") or not isinstance(display,str):
        return False
    if any(not c.isprintable() or c in "\\\r\n\t" for c in display):
        return False
    # Only non-ASCII text is re-encoded. Preserve every byte of ASCII syntax.
    def address(s):
        return "".join(c if c.isascii() else quote(c,safe="") for c in s)
    value=address(display)
    expected=address(expected)
    forms={expected,expected.removeprefix("https://")}
    if expected in ("https://www.taobao.com/","https://www.jd.com/"):
        forms.update(x[:-1] for x in tuple(forms))
    return value in forms


class Reader:
    """Use UI Automation's cached view, scoped to one visible web document."""
    def __init__(self, hwnd, product_link=None):
        from comtypes.client import GetModule, CreateObject
        self.h = hwnd
        self.product_link = product_link
        m = GetModule("UIAutomationCore.dll")
        self.point_type = m.tagPOINT
        self.a = CreateObject(m.CUIAutomation, interface=m.IUIAutomation)
        self.filter = self.a.CreatePropertyCondition(30003, 50030)
        self.geometry_cache = self.a.CreateCacheRequest()
        self.geometry_cache.AddProperty(30001)
        self.cache = self.a.CreateCacheRequest()
        for prop in (30001,30003,30005,30008,30010,30019,30022,30102):
            self.cache.AddProperty(prop)
        if product_link:
            self.cache.AddProperty(30093)

    def document(self):
        root = self.a.ElementFromHandle(self.h)
        # Some versions of Edge also expose an invisible sidebar document.
        docs = root.FindAll(4, self.filter)
        matches = []
        for i in range(min(docs.Length,24)):
            d = docs.GetElement(i)
            if d.CurrentIsOffscreen:
                continue
            r = d.CurrentBoundingRectangle
            if r.right-r.left>=420 and r.bottom-r.top>=300:
                matches.append(d)
        if not matches:
            raise Hold("no_document")
        if getattr(self,"single_document",False):
            # A child frame belongs to the visible page. A second top-level
            # document (e.g. a split view) cannot be assumed to belong to it.
            if docs.Length>24:
                raise Hold("edge_ambiguous")
            outer=[]
            for d in matches:
                ancestor=d
                for _ in range(40):
                    ancestor=self.a.ControlViewWalker.GetParentElement(ancestor)
                    if not ancestor or ancestor.CurrentControlType==50030:
                        break
                    if self.a.CompareElements(ancestor,root):
                        outer.append(d)
                        break
            if len(outer)!=1:
                raise Hold("edge_ambiguous")
            matches=outer
        doc = matches[0]
        b = doc.CurrentBoundingRectangle
        try:
            url = doc.GetCurrentPropertyValue(30045)
        except Exception:
            url = ""
        url=url if isinstance(url,str) else ""
        if getattr(self,"authorize",None):
            self.authorize(url)
        return doc, (b.left,b.top,b.right,b.bottom), url

    def snapshot(self):
        from comtypes import COMError
        # A Chromium accessibility tree can be replaced during an asynchronous
        # render. Re-read once, without replaying any input or navigation.
        try:
            return self._snapshot()
        except COMError as ex:
            if ex.hresult not in (-2147220991,-2147220992):
                raise
            sleep(.18)
            return self._snapshot()

    def table_geometry(self):
        """Check layout readiness without reading the values below the fold."""
        doc,_,_=self.document()
        cells=doc.FindAllBuildCache(4,self.a.CreatePropertyCondition(30003,50029),self.geometry_cache)
        boxes=[]
        for i in range(min(cells.Length,160)):
            r=cells.GetElement(i).CachedBoundingRectangle
            if r.bottom>r.top and r.right>r.left:
                boxes.append((r.left,r.top,r.right,r.bottom))
        return boxes

    def _snapshot(self):
        doc,box,url = self.document()
        l,t,r,b = box
        elements = doc.FindAllBuildCache(4, self.a.CreateTrueCondition(), self.cache)
        if elements.Length > 9000:
            raise Hold("too_many_controls")
        rows = []
        for i in range(elements.Length):
            e = elements.GetElement(i)
            if e.CachedIsOffscreen or e.CachedIsPassword:
                continue
            p = e.CachedBoundingRectangle
            if p.right <= max(l,p.left) or p.bottom <= max(t,p.top) or p.top>=b or p.left>=r:
                continue
            role = e.CachedControlType
            if role in (50004,50003,50000,50005,50002,50013,50007,50011,50006,50008,50019,50020,50031,50032,50026,50029,50030,50033):
                name = (e.CachedName or "").strip()
                if not name and role not in (50004,50003):
                    continue
                product=""
                browse_only=False
                if role==50005 and self.product_link:
                    value=e.GetCachedPropertyValue(30093)
                    if isinstance(value,str):
                        product=self.product_link(value)
                        browse_only=not product and promoted_surface(value,getattr(self,"platform",""))
                props=(e.CachedAriaProperties or "")[:256]
                if not getattr(e,"CachedIsEnabled",True):
                    props="disabled=true;"+props
                rows.append(Node(role, name[:480], (p.left,p.top,p.right,p.bottom),
                                 bool(e.CachedHasKeyboardFocus),props,product,browse_only))
        if getattr(self,"authorize",None):
            after,bounds,address=self.document()
            if address!=url or bounds!=box or not self.a.CompareElements(doc,after):
                from zhizao.m2_desktop_guard import classify,SAFE_PAGES
                state=classify(url,rows,getattr(self,"platform","JD"))
                if state not in SAFE_PAGES:
                    raise Hold(state)
                raise DocumentReplaced("target_changed")
        return box, url, rows

    def focused_edit(self,expected_box=None):
        e = self.a.GetFocusedElement()
        if (not e or e.CurrentIsPassword or e.CurrentControlType not in (50003,50004)
                or not e.CurrentHasKeyboardFocus):
            raise Hold("not_search_field")
        rect = e.CurrentBoundingRectangle
        if getattr(self,"authorize",None):
            if expected_box!=(rect.left,rect.top,rect.right,rect.bottom):
                raise Hold("not_search_field")
            doc,_,_=self.document()
            cursor=e
            for _ in range(40):
                cursor=self.a.ControlViewWalker.GetParentElement(cursor)
                if not cursor:
                    raise Hold("not_search_field")
                if cursor.CurrentControlType==50030:
                    if not self.a.CompareElements(cursor,doc):
                        raise Hold("not_search_field")
                    break
            else:
                raise Hold("not_search_field")
            if not self.a.CompareElements(e,self.a.GetFocusedElement()):
                raise Hold("field_focus_changed")
        value = e.GetCurrentPropertyValue(30045)
        if not isinstance(value,str):
            raise Hold("input_unreadable")
        if getattr(self,"authorize",None) and not self.a.CompareElements(e,self.a.GetFocusedElement()):
            raise Hold("field_focus_changed")
        return (rect.left,rect.top,rect.right,rect.bottom),value

    def location_matches(self,expected,document_top):
        """Check the browser location field, never a web content textbox."""
        return self.location_status((expected,),document_top)=="matched"

    def location_status(self,expected_urls,document_top,*,focus=None):
        """Only return fixed categories. Never retain the value or a control name."""
        field=self.a.GetFocusedElement()
        if (not field or not field.CurrentHasKeyboardFocus or
                focus is not None and not self.a.CompareElements(field,focus)):
            return "changed"
        if (field.CurrentControlType!=50004 or field.CurrentIsPassword or field.CurrentIsOffscreen
                or field.CurrentBoundingRectangle.bottom>document_top):
            return "control"
        if (field.CurrentName or "").strip().lower() not in (
                "地址和搜索栏","地址栏和搜索栏","地址栏","address and search bar","address bar"):
            return "label"
        root=self.a.ElementFromHandle(self.h)
        parent=field
        for _ in range(28):
            parent=self.a.ControlViewWalker.GetParentElement(parent)
            if not parent or parent.CurrentControlType==50030:
                return "outside"
            if self.a.CompareElements(parent,root):
                value=field.GetCurrentPropertyValue(30045)
                if not self.a.CompareElements(field,self.a.GetFocusedElement()):
                    return "changed"
                if not isinstance(value,str):
                    return "unreadable"
                if not value:
                    return "empty"
                for expected in expected_urls:
                    if location_equal(expected,value):
                        return "matched"
                return "different"
        return "outside"

    def store_hit_kind(self,node):
        """Fixed diagnostics only. Do not export the name or text at this point."""
        from zhizao.m2_desktop_views import SEARCH
        element=self.a.ElementFromPoint(self.point_type(*node.center))
        if not element or element.CurrentIsPassword:
            return "未识别控件"
        role=element.CurrentControlType
        if role in (50000,50005,50020):
            name=(element.CurrentName or "").replace(" ","")
            return ("同名搜索" if name in SEARCH else "其他")+{50000:"按钮",50005:"链接",50020:"文字"}[role]
        return {50003:"组合框",50004:"输入框",50006:"图片",50026:"分组",50030:"文档",
                50032:"窗口",50033:"面板"}.get(role,"其他控件")

    def hits_node(self, node, point):
        """Reject a floating overlay even if it belongs to the same HWND."""
        if not node.contains(*point):
            return False
        e=self.a.ElementFromPoint(self.point_type(*point))
        walker=self.a.ControlViewWalker
        for _ in range(6):
            if (not e or e.CurrentIsPassword or e.CurrentControlType==50030
                    or not getattr(e,"CurrentIsEnabled",True)):
                break
            rect=e.CurrentBoundingRectangle
            if (e.CurrentControlType==node.role and (e.CurrentName or "").strip()==node.name
                    and (rect.left,rect.top,rect.right,rect.bottom)==node.box):
                return True
            if e.CurrentControlType in (50000,50004,50005,50003,50013,50019):
                break
            e=walker.GetParentElement(e)
        return False


class Mouse(ct.Structure):
    _fields_ = [("dx",w.LONG),("dy",w.LONG),("data",w.DWORD),("flags",w.DWORD),
                ("time",w.DWORD),("extra",ct.c_size_t)]


class Key(ct.Structure):
    _fields_ = [("vk",w.WORD),("scan",w.WORD),("flags",w.DWORD),("time",w.DWORD),
                ("extra",ct.c_size_t)]


class Payload(ct.Union):
    _fields_ = [("mouse",Mouse),("key",Key)]


class Input(ct.Structure):
    _fields_ = [("kind",w.DWORD),("event",Payload)]


def _send(actions):
    array = (Input * len(actions))(*actions)
    if u.SendInput(len(actions), array, ct.sizeof(Input)) != len(actions):
        raise Hold("input_not_delivered")


class Driver:
    def __init__(self,hwnd,guard):
        self.h,self.guard,self.pid = hwnd,guard,owner(hwnd)

    def _target(self,x,y):
        self.guard()
        front(self.h,self.pid)
        hit(self.h,x,y)
        if not u.SetCursorPos(x,y):
            raise Hold("pointer_unavailable")
        sleep(.25)
        cur = w.POINT()
        u.GetCursorPos(ct.byref(cur))
        if (cur.x,cur.y) != (x,y):
            raise Hold("pointer_moved")
        self.guard()
        front(self.h,self.pid)
        hit(self.h,x,y)
        u.GetCursorPos(ct.byref(cur))
        if (cur.x,cur.y) != (x,y):
            raise Hold("pointer_changed")

    def click(self,x,y):
        self._target(x,y)
        _send([Input(0,Payload(mouse=Mouse(0,0,0,k,0,0))) for k in (2,4)])

    def scroll(self,x,y,dy):
        self._target(x,y)
        steps=max(1,min(8,round(abs(dy)/110)))
        _send([Input(0,Payload(mouse=Mouse(0,0,(-120 if dy>0 else 120)*steps,0x800,0,0)))])

    def type_text(self,text):
        if not text or len(text)>96 or not text.isprintable():
            raise Hold("invalid_query")
        payload=text.encode('utf-16-le')
        actions=[Input(1,Payload(key=Key(0,int.from_bytes(payload[j:j+2],"little"),flags,0,0)))
                 for j in range(0,len(payload),2) for flags in (4,6)]
        self.guard()
        front(self.h,self.pid)
        _send(actions)

    def back(self):
        self.guard()
        front(self.h,self.pid)
        # One Alt+Left, including the extended-key flag. No retries.
        _send([Input(1,Payload(key=Key(vk,0,flags,0,0)))
               for vk,flags in ((0x12,0),(0x25,1),(0x25,3),(0x12,2))])

    def focus_location(self):
        self.guard()
        front(self.h,self.pid)
        _send([Input(1,Payload(key=Key(vk,0,flags,0,0)))
               for vk,flags in ((0x11,0),(0x4c,0),(0x4c,2),(0x11,2))])

    def accept_location(self):
        self.guard()
        front(self.h,self.pid)
        _send([Input(1,Payload(key=Key(0x0d,0,flags,0,0))) for flags in (0,2)])

    def close(self):
        pass
