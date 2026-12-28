"""Operator-entered observations for a manifest-verified physical trial.

An observation describes only the named test and specimen. No changes are made
to a release, procurement evidence, design dimensions, or digital check status.
"""
from hashlib import sha256
import json
from uuid import uuid4


def _text(value,limit):
    if not isinstance(value,str) or not value.strip() or len(value)>limit or "\x00" in value:
        raise ValueError("请填写操作者和本次试验的原始观察。")
    return value


def add(store,state,raw,at):
    try:
        data=json.loads(raw)
    except (ValueError,RecursionError) as exc:
        raise ValueError("请按同版手册的试验项填写记录。") from exc
    allowed={"revision","release","test_id","operator","text","outcome","supersedes","servo","weighing"}
    if not isinstance(data,dict) or set(data)-allowed:
        raise ValueError("试验记录字段无效。")
    revision=data.get("revision")
    if type(revision) is not int or not 1<=revision<=state["revision"]:
        raise ValueError("请指定实际测试的已发布版本。")
    record=state["history"][revision-1]
    if (record["revision"]!=revision or not record.get("sha256") or data.get("release")!=record["sha256"]
            or not store.verify(state,revision)["ok"]):
        raise ValueError("试验所对应的交付文件已变化，不能登记。")
    folder=store.at(state,revision)
    if not (folder/"workshop.json").is_file():
        raise ValueError("这版没有试制手册，请使用现场原话记录。")
    book=json.loads((folder/"workshop.json").read_bytes())
    if (book.get("revision")!=revision or book.get("project")!=store.base.name or
            book.get("assembly_sha256")!=sha256((folder/"assembly.step").read_bytes()).hexdigest()):
        raise ValueError("手册与实际测试的装配版本不符。")
    tests=[r for r in book.get("tests",[]) if r.get("id")==data.get("test_id")]
    if len(tests)!=1 or data.get("outcome") not in ("pass","fail","observed"):
        raise ValueError("请按本版手册选择试验和实测结论。")
    test=tests[0]
    part_ids=sorted(set(test["parts"]))
    outcome=data["outcome"]
    fact={"fact_id":uuid4().hex,"revision":revision,"release":record["sha256"],"at":at,
          "operator":_text(data.get("operator"),64).strip(),"parts":part_ids,
          "test_id":test["id"],"outcome":outcome,"text":_text(data.get("text"),2000),
          "criterion_sha256":sha256(test["criterion"].encode()).hexdigest(),
          "source":"操作者按试制手册登记","assembly_sha256":book["assembly_sha256"]}
    if "servo" in data:
        from . import m1_servo
        report=json.loads((folder/"engineering.json").read_bytes())
        fact["servo"]=m1_servo.measurement(report,data["servo"],fact)
    if "supersedes" in data:
        prior=next((r for r in state["facts"] if r.get("fact_id") and r["fact_id"]==data["supersedes"]),None)
        if (revision!=state["revision"] or not prior or prior.get("criterion_sha256")!=fact["criterion_sha256"]
                or prior.get("test_id")!=test["id"] or sorted(prior["parts"])!=part_ids
                or outcome!="pass" or prior["revision"]>revision
                or prior["release"]!=state["history"][prior["revision"]-1]["sha256"]
                or any(r.get("supersedes")==prior["fact_id"] for r in state["facts"])):
            raise ValueError("只能明确复核同一试验和相同零件的有效旧记录。")
        fact["supersedes"]=prior["fact_id"]
    if "weighing" in data:
        from . import m1_weighing
        report=json.loads((folder/"engineering.json").read_bytes())
        m1_weighing.register(state,report,folder,data["weighing"],fact)
    state["facts"].append(fact)
    return fact


def summary(state):
    """A current result never hides an unaddressed failure."""
    records=[r for r in state.get("facts",[]) if r.get("test_id") and r.get("fact_id")]
    closed={r.get("supersedes") for r in records if r.get("outcome")=="pass"}
    results={}
    for row in records:
        if row["revision"]!=state.get("revision") or row["fact_id"] in closed:
            continue
        key=row["test_id"]
        if row.get("weighing") and results.get(key,{}).get("outcome") in ("pass","fail"):
            continue
        if row["outcome"]=="fail" or results.get(key,{}).get("outcome")!="fail":
            results[key]=row
    return results
