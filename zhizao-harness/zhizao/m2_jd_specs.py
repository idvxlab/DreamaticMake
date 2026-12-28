"""Bind a public JD parameter table to one selected variant, never by URL alone.

Only local, already-authorised UIA snapshots enter this module. The SKU and the
native table text are never supplied to either blind image reader. In particular
the pre-existing mask for a long number remains intact in both images.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from . import m2_desktop_review as review, m2_desktop_views as view
from .m2_desktop_guard import classify
from .m2_option_specs import explicit_rows


_PANELS={"规格参数","商品参数","产品参数","规格与包装"}
_OPTIONS={"规格","商品规格","已选规格","规格型号","款式","商品款式","已选款式","颜色分类"}
_UNIT={"额定电压":"V|伏","工作电压":"V|伏","输入电压":"V|伏","输出电压":"V|伏",
       "额定电流":"mA|A|毫安|安","输出电流":"mA|A|毫安|安","额定功率":"W|瓦"}
_ID=re.compile(r"https://item\.jd\.com/([1-9][0-9]{5,19})\.html")
_ON=re.compile(r"(?:selected|pressed|checked)=true")
_OFF=re.compile(r"(?:selected|pressed|checked)=false")


@dataclass(frozen=True)
class Table:
    number:str
    masked:bool
    option_key:str
    option:str
    cells:tuple
    layout:tuple


def _literal(field,value):
    """No placeholders, guesses, implied ratings or unitless numbers."""
    if re.fullmatch(r"[\d. -]+",view.plain(value)) or not review.valid_rows([dict(field=field,value=value)]):
        return False
    if field in _UNIT:
        m=re.fullmatch(r"([0-9]{1,5}(?:\.[0-9]{1,5})?)\s*(?:"+_UNIT[field]+r")",value)
        return bool(m and float(m[1])>0)
    rows=explicit_rows(field+"："+value)
    return len(rows)==1 and rows[0]["field"]==field and rows[0]["value"]==value


def observe(snapshot,area,product,variant,options):
    """Return only a single, aligned, fully visible two-column public table."""
    box,url,rows=snapshot
    matched=_ID.fullmatch(product) if isinstance(product,str) else None
    if (not matched or len(set(matched[1]))==1 or view.canonical(url,"JD")!=product
            or classify(url,rows,"JD")!="detail" or not view.public(variant,115)
            or options.count(variant)!=1 or len(options)<2
            or not review.column_matches(variant,variant,[s for s in options if s!=variant])):
        return
    number=matched[1]
    if any(k not in ("sku","skuid","sku_id") or values!=(number,) for k,values in view.sku_identity(url)):
        return
    tab=view.section_tab(box,rows)
    if (not tab or tab.name not in _PANELS or tab.product or _OFF.search(tab.props)
            or any(n!=tab and n.name in view.DETAIL and _ON.search(n.props) for n in rows)):
        return
    exposed=[n for n in rows if view.overlap(area,n.box)]
    text=[n for n in exposed if n.role==50020]
    if (not 6<=len(text)<=48 or sum("商品编号" in n.name for n in text)!=1
            or any(n.role not in (50020,50026,50029,50030,50033) or n.product or n.focused
                   or view.LOADING.search(n.name) for n in exposed)
            or any(not view.visible(area,n) or not 10<=n.box[3]-n.box[1]<=55 for n in text)):
        return
    groups=[]
    for n in sorted(text,key=lambda n:n.center[1]):
        if not groups or n.center[1]-groups[-1][0].center[1]>5:
            groups.append([])
        groups[-1].append(n)
    columns=None
    bottom=None
    pairs={}
    number_cell=None
    for group in groups:
        if len(group)!=2:
            return
        key,val=sorted(group,key=lambda n:n.box[0])
        x,y=key.box[0],val.box[0]
        top=min(key.box[1],val.box[1])
        if (not 0<=y-key.box[2]<=200 or (bottom is not None and not 0<=top-bottom<=44)
                or columns and (abs(x-columns[0])>12 or abs(y-columns[1])>12)):
            return
        bottom=max(key.box[3],val.box[3])
        columns=columns or (x,y)
        field=key.name
        if field in pairs or not view.public(field,45) or not view.public(val.name,160) and field!="商品编号":
            return
        pairs[field]=val.name
        if field=="商品编号":
            number_cell=val
    opts=_OPTIONS.intersection(pairs)
    if len(opts)!=1 or pairs.get("商品编号")!=number:
        return
    option_key=next(iter(opts))
    if pairs[option_key]!=variant:
        return
    if any(k!=option_key and re.search("款式|型号|款号|版本|适用|通用|系列|规格|套装",k) for k in pairs):
        return
    if any(v in options and v!=variant for v in pairs.values()):
        return
    cells=tuple((k,v) for k,v in pairs.items() if k not in ("商品编号",option_key) and _literal(k,v))
    if not 1<=len(cells)<=12:
        return
    layout=(box,url,area,tab.box,tab.name,tab.props,tuple((n.box,n.name,n.props) for n in text))
    return Table(number,review._sensitive(number_cell),option_key,variant,cells,layout)


def read(table,answer):
    """A model sees only a masked image. Independently compare with local cells."""
    if (not isinstance(answer,dict) or set(answer)!={"layout","number_field","number","option_field","option","rows"}
            or answer.get("layout")!="single_table"
            or answer.get("number_field")!="商品编号" or answer.get("option_field")!=table.option_key
            or answer.get("option")!=table.option or answer.get("number")!=("" if table.masked else table.number)):
        return ()
    cells=answer.get("rows")
    if not isinstance(cells,list) or not 1<=len(cells)<=12 or review.valid_rows(cells)!=cells:
        return ()
    result=tuple((r["field"],r["value"]) for r in cells)
    return result if all(cell in table.cells for cell in result) else ()


def confirm(table,first,second):
    cells=read(table,first)
    if not cells or cells!=read(table,second):
        return []
    return [dict(field=field,value=value) for field,value in cells]
