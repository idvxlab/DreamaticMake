"""Host-owned engineering review. A build budget is a ceiling, never a milestone."""
from __future__ import annotations

from collections import Counter
import math

from .m1_rules import digest, rule_key


MAX_STAGNANT = 3


def validate_limit(value):
    if type(value) is not int or not 1 <= value <= 100:
        raise ValueError("max_builds 需要 1 至 100 的整数")
    return value


def check_plan_update(previous, plan):
    """Do not let a planner erase unresolved dependencies during its own run."""
    ids = {item["id"] for item in plan}
    missing = [p["id"] for p in previous if p["status"] != "done" and p["id"] not in ids]
    if missing:
        raise ValueError("保留尚未完成的任务 ID，按实际结果更新状态：" + "、".join(missing))


def _mate_key(m):
    return m["kind"], m["a"], m["b"], m["axis"]


def _electrical_ids(systems):
    parts = {c["part"] for c in systems.get("components", [])}
    # A passive contact moves from the powered circuit to the control input.
    control = systems.get("control") or {}
    if not isinstance(control, dict):
        raise ValueError("控制配置需要 JSON 对象")
    enable = control.get("enable") or {}
    if not isinstance(enable, dict):
        raise ValueError("控制输入需要 JSON 对象")
    if enable.get("dry_contact") is True:
        parts.add(enable["part"])
    return parts


def _motion_targets(design, key):
    rows = design.get("motion",{}).get(key,[])
    if key=="joints":
        return Counter((j["kind"],pid) for j in rows for pid in j["parts"])
    return Counter((j["part"],pid) for j in rows for pid in j["against"])


def _protect_appearance(before,after):
    """An automatic repair can add inspections or tighten, never drop, their bounds."""
    old=before.get("appearance") or {}
    new=after.get("appearance") or {}
    if old.get("shell") and old["shell"]!=new.get("shell"):
        raise ValueError("修正时须保留原来参与外观复核的外壳")
    for key,label in (("inside","内件"),("mesh","网格对照件"),("sections","指定截面")):
        if set(old.get(key,[]))-set(new.get(key,[])):
            raise ValueError("修正时不能减少外观检查的"+label)
    for key,label in (("gap","壳体净距"),("wall","截面壁厚")):
        if key in old and (key not in new or new[key]<old[key]):
            raise ValueError(f"修正时不能放宽{label}要求")
    if old.get("mesh") and new.get("mesh_tolerance",.15)>old.get("mesh_tolerance",.15):
        raise ValueError("修正时不能放宽曲面与制造网格的对照容差")
    for key in ("references","locks"):
        targets=Counter(map(digest,(before.get("visual") or {}).get(key,[])))
        if targets-Counter(map(digest,(after.get("visual") or {}).get(key,[]))):
            raise ValueError("修正时须保留用户的外观参考图、锁定对象及其阈值")


def _protect_fasteners(before,after):
    """Bind each declaration to a physical hole group, independent of mate numbering."""
    def groups(design):
        mates=design.get("mates",[])
        rows=(design.get("systems") or {}).get("fasteners",[])
        result=[]
        # A malformed declaration may itself have caused the build failure.
        # It cannot impose a non-repairable requirement on the next attempt.
        for row in rows if isinstance(rows,list) else []:
            i=row.get("mate") if isinstance(row,dict) else None
            if type(i) is not int or not 0<=i<len(mates) or mates[i]["kind"]!="hole_pattern":
                continue
            m=mates[i]
            kind=row.get("kind")
            if kind not in ("self_tap","threaded","bolt_nut","other"):
                continue
            head=row.get("head") if kind!="other" else None
            if kind!="other" and head not in (m["a"],m["b"]):
                continue
            result.append(((_mate_key(m),kind,head),m["count"],set(row)-{"mate"}))
        return result
    targets=groups(after)
    for group,count,fields in sorted(groups(before),key=lambda x:(x[1],len(x[2])),reverse=True):
        matching=[i for i,(key,n,given) in enumerate(targets) if group==key and n>=count and fields<=given]
        if not matching:
            raise ValueError("修正时须保留紧固件的配对孔组、头侧、紧固方式、全部孔及已声明的检查参数")
        targets.pop(min(matching,key=lambda i:(targets[i][1],len(targets[i][2]))))


def _isolation_targets(systems):
    """A repair may replace or split a plug, but must keep its required terminals."""
    control=systems.get("control") or {}
    if not isinstance(control,dict):
        return set()
    ports={control.get("controller"):{"pos","neg"}} if isinstance(control.get("controller"),str) else {}
    outputs=control.get("outputs")
    for out in outputs if isinstance(outputs,list) else []:
        if isinstance(out,dict) and isinstance(out.get("part"),str) and isinstance(out.get("port"),str):
            ports.setdefault(out["part"],{"pos","neg"}).add(out["port"])
    result=set()
    rows=systems.get("isolation")
    for row in rows if isinstance(rows,list) else []:
        if isinstance(row,dict) and isinstance(row.get("part"),str) and isinstance(row.get("pins"),dict):
            part=row["part"]
            result.update((part,pin) for pin in row["pins"] if pin in ports.get(part,()))
    return result


def comparison_key(check,design=None):
    """Bind an ordinal check to its measured subject and criterion."""
    key=check["id"]
    if key.startswith("support/") and check.get("criterion"):
        return key+"/"+digest(check["criterion"])
    if key.startswith("passage/") and check.get("criterion"):
        return key+"/"+digest([check["criterion"],sorted(check["parts"])])
    if key.startswith("motion/") and check.get("parts"):
        motion=(design or {}).get("motion") or {}
        subject=[sorted(check["parts"]),check.get("criterion")]
        for prefix,field in (("motion/insert","insertions"),("motion/tool","tools")):
            if key.startswith(prefix) and key[len(prefix):].isdigit():
                i=int(key[len(prefix):])
                paths=motion.get(field,[])
                path=paths[i] if i<len(paths) else None
                spec=({**path,"against":sorted(path.get("against",[]))} if path else check.get("name"))
                return prefix+"/"+digest([*subject,spec])
        if key=="motion/travel":
            subject.append(sorted(digest({**j,"parts":sorted(j["parts"])}) for j in motion.get("joints",[])))
        if key=="motion/sequence":
            # Re-ordering and new approaches can fix a cycle. Changing which
            # parts must be installed or accessed is a different inspection.
            subject.append([sorted(p["part"] for p in motion.get(field,[])) for field in ("insertions","tools")])
        return key+"/"+digest(subject)
    if not key.startswith("appearance/") or not key.removeprefix("appearance/").isdigit():
        return key
    if not (check.get("name") or check.get("parts") or check.get("criterion")):
        return None
    return "appearance/"+digest([check.get("name"),sorted(check.get("parts",[])),
                                 check.get("unit"),check.get("criterion")])


def _path_signature(row):
    # The point, direction, stroke, socket bore and swept tool profile must
    # stay identical when moving an operation to the bench.
    return {k:v for k,v in row.items() if k not in ("against","operation")}


def _bench_paths(report,stage):
    """Only a freshly checked local operation AND the whole group move count."""
    from .m6_types import file_hash
    motion=report.get("motion") or {}
    seq=motion.get("sequence") or {}
    passed={c["id"].removeprefix("motion/") for c in motion.get("checks",[])
            if c["id"].startswith("motion/") and c["status"]=="pass"}
    if (seq.get("status")!="ordered" or "sequence" not in passed
            or motion.get("spec")!=report["design"].get("motion")
            or motion.get("source_sha256")!=file_hash(stage/"assembly.step")):
        return {}
    paths={p["id"]:p for p in seq["paths"]}
    from .assembly_entry import checked_start
    for section in [seq,*seq.get("subassemblies",[])]:
        for step in section["steps"]:
            if "entry" in step:
                keys=step["paths"]
                moving={paths[k]["part"] for k in keys}
                if not checked_start(motion,step,moving,paths[keys[0]]["from"]):
                    passed.difference_update(keys)
    verified={}
    for group in seq.get("subassemblies",[]):
        shared=group["paths"]
        if not shared or not set(shared)<=passed:
            continue
        parts=set(group["parts"])
        moves=[paths[k] for k in shared]
        outside=set(moves[0]["against"])
        if (not outside or outside & parts or {p["part"] for p in moves}!=parts
                or any(set(p["against"])!=outside or p["from"]!=moves[0]["from"] for p in moves)
                or not any(s["action"]=="place" and set(shared)<=set(s["paths"])
                           and outside<=set(s["installed"]) for s in seq["steps"])):
            continue
        for step in group["steps"]:
            for key in step["paths"]:
                if key in passed and key in group["local"] and set(paths[key]["against"])<=set(step["installed"])<=parts:
                    verified[key]=outside
    return verified


def protect_paths(before,after,*,report=None,stage=None):
    """A bench operation may transfer external obstacles to a checked rigid move.

    Count distinct operations even on the same part. Two declarations of
    the very same path with nested obstacle sets can be one visit only when
    both scopes are covered by that visit and the verified group insertion.
    """
    transfers=[]
    bench=None
    for key,prefix in (("insertions","insert"),("tools","tool")):
        missing=_motion_targets(before,key)-_motion_targets(after,key)
        if not missing:
            continue
        if bench is None:
            bench=(_bench_paths(report,stage) if report is not None and stage is not None
                   and report["design"].get("motion")==after.get("motion") else {})
        new=after.get("motion",{}).get(key,[])
        for pid,obstacle in missing:
            used={}
            for old in before["motion"][key]:
                scope=set(old["against"])
                if old["part"]!=pid or obstacle not in scope:
                    continue
                for i,row in enumerate(new):
                    if _path_signature(row)!=_path_signature(old):
                        continue
                    path=prefix+str(i)
                    local=set(row["against"])
                    extra=scope-local
                    if not local or (extra and (not local<=scope or not extra<=bench.get(path,set()))):
                        continue
                    # A duplicate partial declaration may have been added by
                    # an earlier failed attempt. Never merge separate tool visits.
                    prior=used.get(path,[])
                    if any(not (scope<p or p<scope) for p in prior) or (prior and path not in bench):
                        continue
                    used.setdefault(path,[]).append(scope)
                    if extra:
                        proof=dict(path=path,part=pid,checked_on_insertion=sorted(extra))
                        if proof not in transfers:
                            transfers.append(proof)
                    break
                else:
                    raise ValueError(f"修正时不能减少装入或工具空间检查，涉及 {pid} 与 {obstacle}。"
                        "改为机外预装时保留原路径和工具尺寸，组内操作只列对件，各成员还须以相同位移核对原外部障碍并通过装配顺序检查。")
    return transfers


def protect_repair(before, after, *, resize=None, defer_paths=False):
    """The same automatic repair cannot remove a check's subject or relax the goal."""
    old = {p["id"]:p for p in before["parts"]}
    new = {p["id"]:p for p in after["parts"]}
    if old.keys() - new.keys():
        raise ValueError("修正时不能删除原装配件：" + "、".join(sorted(old.keys()-new.keys())))
    prior = before.get("systems", {})
    components = _electrical_ids(prior)
    for pid, part in old.items():
        fixed=part["code"].startswith("asset:") or (pid in components and pid not in (resize or {}))
        if fixed and new[pid]["code"] != part["code"]:
            raise ValueError(f"修正时须保留外部件 {pid} 的原始几何，可调整位姿或周围结构")
    rules = {rule_key(r):r["value"] for r in after["rules"]}
    if any(rules.get(rule_key(r)) != r["value"] for r in before.get("rules", [])):
        raise ValueError("修正时须保留本轮已经确定的硬性数值条件")
    if (Counter(map(_mate_key,before.get("mates", []))) -
            Counter(map(_mate_key,after.get("mates", [])))):
        raise ValueError("修正时须保留原有定位和配合检查对象")
    for name in ("motion","systems","appearance"):
        if before.get(name) and not after.get(name):
            raise ValueError(f"修正时不能取消 {name} 专项检查")
    _protect_appearance(before,after)
    _protect_fasteners(before,after)
    if _motion_targets(before,"joints") - _motion_targets(after,"joints"):
        raise ValueError("修正时不能减少运动、装入或工具空间检查")
    contacts={(c["driver"],c["follower"]):c["max_gap_mm"]
              for c in after.get("motion",{}).get("contacts",[])}
    for link in before.get("motion",{}).get("contacts",[]):
        if contacts.get((link["driver"],link["follower"]),math.inf)>link["max_gap_mm"]:
            raise ValueError("修正时不能删除随动接触检查或放宽其允许间隙")
    if not defer_paths:
        protect_paths(before,after)
    systems = after.get("systems",{})
    missing = components - _electrical_ids(systems)
    if missing:
        raise ValueError("修正时不能删除已声明的电气部件："+"、".join(sorted(missing)))
    for key in ("control","prints","wires"):
        if prior.get(key) and not systems.get(key):
            raise ValueError(f"修正时不能取消机电检查 {key}")
    if {p["part"] for p in prior.get("prints",[])} - {p["part"] for p in systems.get("prints",[])}:
        raise ValueError("修正时不能撤掉打印件的加工检查")
    removed=_isolation_targets(prior)-_isolation_targets(systems)
    if removed:
        raise ValueError("修正时须保留可断开的接线端子："+"、".join(".".join(p) for p in sorted(removed)))


def _deviation(check, design):
    """Only compare the same physical quantity to its own target."""
    value = check.get("value")
    if type(value) not in (float,int) or not math.isfinite(value):
        return None
    key = check["id"]
    if key.startswith("passage/"):
        overlap=check.get("max_intersection_mm3")
        return overlap if type(overlap) in (int,float) and math.isfinite(overlap) and overlap>0 else None
    if key.startswith("appearance/") and check.get("unit")=="像素" and (check.get("criterion") or {}).get("pixel_grid"):
        return abs(value)
    if key.startswith("support/") and check.get("unit")=="mm²" and check.get("criterion") and value>0:
        return value
    if key.startswith("overlap|") or (key.startswith("motion/") and check.get("unit")=="mm³"):
        return abs(value)
    for r in design.get("rules", []):
        if rule_key(r) == key:
            return abs(value - r["value"])
    if key.startswith("mate/") and design.get("mates"):
        i = int(key.split("/")[1])
        if i >= len(design["mates"]):
            return None
        m = design["mates"][i]
        return abs(value - (0 if m["kind"] in ("shaft_fit","hole_pattern") else m["value"]))
    return None


def assess(work, observation):
    """Keep best measured deviations across retries, including intervening tool calls."""
    design = work.get("draft") or {}
    checks = observation.get("checks", [])
    failed = [c for c in checks if c["status"] == "fail"]
    error = observation.get("error")
    previous = work.get("review", {})
    info = {"attempt":work["attempt"],"pending":sum(c["status"]=="pending" for c in checks),
            "failed":len(failed),"issues":[],"stagnant":0}
    improved = []
    parts = design.get("parts", [])
    ids = [p["id"] for p in parts]
    # _generate stops on the first bad part. A later failure proves the earlier
    # part was generated only when the original generation order is intact.
    progress = work.get("cad_progress", {})
    complete = bool(ids and checks and not error and set(ids) == set(observation.get("measurements", {}).get("parts", {})))
    partial = observation.get("step_readback") or {}
    measured = bool(ids and error and partial.get("attempt")==work["attempt"]
                    and partial.get("parts")==sorted(ids) and partial.get("design")==digest(design))
    if complete and progress.get("awaiting_checks"):
        if set(progress["awaiting_checks"]).issubset(ids) and not work.get("best_deviations"):
            improved.append("cad/completed_checks")
        progress.pop("awaiting_checks",None)
    if ids and not progress.get("readback"):
        if complete or measured:
            if (progress.get("parts") and set(progress["parts"]).issubset(ids)
                    and not work.get("best_deviations")):
                improved.append("cad/step_readback")
            work["cad_progress"] = {"readback":True}
            if measured:
                work["cad_progress"]["awaiting_checks"]=ids
        elif error:
            for index, part in enumerate(parts):
                prefix = f"ValueError: {part['id']}（{part.get('name',part['id'])}）："
                if str(error).startswith(f"ValueError: {part['id']} STEP 反读后的"):
                    # All parts were generated. A later error for a different
                    # part during readback is not proof the first one was fixed.
                    index=len(ids)
                elif not str(error).startswith(prefix):
                    continue
                if not progress:
                    work["cad_progress"] = {"parts":ids,"index":index}
                elif progress["parts"] == ids and index > progress["index"]:
                    improved.append("cad/generated/" + ids[progress["index"]])
                    progress["index"] = index
                break
    info["improved"] = improved
    tasks=observation.get("integration",{}).get("design_tasks",[]) or observation.get("assembly_tasks",[])
    if tasks:
        info["design_tasks"]=tasks
        # Compare the same hole group or the same reading on the same surface.
        # A smaller ordinal or a new reference cannot reset stagnation.
        for task in tasks:
            metric=task.get("metric") or {}
            value=metric.get("value")
            key=metric.get("key","")
            if (not key.startswith(("head_seat/","located_fit/")) or metric.get("unit")!="mm" or not checks or error
                    or type(value) not in (int,float) or not math.isfinite(value) or value<=0):
                continue
            best=work.setdefault("best_deviations",{})
            if key in best and value<best[key]-1e-6:
                improved.append(task["id"])
            best[key]=min(value,best.get(key,value))
        prior=previous.get("best_design_count")
        count=sum(len(t.get("terminals",[])) or 1 for t in tasks)
        info["best_design_count"]=min(count,prior) if prior is not None else count
        if prior is not None and count<prior:
            improved.append("design/remaining")
    elif error and "best_design_count" in previous:
        info["best_design_count"]=previous["best_design_count"]
    if not failed and not error and checks and not tasks:
        info.update(state="review", reason="本稿已通过已执行的检查。核对计划、用户要求和待验项后再发布。")
        work.pop("best_deviations",None)
        work["review"] = info
        return info

    best = work.setdefault("best_deviations",{})
    for c in checks:
        key = comparison_key(c,design)
        if c["status"]=="pass" and key and key in best and best[key] != 0:
            improved.append(c["id"])
            best[key] = 0
    for c in failed:
        key = comparison_key(c,design)
        issue = {k:c.get(k) for k in ("id","name","value","unit","parts")}
        if c["id"].startswith("passage/"):
            issue["detail"]=c["detail"]
            if c.get("max_intersection_mm3"):
                issue["deviation_unit"]="mm³"
        delta = _deviation(c,design)
        if delta is not None:
            if best.get(key) is not None:
                issue["previous_best_deviation"] = best[key]
                if delta < best[key] and not math.isclose(delta,best[key],rel_tol=1e-6,abs_tol=1e-9):
                    improved.append(c["id"])
            issue["deviation"] = delta
            best[key] = min(delta,best[key]) if best.get(key) is not None else delta
        elif key:
            best.setdefault(key,None)
        info["issues"].append(issue)
    info["issues"].extend(dict(id=t["id"],parts=t["parts"],name=t.get("summary") or t["name"]) for t in tasks)
    if error:
        info["error"] = str(error)[:400]
    if previous.get("state") in ("repair","change","stalled") and not improved:
        info["stagnant"] = previous["stagnant"]+1
    if info["stagnant"] >= MAX_STAGNANT:
        info.update(state="stalled",reason="连续三次修正未取得可比较的进展，已保留失败记录。")
    elif info["stagnant"] >= 2:
        info.update(state="change",reason="连续两次未确认可比较的进展。请换一种布局或修正方式，保留原有约束并复检。")
    elif tasks and not failed and not error:
        info.update(state="repair",reason="正在补齐装配设计，完成后重新检查。"+info["issues"][0]["name"])
    else:
        reached=("总装 STEP 已完整读回，后续检查尚未完成。" if "cad/step_readback" in improved and error else
                 "本次已完成各项数字检查，仍有失败项。" if "cad/completed_checks" in improved and failed else
                 "检查有进展。" if improved else "")
        info.update(state="repair",reason=reached+
                    "请继续修正并重新构建。按现有假设解决可测冲突，缺少的外部证据继续标明。")
    work["review"] = info
    return info


def resume(work):
    """Read a saved failure from older projects without rerunning its CAD."""
    if "review" not in work and work["attempt"] and not work.get("ready"):
        last = next((o for o in reversed(work["observations"]) if "checks" in o),None)
        if last and any(c["status"]=="fail" for c in last["checks"]) and work.get("draft"):
            assess(work,last)
            work["repair_scope"] = work["draft"]
    review = work.get("review",{})
    if review.get("state")=="stalled":
        # A deliberate resume may try a different strategy, within the same cap.
        work["review"] = {**review,"state":"change","stagnant":0,
                          "reason":"已恢复。根据上次检查结果改换修正方式，再构建复检。"}


def completion(work):
    """Expose the actual stop condition, without promoting pending checks to passes."""
    review = work.get("review",{})
    plan = work.get("plan",[])
    remaining = max(0,work["max_builds"]-work["attempt"])
    result = {**review,"max_builds":work["max_builds"],"attempt":work["attempt"],
              "published":False,"checked_candidate":bool(work.get("ready")),
              "remaining_builds":remaining,
              "blocked":[p["id"] for p in plan if p["status"]=="blocked"],
              "needs_user":[p["id"] for p in plan if p["status"]=="user"],
              "unfinished":[p["id"] for p in plan if p["status"]!="done"]}
    if work.get("ready"):
        result["state"] = "review"
    elif not remaining:
        result.update(state="limit",reason="已达到本次构建上限，未发布修改。")
    elif not review or review["state"]=="review":
        result.update(state="working",reason="当前没有可供发布的已检查候选。")
    if work.get("recheck_reason") and not work.get("ready"):
        result["recheck_reason"]=work["recheck_reason"]
        result["reason"]=work["recheck_reason"]+("已达到本次构建上限，未发布修改。" if not remaining else "")
    return result


def stop_message(review):
    reason = review["reason"]
    if review["state"]=="limit":
        reason = review.get("recheck_reason","")+f"已达到本次 {review['max_builds']} 次构建上限，已保存进度，未发布修改。可发送新要求开始下一轮。"
    problems = []
    for issue in review.get("issues",[])[:3]:
        if issue.get("id","").startswith("passage/") and issue.get("detail"):
            problems.append(issue["name"]+"，"+issue["detail"])
            continue
        value = issue.get("value")
        problems.append(issue["name"] + (f" {value} {issue['unit']}" if value is not None else ""))
    if review.get("error"):
        problems.append(review["error"])
    return reason + "；".join(problems)
