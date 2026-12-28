"""Read-only audit of sealed single-input DSH projects. No model or network calls."""
from collections import Counter
from difflib import unified_diff
from hashlib import sha256
from pathlib import Path
import json
import sys

BASE=Path(__file__).resolve().parents[1]/".runs/acceptance-20261219"
LABELS=("baseline","recheck","team","team-recheck","boundary","boundary-recheck")


def load(path):
    return json.loads(path.read_bytes())


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def signature(data):
    return sha256(json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def relative(path):
    return path.relative_to(BASE).as_posix()


def audit(label):
    d=BASE/label
    proto=load(d/"protocol.json")
    assert sha256(json.dumps(proto["files"],sort_keys=True).encode()).hexdigest()==proto["sha256"]
    system=d/"system"
    source={k:v for k,v in proto["files"].items() if not k.startswith(".runs/")}
    assert all(sha(system/k)==digest for k,digest in source.items()),"Frozen source has changed"
    j=load(d/"first.json")
    b=system/".runs/m1"/proto["project"]
    state=load(b/".m1/state.json")
    user=[e["text"] for e in state["entries"] if e["role"]=="user"]
    assert user==[proto["input"]]
    assert j["project"]==proto["project"] and j["revision"]==state["revision"]
    assert j["status"]==state["last_status"]
    work=state.get("work") or {}
    run=j["research"]
    tools=run.get("tools",[])
    team=run.get("team") or {}
    market=[x for x in tools if x["name"].startswith("market_")]
    assert all(t.get("platform")=="Taobao" for t in market),"Unexpected marketplace"
    rows=(j.get("purchase") or {}).get("items",[])
    channels=[c for r in rows for c in r["channels"]]
    assert all(c["platform"]=="Taobao" for c in channels)
    if label.startswith("team"):
        assert not market
    result={"case":label,"input":user[0],"frozen_sha256":proto["sha256"],"frozen_sources_verified":len(source),
            "response_sha256":sha(d/"first.json"),"status":j["status"],"revision":j["revision"],
            "metrics":j["metrics"],"plan_counts":dict(Counter(x["status"] for x in j.get("plan",[]))),
            "methods":[{k:m[k] for k in ("id","reason","source","status","result") if k in m} for m in run["methods"]],
            "tool_types":dict(Counter(t["name"] for t in tools)),
            "method_requested":sum(t["name"]=="method" for t in tools),
            "origins":dict(Counter(t.get("origin","unrecorded") for t in tools)),
            "market":[{k:t[k] for k in ("name","origin","query","platform","driver","status","reason","cached","deferred") if k in t}
                      | {"leads":len(t.get("leads",[]))} for t in market],
            "bill":[{"part":r.get("part"),"name":r["name"],"status":c["status"],
                     "unfiltered":sum(bool(item.get("unfiltered")) for item in c.get("candidates",[])),
                     "selected":sum(not item.get("unfiltered") for item in c.get("candidates",[]))}
                    for r in rows for c in r["channels"]],
            "team":{"status":team.get("status"),"metrics":team.get("metrics"),"events":[
                {k:e.get(k) for k in ("event","task","elapsed_s")} for e in team.get("events",[])],
                "parts":{k:v.get("artifact",{}).get("reference") for k,v in team.get("results",{}).items() if v.get("artifact")}},
            "builds":[]}
    assert sum(result["tool_types"].values())==j["metrics"].get("tool_calls",0)
    if j["revision"]:
        folder=b/j["active"]
        history=state["history"][-1]
        assert sha(folder/"manifest.json")==history["sha256"]
        hashes=load(folder/"manifest.json")["hashes"]
        assert hashes=={path.relative_to(folder).as_posix():sha(path) for path in folder.rglob("*")
                        if path.is_file() and path!=folder/"manifest.json"}
        result["verified_release_files"]=len(hashes)
        steps=load(folder/"run.json")["steps"]
    else:
        steps=work.get("trace",[])
    for item in steps:
        if item.get("action")!="inspect_step":
            continue
        token=item["stage"]
        targets=[b/".m1"/sub/token for sub in ("rejected","staging")]
        if j["revision"] and folder.name.endswith(token):
            targets.append(folder)
        matches=[p for p in targets if p.is_dir()]
        assert len(matches)==1
        p=matches[0]
        if work.get("ready") and work["ready"]["id"]==token:
            digest=signature({f.relative_to(p).as_posix():sha(f) for f in p.rglob("*")
                              if f.is_file() and f.relative_to(p).as_posix() not in ("run.json","manifest.json")})
            assert digest==work["ready"]["digest"]
        row={"path":relative(p),"errors":[str(e).replace(str(BASE),"<acceptance>") for e in item["errors"]],"phase":p.parent.name}
        result["builds"].append(row)
        if not (p/"engineering.json").is_file():
            assert item["errors"]
            continue
        report=load(p/"engineering.json")
        assert signature(report["design"])==item["design"]
        checks=report["checks"]
        assert bool(item["errors"])==any(c["status"]=="fail" for c in checks)
        systems=report.get("systems",{})
        motion=report.get("motion",{})
        if motion:
            assert motion["source_sha256"]==sha(p/"assembly.step")
        if report.get("appearance"):
            assert report["appearance"]["sha256"]==sha(p/"assembly.step")
        for part,receipt in systems.get("prints",{}).items():
            assert sha(p/(part+".stl"))==receipt["source_sha256"]
            assert sha(p/receipt["print_stl"])==receipt["stl_sha256"]
        if systems.get("firmware",{}).get("compile",{}).get("status")=="pass":
            assert (p/"main.mpy").read_bytes()[:1]==b"M"
        adopted=report["resources"].get("adopted_team_parts",{})
        for pid,part in adopted.items():
            origin=next(x for x in report["design"]["parts"] if x["id"]==pid)
            assert part["program_digest"]==signature(origin["code"])
            assert part["reference"]==result["team"]["parts"][part["task"]]
        row.update(step=sha(p/"assembly.step"),preview=sha(p/"preview.html"),size_mm=report["measurements"]["size"],
                   parts=[part["id"] for part in report["design"]["parts"]],adopted_parts=sorted(adopted),
                   checks=dict(Counter(c["status"] for c in checks)),
                   failed=[{k:c.get(k) for k in ("id","name","value","unit","detail")} for c in checks if c["status"]=="fail"],
                   poses=len(motion.get("timeline",[])),checks_by_path=motion.get("worst",[]),
                   slicing={k:v["slice_status"] for k,v in systems.get("prints",{}).items()},
                   firmware=systems.get("firmware",{}).get("compile",{}).get("status"),
                   methods=[{k:m[k] for k in ("id","status","result") if k in m} for m in report["resources"]["methods"]])
    assert len(result["builds"])==j["metrics"]["builds"]
    if j["revision"]:
        assert not result["builds"][-1]["errors"]
    return result


def replay_audit():
    """Verify the two diagnostic rebuilds separately from the six scored runs."""
    d=BASE/"storage-check"
    plan=load(d/"replay.json")
    frozen=BASE/plan["source_project"]
    before,after=frozen/"system",d/"system"
    files=load(frozen/"protocol.json")["files"]
    changed=[k for k,v in files.items() if not k.startswith(".runs/") and sha(after/k)!=v]
    assert changed==["zhizao/m1_store.py"]
    old,new=[(p/changed[0]).read_text(encoding="utf8").splitlines() for p in (before,after)]
    assert list(unified_diff(old,new,n=0))==plan["file_change"]
    assert len(plan["inputs"])==2
    results=[]
    for i,item in enumerate(plan["inputs"],2):
        src=item["source"]
        assert sha(before/src)==sha(after/src)==item["sha256"]
        out=load(d/f"rebuild-{i}.json")
        assert out["metrics"]["calls"]==0 and out["metrics"]["builds"]==1
        assert out["status"]=="blocked" and out["revision"]==0
        report,=(after/f".runs/m1/diagnostic-{i}/.m1/rejected").glob("*/engineering.json")
        r=load(report)
        assert load(before/src)==r["design"]
        evidence=list((report.parent/"evidence").glob("*.json"))
        assert evidence and all(load(e) for e in evidence)
        failed={c["id"]:c["value"] for c in r["checks"] if c["status"]=="fail"}
        assert set(failed)=={"overlap|back|servo","overlap|belly|servo","motion/insert0"}
        results.append(dict(original_sha256=item["sha256"],identical_design=True,
                            report=relative(report),report_sha256=sha(report),failed=failed,
                            evidence_files=len(evidence),metrics=out["metrics"]))
    return {"changed":changed,"unscored_replays":results}


if __name__=="__main__":
    if sys.argv[1:]==["--diagnostics"]:
        print(json.dumps(replay_audit(),ensure_ascii=False,indent=2))
        sys.exit()
    rows=[audit(k) for k in (sys.argv[1:] or LABELS)]
    by_case={r["case"]:r for r in rows}
    for a,b in (("baseline","recheck"),("team","team-recheck"),("boundary","boundary-recheck")):
        if a in by_case and b in by_case:
            assert by_case[a]["input"]==by_case[b]["input"]
    print(json.dumps(rows,ensure_ascii=False,indent=2))
