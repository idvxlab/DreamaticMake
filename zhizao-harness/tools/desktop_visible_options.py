"""Visible text targets for the visual reviewer, never a complete SKU list.

No input, inferred selection, price, specification or model-provided coordinate.
The caller still has to bind the listing, confirm the picture and hit-test.
"""
from __future__ import annotations

from collections import Counter
import re

from desktop_option_groups import (_DELIVERY, _STATE, _key, _label, _option, _plain,
                                   _static_props, _unread_leading_row, _wrapper)
from zhizao import m2_desktop_views as v


_END = re.compile(r"^(?:(?:选购|购买|商品)?数量|件数|qty|库存|购买须知|商品评价|商品详情|图文详情|"
                  r"商品参数|规格参数|联系卖家|立即购买|加入购物车|店铺推荐|猜你喜欢|搭配推荐|为你推荐)")
_DANGER = re.compile(
    r"广告|推广|热销|热卖|爆款|销量|已售|卖家|商店|商铺|专卖店|旗舰店|进店|旺旺|品牌店|掌柜|"
    r"红包|现金|拼购|秒杀|抢购|抢先|下单|现价|售价|卖价|预估|折后|立省|低至|限时|"
    r"邮费|物流|地区|收件|电话|定位|所在|联系|姓名|街道|街区|省市|签收|发往|包裹|承运|"
    r"登录|帮助|咨询|切换|展开|打开|进入|跳转|跳过|跳到|访问|前往|继续|返回|关闭|取消|完成|"
    r"添加|立即|马上|参与|同意|允许|授权|安装软件|下载|指令|复制|粘贴|扫码|搜索|输入|填写|"
    r"收起|试用|订阅|消息|升级服务|反馈|索取|示例|操作|直播|图文|售后|支付|付款|返回顶部|"
    r"换一批|刷新|修改|重试|重置|编辑|设置|管理|删除|移除|请先|提示|跳至|转到|领取|新客|"
    r"包退|退款|申请|保障|暂无|未选|没货|无效|失效|预定|预留金|充值|提醒|还剩|拼单|"
    r"^\d+(?:\.\d+)?(?:起|折|件|人|人付款)?$|\.{2}|[⋯…]|(?:usd|cny|rmb)\d|"
    r"click|subscribe|sign(?:in|up)|download|purchase|checkout|submit|paynow|addtocart|shopnow|"
    r"^(?:next|confirm|accept|ok|close|cancel|continue|allow|visit|open|go|help|login|seller|store)$")
_MASK = re.compile(r"收货|送至|配送|地址|联系人|电话|手机号|账号|账户|个人信息|登录|定位|所在地区|订单")
_POPUP = re.compile(r"(?:modal|expanded)\s*=\s*true|(?:role|roledescription)\s*=\s*(?:dialog|menu|popup)")
_CONTROL = re.compile(r"(?:haspopup|controls|owns|activedescendant|href|onclick|role|action)\s*=")
_OTHER_LABEL = re.compile(r".{1,12}(?:选项|类型|款式|版本|分类|规格|属性|种类|方式|颜色|大小|型号):?$|.{1,12}:$")


def _clear(node,rows):
    return not any(n is not node and v.overlap(n.box,node.box) and
                   (n.box==node.box or not _wrapper(n,[node]))
                   for n in rows)


_SERVICE=re.compile(r"(?:(?:88vip)?退货(?:宝|包运费|运费险)?|[七7]天无理由退(?:货|换货)|信用卡支付|运费险|"
                    r"支持[七7]天无理由退(?:货|换货)|退换货|极速退款)")


def _inert(n):
    return (n.role==50020 and not n.product and not n.focused and not n.browse_only
            and not v._DISABLED.search(n.props) and not _STATE.search(_static_props(n))
            and not _CONTROL.search(n.props.lower()) and not _POPUP.search(n.props.lower()))


def _leading_selector(rows,label,split,right):
    # A row of return-policy text with a decorative icon looks like a
    # label/value selector to UIA. Exclude only fully recognised information
    # lines here. Never remove them from screenshot masks or hit testing.
    nearby=[n for n in rows if n.role==50020 and split<=n.box[1]<label.box[1]
            and abs(n.box[0]-label.box[0])<=26 and label.box[1]-n.box[3]<=98]
    info=set()
    for first in nearby:
        line=[n for n in rows if label.box[0]-30<=n.box[0]<right
              and abs(n.center[1]-first.center[1])<=8]
        if any(_SERVICE.fullmatch(_key(n)) for n in line) and all(
                _inert(n)
                and (_SERVICE.fullmatch(_key(n)) or re.fullmatch(r"[\ue000-\uf8ff]|[|丨·]",_key(n)))
                for n in line):
            info.update(map(id,line))
    return _unread_leading_row([n for n in rows if id(n) not in info],label,split)


def _scope(box,rows,header):
    l,t,r,b=box
    if not header:
        return None,"未找到已核对的商品标题"
    if header.role not in (50000,50020,50026) or header.product or getattr(header,"browse_only",False):
        return None,"商品标题不是普通控件"
    if not v.visible(box,header) or not v.public(header.name,220):
        return None,"商品标题无法完整公开显示"
    if header.center[0]<l+(r-l)*.5 or header.box[0]<l+(r-l)*.32:
        return None,"商品标题偏左，无法定位右侧规格区"
    if rows.count(header)!=1:
        return None,"商品标题已变化或不唯一"
    if not _clear(header,rows):
        # Scrolling a sticky title over the introductory text leaves both
        # sets of static rectangles in Chromium UIA. This title is neither
        # the click target nor in the option crop. Keep all rows in the
        # privacy masks and require the normal independent product binding.
        layers=[n for n in rows if n is not header and v.overlap(n.box,header.box)]
        if (not _inert(header) or not layers or any(
                not _inert(n) or n.box==header.box or not v.public(n.name,220)
                or _label(_key(n)) or n.name==header.name or
                not re.search(r"(?:^|;)\s*readonly=true(?:;|$)",n.props,re.I) for n in layers)):
            return None,"商品标题被遮挡"
    if any(n.role==50032 or _POPUP.search(n.props.lower()) for n in rows):
        return None,"页面有弹窗或展开的控件"
    # A title can be much narrower than the selector, but the left media
    # column and the floating site toolbar must not become part of it.
    x=header.box[0]
    right=min(r-5,max(header.box[2]+80,x+min(890,max(430,(r-l)*.39))))
    col=[n for n in rows if n.box[2]>x-30 and n.box[0]<right and n.box[3]>header.box[3]]
    end=min((n.box[1] for n in col if _END.search(_key(n))),default=b-3)
    headings=[n for n in col if n.box[1]>=header.box[3] and n.box[1]<end+8
              and x-36<=n.box[0]<=x+135 and _label(_key(n))]
    if not headings:
        return None,"未找到规格分组标题"
    last=max(headings,key=lambda n:n.box[1])
    split=max((n.box[3] for n in col if n.role==50020 and n.box[3]<=last.box[1]
               and _DELIVERY.search(_key(n))),default=header.box[3])
    if last.box[3]>=end or getattr(last,"browse_only",False):
        return None,"规格标题不在可操作区域内"
    if (sum(n.box[1]>=split for n in headings)!=1
            or any(_key(n).removeprefix("选择").rstrip(":")!=_key(last).removeprefix("选择").rstrip(":")
                   for n in headings)):
        return None,"存在多组规格或重复标题"
    if last.role!=50020 or last.product or last.focused:
        return None,"规格标题是交互控件或处在焦点中"
    if not v.visible(box,last) or not v.public(last.name,115):
        return None,"规格标题未完整显示或含隐私内容"
    if v._DISABLED.search(last.props):
        return None,"规格标题已禁用或隐藏"
    if _CONTROL.search(last.props.lower()):
        return None,"规格标题还有链接或交互属性"
    if not _plain(box,last):
        if not (5<=last.box[2]-last.box[0]<=660 and 11<=last.box[3]-last.box[1]<=54):
            return None,"规格标题区域过大或过小"
        return None,"规格标题带有选择或展开状态"
    if not _clear(last,rows):
        return None,"规格标题被遮挡"
    if _leading_selector(rows,last,split,right):
        return None,"规格标题上方疑有另一组选项"
    band=[n for n in col if n is not last and last.center[1]-8<=n.center[1]<end]
    # A lone attribute followed by the shipping block belongs to the
    # introduction. Do not fall back to it when the live selector is absent.
    if len(headings)==1 and any(n.role==50020 and _DELIVERY.search(_key(n))
                                and abs(n.box[0]-last.box[0])<=28 for n in band):
        return None,"只看到商品摘要，尚未看到规格选择区"
    inline=any(n.box[0]>last.box[2] and abs(n.center[1]-last.center[1])<=8 for n in band)
    for n in band:
        s=_key(n)
        if (_label(s) or n.role in (50002,50007,50011,50013)
                or n.role==50000 and re.search(r"(?:pressed|checked|selected)=",n.props,re.I)):
            return None,"规格区还有其他分组或选项控件"
        if (n.role==50020 and n.box[1]>=last.box[3] and abs(n.box[0]-last.box[0])<=28
                and not _MASK.search(s) and not _DELIVERY.search(s)
                and (_OTHER_LABEL.fullmatch(s) or
                     inline and any(m is not n and m.role==50020 and abs(m.center[1]-n.center[1])<=6
                                    and 8<=m.box[0]-n.box[2]<=150 for m in band))):
            return None,"规格区可能还有未识别的分组"
    return (last,right,end,band),""


def group_label(box,rows,header):
    """Return the sole current public group heading, never a guessed one."""
    scope,_=_scope(box,tuple(rows),header)
    return scope[0] if scope else None


def _resolve(box,rows,header):
    rows=tuple(rows)
    scope,reason=_scope(box,rows,header)
    if not scope:
        return (),reason
    label,right,end,band=scope
    # Match the full-row redaction used by the detail screenshot. A value
    # beside the delivery label can be sensitive despite having no label.
    masks=[(n.box[1]-10,n.box[3]+12) for n in rows if n.box[2]>label.box[0]-30
           and n.box[0]<right and (n.role in (50003,50004) or _MASK.search(_key(n)))]
    names=Counter(_key(n) for n in band if n.role==50020)
    def excluded(n):
        x,y,r,b=n.box
        s=_key(n)
        if not _option(box,n):
            if not v.visible(box,n) or re.search(r"\.{2}|[⋯…]",s):
                return "款式文字未完整显示"
            if n.focused or v._DISABLED.search(n.props):
                return "款式控件处于焦点或禁用状态"
            return "文字未通过公开规格筛选"
        if getattr(n,"browse_only",False):
            return "文字仅供浏览"
        if names[s]!=1:
            return "款式文字重复，无法唯一定位"
        if _DANGER.search(s) or _CONTROL.search(n.props.lower()):
            return "文字可能是页面操作或推广内容"
        if (x<label.box[0]-8 or r>right or b>end-3 or y<header.box[3]
                or y<label.box[3] and (x<label.box[2]+6 or abs(n.center[1]-label.center[1])>8)):
            return "文字位置超出可核对的规格区"
        if any(y<bottom and b>top for top,bottom in masks):
            return "款式文字位于隐私遮蔽行"
        if not _clear(n,rows):
            return "款式文字被其他控件遮挡"
        # Reject a long accessible name crammed into a clipped text run.
        units=sum(.45 if c.isascii() else 1 for c in s)
        if units*7>(r-x)*max(1,(b-y)//14):
            return "款式文字可能被截断"
        return ""

    eligible=[]
    first=None
    for n in band:
        if n.role!=50020:
            continue
        reason=excluded(n)
        if not reason:
            eligible.append(n)
        else:
            # Use visual order, not an arbitrary accessibility-tree order.
            issue=(n.box[1],n.box[0],reason)
            if first is None or issue<first:
                first=issue
    if not eligible:
        return (),first[2] if first else "未看到可操作的款式文字"
    lines=[]
    for n in sorted(eligible,key=lambda m:m.center[1]):
        if not lines or n.center[1]-lines[-1][0].center[1]>6:
            lines.append([])
        lines[-1].append(n)
    result=[]
    bottom=label.box[3]
    for line in lines:
        # No unrelated text far below an incomplete group.
        top=min(n.box[1] for n in line)
        hidden=max((min(64,d-u) for u,d in masks if bottom<=u<=d<=top),default=0)
        if top-bottom>118+hidden:
            break
        result.extend(sorted(line,key=lambda n:n.box[0]))
        bottom=max(n.box[3] for n in line)
    return tuple(result),"" if result else "候选文字离规格标题过远"


def points(box,rows,header):
    """Return unique visible text nodes in visual order; a partial view is OK."""
    return _resolve(box,rows,header)[0]


def diagnose(box,rows,header) -> str:
    """Return only a fixed diagnostic, or an empty string if a point exists."""
    return _resolve(box,rows,header)[1]
