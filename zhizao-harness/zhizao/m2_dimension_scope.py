"""Keep local hardware features separate from the envelope of a whole product.

Labels are matched in full. No merchant row here authorizes a CAD edit, and a
pair of footprint dimensions does not establish planar contact or insulation.
"""
import re
import unicodedata


NAMES={"lead_length":"引线长度","board_length":"板体长度","board_width":"板体宽度",
       "mount_thread_nominal":"安装螺纹公称直径","mount_thread_pitch":"安装螺纹螺距",
       "working_outer_diameter":"工作段外径","effective_reach":"有效伸入长度",
       "board_height":"板体高度","base_length":"平底长度","base_width":"平底宽度"}
ALIASES={
    # Reach is not total length, and a grip may be wider than the inserted section.
    "working_outer_diameter":("工作段外径","工作段外直径","伸入段外径","伸入段外直径","working_outer_diameter"),
    "effective_reach":("有效伸入长度","有效伸入深度","有效伸入长","有效探入长度","effective_reach"),
    "lead_length":("引线长度","引线长","出线长度","引出线长度","导线长度","线长","lead_length","lead_wire_length"),
    "base_length":("平底长度","平底长","底面长度","底面长","base_length"),
    "base_width":("平底宽度","平底宽","底面宽度","底面宽","base_width"),
}
for _key,_axis in zip(("length","width","height"),"长宽高"):
    ALIASES["board_"+_key]=tuple(prefix+_axis+suffix for prefix in ("板体","裸板","板身","pcb")
                                for suffix in ("","度"))+("board_"+_key,"pcb_"+_key)
CAPS={"headers_up":("排针朝上",r"^(?:排针|插针)(?:朝向|方向)?[:：]?(?:向上|朝上|上向)$"),
      "headers_down":("排针朝下",r"^(?:排针|插针)(?:朝向|方向)?[:：]?(?:向下|朝下|下向)$")}
_BASE=r"(?:(?:绝缘)?底座(?:的)?(?:平底|底面)|平底|底面|底部平面)(?:尺寸|大小|长宽)?(?:\((?:长[×x*]宽|宽[×x*]长)\))?"
_PAIR=re.compile(r"(\d{1,6}(?:\.\d{1,6})?)(mm|cm|毫米|厘米)?[×x*]"
                 r"(\d{1,6}(?:\.\d{1,6})?)(mm|cm|毫米|厘米)")
_FOOT=re.compile(r"("+_BASE+r")(?:为|:|=)?(.*)")
_BOARD=r"(?:板体|板身|裸板|pcb|电路板)(?:外形)?(?:尺寸|大小)?"
_BOARD_LABEL=re.compile(_BOARD+r"(?:\(([长宽高][×x*][长宽高][×x*][长宽高])\))?")
_BOARD_AXIS={"长":"board_length","宽":"board_width","高":"board_height"}
_SCALE={"mm":1,"毫米":1,"cm":10,"厘米":10,"m":1000,"米":1000}
_WHOLE=re.compile(r"(?:含(?:接口|插头|排针|接头|接插件|连接器)(?:及排针)?(?:的)?(?:完整)?(?:模块)?"
                  r"(?:外形|外廓|总)?(?:尺寸)?|(?:整件|完整模块|整模块)(?:外形|总)?尺寸)"
                  r"(?P<axes>\([长宽高lwh][×x*][长宽高lwh][×x*][长宽高lwh]\))?")
_LOCALS={a:key for key,aliases in ALIASES.items() for a in aliases}
_LOCALS.update({"板"+axis:"board_"+key for axis,key in zip("长宽高",("length","width","height"))})

THREAD_LABELS={"安装螺纹","安装螺纹规格","安装外螺纹","螺纹安装规格","mounting thread","mounting thread size"}
_METRIC=r"m(\d{1,4}(?:\.\d{1,4})?)(?:[×x*](\d{1,3}(?:\.\d{1,4})?)(?:mm|毫米)?)?"


def mounting_thread(value):
    """Nominal M size, plus pitch only when the designation states it."""
    match=re.fullmatch(_METRIC,_compact(value))
    if not match or not float(match[1]) or match[2] and not 0<float(match[2])<float(match[1]):
        return ()
    return tuple((key,float(n)) for key,n in zip(("mount_thread_nominal","mount_thread_pitch"),match.groups()) if n)


def thread_spec(text):
    s=_compact(text)
    if s.endswith("螺纹安装"):
        return mounting_thread(s[:-4])
    if match:=re.fullmatch(r"(?:安装螺纹(?:规格)?|安装外螺纹|螺纹安装规格)[:=为]?(m.*)",s):
        return mounting_thread(match[1])
    return ()


def _compact(text):
    return re.sub(r"\s+","",unicodedata.normalize("NFKC",str(text)).casefold())


def whole_label(label):
    """Honor named dimension order but never invent it for an anonymous triple."""
    title=_compact(label)
    if re.fullmatch(r"(?:整体|外形|整件|模块)尺寸\(含(?:接口|排针|接插件|插头|接头)\)",title):
        return "整体尺寸"
    match=_WHOLE.fullmatch(title)
    return "整体尺寸"+(match["axes"] or "") if match else label


def excluded_axes(quote,dims,rules):
    """A named overall box can disprove an equality without assigning X/Y/Z."""
    label=_compact(re.split(r"[:=]",unicodedata.normalize("NFKC",quote),maxsplit=1)[0])
    if whole_label(label) not in ("整体尺寸","外形尺寸","产品外形尺寸","overalldimensions"):
        return
    axes={r["key"]:r["value"] for r in rules if r["hard"] and r.get("op")=="="
          and r.get("unit")=="mm" and r["key"] in ("length","width","height")}
    if len(axes)!=3:
        return
    for key,n in axes.items():
        if all(abs(v-n)>1e-7 for v in dims):
            yield key,dict(kind="unassigned_box",value="×".join(f"{v:g}" for v in dims),
                           unit="mm",excluded=n)


def scalar_key(label):
    return _LOCALS.get(_compact(label)) or _LOCALS.get(str(label).strip().casefold().replace(" ","_"))


def lead_metres(text):
    # Do not extend every mechanical dimension or model number to metres.
    match=re.fullmatch(r"(引线长度|引线长|出线长度|引出线长度|导线长度|线长)"
                       r"(至少|不小于|不少于|不超过|不大于|[<>]=?|[≤≥:=为])?"
                       r"(\d{1,4}(?:\.\d{1,6})?)(?:米|m)(以上|以下|以内)?",_compact(text))
    if match:
        return match[2] or "",match[4] or "",round(float(match[3])*1000,7)


def foot_spec(text):
    """A scoped BOM field, not a generic assembly size or a mounting zone."""
    m=_FOOT.fullmatch(_compact(text))
    if m and (pair:=_PAIR.fullmatch(m[2])):
        values=[round(float(pair[i])*_SCALE[pair[i+1] or pair[4]],7) for i in (1,3)]
        if min(values)>0:
            if "(宽" in m[1]:
                values.reverse()
            elif "(" not in m[1] and not m[1].endswith("长宽"):
                values.sort(reverse=True)
            return tuple(zip(("base_length","base_width"),values))
    return ()


def local_box_keys(prefix):
    """Mark an explicitly scoped bare-board triple as a local measurement."""
    if named:=_BOARD_LABEL.fullmatch(_compact(prefix).rstrip("为:=")):
        if named[1] and set(named[1][::2])==set(_BOARD_AXIS):
            return tuple(_BOARD_AXIS[axis] for axis in named[1][::2])
        return tuple(_BOARD_AXIS.values())
    if re.search(r"(?:板体|裸板|板身|pcb)(?:外形)?(?:尺寸|大小)?(?:为|:|=)?$",_compact(prefix)):
        return tuple(_BOARD_AXIS.values())
    return ()


def clauses(label,value):
    """Return exact local observations, () for unusable local data, None for other fields."""
    name=_compact(label)
    text=_compact(value)
    if label.strip().casefold() in THREAD_LABELS:
        return tuple((key,n,"mm") for key,n in mounting_thread(value))
    if name in ("排针朝向","排针方向","插针方向","插针朝向","排针安装方向","headerorientation"):
        if text in ("上","向上","朝上","上向","up","upward"):
            up=True
        elif text in ("下","向下","朝下","下向","down","downward"):
            up=False
        else:
            return ()
        return (("headers_up",up,""),("headers_down",not up,""))
    if re.fullmatch(_BASE,name):
        return tuple((key,n,"mm") for key,n in foot_spec(name+":"+text))
    if board:=_BOARD_LABEL.fullmatch(name):
        from . import m2_requirements
        triple=m2_requirements._BOX.fullmatch(text)
        if not triple or not board[1] or set(board[1][::2])!=set(_BOARD_AXIS):
            return ()  # Unnamed local axes cannot be assigned to the overall envelope.
        return tuple((key,round(float(triple[i])*_SCALE[triple[i+1] or triple[6]],7),"mm")
                     for key,i in zip(local_box_keys(name),(1,3,5)))
    unit=re.fullmatch(r"(.+?)(?:\((mm|cm|毫米|厘米|m|米)\)|\[(mm|cm|毫米|厘米|m|米)\])",name)
    key=scalar_key(unit[1] if unit else label)
    if not key:
        return None
    if key=="working_outer_diameter":
        text=re.sub(r"^[φø⌀]","",text)
    reading=re.fullmatch(r"(\d{1,6}(?:\.\d{1,6})?)(mm|cm|毫米|厘米|m|米)?",text)
    header=(unit[2] or unit[3]) if unit else ""
    if not reading or not (reading[2] or header) or header and reading[2] and _SCALE[header]!=_SCALE[reading[2]]:
        return ((key,None,"mm"),)
    mm=round(float(reading[1])*_SCALE[reading[2] or header],7)
    return ((key,mm if 0<mm<=1e6 else None,"mm"),)


def original_label(field):
    """A model's simplified 'length' must not erase the visible field's subject."""
    quote=unicodedata.normalize("NFKC",str(field.get("quote") or ""))
    if re.fullmatch(r"[^:=\n]{1,40}[:=][^:=\n]+",quote):
        heading,value=re.split("[:=]",quote,maxsplit=1)
        if clauses(heading,value) is not None or whole_label(heading)!=heading:
            return heading,value
    return field.get("name",""),str(field.get("value",""))+str(field.get("unit",""))


def user_module(item,items,design,requests):
    """Recover an omitted whole-module instruction only when its subject is unique."""
    slots=(design.get("layout") or {}).get("slots",[])
    pid=item.get("part")
    if not pid or not any(s.get("part")==pid for s in slots):
        return
    from . import m1_user_envelope, m1_support
    names=m1_user_envelope._subjects(slots,design,items or [item])
    for raw in reversed([requests] if isinstance(requests,str) else requests):
        boxes=dict(m1_user_envelope._boxes(raw,names,pid))
        if not boxes:
            continue
        if len(boxes)!=1:
            return
        dims=next(iter(boxes))
        for key,n in zip(("length","width","height"),dims):
            yield key,"=",n
        # A second subject in this instruction could own the local details.
        if any(owner!={pid} and name in _compact(raw) for name,owner in names.items()):
            return
        for _,area in m1_support._clauses(raw):
            if area and sorted(area)==sorted(dims[:2]):
                for key,n in zip(("base_length","base_width"),sorted(area,reverse=True)):
                    yield key,"=",n
        for phrase in re.split(r"[,，。；;、\n]",_compact(raw)):
            for key,(_,pattern) in CAPS.items():
                if re.fullmatch(pattern,phrase):
                    yield key,"",None
        return
