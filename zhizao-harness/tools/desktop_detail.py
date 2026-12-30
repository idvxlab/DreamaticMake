"""Look for SKU controls on a previously matched item, never infer a SKU.

The visual policy can move the viewport or reveal an explicitly labelled
group. The normal chooser, status readback and evidence checks stay in charge.
"""
from __future__ import annotations

from dataclasses import replace
import re

from desktop_native import Hold
from zhizao import m2_desktop_review as review, m2_desktop_views as v
from zhizao.m2_desktop_guard import classify


_EXPAND = re.compile(r"(?:展开|查看更多|显示全部|展开全部)(?:商品)?(?:规格|款式|型号|颜色分类|选项)")
_PRIVATE_LINE = re.compile(r"收货|送至|配送|地址|联系人|电话|手机号|账号|账户|个人信息|登录|定位|所在地区|订单")


def _inspect(job, view, previous=None):
    box, url, rows = view
    status = classify(url, rows, job.site)
    if status != "detail":
        raise Hold(status)
    if not job.product or v.canonical(url, job.site) != job.product:
        raise Hold("target_changed")
    if previous is not None and v.sku_identity(previous[1]) != v.sku_identity(url):
        raise Hold("different_variant")
    if previous is not None and previous[:2] != view[:2]:
        raise Hold("target_changed")
    if not rows or any(n.role == 50032 or "modal=true" in n.props.lower() or
                       n.role in (50003,50004) and "expanded=true" in n.props.lower() for n in rows):
        raise Hold("private")
    original = job.header
    card = getattr(job, "bound_card", None)
    if card is not None and not v.recipient(box, rows, card, url, job.site):
        raise Hold("unconfirmed")
    heads = [n for n in rows if (n.role,n.name,n.product) ==
             (original.role,original.name,original.product) and v.visible(box,n)]
    if len(heads) != 1 or not v.public(heads[0].name) or not v.public(job.title):
        raise Hold("unconfirmed")
    return heads[0]


def _area(box, header):
    l,t,r,b = box
    width,height = r-l,b-t
    left = max(l+width//15, header.box[0]-24)
    right = min(r-width//14, max(header.box[2]+30,left+420))
    top = max(t+max(85,height//7),header.box[1])
    bottom = min(b-max(55,height//15),header.box[3]+680)
    if right-left < 200 or bottom-top < 100:
        raise Hold("private")
    return left,top,right,bottom


def _controls(view,header):
    box, _, rows = view
    area = _area(box, header)
    # Cover the entire address row, including adjacent values that carry
    # no personal label. Never send a full window, header bar or payment bar.
    masks = list(rows)
    for n in rows:
        if n.box[3]<=area[1] or n.box[1]>=area[3]:
            continue
        if n.role in (50003,50004) or _PRIVATE_LINE.search(v.plain(n.name)):
            masks.append(replace(n, name="地址", box=(area[0],n.box[1]-10,area[2],n.box[3]+12)))
    safe = [n for n in rows if v.visible(area,n) and not n.product and v.public(n.name,100)
            and not any(review._sensitive(m) and v.overlap(n.box,m.box) for m in masks)
            and not any(m.role == 50005 and v.overlap(n.box,m.box) for m in rows)]
    expand = [n for n in safe if n.role == 50000 and n.box[1] >= header.box[3]
              and _EXPAND.fullmatch(v.clean(n.name)) and "disabled=true" not in n.props.lower()]
    more = expand[0] if len(expand)==1 else None
    # A wheel may rest on public, inert text only. No arbitrary model point.
    texts = [n for n in safe if n.role==50020 and n.box[2]-n.box[0] >= 28
             and not any(m.contains(*n.center) and m.role in (50000,50002,50003,50004,50005,50013)
                         for m in rows)]
    # Prefer a stable title to a price ticker that may change on hover.
    texts.sort(key=lambda n:(not v._SKU_LABEL.fullmatch(v.plain(n.name)),n!=header,
                             bool(re.search(r"[:：¥￥]|倒计时|限时",n.name))))
    return area,masks,more,texts


def _capture(job,view,header):
    area,masks,more,texts=_controls(view,header)
    picture=review.public_picture(job.window,area,masks)
    if more and not job.window.hit(more,more.center):
        more=None
    return picture,more,texts


def _scroll_still_visible(before, after, box, header, anchor):
    """Ignore a changing ad only for wheel input over the same inert text."""
    if not anchor or before.size != after.size or before.mode != after.mode:
        return False
    area = _area(box,header)
    if not v.visible(area,anchor):
        return False
    w,h = before.size
    def local(rect):
        x,y,r,b = rect
        sx,sy = w/(area[2]-area[0]),h/(area[3]-area[1])
        return (max(0,int((x-area[0])*sx)-12),max(0,int((y-area[1])*sy)-12),
                min(w,int((r-area[0])*sx)+12),min(h,int((b-area[1])*sy)+12))
    for rect in (anchor.box,header.box):
        crop=local(rect)
        if crop[2]<=crop[0] or crop[3]<=crop[1] or before.crop(crop)!=after.crop(crop):
            return False
    return True


def find_options(job,ready=None):
    """Return a fresh view with native options or fail closed without a choice."""
    if (not job.attached or not job.navigation or not job.product or not job.header
            or job.site not in ("Taobao","JD") or job.switched or job.variant):
        raise Hold("unconfirmed")
    view = job.wait("detail",link=job.product,max_ready=4,prompt="unconfirmed")
    def visible(frame,head):
        return ready(frame) if ready is not None else v.choices(frame[0],frame[2],head)
    scrolls = waits = 0
    expanded = False
    previous = "initial"
    last_nodes = None
    for _ in range(4):
        job.check()
        header = _inspect(job,view)
        if visible(view,header):
            job.header = header
            return view
        if not job.enough_for_visit():
            break
        from desktop_visible_choice import viewport, inspect_visible
        reasons=[]
        panel=viewport(job,view,header,reasons=reasons)
        if panel:
            _,_,more,wheel=_controls(view,header)
            wheel=[n for n in wheel if n in panel[1] or n==panel[0]]
        else:
            picture,more,wheel=_capture(job,view,header)
        allowed = ["return","blocked"]
        # A second wait is useful only when the layout actually moved or
        # the site still shows a loader. Do not loop on static layouts.
        nodes=tuple((n.role,n.box) for n in view[2] if v.visible(_area(view[0],header),n))
        changed=last_nodes is None or nodes!=last_nodes
        last_nodes=nodes
        if waits < 2 and (waits==0 or changed or any(v.LOADING.search(n.name) for n in view[2])):
            allowed.append("wait")
        if not panel and more and not expanded:
            allowed.append("expand")
        if scrolls < 2 and any(job.window.hit(n,n.center) for n in wheel):
            allowed.append("scroll")
        available="、".join(label for key,label in (("wait","等待"),("expand","展开"),("scroll","下滚"),
                           ("return","返回")) if key in allowed)
        region=_area(view[0],header)
        labels=sum(n.role==50020 and v.visible(region,n) and
                   bool(v._SKU_LABEL.fullmatch(v.plain(n.name))) for n in view[2])
        quantity=any(n.role==50020 and v.visible(region,n) and
                     v._QUANTITY.fullmatch(re.sub(r"\s+","",v.plain(n.name))) for n in view[2])
        hint=f"{reasons[0]}。" if reasons and reasons[0] else ""
        job.note("observe_options",f"模型正在查看商品的公开款式区，可{available}。"
                 f"可见 {labels} 处规格标签，{'已' if quantity else '未'}看到数量栏。{hint}")
        data = dict(job.goal,product=job.title,allowed=allowed,waits=waits,scrolls=scrolls,
                    previous=previous,layout_changed=changed,visible_labels=labels,quantity_visible=quantity,
                    expand_label=more.name if "expand" in allowed else "",restriction=hint)
        if panel:
            outcome=inspect_visible(job,view,header,panel,data)
            if job.variant:
                return outcome
            answer={"action":outcome}
        else:
            answer = job.ask("navigate_options",data,picture)
        live = job.window.observe()
        current = _inspect(job,live,view)
        if not isinstance(answer,dict) or set(answer)!={"action"} or answer["action"] not in allowed:
            raise Hold("unconfirmed")
        action = answer["action"]
        if action == "blocked":
            raise Hold("screen_blocked")
        if action == "return":
            job.note("variant_check","模型判断本屏没有值得继续核对的款式，决定返回。")
            raise Hold("unconfirmed")
        if visible(live,current):
            job.header = current
            return live
        if action == "wait":
            waits += 1
            previous = "waited"
            job.note("wait_options","留在同一商品等待款式加载，稍后复查。")
            job.sleep(1.4)
        else:
            if panel:
                # The option decision was made on a verified group crop;
                # find the wheel anchor there, never on a nearby button.
                new_panel=viewport(job,live,current)
                if new_panel!=panel:
                    previous="changed_without_input"
                    view=live
                    continue
                _,_,button,points=_controls(live,current)
                points=[n for n in points if n in panel[1] or n==panel[0]]
            else:
                fresh, button, points = _capture(job,live,current)
            # The model requests a wheel movement, not a specific screen
            # point. Find an unchanged, public target in BOTH observations.
            # Animated sale text must not displace another stable anchor.
            anchor=None
            if action=="scroll" and current==header:
                anchor=next((n for n in points if n in wheel
                             and (panel or fresh==picture or _scroll_still_visible(picture,fresh,live[0],current,n))
                             and job.window.hit(n,n.center)),None)
            if (current!=header or more!=button or (action=="scroll" and not anchor)
                    or (action=="expand" and fresh!=picture)):
                change=("标题" if current!=header else "展开按钮" if more!=button else
                        "滚动位置" if action=="scroll" else "局部画面")
                job.note("reobserve_options",f"款式区的{change}已变化，放弃上次操作，重新观察。")
                previous = "changed_without_input"
                view = live
                continue
            if action == "expand":
                expanded = True
                previous = "expanded"
                job.note("expand_options","展开本商品的规格列表，未选择任何款式。")
                job.window.deliver(live,"click",target=button,point=button.center)
            else:
                scrolls += 1
                previous = "scrolled"
                job.note("browse_options","在原商品区域向下查看款式。")
                def verify_wheel(frame):
                    head=_inspect(job,frame,live)
                    return head==current and anchor in _controls(frame,head)[3]
                job.window.deliver(live,"scroll",target=anchor,point=anchor.center,dy=110,
                                   verify_wheel=verify_wheel)
            job.sleep(.8)
        view = job.wait("detail",link=job.product,max_ready=4,prompt="unconfirmed")
        current = _inspect(job,view,live)
        if visible(view,current):
            job.header = current
            return view
    job.note("variant_check","未找到可以核对的款式控件，不采用默认款式或标题参数。")
    raise Hold("unconfirmed")
