"""Isolated shopping replay against a checked draft and public capacitor data.

The selected options and all non-capacitor product parameters are simulated.
No actual merchant URL is visited, no offer or order is retained. Only the
two canonical manufacturer specification pages are eligible for live reads.
"""
from __future__ import annotations
from argparse import ArgumentParser
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from zhizao import m1,m2_fit as fit,m2_sources as sources,m2_panasonic as maker,m2_study_sources as study
from zhizao import m2_visual_catalog as catalog,m2_visual_assessment as visual,m2_visible_section as sections
from zhizao import m2_variant_review as screen,m2_sourcing,m2_research
from zhizao.m1_rules import digest

SMALL="EEUFR1C471"
LARGE="EEUFR1H471"
SAMPLE={SMALL:(16,8,11.5),LARGE:(50,12.5,20)}
FILE=ROOT/".runs/coordination-1222"


def require(test,message):
    if not test:
        raise ValueError(message)


def technical(code,ctx,lab,store,online):
    table=dict(link="https://item.jd.com/2024.html",title="Panasonic 参数回放 "+code,selected=code,
        options=list(SAMPLE),sections=[dict(heading=c,lines=["厂家料号："+c,"电容量：470μF"]) for c in SAMPLE])
    selected=sections.extract(table,code,"JD")
    require(selected and selected["variant"]==code,"invalid simulated section")
    review=visual.assess(selected,ctx)
    data=dict(table=table,table_digest=digest(table),version=digest(selected),target=dict(technical_online=online,revision=22))
    work=dict(revision=22,tool_history=[],offline=not online,readonly=True)
    detail=catalog._detail(data,selected)
    require(study.identity(detail)==code,"selected option is not an engineering identity")
    started=monotonic()
    pointers=catalog._collect(store,work,detail,ctx,lambda:None,lambda **_:None)
    history=work["tool_history"]
    require(len(pointers)==1,("no current document",[(t["name"],t["status"]) for t in history]))
    saved=dict(documents=pointers,operations=history)
    tech,_=catalog._report(store,data,selected,ctx,saved,datetime.now(timezone.utc)+timedelta(minutes=1))
    require(tech["status"]=="matched",tech)
    result=tech["documents"][0]
    require(len(result["checks"])==2 and all(c["status"]=="pass" for c in result["checks"]),result)
    expected="resize" if code==LARGE else "check"
    require(result.get("body_review",{}).get("status")==expected,result)
    # Exercise the real receipt re-read path in the disposable store. Export
    # the review only; the dummy merchant URL belongs to the test harness.
    index=6
    cache=store.meta/catalog.receipt._FOLDER
    cache.mkdir(parents=True,exist_ok=True)
    pointer=dict(version=data["version"],documents=pointers,
                 operations=[{k:t[k] for k in ("id","name","status")} for t in history])
    pointer["checksum"]=digest(pointer)
    catalog._write(cache/"7.catalog.json",catalog._encode(pointer))
    now=datetime.now(timezone.utc)
    projected,until=catalog.enrich(store,index,data,selected,ctx,review,now+timedelta(minutes=5))
    require(projected["technical"]==tech and projected["design_reviews"][0]["basis"]=="manufacturer"
            and projected["design_reviews"][0]["status"]==expected and not projected["gaps"],projected)
    card=dict(status="candidate",retained=True,**{k:v for k,v in selected.items() if k!="link"},
              version=data["version"],observed_at=now.isoformat(),expires_at=until.isoformat(),review=projected)
    doc=study._operation(store,pointers[0],("document","read"))
    require(doc["model"]==code and doc["url"]==maker.model_url(code),"manufacturer mismatch")
    V,D,L=SAMPLE[code]
    fields={f["label"]:(f["values"][0],f["unit"]) for f in doc["fields"]}
    require(fields=={"Body diameter":(D,"mm"),"Body length":(L,"mm"),
                     "Rated voltage":(V,"V"),"Capacitance":(470,"μF")},fields)
    proof=study._evidence(doc,code)
    proof.update(matched=True,choice_url=selected["link"],choice_version=detail["version"],selected=code)
    choice=dict(url=selected["link"],detail=detail)
    run=fit.review(dict(revision=22,choices=[choice],stage="read",part="cap"),ctx,dict(revision=22,documents=[proof]))
    formal=choice["review"]
    follow=run["review"]["design_followup"]
    require(follow["design_reviews"][0]["basis"]=="manufacturer" and
            follow["needs_geometry"]==(code==LARGE) and follow["choice_version"]==data["version"],follow)
    require(formal["status"]=="blocked" and formal["body_review"]==result["body_review"]
            and not formal.get("dimensions"),"body promoted to a complete envelope")
    require(all(c["status"]=="pass" for c in formal["checks"] if c["hard"]),"formal electrical check")
    for line in ("本体直径：17mm","本体长度：18mm","额定电压：63V","标称电容量：1000μF"):
        changed=deepcopy(table)
        next(s for s in changed["sections"] if s["heading"]==code)["lines"].append(line)
        claims=sections.extract(changed,code,"JD")
        updated=dict(data,table=changed,table_digest=digest(changed),version=digest(claims))
        # Same authentic publication, deliberately adversarial test offer.
        compare=catalog._verified(store,pointers[0],catalog._detail(updated,claims),claims,ctx)[0]
        require(compare["status"]=="conflict" and not compare.get("body_review"),compare)
    return dict(model=code,revision=22,part="cap",line=7,source=doc["url"],version=doc["version"],fields=fields,
        steps=[(t["name"],t["status"]) for t in history],seconds=round(monotonic()-started,3),
        electrical=result["checks"],body=result["body_review"],remaining=formal["gaps"],formal=formal["status"],followup=follow,
        mismatched_seller_claims_rejected=4,preview=card)


def run(folder,lab,online):
    begin=monotonic()
    lab.mkdir(parents=True,exist_ok=True)
    os.environ["ZHIZAO_LIBRARY"]=str((lab/"library").resolve())
    project=m1.Store(FILE/"home-choice/flipper-1221")
    before=project.path.read_bytes()
    work=project.read()["work"]
    report=json.loads((folder/"candidate/engineering.json").read_bytes())
    audit=json.loads((folder/"audit.json").read_bytes())
    require(report["design"]==work["draft"] and report["revision"]==22 and report["base"]==21
            and audit["paused_state"]==sha256(before).hexdigest() and report["project"]==project.base.name,
            "input changed")
    items=deepcopy(work["source_items"])
    values=dict(items=items,design=dict(report["design"],layout=report["integration"]["layout"]),
                requests=work["requests"],checks=report["checks"],interfaces=report["interfaces"],readback=report["measurements"])
    contexts={}
    result=dict(project=project.base.name,revision=22,status="unpublished",base=21,assembly=audit["step"],
                source_folder=folder.name,model_calls=0,merchant_live=False,online_catalog=online,
                note="候选款式、商家参数均为隔离测试。电容规格来自独立厂商原文。未写入工程。",bill=[],examples=[],catalog=[])
    for line,item in enumerate(items,1):
        q,ctx=m2_sourcing.search_plan(item,values,work)
        contexts[item.get("part")]=ctx
        result["bill"].append(dict(line=line,part=item.get("part"),name=item["name"],query=q,reference=screen.reference(ctx),
           hard=[r["label"] for r in ctx["requirements"] if r["hard"]],status="unverified"))
    examples={"servo":["PWM帧频：300Hz","PWM脉宽：1200~1800μs"],
              "board":["GPIO14：未引出","GPIO15 PWM输出：否","VSYS：未引出"],
              "button":["常开自复位：是","无源触点：否","面板开孔：16mm","最大夹持厚度：4mm"],
              "cap":["电容量：470μF","额定电压：50V","本体直径：12.5mm","本体长度：20mm"]}
    for pid,quotes in examples.items():
        ctx=contexts[pid]
        alt=["常开自复位：是","无源触点：是","面板开孔：12.6mm","最大夹持厚度：5mm"] if pid=="button" else ["说明：参考款"]
        table=dict(link="https://item.jd.com/2024.html",title="离线演练 默认款",selected="默认款",
              options=["默认款","另一款"],sections=[dict(heading="默认款",lines=quotes),dict(heading="另一款",lines=alt)])
        claims=sections.extract(table,"默认款","JD")
        assessed=visual.assess(claims,ctx)
        hint=screen.screen(table,"JD",ctx,[r["label"] for r in ctx["requirements"] if r["hard"]])
        require(assessed["status"]==("mismatch" if pid=="button" else "blocked"),assessed)
        require(assessed["design_reviews"][0]["status"]=="resize",assessed)
        if pid=="button":
            require(hint["alternatives"]==1 and hint["conflicts"]==["无源触点"],hint)
        detail=catalog._detail(dict(table=table,table_digest=digest(table),version=digest(claims)),claims)
        choice=dict(url=claims["link"],detail=detail)
        verdict=fit.review(dict(revision=22,stage="read",choices=[choice],part=pid),ctx)["review"]
        require(verdict["status"]==assessed["status"],verdict)
        if pid in ("servo","board"):
            require(verdict["design_followup"].get("needs_control_review"),verdict)
        if pid=="cap":
            require(verdict["design_followup"]["needs_geometry"],verdict)
        result["examples"].append(dict(part=pid,line=next(b["line"] for b in result["bill"] if b["part"]==pid),
                  synthetic=True,claims=quotes,verdict=assessed["status"],engineering=assessed["design_reviews"],prompt=hint,
                  followup=verdict["design_followup"]))
    urls=[]
    fetch=sources.fetch
    def public(url,*args,**kwargs):
        require(online and url in [maker.model_url(c) for c in SAMPLE],"unexpected external request")
        urls.append(url)
        return fetch(url,*args,**kwargs)
    with TemporaryDirectory() as tmp,patch.object(sources,"fetch",side_effect=public):
        store=m1.Store(Path(tmp)/project.base.name)
        for code in SAMPLE:
            result["catalog"].append(technical(code,contexts["cap"],lab,store,online))
    result.update(network=urls,unchanged=before==project.path.read_bytes() and work["source_items"]==items,
                  seconds=round(monotonic()-begin,3))
    require(result["unchanged"],"original changed")
    dest=lab/("catalog.json" if online else "offline.json")
    dest.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(dest,result["seconds"],[(r["model"],r["body"]["status"],r["steps"]) for r in result["catalog"]])


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--online",action="store_true")
    parser.add_argument("--folder",default="interface-checked")
    parser.add_argument("--lab",default="interface-lab")
    args=parser.parse_args()
    run(FILE/args.folder,FILE/args.lab,args.online)
