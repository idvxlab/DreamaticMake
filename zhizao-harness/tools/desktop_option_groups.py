"""Observe bounded groups of visible SKU text. No browser or input actions."""
from __future__ import annotations

import re

from zhizao import m2_desktop_views as v


_LABEL = re.compile(r"(?:选择)?(?:产品型号|规格分类|颜色型号|内存容量|容量|长度|大小|配置|包装规格|材质|电压|功率):?")
_DELIVERY = re.compile(r"发货|配送|运费|快递|邮费|送至|送达|收货")
_STATE = re.compile(r"(?:pressed|checked|selected|expanded|modal|readonly)\s*=",re.I)
_ACTION = re.compile(r"运送|快递|包裹|支持退|保价|立减|补贴|承诺|预估|到手|退货|换货|售卖|"
                     r"抢券|交易|财付|余额|收款|月付|银行卡|费率|贷款|订金|拍下|代付|地址|手机号|"
                     r"店家|商家|咨询|退订|退款|运险|收藏|可选|折起|切换|输入|登录|验证|https?")


def _key(n):
    return re.sub(r"\s+","",v.plain(n.name))


def _label(s):
    return v._SKU_LABEL.fullmatch(s) or _LABEL.fullmatch(s)


def _static_props(n):
    # Chromium also marks non-editable document text as readonly. It says
    # nothing about whether a chip containing that text is disabled. Only
    # strip the inert pair observed on Chromium static text. A standalone
    # disclosure state or an expanded control is never a text target.
    if n.role!=50020:
        return n.props
    fields=[p.strip() for p in n.props.split(";") if p.strip()]
    if not any(re.fullmatch(r"readonly\s*=\s*true",p,re.I) for p in fields):
        return n.props
    return ";".join(p for p in fields if not re.fullmatch(
        r"readonly\s*=\s*true|expanded\s*=\s*false",p,re.I))


def _plain(box,n):
    l,t,r,b=n.box
    return (n.role==50020 and not n.product and not n.focused and v.visible(box,n)
            and v.public(n.name,115) and not v._DISABLED.search(n.props)
            and not _STATE.search(_static_props(n)) and 5<=r-l<=660 and 11<=b-t<=54)


def _option(box,n):
    s=_key(n)
    return (_plain(box,n) and not _label(s) and not v._QUANTITY.fullmatch(s)
            and (re.search(r"[a-z一-鿿]",s) or re.fullmatch("[0-9]{1,6}",s))
            and not v._NOT_OPTION.search(s) and not _ACTION.search(s)
            and not v.BAD_VARIANT.search(s) and not v.LOADING.search(s)
            and not v.MORE.fullmatch(s) and s not in v.DETAIL+v.NEIGHBOR)


def _wrapper(n,children):
    # Native snapshots normally omit empty groups. A structural wrapper may
    # contain full cells, but cannot clip a cell or carry its own interaction.
    if n.role!=50026 or n.name.strip() or n.props.strip() or n.product or n.focused:
        return False
    enclosed=[m for m in children if v.overlap(n.box,m.box)]
    return bool(enclosed) and all(v.visible(n.box,m) for m in enclosed)


def _layout(label,items):
    """Only regular right-hand chips or regular rows under a left-aligned label."""
    lines=[]
    for n in sorted(items,key=lambda m:m.center[1]):
        if not lines or n.center[1]-lines[-1][0].center[1]>5:
            lines.append([])
        lines[-1].append(n)
    for line in lines:
        line.sort(key=lambda m:m.box[0])
    first=lines[0][0]
    x,_,r,b=label.box
    left,top,_,bottom=first.box
    side=abs(first.center[1]-label.center[1])<=8 and 10<=left-r<=170
    below=abs(left-x)<=24 and 12<=top-b<=55
    if not (side or below):
        return None
    previous=None
    for line in lines:
        if abs(line[0].box[0]-left)>10:
            return None
        if previous is not None and not 14<=min(n.box[1] for n in line)-previous<=72:
            return None
        previous=max(n.box[3] for n in line)
        for i,n in enumerate(line):
            l,t,_,base=n.box
            if abs((base-t)-(bottom-top))>6 or i and not 18<=l-line[i-1].box[2]<=132:
                return None
    return side,tuple(n for line in lines for n in line)


def _bounds(nodes):
    return (min(n.box[0] for n in nodes),min(n.box[1] for n in nodes),
            max(n.box[2] for n in nodes),max(n.box[3] for n in nodes))


def _crop(box,rows,members,bounds,above,below):
    """Preserve a visible border on all sides, including on a single option."""
    l,t,r,b=bounds
    left,right=max(box[0],l-16),min(box[2],r+19)
    top,bottom=max(box[1],t-13,above),min(box[3],b+13,below)
    own={id(n) for n in members}
    for n in rows:
        if id(n) in own or not v.overlap((left,top,right,bottom),n.box) or _wrapper(n,members):
            continue
        # A tall quantity stepper can start above the quantity label. Only
        # discard spare padding. Never cut through a label, option or border.
        if n.box[3]<=t:
            top=max(top,n.box[3]+1)
        elif n.box[1]>=b:
            bottom=min(bottom,n.box[1]-1)
        else:
            return None
    if min(l-left,t-top,bottom-b)<7 or right-r<10 or right-left>1024 or bottom-top>760:
        return None
    return left,top,right,bottom


def _unread_leading_row(rows,first,split):
    """Reject a preceding aligned selector even if we don't know its label."""
    for label in rows:
        if (label.role!=50020 or abs(label.box[0]-first.box[0])>26 or
                not split<=label.box[1]<first.box[1] or label.box[3]>first.box[1]
                or first.box[1]-label.box[3]>98):
            continue
        if any(n is not label and n.role in (50000,50002,50006,50007,50011,50013,50020)
               and abs(n.center[1]-label.center[1])<=8 and 8<=n.box[0]-label.box[2]<=170
               for n in rows):
            return True
    return False


def requires_group_review(rows,header):
    """Incomplete mixed groups must not fall back to just their native toggles."""
    if not header:
        return False
    column=[n for n in rows if n.role==50020 and n.box[1]>=header.box[3]
            and -40<=n.box[0]-header.box[0]<=135]
    end=min((n.box[1] for n in column if v._QUANTITY.fullmatch(_key(n))),default=float("inf"))
    split=max((n.box[3] for n in column if n.box[3]<end and _DELIVERY.search(_key(n))),
              default=header.box[3])
    active=[n for n in column if split<=n.box[1]<end and _label(_key(n))]
    if len(active)!=1:
        return bool(active)
    return _unread_leading_row(rows,active[0],split)


def groups(box,rows,header,*,allow_single=False):
    """Return (label node, text nodes, crop box) per group, or () on ambiguity.

    Require all groups beneath a bound product heading, above one quantity
    control and in a single aligned column. A shipping block can separate
    product attributes above from the actual selectors. No selection state
    is inferred, even if a group contains only one possible value.
    """
    rows=tuple(rows)
    if (not header or not v.visible(box,header) or not v.public(header.name,220)
            or rows.count(header)!=1 or any(n.role==50032 or "modal=true" in n.props.lower() for n in rows)):
        return ()
    left=header.box[0]
    column=[n for n in rows if n.role==50020 and n.box[1]>=header.box[3]
            and -40<=n.box[0]-left<=135]
    ends=[n for n in column if v._QUANTITY.fullmatch(_key(n))]
    if len(ends)!=1 or not _plain(box,ends[0]):
        return ()
    end=ends[0]
    x=end.box[0]
    labels=sorted((n for n in column if abs(n.box[0]-x)<=26 and n.box[1]<end.box[1]
                   and _label(_key(n))),key=lambda n:n.box[1])
    # Ignore an earlier attribute only when repeated in the actual group
    # and physically separated by delivery information. Never take the last
    # two groups of an interrupted or partly clipped selector.
    split=max((n.box[3] for n in column if n.box[3]<end.box[1] and _DELIVERY.search(_key(n))),
              default=header.box[3])
    active=[n for n in labels if n.box[1]>=split]
    names={_key(n).removeprefix("选择").rstrip(":") for n in active}
    if (not (1 if allow_single else 2)<=len(active)<=3 or len(names)!=len(active) or
            _unread_leading_row(rows,active[0],split) or
            any(_key(n).removeprefix("选择").rstrip(":") not in names for n in labels)
            or not all(_plain(box,n) for n in active)):
        return ()
    result=[]
    for label,stop in zip(active,active[1:]+[end]):
        # Group by baseline rather than top edge. The count input and its
        # +/- controls can be taller than the final text heading.
        band=[n for n in rows if n is not label and n.box[2]>x-4
              and label.center[1]-8<=n.center[1]<stop.center[1]-8]
        items=[n for n in band if n.role==50020]
        if (not (2 if len(active)==1 else 1)<=len(items)<=16 or len({_key(n) for n in items})!=len(items)
                or not all(_option(box,n) for n in items)
                or any(n.role!=50020 and not _wrapper(n,[label,*items]) for n in band)):
            return ()
        layout=_layout(label,items)
        if not layout:
            return ()
        side,ordered=layout
        if result:
            # Require a repeated visual grammar across groups. In particular
            # a bare number may not stand in for the neighbouring quantity.
            anchor=result[0][1][0]
            if (side!=result[0][2] or abs(ordered[0].box[0]-anchor.box[0])>14
                    or abs((ordered[0].box[3]-ordered[0].box[1])-(anchor.box[3]-anchor.box[1]))>6):
                return ()
        bounds=_bounds((label,*ordered))
        if not 12<=stop.box[1]-bounds[3]<=98:
            return ()
        result.append((label,ordered,side,bounds))
    groups_out=[]
    for i,(label,items,_,bounds) in enumerate(result):
        above=box[1] if i==0 else (result[i-1][3][3]+bounds[1])//2
        below=end.box[1] if i==len(result)-1 else (bounds[3]+result[i+1][3][1])//2
        crop=_crop(box,rows,(label,*items),bounds,above,below)
        if not crop:
            return ()
        groups_out.append((label,items,crop))
    return tuple(groups_out)
