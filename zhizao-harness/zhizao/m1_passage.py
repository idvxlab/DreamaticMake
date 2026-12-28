"""Keep a requested reference-part clearance through changes to the assembly.

The reference remains a trial, never a selected SKU. Only a matching, explicit
size and instruction to use the previous trial can retain a rectangular sweep.
"""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import math
import re
from unicodedata import normalize

from . import m2_assets, m2_candidate_fit, m2_resources
from .m1_rules import digest
from .m1_store import _check

_SIZE=re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:毫米|mm)?\s*[x×*]\s*"
                 r"(\d+(?:\.\d+)?)(?:\s*(?:毫米|mm))?",re.I)
_PORT=r"包胶|插头|接插件|插接件|接头|工具|矩形通道|插拔通道"
_REF=re.compile(r"刚才|前面|上(?:一)?(?:轮|次)|之前|刚(?:试|测)|该参考|这(?:个|块|款|件)参考")
_USE=re.compile(r"按|沿用|保持|保留|采用|用上|换[成上]|改到|设计成|必须|需要")
_QUESTION=re.compile(r"如果|是否|能否|可否|假[设如]|[?？]|吗(?:$|[，,。;；\s])")
_CLAUSE=re.compile(r"[,，。;；!\n]")
_NEG=re.compile(r"不要|(?<![识区特])别|不用|不按|不必|无需|不再|不需|不保留|不沿用|不采用|放弃|取消|解除")
_VETO=re.compile(r"(?:请|先|暂时|千万)?(?:不要|别|不用|不必|无需|不再|不需要)(?:这样做|执行|操作|这么做)?$")
_ACTION=re.compile(r"直插|插[入拔进]|抽出|进出|通道|插得进")
_MAX=4


def _section(text):
    """Accept one two-dimensional section, in mm or with implicit units."""
    matches=list(_SIZE.finditer(text))
    if len(matches)!=1:
        return None
    hit=matches[0]
    left,right=text[:hit.start()].rstrip(),text[hit.end():].lstrip()
    if (re.search(r"[x×*+-]$",left,re.I) or
            re.match(r"""[a-zA-Z×*μµ"'′″]|厘米|公分|英[寸尺]|分米|微米|纳米|米|寸""",right)):
        return None
    if not (re.match(r"(?:的\s*)?(?:"+_PORT+")",right) or
            re.search(r"(?:"+_PORT+r")(?:尺寸|截面|上限|宽高|为|按|用|\s){0,5}$",left)):
        return None
    size=list(map(float,hit.groups()))
    return size if min(size)>.001 and max(size)<=10000 else None


def requested(text):
    text=normalize("NFKC",text)
    if _QUESTION.search(text):
        return None
    # A separate restriction on shopping or replacing a board does not
    # negate the requested passage. Never borrow a cue from a negated clause.
    positive=[]
    for clause in _CLAUSE.split(text):
        if _NEG.search(clause):
            if (_VETO.fullmatch(clause.strip()) or _REF.search(clause) or _SIZE.search(clause) or _ACTION.search(clause)
                    or re.search(_PORT,clause) or re.search(r"放弃|取消|解除|不按|不沿用|不采用|不保留",clause)):
                return None
        else:
            positive.append(clause)
    text=",".join(positive)
    if _REF.search(text) and _USE.search(text) and _ACTION.search(text):
        return _section(text)
    return None


def _pose(part):
    return dict(offset=part["offset"],rotation=part.get("rotation",[0,0,0]))


def _face(row,size):
    """A probe of empty space or a detached segment cannot establish the port."""
    if row["part"] not in row["contacts"]:
        return None
    lo,hi=row["probe"][:3],row["probe"][3:]
    dims=[b-a for a,b in zip(lo,hi)]
    body=row["candidate_mm"]
    hits=[]
    for i in range(3):
        axes=[j for j in range(3) if j!=i]
        if not all(abs(v-w)<1e-6 for v,w in zip(sorted(size),sorted(dims[j] for j in axes))):
            continue
        sign=-1 if abs(hi[i]-body["min"][i])<1e-5 else 1 if abs(lo[i]-body["max"][i])<1e-5 else 0
        if not sign:
            continue
        if abs(dims[axes[0]]-size[0])>1e-6:
            axes.reverse()
        hits.append((sign*(i+1),axes[0]))
    return hits[0] if len(hits)==1 else None


def adopt(active,rows,size):
    """A user's size selects a single attached, previously observed envelope."""
    hits={}
    for r in rows:
        face=_face(r,size)
        if not face:
            continue
        axis,width=face
        p=next(p for p in active["design"]["parts"] if p["id"]==r["part"])
        spec=dict(part=r["part"],source_project=r["project"],source_revision=r["revision"],source_assembly=r["assembly_sha256"],
                  candidate=r["candidate"],candidate_sha256=r["candidate_sha256"],
                  reference_only=r["reference_only"],section_mm=size,axis=axis,width=width,
                  probe=r["probe"],carrier=_pose(p),carrier_code=digest(p["code"]),
                  model=_pose(r))
        # A local segment and a longer test from the same port describe the
        # same route. Different starts, cross-sections or poses stay ambiguous.
        i=abs(axis)-1
        end=i if axis<0 else i+3
        fixed=spec["probe"].copy()
        fixed[end]=None
        key=digest(dict(spec,probe=fixed))
        length=abs(spec["probe"][i+3]-spec["probe"][i])
        if key not in hits or length>hits[key][0]:
            hits[key]=(length,dict(spec,id=digest(spec)[:16],receipt=r["receipt"],result_sha256=r["result_sha256"]))
    return next(iter(hits.values()))[1] if len(hits)==1 else None


def _released(text,existing):
    """Remove only an explicitly named, unambiguous section, never a planner omission."""
    text=normalize("NFKC",text)
    if _QUESTION.search(text) or "可以" in text or len(_SIZE.findall(text))!=1:
        return None
    clauses=[c.strip() for c in _CLAUSE.split(text) if c.strip()]
    if any(_VETO.fullmatch(c) for c in clauses):
        return None
    clauses=[c for c in clauses if _ACTION.search(c) or re.search(_PORT,c) or _SIZE.search(c)]
    if len(clauses)!=1:
        return None
    match=re.fullmatch(r"(?:请\s*)?(?:取消|解除|不再保留|放弃)(.{1,44}通道(?:约束|要求|检查|限制))",clauses[0])
    if not match or _NEG.search(match[1]) or re.search(r"保留|保持|沿用|改成|改为",match[1]):
        return None
    size=_section(match[1])
    hits=[p for p in existing if p["section_mm"]==size]
    return hits[0] if len(hits)==1 else None


def _same_route(a,b):
    """Compare in the carrier's translated frame, never by section alone."""
    for key in ("part","carrier_code","candidate","candidate_sha256","reference_only","section_mm","axis","width"):
        if a[key]!=b[key]:
            return False
    if any(a[k]["rotation"]!=b[k]["rotation"] for k in ("carrier","model")):
        return False
    # The outside endpoint can vary with the length of the initial probe.
    # Every build extends the sweep beyond the assembly independently.
    end=abs(a["axis"])-1+(3 if a["axis"]>0 else 0)
    delta=[y-x for x,y in zip(a["carrier"]["offset"],b["carrier"]["offset"])]
    for i,(x,y) in enumerate(zip(a["probe"]+a["model"]["offset"],b["probe"]+b["model"]["offset"])):
        if i!=end and abs((y-x)-delta[i%3])>1e-7:
            return False
    return True


def _retain(existing,fresh):
    # Keep the original signed criterion and stable check ID when equivalent.
    matches=[p for p in existing if _same_route(p,fresh)]
    if not matches:
        return existing+[fresh]
    return [p for p in existing if p is matches[0] or p not in matches]


def prepare(store,state,active,work):
    """Collect evidence once at the instruction boundary, never on each model call."""
    from . import m1_prior_trials
    text=work["requests"][-1]
    rows=m1_prior_trials.recent(store,state,active) if _REF.search(text) else []
    if rows:
        work["prior_trials"]=rows
    if work.get("readonly"):
        return
    existing=deepcopy(work.get("passages",active.get("design",{}).get("passages",[])))
    release=_released(text,existing)
    if release:
        work["passages"]=[item for item in existing if item!=release]
        work.pop("passage_unresolved",None)
        return
    size=requested(text)
    if size and active and (rows or "passages" in work or "prior_trials" in work or
            any(t.get("probe_trial") is True for t in (state.get("last_run") or {}).get("tools",[]))):
        fresh=adopt(active,rows,size)
        if fresh:
            existing=_retain(existing,fresh)
            work.pop("passage_unresolved",None)
        elif not any(item["section_mm"]==size for item in existing):
            work["passage_unresolved"]=size
    if existing:
        work["passages"]=existing


def recover(store,state,active):
    from . import m1_prior_trials
    work=state["work"]
    size=work.get("passage_unresolved")
    if size:
        fresh=adopt(active,m1_prior_trials.current(store,state,active,work),size)
        if fresh:
            work["passages"]=_retain(work.get("passages",[]),fresh)
            work.pop("passage_unresolved")


def _key(spec):
    return digest({k:v for k,v in spec.items() if k not in ("id","receipt","result_sha256")})[:16]


def _manual_rules(work):
    """Older declarations used the releasing project as an implicit origin."""
    items=work["manual"]["passages"]
    if not isinstance(items,list) or len(items)>_MAX or not all(isinstance(p,dict) for p in items):
        raise ValueError("复建文件的通道格式不完整。")
    missing=[i for i,p in enumerate(items) if "source_project" not in p and
             type(p.get("source_revision")) is int and p["source_revision"]>work["revision"]+1]
    if not missing:
        return items
    from . import m1_rebuild
    root=Path(work["manual_root"])
    released=m1_rebuild.original(root,work["manual"])
    if not released:
        raise ValueError("早期通道记录缺少来源工程，请从原项目已发布的设计复建。")
    source,_=released
    if source["project"].casefold()==work["project"].casefold():
        raise ValueError("通道来源工程、版本或设计无法核对。")
    verify(source,{},root)
    migrated=deepcopy(items)
    for i in missing:
        migrated[i]["source_project"]=source["project"]
        migrated[i]["id"]=_key(migrated[i])
    return migrated


def configure(active,work,design):
    """An ordinary model decision cannot edit or remove a retained inspection."""
    rules=work.get("passages",active.get("design",{}).get("passages",[]))
    if work.get("manual") and work["manual"].get("passages"):
        extra=_manual_rules(work)
        if rules and rules!=extra:
            raise ValueError("复建文件的通道条件与本项目不一致。")
        rules=extra
        work["passages"]=deepcopy(rules)
    if work.get("passage_unresolved"):
        raise ValueError("未找到唯一的同版试排通道。请先对本版入口重做参考件试排，再按对应截面改版。")
    if not rules:
        design.pop("passages",None)
        return
    if not isinstance(rules,list) or len(rules)>_MAX:
        raise ValueError("需分批复核通道，本次保留通道超过检查上限。")
    keys=set()
    for spec in rules:
        if not isinstance(spec,dict) or not isinstance(spec.get("candidate"),str):
            raise ValueError("通道格式不完整。")
        key=_key(spec)
        if key!=spec["id"] or key in keys or not m2_resources.HASH.fullmatch(spec["candidate"]):
            raise ValueError("通道来源重复或内容不完整。")
        keys.add(key)
    design["passages"]=deepcopy(rules)


def _model(store,work,folder,previous,spec):
    ident=spec["candidate"]
    base=Path(work["manual_root"]) if work.get("manual_root") else previous
    root=base/"passage-models" if base else None
    compact=False
    if root and (root.exists() or root.is_symlink()):
        _check(root,directory=True)
        short=m2_assets._asset_dir(root,ident,True)
        compact=short.exists() or short.is_symlink()
    if not compact and (not root or not (root/ident).exists()):
        root=m2_resources.asset_folder(store,ident)
    record,files=m2_assets._packet(root,ident,compact=compact)
    if (record["step_sha256"]!=spec["candidate_sha256"] or
            m2_assets.reference_only(record)!=spec["reference_only"]):
        raise ValueError("通道引用模型或其适用范围已变化。")
    m2_assets._put(folder/"passage-models",record,files,compact=True)
    return record,files["model.step"]


def _baseline(work,previous,active,spec,record,step,args):
    """Measure the same reference on the starting assembly, once per instruction."""
    if not previous or not active or work.get("manual") or work.get("regenerate"):
        return None
    base=(active.get("motion") or {}).get("source_sha256")
    part=next((p for p in active["design"]["parts"] if p["id"]==spec["part"]),None)
    if not base or not part or digest(part["code"])!=spec["carrier_code"]:
        return None
    key=digest([spec,base,active["project"],active["revision"]])
    cache=work.setdefault("baseline_seats",{})
    if key not in cache:
        cache[key]=None
        try:
            trial=m2_candidate_fit.compare(previous,active,record,step,args,follow=spec)
            old=trial["poses"][0].get("reference_seat") or {}
            if old.get("status")=="measured" and old.get("assembly_sha256")==base==trial["assembly_sha256"]:
                cache[key]=dict(old,revision=active["revision"])
        except (OSError,ValueError,RuntimeError,TimeoutError,KeyError,IndexError,TypeError):
            # A baseline is optional. The current assembly must still pass its own checks.
            pass
    return cache[key]


def _evaluate(store,work,folder,previous,report,spec,row,active):
    part=next((p for p in report["design"]["parts"] if p["id"]==spec["part"]),None)
    if not part or digest(part["code"])!=spec["carrier_code"]:
        return "原件或局部定位依据已变化。请保留原件局部基准，用装配位姿移动它，或按新零件重新试排。"
    record,step=_model(store,work,folder,previous,spec)
    args=dict(a=spec["part"],candidate=spec["candidate"],probe=spec["probe"],**spec["model"])
    result=m2_candidate_fit.compare(folder,report,record,step,args,follow=spec)
    pose=result["poses"][0]
    box=pose.get("probe",{})
    if not box.get("complete") or result["assembly_sha256"]!=row["assembly_sha256"]:
        return "整机或插拔路径的逐件检查未完成，需重新核对。"
    if seat:=pose.get("reference_seat"):
        row["reference_seat"]=seat
        if seat["status"]=="measured" and (old:=_baseline(work,previous,active,spec,record,step,args)):
            row["baseline_seat"]=old
    for key in ("start_mm","direction","width_axis","travel_mm","nearest_other_mm"):
        row[key]=box[key]
    target=spec["part"]
    row.update(target_contact=target in box["contacts"],blockers=sorted(set(box["blockers"])-{target}),
               contacts=sorted(set(box["contacts"])-{target}),pairs=box["pairs"],
               candidate_clearance_mm=pose["comparison"]["min_distance_mm"])
    if pose["assessment"] in ("interference","over_reservation","whole_part_mismatch","insufficient_gap"):
        return "参考件本体需重新排布。"+pose["note"]
    if not row["target_contact"]:
        return "通道起点未贴合参考件端面，不能确认插拔位置。"
    if row["blockers"]:
        return "插拔通道与 "+"、".join(row["blockers"])+" 相交，请调整内件、支承或开口后复查。"
    if row["contacts"] or not math.isfinite(row["nearest_other_mm"]) or row["nearest_other_mm"]<=1e-6:
        return "插拔通道没有留出净距，请核对接触部位。"
    row["status"]="pass"
    return f"假设通道仅贴合参考件，与其余零件最近相距 {row['nearest_other_mm']:.5g} mm。未验证真实插头、插合深度和公差。"


def review(store,work,folder,previous,report,*,active=None):
    specs=report["design"].get("passages")
    if not specs:
        return
    assembly=sha256((folder/"assembly.step").read_bytes()).hexdigest()
    rows=report["passage_checks"]=[]
    for spec in specs:
        row={k:spec[k] for k in ("id","section_mm","part","reference_only","source_revision","candidate_sha256")}
        row.update(assembly_sha256=assembly,revision=report["revision"],criterion_sha256=digest(spec),
                   status="fail",nearest_other_mm=None,target_contact=False,blockers=[],contacts=[])
        row["detail"]=_evaluate(store,work,folder,previous,report,spec,row,active)
        volume=max((p["intersection_mm3"] for p in row.get("pairs",[]) if
                    p["part"]!=spec["part"] and p["status"]=="interference"),default=None)
        rows.append(row)
        w,h=spec["section_mm"]
        report["checks"].append(dict(id="passage/"+spec["id"],name=f"{spec['part']} · {w:g} × {h:g} mm 直插通道",
            status=row["status"],detail=row["detail"],unit="mm",value=row["nearest_other_mm"],
            parts=sorted(report["measurements"]["parts"]),criterion=row["criterion_sha256"],
            **({"max_intersection_mm3":volume} if volume is not None else {}),
            source="用户指定截面，参考模型试排位置为设计假设"))


def verify(report,work,folder):
    specs=report["design"].get("passages",[])
    rows=report.get("passage_checks",[])
    if not specs and not rows and not work.get("passages"):
        return
    if work.get("passages",specs)!=specs or len(rows)!=len(specs):
        raise ValueError("保留的通道条件与候选版本不一致。")
    assembly=sha256((folder/"assembly.step").read_bytes()).hexdigest()
    from . import m6_passage_guide
    m6_passage_guide.records(report,assembly)
    for spec,row in zip(specs,rows):
        if (row["id"]!=spec["id"] or row["criterion_sha256"]!=digest(spec) or
                row["revision"]!=report["revision"] or row["assembly_sha256"]!=assembly
                or row["status"]!="pass" or row["target_contact"] is not True
                or row["blockers"] or row["contacts"] or not row["nearest_other_mm"]>1e-6):
            raise ValueError("通道复验记录缺失、过期或未通过。")
