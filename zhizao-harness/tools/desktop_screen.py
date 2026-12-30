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


def _listing(node, site):
    """Chrome may expose the image, caption, price and sales as ONE link.

    A public aggregate like '100+人付款' is not a payment control. The
    exception is local to a canonical item link on the active results page.
    Keep every digit and run the ordinary privacy check on the rest.
    """
    if (node.role != 50005 or not node.product or v.canonical(node.product, site) != node.product
            or len(node.name) >= 480 or not re.search(r"[¥￥]\s*[0-9]", node.name)):
        return None
    name = re.sub(r"([0-9][千万亿]?\s*\+?\s*人)\s*付款", r"\1", v.clean(node.name))
    if not v.public(name, 360):
        return None
    caption = re.split(r"[¥￥]", name, 1)[0].strip()
    if not v.public(caption) or len(caption) < 6:
        return None
    return v.WrappedTitle(node, caption, node.box)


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
    if not rows or any(n.role == 50032 or "modal=true" in n.props.lower()
                       or n.role in (50003,50004) and "expanded=true" in n.props.lower() for n in rows):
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


def _capture(job, view, eligible):
    from PIL import ImageDraw, ImageFont
    area = _area(job, view)
    rows = view[2]
    listings = list(_visible_links(job, area, rows))
    captions = {card.target:card.name for card in listings}
    # Only the crop mask and the model see the public caption. Hit tests and
    # dispatch always use the original, unmodified native link.
    public_rows = [replace(n, name=captions[n]) if n in captions else n for n in rows]
    # Split labels may reveal a phone number only when read together.
    # Mask both the combined run and every piece that overlaps it.
    runs = [n for n in rows if n.role == 50020 and v.visible(area,n) and v.public(n.name)]
    public_rows.extend(n for n in _lines(runs) if isinstance(n, v.WrappedTitle) and review._sensitive(n))
    positions = _positions(job, area, public_rows, listings)
    options = [n for n in positions if eligible(n)]
    # Native pictures() rechecks the page and all overlapping elements around
    # the single capture. Mask before downsampling or sending anything.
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


def screen_scroll_targets(box, rows):
    """A wheel can rest on public text without making it a click target."""
    l, t, r, b = box
    for n in rows:
        if (n.role != 50020 or not v.visible(box, n) or not v.public(n.name)
                or n.box[2]-n.box[0] < 16 or n.box[3]-n.box[1] > 105):
            continue
        x, y = n.center
        if not (l+.10*(r-l) < x < l+.78*(r-l) and t+max(155, .32*(b-t)) < y < b-.07*(b-t)):
            continue
        if not any(m.contains(x, y) and (review._sensitive(m) or m.role in (50000, 50032, 50013))
                   for m in rows):
            yield n, n.center


def _scroll_target(job, view):
    for n, point in screen_scroll_targets(view[0], view[2]):
        if job.window.hit(n, point):
            return n, point
    return None


def _uncovered(rows, target, point):
    return not any(n != target and n.contains(*point) and
                   (n.role in (50000,50003,50004,50005,50013,50032) or review._sensitive(n))
                   for n in rows)


def screen_step(job, view, eligible):
    """Propose one action and re-observe before dispatch. Never replay input."""
    picture, positions, options, area = _capture(job, view, eligible)
    nav = job.navigation
    frame = nav.frame(job.query, positions)
    can_scroll = frame not in nav.scrolled and bool(_scroll_target(job, view))
    links = len({n.product for n in view[2] if n.product})
    job.note("observe_screen", f"模型正在看商品区。页面有 {links} 个不同商品的直达链接，当前画面有 {len(options)} 个可选位置。", count=len(options))
    action, index = nav.list_action(job, frame, options, (), picture, can_scroll=can_scroll, screen=True)
    live = job.window.observe()
    code = classify(live[1], live[2], job.site)
    if code != "results":
        raise Hold(code)
    if live[:2] != view[:2]:
        raise Hold("target_changed")
    if action == "blocked":
        raise Hold("screen_blocked")
    if action == "wait":
        # The expected outcome of waiting is a changed frame. Discard the
        # previous picture and never use its targets on the following turn.
        nav.commit(frame, action)
        job.note("wait_results", "模型判断画面尚未稳定，稍后再看，不重复提交搜索。")
        job.sleep(1.4)
        return action, None
    current, anchors, choices, fresh_area = _capture(job, live, eligible)
    selected = options[index-1] if action == "open" else None
    if (anchors != positions or choices != options or fresh_area != area
            or not _same_picture(picture, current, area, selected)):
        raise Hold("changes")
    nav.commit(frame, action)
    if action == "scroll":
        pair = _scroll_target(job, live)
        if not pair:
            raise Hold("obscured")
        job.note("browse_results", "模型决定留在当前列表，向下查看。")
        job.window.deliver(live, "scroll", target=pair[0], point=pair[1], dy=min(550, live[0][3]-live[0][1]))
        job.scrolled_view = live[:2]
        job.sleep(.8)
    elif action == "open":
        card = choices[index-1]
        target = v.title_target(card)
        x,y,r,b = card.box
        points = (((x+r)//2, y+(b-y)*j//10) for j in (5,4,6)) if target.product else v.title_points(card)
        point = next((p for p in points if target.contains(*p) and _uncovered(live[2],target,p)
                      and job.window.hit(target, p)), None)
        if not point:
            raise Hold("obscured")
        job.results_pin = job.window.pin_results(live)
        if not job.results_pin:
            raise Hold("edge_scope")
        job.alternatives = True
        job.seen_titles.add(v.plain(card.name))
        job.note("opening", f"模型想查看「{v.clean(card.name)[:65]}」，正在确认点击位置。", title=v.clean(card.name))
        try:
            job.window.deliver(live, "click", target=target, point=point)
        except Hold as exc:
            if str(exc) == "obscured":
                hint = getattr(job.window, "listing_refusal", "") or "悬停后原控件未命中"
                job.note("listing_refused", hint+"，未发出点击。")
            raise
        job.window.edge.expect("detail")
        job.note("listing_clicked", "已点击模型选中的商品，等待核对详情页。")
        return action, card
    elif action == "finish":
        if not nav.outcomes:
            raise Hold("cards_unavailable")
        job.note("end_comparison", "模型已结束本件比选，只保留核对过的结果。")
    elif action == "refine":
        job.note("change_search", "模型决定使用本行下一组已批准的检索词。")
    return action, None
