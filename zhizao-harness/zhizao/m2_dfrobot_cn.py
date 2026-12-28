"""Read a Chinese manufacturer's catalogue identity only. No dimensions or assets."""
from html.parser import HTMLParser
import re
from urllib.parse import quote, unquote
from unicodedata import normalize

ORIGIN = "https://www.dfrobot.com.cn/"
PREFIX = ORIGIN+"search_elastic.php?keywords="
SITE = "DFRobot CN"
_GOODS = re.compile(r"goods-([1-9][0-9]{0,6})\.html")
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())


def search_url(query):
    from .m2_sources import phrase
    return PREFIX+quote(phrase(query),safe="")


def allowed(url):
    try:
        return (isinstance(url,str) and url.startswith(PREFIX) and len(url)<710 and
                search_url(unquote(url[len(PREFIX):],errors="strict"))==url)
    except ValueError:
        return False


class _Node:
    def __init__(self,tag,attrs):
        self.tag,self.attr,self.children=tag,dict(attrs),[]
        self.classes=set((self.attr.get("class") or "").split())
        self.hidden=(len(self.attr)!=len(attrs) or tag in ("script","template","style","aside","footer","nav","noscript")
                     or "hidden" in self.attr or self.attr.get("aria-hidden")=="true"
                     or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\s*;|\s*$)",
                                  self.attr.get("style") or "",re.I))

    def all(self,tag,*classes,**attrs):
        for n in self.children:
            if isinstance(n,str) or n.hidden:
                continue
            if n.tag==tag and n.classes.issuperset(classes) and all(n.attr.get(k)==v for k,v in attrs.items()):
                yield n
            yield from n.all(tag,*classes,**attrs)

    def one(self,*args,**kwargs):
        found=list(self.all(*args,**kwargs))
        if len(found)!=1:
            raise ValueError("ambiguous_catalog_entry")
        return found[0]

    def text(self):
        return " ".join("".join(n if isinstance(n,str) else n.text() for n in self.children
                                if isinstance(n,str) or not n.hidden).split())


class _Tree(HTMLParser):
    def __init__(self,html):
        super().__init__()
        if not html or len(html)>3_000_000 or "\ufffd" in html:
            raise ValueError("invalid_source")
        self.root=_Node("",[])
        self.stack=[self.root]
        self.feed(html)
        self.close()

    def handle_starttag(self,tag,attrs):
        if len(self.stack)>80:
            raise ValueError("invalid_source")
        n=_Node(tag,attrs)
        self.stack[-1].children.append(n)
        if tag not in _VOID:
            self.stack.append(n)

    def handle_endtag(self,tag):
        for i in range(len(self.stack)-1,0,-1):
            if self.stack[i].tag==tag:
                del self.stack[i:]
                return

    def handle_data(self,s):
        self.stack[-1].children.append(s)


def search(query,fetch):
    root=_Tree(fetch(search_url(query)).decode("utf-8-sig","replace")).root
    result=root.one("div","resultFrame").text()
    total=re.fullmatch(r'搜索“'+re.escape(query)+r'”获得了\s*(\d+)\s*个结果',result,re.I)
    if not total:
        raise ValueError("unconfirmed_query")
    if not int(total[1]):
        return []
    form=root.one("form","mainCon",name="compareForm")
    cards=list(form.all("div","goodsItemh","productBlock"))
    if not 1<=len(cards)<=min(int(total[1]),100):
        raise ValueError("ambiguous_catalog_entry")
    rows={}
    for card in cards:
        name=card.one("a","name","xiaoFont")
        href=name.attr.get("href") or ""
        if (not _GOODS.fullmatch(href) or href!=card.one("a","goodImg").attr.get("href")
                or href in rows or not 1<=len(name.text())<=180):
            raise ValueError("ambiguous_catalog_entry")
        rows[href]=name.text()
    return [(ORIGIN+k,v) for k,v in rows.items()]


def parse(url,html):
    code=_GOODS.fullmatch(url.removeprefix(ORIGIN)) if url.startswith(ORIGIN) else None
    if not code:
        raise ValueError("unapproved_url")
    root=_Tree(html).root
    box=root.one("div",id="container")
    if box.attr.get("data-gid")!=code[1]:
        raise ValueError("ambiguous_variant")
    panel=box.one("div","conMes")
    title=panel.one("div","goodsTitle").text()
    detail=panel.one("div","goodsDetial")
    groups=[n for n in detail.all("div","clearfix") if "spec" not in n.classes
            and [k.text() for k in n.all("div","name")]==["品牌","货号"]]
    if len(groups)!=1 or not 1<=len(title)<=180:
        raise ValueError("ambiguous_variant")
    values=[n.text() for n in groups[0].all("div","content2")]
    if len(values)!=2 or values[0].casefold()!="dfrobot" or not re.fullmatch(r"[A-Z]{2,8}\d{3,8}(?:[-_][A-Z0-9]{1,8})?",values[1]):
        raise ValueError("manufacturer_unconfirmed")
    options={}
    for node in detail.one("div","clearfix","spec").all("span"):
        gid=node.attr.get("data-gid","")
        anchor=node.one("a")
        option=anchor.text()
        if (not re.fullmatch("[1-9][0-9]{0,6}",gid) or gid in options or not 1<=len(option)<=80
                or option in options.values() or node.attr.get("data-sgid")!=code[1]
                or anchor.attr.get("href")!="goods-"+gid+".html"):
            raise ValueError("ambiguous_variant")
        options[gid]=option
    if code[1] not in options or len(options)<2 or options[code[1]] not in re.sub(r"(?<=\d)度","°",title):
        raise ValueError("ambiguous_variant")
    return dict(url=url,publisher="DFRobot",manufacturer="DFRobot",title=title,model=values[1],
                variant=options[code[1]],scope="manufacturer_catalog",fields=[],ratings=[],
                snippets=[],links=[],conflicts=[],limited=True)


def same_title(title,selected):
    def key(text):
        text=normalize("NFKC",text).casefold().strip()
        return re.sub(r"^dfrobot\s+",""," ".join(text.split()))
    return bool(selected and key(title)==key(selected))
