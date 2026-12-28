"""Check explicit user dimensions of a whole component against local STEP axes.

A request is a design constraint, never a measurement or proof about a SKU.
In particular neither a planner-written BOM spec nor a slot can create this pin.
"""
from hashlib import sha256
from math import isfinite
import re
import unicodedata


_LENGTH=r"(\d{1,6}(?:\.\d+)?)"
_UNIT=r"(mm|毫米|cm|厘米)"
_AXIS=_LENGTH+_UNIT+"?"
_BOX=re.compile(_AXIS+r"[×x*]"+_AXIS+r"[×x*]"+_LENGTH+_UNIT)
_NAMED=re.compile(r"长(?:度)?[为:=]?"+_AXIS+r"[,、×x*]?宽(?:度)?[为:=]?"+_AXIS+
                  r"[,、×x*]?高(?:度)?[为:=]?"+_LENGTH+_UNIT)
# Only allow whole-part descriptions between the subject and the number.
# In particular, 安装空间, 底座, 板体, 净空 and 预留 are different subjects.
_WHOLE=re.compile(r"(?:[,、:=()]|的|含(?:接口|插头|接头|排针|底座)|及排针|整个|整件|整块|完整|整体|模块|"
                  r"外形|外廓|外包络|外观尺寸|总尺寸|尺寸|大小|长宽高|长×宽×高|必须|严格|精确|固定|"
                  r"调整为|改为|改成|换成|设为|按|为|是|等于)*")
_NONEXACT=re.compile(r"预留|留出|安装空间|预估|估计|暂按|先按|参考|假设|暂定|大约|大概|约为|实测|量得|测得|"
                     r"上限|下限|最大|最小|至多|至少|不超过|不大于|不小于|不要求|不再|不要|无需|[<>≤≥±]|"
                     r"(?:原来|原有|原先|之前|旧)的?$")
_TAIL=re.compile(r"(?:的)?(?:左右|上下|以内|以下|以上|之内|之上|为限|(?:作为|为)?(?:上限|下限|最大|最小|假设|参考)|或|"
                 r"预留|空间|安装|空腔|区域|槽|底座|底板|孔距|仅供参考|暂定|假设|公差|[±~×*<>≥≤+-])")
_CONTROLLERS=("主控板","控制板","微控制板","控制器")


def _clean(text):
    return re.sub(r"[ \t]+","",unicodedata.normalize("NFKC",text).casefold())


def _subjects(slots,design,bill):
    """Keep names scoped to known part IDs. A shared alias cannot select a slot."""
    names={}
    ids={s["part"] for s in slots}
    def add(part,name):
        if name:
            names.setdefault(_clean(name),set()).add(part)
    for slot in slots:
        pid=slot["part"]
        add(pid,pid)
        if slot.get("role")=="controller":
            for name in _CONTROLLERS:
                add(pid,name)
    for row in [*design.get("parts",[]),*bill]:
        pid=row.get("part") or row.get("id")
        if pid in ids:
            name=re.sub(r"(?:接口)?(?:简模|简化模型|占位模型)$","",row.get("name",""))
            if len(name)>=2 and name not in {"组件","模块","零件","设备","器件"}:
                add(pid,name)
    return names


def _owner(prefix,names):
    matches=[]
    for name,ids in names.items():
        start=prefix.rfind(name)
        if start<0 or (start and name[0].isascii() and re.match(r"[a-z0-9_]",prefix[start-1])):
            continue
        end=start+len(name)
        if _WHOLE.fullmatch(prefix[end:]) and not _NONEXACT.search(prefix[:start].rsplit(",",1)[-1]):
            matches.append((end,name,ids))
    if matches:
        _,name,ids=max(matches,key=lambda x:(x[0],len(x[1])))
        if len(ids)==1:
            return next(iter(ids)),name


def _boxes(raw,names,pid):
    for clause in re.split(r"[。;!?\n]",_clean(raw)):
        for pattern in (_BOX,_NAMED):
            for match in pattern.finditer(clause):
                owner=_owner(clause[:match.start()],names)
                if _TAIL.match(clause[match.end():]) or not owner or owner[0]!=pid:
                    continue
                dims=tuple(round(float(match[i])*(10 if (match[i+1] or match[6]) in ("cm","厘米") else 1),6)
                           for i in (1,3,5))
                if min(dims)>0:
                    yield dims,owner[1]


def _requests(work,report,active,pid):
    """Latest explicit instruction wins. Replay the same part's published history
    against its own labels, never a matching SKU or a different project's brief.
    """
    slots=work["layout"]["slots"]
    names=_subjects(slots,report["design"],work.get("source_items",[]))
    for text in reversed(work.get("requests",[])):
        yield text,report.get("revision"),names
    if not active:
        return
    prior=active.get("integration") or {}
    project=work.get("project")
    previous=work.get("revision")
    if not (project and project==report.get("project")==prior.get("project")==active.get("project")
            and type(previous) is int and previous==prior.get("revision")==active.get("revision")
            and report.get("revision")==previous+1):
        return
    slots=prior.get("slots",[])
    row=next((s for s in slots if s.get("part")==pid),None)
    if not row:
        return
    names=_subjects(slots,active.get("design",{}),[])
    # A formerly unique BOM label can disappear when a planner renames a part.
    # Recover that exact binding only for its original, published request.
    pin=row.get("user_envelope") or {}
    for request in reversed(active.get("requirements",[])):
        revision=request.get("revision")
        if type(revision) is int and 0<revision<=previous:
            text=request["text"]
            if (pin.get("part")==pid and pin.get("subject") and pin.get("source_revision")==revision
                    and pin.get("request_sha256")==sha256(text.encode("utf-8")).hexdigest()):
                yield text,revision,{**names,pin["subject"]:{pid}}
            else:
                yield text,revision,names


def check(work,report,active,slot,record,gaps):
    pid=slot["part"]
    record.pop("user_envelope",None)
    for text,revision,names in _requests(work,report,active,pid):
        boxes=dict(_boxes(text,names,pid))
        if not boxes:
            continue
        if len(boxes)!=1:
            gaps.append(f"{pid} 同一条用户要求中有多组不同的整件尺寸，需澄清后复查。")
            return
        dimensions,subject=boxes.popitem()
        dims=list(dimensions)
        pin=record["user_envelope"]=dict(part=pid,local_mm=dims,basis="用户设计要求",
            source_revision=revision,request_sha256=sha256(text.encode("utf-8")).hexdigest(),subject=subject)
        actual=record.get("local_mm") or []
        if len(actual)!=3 or not all(type(n) in (float,int) and isfinite(n) and n>0 for n in actual):
            pin["status"]="missing"
        elif any(abs(x-y)>.001 for x,y in zip(actual,dims)):
            pin["status"]="mismatch"
        else:
            pin["status"]="pass"
        gaps.extend(t["summary"] for t in tasks([record]))
        return


def tasks(rows):
    result=[]
    for row in rows:
        pin=row.get("user_envelope") or {}
        if pin.get("status") not in ("missing","mismatch"):
            continue
        pid=row["part"]
        expected="×".join(f"{n:g}" for n in pin["local_mm"])
        issue="缺少模型局部 XYZ 尺寸读回"
        if pin["status"]=="mismatch":
            got="×".join(f"{n:g}" for n in row["local_mm"])
            issue=f"模型局部 XYZ 为 {got} mm"
        result.append(dict(id="user_envelope/"+pid,parts=[pid],name=pid+" 的整件尺寸待修正",
            summary=f"{pid} 用户要求整件长宽高 {expected} mm，{issue}。",
            action="按整件长宽高修正零件局部 XYZ 和配合件，复查装入与干涉。只扩大安装预留无法满足要求。"
                   "若与实测或所选款式冲突，先核实对应器件，保留实测和原始要求。"))
    return result


def resize_pins(work,by_id):
    """Only a checked result from this draft may open an automatic resize."""
    report=work.get("integration") or {}
    if not (work.get("project") and report.get("project")==work["project"]
            and report.get("revision")==work["revision"]+1):
        return
    for slot in (work.get("layout") or {}).get("slots",[]):
        pid=slot["part"]
        row=by_id.get(pid) or {}
        pin=row.get("user_envelope") or {}
        if (pin.get("part")!=pid or pin.get("basis")!="用户设计要求" or slot.get("role")!=row.get("role")
                or type(pin.get("source_revision")) is not int or not 0<pin["source_revision"]<=report["revision"]
                or pin.get("status") not in ("pass","mismatch") or not pin.get("request_sha256")):
            continue
        # A follow-up may have changed the user brief before the next build.
        # Re-bind current instructions against the checked draft, not its replacement.
        baseline=work.get("repair_scope") or work.get("draft") or {}
        test={"part":pid,"local_mm":row.get("local_mm")}
        gaps=[]
        check(work,dict(revision=report["revision"],design=baseline),None,slot,test,gaps)
        current=gaps or "user_envelope" in test or pin["source_revision"]==report["revision"]
        if current and test.get("user_envelope")!=pin:
            continue
        yield pid,pin
