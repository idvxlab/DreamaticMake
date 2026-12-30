"""Visual fallback for a bound, public marketplace results document.

The model sees a masked viewport even without a recognized grid. Numbers
refer to native text targets, never coordinates, URLs or product evidence.
"""
from __future__ import annotations

import re
from dataclasses import replace

from desktop_native import Hold
from zhizao import m2_desktop_review as review, m2_desktop_views as v
from zhizao.m2_desktop_guard import classify


class UnsentListing(Hold):
    """The native guard refused a known link BEFORE the mouse button event."""
    def __init__(self, product):
        super().__init__("obscured")
        self.product = product


def _listing(node, site):
    """Chrome may expose the image, caption, price and sales as ONE link.

    A public aggregate like '100+人付款' is not a payment control. The
    exception is local to a canonical item link on the active results page.
    Keep every digit and run the ordinary privacy check on the rest.
    """
    if (node.role != 50005 or getattr(node,"browse_only",False) or not node.product
            or v.canonical(node.product, site) != node.product
            or len(node.name) >= 480 or not re.search(r"[¥￥]\s*[0-9]", node.name)):
        return None
    return _caption(node)


def _caption(node):
    name = re.sub(r"([0-9][千万亿]?\s*\+?\s*人)\s*付款", r"\1", v.clean(node.name))
    if not v.public(name, 360):
        return None
    caption = re.split(r"[¥￥]", name, 1)[0].strip()
    if not v.public(caption) or len(caption) < 6:
        return None
    return v.WrappedTitle(node, caption, node.box)


def _wheel_only(node,site):
    """Unnumbered public listing surfaces can receive a wheel but never a click."""
    if (site!="Taobao" or node.role!=50005 or node.product or not getattr(node,"browse_only",False)
            or len(node.name)>=480 or not re.search(r"[¥￥]\s*[0-9]",node.name)
            or not re.search(r"[0-9][千万亿]?\s*\+?\s*人\s*付款",node.name)):
        return None
    label=re.sub(r"^(?:加入)?对比\s*","",v.clean(node.name))
    label=re.sub(r"\s*(?:(?:搜|找|看)同款|找相似)\s*收藏(?:\s*不感兴趣关闭图标)?$","",label)
    return _caption(replace(node,name=label))


def _visible_links(job, area, rows):
    # A full tile may cross the edge of the safe viewport. Mark only the
    # visible intersection. Never move an action onto the hidden portion.
    for n in rows:
        card = _listing(n, job.site)
        if card is None:
            continue
        x, y, r, b = n.box
        cut = max(x, area[0]), max(y, area[1]), min(r, area[2]), min(b, area[3])
        if cut[2]-cut[0] >= 80 and cut[3]-cut[1] >= max(16, (b-y)*.55):
            yield replace(card, box=cut)


def listing_keys(box, rows, site):
    """Public card identities for the old/new list check, never evidence."""
    return frozenset(n.product for n in rows if n.product and v.inside(box,n) and _listing(n,site))


def link_after_hover(original, rows, point, site, reasons=None):
    """A hover can decorate the same product link with *other* actions.
    Only the inner product area is eligible, never those new controls.
    """
    def refuse(why):
        if reasons is not None:
            reasons.append(why)
        return None
    source = _listing(original, site)
    if not source:
        return refuse("原商品链接无法核对")
    x, y = point
    l, t, r, b = original.box
    if not (l+.18*(r-l) <= x <= r-.18*(r-l) and t+.25*(b-t) <= y <= t+.72*(b-t)):
        return refuse("鼠标落点靠近商品卡边缘")
    hits = [n for n in rows if n.role == 50005 and n.product == original.product and n.contains(x,y)]
    if len(hits) != 1:
        return refuse("悬停后落点没有唯一的同款商品直链")
    hot = hits[0]
    if (any(abs(a-c)>20 for a,c in zip(hot.box[:3], original.box[:3]))
            or not -48 <= hot.box[3]-b <= 115 or y >= hot.box[3]-16):
        return refuse("悬停后商品卡位置变化")
    # Store name and shipment badges below the price may collapse on hover.
    # Match the full caption and product ID. Never use this change as evidence.
    label = re.sub(r"^(?:加入)?对比\s*", "", v.clean(hot.name))
    label = re.sub(r"\s*(?:(?:搜|找|看)同款|找相似)\s*收藏(?:\s*不感兴趣关闭图标)?$", "", label)
    checked = _listing(replace(hot, name=label), site)
    if not checked or checked.name != source.name:
        return refuse("悬停后标题或操作提示变化")
    if any(n != hot and n.contains(x,y) and
           (n.role in (50000,50003,50004,50005,50013,50032) or review._sensitive(n)) for n in rows):
        return refuse("落点被其他控件覆盖")
    return hot


def _area(job, view):
    box, url, rows = view
    code = classify(url, rows, job.site)
    if code != "results":
        raise Hold(code)
    if not job.screen_enabled() or not v.matches_query(url, job.site, job.query):
        raise Hold("edge_scope")
    if not rows or _document_obstructed(rows):
        raise Hold("private")
    l, t, r, b = box
    w, h = r-l, b-t
    # Never include browser chrome, account header, search history or side rails.
    top = t + max(155, h//4)
    for n in rows:
        if n.role in (50003, 50004) and v.visible(box, n) and n.center[1] < t + h//2:
            top = max(top, n.box[3]+12)
    area = (l+w//20, top, r-w//12, b-h//30)
    if area[2]-area[0] < 300 or area[3]-area[1] < 120:
        raise Hold("private")
    return area


def _lines(texts):
    """Highlight spans can split a visible product title into short UIA runs."""
    for node in texts:
        if node.role != 50020:
            yield node
            continue
        x, y, r, b = node.box
        group = [node]
        while len(group) < 10:
            near = [m for m in texts if m.role == 50020 and m not in group
                    and -1 <= m.box[0]-r <= 3 and m.box[2] > r and m.box[2]-x <= 460
                    and abs(m.box[1]-y) <= 3 and abs(m.box[3]-b) <= 3]
            if len(near) != 1:
                break
            group.append(near[0])
            r = near[0].box[2]
        if len(group) == 1:
            yield node
        else:
            target = max(group, key=lambda m: m.box[2]-m.box[0])
            yield v.WrappedTitle(target, "".join(m.name for m in group),
                                 (x, min(m.box[1] for m in group), r, max(m.box[3] for m in group)))


def _positions(job, area, rows, listings):
    # No price, fixed column layout or specific component name is required.
    hidden = [n.box for n in rows if review._sensitive(n) or n.role in (50000, 50002, 50013)]
    other_links = [n.box for n in rows if n.role == 50005 and not n.product]
    texts = [n for n in rows if (n.role == 50020 or
             n.role == 50005 and n.product and v.canonical(n.product, job.site) == n.product)
             and v.visible(area, n) and v.public(n.name)
             and 10 <= n.box[3]-n.box[1] <= 98 and n.box[2]-n.box[0] <= 540
             and not any(v.overlap(n.box, h) for h in hidden+other_links)]
    found = []
    for n in [*listings, *sorted(_lines(texts), key=lambda n: (not n.product, -len(n.name)))]:
        if (len(v.clean(n.name)) < 6 or not v.public(n.name) or not (n.product or v.matches(n.name, job.query))
                or n.box[2]-n.box[0] < 48 or v.LOADING.search(n.name)
                or re.search(r"相关搜索|大家都在搜|搜索建议|去店铺|进店|广告|举报|反馈|找相似", n.name)
                or any(v.overlap(n.box, h) for h in hidden)
                or any(v.overlap(n.box, c.box) or v.plain(n.name) == v.plain(c.name) for c in found)):
            continue
        found.append(n)
    return sorted(found, key=lambda n: (n.box[1], n.box[0]))[:24]


def _inventory(job,area,rows):
    listings = list(_visible_links(job, area, rows))
    captions = {card.target:card.name for card in listings}
    for n in rows:
        if (surface:=_wheel_only(n,job.site)):
            captions[n]=surface.name
    # Only the crop mask and the model see the public caption. Hit tests and
    # dispatch always use the original, unmodified native link.
    public_rows = [replace(n, name=captions[n]) if n in captions else n for n in rows]
    # Split labels may reveal a phone number only when read together.
    # Mask both the combined run and every piece that overlaps it.
    runs = [n for n in rows if n.role == 50020 and v.visible(area,n) and v.public(n.name)]
    public_rows.extend(n for n in _lines(runs) if isinstance(n, v.WrappedTitle) and review._sensitive(n))
    positions = _positions(job, area, public_rows, listings)
    return public_rows,positions


def _capture(job, view, eligible):
    from PIL import ImageDraw, ImageFont
    area = _area(job, view)
    public_rows,positions = _inventory(job,area,view[2])
    options = [n for n in positions if eligible(n)]
    # Native pictures() rechecks the page and all overlapping elements around
    # the single capture. Mask before downsampling or sending anything.
    if callable(getattr(type(job.window),"listing_preview",None)):
        # This image is never SKU evidence. Unrelated animation/price
        # changes may occur, but every numbered position, action boundary
        # and its caption must remain pinned on both sides of the capture.
        def targets(nodes):
            return [(n.name,n.box,n.product,v.title_target(n).box,v.title_target(n).role) for n in nodes]
        def verify(current):
            if current[:2]!=view[:2] or _area(job,current)!=area:
                raise Hold("target_changed")
            masks,stable=_inventory(job,area,current[2])
            if targets(positions)!=targets(stable):
                raise Hold("changes")
            public_rows.extend(n for n in masks if review._sensitive(n))
        image=job.window.listing_preview(area,verify)
        picture=review.mask_public_picture(image,area,public_rows)
    else:
        picture = review.public_picture(job.window, area, public_rows)
    draw = ImageDraw.Draw(picture)
    sx = picture.width/(area[2]-area[0])
    sy = picture.height/(area[3]-area[1])
    font = ImageFont.load_default()
    for i, node in enumerate(options, 1):
        x = max(0, int((node.box[0]-area[0])*sx))
        offset = 3 if node.box[3]-node.box[1]>100 else -16
        y = max(0, int((node.box[1]-area[1])*sy)+offset)
        draw.rectangle((x, y, x+20, y+15), fill="#104bcc")
        draw.text((x+3, y+1), str(i), font=font, fill="white")
    return picture, positions, options, area


def _same_picture(first, second, area, card):
    if first.size != second.size:
        return False
    if card is None or not card.product:
        return first.tobytes() == second.tobytes()
    # A different product may run a video. Only a canonical, unchanged
    # destination with unchanged native caption/geometry can be scoped locally.
    sx = first.width/(area[2]-area[0])
    sy = first.height/(area[3]-area[1])
    x,y,r,b = card.box
    crop = (int((x-area[0])*sx), int((y-area[1])*sy),
            int((r-area[0])*sx), int((b-area[1])*sy))
    return first.crop(crop).tobytes() == second.crop(crop).tobytes()


def _document_obstructed(rows):
    return any(n.role == 50032 or "modal=true" in n.props.lower()
               or n.role in (50003,50004) and "expanded=true" in n.props.lower() for n in rows)


def screen_scroll_targets(box, rows, site=None):
    """Prefer static text, then verified item tiles. No bare page coordinates."""
    if _document_obstructed(rows):
        return
    l, t, r, b = box
    tiles = []
    for n in rows:
        if n.role not in (50005, 50020):
            continue
        x, y = n.center
        if not (l+.10*(r-l) < x < l+.78*(r-l) and t+max(155, .32*(b-t)) < y < b-.07*(b-t)):
            continue
        if n.role == 50005:
            if (site in ("Taobao", "JD") and n.box[2]-n.box[0] >= 80 and n.box[3]-n.box[1] >= 90
                    and (_listing(n, site) or _wheel_only(n,site)) and _uncovered(rows,n,n.center)):
                tiles.append((n,n.center))
        elif (v.visible(box,n) and v.public(n.name) and n.box[2]-n.box[0] >= 16
              and n.box[3]-n.box[1] <= 105 and _uncovered(rows,n,n.center)):
            yield n, n.center
    yield from sorted(tiles,key=lambda p:(not p[0].product,abs(p[1][0]-(l+r)//2)))


def verified_screen_scroll(box, before_rows, after_rows, target, point, site):
    """Rebind a wheel hit only on the original product, including after hover."""
    if (not target or target.role != 50005
            or (target,point) not in screen_scroll_targets(box, before_rows, site)
            or _document_obstructed(after_rows)):
        return None
    if not target.product:
        original=_wheel_only(target,site)
        hits=[n for n in after_rows if n.role==50005 and n.contains(*point)]
        if len(hits)!=1 or not original:
            return None
        hot=hits[0]
        shown=_wheel_only(hot,site)
        if (not shown or shown.name!=original.name or hot.box[:3]!=target.box[:3]
                or not -48<=hot.box[3]-target.box[3]<=115):
            return None
    else:
        hot = link_after_hover(target, after_rows, point, site)
    if not hot or hot.focused != target.focused or not _uncovered(after_rows, hot, point):
        return None
    return hot


def _scroll_target(job, view):
    for n, point in screen_scroll_targets(view[0], view[2], job.site):
        if job.window.hit(n, point):
            return n, point
    return None


def _uncovered(rows, target, point):
    return not any(n != target and n.contains(*point) and
                   (n.role in (50000,50002,50003,50004,50005,50013,50032) or review._sensitive(n))
                   for n in rows)


def screen_step(job, view, eligible):
    """Propose one action and re-observe before dispatch. Never replay input."""
    job.require_visit_budget(list_calls=1)
    picture, positions, options, area = _capture(job, view, eligible)
    if not options:
        job.require_visit_budget(list_calls=2)
    nav = job.navigation
    surfaces=[c for n in view[2] if v.inside(area,n) and (c:=_wheel_only(n,job.site))]
    frame = nav.frame(job.query, positions or surfaces)
    pair = None if frame in nav.scrolled else _scroll_target(job, view)
    links = len({n.product for n in view[2] if n.product})
    job.note("observe_screen", f"模型正在看商品区。页面有 {links} 个不同商品的直达链接，当前画面有 {len(options)} 个可选位置。", count=len(options))
    action, index = nav.list_action(job, frame, options, (), picture, can_scroll=bool(pair),
                                    screen=True,scroll_only=len(surfaces))
    live = job.window.observe()
    code = classify(live[1], live[2], job.site)
    if code != "results":
        raise Hold(code)
    if live[:2] != view[:2]:
        raise Hold("target_changed")
    if action == "blocked":
        raise Hold("screen_blocked")
    if action in ("wait","scroll","refine"):
        job.require_visit_budget(list_calls=1)
    if action == "wait":
        # The expected outcome of waiting is a changed frame. Discard the
        # previous picture and never use its targets on the following turn.
        nav.commit(frame, action)
        job.note("wait_results", "模型判断画面尚未稳定，稍后再看，不重复提交搜索。")
        job.sleep(1.4)
        return action, None
    if action=="scroll":
        # This request does not act on a numbered choice. Recheck the
        # viewport, the actual anchor and all blockers, without requiring
        # every unrelated ad or price to stay fixed during a second capture.
        if _area(job,live)!=area or not pair or pair not in screen_scroll_targets(live[0],live[2],job.site):
            raise Hold("changes")
        if not job.window.hit(*pair):
            raise Hold("obscured")
        job.note("browse_results", "模型决定留在当前列表，向下查看。")
        job.window.deliver(live, "scroll", target=pair[0], point=pair[1], dy=min(550, live[0][3]-live[0][1]))
        nav.commit(frame, action)
        job.scrolled_view = live[:2]
        job.sleep(.8)
        return action,None
    current, anchors, choices, fresh_area = _capture(job, live, eligible)
    selected = options[index-1] if action == "open" else None
    if fresh_area != area:
        raise Hold("changes")
    if selected and selected.product:
        # A non-selected card can change its price or image while the model
        # looks. Still require this exact numbered target and its pixels.
        if (len(choices) < index or choices[index-1] != selected
                or not _same_picture(picture, current, area, selected)):
            raise Hold("changes")
    else:
        if anchors != positions or choices != options:
            raise Hold("changes")
        need_pixels = action == "open" or not anchors
        if need_pixels and not _same_picture(picture, current, area, selected):
            raise Hold("changes")
    if action == "open":
        card = choices[index-1]
        target = v.title_target(card)
        x,y,r,b = card.box
        points = (((x+r)//2, y+(b-y)*j//10) for j in (5,4,6)) if target.product else v.title_points(card)
        point = next((p for p in points if target.contains(*p) and _uncovered(live[2],target,p)
                      and job.window.hit(target, p)), None)
        if not point:
            raise Hold("obscured")
        job.require_visit_budget(list_calls=0)
        job.results_pin = job.window.pin_results(live)
        if not job.results_pin:
            raise Hold("edge_scope")
        job.alternatives = True
        job.note("opening", f"模型想查看「{v.clean(card.name)[:65]}」，正在确认点击位置。", title=v.clean(card.name))
        try:
            job.window.deliver(live, "click", target=target, point=point)
        except Hold as exc:
            if str(exc) == "obscured":
                reason = getattr(job.window, "listing_refusal", "")
                job.note("listing_refused", (reason or "悬停后原控件未命中")+"，未发出点击。")
                # A positively identified pre-dispatch refusal differs from
                # an uncertain click outcome. No generic exception is retried.
                if (reason and card.product and len(choices)>1
                        and v.canonical(card.product,job.site)==card.product):
                    raise UnsentListing(card.product) from None
            raise
        job.window.edge.expect("detail")
        job.seen_titles.add(v.plain(card.name))
        nav.commit(frame, action)
        job.note("listing_clicked", "已点击模型选中的商品，等待核对详情页。")
        return action, card
    elif action == "finish":
        if not nav.outcomes:
            raise Hold("cards_unavailable")
        nav.commit(frame, action)
        job.note("end_comparison", "模型已结束本件比选，只保留核对过的结果。")
    elif action == "refine":
        nav.commit(frame, action)
        job.note("change_search", "模型决定使用本行下一组已批准的检索词。")
    return action, None
