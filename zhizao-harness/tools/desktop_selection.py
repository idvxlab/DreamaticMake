"""Autonomous, single-line desktop selection. The reviewer has no input privileges.

All observations, selection prompts and decisions are scoped to one versioned
line and one bound native window. No action is retried after dispatch.
"""
from __future__ import annotations
from datetime import datetime,timezone
import hashlib
import os
from pathlib import Path
import re
from time import monotonic,sleep

from desktop_native import Hold
from desktop_navigation import Navigation
from zhizao import m2_desktop_views as v, m2_desktop_review as review
from zhizao.m2_desktop_guard import classify, Recovery, SAFE_PAGES, HARD_STOPS, HANDOFF, MESSAGES

NOTICES={
    **MESSAGES,
    "input_busy":"检测到鼠标键或组合键仍按下，已停止操作。请松开按键后继续。",
    "field_focus_changed":"核对时搜索框焦点发生变化。没有提交新的检索。",
    "field_changed":"核对时搜索框位置已变化，已停止输入。",
    "query_changed":"核对时搜索框内容发生变化，可能与自动填充有关。已保留原内容，未提交检索。",
    "pointer_moved":"鼠标未停在预期位置，已取消这次点击或滚动。",
    "pointer_changed":"核对点击位置时鼠标位置发生变化，已取消这次操作。",
    "chrome_not_ready":"未接入 Chrome。请将对应商城首页放到前台并留空搜索框。",
    "location_unconfirmed":"无法确认当前标签的浏览器地址栏。请在原窗口返回商城首页，系统没有提交搜索。",
    "busy":"本机已有一个桌面选型任务，请等待该任务结束。",
    "browser_configuration":"没有可用的采购专用浏览器，请检查本机配置。",
    "browser_window":"未找到本次新开的采购窗口，已停止。没有接管其他窗口。",
    "edge_not_ready":"未接入 Edge。请将指定商城的首页放到前台，保持搜索框为空后再试。系统没有另开窗口。",
    "edge_ambiguous":"无法唯一确认 Edge 当前标签页。请退出分屏，保留一个可见的商城首页。",
    "edge_scope":"当前标签或网址与本次检索不一致，已停止操作，未切换到其他窗口。",
    "return_unconfirmed":"无法确认已返回本次检索的页面，已停止。没有继续回退或另开窗口。",
    "comparison_return_unconfirmed":"未能确认已返回原商品列表，已停止浏览。此前核对过的款式只保留为历史记录，不用于推荐或改版。",
    "campaign_unconfirmed":"当前栏目未能确认为公开商城入口，已保留原页。请在同一窗口打开商城首页。",
    "store_button_obscured":"搜索按钮的位置未能核实，未点击或提交。",
    "store_field_obscured":"未能核实搜索框的可见区域。请收起遮挡搜索框的内容，未点击或提交。",
    "entry_input_focused":"当前有输入控件处于编辑状态，未操作浏览器地址栏或搜索框。",
    "missing_driver":"请先为工作台的 Windows 环境安装桌面选型依赖。",
    "unsupported_os":"此桌面选型方式需要 Windows。",
    "unknown_input":"搜索框已有未能核对的内容，可能来自自动填充。已停止，原内容已保留。",
    "input_unreadable":"暂时无法读取搜索框的实际内容。已停止，未清空或提交搜索框。",
    "input_readonly":"当前搜索框无法编辑。未改写或提交搜索框。",
    "not_search_field":"未能确认焦点在原搜索框。未继续输入或提交。",
    "input_mismatch":"输入结果不一致，未提交检索。",
    "verification_timeout":"等待本人完成平台验证超时。本次已停止，保留原窗口，验证完成后可从清单继续。",
    "signin_timeout":"等待本人登录超时。本次已停止，保留原窗口，登录后可从清单继续。",
    "query":"本行检索条件不适合发送，请先检查物料要求。",
    "not_supported":"此行已指定商品，请直接核对指定商品。",
    "no_match":"已查看本次检索的部分结果，尚未确认合适款式。这不能说明商城无货。",
    "cards_unavailable":"已看到商品列表，但没有提取到可安全比较的商品卡片。未进入详情，不能据此判断是否有货。",
    "results_unreadable":"没有读到可核对的商品列表或明确的空结果，已保留页面，未重复搜索。",
    "screen_blocked":"模型无法确认画面可安全浏览，已保留原页面。请检查是否有提示或遮挡。",
    "review_limit":"已达到本次观察上限，未将未确认的信息当成适配结果。",
    "identity":"落地商品和预选商品未能对应，已停止查阅。",
    "unconfirmed":"尚未确认当前选中款式，未把页面参数用于设计。",
    "different_variant":"款式或商品已变化，已丢弃旧页面的读数。",
    "changes":"页面仍在变化，未使用不稳定的读数。",
    "unavailable":"本机模型暂时不可用，保留原窗口。",
    "quota":"本次模型用量已到停止线，已保留原窗口。",
    "private":"当前无法分离公开商品区域，未发送页面内容。",
    "no_document":"找不到可验证的商城页面，未操作其他窗口。",
    "contradiction":"同一款的参数标注有冲突，未采纳这批数据。",
    "worker_error":"本机选型进程发生错误，已保留前一步进度，未采纳新数据。",
    "read_only":"该页面不在本次允许操作的范围内。",
}
MAX_MODEL_STEPS=14
MAX_VISITS=3  # Legacy single-line simulations without a navigation policy.
VISIT_LIMIT="剩余观察次数不足以继续选款、确认款式和复核参数，本件比选到此结束。"


def check_query(query):
    if (not v.public(query,96) or not query.isprintable()
            or re.search(r"//|[a-z0-9]{28}|api[ _-]?key|secret|bearer",query,re.I)):
        raise Hold("query")


def approved_routes(task):
    """Native purchase jobs must carry a bounded, host-approved plan."""
    routes=getattr(task,"_desktop_queries",())
    if not isinstance(routes,tuple) or not routes:
        raise Hold("query")
    for term in routes[:3]:
        check_query(term)
    return routes[:3]


def identity(node):
    return node.role,node.name,node.box,node.product


def frame_digest(img):
    return hashlib.sha256(img.convert("L").resize((128,150)).tobytes()).hexdigest()


def reference_figures(frames,pages):
    """Hash approved, masked detail crops. Image retention is opt-in and local."""
    folder=os.environ.get("ZHIZAO_DESKTOP_EVIDENCE_ROOT")
    out={}
    for page in sorted(set(pages)):
        data=review.image_bytes(frames[page-1])
        out[page]=hashlib.sha256(data).hexdigest()
        if folder:
            try:
                path=Path(folder)/(out[page]+".png")
                with path.open("xb") as f:
                    f.write(data)
            except OSError:
                # Loss of an optional diagnostic copy cannot change a decision.
                pass
    return out


def reference_rank(rows):
    return (sum(r.get("applicability") in ("model","group") for r in rows),
            sum(r.get("scope")=="drawing" for r in rows),len(rows))


def current_choices(nodes):
    return [(identity(c.control),c.name,c.control.props) for c in nodes]


def shifted_choices(before,after):
    """Only one vertical translation. A different SKU, state or order never qualifies."""
    if len(before)<2 or len(before)!=len(after):
        return False
    dy=after[0].control.box[1]-before[0].control.box[1]
    if not 0<abs(dy)<=160:
        return False
    for old,new in zip(before,after):
        for a,b in ((old.control,new.control),(old.text,new.text)):
            x,y,r,d=a.box
            if ((a.role,a.name,a.props,a.product)!=(b.role,b.name,b.props,b.product)
                    or b.box!=(x,y+dy,r,d+dy)):
                return False
    return True


class Selection:
    def __init__(self,task,window,emit,control,*,model=review.infer,delay=sleep,clock=monotonic):
        self.task=task
        self.window=window
        self.attached=getattr(window,"attached",False) is True
        self.emit=emit
        self.control=control
        self.model=model
        self.navigation=Navigation() if getattr(task,"_desktop_navigation",False) is True else None
        self.model_budget=self.navigation.model_budget if self.navigation else MAX_MODEL_STEPS
        self.sleep=delay
        self.clock=clock
        # Only standalone, unbound simulations may supply a bare query.
        self.queries=(approved_routes(task) if task._source.get("sheet_id") or hasattr(task,"_desktop_queries")
                      else (task.goal["query"],))
        self.query=self.queries[0]
        self.goal=dict(task.goal,query=self.query,**getattr(task,"_desktop_criteria",{}))
        self.tried=[]
        self.grid_seen=False
        self.switched=False
        self.reviewed=[]
        self.option_reference=None
        self.page_rows=[]
        self.site=task._source["environment"]
        self.steps=0
        self.product=""
        self.variant=""
        self.visible_subset=False
        self.title=""
        self.page_reads=[]
        self.usage=dict(input_tokens=0,output_tokens=0,model_calls=0)
        self.submitted=False
        self.seen_titles=set()
        self.seen_products=set()
        self.recent=getattr(task,"_desktop_recent",())
        self.results_pin=None
        self.scrolled_view=None
        self.alternatives=False
        self.dismissed=False
        self.refine_requested=False
        self.prior_list=None
        self.bound_card=None

    def dismiss_banner(self,page,view):
        """One verified, labelled dismiss action on an obstructed public page."""
        if not self.attached or self.dismissed or not view:
            return False
        box,url,rows=view
        if page not in SAFE_PAGES or classify(url,rows,self.site)!=page:
            return False
        if page=="results" and not v.matches_query(url,self.site,self.query):
            return False
        if page=="detail" and (not self.product or v.canonical(url,self.site)!=self.product):
            return False
        def button(frame):
            safe={"关闭广告","关闭活动弹窗","关闭推广","关闭推荐弹窗","关闭广告弹窗","关闭促销横幅"}
            options=[n for n in frame[2] if n.role==50000 and n.name.strip() in safe
                     and not n.product and v.visible(frame[0],n)
                     and 8<=n.box[2]-n.box[0]<=200 and 8<=n.box[3]-n.box[1]<=80]
            return options[0] if len(options)==1 else None
        target=button(view)
        if not target:
            return False
        self.sleep(.9)
        current=self.window.observe()
        code=classify(current[1],current[2],self.site)
        if code not in SAFE_PAGES:
            raise Hold(code)
        if (current[:2]!=view[:2] or code!=page or button(current)!=target or
                not self.window.hit(target,target.center)):
            return False
        self.dismissed=True
        self.note("banner","发现挡住操作的商城广告，正在关闭并重新核对原页面。")
        self.window.deliver(current,"click",target=target,point=target.center)
        return True

    def note(self,stage,message,kind="progress",**more):
        if kind=="handoff" and os.environ.get("ZHIZAO_DESKTOP_NO_HANDOFF")=="1":
            # In an unattended acceptance run nobody can authorize a resume.
            raise Hold(stage)
        if (kind=="handoff" and getattr(self.control,"batch",False)
                and stage in ("focus_changed","target_changed","user_input")):
            # Never transfer a displaced task to a new item or window.
            raise Hold(stage)
        self.emit(dict(type=kind,stage=stage,message=message,**more))

    def check(self):
        self.control.check()
        self.task.check()

    def verify_variant(self,view):
        if not self.variant:
            return
        box,url,rows=view
        if v.sku_identity(url)!=self.sku_key:
            raise Hold("different_variant")
        options=v.choices(box,rows,self.header)
        active=v.active(options)
        if active<0 or (active and options[active-1].name!=self.variant):
            raise Hold("different_variant")
        if options and self.variant in (c.name for c in options) and not active and any(
                re.search(r"(pressed|checked|selected)=false",c.control.props) for c in options):
            raise Hold("different_variant")

    def wait(self,page,ready=lambda view:True,*,previous=None,link="",max_ready=16,
             prompt="obscured",brief=False,initial=None,initial_message=None):
        """Keep the current page on handoff. Never refresh or recreate a search.
        Early loading, an account barrier and missing view elements are distinct."""
        start=self.clock()
        if page=="results" and prompt=="obscured":
            # A timeout without a usable card is not evidence of an overlay.
            # A real foreground/hit-test refusal still enters Recovery below.
            prompt="results_unreadable"
        recovery=Recovery(page,max_polls=480)
        shown=None
        paused=False
        healthy=None
        empty=0
        if initial in HANDOFF:
            recovery.observe(initial)
            self.note(initial,initial_message or NOTICES[initial],"handoff")
            shown=initial
            paused=True
        while True:
            self.check()
            if self.clock()-start>480:
                if paused and shown in ("signin","verification"):
                    raise Hold(shown+"_timeout")
                raise Hold("timeout")
            view=None
            try:
                view=self.window.observe()
                box,url,rows=view
                code=classify(url,rows,self.site)
                if code=="campaign" and self.attached and getattr(self.window.edge,"store_search",False) is True:
                    code=self.window.public_kind(view)
                if (self.attached and getattr(self.window,"entry_detail",False) is True and
                        (page=="home" or previous=="home") and self.window.entry_page(url,code)):
                    code="home"
                form=getattr(self.window,"reuse_form",None)
                if (self.attached and isinstance(form,tuple) and code=="results" and url==form[1]
                        and self.window.edge.current==form):
                    # The search form may live on our last list. Its old URL
                    # is a loading frame after Submit, never a new result.
                    if page=="home" and not self.submitted:
                        code="home"
                    elif page=="results" and self.submitted:
                        code="loading"
                if url in ("","about:blank","about:blank/") and self.clock()-start<12:
                    code="loading"
                if code==previous and code!=page:
                    code="loading"
                if code in SAFE_PAGES and not rows:
                    code="loading"
            except Hold as exc:
                code=str(exc)
                if code=="no_document" and self.clock()-start<12:
                    code="loading"
                if (getattr(self.control,"batch",False) and code in ("user_input","input_busy","focus_changed") and paused
                        and shown in ("signin","verification","obscured","page_error","browser_prompt")):
                    # The workbench can take focus while handling a notice.
                    # Do not reactivate or inspect any other window, and
                    # require two new stable frames on the original one.
                    if recovery.observe(shown)=="stop":
                        raise Hold(shown+"_timeout" if shown in ("signin","verification") else "timeout")
                    self.sleep(1.1)
                    continue
                if code not in HANDOFF|HARD_STOPS|{"loading"}:
                    raise
            if code in HARD_STOPS:
                raise Hold(code)
            same=True
            good=False
            if code==page:
                same=not link or v.canonical(url,self.site)==link
                if page=="detail" and same:
                    self.verify_variant(view)
                if page=="results":
                    same=same and v.matches_query(url,self.site,self.query)
                if same:
                    try:
                        good=bool(ready(view))
                    except Hold as exc:
                        code=str(exc)
                        if code not in HANDOFF:
                            raise
            if not good and code in (page,"loading","unknown_page") and same:
                if healthy is None:
                    healthy=self.clock()
                elapsed=self.clock()-healthy
                if elapsed>=max_ready:
                    if brief:
                        return None
                    if prompt not in HANDOFF:
                        raise Hold(prompt)
                    code=prompt
                elif elapsed>=3 and not paused and shown!="loading":
                    self.note("loading",MESSAGES["loading"])
                    shown="loading"
            elif code in HANDOFF:
                healthy=None
            if code=="obscured" and same and self.dismiss_banner(page,view):
                healthy=None
                continue
            manual=self.control.resume.is_set()
            action=recovery.observe(code,same_target=same,ready=good,manual=manual)
            if action=="stop":
                if recovery.reason=="timeout" and paused and shown in ("signin","verification"):
                    raise Hold(shown+"_timeout")
                raise Hold(recovery.reason)
            if action=="continue":
                if paused:
                    self.control.resume.clear()
                    self.note("resumed","已重新核对当前页面和任务，继续原来的步骤。")
                return view
            if action=="handoff":
                reason=recovery.reason
                if shown!=reason:
                    self.note(reason,NOTICES[reason],"handoff")
                    shown=reason
                paused=True
            empty+=1
            self.sleep(1.1 if paused else min(.65,.18+empty*.045))

    def ask(self,kind,data,image):
        self.check()
        if self.steps>=self.model_budget:
            raise Hold("review_limit")
        self.steps+=1
        answer,metrics=self.model(kind,data,image)
        self.usage["model_calls"]+=1
        for key in ("input_tokens","output_tokens"):
            self.usage[key]+=metrics.get("usage",{}).get(key,0)
        self.check()
        return answer

    def guarded(self,page,view,perform,ready,*,link="",retry_changes=True,check_submit=None):
        """Only reads or guards refused *before* SendInput may be retried."""
        for attempt in range(3):
            try:
                return perform(view)
            except Hold as exc:
                code=str(exc)
                if code=="changes" and not retry_changes:
                    raise
                if code not in HANDOFF|{"changes"}:
                    raise
                if attempt==2:
                    raise Hold("changes")
                if code=="obscured" and attempt==0 and check_submit is not None:
                    # Driver.click raises obscured only from its pre-SendInput
                    # guards. A partial or uncertain dispatch never enters here.
                    try:
                        clear=check_submit()
                    except Hold as probe:
                        if str(probe) not in ("signin","verification","browser_prompt","page_error"):
                            raise
                        code=str(probe)
                    else:
                        if clear is not None:
                            view=clear
                            continue
                if code=="obscured" and self.dismiss_banner(page,view):
                    view=self.wait(page,ready,link=link)
                    continue
                if code=="changes":
                    self.sleep(.6)
                view=self.wait(page,ready,link=link,initial=code)

    def click(self,page,view,node,point=None,*,edit=None,link="",check_submit=None):
        point=point or node.center
        def ready(s):
            if self.attached and page=="home" and node.role in (50003,50004):
                current=v.same_search_field(view,s)
                return current and self.window.hit(current,point)
            return any(identity(n)==identity(node) for n in s[2]) and self.window.hit(node,point)
        def dispatch(s):
            current=node
            if self.attached and page=="home" and node.role in (50003,50004):
                current=v.same_search_field(view,s)
                if not current:
                    raise Hold("field_changed")
                if current.name!=node.name:
                    self.note("search_label","搜索框的提示文字已变化。已重新核对控件，将单独核对输入值。")
            self.window.deliver(s,"click",target=current,point=point,edit=edit)
        self.guarded(page,view,dispatch,ready,link=link,check_submit=check_submit)

    def open_title(self,view,card):
        node=v.title_target(card)
        refused=set()
        def locate(s):
            if s[:2]!=view[:2] or not any(identity(c)==identity(card)
                    for c in v.cards(s[0],s[2],self.query)):
                raise Hold("target_changed")
            for point in v.title_points(card):
                if point in refused:
                    continue
                try:
                    if self.window.hit(node,point):
                        return point
                except Hold as exc:
                    if str(exc)!="obscured":
                        raise
            return None
        def dispatch(s):
            point=locate(s)
            if not point:
                raise Hold("obscured")
            try:
                self.window.deliver(s,"click",target=node,point=point)
            except Hold as exc:
                if str(exc)!="obscured" or len(refused)>=2:
                    raise
                # The native driver checks again *after* moving the pointer,
                # before SendInput. Hover may have moved a label. Revalidate
                # the page and original item before trying another glyph.
                refused.add(point)
                self.note("recheck_title","鼠标悬停后标题区域发生变化，先重新核对原商品，尚未点击。")
                raise Hold("changes") from None
        self.guarded("results",view,dispatch,locate)

    def picture_rows(self,page,view,options,variants=False,*,first_look=False):
        def ready(s):
            if s[:2]!=view[:2]:
                raise Hold("changes")
            if variants:
                if current_choices(v.choices(s[0],s[2],self.header))!=current_choices(options):
                    raise Hold("different_variant")
            else:
                current={identity(n) for n in v.cards(s[0],s[2],self.query)}
                if not all(identity(n) in current for n in options):
                    raise Hold("changes")
            return True
        nodes=[c.control for c in options] if variants else options
        def capture(s):
            try:
                labels=[c.text for c in v.choices(s[0],s[2],self.header)] if variants else ()
                return review.picture_rows(self.window,s[0],nodes,variants,rows=s[2],labels=labels)
            except ValueError:
                raise Hold("private") from None
        return self.guarded(page,view,capture,ready,link=self.product if variants else "",
                            retry_changes=not first_look)

    def initial_options(self,view,choices):
        """One fresh read before the chooser sees any image or sends input.

        Native capture rejects a layout change mid-frame. Discard that image.
        A different SKU, toggle, option group, page or second redraw must stop.
        """
        def capture(frame,options):
            return self.picture_rows("detail",frame,options,True,first_look=True)
        try:
            return view,choices,capture(view,choices)
        except Hold as exc:
            if str(exc)!="changes" or self.switched or self.variant:
                raise
        self.note("reobserve_options","拍摄时规格区发生变化，尚未选款。重新观察一次，核对原商品和全部选项。")
        def signature(items):
            return [(identity(n),n.props) for c in items for n in (c.control,c.text)]
        def observe():
            current=self.wait("detail",link=self.product)
            if current[:2]!=view[:2] or sum(n.role==self.header.role and n.name==self.header.name
                    and n.product==self.header.product for n in current[2])!=1:
                self.note("variant_check","重新观察时商品地址、窗口或标题已变，未读取规格。")
                raise Hold("different_variant")
            return current,v.choices(current[0],current[2],self.header)
        self.sleep(.6)
        _,new=observe()
        same=signature(new)==signature(choices)
        if not same and not shifted_choices(choices,new):
            self.note("variant_check",f"规格由 {len(choices)} 项变为 {len(new)} 项，名称、状态或排列未能逐一对应。")
            raise Hold("different_variant")
        self.sleep(.3)
        current,stable=observe()
        if signature(stable)!=signature(new):
            self.note("variant_check","第二次观察时规格区仍在变化，未选款或点击。")
            raise Hold("different_variant")
        picture=capture(current,stable)
        self.note("options_stable","原商品、款式和选中状态已核对，新画面已稳定，开始比较。")
        return current,stable,picture

    def _public_specs(self,view):
        box,_,rows=view
        if (getattr(self,"alignment_tried",False) and not getattr(self,"other_section_seen",False)
                and not self._original_panel(view)):
            return None,False
        area=v.public_column(box,rows,self.header,self.site)
        if not getattr(self.task,"_desktop_survey",False):
            return area,False
        # The first ratings row may be visible below a short specifications
        # table. Exclude the whole footer, including any text below the fold.
        labels=("猜你喜欢","为您推荐","售后保障","大家评","用户评价","商品评价","问大家")
        if not area:
            # The footer itself may contain private text or an input. Limit
            # the viewport first, then run exactly the original public-column
            # checks against ALL nodes, including any crossing the new edge.
            tab=v.section_tab(box,rows)
            if not tab:
                return None,False
            bottom=min((n.box[1] for n in rows if n.name in labels and v.visible(box,n)
                        and n.box[1]>tab.box[3]+18),default=None)
            if bottom is None:
                return None,False
            clipped=(*box[:3],bottom-8)
            return v.public_column(clipped,rows,self.header,self.site),True
        end=min((n.box[1] for n in rows if n.name in labels and v.overlap(area,n.box)),default=None)
        if end is None:
            return area,False
        if end-area[1]<110:
            return None,True
        return (*area[:3],end-8),True

    def detail_image(self,view,crop):
        def ready(s):
            if self._public_specs(s)[0]!=crop:
                raise Hold("changes")
            return True
        return self.guarded("detail",view,lambda s:review.public_picture(self.window,crop,s[2]),
                            ready,link=self.product)

    def search(self):
        if self.submitted:
            raise Hold("query")
        check_query(self.query)
        form=getattr(self.window,"reuse_form",None)
        reuse=self.attached and isinstance(form,tuple)
        if reuse:
            edge=self.window.edge
            if (form!=edge.current or not edge.owns_list(self.window.return_path)
                    or self.window.previous_query!=edge.list_query):
                raise Hold("edge_scope")
            if self.query==edge.list_query:
                self.window._public_view(self.window.last)
                self.window.reuse_form=None
                self.window.previous_query=""
                self.tried.append(self.query)
                self.submitted=True
                self.note("resume_results","本件检索词与上一件相同，重新按本件要求比较当前列表，未重复搜索。",query=self.query)
                return
            self.note("reuse_results","已回到上次的淘宝结果页，正在核对搜索框，准备在原标签换词。",query=self.query)
        if self.attached and getattr(self.window.edge,"resume_query","")==self.query:
            self.window.resume_results(self.query)
            self.note("resume_results","已确认本件原搜索结果，继续比较商品，未再次提交检索。",
                      query=self.query,route="Windows 原生")
            self.tried.append(self.query)
            self.submitted=True
            return
        self.note("search","正在定位商城搜索框。",query=self.query,route="Windows 原生")
        storefront=self.attached and getattr(self.window.edge,"store_search",False) is True
        def locate(s):
            pair=v.search_pair(s[0],s[2])
            if storefront:
                return pair and self.window.store_hit_point(pair[0])
            return pair and self.window.hit(pair[0],pair[0].center)
        if self.attached and getattr(self.window,"entry_detail",False) is True and not self.window.home:
            view=self.wait("home",locate,max_ready=5,brief=True)
            if not view:
                self.note("return_home","正在复核本页搜索框。若仍不可用，将从原标签返回商城首页。")
                if self.window.restore_storefront():
                    self.note("home_ready","已确认原窗口的商城首页。")
                else:
                    self.note("entry_search_ready","原商品页的搜索框已加载，继续在本页核对。")
        else:
            view=None
        if not view:
            view=self.wait("home",locate)
        if reuse:
            self.prior_list=self._list_content(view)
            if not self.prior_list or v.empty_results(view[2]):
                raise Hold("results_unreadable")
        field,button=v.search_pair(view[0],view[2])
        initial_search=view
        if self.attached:
            self.window.search_label_changed=False
            self.note("search_focus","已定位唯一搜索框，正在等待焦点和推荐列表稳定。")
        point=self.window.store_hit_point(field) if storefront else None
        if storefront and not point:
            raise Hold("store_field_obscured")
        self.click("home",view,field,point=point)
        previous=getattr(self.window,"previous_query","") if getattr(self.control,"batch",False) or self.tried else ""
        wrote=False
        transient_reads=0
        def focused(s):
            nonlocal transient_reads
            pair=v.search_pair(s[0],s[2])
            if not pair or (not v.same_search_field(initial_search,s) if self.attached
                            else identity(pair[0])!=identity(field)):
                return False
            try:
                rect,value=self.window.focused()
                if value not in ("",previous) and (value!=self.query or self.attached and not wrote):
                    # A suggestion can briefly appear as the UIA edit value.
                    # Never clear it or infer who wrote it. Revisit this exact
                    # field without dispatching input, then require stability.
                    if self.attached and rect==field.box and transient_reads<2:
                        if transient_reads==0:
                            self.note("search_settling","搜索框出现未确认的内容，正等待页面稳定。未改写或提交。")
                        transient_reads+=1
                        return False
                    raise Hold("unknown_input")
                return rect==field.box
            except Hold as exc:
                if str(exc) in ("not_search_field","field_focus_changed"):
                    return False
                raise
        view=self.wait("home",focused,max_ready=5,prompt="field_focus_changed")
        if self.attached:
            if (self.window.search_label_changed is True
                    or v.search_pair(view[0],view[2])[0].name!=field.name):
                self.note("search_label_changed","搜索框的提示文字发生了变化，实际输入值已单独核对。")
            self.note("search_ready","已确认搜索框为空或保留本轮检索词，准备输入。")
        def fill(s):
            nonlocal wrote
            value=self.window.focused()[1]
            if self.attached and value not in ("",previous):
                raise Hold("unknown_input")
            if value=="":
                self.window.deliver(s,"input",text=self.query,edit=(field.box,""))
                wrote=True
            elif value!=self.query:
                if not previous or value!=previous:
                    raise Hold("unknown_input")
                self.window.deliver(s,"replace_previous",text=self.query,edit=(field.box,previous))
                wrote=True
        self.guarded("home",view,fill,focused)
        transient_reads=0
        if self.attached:
            self.note("search_readback","正在复核输入后的内容和搜索框位置。")
        view=self.wait("home",focused,max_ready=5,prompt="field_focus_changed")
        if self.window.focused()!=(field.box,self.query):
            raise Hold("input_mismatch")
        _,button=v.search_pair(view[0],view[2])
        if self.attached or getattr(self.control,"batch",False) or len(self.queries)>1:
            self.window.pin_home(view,self.query)
        self.note("submit",f"已核对输入，准备提交「{self.query}」。",query=self.query)
        point=None
        if storefront:
            point=self.window.store_hit_point(button)
            if not point:
                raise Hold("store_button_obscured")
        def check_submit():
            """Read only, on the original page, without rewriting the query."""
            if self.submitted:
                raise Hold("query")
            self.note("submit_settling","搜索按钮暂时被挡住，尚未点击。正在原处复核按钮和检索词。")
            stable=0
            for delay in (.12,.18,.24):
                self.sleep(delay)
                self.check()
                try:
                    current=self.window.observe()
                    state=classify(current[1],current[2],self.site)
                    if state=="campaign" and storefront:
                        state=self.window.public_kind(current)
                    if state not in SAFE_PAGES:
                        raise Hold(state)
                    if not v.same_search_field(view,current):
                        raise Hold("field_changed")
                    box,value=self.window.focused()
                    if box!=field.box:
                        raise Hold("field_focus_changed")
                    if value!=self.query:
                        raise Hold("query_changed")
                    clear=self.window.hit(button,point or button.center)
                except Hold as exc:
                    if str(exc)!="obscured":
                        raise
                    clear=False
                stable=stable+1 if clear else 0
                if stable==2:
                    return current
            return None
        self.click("home",view,button,point=point,edit=(field.box,self.query),
                   check_submit=check_submit if self.attached and wrote else None)
        if reuse:
            self.window.edge.expect_refresh(self.window.return_path,self.query)
        elif self.attached:
            self.window.edge.expect("results",self.query)
        self.submitted=True
        self.note("search_sent","已点击搜索按钮，等待核对结果页与本次检索词。")
        self.tried.append(self.query)

    @staticmethod
    def _list_content(view):
        # Compare public titles, not geometry or rotating placeholders.
        from desktop_screen import listing_keys
        box,url,rows=view
        prior=frozenset(v.plain(n.name) for n in v.result_titles(box,rows))
        if classify(url,rows,"Taobao")=="results":
            return prior | listing_keys(box,rows,"Taobao")
        return prior

    def result_page(self,*,previous=None):
        fresh=None
        started=self.clock()
        def ready(s):
            nonlocal fresh
            box,_,rows=s
            if self.prior_list is not None:
                current=self._list_content(s)
                empty=v.empty_results(rows)
                if ((empty and current) or (not empty and not current-self.prior_list)
                        or any(v.LOADING.search(n.name) for n in rows)):
                    fresh=None
                    return False
                stable=current==fresh
                fresh=current
                return stable
            if v.empty_results(rows) or v.result_titles(box,rows):
                return True
            if not any(v.LOADING.search(n.name) for n in rows) and v.result_grid(box,rows):
                return True
            # A verified query and a stable public document are enough to LOOK.
            # Price parsing and title extraction are not prerequisites for vision.
            return self.screen_enabled() and self.clock()-started>=3 and bool(rows)
        view=self.wait("results",ready,previous=previous,max_ready=40)
        if self.scrolled_view and view[:2]!=self.scrolled_view:
            raise Hold("target_changed")
        if self.attached:
            self.window.record_page(view)
        self.prior_list=None
        return view

    def screen_enabled(self):
        return (self.navigation is not None and self.attached and self.submitted
                and self.site in ("Taobao","JD"))

    def browse_more(self,view,*,snapshot=None):
        """One wheel action per approved observation. Never resubmit."""
        if self.scrolled_view and not self.navigation:
            raise Hold("no_match")
        current=self.result_page()
        if current[:2]!=view[:2]:
            raise Hold("target_changed")
        if v.empty_results(current[2]):
            raise Hold("no_match")
        def target(s):
            if s[:2]!=current[:2]:
                raise Hold("target_changed")
            if snapshot is not None and snapshot!=self._grid_key(s):
                raise Hold("target_changed")
            if v.empty_results(s[2]):
                raise Hold("no_match")
            for node,point in v.scroll_targets(s[0],s[2]):
                if self.window.hit(node,point):
                    return node,point
            return None
        def scroll(s):
            pair=target(s)
            if not pair:
                raise Hold("no_match" if v.result_titles(s[0],s[2]) or v.result_grid(s[0],s[2])
                           else "results_unreadable")
            node,point=pair
            self.note("browse_results","根据当前可见商品，继续在原搜索页向下浏览。")
            self.window.deliver(s,"scroll",target=node,point=point,dy=min(550,s[0][3]-s[0][1]))
        self.guarded("results",current,scroll,target)
        self.scrolled_view=current[:2]
        self.sleep(.8)

    def enough_for_visit(self,*,list_calls=0):
        # Detail-only minimum: choose and confirm, then read and cross-check
        # (with a separate locate call in survey mode). A list decision is
        # additional. Keep the default for the in-detail option observer.
        specs=3 if getattr(self.task,"_desktop_survey",False) else 2
        return self.model_budget-self.steps>=list_calls+2+specs

    def require_visit_budget(self,*,list_calls):
        if not self.enough_for_visit(list_calls=list_calls):
            self.check()
            self.note("end_comparison",VISIT_LIMIT)
            raise Hold("review_limit")

    @staticmethod
    def _grid_key(view):
        box,_,rows=view
        return tuple(identity(n) for n in v.result_titles(box,rows)),tuple(
            identity(n) for n,_ in v.scroll_targets(box,rows))

    def _observe_list(self,view,options,picture):
        """Present only safe public snippets. Never reuse decisions after a redraw."""
        key=self._grid_key(view)
        nodes=options
        if not nodes:
            # A visited title, price or empty-state message is useful for
            # navigation, but it cannot be opened as a product candidate.
            nodes=[n for n in v.result_titles(view[0],view[2]) if v.public(n.name)][:8]
            if not nodes:
                nodes=[n for n in view[2] if v.visible(view[0],n) and v.public(n.name)
                       and v.empty_results([n])][:1]
            if not nodes:
                nodes=[n for n,_ in v.scroll_targets(view[0],view[2]) if v.public(n.name)
                       and n.box[2]-n.box[0]>=22][:6]
            if not nodes:
                raise Hold("cards_unavailable")
        def capture(current):
            try:
                return review.picture_rows(self.window,current[0],nodes,rows=current[2])
            except ValueError:
                raise Hold("private") from None
        if picture is None:
            picture=capture(view)
        frame=self.navigation.frame(self.query,v.result_titles(view[0],view[2]) or nodes)
        # With no eligible card, even a useful scroll needs another look.
        self.require_visit_budget(list_calls=1 if options else 2)
        self.note("observe_results","正在根据这一屏商品和已查结果决定下一步。")
        action,index=self.navigation.list_action(
            self,frame,options,nodes,picture,can_scroll=bool(key[1]) and not v.empty_results(view[2]))
        live=self.result_page()
        if live[:2]!=view[:2]:
            raise Hold("target_changed")
        if (key!=self._grid_key(live) or v.empty_results(live[2])!=v.empty_results(view[2])
                or not options and any(identity(n) not in {identity(x) for x in live[2]}
                    for n in nodes if not isinstance(n,v.WrappedTitle))):
            return "redraw",0
        fresh=self.picture_rows("results",live,options,first_look=True) if options else capture(live)
        if frame_digest(fresh)!=frame_digest(picture):
            return "redraw",0
        if action in ("wait","scroll","refine"):
            self.require_visit_budget(list_calls=1)
        elif action=="open":
            self.require_visit_budget(list_calls=0)
        self.navigation.commit(frame,action)
        if action=="wait":
            self.note("wait_results","画面还在加载，稍后在原位置重新观察，不重复搜索。")
            self.sleep(1.4)
        elif action=="scroll":
            self.browse_more(live,snapshot=key)
        elif action=="refine":
            self.note("change_search","当前列表缺少合适选项，准备使用本行已核对的下一组检索词。")
        elif action=="finish":
            self.note("end_comparison","已根据当前画面结束本件比选，保留实际核对结果。")
        return action,index

    def seen_without_specs(self,node):
        return any(node.product==url if node.product else v.plain(node.name)==title
                   for title,url in self.recent)

    def shortlist(self):
        refused=set()
        def eligible(n):
            return (v.plain(n.name) not in self.seen_titles
                    and (not n.product or n.product not in self.seen_products and n.product not in refused))
        def unstable():
            self.note("unstable_titles","重新读取后仍未取得位置稳定、可安全读取的商品标题。未点击本次候选，也未重复搜索。")
            raise Hold("changes")
        def reobserve(original):
            """A refused crop has no usable candidate index or coordinates."""
            source=self.window.edge.current
            if source[1]!=original[1] or not v.matches_query(original[1],self.site,self.query):
                raise Hold("edge_scope")
            previous=None
            for delay in (.65,.8,1,1.2):
                self.sleep(delay)
                self.check()
                try:
                    live=self.window.observe()
                except Hold as exc:
                    if str(exc) not in ("changes","no_document"):
                        raise
                    previous=None
                    continue
                box,url,rows=live
                state=classify(url,rows,self.site)
                if state not in SAFE_PAGES:
                    raise Hold(state)
                if (state!="results" or live[:2]!=original[:2] or self.window.edge.current!=source
                        or not v.matches_query(url,self.site,self.query)):
                    raise Hold("target_changed")
                # Use the same public-card filter as the normal path. Even
                # wrapped titles must retain their underlying click target.
                if v.empty_results(rows):
                    signature=()
                else:
                    signature=tuple((identity(n),identity(v.title_target(n)))
                                    for n in v.cards(box,rows,self.query) if eligible(n))
                    if not signature:
                        previous=None
                        continue
                if signature==previous:
                    self.window.record_page(live)
                    return live
                previous=signature
            unstable()
        relocated=False
        refreshed=None
        redraws=0
        while True:
            self.require_visit_budget(list_calls=1)
            result=refreshed or self.result_page(previous="home" if not self.scrolled_view else None)
            refreshed=None
            empty=v.empty_results(result[2])
            if empty:
                self.note("empty_results","商城提示当前检索词没有相关结果。")
                if not self.navigation:
                    raise Hold("no_match")
            self.grid_seen=True
            options=[] if empty else [n for n in v.cards(result[0],result[2],self.query) if eligible(n)]
            if not empty and self.screen_enabled() and not v.cards(result[0],result[2],self.query):
                from desktop_screen import screen_step, UnsentListing
                try:
                    action,card=screen_step(self,result,eligible)
                except UnsentListing as exc:
                    if len(refused)>=2 or exc.product in refused:
                        raise
                    self.check()
                    refused.add(exc.product)
                    self.navigation.previous="hover_refused"
                    self.note("reobserve_titles","原位置未能安全点击。本轮排除该商品，重新查看其余候选。")
                    continue
                except Hold as exc:
                    if str(exc)!="changes" or redraws>=2:
                        raise
                    redraws+=1
                    self.note("reobserve_titles","画面发生变化，已放弃上次判断，重新观察当前页面。")
                    self.sleep(.65*redraws)
                    continue
                if action in ("scroll","wait"):
                    redraws=0
                    continue
                if action=="refine":
                    self.refine_requested=True
                    raise Hold("no_match")
                if action=="finish":
                    return None
                return card
            # Prefer new options without turning history into a hard filter.
            # If those are unsuitable, evaluate the deferred cards as usual.
            fresh=[n for n in options if not self.seen_without_specs(n)]
            deferred=bool(fresh and len(fresh)<len(options))
            if deferred and self.navigation:
                options=fresh+[n for n in options if n not in fresh]
            elif deferred:
                self.note("new_candidates","同一清单上次有商品缺少同款参数，先比较其他候选。")
                options=fresh
            if not options:
                self.note("screening",v.screening_summary(result[0],result[2],self.query))
            i=0
            picture=None
            if options:
                self.note("reading_titles",f"正在读取 {len(options)} 个可见候选的公开标题。",count=len(options))
                try:
                    picture=self.picture_rows("results",result,options,first_look=self.attached)
                except Hold as exc:
                    # Only before the chooser runs. Never retry a model call,
                    # an input dispatch, a private crop or a platform stop.
                    if not self.attached or str(exc)!="changes":
                        raise
                    if redraws>=2:
                        unstable()
                    redraws+=1
                    self.note("reobserve_titles","商品列表正在更新，已丢弃旧位置。正在原搜索页重新核对可见标题。")
                    refreshed=reobserve(result)
                    continue
                self.note("shortlist",f"正在比较 {len(options)} 个可见商品与本行要求。",count=len(options))
            if self.navigation:
                action,i=self._observe_list(result,options,picture)
                if action=="redraw":
                    redraws+=1
                    if redraws>2:
                        unstable()
                    self.note("reobserve_titles","列表在判断期间更新，已放弃旧决定，重新观察。")
                    continue
                if action in ("scroll","wait"):
                    continue
                if action=="refine":
                    self.refine_requested=True
                    raise Hold("no_match")
                if action=="finish":
                    return None
            elif options:
                self.require_visit_budget(list_calls=1)
                reply=self.ask("shortlist",dict(**self.goal,options=[v.clean(n.name) for n in options]),picture)
                i=reply["index"]
                if type(i)!=int or not 0<=i<=len(options):
                    raise Hold("unconfirmed")
            if i==0:
                self.require_visit_budget(list_calls=1)
                self.seen_titles.update(v.plain(n.name) for n in options)
                self.seen_products.update(n.product for n in options if n.product)
                if not deferred:
                    self.browse_more(result)
                continue
            chosen=options[i-1]
            latest=self.result_page()
            if v.empty_results(latest[2]):
                raise Hold("no_match")
            matches=[n for n in v.cards(latest[0],latest[2],self.query)
                     if (n.product,n.name)==(chosen.product,chosen.name)]
            if len(matches)==1:
                chosen=matches[0]
                self.require_visit_budget(list_calls=0)
                self.alternatives=bool(self.navigation) or deferred or len(options)>1 or len(self.queries)>1 and not self.scrolled_view
                if self.alternatives and hasattr(self.window,"pin_results"):
                    self.results_pin=self.window.pin_results(latest)
                self.seen_titles.add(v.plain(chosen.name))
                self.note("opening",f"初筛候选「{v.clean(chosen.name)}」，正在打开详情核对商品身份。",title=v.clean(chosen.name))
                self.open_title(latest,chosen)
                if self.attached:
                    self.window.edge.expect("detail")
                return chosen
            if relocated:
                raise Hold("identity")
            relocated=True
            self.note("relocate","商品列表在比较时发生变化，重新查看当前列表。")

    def bind(self,card):
        last=None
        def landed(s):
            nonlocal last
            last=s
            return v.recipient(s[0],s[2],card,s[1],self.site)
        try:
            view=self.wait("detail",landed,previous="results",max_ready=14,prompt="identity")
        except Hold as exc:
            if str(exc)=="identity" and last:
                self.note("identity_check",v.landing_summary(last[0],last[2],card,last[1],self.site))
            raise
        self.header=landed(view)
        self.product=v.canonical(view[1],self.site)
        self.title=v.clean(self.header.name)
        if not self.product:
            raise Hold("identity")
        if self.attached:
            self.window.record_page(view)
        self.bound_card=card
        self.note("detail","商品身份一致，正在查找可选规格。",title=self.title,url=self.product)

    def refuse_choice(self,reason):
        # Never copy a model's diagnostic or free-form field into a receipt.
        if not isinstance(reason,str) or reason not in review.CHOICE_REASONS:
            reason="invalid"
        self.note("choice_"+reason,review.CHOICE_REASONS[reason])
        raise Hold("unconfirmed")

    def reread_selection(self,original,latest,fresh,picture,index,answer):
        """Only for one stable, visually marked row with no native state."""
        def unavailable(stage,message):
            self.note(stage,message)
            raise Hold("unconfirmed")
        chosen=fresh[index-1].name
        marker=answer.get("marker")
        if (answer.get("current")!=index or type(answer.get("current"))!=int
                or marker not in ("check","border","fill")):
            unavailable("choice_highlight_missing","没有唯一明确的选中标记，未用标题或顺序猜测款式。")
        # The post-click choice image and both independent reads must bind
        # to the settled SKU. Only an intentional switch may change that ID.
        ids=v.option_ids(latest[1])
        switched_id=(self.switched and len(ids)==1 and ids[0] not in v.option_ids(original[1])
                     and v.canonical(original[1],self.site)==self.product)
        if (original[0]!=latest[0] or (original[1]!=latest[1] and not switched_id)
                or any(review.full_option_in_title(self.title,o.name) for o in fresh if o.name!=chosen)
                or any(re.search(r"(?:pressed|checked|selected)=(?:true|false)",o.control.props) for o in fresh)):
            unavailable("choice_state_conflict","页面地址、标题或控件状态与视觉选中标记不一致。")
        def sheet(frame):
            options=v.choices(frame[0],frame[2],self.header)
            if (frame[:2]!=latest[:2] or options!=fresh or
                    sum(identity(n)==identity(self.header) for n in frame[2])!=1 or
                    any(v.LOADING.search(n.name) for n in frame[2]) or
                    self.picture_rows("detail",frame,options,True,first_look=True)!=picture):
                self.note("choice_view_changed","复读选中标记时原页、商品或选项已变化。")
                raise Hold("different_variant")
            try:
                img=review.full_option_sheet(self.window,frame[0],frame[2],options)
            except review.UnsafeCrop:
                raise Hold("private") from None
            if img is None:
                unavailable("choice_incomplete_label","无法安全看到同一组的完整款式名称和选中标记。")
            return img
        if self.steps>=self.model_budget:
            raise Hold("review_limit")
        full=sheet(latest)
        self.note("choice_reread","控件没有选中属性，正在独立复读完整款名、选中标记和所在行。")
        # Deliberately withhold the target, original model answer and labels.
        read=self.ask("read_selection",{},full)
        again=self.wait("detail",link=self.product)
        if sheet(again)!=full:
            self.note("choice_view_changed","复读期间选项画面已变化，未采用上次的选款。")
            raise Hold("different_variant")
        if (type(read.get("count"))!=int or read["count"]!=len(fresh)
                or type(read.get("index"))!=int or read["index"]!=index
                or read.get("marker")!=marker or not v.public(read.get("label"),115)
                or v.clean(read["label"])!=chosen):
            unavailable("choice_highlight_unconfirmed","独立复读未能同时确认同一行、款名全称和选中标记。")
        self.note("choice_visual_confirmed","稳定画面上两次选中标记一致，独立复读的行号和完整款名已对应。")
        self._retain_option(fresh,index,read,full)
        return again

    def _option_fields(self,options,index):
        if (not self.attached or not getattr(self.task,"_desktop_survey",False)
                or not 2<=len(options)<=16 or type(index)!=int or not 1<=index<=len(options)):
            return []
        from zhizao.m2_option_specs import explicit_rows
        return explicit_rows(options[index-1].name)

    def _retain_option(self,options,index,read,image):
        fields=self._option_fields(options,index)
        if (not fields or type(read.get("index"))!=int or read["index"]!=index
                or type(read.get("count"))!=int or read["count"]!=len(options)
                or read.get("marker") not in ("fill","check","border")
                or read.get("label")!=options[index-1].name):
            return
        from zhizao.m1_rules import digest
        self.option_reference=dict(source="selected_option",label=read["label"],
            figure_id=hashlib.sha256(review.image_bytes(image)).hexdigest(),
            group_id=digest([self.product,[o.name for o in options]]),
            index=index,count=len(options),marker=read["marker"],rows=fields)

    def read_option_annotation(self,frame,options,index):
        """Optional independent read, never a new selection or a detail measurement."""
        if (self.option_reference or self.steps>self.model_budget-4
                or not self._option_fields(options,index)):
            return
        try:
            sheet=review.full_option_sheet(self.window,frame[0],frame[2],options)
            if sheet is None:
                return
            self.note("option_annotation","正在独立复读已选规格的完整文字和选中标记，仅供试排。")
            read=self.ask("read_selection",{},sheet)
            after=self.wait("detail",link=self.product)
            again=v.choices(after[0],after[2],self.header)
            if (after[:2]!=frame[:2] or again!=options
                    or sum(identity(n)==identity(self.header) for n in after[2])!=1
                    or any(v.LOADING.search(n.name) for n in after[2])
                    or review.full_option_sheet(self.window,after[0],after[2],again)!=sheet):
                return
            self._retain_option(options,index,read,sheet)
        except review.UnsafeCrop:
            return

    def select_variant(self):
        # A default may load while the first picture is being interpreted.
        # A changed picture is not authority to reuse a decision or a click.
        # Re-bind to this listing before proposing any action on the new frame.
        watch=self.attached and self.navigation and self.bound_card is not None
        if watch:
            self.window.loading_product=self.product
        try:
            for attempt in range(2):
                try:
                    return self._choose_variant(watch)
                except Hold as exc:
                    if (not watch or attempt or self.switched or self.variant
                            or str(exc)!="recheck_default"):
                        raise
                    self.note("reobserve_options","商城补充了默认款式，已放弃上次判断，重新查看同一商品。")
        finally:
            if watch:
                self.window.loading_product=""

    def _choose_variant(self,watch):
        from desktop_combinations import option_groups, choose_combination
        from desktop_option_groups import requires_group_review
        def available(s):
            if watch and not self.switched:
                current=v.recipient(s[0],s[2],self.bound_card,s[1],self.site)
                if not current or v.canonical(s[1],self.site)!=self.product:
                    return []
                self.header=current
            if watch and self.site=="Taobao" and requires_group_review(s[2],self.header):
                return []
            return v.choices(s[0],s[2],self.header)
        def ready(s):
            choices=available(s)
            return choices or watch and option_groups(self,s)
        try:
            view=self.wait("detail",ready,link=self.product,max_ready=4 if watch else 9,prompt="unconfirmed")
        except Hold as exc:
            if str(exc)!="unconfirmed":
                raise
            if not watch:
                self.note("variant_check","商品页已打开，但没有读到能唯一定位的可选规格，未点击或采用标题参数。")
                raise
            from desktop_detail import find_options
            view=find_options(self,ready)
            if self.variant:
                return
        if watch and option_groups(self,view):
            return choose_combination(self,view)
        choices=available(view)
        if not choices:
            raise Hold("unconfirmed")
        names=[c.name for c in choices]
        self.note("choose",f"正在比较 {len(choices)} 个款式并识别当前选中项。",count=len(choices))
        def capture(s,options):
            return self.picture_rows("detail",s,options,True)
        view,choices,picture=self.initial_options(view,choices)
        data=dict(**self.goal,product=self.title,options=names)
        first=self.ask("choose",data,picture)
        i=first.get("index")
        if first.get("reason","inspect")!="inspect":
            self.refuse_choice(first["reason"])
        if type(i)!=int or not 1<=i<=len(choices):
            self.refuse_choice("invalid")
        if v.BAD_VARIANT.search(names[i-1]):
            self.refuse_choice("unavailable")
        latest=self.wait("detail",available,link=self.product)
        fresh=available(latest)
        if v.sku_identity(latest[1])!=v.sku_identity(view[1]):
            if watch and self.site=="Taobao" and not v.sku_identity(view[1]) and v.sku_identity(latest[1]):
                from desktop_edge import same_taobao_item
                if same_taobao_item(view[1],latest[1],allow_default_sku=True):
                    raise Hold("recheck_default")
            self.note("variant_check","比较期间商品规格编号已变化，未沿用之前的选择。")
            raise Hold("different_variant")
        if current_choices(fresh)!=current_choices(choices):
            # The page can finish laying out its banner while the model is
            # choosing. No input has been dispatched. Only reuse the decision
            # when the full group, URL, heading and public pixels still agree.
            if (latest[:2]!=view[:2] or not shifted_choices(choices,fresh)
                    or sum(n.role==self.header.role and n.name==self.header.name for n in latest[2])!=1
                    or capture(latest,fresh)!=picture):
                self.note("variant_check","比较期间款式列表或选中状态发生变化，未点击或读取参数。")
                raise Hold("different_variant")
            self.note("relocate","款式区整体上下移动，已重新核对同页选项、选中状态和画面，使用新位置。")
        chosen=names[i-1]
        if watch:
            self.window.loading_product=""
        if v.active(choices)<0:
            raise Hold("different_variant")
        selected=v.active(choices) or first["current"]
        confirmation=first
        if selected!=i:
            self.note("switch","切换到更符合本行要求的款式，等待新参数加载。",variant=chosen)
            previous_ids=v.option_ids(latest[1])
            target=fresh[i-1].control
            if target.role==50020 and watch:
                def same_group(s):
                    return (s[:2]==latest[:2] and v.recipient(s[0],s[2],self.bound_card,s[1],self.site)==self.header
                            and not requires_group_review(s[2],self.header)
                            and v.choices(s[0],s[2],self.header)==fresh)
                self.window.deliver(latest,"click",target=target,point=target.center,verify_group=same_group)
                self.switched=True
            else:
                self.switched=True
                self.click("detail",latest,target,link=self.product)
            if self.attached:
                self.window.edge.expect("variant")
            self.sleep(.8)
            def changed_title(s,options):
                return [n for n in s[2] if n.role==50020 and len(n.name)>len(chosen)
                        and review.full_option_in_title(n.name,chosen) and v.public(n.name) and options and n.box[1]<options[0].control.box[1]
                        and v.matches(n.name,self.query)]
            switch_state=""
            stable=None
            state_conflict=False
            def updated(s):
                nonlocal switch_state,stable,state_conflict
                state_conflict=False
                if any(v.LOADING.search(n.name) for n in s[2]):
                    switch_state="仍在加载"
                    stable=None
                    return False
                options=available(s)
                after=v.canonical(s[1],self.site)
                titles=changed_title(s,options)
                same=[c.name for c in options]==names
                # A SKU URL can change before the heading and thumbnail group
                # settle. Keep observing, without clicking a second time.
                if not after:
                    issue="未识别到商品地址"
                elif after==self.product:
                    issue="" if same else "商品地址未变，款式列表发生变化"
                elif len(titles)!=1:
                    issue="未找到唯一对应的款式标题"
                else:
                    issue="" if same else v.option_switch_issue(fresh,options,self.title,titles[0].name,chosen)
                # Taobao can highlight the new row before replacing the old
                # skuId. A missing ID during a switch is not a replacement.
                if not issue and after==self.product and previous_ids:
                    ids=v.option_ids(s[1])
                    if len(ids)!=1 or ids[0] in previous_ids:
                        issue="页面仍未确认新的规格编号"
                if not issue:
                    active=v.active(options)
                    if (active and active!=i) or (not active and any(
                            re.search(r"(?:pressed|checked|selected)=false",c.control.props) for c in options)):
                        issue="页面尚未显示目标款式被选中"
                        state_conflict=True
                if issue:
                    stable=None
                    switch_state=(f"切换前后可见款式 {len(names)} 和 {len(options)} 个，"
                                  f"目标款式标题 {len(titles)} 处，"+issue)
                    return False
                sample=(after,v.sku_identity(s[1]),current_choices(options))
                if stable!=sample:
                    stable=sample
                    switch_state="等待商品规格和选中状态稳定"
                    return False
                return True
            # Some platforms navigate to a different SKU on variant change.
            # Accept it only after both option set and selected title agree.
            try:
                latest=self.wait("detail",updated,max_ready=14,prompt="different_variant")
            except Hold as exc:
                if str(exc)=="different_variant" and switch_state:
                    self.note("variant_check",switch_state+"。未确认切换成功，未重复点击。")
                    if state_conflict:
                        raise Hold("unconfirmed") from None
                raise
            fresh=available(latest)
            after=v.canonical(latest[1],self.site)
            if not after:
                raise Hold("identity")
            if after!=self.product:
                titles=changed_title(latest,fresh)
                if len(titles)!=1:
                    raise Hold("different_variant")
                self.product=after
                self.header=titles[0]
                self.title=v.clean(self.header.name)
                names=[c.name for c in fresh]
                data["options"]=names
            picture=capture(latest,fresh)
            if v.active(fresh)!=i:
                confirmation=self.ask("choose",dict(data,product=self.title),picture)
                if confirmation.get("reason","inspect")!="inspect":
                    self.refuse_choice(confirmation["reason"])
                if type(confirmation.get("current"))!=int or confirmation["current"]!=i:
                    self.note("choice_highlight_unconfirmed","切换后未看到目标行的唯一选中标记，未重复点击。")
                    raise Hold("unconfirmed")
        active=v.active(fresh)
        if active and active!=i:
            self.note("choice_state_conflict","页面显示的选中项与目标款式不一致。")
            raise Hold("different_variant")
        if not active and any(re.search(r"(?:pressed|checked|selected)=false",c.control.props) for c in fresh):
            self.note("choice_state_conflict","控件未确认目标选中，不能用图片覆盖控件状态。")
            raise Hold("unconfirmed")
        if not active and (fresh[i-1].control.role==50020 or not review.full_option_in_title(self.title,chosen)):
            again=self.reread_selection(view,latest,fresh,picture,i,confirmation)
        else:
            again=self.wait("detail",available,link=self.product)
        check=available(again)
        if v.sku_identity(again[1])!=v.sku_identity(latest[1]) or current_choices(check)!=current_choices(fresh):
            self.note("variant_check","复核时规格编号、款式列表、位置或选中状态有变化，未采用旧读数。")
            raise Hold("different_variant")
        if frame_digest(capture(again,check))!=frame_digest(picture):
            self.note("variant_check","款式列表相同，但两次看到的画面不同，暂不采用这次读数。")
            if not self.attached or self.switched:
                raise Hold("different_variant")
            # No click was made. One independent observation can recover a
            # transient redraw, but cannot validate a new choice or new SKU.
            self.sleep(.55)
            again=self.wait("detail",available,link=self.product)
            check=available(again)
            if (again[:2]!=latest[:2] or current_choices(check)!=current_choices(fresh)
                    or frame_digest(capture(again,check))!=frame_digest(picture)):
                raise Hold("different_variant")
            self.note("options_stable","原款式画面已恢复，正在复核选中状态。")
        self.variant=chosen
        self.variants=names
        self.sku_key=v.sku_identity(again[1])
        self.verify_variant(again)
        if self.attached and self.switched:
            self.window.record_page(again)
        self.read_option_annotation(again,check,i)
        self.note("selected",f"已回读选中款式「{self.variant}」，准备核对该款参数。",title=self.title,
                  variant=self.variant,url=self.product)

    def scroll(self,page,point,dy=420):
        self.guarded("detail",page,lambda s:self.window.deliver(s,"scroll",point=point,dy=dy),
                     lambda s:s[:2]==page[:2],link=self.product)
        self.sleep(.5)

    def _original_panel(self,view):
        prior=self.first_panel
        if not prior or prior[:2]!=view[:2]:
            return None
        tab=v.section_tab(view[0],view[2])
        if (not tab or tab.product or (tab.role,tab.name)!=(prior[2].role,prior[2].name)
                or re.search(r"(selected|pressed|checked)=false",tab.props)
                or any(n!=tab and n.name in v.SECTION_LABELS and
                       re.search(r"(selected|pressed|checked)=true",n.props) for n in view[2])):
            return None
        return tab

    def _align_specs(self):
        """One wheel action on a stable, still-low detail tab, before any capture."""
        prior=getattr(self,"first_panel",None)
        if (not self.attached or not self.variant or not prior or self.page_reads
                or getattr(self,"other_section_seen",False) or getattr(self,"alignment_tried",False)):
            return False
        self.alignment_tried=True
        previous=None
        for _ in range(2):
            self.check()
            current=self.window.observe()
            box,url,rows=current
            state=classify(url,rows,self.site)
            if state!="detail":
                raise Hold(state if state not in SAFE_PAGES else "target_changed")
            if (current[:2]!=prior[:2] or v.canonical(url,self.site)!=self.product
                    or v.sku_identity(url)!=self.sku_key):
                raise Hold("different_variant")
            self.verify_variant(current)
            tab=self._original_panel(current)
            if not tab:
                return False
            left,top,right,bottom=box
            height=bottom-top
            if tab.box[1]<=top+height*.25:
                return False
            # Geometry only. Keep the original public_column and image masks
            # mandatory after scrolling. Never sample this unaligned screen.
            edge=self.header.box[0]-38 if self.header.box[0]>left+.42*(right-left) else right-int((right-left)*.22)
            column=(left,top,edge,bottom)
            if (not v.visible(column,tab) or any(n.focused and n.role in (50003,50004)
                    or v.overlap(column,n.box) and (n.role in (50003,50004) or
                    v.LOADING.search(n.name) or v.PRIVATE.search(n.name) and not n.name.isdigit()) for n in rows)
                    or not self.window.hit(tab,tab.center)):
                return False
            if previous is not None and current!=previous:
                return False
            if previous is None:
                previous=current
                self.sleep(.85)
        self.note("align_specs","参数栏还在页面下方，正在原商品内向下滚动一次，再核对可见参数区。")
        dy=max(110,min(550,round(tab.box[1]-top-height*.14)))
        self.window.deliver(current,"scroll",target=tab,point=tab.center,dy=dy)
        self.sleep(1.15)
        return True

    def survey_specs(self,ready):
        """Collect stable, public crops locally. Only selected images are enlarged.

        The SKU, account status and foreground window are rechecked for every
        movement. An unconfirmed observation cannot become a design input.
        """
        from zhizao import m2_jd_specs
        # Receipt page numbers and the screen budget belong to the product,
        # not the individual tab. Model indices are local to this contact sheet.
        offset=len(self.page_reads)
        if offset>=14 or self.steps>self.model_budget-3:
            return [],""
        frames=[]
        signatures=set()
        redrawn=0
        waiting=False
        pointer_pauses=0
        table_attempted=False
        def consult(kind,context,picture):
            self.wait("detail",link=self.product)
            answer=self.ask(kind,context,picture)
            self.wait("detail",link=self.product)
            return answer
        for _ in range(18-offset):
            # The first tab may need to scroll its sticky bar into place and
            # load the public panel. Observe longer, without another click.
            current=self.wait("detail",ready,link=self.product,
                              max_ready=12 if self.attached and not frames else 5,brief=True)
            if not current and not frames and not offset and self._align_specs():
                current=self.wait("detail",ready,link=self.product,max_ready=8,brief=True)
            if not current:
                if not frames:
                    # Report only a structural reason, never the text of
                    # hidden controls or information from an unrelated page.
                    reason="未能分离公开参数区与其他内容"
                    last=getattr(self.window,"last",None)
                    if last and v.canonical(last[1],self.site)==self.product:
                        box=last[0]
                        tab=v.section_tab(box,last[2])
                        if not tab:
                            reason="未找到可确认的详情导航栏"
                        elif tab.box[1]>box[1]+(box[3]-box[1])*.25:
                            reason="详情导航栏尚未移至页面上方"
                        elif self._public_specs(last)[1]:
                            reason="评价或推荐区之前没有足够的独立参数区域"
                    self.note("specs_unavailable",reason+"，未读取该栏内容。")
                break
            area=ready(current)
            l,t,r,b=area
            try:
                _,at_end=self._public_specs(current)
                pic=self.detail_image(current,area)
                signature=frame_digest(pic)
                self.sleep(.48)
                check=self.wait("detail",ready,link=self.product,max_ready=3,brief=True)
                if not check:
                    break
                if area!=ready(check):
                    raise Hold("changes")
                second=self.detail_image(check,area)
                if frame_digest(second)!=signature:
                    raise Hold("changes")
                if offset and not frames and signature in self.page_reads:
                    # The tab label may switch before the old panel vanishes.
                    # Only observe here. Never click it a second time.
                    raise Hold("changes")
            except Hold as exc:
                # Only a read was attempted. Recompute the public area on the
                # same bound variant, never repeat the tab click or scroll.
                if str(exc)!="changes":
                    raise
                redrawn+=1
                if redrawn>=3:
                    self.note("reloaded","该屏图像尚未稳定，只复核先前已稳定的公开画面。")
                    break
                self.note("reloaded","参数区仍在加载，丢弃变化中的画面，在原位置重新核对。")
                self.sleep(.8*redrawn)
                continue
            if signature in signatures:
                break
            signatures.add(signature)
            frames.append(pic)
            self.page_reads.append(signature)
            count=len(self.page_reads)
            self.note("reading",f"已浏览 {count} 屏公开详情，正在定位参数表、接口和图纸。",count=count)
            # Keep three calls in reserve for the original survey if a blind
            # read fails. Most pages have no qualifying table and cost zero
            # extra calls. Neither image reader receives a proposed answer.
            if (self.attached and self.site=="JD" and not table_attempted and not redrawn
                    and not getattr(self,"other_section_seen",False) and self.steps<=self.model_budget-5):
                table=m2_jd_specs.observe(current,area,self.product,self.variant,self.variants)
                if (table and table==m2_jd_specs.observe(check,area,self.product,self.variant,self.variants)
                        and (pic.mode,pic.size)==(second.mode,second.size) and pic.tobytes()==second.tobytes()):
                    table_attempted=True
                    self.note("jd_table","京东本屏规格表的商品编号和款式与当前选项一致，正在独立核对同表参数。")
                    def blind_read(image):
                        answer=consult("jd_table",{},image)
                        # Recheck after each inference as well. In particular,
                        # a different SKU can share the URL of the original.
                        now=self.window.last
                        if (not now or ready(now)!=area
                                or m2_jd_specs.observe(now,area,self.product,self.variant,self.variants)!=table):
                            raise Hold("changes")
                        fresh=self.detail_image(now,area)
                        if (pic.mode,pic.size)!=(fresh.mode,fresh.size) or pic.tobytes()!=fresh.tobytes():
                            raise Hold("changes")
                        return answer
                    first=blind_read(pic)
                    if m2_jd_specs.read(table,first):
                        other=blind_read(second)
                        confirmed=m2_jd_specs.confirm(table,first,other)
                        if confirmed:
                            source="本机两次核对商品编号，图中编号保持遮罩" if table.masked else "商品编号经本机和两次读图核对"
                            figure=reference_figures([pic],[1])[1]
                            self.note("jd_table_confirmed",f"第 {count} 屏京东规格表，{source}。"
                                      f"同表款式与所选项完整一致，复核了 {len(confirmed)} 个参数。",
                                      count=len(confirmed),page=count,figure_id=figure)
                            return confirmed,table.option
                    self.note("jd_table_unconfirmed","独立读图未能确认同表款式和参数，继续按原流程查看公开图纸。")
            if at_end:
                self.note("end_specs","已保留末屏公开参数，未截取下方评价与推荐。")
                break
            if count>=14:
                break
            if self.navigation:
                # Reserve the three independent locate/read/verify calls.
                if self.steps>=self.model_budget-3:
                    break
                self.note("observe_specs","正在判断本屏资料是否齐全，或是否还在加载。")
                action=self.navigation.detail_action(self,second,may_wait=not waiting)
                live=self.wait("detail",ready,link=self.product,max_ready=5,brief=True)
                if (not live or live[:2]!=check[:2] or ready(live)!=area
                        or frame_digest(self.detail_image(live,area))!=signature):
                    action="redraw"
                if action in ("wait","redraw"):
                    # Do not send a partial loading frame to the evidence reader.
                    frames.pop()
                    signatures.remove(signature)
                    self.page_reads.pop()
                    if action=="redraw":
                        redrawn+=1
                        if redrawn>=3:
                            break
                    waiting=True
                    self.note("wait_specs","暂不滚动，等待原位置的资料稳定后重新观察。")
                    self.sleep(1.5)
                    continue
                waiting=False
                if action=="review":
                    self.note("inspect_specs","停止翻页，核对已看到的参数表和图纸。")
                    break
                check=live
                self.note("continue_specs","资料还有后续，在同一商品内继续查看。")
            # On a high-DPI desktop, four wheel ticks can move less than
            # half a viewport. Scale by the available public column height.
            try:
                self.scroll(check,((l+r)//2,t+(b-t)*2//3),dy=min(880,max(110,round((b-t)*.58))))
            except Hold as exc:
                # Both errors originate before Driver.scroll sends any wheel
                # input. Unknown dispatches and other actions never enter here.
                if (str(exc) not in ("pointer_moved","pointer_changed") or not self.attached
                        or not self.navigation or not self.variant or pointer_pauses>=2
                        or getattr(self.control,"batch",False)):
                    raise
                pointer_pauses+=1
                self.control.resume.clear()
                current=self.wait("detail",link=self.product,initial="user_input",
                    initial_message="滚动之前鼠标位置变化，本次尚未滚动。请回到原商品页，确认继续后会重新读图。")
                if current[:2]!=check[:2]:
                    raise Hold("target_changed")
                # Drop the old scroll decision. Even if the picture happens
                # to be identical, require a new observation and model call.
                if ready(current)==area and frame_digest(self.detail_image(current,area))==signature:
                    frames.pop()
                    self.page_reads.pop()
                    signatures.remove(signature)
                self.note("reobserve_specs","已核对原商品和款式，重新观察当前画面，不重放之前的滚动。")
                continue
        if not frames or self.steps>self.model_budget-3:
            return [],""
        context=dict(variant=self.variant,other_options=[s for s in self.variants if s!=self.variant],
                     requirements=self.goal["requirements"])
        overview=review.numbered_sheet(frames,list(range(1,len(frames)+1)),overview=True)
        self.note("locate_specs",f"正在从 {len(frames)} 屏详情中找图纸与技术参数。")
        locate=consult("locate_specs",context,overview)
        selected=list(dict.fromkeys(i for i in locate.get("pages",[]) if type(i)==int and 1<=i<=len(frames)))[:4]
        if not selected:
            self.note("no_specs","在已浏览的公开内容中没有定位到可辨认的参数表或图纸。")
            return [],""
        pages=sorted(selected)
        sheet=review.numbered_sheet(frames,pages)
        self.note("read_sheet","正在放大查看第 "+ "、".join(str(i+offset) for i in pages)+" 屏的技术标注。")
        answer=consult("read_sheet",context,sheet)
        rows=review.sheet_rows(answer.get("rows",[]),pages)
        if not rows:
            self.note("no_specs","找到了疑似参数区域，但没有读清能保留的参数。")
            return [],""
        self.note("crosscheck",f"正在按原图复核 {len(rows)} 条读数，区分商品页共用信息与具体款式。",count=len(rows))
        anchors=review.sheet_anchors(answer.get("anchors",[]),pages,self.variant)
        numbered=[dict(r,row_id=i) for i,r in enumerate(rows,1)]
        result=consult("verify_sheet",dict(**context,rows=numbered,anchors=anchors,visible_pages=pages),sheet)
        if result.get("conflict"):
            raise Hold("contradiction")
        confirmed,heading,listing=review.split_evidence(
            rows,result,self.variant,context["other_options"],anchors=anchors,originals=answer.get("anchors",[]))
        if listing and "anchors" in answer:
            used={r["page"] for r in listing}
            figures=reference_figures(frames,used)
            listing=review.page_evidence(listing,rows,anchors,result,self.variant,context["other_options"],figures)
        # Only append complete, independently reviewed reference rows. Never
        # infer a binding across panels, even if they share a model string.
        for entry in listing:
            if len(self.page_rows)>=24:
                break
            ref=dict(entry,page=entry["page"]+offset)
            if "source_page" in ref:
                ref["source_page"]+=offset
            self.page_rows.append(ref)
        linked=reference_rank(self.page_rows)[0]
        self.note("scope_specs",f"复核后有 {len(confirmed)} 项对应当前款式、{linked} 项有型号依据、"
                                f"{len(self.page_rows)-linked} 项仅供商品页参考。")
        return confirmed,heading

    def read_specs(self):
        def tab(s):
            return v.section_tab(s[0],s[2])
        view=self.wait("detail",tab,link=self.product,brief=True,max_ready=3)
        if view is None:
            view=self.wait("detail",link=self.product)
            l,t,r,b=view[0]
            self.scroll(view,(l+(r-l)//3,t+(b-t)*2//3))
            view=self.wait("detail",tab,link=self.product,brief=True,max_ready=4)
        if not view:
            return [],""
        first_tab=tab(view)
        self.first_panel=(*view[:2],first_tab)
        self.note("opening_specs","打开商品参数区，核对标题、款式和页面是否仍一致。")
        self.click("detail",view,first_tab,link=self.product)
        self.sleep(.85)
        def ready(s):
            return self._public_specs(s)[0]
        if getattr(self.task,"_desktop_survey",False):
            rows,heading=self.survey_specs(ready)
            if (rows or not self.attached or self.steps>self.model_budget-3 or len(self.page_reads)>=14
                    or getattr(self,"other_section_seen",False)):
                return rows,heading
            # A shared chart isn't a same-option read. Only attempt another
            # section if both were in the original navigation bar and are
            # still present together on the same bound item.
            alternate=self._other_section(view,first_tab)
            if alternate is None:
                return rows,heading
            current=self.wait("detail",link=self.product)
            original=tab(current)
            if (not original or original.name!=first_tab.name or
                    getattr(self,"alignment_tried",False) and not self._original_panel(current)):
                return rows,heading
            target=self._other_section(current,original)
            if not target or target.name!=alternate.name or not self.window.hit(target,target.center):
                return rows,heading
            self.other_section_seen=True
            saved=list(self.page_rows)
            self.note("other_specs","当前栏目没有读到同款数据，查看同一商品的另一公开参数栏目。")
            try:
                self.click("detail",current,target,link=self.product)
                self.sleep(1.2)
                return self.survey_specs(ready)
            except Hold as exc:
                if not saved or str(exc) not in ("changes","private"):
                    raise
                current=self.wait("detail",link=self.product)
                self.verify_variant(current)
                self.window.record_page(current)
                self.page_rows=saved
                self.note("other_specs_unavailable","另一栏未能稳定读取，仅保留上一栏已核对的商品页参考。")
                return [],""
        previous=None
        unchanged=0
        for page in range(5):
            if self.steps>=self.model_budget:
                break
            current=self.wait("detail",ready,link=self.product,max_ready=8,brief=True)
            if not current:
                return [],""
            crop=ready(current)
            image=self.detail_image(current,crop)
            signature=frame_digest(image)
            self.page_reads.append(signature)
            if previous==signature:
                unchanged+=1
                if unchanged>=2:
                    break
                self.sleep(1.2)
                continue
            previous=signature
            self.note("reading","正在阅读详情图，仅提取当前款式的参数。",count=len(self.page_reads))
            context=dict(variant=self.variant,other_options=[s for s in self.variants if s!=self.variant],
                         requirements=self.goal["requirements"])
            read=self.ask("read",context,image)
            check=self.wait("detail",ready,link=self.product,max_ready=6,brief=True)
            if not check:
                return [],""
            if ready(check)!=crop or frame_digest(self.detail_image(check,crop))!=signature:
                self.note("reloaded","加载期间详情图发生变化，重新读取当前页。")
                continue
            if read["action"]=="stop":
                break
            if read["action"]=="wait":
                previous=None
                self.sleep(1.8)
                continue
            if read["action"]=="read":
                rows=review.valid_rows(read["rows"])
                if (not rows or self.steps>=self.model_budget
                        or not review.column_matches(read.get("heading",""),self.variant,context["other_options"])):
                    break
                self.note("crosscheck",f"正按原图复核 {len(rows)} 项标注，排除混入的相邻款式。",count=len(rows))
                result=self.ask("crosscheck",dict(**context,heading=read["heading"],rows=rows),image)
                final=self.wait("detail",ready,link=self.product,max_ready=6,brief=True)
                if not final or ready(final)!=crop or frame_digest(self.detail_image(final,crop))!=signature:
                    raise Hold("changes")
                if result.get("conflict"):
                    raise Hold("contradiction")
                return review.verified(dict(read,rows=rows),result,self.variant,context["other_options"]),read["heading"]
            if read["action"]!="scroll" or page==4 or self.steps>=self.model_budget:
                break
            self.note("scroll","继续向下查看详情长图。")
            l,t,r,b=crop
            self.scroll(check,((l+r)//2,t+(b-t)*2//3))
        return [],""

    @staticmethod
    def _other_section(view,first):
        params=v.PARAMETER_SECTIONS
        labels=tuple(name for name in v.SECTION_LABELS if (name in params)!=(first.name in params))
        candidates=[n for n in view[2] if n.name in labels and n.role in (50000,50020,50005,50019)
                    and not n.product and v.visible(view[0],n)
                    and abs(n.center[1]-first.center[1])<15 and not v.overlap(first.box,n.box)
                    and v.section_witness(view[0],view[2],n)]
        return candidates[0] if len(candidates)==1 else None

    def assess(self):
        from zhizao import m2_decision
        try:
            rows,heading=self.read_specs()
        except Hold as exc:
            # Keep only a confirmed selection, never partial data. An unreadable
            # crop is local to this candidate. Platform warnings, focus loss,
            # unknown dispatches and any identity change terminate the attempt.
            if not self.attached or not self.variant or str(exc) not in ("changes","private"):
                raise
            current=self.wait("detail",link=self.product)
            self.verify_variant(current)
            self.window.record_page(current)
            self.page_rows=[]
            self.option_reference=None
            rows,heading=[],""
            self.note("unreadable_specs",("无法安全分离公开参数区" if str(exc)=="private" else
                                          "参数区尚未稳定")+"，已放弃这次读数，只保留确认过的款式。")
        if self.visible_subset and rows and v.plain(heading)!=v.plain(self.variant):
            # Other versions in a long list may share a model code. A
            # unique match *among visible rows* proves no such uniqueness.
            self.note("scope_specs","只看到了部分款式，未把系列名或缩写对应的参数归到当前款。")
            rows,heading=[],""
        self.check()
        self.note("assess","按实际用途检查适配性，分别判断设计、加工、购买和通电条件。")
        reviewed=m2_decision.from_rows(self.task._fit_context,variant=self.variant,rows=rows,
                   link=self.product,heading=heading,identity_confirmed=True,fresh=True)
        decision=reviewed["decision"]
        decision["revision"]=self.task._source.get("revision")
        self.check()
        observed=datetime.now(timezone.utc).isoformat()
        # Keep each fully observed SKU distinct even when a later card cannot
        # be opened. A reading log is not itself a recommendation or approval.
        explanation=("已确认商品页与所选款式，尚未读到能单独归属此款的参数。"
                     if not rows else f"从同款详情复核了 {len(rows)} 项标注。")
        if self.page_rows:
            explanation+=f"另有 {len(self.page_rows)} 项商品页参考标注，未用于判定适配。"
        option=self.option_reference if not rows else None
        if option:
            explanation+="选项文字经独立复读，仅供设计试排，未作为详情参数。"
        gaps=[dict(label=c["label"],status=c["status"],origin=c.get("origin",""))
              for c in decision["constraints"] if c.get("label") and c["status"] in ("unknown","fail","conflict")]
        self.reviewed.append(dict(title=self.title,variant=self.variant,url=self.product,query=self.query,
            observed_at=observed,scope=self.task.scope,summary=explanation+decision["summary"],
            heading=heading if rows else "",rows=rows,gaps=gaps,page_rows=self.page_rows,
            **({"option_reference":option} if option else {})))
        self.note("reviewed",explanation+decision["summary"],title=self.title,variant=self.variant,url=self.product)
        return dict(type="result",status="candidate",stage="assessed",
              source="merchant",observed_at=observed,reviewed=self.reviewed,
              title=self.title,variant=self.variant,url=self.product,rows=rows,heading=heading,page_rows=self.page_rows,
              decision=decision,query=self.query,scope=self.task.scope,usage=self.usage,
              message=decision["summary"],verified=False)

    def _clear_detail(self):
        self.bound_card=None
        self.visible_subset=False
        self.title=self.variant=self.product=""
        self.option_reference=None
        # Screen counts and alternate tabs are per product. The next
        # candidate keeps the line's model budget and independent visit cap.
        self.page_reads=[]
        self.other_section_seen=False
        self.first_panel=None
        self.alignment_tried=False
        self.header=self.sku_key=None
        self.variants=[]
        self.page_rows=[]
        self.switched=self.alternatives=False
        self.results_pin=None

    def _can_leave_unread_variant(self):
        # Treat only an unreadable choice on the *same* bound product as a
        # local miss. Never turn a rejected dispatch, gate, or changed SKU
        # into a new navigation. No values from this candidate are retained.
        if not self.attached or self.switched or self.variant or not self.product:
            return False
        current=self.wait("detail",link=self.product)
        if (v.canonical(current[1],self.site)!=self.product
                or sum(n.role==self.header.role and n.name==self.header.name
                       and n.product==self.header.product for n in current[2])!=1):
            return False
        self.window.record_page(current)
        self.note("unreadable_choice","仍在原商品页，未切换款式。跳过这件候选，不采用它的参数。")
        return True

    def _discard_failed_switch(self,reason):
        """Abandon a dispatched but unconfirmed switch, never bind it as a SKU.

        Only the owner can return along its retained search path. A dispatch
        error, an already confirmed switch or an unexpected destination has
        no pending transition and cannot use this recovery.
        """
        if (not self.attached or not self.switched or reason not in
                ("different_variant","unconfirmed","private","changes")):
            return False
        edge=getattr(self.window,"edge",None)
        path=getattr(self.window,"return_path",None)
        base=0 if getattr(edge,"resume_query","") else 1
        if (not edge or edge.transition!=("variant","") or not path or len(path)!=base+2
                or path[-1]!=edge.current or not path[base][0]
                or self.results_pin and path[base][0]!=self.results_pin
                or not callable(getattr(self.window,"discard_landing",None))
                or not callable(getattr(self.window,"dismiss_same_page",None))
                or not v.matches_query(path[base][1],self.site,self.query)):
            return False
        # No reading from this candidate can survive or be mixed with the
        # next one. The original pinned list remains the only destination.
        results=path[base]
        self.variant=""
        self.option_reference=None
        self.page_rows=[]
        self.check()
        # Pure observations only while a destination is uncertain. The
        # normal wait path can dismiss a public banner, which is not allowed
        # here. Refuse loading, gates and any movement between the two reads.
        prior=None
        for _ in range(2):
            current=self.window.observe()
            state=classify(current[1],current[2],self.site)
            if state not in SAFE_PAGES:
                raise Hold(state)
            if (state!="detail" or not v.canonical(current[1],self.site)
                    or current[1]!=(edge.landing or edge.current)[1] or not current[2]
                    or prior and current[:2]!=prior[:2] or any(v.LOADING.search(n.name) for n in current[2])):
                raise Hold("edge_scope")
            if prior is None:
                self.sleep(.65)
            prior=current
            self.check()
        self.note("discard_variant","未确认切换后的款式，丢弃这件候选的读数，只返回已核对的原列表。")
        if edge.landing:
            returned=self.window.discard_landing(current)
        else:
            original=self.window.dismiss_same_page(current)
            if not self.window.return_results(results[0],original):
                raise Hold("return_unconfirmed")
            returned=self.window.last
        if (edge.transition or edge.landing or edge.current!=results
                or len(self.window.return_path)!=base+1 or self.window.return_path[-1]!=results
                or not returned or returned[1]!=results[1]):
            raise Hold("return_unconfirmed")
        status=classify(returned[1],returned[2],self.site)
        if status!="results":
            raise Hold(status)
        self.check()
        return True

    def run(self):
        from zhizao.m2_decision import preference
        best=None
        visits=0
        unresolved=False
        budget_stop=False
        conflict=False
        def can_visit():
            nonlocal budget_stop
            if self.navigation:
                if visits>=self.navigation.max_landings or len(self.reviewed)>=self.navigation.max_reviewed:
                    return False
            elif visits>=MAX_VISITS:
                return False
            budget_stop=not self.enough_for_visit(list_calls=1)
            return not budget_stop
        for query in self.queries:
            if self.tried and self.navigation and not self.refine_requested:
                break
            if not can_visit():
                break
            if self.tried:
                self.refine_requested=False
                self.check()
                check_query(query)
                if query in self.tried:
                    raise Hold("query")
                # Only after a completed, bounded review. No automatic
                # resubmission on a timeout, account warning or displaced tab.
                self.window.confirm_line()
                if self.attached:
                    self.note("back","正在沿本次检索路径返回原搜索框。")
                self.window.next_line(self.check)
                self._clear_detail()
                self.scrolled_view=None
                self.submitted=False
                self.query=self.goal["query"]=query
                self.note("refine",f"上一轮尚未确认合适款式。换用「{query}」检索，保留原工程要求。",query=query)
            self.search()
            while can_visit():
                try:
                    card=self.shortlist()
                except Hold as exc:
                    if str(exc)=="review_limit" and best:
                        self.check()
                        return best
                    if str(exc)!="no_match":
                        raise
                    break
                if card is None:
                    # A deliberate 'finish' must not fall through to the
                    # next approved term or imply that the product is unsafe.
                    break
                try:
                    self.bind(card)
                except Hold as exc:
                    if (str(exc)!="identity" or not self.attached or
                            not self.window.edge.landing or self.window.edge.transition!=("detail","")):
                        raise
                    # The transition was bound to an actual card dispatch,
                    # but nothing from this landing is usable as evidence.
                    self.note("back","无法核对商品身份。放弃这件，沿原路径返回本次检索列表。")
                    self.window.discard_landing(self.window.last)
                    if self.navigation:
                        self.navigation.skipped("identity_unclear")
                    visits+=1
                    unresolved=True
                    self._clear_detail()
                    if can_visit():
                        self.note("compare_next","已回到原列表，未采用刚才的商品或参数。")
                    continue
                visits+=1
                duplicate=self.product in self.seen_products
                self.seen_products.add(self.product)
                reason="同一商品已查看。"
                if duplicate and self.navigation:
                    self.navigation.skipped("duplicate")
                if not duplicate:
                    try:
                        self.select_variant()
                    except Hold as exc:
                        if self.switched:
                            if not self._discard_failed_switch(str(exc)):
                                raise
                            if self.navigation:
                                self.navigation.skipped("switch_unconfirmed")
                            unresolved=True
                            compare=self.alternatives and can_visit()
                            self._clear_detail()
                            if not compare:
                                break
                            self.note("compare_next","已回到本次商品列表，继续比较其他候选。")
                            continue
                        if not (str(exc)=="unconfirmed" or
                                str(exc) in ("different_variant","changes","private") and self._can_leave_unread_variant()):
                            raise
                        unresolved=True
                        if self.navigation:
                            self.navigation.skipped("choice_unclear")
                        reason="未能确认具体款式，未采用该页参数。"
                    else:
                        self.seen_products.add(self.product)
                        try:
                            result=self.assess()
                        except Hold as exc:
                            # A contradiction belongs to this product. Never
                            # overwrite other independently observed items, or
                            # retain any draft readings from the failed page.
                            if (str(exc)!="contradiction" or not self.navigation or not self.variant
                                    or any(r["url"]==self.product for r in self.reviewed)):
                                raise
                            self.wait("detail",link=self.product)
                            self.check()
                            self.page_rows=[]
                            self.option_reference=None
                            conflict=True
                            self.navigation.skipped("conflicting_specs")
                            reason="这款商品的参数标注互相冲突，已排除这款的全部读数。"
                            self.note("conflicting_specs",reason)
                        else:
                            advice=result["decision"]
                            if not best or (preference(advice),reference_rank(self.page_rows))>(
                                    preference(best["decision"]),reference_rank(best["page_rows"])):
                                best=result
                            if self.navigation:
                                self.navigation.record(advice,self.variant,has_specs=bool(result.get("rows")))
                            if (advice["status"]=="recommend" or not self.navigation and
                                    advice["recommended"] and advice["status"]!="revise"):
                                self.check()
                                return best
                            reason=self.variant+" · "+advice["summary"]
                if not self.alternatives or not self.results_pin or not can_visit():
                    break
                self.note("skip",reason+" 尝试查看原列表中其他商品。")
                current=self.wait("detail",link=self.product)
                if self.attached:
                    self.note("back","正在返回本次检索的商品列表。")
                try:
                    if not self.window.return_results(self.results_pin,current):
                        if self.navigation:
                            raise Hold("return_unconfirmed")
                        break
                except Hold as exc:
                    # Keep earlier independent observations as history only.
                    # No more input, no assessment, and no engineering proof.
                    if (not self.navigation or not best or
                            str(exc) not in ("edge_scope","return_unconfirmed")):
                        raise
                    self.check()
                    raise Hold("comparison_return_unconfirmed") from exc
                self._clear_detail()
                self.note("compare_next","已回到原搜索页，排除刚查看的商品后继续比较。")
        self.check()
        if budget_stop:
            self.note("end_comparison",VISIT_LIMIT)
            if not best and not unresolved and not conflict:
                raise Hold("review_limit")
        if best:
            return best
        if conflict:
            raise Hold("contradiction")
        if unresolved:
            raise Hold("unconfirmed")
        if self.grid_seen and not self.steps and hasattr(self.task,"_desktop_queries"):
            raise Hold("cards_unavailable")
        raise Hold("no_match")
