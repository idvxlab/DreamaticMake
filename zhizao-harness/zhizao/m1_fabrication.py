"""Explicit project-level limits on outside machining and bought-in parts.

Only the operator's requirements choose the policy. Inspect the proposed
bill and fabrication operations separately, never merchant descriptions,
tool observations, earlier failures or model-generated advice from the host.
"""
import re

from .m2_processing import finish_specs
from .m6_stock_limits import head_diameter

_EXTERNAL=r"(?:委托(?:他人|工厂|厂家|商家)?(?:精密|机械|数控)?加工|外协(?:加工)?|外发加工|找人加工|送厂加工)"
_BLOCK=r"(?:不要|不用|不许|不能|不允许|不可以|不可|拒绝|不想|不接受|禁止|不考虑|不再|不需要)"
_ALLOW=r"(?:允许|可以|接受|同意|愿意|可接受)"
_SCOPE=r"(?:我(?:们)?|这次|本次|现在|改为|改成|本项目|整个项目|整机|项目|请|明确|都|一律|全部|任何|也|再|进行|任何形式的)*"
_INDIRECT=re.compile(r"如果|假如|是否|要不要|可以吗|可不可以|能不能|为什么|(?:尽量|最好|优先|建议|除非|例如|比如|以前|之前|上次|可选|例外)|[?？]|[“”「」\"]")
_PROCESS=r"(?:加工|精密加工|精加工|机加工|精车|车削|铣削|定径|车小|修整|切削|磨削|钻孔|攻丝)"
_OUTSIDE=re.compile(_EXTERNAL+r"|(?:由|委托|交给|送至|送到).{0,24}(?:加工方|机加工厂|加工店|车间|代工厂|工厂|厂家|他人).{0,20}"+_PROCESS
                    +r"|(?:委托|委外).{0,10}"+_PROCESS)
_MACHINE=re.compile(r"车床|铣床|上机床|精车|精密车削|数控加工|线切割|CNC(?:加工|铣削|车削)|由.{0,24}精密夹持",re.I)
_HISTORY=re.compile(r"原方案|原设计|原来|原先|旧(?:版|稿|方案|设计|要求)|曾经|此前|先前|上次|上版|历史|过去|^\s*(?:之前|以前)")
_NEGATIVE=re.compile(r"避免|不[再必需做用允许能得要可想准]|不(?:要求|接受|采用|委托|外协|送厂|加工|作(?:任何|额外)?(?:二次|另行|机械|精密)?加工)|"
                     r"无需|无须|禁止|禁用|切勿|未(?:采用|加工|使用|选用)|(?:免|无)(?:外协|委托|加工)|"
                     r"替代|取代|取消|废止|撤销|弃用|删除|去掉|已改用|现改用|备选|可选|或者|若|如有|如需|建议|可能|"
                     r"已由原厂|出厂已|原厂已|原厂预制|售后|返修|维修服务|保修|仅供对照")
_LINE=re.compile(r"第\s*(\d{1,3})\s*(?:行|项)")
# A reference to an existing factory-made part, printing or assembly alone
# does not imply that the operator has to machine a bought-in part.
_HARDWARE=re.compile(r"(?:已|另|定径|改制|专门|精密)?加工(?:好|完成|合格)?(?:的)?(?:螺钉|螺丝|螺栓|钉|轴套|垫片|螺母)|"
                     r"(?:螺钉|螺栓|螺丝|钉头|头部|轴套|采购件|外购件|毛坯|买来后).{0,12}(?:另行加工|二次加工|精车|车削|定径|磨小|改制|铣削)|"
                     r"(?:加工|定径|车削)后(?:的|最大|最小|成品|螺钉)*(?:十字槽|头径|头部|槽口)|"
                     r"(?:定径|精车|车削|车小|磨小)(?:头部|头径|钉头)|分列加工")
_MODIFY=re.compile(r"二次加工|另行加工|再加工|专门加工要求|(?:加工|定径|车削)后(?:内径|外径|螺纹)")
_COMMON_BLANK=re.compile(r"(?:合计|共用|同批|共计|分列).{0,16}毛坯|毛坯.{0,16}(?:合计|共用|同批|共计|分列)")


def policy(texts):
    active={}
    for text in texts:
        if not isinstance(text,str):
            continue
        for sentence in re.split(r"[。；;！!\n]",text):
            if _INDIRECT.search(sentence):
                continue
            for raw in re.split("[，,]",sentence):
                part=re.sub(r"\s+","",raw).strip("、.")
                if not part or len(part)>70:
                    continue
                if re.fullmatch(_SCOPE+_BLOCK+_SCOPE+_EXTERNAL,part):
                    active["outside"]=part
                elif re.fullmatch(_SCOPE+_ALLOW+_SCOPE+_EXTERNAL,part):
                    active.pop("outside",None)
                elif re.fullmatch(_SCOPE+r"(?:只有|只能用|只用|仅有|仅用)(?:家用|桌面)?(?:3[Dd]打印机|打印机)(?:和|与|及|、)(?:普通|常用|家用)?手(?:工)?工具",part):
                    active["home_tools"]=part
                elif re.fullmatch(_SCOPE+r"(?:加工工具不限|不限制加工工具|不再限于手工具|(?:也)?(?:可以|允许)使用机床)",part):
                    active.pop("home_tools",None)
                elif re.fullmatch(_SCOPE+r"(?:外购件|采购件|买来的零件)"+_SCOPE+_BLOCK+r"(?:再加工|加工|二次加工)",part):
                    active["stock_only"]=part
                elif re.fullmatch(_SCOPE+r"(?:外购件|采购件|买来的零件)"+_SCOPE+_ALLOW+r"(?:再加工|加工|二次加工)",part):
                    active.pop("stock_only",None)
    return active


def _texts(report):
    return [r.get("text") for r in report.get("requirements",[]) if isinstance(r,dict)]


def context(work,active):
    prior=active if (active and active.get("project")==work.get("project") and
                     active.get("revision")==work.get("revision")) else {}
    return policy([*_texts(prior),*work.get("requests",[])])


def _clauses(text):
    """Keep current operations and ignore cancelled alternatives and service history."""
    if not isinstance(text,str):
        return
    for sentence in re.split(r"[。;；！!\n]",text):
        past=False
        for part in re.split(r"[，,]|(?=但仍|仍须|本版|本次|现需|现在|这次|当前方案)",sentence):
            if re.match(r"(?:但仍|仍须|本版|本次|现需|现在|这次|当前方案)",part):
                past=False
            if _HISTORY.search(part):
                past=True
            if not past and part and not _NEGATIVE.search(part):
                yield part


def _instructions(design):
    """Only operator-facing fields, never a copy of the whole report or quoted tool evidence."""
    systems=design.get("systems") or {}
    motion=design.get("motion") or {}
    for row in systems.get("fasteners",[]):
        for key in ("head_tool","nut_tool","note"):
            yield row.get("line"),row.get("head"),"紧固说明",row.get(key)
    for row in systems.get("prints",[]):
        yield None,row.get("part"),"打印说明",row.get("basis")
    for key,label in (("tools","工具"),("insertions","装入")):
        for i,row in enumerate(motion.get(key,[]),1):
            yield None,row.get("part"),f"装配步骤（{label} {i}）",row.get("operation")
    yield None,None,"运动假设",motion.get("assumptions")
    for key,label in (("assumptions","设计假设"),("pending","待核事项")):
        for i,note in enumerate(design.get(key,[]),1):
            yield None,None,f"{label} {i}",note


def tasks(work,report):
    rules=policy([*_texts(report),*work.get("requests",[])])
    if not rules:
        return []
    rows=work.get("source_items") or []
    design=report.get("design") or {}
    fasteners=(design.get("systems") or {}).get("fasteners",[])
    known={i:{row["part"]} if row.get("part") else set() for i,row in enumerate(rows,1)}
    direct=set()
    for fastener in fasteners:
        line=fastener.get("line")
        if line in known and fastener.get("head") and rows[line-1].get("name")==fastener.get("name"):
            known[line].add(fastener["head"])
            if head_diameter(rows[line-1]):
                direct.add(line)
    problems={}

    def inspect(line,pid,field,text,*,stock=False,finished=False):
        for part in _clauses(text):
            explicit={int(n) for n in _LINE.findall(part)}
            target=line if line in known else None
            if not target and len(explicit)==1:
                target=next(iter(explicit))
            if not target and not explicit and pid:
                matches=[i for i,ids in known.items() if pid in ids]
                if len(matches)==1:
                    target=matches[0]
            if target not in known:
                target=None
            outside=bool(_OUTSIDE.search(part))
            machine=bool(_MACHINE.search(part))
            reasons=[]
            if rules.get("outside") and outside:
                reasons.append("需要外协加工")
            if rules.get("home_tools") and machine and not outside:
                reasons.append("需要现有工具之外的机加工")
            if rules.get("stock_only") and (finished or _HARDWARE.search(part)
                    or (stock or target) and (machine or outside or _MODIFY.search(part))):
                reasons.append("要求对采购件再次加工")
            # A range for a directly purchased head is incompatible with a
            # second row still counting the same fasteners as common blanks.
            # Keep the correction on the row that made the outdated claim.
            if direct.intersection(explicit) and _COMMON_BLANK.search(part):
                reasons.append("仍把直接采购的成品计入共用毛坯")
            if not rules.get("stock_only") and target in direct and _HARDWARE.search(part):
                reasons.append("直接采购的成品仍按加工件装配")
            if reasons:
                issue=problems.setdefault(target,dict(parts=set(known.get(target,())),fields=[],reasons=[]))
                if pid:
                    issue["parts"].add(pid)
                if field not in issue["fields"]:
                    issue["fields"].append(field)
                issue["reasons"].extend(r for r in reasons if r not in issue["reasons"])

    for i,row in enumerate(rows,1):
        inspect(i,row.get("part"),"清单说明",row.get("detail"),stock=True)
        finished=finish_specs(row)
        for spec in row.get("specs",[]):
            if isinstance(spec,dict) and spec.get("basis") in (None,"design","user","assumption"):
                inspect(i,row.get("part"),"采购规格",spec.get("value"),stock=True,finished=spec in finished)
    for line,pid,field,text in _instructions(design):
        inspect(line,pid,field,text)
    tasks=[]
    for i,issue in problems.items():
        subject=f"第 {i} 项" if i else "制作说明"
        tasks.append(dict(id=f"fabrication/{i or 'guide'}",name="制作工艺超出可用条件",parts=sorted(issue["parts"]),
            summary=subject+"、".join(issue["reasons"])+"，与用户的制作条件不符。",
            action="核对"+"、".join(issue["fields"])+"。比较可直接装用的现成规格与可自行制作的局部支承。"
                   "不能假定现货、移除必要工序或把精密加工改成手工打磨。同步改清单和装配要求后重新核对。"
                   "确实无可行方案时明确给出冲突和待确认的取舍。"))
    return tasks
