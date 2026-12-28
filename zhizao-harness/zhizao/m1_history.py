"""Bounded, project-local records of failed digital checks and matching rechecks."""
from copy import deepcopy

from .m1_rules import digest


def retained(rows,project):
    return deepcopy([r for r in rows if project and r.get("project")==project][-16:])


def _basis(work,sizes,parts):
    pins=work.get("decision_pins") or {}
    refs={p:[pins.get(p),sizes.get(p)] for p in parts if p in pins or p in sizes}
    return digest(refs) if refs else None


def _inputs(work,parts):
    design=work.get("draft") or {}
    models=[p for p in design.get("parts",[]) if p["id"] in parts]
    motion=design.get("motion") or {}
    return {"几何与位姿":digest({p["id"]:[p.get(k) for k in ("code","rotation","offset")] for p in models}),
            "外观":digest([design.get("appearance"),design.get("visual"),{p["id"]:p.get("color") for p in models}]),
            "装配路径":digest([motion.get("insertions"),motion.get("tools")]),
            "运动":digest(motion.get("joints")),
            "配合":digest([m for m in design.get("mates",[]) if {m["a"],m["b"]}.intersection(parts)]),
            "安装布局":digest((work.get("layout") or {}).get("slots")),
            "机电配置":digest(design.get("systems"))}


def _approaches(work,parts):
    """Small per-part snapshots, with no CAD code, page contents or photographs."""
    motion=(work.get("draft") or {}).get("motion") or {}
    data={}
    for field,kind in (("insertions","装入"),("tools","工具")):
        for row in motion.get(field,[]):
            pid=row["part"]
            if pid not in parts:
                continue
            key=kind+"/"+pid
            against=sorted(row.get("against",[]))
            sample={k:row[k] for k in ("from","at","axis","radius","length","inner_radius") if k in row}
            sample.update(against=against[:6],obstacles=len(against))
            data.setdefault(key,[]).append(sample)
            if sum(map(len,data.values()))>=24:
                return data
    return data


def identity(check,key,work,sizes):
    """Keep old named checks comparable when there is no new evidence attached."""
    if not key:
        return None
    parts=sorted(check.get("parts",[]))
    design=work.get("draft") or {}
    for prefix in ("mate/","system/fasteners/"):
        if not key.startswith(prefix):
            continue
        i=key[len(prefix):].split("/")[0]
        if not i.isdigit() or int(i)>=len(design.get("mates",[])):
            return None
        mate=design["mates"][int(i)]
        method=None
        if prefix=="system/fasteners/":
            rows=(design.get("systems") or {}).get("fasteners",[])
            method=next(([r.get("kind"),r.get("head")] for r in rows if r.get("mate")==int(i)),None)
        key=prefix+digest([parts,mate,method])
        break
    basis=_basis(work,sizes,parts)
    if basis:
        return "interface/"+digest([key,parts,basis])
    return key


def _alternative(rows,work,checks,sizes,stamp):
    """Link different, checked plans without treating the failed plan as repaired."""
    from .m1_completion import comparison_key
    old=[r for r in rows if r.get("check")=="motion/sequence" and r["result"]=="failed"
         and r.get("approaches") and r["project"]==work.get("project")]
    if not old:
        return
    design=work.get("draft") or {}
    motion=design.get("motion") or {}
    parts=sorted(p["id"] for p in design.get("parts",[]))
    targets={"motion/sequence":parts}
    for field,prefix in (("insertions","insert"),("tools","tool")):
        for i,path in enumerate(motion.get(field,[])):
            targets[f"motion/{prefix}{i}"]=sorted([path["part"],*path.get("against",[])])
    found=[c for c in checks if c["id"]=="motion/sequence" or
           any(c["id"].startswith(p) and c["id"][len(p):].isdigit() for p in ("motion/insert","motion/tool"))]
    if (not parts or not 2<=len(targets)<=25 or len(found)!=len(targets)
            or {c["id"] for c in found}!=set(targets)
            or any(c["status"]!="pass" or sorted(c.get("parts",[]))!=targets[c["id"]] for c in found)):
        return
    sequence=next(c for c in found if c["id"]=="motion/sequence")
    key=identity(sequence,comparison_key(sequence,design),work,sizes)
    after=_approaches(work,parts)
    for row in old:
        before=row["approaches"]
        if (row["key"]==key or row["parts"]!=parts or row["basis"]!=_basis(work,sizes,parts)
                or before.keys()!=after.keys() or row["failed_at"]["revision"]>stamp["revision"]):
            continue
        # A bounded legacy snapshot can omit paths. Reconstruct the strict
        # identity including multiplicities to reject incomplete evidence.
        original={field:[{"part":k.split("/",1)[1]} for k,v in before.items()
                         if k.startswith(prefix) for _ in v]
                  for field,prefix in (("insertions","装入/"),("tools","工具/"))}
        original_key=comparison_key(sequence,{"motion":original})
        if identity(sequence,original_key,work,sizes)!=row["key"]:
            continue
        changes=[]
        for k in sorted(before,key=lambda k:(len(before[k])==len(after[k]),k)):
            if before[k]!=after[k]:
                changes.append(dict(operation=k,before=before[k][:3],after=after[k][:3],
                                    before_count=len(before[k]),after_count=len(after[k])))
        inputs=_inputs(work,parts)
        if not changes or row.get("alternative",{}).get("inputs")==inputs:
            continue
        row["alternative"]=dict(checked_at=stamp,inputs=inputs,path_changes=changes[:3],
                                scope="替代方案的装入、工具与顺序检查通过。原方案失败结论保留，新版须重新检查。")


def inherit(work,active,sizes):
    """Recover missing alternatives from the host-verified current release, in memory only."""
    project=work.get("project")
    prior=active["integration"]
    rows=retained(prior.get("lessons",[]),project)
    revision=work.get("revision")
    motion=active.get("motion") or {}
    source=motion.get("source_sha256")
    if (rows and type(revision) is int and active.get("project")==prior.get("project")==project
            and active.get("revision")==prior.get("revision")==revision
            and active.get("base")==revision-1 and source
            and (active.get("appearance") or {}).get("sha256",source)==source
            and motion.get("spec") and motion["spec"]==active.get("design",{}).get("motion")
            and (motion.get("sequence") or {}).get("status")=="ordered"
            and motion.get("checks") and all(c in active.get("checks",[]) for c in motion["checks"])):
        published=dict(project=project,draft=active["design"],layout=prior.get("layout"),
                       decision_pins=active.get("interfaces",{}))
        _alternative(rows,published,motion["checks"],sizes,dict(revision=revision,base=active["base"]))
    return rows


def record(work,checks,evidence,sizes,revision):
    project=work.get("project")
    if not project:
        return
    lessons=retained(work.get("lessons",[]),project)
    by_id={r["key"]:r for r in lessons}
    stamp=dict(revision=revision,base=work["revision"],attempt=work.get("attempt",0))
    for c in checks:
        key=evidence[c["id"]]
        if not key or not c["id"].startswith(("motion/","appearance/","mate/","overlap|","system/fasteners/")):
            continue
        parts=sorted(c.get("parts",[]))
        if not parts:
            continue
        prior=by_id.get(key)
        if c["status"]=="pass" and prior and prior["result"]=="failed" and prior["parts"]==parts:
            inputs=_inputs(work,parts)
            changes=[k for k in inputs if inputs[k]!=prior["inputs"].get(k)]
            if "装配路径" in changes and "approaches" in prior:
                before=prior.pop("approaches")
                after=_approaches(work,parts)
                # Only compare the same part and operation. The record shows
                # observed changes between builds without inferring causality.
                prior["path_changes"]=[dict(operation=k,before=before[k][0],after=after[k][0])
                    for k in sorted(before.keys() & after.keys())
                    if len(before[k])==len(after[k])==1 and before[k]!=after[k]][:3]
            prior.pop("approaches",None)
            prior.pop("alternative",None)
            prior.update(result="resolved",resolved_by=c["id"],resolved_at=stamp,
                         changes=changes,inputs=inputs,
                         adjustment=str((work.get("layout") or {}).get("reason") or "")[:180])
            lessons.remove(prior)
            lessons.append(prior)
        elif c["status"]=="fail":
            if prior:
                if prior["result"]=="failed":
                    continue
                lessons.remove(prior)
            row=dict(project=project,key=key,check=c["id"],name=str(c.get("name",""))[:120],
                     parts=parts,failed_at=stamp,result="failed",cause=str(c.get("detail",""))[:220],
                     decision=str((work.get("layout") or {}).get("reason") or "")[:180],
                     basis=_basis(work,sizes,parts),inputs=_inputs(work,parts))
            if c["id"].startswith("motion/"):
                row["approaches"]=_approaches(work,parts)
            lessons.append(row)
            by_id[key]=row
    _alternative(lessons,work,checks,sizes,stamp)
    work["lessons"]=lessons[-16:]


def recall(work,sizes,recheck):
    """Pass concise guidance to the planner, never a success for the new build."""
    rows=retained(work.get("lessons",[]),work.get("project"))
    affected={pid for item in recheck.values() for pid in item["parts"]}
    requests="\n".join(work.get("requests",[]))
    def priority(row):
        return (bool(affected.intersection(row["parts"]) or any(p in requests for p in row["parts"])),
                row["result"]=="failed" and not row.get("alternative"))
    result=[]
    for row in sorted(reversed(rows),key=priority,reverse=True)[:4]:
        same=row.pop("basis")==_basis(work,sizes,row["parts"])
        inputs=row.pop("inputs")
        row.pop("key")
        row.pop("approaches",None)
        if not same:
            row.pop("alternative",None)
            row["scope"]="接口依据已变，旧数字结论不适用，须重新检查。"
        elif alternate:=row.get("alternative"):
            checked=alternate.pop("inputs")
            row["scope"]=("原工序失败，另有通过数字检查的替代工序。"
                          +("本轮尚未比对或已改动，需重新核实。" if not work.get("draft") or checked!=_inputs(work,row["parts"])
                            else "仅供本项目复查，未验证实物。"))
        elif not work.get("draft") or inputs!=_inputs(work,row["parts"]):
            row["scope"]="当前设计尚未比对或已变化，仅供本项目复查。"
        else:
            row["scope"]="历史数字检查，仍须据本轮结果判断，未验证实物。"
        result.append(row)
    return result
