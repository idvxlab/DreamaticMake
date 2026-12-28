"""Derive a user-owned motion requirement and check the new digital trajectory."""
from copy import deepcopy
from hashlib import sha256
import json
import math
import re

from . import kinematics


_KEEP = r"(?:保留|保持|维持|沿用|锁定|(?:别|不|不要)(?:改变|改动|修改|改|动))"
_PREFIX = r"(?:(?:原有|原来|原版|原先|当前|现有|之前|原|上(?:一)?版|r\d{1,4}|的)|(?:外观|造型|外形|功能)(?:和|及|与|、))*"
_ACTION = r"(?:动作|运动(?:轨迹|方式|规律|行程))"
_PRESERVE = re.compile(_KEEP+_PREFIX+_ACTION+r"(?!风格|思路|参考|的部分)|"
                       +_PREFIX+_ACTION+r"(?:保持不变|不变|不动|不要改|不改|照旧|保持原样|和原来一样)")
_RELEASE = re.compile(r"(?:不(?:用|必|需要|要|再|想)?|无需|取消|放弃|别)(?:再)?(?:保留|保持|维持|沿用|锁定)"
                      +_PREFIX+_ACTION+r"|"+_ACTION+r"(?:可以|允许|需要|要)(?:调整|改|改动|改变|重做|换)")
_PARAM = r"(?:动作|运动轨迹|挥动|摆动|挥翅|行程|摆幅|摆角|运动幅度|幅度|角度|动作方向|转向|节奏|速度|频率|周期|次数)"
_CHANGE = re.compile(r"(?:重新设计|重做|改变|修改|调整|缩小|缩短|减小|增加|加大|扩大|加快|放慢|降低)(?:原有|原来|的)*"+_PARAM+
                     r"|"+_PARAM+r"(?:再|请|需要|可以|允许|稍微|稍)?(?:改成|改为|调整|更换|改动|缩短|增大|缩小|减小|变快|变慢|加快|放慢|反向)"
                     r"|(?:改成|改为|现在要|改让)(?:挥|摆|往返|拍|转|摇|开合|点头|运动)动?[一二两三四五六七八九十\d]+(?:次|下)"
                     r"|(?:改成|改为|调到|调整为)\d+(?:\.\d+)?(?:次|下|度|°|秒/次)")
_QUESTION = re.compile(r"尽量|尽可能|不一定|能否|是否|要不要|需不需要|可不可以|能不能|如果|假如|为什么|吗$|[?？]")
_AUTO = re.compile(r"离线复核 r\d+ 原设计并更新试制资料，保留原有清单。|"
                   r"依据 r\d+ 空载实测，仅修订 \w+ 的 GPIO\d+，关节 .+ μs。")
_SCOPE = "仅比较声明的动作和同版运动采样，实际脉宽、负载与行程仍须标定。"


_NAMED=re.compile(r"(?P<verb>"+_KEEP+r"|改变|修改|调整|重做|重新设计)(?P<prefix>"+_PREFIX+
                  r")(?P<label>[a-z0-9\u4e00-\u9fff_-]{2,16}?)的?(?="+_ACTION+r")")

# A standalone 运动 can describe a sport, ability or presentation. Bind it
# only as a complete item in a list of design properties with a shared verb.
_LIST_ACTION = r"(?:动作|运动(?:轨迹|方式|规律|行程)?)"
_MEMBER = (r"(?:(?:原有|原来|原版|原先|当前|现有|之前|原|上一?版|r\d{1,4})的?){0,2}"
           r"(?:"+_LIST_ACTION+r"|设计|结构|内部结构|外观|造型|外形|尺寸|功能|供电|接线|走线|布线|电路|"
           r"接口|控制|固件|程序|装配|传动|布局|材料|配色|清单|采购清单|物料清单)")
_SEP = r"(?:、|以及|和|与|及)"
_LIST = re.compile(r"(?P<verb>"+_KEEP+r"|改变|修改|调整|重做|重新设计)?"
                   r"(?P<items>"+_MEMBER+r"(?:"+_SEP+_MEMBER+r"){1,24})"
                   r"(?:(?:均|都|全部)?(?P<tail>保持不变|不变|不动|不要改|不改|照旧|保持原样|和原来一样|"
                   r"(?:可以|允许|需要|要)(?:调整|改动|改变|修改|重做|换)|(?:无需|不必|不用|不再)保持不变))?$")


def _coordinated_action(clause):
    match = _LIST.search(clause)
    if not match:
        return clause
    verb, items, tail = match["verb"] or "", match["items"], match["tail"] or ""
    prefix = clause[:match.start()]
    if not verb and (not tail or prefix not in ("","请","要求","请让","让","将","把")):
        return clause
    members = re.split(_SEP,items)
    moving = [item for item in members if re.search(_LIST_ACTION+"$", item)]
    if not moving:
        return clause
    versions = set(re.findall(r"r\d{1,4}","、".join([members[0], *moving])))
    if len(versions)>1:
        return clause
    if tail in ("无需保持不变","不必保持不变","不用保持不变","不再保持不变"):
        return "无需保持动作"
    if tail.endswith("修改"):
        tail=tail[:-2]+"改"
    return prefix+verb+next(iter(versions),"")+"动作"+tail


def _named_action(clause, active):
    """Resolve a named movement only against an existing single-joint product."""
    design=(active or {}).get("design",{})
    joints=(design.get("motion") or {}).get("joints",[])
    if len(joints)!=1:
        return clause
    moving=set(joints[0].get("parts",[]))
    labels=[design.get("title","")]
    labels.extend(p.get("name","") for p in design.get("parts",[]) if p.get("id") in moving)
    labels.extend(r.get("text","") for r in active.get("requirements",[]) if r.get("revision")==1)
    labels=[re.sub(r"\s+","",v.lower()) for v in labels if isinstance(v,str)]
    def normalize(m):
        label=m["label"]
        if (re.search(r"部分|局部|其中|单独|仅|只要|可以|取消|不要|允许|调整|更换|改为|改成|不保留",label)
                or not any(label in v for v in labels)):
            return m[0]
        return m["verb"]+m["prefix"]
    return _NAMED.sub(normalize,clause)


def request(texts, base, *, active=None):
    """Return a revision, False for a release, or None for no instruction."""
    if not base:
        return None
    decision = None
    for text in texts:
        if _AUTO.fullmatch(text):
            continue
        for clause in re.split(r"[，,。；;！!\n]",re.sub(r"\s+","",text.lower())):
            if _QUESTION.search(clause):
                continue
            if active:
                clause=_named_action(clause,active)
            clause=_coordinated_action(clause)
            if _RELEASE.search(clause):
                decision = False
                continue
            match = _PRESERVE.search(clause)
            if match and not re.search(r"(?:不|无需|别|取消|不必|不用|不想|不要|不能|无需再)$",clause[:match.start()]):
                named = re.search(r"r(\d{1,4})",match.group())
                decision = int(named[1]) if named else base
                if not 1 <= decision <= base:
                    raise ValueError("要求保留动作的版号不在已发布范围内。")
            elif _CHANGE.search(clause) and not re.search(
                    r"(?:不|不要|别|不能|禁止|无需|无须|不用|不许|不必|不需要|不允许|不准)(?:再)?(?:改变|改|修改|变|调整|缩|减|增|加|放|降|换|重做)",clause):
                decision = False
    return decision


def _baseline(work, active):
    base = work["revision"]
    decision = request(work["requests"],base,active=active)
    if decision is not None:
        return decision
    # Once checked, a named lock must survive later changes to the product
    # title. The active report was read from the verified release.
    proof=active.get("motion_preservation") or {}
    if (proof.get("project") and proof["project"]==active.get("project")==work.get("project")
            and type(proof.get("revision")) is int and 1<=proof["revision"]<=base
            and active.get("revision")==base):
        return proof["revision"]
    # Recover the instruction from the revision it was issued for. Offline
    # rechecks and calibration generate fresh reports, not new movement goals.
    groups = {}
    for row in active.get("requirements",[]):
        groups.setdefault(row["revision"],[]).append(row["text"])
    for revision in sorted(groups,reverse=True):
        if 1 < revision <= base:
            decision = request(groups[revision],revision-1,active=active)
            if decision is not None:
                return decision
    return None


def _trajectory(report, stage):
    data = report["motion"]
    spec = data["spec"]
    if (spec != report["design"]["motion"] or not spec["joints"]
            or data["source_sha256"] != sha256((stage/"assembly.step").read_bytes()).hexdigest()):
        raise ValueError("运动记录与总装或声明不一致")
    frames = data["timeline"]
    if (len(frames) < spec["samples"] or frames[0]["fraction"] != 0 or frames[-1]["fraction"] != 1
            or any(a["fraction"] >= b["fraction"] for a,b in zip(frames,frames[1:]))):
        raise ValueError("运动采样不完整")
    if (any("time_law" in j for j in spec["joints"]) and
            not set(kinematics.sample_times(spec)) <= {frame["fraction"] for frame in frames}):
        raise ValueError("缺少起停区间或运动极值的采样")
    for frame in frames:
        values = [kinematics.value(j,frame["fraction"]) for j in spec["joints"]]
        if not all(math.isclose(a,b,abs_tol=1e-7) for a,b in zip(values,frame["values"],strict=True)):
            raise ValueError("时间轴和声明不一致")
    return dict(period_s=spec["period_s"],joints=deepcopy(spec["joints"]),assembly_sha256=data["source_sha256"])


_UNAVAILABLE = (OSError, ValueError, KeyError, TypeError, IndexError, ArithmeticError)


def inherit(work, active, store, state):
    """Only read a manifest-verified report from the same project, never model-supplied data."""
    work.pop("motion_preservation",None)
    revision = _baseline(work,active)
    if not revision:
        return
    policy = work["motion_preservation"] = dict(project=store.base.name,revision=revision)
    try:
        if revision > state["revision"] or not store.verify(state,revision)["ok"]:
            raise ValueError("原版无法核验")
        path = store.at(state,revision)
        report = json.loads((path/"engineering.json").read_bytes())
        if report["project"] != store.base.name or report["revision"] != revision:
            raise ValueError("工程或版本不一致")
        policy.update(release=state["history"][revision-1]["sha256"],**_trajectory(report,path))
    except _UNAVAILABLE:
        policy["pending"] = "原版总装、关节或时间轴证据不完整，不能确认保留了原动作。"


def _compare(old, new):
    """Compare per-part paths, independent of group order or axis parameterization."""
    failures, unknown = [], []
    def same(a,b):
        return math.isclose(a,b,rel_tol=1e-9,abs_tol=1e-7)
    def grouped(spec):
        return {part:j for j in spec["joints"] for part in j["parts"]}
    if not same(old["period_s"],new["period_s"]):
        failures.append(f"总时长从 {old['period_s']:g} 秒变为 {new['period_s']:g} 秒")
    current = grouped(new)
    for pid,a in sorted(grouped(old).items()):
        b = current.get(pid)
        if not b:
            failures.append(pid+" 不再执行原动作")
            continue
        if any(a[k]!=b[k] for k in ("kind","cycles","law")):
            failures.append(pid+" 的运动类型、往返次数或规律变化")
            continue
        if a.get("time_law")!=b.get("time_law"):
            failures.append(pid+" 的起停时间规律变化")
            continue
        rot = a["kind"]=="rotate"
        unit = "°" if rot else " mm"
        start,end = a["range"]
        x,y = b["range"]
        if not same(abs(end-start),abs(y-x)):
            failures.append(f"{pid} 行程从 {abs(end-start):g}{unit} 变为 {abs(y-x):g}{unit}")
            continue
        dot = sum(u*v for u,v in zip(a["axis"],b["axis"],strict=True))
        if not same(abs(dot),1):
            unknown.append(pid+" 轴线方向变化")
            continue
        if dot<0:
            x,y = -x,-y
        phase = math.remainder(b["phase"]-a["phase"],1)
        if a["law"]=="sine" and same(abs(phase),.5):
            x,y = y,x
        elif not same(phase,0):
            failures.append(pid+" 相位变化")
            continue
        if not same(end-start,y-x):
            failures.append(pid+" 运动方向反转")
            continue
        if not same(math.remainder(start-x,360) if rot else start-x,0):
            unknown.append(pid+" 的起始位置变化")
        if rot:
            offset = [u-v for u,v in zip(a["origin"],b["origin"],strict=True)]
            axial = sum(t*v for t,v in zip(offset,a["axis"]))
            if math.dist(offset,[axial*v for v in a["axis"]])>1e-5:
                unknown.append(pid+" 转轴位置变化")
    return failures,unknown


def review(work, report, stage):
    original = work.get("motion_preservation")
    if not original:
        return
    rev = original["revision"]
    parts = sorted({p for j in original.get("joints",[]) for p in j["parts"]})
    issues, pending = [], []
    if original.get("pending") or original["project"] != report["project"] or rev > report["base"]:
        pending.append(original.get("pending","工程或版号不符"))
    elif not (report["design"].get("motion") or {}).get("joints"):
        issues.append("原有运动关节已被取消")
    else:
        try:
            issues,pending = _compare(original,_trajectory(report,stage))
        except _UNAVAILABLE:
            pending.append("本版装配和动作采样尚未核实")
    status = "fail" if issues else "pending" if pending else "pass"
    detail = "、".join((issues+pending)[:6]) or "原运动件的轴线、行程、方向和节奏一致"
    if issues:
        detail += "。保留原动作并调整周围结构后重新检查"
    criterion = {k:original[k] for k in ("project","revision","release","assembly_sha256") if k in original}
    report["motion_preservation"] = {**criterion,"status":status,"parts":parts,"scope":_SCOPE,
                                     "conflicts":issues,"pending":pending}
    report["checks"].append(dict(id="motion/preserve",name="保留原有动作",parts=parts,status=status,
        value=None,unit="",criterion=criterion,detail=f"对照 r{rev:03d}，{detail}。"+_SCOPE))
