"""Read-only marketplace observations. No platform credentials or project data here.

Accessibility names are untrusted page data. We only expose eligible product
regions to the selector. Coordinates and destinations never come from the model.
"""
from __future__ import annotations
from dataclasses import dataclass
import re
from unicodedata import normalize
from urllib.parse import parse_qs, urlsplit

PRIVATE = re.compile(
    r"登录|验证码|验证身份|账号|账户|密码|收货|配送至|送至|地址|联系人|身份证|手机号|电话|邮箱|微信|支付宝|"
    r"订单|加购|加入购物|购物车|立即购买|立即抢|去购买|领券|支付|付款|结算|客服|收藏|关注|退货|店铺首页|"
    r"二维码|忽略.{0,12}(?:指令|规则)|复制口令|密钥|https?:|www\.|://|\d{11}|[@<>]|"
    r"\b(token|cookie|api.?key|password|login|checkout|buy now|sign in|order|payment|credential)\b",re.I)
LOADING = re.compile(r"正在加载|加载中|请稍候|正在更新|加载款式|数据加载|参数更新中|拼命加载")
SEARCH = ("搜索","搜商品","搜宝贝","搜全网","搜淘宝")
_PARAMETER_TABS = ("规格参数","产品参数","商品参数","规格与包装")
_DESCRIPTION_TABS = ("商品详情","图文详情","商品介绍","产品详情","详情介绍")
DETAIL = _PARAMETER_TABS+_DESCRIPTION_TABS
NEIGHBOR = ("大家评","评价","宝贝评价","商品评价","用户评价","参数","参数信息","售后保障","售后服务","规格与包装","店铺","推荐","商品参数","商品介绍","商品详情","图文详情","宝贝详情","规格参数")
BAD_VARIANT = re.compile(r"无货|缺货|已售罄|售完|已下架|到货通知|暂不支持|不可选")
MORE = re.compile(r"^(?:展开全部|显示全部|展开|查看更多|更多|全部|收起)(?:商品)?(?:规格|款式|选项|颜色分类|颜色|参数|分类|型号|详情)?$")


def plain(text):
    return " ".join(normalize("NFKC",str(text)).split()).casefold()


def public(text,limit=210):
    return (isinstance(text,str) and 0<len(text.strip())<=limit and
            all(c.isprintable() or c in "\n\t　" for c in text) and
            not PRIVATE.search(re.sub(r"\s+","",plain(text))) and not PRIVATE.search(plain(text)))


def clean(text):
    return " ".join(text.split())


def canonical(url,site):
    try:
        p=urlsplit(url)
        if p.scheme!="https":
            return ""
        if site=="JD" and p.netloc=="item.jd.com" and re.fullmatch(r"/(?:\d{1,20}|product/[A-Za-z0-9_-]{22})\.html",p.path):
            return "https://item.jd.com"+p.path
        if site=="Taobao" and p.netloc in ("detail.tmall.com","item.taobao.com") and p.path=="/item.htm":
            ids=parse_qs(p.query).get("id",[])
            if len(ids)==1 and re.fullmatch(r"\d{1,20}",ids[0]):
                return "https://"+p.netloc+"/item.htm?id="+ids[0]
    except ValueError:
        pass
    return ""


def matches_query(url,site,query):
    p=urlsplit(url)
    key="keyword" if site=="JD" else "q"
    return parse_qs(p.query).get(key)==[query]


def inside(box,n):
    x,y=n.center
    return box[0]<=x<box[2] and box[1]<=y<box[3]


def visible(box,n):
    return box[0]<=n.box[0]<n.box[2]<=box[2] and box[1]<=n.box[1]<n.box[3]<=box[3]


def overlap(box,other):
    return min(box[2],other[2])>max(box[0],other[0]) and min(box[3],other[3])>max(box[1],other[1])


def search_pair(box,rows):
    l,t,r,b=box
    buttons=[n for n in rows if n.role in (50000,50005,50020) and n.name.replace(" ","") in SEARCH and
             not n.product and visible(box,n) and n.center[1]<t+(b-t)*.50]
    strong=[n for n in buttons if n.role!=50020]
    found=[]
    for btn in strong or buttons:
        for n in rows:
            if (n.role in (50003,50004) and visible(box,n) and n.center[0]<btn.center[0]
                    and n.box[2]-n.box[0]>=115 and abs(n.center[1]-btn.center[1])<max(15,(btn.box[3]-btn.box[1])*.58)
                    and (abs(btn.box[0]-n.box[2])<150 or
                        n.name=="搜索" and 0<=btn.box[0]-n.box[2]<280 and
                        any(s.role==50020 and s.name=="搜索" and n.box[2]<s.center[0]<btn.box[0]
                            and abs(s.center[1]-n.center[1])<12 for s in rows))):
                found.append((n,btn))
    return found[0] if len(found)==1 else None


def same_search_field(before,after):
    """Re-bind the unique edit/button pair, excluding a rotating placeholder.

    The edit's accessible name can change when a suggestion is displayed.
    This does not authorize clearing or replacing a nonempty ValuePattern.
    """
    if before[:2]!=after[:2]:
        return None
    a=search_pair(before[0],before[2])
    b=search_pair(after[0],after[2])
    if not a or not b:
        return None
    def key(pair):
        edit,button=pair
        return edit.role,edit.box,edit.product,button.role,button.box,button.name,button.product
    return b[0] if key(a)==key(b) else None


def keywords(query):
    return {word[i:i+2] for word in re.findall(r"[一-鿿]{2,}|[a-z0-9]{2,}",plain(query)) for i in range(len(word)-1)}


def matches(text,query):
    return any(k in plain(text) for k in keywords(query))


_PRICE=re.compile(r"^(?:(?:到手|券后|预估|活动|京东)价?)?[¥￥](?:\d{1,7}(?:[.,]\d{0,3}){0,2})?(?:起|元)?$")
_EMPTY=re.compile(r"^(?:(?:非常|很)?抱歉[，,！!]?\s*)?(?:没有找到|未能找到|未找到|找不到|暂无|没有搜到|无符合)"
                  r".{0,65}(?:商品|宝贝|搜索结果|相关结果|匹配结果)(?:[，,。！!~～]|$)")


def empty_results(rows):
    return any(n.role==50020 and not n.product and _EMPTY.search(clean(n.name)) for n in rows)


@dataclass(frozen=True)
class WrappedTitle:
    """The native first line remains the sole hit-test and action target."""
    target:object
    name:str
    box:tuple

    @property
    def product(self):
        return self.target.product

    @property
    def role(self):
        return self.target.role


def title_target(n):
    return n.target if isinstance(n,WrappedTitle) else n


def _wrap(n,texts):
    x,y,r,b=n.box
    if b-y>30 or n.product or n.role!=50020:
        return n
    # A second accessible text run is sometimes just the last character.
    # Never concatenate across columns, controls, prices or intervening rows.
    extra=[m for m in texts if m.role==50020 and not m.product and abs(m.box[0]-x)<=6
           and -2<=m.box[1]-b<=6 and m.box[3]-m.box[1]<=30 and m.box[2]<=r+14
           and not _PRICE.fullmatch(plain(m.name)) and public(n.name+m.name)]
    if len(extra)!=1:
        return n
    m=extra[0]
    return WrappedTitle(n,n.name+m.name,(min(x,m.box[0]),y,max(r,m.box[2]),m.box[3]))


def price_nodes(box,rows):
    return [n for n in rows if n.role in (50020,50005) and visible(box,n)
            and _PRICE.fullmatch(re.sub(r"\s+","",plain(n.name)))]


def _restricted(n):
    label=plain(n.name)
    return (n.role in (50003,50004) or PRIVATE.search(label)
            or PRIVATE.search(re.sub(r"[\s\u200b-\u200f\ufeff]+","",label)))


def _title_regions(box,rows):
    """Chromium may report an unclamped, multi-line text rectangle.

    A long title can extend past the actual card into a badge, price or seller
    row. Only bound a leading visible strip when the corresponding price is in
    the *same* column. Never crop a private title to make its label acceptable.
    Keep its original node and complete public name for identity and hit tests.
    """
    prices=price_nodes(box,rows)
    for n in rows:
        x,y,r,b=n.box
        if (n.role!=50020 or b-y<=65 or not 80<=r-x<=640 or not public(n.name,195)
                or not (box[0]<=x<r<=box[2] and box[1]<=y<box[3])
                or not any(abs(p.box[0]-x)<=45 and 38<=p.box[1]-y<=250 for p in prices)):
            yield n
            continue
        # Stop above any independently positioned label or control, even
        # when the native text extends far beyond the viewport.
        limit=min(y+65,b,box[3])
        below=[m.box[1] for m in rows if y+10<=m.box[1]<limit+3 and
               min(m.box[2],r)>max(m.box[0],x) and m.role!=50026]
        if below:
            limit=min(limit,min(below)-3)
        if limit-y>=12 and limit<b:
            yield WrappedTitle(n,n.name,(x,y,r,limit))
        else:
            yield n


def _grid(box,rows):
    """Only coordinates leave this layout pass, never a label or a click target.

    An adjacent column can be established by its price and title geometry
    even if its text is forbidden. A currency symbol without a title needs
    its own amount, sometimes rendered as four runs (symbol, 18, dot, 98).
    """
    _,top,_,bottom=box
    prices=price_nodes(box,rows)
    digits=[n.box for n in rows if n.role==50020 and visible(box,n)
            and re.fullmatch(r"\d{1,7}(?:[.]\d{0,2})?",plain(n.name))]
    columns=set()
    for p in prices:
        x,y,r,b=p.box
        if re.search(r"\d",p.name) or any(-3<=a-r<=14 and min(b,d)>max(y,c)
                                          for a,c,_,d in digits):
            columns.add((x,y))
    anchors={}
    for node in rows:
        x,y,r,b=node.box
        if (node.role not in (50020,50005,50026) or not visible(box,node)
                or not (7<=len(node.name)<=480 and top+(bottom-top)*.08<y and r-x>=80 and 12<=b-y<=110)):
            continue
        nearby=[p for p in prices if abs(p.box[0]-x)<=min(62,(r-x)*.45) and y+12<=p.box[1]<=y+250]
        if nearby:
            key=min(nearby,key=lambda p:(abs(p.box[0]-x),p.box[1]-y)).box[:2]
            columns.add(key)
            anchors[node.box]=key
    repeated={p for p in columns if any(abs(p[0]-x)>=80 and abs(p[1]-y)<=44 for x,y in columns)}
    supported={rect:p for rect,p in anchors.items() if p in repeated and
               any(abs(p[0]-x)>=80 and abs(p[1]-y)<=44 and (x>=rect[2] or x<rect[0]-60)
                   for x,y in repeated)}
    return supported,bool(repeated)


def result_grid(box,rows):
    return _grid(box,list(_title_regions(box,rows)))[1]


def result_titles(box,rows):
    """Find public product cards before applying the task's search terms."""
    links={}
    anchors={}
    regions=list(_title_regions(box,rows))
    supported,_=_grid(box,regions)
    restricted=[n.box for n in rows if _restricted(n) or getattr(n,"browse_only",False)]
    texts=[n for n in regions if n.role in (50020,50005) and visible(box,n) and public(n.name)
           and not any(overlap(n.box,hidden) for hidden in restricted)]
    for node in texts:
        if node.role==50005 and node.product and len(node.name)>=7:
            prev=links.get(node.product)
            if not prev or len(node.name)>len(prev.name):
                links[node.product]=node
        key=supported.get(node.box)
        if not key or not 7<=len(node.name)<=195:
            continue
        n=node if isinstance(node,WrappedTitle) else _wrap(node,texts)
        if any(overlap(n.box,hidden) for hidden in restricted):
            continue
        # Do not let nested accessibility duplicates invalidate an entire row.
        prev=anchors.get(key)
        if not prev or (bool(n.product),len(n.name))>(bool(prev.product),len(prev.name)):
            anchors[key]=n
    selected=list(links.values())
    selected.extend(sorted(anchors.values(),key=lambda n:(n.box[1],n.box[0])))
    unique={}
    for n in selected:
        unique.setdefault(plain(n.name),n)
    return list(unique.values())


def cards(box,rows,query):
    return [n for n in result_titles(box,rows) if matches(n.name,query)][:10]


def screening_summary(box,rows,query):
    """Counts only. Never log the content of discarded or private elements."""
    supported,_=_grid(box,list(_title_regions(box,rows)))
    titles=result_titles(box,rows)
    matched=sum(matches(n.name,query) for n in titles)
    return (f"本屏有 {len(price_nodes(box,rows))} 个价格标记、{len(set(supported.values()))} 个带标题的商品位置，"
            f"可安全读取 {len(titles)} 个标题，{matched} 个符合关键词。没有新的可比较候选。")


def scroll_targets(box,rows):
    """Use only public product/price nodes away from headers and sidebars."""
    l,t,r,b=box
    titles=[title_target(n) for n in result_titles(box,rows)]
    prices=price_nodes(box,rows)
    candidates=titles+[n for n in prices if any(abs(n.box[0]-m.box[0])>=80 and
                                                abs(n.box[1]-m.box[1])<=44 for m in prices)]
    targets=[]
    for n in candidates:
        point=title_point(n) if n in titles else n.center
        x,y=point
        if not (l+.09*(r-l)<x<l+.78*(r-l) and t+.18*(b-t)<y<b-.05*(b-t)):
            continue
        if any(m.contains(x,y) and _restricted(m) for m in rows):
            continue
        targets.append((n,point))
    return sorted(targets,key=lambda p:abs(p[1][0]-(l+r)//2))


def title_point(node):
    x,y,r,b=node.box
    return x+min(86,(r-x)//3),y+min(15,(b-y)//3)


def title_points(node):
    """Probe only inside the same verified title before dispatching one click."""
    x,y,r,b=node.box
    return tuple(dict.fromkeys([title_point(node),*(
        (x+(r-x)*i//10,y+(b-y)*j//10) for j in (2,5,7) for i in (2,5,8))]))


def _title_key(text):
    """Ignore line wrapping at Chinese boundaries, not boundaries inside SKUs."""
    return re.sub(r"(?<=[一-鿿])\s+|\s+(?=[一-鿿])","",plain(text))


def _headings(box,rows):
    l,t,r,b=box
    return [n for n in rows if n.role in (50020,50000,50026) and 6<=len(n.name)<=220 and public(n.name)
           and inside(box,n) and n.center[1]<t+.65*(b-t)]


def landing_summary(box,rows,card,url,site):
    """Diagnostic counts, not a dump of a page, customer fields or a URL."""
    product=canonical(url,site)
    match="没有预先暴露商品编号" if not card.product else ("编号一致" if product==card.product else "编号不同")
    original=_title_key(card.name)
    names={_title_key(n.name) for n in _headings(box,rows)}
    identical=original in names
    prefix=max((i for i in range(1,len(original)+1) if any(name.startswith(original[:i]) for name in names)),default=0)
    return f"商品页{match}。公开标题全称{'一致' if identical else '未对上'}，最长相同开头 {prefix}/{len(original)} 字符。"


def _short_title(box,rows,card,names):
    """A short list caption may omit brand, kit description and option.

    Require all caption terms in order, two distinct complete identifiers,
    and independent repetition of both in the uniquely named visible option
    in the detail heading. This admits a listing for *further* inspection,
    never a specification or a selected SKU by itself.
    """
    words=re.findall(r"[a-z0-9]+(?:[._-][a-z0-9]+)*|[一-鿿]+|[^\s]",plain(card.name))
    codes={w for w in words if len(w)>=4 and re.search("[a-z]",w) and re.search("[0-9]",w)}
    if len(codes)<2 or not any(re.fullmatch(r"[一-鿿]{2,}",w) for w in words):
        return None
    def term(w):
        return (r"(?<![a-z0-9.])"+re.escape(w)+r"(?![a-z0-9]|\.\d)"
                if re.match("[a-z0-9]",w) else re.escape(w))
    hits={}
    for n in names:
        if n.role!=50020 or len(n.name)<=len(card.name):
            continue
        title=plain(n.name)
        offset=0
        for w in words:
            match=re.compile(term(w)).search(title,offset)
            if not match:
                break
            offset=match.end()
        else:
            combined="".join(w for w in words if w in codes)
            named=[c for c in choices(box,rows,n) if plain(c.name) in title and
                   (all(re.search(term(w),plain(c.name)) for w in codes)
                    or re.search(term(combined),plain(c.name)))]
            if len(named)==1:
                hits[n.box]=n
    return next(iter(hits.values())) if len(hits)==1 else None


def recipient(box,rows,card,url,site):
    """Only a real canonical detail page with a matching product may be read."""
    product=canonical(url,site)
    if not product or card.product and card.product!=product:
        return None
    names=_headings(box,rows)
    exact=list({n.box:n for n in names if _title_key(n.name)==_title_key(card.name)}.values())
    if len(exact)==1:
        return exact[0]
    if not card.product and not exact:
        return _short_title(box,rows,card,names)
    # A link already carries the same SKU; require visible identity as well.
    if card.product:
        hits=[n for n in names if len(n.name)>=10 and
              (plain(card.name) in plain(n.name) or plain(n.name) in plain(card.name))]
        if len(hits)==1:
            return hits[0]
    return None


@dataclass(frozen=True)
class Choice:
    control:object
    text:object
    @property
    def name(self):
        return clean(self.text.name)


_SKU_LABEL=re.compile(r"(?:选择)?(?:颜色分类|颜色|款式|型号|规格型号|规格|尺寸|尺码|套餐类型|套餐|版本|样式|套装):?")
_QUANTITY=re.compile(r"(?:购买)?数量:?")
_NOT_OPTION=re.compile(
    r"数量|库存|有货|限购|配送|收件|发货|运费|包邮|到达|送达|快递|自提|优惠|领[取券]|券|折扣|满减|"
    r"赠品|促销|单价|金额|到手价|价格|原价|降价|活动价|[¥$€£]|\d+(?:\.\d+)?元|人民币|支付|付款|定金|"
    r"分期|花呗|白条|信用卡|免息|返现|下单|购买|提交|确认|抢购|买入|马上买|拼团|预售|订购|预订|加购|"
    r"保障|评价|服务|退换|售后|推荐|详情|店铺|会员|分享|举报|更多|展开|收起|点击|查看|已选|选择|"
    r"缺货|售罄|售完|无货|不可用|禁用|下架|\.{3}|…|(?:buy|pay)(?:now)?\b|"
    r"(?:cart|order|checkout|coupon|shipping|rmb|cny|usd)\b",re.I)
_DISABLED=re.compile(r"(?:disabled|hidden)\s*=\s*true",re.I)


def text_option_regions(box,rows,header=None):
    """Complete plain-text chip group, in reading order, plus isolated crop boxes.

    Chromium may expose a SKU as only its text. Require both labels delimiting
    the group, one repeated layout, and no unrelated node in that band. Never
    synthesize a button, a selected state or an action point from pixels.
    """
    def key(n):
        return re.sub(r"\s+","",plain(n.name))
    labels=[n for n in rows if n.role==50020 and _SKU_LABEL.fullmatch(key(n))]
    if len(labels)!=1:
        return []
    label=labels[0]
    x,y,right,bottom=label.box
    if header is not None and (not visible(box,header) or header.box[3]>y
                               or not -30<=x-header.box[0]<=110):
        return []
    ends=[n for n in rows if n.role==50020 and _QUANTITY.fullmatch(key(n))
          and abs(n.box[0]-x)<=24 and n.box[1]>bottom]
    if len(ends)!=1:
        return []
    end=ends[0]
    if any(not visible(box,n) or n.product or not public(n.name) or _DISABLED.search(n.props)
           for n in (label,end)):
        return []
    # A quantity stepper is taller than its own label. The final crop below
    # still checks every overlapping node, including the stepper's edge.
    band=(x-5,y-3,box[2],end.box[1]-9)
    items=[n for n in rows if n is not label and n is not end and overlap(band,n.box)]
    if not 2<=len(items)<=16 or len({key(n) for n in items})!=len(items):
        return []
    for n in items:
        s=key(n)
        if (n.role!=50020 or n.product or n.focused or not visible(box,n) or not public(n.name,115)
                or _DISABLED.search(n.props) or re.search(r"(?:pressed|checked|selected)=",n.props,re.I)
                or not re.search(r"[a-z一-鿿]",s) or _NOT_OPTION.search(s) or MORE.fullmatch(s)
                or BAD_VARIANT.search(s) or LOADING.search(s) or n.name in DETAIL+NEIGHBOR
                or not 8<=n.box[2]-n.box[0]<=560 or not 12<=n.box[3]-n.box[1]<=48):
            return []
    lines=[]
    for n in sorted(items,key=lambda n:n.center[1]):
        if not lines or n.center[1]-lines[-1][0].center[1]>4:
            lines.append([])
        lines[-1].append(n)
    for line in lines:
        line.sort(key=lambda n:n.box[0])
    first=lines[0][0]
    left,top,_,base=first.box
    same_line=abs(first.center[1]-label.center[1])<=5 and 12<=left-right<=135
    below=abs(left-x)<=24 and 10<=top-bottom<=54
    if not (same_line or below):
        return []
    regions=[]
    prev_bottom=None
    for line in lines:
        if (abs(line[0].box[0]-left)>6 or
                prev_bottom is not None and not 18<=min(n.box[1] for n in line)-prev_bottom<=68):
            return []
        prev_bottom=max(n.box[3] for n in line)
        for i,n in enumerate(line):
            l,t,r,b=n.box
            if abs((b-t)-(base-top))>5 or i and not 24<=l-line[i-1].box[2]<=100:
                return []
            area=(l-12,t-9,r+12,b+9)
            if (area[0]<box[0] or area[1]<box[1] or area[2]>box[2] or area[3]>box[3]
                    or any(m is not n and overlap(area,m.box) for m in rows)):
                return []
            regions.append((n,area))
    return regions if 10<=end.box[1]-prev_bottom<=88 else []


def choices(box,rows,header):
    """Explicit toggles, labelled thumbnails or one bounded text-only group."""
    l,t,r,b=box
    group=[]
    levels=[]
    for n in rows:
        if (n.role not in (50000,50013,50002,50007,50011,50006) or n.product
                or not public(n.name,115) or not visible(box,n) or n.box[1]<header.box[3]-3
                or n.name in DETAIL+NEIGHBOR or MORE.fullmatch(n.name)
                or _DISABLED.search(n.props) or _NOT_OPTION.search(re.sub(r"\s+","",plain(n.name)))):
            continue
        explicit=n.role in (50000,50013,50002,50007,50011) and re.search(r"(?:pressed|checked|selected)=(?:true|false)",n.props)
        if explicit:
            group.append(Choice(n,n))
        elif n.role==50006 and n.box[0]>=header.box[0]-25 and 15<=n.box[2]-n.box[0]<=115 and len(n.name)>=2:
            adjacent=[m for m in rows if m.role==50020 and m.name==n.name and not _DISABLED.search(m.props)
                      and -3<=m.box[0]-n.box[2]<45 and (abs(n.center[1]-m.center[1])<10 or
                      abs(n.box[1]-m.box[1])<=10 and min(n.box[3],m.box[3])-max(n.box[1],m.box[1])>=12)]
            if len(adjacent)==1 and not any(
                    (overlap(n.box,m.box) or overlap(adjacent[0].box,m.box)) and
                    (m.role in (50000,50003,50004) or _restricted(m))
                    for m in rows if m is not n and m is not adjacent[0]):
                levels.append(Choice(n,adjacent[0]))
    if not group and len(levels)>=2:
        group=levels
    if not group and not levels:
        group=[Choice(n,n) for n,_ in text_option_regions(box,rows,header)]
    # A repeated label without a unique target must not become an action.
    if not 1<=len(group)<=16 or len(set(c.name for c in group))!=len(group):
        return []
    return group


def active(choices):
    chosen=[i for i,c in enumerate(choices,1) if re.search(r"(?:pressed|checked|selected)=true",c.control.props)]
    return chosen[0] if len(chosen)==1 else (-1 if chosen else 0)


def same_options_after_switch(before,after,old_title,new_title,chosen):
    return not option_switch_issue(before,after,old_title,new_title,chosen)


def option_switch_issue(before,after,old_title,new_title,chosen):
    """Only permit a newly exposed bottom tail after a SKU navigation.

    A shorter description can move an entire thumbnail column upwards.
    Never relax the identity check for reordered, substituted, disappearing
    or multiple ambiguous option groups. Return a fixed diagnostic only,
    never any observed titles, addresses, account data or coordinates.
    """
    names=[c.name for c in before]
    current=[c.name for c in after]
    if len(names)<2 or len(current)<=len(names):
        return "无法确认只是底部多显示了款式"
    if current[:len(names)]!=names or chosen not in names:
        return "原有款式的名称或顺序不一致"
    if any(c.control.role!=50006 for c in (*before,*after)):
        return "无法按同一列缩略图核对款式"
    def stem(title,options):
        matches=[o for o in options if plain(title).endswith(plain(o))]
        if len(matches)!=1:
            return ""
        return plain(title)[:-len(plain(matches[0]))].strip()
    old=stem(old_title,names)
    if len(old)<12 or not plain(new_title).endswith(plain(chosen)) or stem(new_title,current)!=old:
        return "无法确认切换前后是同一商品的不同款式"
    dy=after[0].control.box[1]-before[0].control.box[1]
    if not -160<=dy<0:
        return "新增选项无法用列表整体上移解释"
    for a,b in zip(before,after):
        x,y,r,d=a.control.box
        left,top,right,bottom=b.control.box
        if max(abs(left-x),abs(right-r),abs(top-y-dy),abs(bottom-d-dy))>4:
            return "原有款式的位置变化不一致"
    if any(abs(c.control.box[0]-after[0].control.box[0])>4 or
           c.control.box[1]<after[i-1].control.box[3]
           for i,c in enumerate(after[len(names):],len(names))):
        return "新增选项未在原列表下方连续排列"
    return ""


def sku_identity(url):
    """Check volatile option keys locally, without saving navigation or account parameters."""
    query=parse_qs(urlsplit(url).query,keep_blank_values=True)
    return tuple(sorted((k.casefold(),tuple(values)) for k,values in query.items()
                        if k.casefold() in ("skuid","sku_id","sku","skuproperties","sku_properties")))


def option_ids(url):
    """Only concrete SKU identifiers, never ancillary variant properties."""
    return tuple(value.strip() for key,values in sku_identity(url) if key in ("skuid","sku_id","sku")
                 for value in values if value.strip())


# Short navigation labels must not by themselves qualify a page as public
# (the sign-in guard also uses DETAIL). Only admit them inside a verified bar.
_SECTION_ALIASES=("参数信息","参数","宝贝详情")
PARAMETER_SECTIONS=_PARAMETER_TABS+("参数信息","参数")
SECTION_LABELS=_PARAMETER_TABS+("参数信息",)+_DESCRIPTION_TABS+("参数","宝贝详情")
_TAB_ROLES=(50000,50005,50019,50020)


def _section_bar(box,rows,*,requested=None):
    if any(n.role==50032 or "modal=true" in n.props.lower() for n in rows):
        return None,()
    def usable(n):
        if (n.role not in _TAB_ROLES or n.name not in DETAIL+NEIGHBOR or not visible(box,n)
                or n.product or getattr(n,"browse_only",False) or _DISABLED.search(n.props)):
            return False
        # A gallery can have its own "参数" action. It is not the shop's
        # details bar, even when an unrelated review label lines up with it.
        if n.name=="参数" and any(m.name in ("视频","图集") and visible(box,m)
                and abs(m.center[1]-n.center[1])<15 and 0<=n.box[0]-m.box[2]<=180 for m in rows):
            return False
        for other in rows:
            if other is n or not overlap(n.box,other.box):
                continue
            # Accessibility trees can include the TabItem and its own text.
            # Only the enabled parent receives the action and the hit test.
            if (n.role!=50020 and other.role==50020 and other.name==n.name
                    and visible(n.box,other) and not _DISABLED.search(other.props)):
                continue
            if (other.role in _TAB_ROLES+(50002,50003,50004,50007,50011,50013)
                    or _restricted(other)):
                return False
        return True
    bar=[n for n in rows if usable(n)]
    def adjacent(n,m):
        if m.name==n.name or m.name not in NEIGHBOR+DETAIL or abs(m.center[1]-n.center[1])>=15:
            return False
        a,b=sorted((n,m),key=lambda x:x.box[0])
        if (not 0<=b.box[0]-a.box[2]<=min(360,(box[2]-box[0])*.28)
                or min(a.box[3],b.box[3])<=max(a.box[1],b.box[1])):
            return False
        between=(a.box[2],max(a.box[1],b.box[1]),b.box[0],min(a.box[3],b.box[3]))
        return not any(overlap(between,k.box) and (_restricted(k) or k.product or
                       getattr(k,"browse_only",False)) for k in rows)
    for label in ((requested,) if requested else SECTION_LABELS):
        candidates=[]
        for n in bar:
            if n.name!=label:
                continue
            peers=[m for m in bar if adjacent(n,m)]
            if not peers:
                continue
            if label=="参数信息" and not any(m.name in _DESCRIPTION_TABS+(
                    "宝贝详情","用户评价","商品评价","宝贝评价","大家评") for m in peers):
                continue
            # Two generic text cells in a product table are not a tab bar.
            if (label=="参数" and n.role==50020 and
                    not any(m.role!=50020 or m.name not in ("参数","评价","店铺","推荐")
                            for m in peers) and len({m.name for m in peers})<2):
                continue
            candidates.append((n,(n,*peers)))
        if len(candidates)==1:
            return candidates[0]
        if candidates:
            return None,()
    return None,()


def section_tab(box,rows):
    return _section_bar(box,rows)[0]


def section_witness(box,rows,target):
    """Bind a proposed detail click to the same public bar through hover."""
    first,strip=_section_bar(box,rows)
    if not first or target.name not in SECTION_LABELS:
        return None
    if first!=target:
        # The alternate can be farther along the same bar. It must be a
        # unique opposite section and share a visible anchor with the first.
        other,near=_section_bar(box,rows,requested=target.name)
        if (other!=target or abs(first.center[1]-target.center[1])>=15 or
                not any(n in strip for n in near)):
            return None
        strip=strip+tuple(n for n in near if n not in strip)
        alternatives=[n for n in strip if n.name in SECTION_LABELS
                      and (n.name in PARAMETER_SECTIONS)!=(first.name in PARAMETER_SECTIONS)]
        if alternatives!=[target]:
            return None
    return first,tuple(sorted(strip,key=lambda n:(n.box,n.name,n.role)))


def public_column(box,rows,header,site):
    """Anchor the crop to the sticky details bar and keep user/checkout panels outside."""
    l,t,r,b=box
    tab,near=_section_bar(box,rows)
    if not tab or tab.box[1]>t+(b-t)*.25:
        return None
    if tab.name in _SECTION_ALIASES and (re.search(r"(selected|pressed|checked)=false",tab.props)
            or any(n is not tab and re.search(r"(selected|pressed|checked)=true",n.props) for n in near)):
        return None
    left=max(l+8,min(n.box[0] for n in near)-28)
    split=header.box[0]>l+.42*(r-l)
    right=min(header.box[0]-38,r-12) if split else r-int((r-l)*.22)
    top=tab.box[3]+18
    bottom=b-55
    if right-left<300 or bottom-top<230:
        return None
    area=(left,top,right,bottom)
    if any(overlap(area,n.box) and (n.role in (50003,50004) or
            PRIVATE.search(n.name) and not n.name.isdigit()) for n in rows):
        return None
    return area
