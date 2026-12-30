"""Inspect a grounded SKU on a long or clipped page, without inferring hidden options."""
from __future__ import annotations

import re

from desktop_native import Hold
from desktop_detail import _inspect, _controls
from zhizao import m2_desktop_views as v, m2_desktop_review as review


def viewport(job,view,header,*,reasons=None):
    """Return the public group title, visible text anchors and one bounded crop."""
    def reject(reason):
        if reasons is not None:
            reasons.append(reason)
        return None
    if (job.site!="Taobao" or not getattr(job,"bound_card",None) or not job.attached
            or not job.navigation or not job.product or job.variant):
        return None
    from desktop_visible_options import diagnose, group_label, points
    box,url,rows=view
    if v.canonical(url,job.site)!=job.product or v.recipient(box,rows,job.bound_card,url,job.site)!=header:
        return reject("商品标题与原候选未能对应")
    label=group_label(box,rows,header)
    if not label:
        return reject(diagnose(box,rows,header)) if reasons is not None else None
    area,masks,_,_=_controls(view,header)
    if not v.visible(area,label):
        return reject("规格标签超出当前公开区域")
    hidden=[n.box for n in masks if review._sensitive(n) or n.role in (50000,50002,50003,50004,50005,50013)]
    def clear(node):
        return v.visible(area,node) and not any(v.overlap(node.box,b) for b in hidden)
    if not clear(label):
        return reject("规格标签与遮挡区重叠")
    targets=points(box,rows,header)
    if not targets:
        return reject(diagnose(box,rows,header)) if reasons is not None else None
    items=tuple(n for n in targets if clear(n))
    if not items:
        return reject("款式文字超出公开区域或被遮挡")
    if len(items)>24:
        return reject("同屏款式过多，无法逐项定位")
    members=(label,*items)
    crop=(max(area[0],min(n.box[0] for n in members)-20),
          max(area[1],min(n.box[1] for n in members)-14),
          min(area[2],max(n.box[2] for n in members)+46),
          min(area[3],max(n.box[3] for n in members)+16))
    if (crop[2]-crop[0]<110 or crop[3]-crop[1]<26 or
            any(v.overlap(crop,b) for b in hidden)):
        return reject("款式截图过小或覆盖其他控件")
    return label,items,crop


def _value(s):
    return v.clean(s) if isinstance(s,str) else ""


def _sku(url):
    ids=v.option_ids(url)
    if len(ids)==1 and re.fullmatch("[0-9]{1,20}",ids[0],re.ASCII):
        return ids[0]
    return ""


def _same(job,source,layout,picture):
    live=job.window.observe()
    head=_inspect(job,live)
    if (not job.switched and job.window.loading_product==job.product and live[0]==source[0]
            and not v.option_ids(source[1]) and _sku(live[1])):
        from desktop_edge import same_taobao_item
        if same_taobao_item(source[1],live[1],allow_default_sku=True):
            raise Hold("recheck_default")
    if (live[:2]!=source[:2] or viewport(job,live,head)!=layout
            or job.window.picture(layout[2])!=picture):
        job.note("choice_view_changed","核对期间商品地址、款式位置或局部画面发生变化，未采用旧判断。")
        raise Hold("changes")
    return live


def inspect_visible(job,view,head,layout,data):
    """Propose one local action. A visible name never establishes engineering specs."""
    label,items,crop=layout
    names=[v.clean(n.name) for n in items]
    allowed=[*data["allowed"],"inspect"]
    picture=job.window.picture(crop)
    job.note("visible_options",f"当前能核对 {len(items)} 个可见款式，正在对照画面和本件要求。",count=len(items))
    answer=job.ask("inspect_visible_options",dict(data,allowed=allowed,group=v.clean(label.name),options=names),picture)
    live=_same(job,view,layout,picture)
    if (not isinstance(answer,dict) or set(answer)!={"action","index","state","label"}
            or answer.get("action") not in allowed or type(answer.get("index"))!=int):
        raise Hold("unconfirmed")
    action=answer["action"]
    if action=="blocked":
        raise Hold("screen_blocked")
    if action!="inspect":
        if answer["index"] or answer["state"]!="unknown" or answer["label"]!="":
            raise Hold("unconfirmed")
        return action
    index=answer["index"]
    if not 1<=index<=len(items) or answer["state"] not in ("selected","available"):
        raise Hold("unconfirmed")
    node=items[index-1]
    chosen=names[index-1]
    if (not v.public(chosen,115) or v.BAD_VARIANT.search(chosen) or _value(answer["label"])!=chosen
            or names.count(chosen)!=1):
        job.note("variant_check","模型指认的完整款名与屏幕文字无法一一对应，没有点击。")
        raise Hold("unconfirmed")
    if not job.window.hit(node,node.center):
        job.note("variant_check","款名可见，但鼠标位置没有命中同一控件，没有点击。")
        raise Hold("unconfirmed")
    old=_sku(live[1])
    if not old and (v.option_ids(live[1]) or answer["state"]=="selected"):
        job.note("variant_check","无法核对当前款式编号，未把高亮当成已确认的款式。")
        raise Hold("unconfirmed")
    job.window.loading_product=""
    if answer["state"]=="available":
        def bound(frame):
            current=_inspect(job,frame,live)
            return current==head and viewport(job,frame,current)==layout
        job.note("switch","模型选中了一个可见规格，正核对点击位置及切换后的商品编号。",variant=chosen)
        job.window.deliver(live,"click",target=node,point=node.center,verify_group=bound)
        job.switched=True
        job.window.edge.expect("variant")
        job.sleep(.8)
        last=None
        def settled(frame):
            nonlocal last
            sku=_sku(frame[1])
            if (not sku or sku==old or v.canonical(frame[1],job.site)!=job.product
                    or any(v.LOADING.search(n.name) for n in frame[2])):
                last=None
                return False
            current=v.recipient(frame[0],frame[2],job.bound_card,frame[1],job.site)
            refreshed=current and viewport(job,frame,current)
            if (not refreshed or v.clean(refreshed[0].name)!=v.clean(label.name)
                    or [v.clean(n.name) for n in refreshed[1]]!=names):
                last=None
                return False
            key=(frame[:2],refreshed)
            prior=last
            last=key
            return prior==key
        live=job.wait("detail",settled,link=job.product,max_ready=14,prompt="different_variant")
        head=_inspect(job,live)
        layout=viewport(job,live,head)
        if not layout:
            raise Hold("unconfirmed")
        picture=job.window.picture(layout[2])
    # No target, previous answer, suggested text or item ID in the second call.
    job.note("choice_reread","独立读回这一屏选中的完整款名、分组和选中标记。")
    read=job.ask("read_visible_option",{},picture)
    live=_same(job,live,layout,picture)
    if (not isinstance(read,dict) or set(read)!={"group","label","marker"}
            or read["marker"] not in ("check","fill","border")
            or _value(read["label"])!=chosen or _value(read["group"]).rstrip("：:")!=v.clean(label.name).rstrip("：:")
            or not _sku(live[1])):
        job.note("variant_check","未能独立读回同一款式及选中标记，放弃该次读数。")
        raise Hold("unconfirmed")
    if job.switched:
        job.window.record_page(live)
    job.header=head
    job.visible_subset=True
    job.sku_key=v.sku_identity(live[1])
    job.variant=chosen
    job.variants=names
    job.note("selected",f"已按规格编号和画面核对「{chosen}」。仅核对当前可见选项，接下来查同款参数。",
             title=job.title,variant=chosen,url=job.product)
    return live
