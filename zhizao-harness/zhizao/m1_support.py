"""Bind full planar support to a part, then ask the STEP worker for fresh evidence."""
from hashlib import sha256
from math import isfinite, prod
import re
import unicodedata

from . import m1_support_solids
from .m6_types import ident, num, obj, seq


GUIDE="""
明确要求矩形平底整面承托时，在对应 slot 加 base_support，格式 {"size_mm":[底面长,底面宽],"through":"可选的单层垫片ID"}。mount 指最终托面所在件。直接贴合省略 through，隔层要建出实体和上下贴合关系。只核对装配中水平的矩形底面。核对 coordination.support_checks，缺口、悬空或只有投影覆盖要调整支架、位置或中间层并重建，不能缩小要求或取消检查。用户指定的整件外形是设计要求，不是实物或商品证据。
"""


def normalize(value,part,mount):
    obj(value,"size_mm through","整面承托")
    size=[num(n,"承托矩形长宽 mm",.01,10000) for n in seq(value.get("size_mm"),2,"矩形长宽",2)]
    result={"size_mm":size}
    if "through" in value:
        layer=ident(value["through"])
        if layer in (part,mount):
            raise ValueError("承托中间层须为独立的零件 ID")
        result["through"]=layer
    return result


# Only explicit bottom footprints in a positive instruction are interpreted.
# In particular, the last two axes of an envelope do not describe its base.
_FOOT=re.compile(r"(?<![\d.x×*])(\d{1,5}(?:\.\d+)?)(mm|毫米|cm|厘米)?[x×*]"
                 r"(\d{1,5}(?:\.\d+)?)(mm|毫米|cm|厘米)?(?![\d.x×*])")
_BASE=re.compile(r"平底|底面|底部平面|底板下表面")
_FULL=re.compile(r"(?:完整|完全|整面|全部|全面|全程|整个底面|整块底面|全底面)(?:地|都|要|应|必须|有|得到|被|受到)*"
                 r"(?:托住|托起|承托|支承|支撑|贴合)|(?:托住|承托|支承|支撑)(?:整个|完整的?|全部)(?:平底|底面)")
_SOFT=re.compile(r"不(?:必|用|需要|要求|再|要|能|强求)|无须|无需|取消|放弃|尽量|如果|假如|是否|能否|可否|建议|[?？]")
_RELEASE=re.compile(r"(?:不再要求|不需要|取消|无需|免去|不必|不用|放弃)(?:要求|对|的|这个|该|原有|原来|模块|零件|平底|底面)*"
                    r"(?:整面|完整|全面|全底面|整个底面)(?:承托|支承|支撑|托住|贴合)")


def _clauses(text):
    clean=re.sub(r"[ \t]+","",unicodedata.normalize("NFKC",text).casefold())
    for clause in re.split(r"[,;。!\n]",clean):
        if _RELEASE.search(clause) and not re.search("如果|假如|是否|能否|可否|尽量|建议|[?？]",clause):
            yield clause,None
            continue
        if _SOFT.search(clause) or not (_FULL.search(clause) and _BASE.search(clause)):
            continue
        for match in _FOOT.finditer(clause):
            if not (re.match(r"(?:的)?(?:平底|底面|底部平面|底板下表面)",clause[match.end():]) or
                    re.search(r"(?:平底|底面|底部平面|底板下表面)(?:长宽|尺寸|为|是|按|:|的)*$",clause[:match.start()])):
                continue
            # A bare pair inherits millimetres only when the same brief uses mm.
            if not match[2] and not match[4] and (not re.search("毫米|mm",clean) or re.search("厘米|cm",clean)):
                continue
            dims=[float(match[i])*(10 if (match[i+1] or match[4]) in ("cm","厘米") else 1) for i in (1,3)]
            if min(dims)>=.01 and max(dims)<=10000:
                yield clause,dims


def _same(a,b):
    return len(a)==len(b)==2 and all(abs(x-y)<1e-6 for x,y in zip(sorted(a),sorted(b)))


def _tokens(clause,ids):
    return {p for p in ids if re.search(r"(?<![a-z0-9_])"+re.escape(p.casefold())+r"(?![a-z0-9_])",clause)}


def _requirements(work,report,slots,active):
    """Carry forward intent, never the old geometric verdict or an inferred layer."""
    specs={}
    errors=[]
    prior=(active or {}).get("integration") or {}
    previous=report["revision"]-1
    trusted=(previous>0 and previous==work.get("revision")==prior.get("revision")==(active or {}).get("revision")
             and report["project"]==work.get("project")==prior.get("project")==active.get("project"))
    if trusted:
        for row in prior.get("support_checks",[]):
            if row.get("basis")=="用户设计要求" and row.get("project")==report["project"] and row.get("revision")==previous:
                specs[row["part"]]={k:row[k] for k in ("size_mm","source_revision","request_sha256","basis")}
    named={slot["part"]:slot["base_support"] for slot in slots if slot.get("base_support")}
    released=set()
    # This also covers releases created before the full-support check existed.
    requests=[(report["revision"],t) for t in work.get("requests",[])]
    if trusted and "support_checks" not in prior:
        requests=[(r["revision"],r["text"]) for r in active.get("requirements",[])
                  if type(r.get("revision")) is int and 0<r["revision"]<=previous]+requests
    for rev,text in requests:
        key=sha256(text.encode("utf-8")).hexdigest()
        for clause,dims in _clauses(text):
            if dims is None:
                ids=_tokens(clause,set(specs)|set(named))
                # A global instruction is unambiguous only with a single binding.
                if not ids and len(set(specs)|set(named))==1 and _RELEASE.fullmatch(clause.removeprefix("请")):
                    ids=set(specs)|set(named)
                for pid in ids:
                    specs.pop(pid,None)
                    released.add(pid)
                continue
            candidates=set()
            for slot in slots:
                pin=slot.get("user_envelope") or {}
                if (pin.get("source_revision")==rev and pin.get("request_sha256")==key and
                        pin.get("part")==slot["part"] and _same(pin["local_mm"][:2],dims)):
                    candidates.add(slot["part"])
            ids=_tokens(clause,{s["part"] for s in slots})
            if ids:
                candidates=ids
            if not candidates:
                candidates={pid for pid,decl in named.items() if _same(decl["size_mm"],dims)}
            if len(candidates)!=1:
                errors.append(dict(id=f"support/unbound/{len(errors)}",parts=sorted(candidates),
                    name="整面承托对象待确定",summary=f"{dims[0]:g} × {dims[1]:g} mm 的平底还没有唯一对应的器件。",
                    action="核对原始要求，在实际承托的器件 slot 中声明 base_support.size_mm，不能用预留尺寸推断。"))
                continue
            pid=next(iter(candidates))
            released.discard(pid)
            specs[pid]=dict(size_mm=dims,source_revision=rev,request_sha256=key,basis="用户设计要求")
    for pid,decl in named.items():
        if pid not in released:
            specs.setdefault(pid,dict(size_mm=decl["size_mm"],source_revision=report["revision"],
                                     request_sha256=None,basis="设计声明"))
    return specs,errors


def _contact(design,pid,mount,decl):
    """Infer a single layer only from two distinct declared flush Z interfaces."""
    edges={}
    for mate in design.get("mates",[]):
        if mate.get("kind") not in ("gap","face") or mate.get("axis")!="z":
            continue
        a,b=mate["a"],mate["b"]
        edges.setdefault(frozenset((a,b)),set()).add(mate.get("value",0))
    gaps=edges.get(frozenset((pid,mount)),set())
    gap=next(iter(gaps)) if len(gaps)==1 else None
    through=decl.get("through")
    if through is None and gap!=0:
        layers={p["id"] for p in design.get("parts",[]) if p["id"] not in (pid,mount)
                and all(edges.get(frozenset((p["id"],other)))=={0} for other in (pid,mount))}
        if len(layers)==1:
            through=next(iter(layers))
    return through,gap


def _valid(result,pid,spec):
    if not (isinstance(result,dict) and result.get("part")==pid and result.get("mount")==spec["mount"]
            and result.get("through")==spec["through"] and result.get("size_mm")==spec["size_mm"]
            and result.get("status") in ("unknown","projected","pass","fail")
            and result.get("required_mm2")==prod(spec["size_mm"]) and isinstance(result.get("reason"),str)):
        return False
    if result["status"]=="pass":
        fields=["base_missing_mm2","mount_missing_mm2","missing_mm2"]
        if spec["through"]:
            fields.extend(("through_top_missing_mm2","through_bottom_missing_mm2"))
        gap=result.get("gap_mm")
        return (all(result.get(k)==0 for k in fields) and type(gap) in (float,int) and isfinite(gap)
                and gap>=0 and (bool(spec["through"]) or gap<=1e-6)
                and (spec["gap_mm"] is None or abs(gap-spec["gap_mm"])<=1e-6))
    return True


def review(work,report,slots,stage,active):
    specs,tasks=_requirements(work,report,slots,active)
    inputs={}
    indexed={slot["part"]:slot for slot in slots}
    issues={}
    for pid,req in specs.items():
        if pid not in indexed:
            tasks.append(dict(id="support/"+pid,name=pid+" 缺少承托对象",parts=[pid],
                summary=f"{pid} 已要求完整承托，缺少原器件。",action="恢复原器件的 ID、底面尺寸和安装件后复查。"))
            continue
        slot=indexed[pid]
        decl=slot.get("base_support",{})
        if decl and not _same(decl["size_mm"],req["size_mm"]):
            issues[pid]="声明的承托尺寸与用户要求不一致。"
        through,gap=_contact(report["design"],pid,slot["mount"],decl)
        inputs[pid]=dict(size_mm=req["size_mm"],mount=slot["mount"],through=through,gap_mm=gap)
    if not inputs:
        return [],tasks
    tested=m1_support_solids.screen_many(stage,report["measurements"],inputs) if stage is not None else {}
    rows=[]
    for pid,spec in inputs.items():
        result=tested.get(pid)
        if not _valid(result,pid,spec):
            result=dict(part=pid,mount=spec["mount"],through=spec["through"],status="unknown",missing_mm2=None,
                        required_mm2=prod(spec["size_mm"]),gap_mm=None,reason="缺少本版有效的 STEP 整面承托读回。")
        row=dict(result,**specs[pid],revision=report["revision"],project=report["project"])
        if pid in issues:
            row.update(status="fail",reason=issues[pid]+row["reason"])
        rows.append(row)
        ids=[pid,*([spec["through"]] if spec["through"] else []),spec["mount"]]
        status=row["status"]
        area=row["missing_mm2"]
        detail=row["reason"]+(f" 缺少覆盖 {area:g} mm²。" if area is not None and area>0 else "")
        name=pid+" 的矩形底面完整承托"
        criterion=dict(size_mm=sorted(spec["size_mm"]),source=specs[pid]["request_sha256"],basis=specs[pid]["basis"])
        report.setdefault("checks",[]).append(dict(id="support/"+pid,name=name,parts=ids,criterion=criterion,
            status=status if status in ("pass","fail") else "pending",value=area,unit="mm²",detail=detail))
        if status!="pass":
            tasks.append(dict(id="support/"+pid,name=name,parts=ids,summary=pid+" 整面承托待修正。"+detail,
                action="保留用户要求的底面尺寸，核对水平托面、缺口和位置。若有中间层，独立建模，在 base_support.through 指明并检查两面贴合。"))
    return rows,tasks
