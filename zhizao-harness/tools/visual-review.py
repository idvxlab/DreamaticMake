"""One local, read-only visual review with a supervised or extension host.

Only a trusted window host can supply pre-redacted public PNGs. The host
inspects the proposed target before execution and returns the actual outcome.
The output records the reviewed public quotations, never the screenshot.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
from queue import Queue, Empty, Full
import secrets
import sys
from threading import Thread, Event
from time import monotonic

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from zhizao import m1, m2_visual_agent as visual
from zhizao.m1_rules import digest


def log(**data):
    print(json.dumps(data,ensure_ascii=False),flush=True)


class Review:
    # This transport can bind a complete variant section twice. It cannot
    # authenticate arbitrary parameter strings transcribed from the image.
    section_only=True

    def __init__(self, task, *, timeout=360):
        self.task=task
        self.timeout=timeout
        self.inbox=Queue(maxsize=1)
        self.outbox=Queue(maxsize=1)
        self.serial=0
        self.pending=None
        self.pending_action=None
        self.has_table=False
        self.table_digest=None
        self.checked_table=self.checked_at=None
        self.waiting=False
        self.done=False
        self.outcome=None
        self.cancelled=Event()
        self.sink=None

    def continue_grid(self):
        # The previous worker has already exited. Preserve the serial,
        # cancellation token, task and full action cost including this read.
        if (not self.done or self.cancelled.is_set() or self.waiting or self.pending
                or not self.inbox.empty() or not self.outbox.empty() or not self.sink
                or not self.checked_table or self.checked_table.get("single")!="grid"):
            raise ValueError("前一份摘录尚未核对完毕")
        self.sink=self.sink.after_excerpt()
        self.task.after_grid()
        self.checked_table=self.checked_at=self.outcome=None
        self.done=self.has_table=False

    def cancel(self):
        self.cancelled.set()
        try:
            self.inbox.put_nowait(None)
        except Full:
            pass

    def _receive(self):
        try:
            data=self.inbox.get(timeout=self.timeout)
        except Empty:
            raise TimeoutError("Review expired") from None
        if self.cancelled.is_set() or data is None:
            raise InterruptedError
        return data

    def _send(self,**data):
        if self.waiting:
            self.waiting=False
            self.outbox.put_nowait(dict(serial=self.serial,**data))

    def observe(self):
        self.pending_action=None
        self.has_table=False
        if self.waiting:
            self.pending=None
            self._send(status="observe_again",reason=self.task.trace[-1]["result"])
        data=self._receive()
        self.waiting=True
        self.serial+=1
        if "gate" in data:
            return {"meta":{"scope":self.task.scope,"gate":data["gate"]}}
        self.pending=secrets.token_hex(16)
        meta=dict(scope=self.task.scope,version=self.pending,public=True)
        if "table" in data:
            self.has_table=True
            meta.update(table=data["table"],settled=True)
        return dict(width=data["width"],height=data["height"],png=data["png"],meta=meta)

    def act(self,command):
        if self.cancelled.is_set():
            raise InterruptedError
        if command["scope"]!=self.task.scope or command["version"]!=self.pending:
            raise ValueError("Stale observation")
        # Only actual section rows can be reread by this particular host.
        if command["action"]=="read":
            raise ValueError("Unbound evidence")
        self.pending_action=command["action"]
        self.table_digest=command.get("table_digest")
        self._send(status="proposal",command={k:v for k,v in command.items() if k not in ("scope","table_digest")})
        data=self._receive()
        self.waiting=True
        if data.get("version")!=self.pending:
            raise ValueError("Unexpected action receipt")
        self.pending=None
        self.pending_action=None
        if self.table_digest:
            original,self.table_digest=self.table_digest,None
            if data["result"]=="applied":
                actual=digest(data.get("table"))
                if actual==original and getattr(self.task,"_visual_target",None):
                    self.checked_table=deepcopy(data["table"])
                    self.checked_at=datetime.now(timezone.utc)
                return dict(result="applied" if actual==original else "stale",table_digest=actual)
        return {"result":data["result"]}

    def progress(self,step):
        log(turn=step)
        if (step["result"] in ("applied","stale","unchanged","denied",*visual._LIST_RETURNS) and self.waiting and not self.pending
                and step["action"]!="read_section" and self.task.budget_used<self.task.limit):
            self._send(status="observed",result=step["result"])

    def run(self):
        start=monotonic()
        candidate={}
        try:
            self.task.progress=self.progress
            result=self.task.run(self)
            status=result["status"]
            reason=result.get("reason","")
            if status=="candidate":
                candidate={"evidence":result["evidence"],"frame_sha256":result["frame_sha256"]}
        except Exception as error:
            status="interrupted"
            reason=type(error).__name__
        summary=dict(status=status,reason=reason,tokens=dict(self.task.tokens),turns=self.task.budget_used,
                     elapsed_s=round(monotonic()-start,2),**candidate)
        self.outcome=dict(serial=self.serial,**summary)
        log(outcome=summary)
        self._send(**summary)
        self.done=True

    def pending_listing_click(self):
        return (self.pending is not None and self.pending_action=="click" and not self.has_table
                and self.task._source.get("environment")=="JD" and self.task._source.get("simulated") is False)

    def submit(self,data):
        if (self.done or self.cancelled.is_set() or not isinstance(data,dict)
                or type(data.get("serial")) is not int or data["serial"]!=self.serial):
            raise ValueError("Expired")
        if self.pending is not None:
            keys={"serial","version","result"}
            if self.table_digest and data.get("result")=="applied":
                keys.add("table")
            if (set(data)!=keys or data["version"]!=self.pending or not self.pending_action or
                    data["result"] not in ("applied","stale","unchanged","denied","interrupted",*visual._LIST_RETURNS)
                    or data["result"] in visual._LIST_RETURNS and not self.pending_listing_click()):
                raise ValueError("Missing receipt")
        elif "gate" in data:
            if set(data)!={"serial","gate"} or data["gate"] not in visual._GATES:
                raise ValueError("Invalid gate")
        elif set(data)-{"table"}!={"serial","public","width","height","png"} or data.get("public") is not True:
            raise ValueError("Expected only a redacted image")
        self.inbox.put_nowait(data)

    def accept(self,data):
        self.submit(data)
        return self.outbox.get(timeout=155)


def serve(task):
    key=secrets.token_urlsafe(32)
    review=Review(task)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass

        def do_POST(self):
            if (self.path!="/step" or self.headers.get("Host")!=f"127.0.0.1:{self.server.server_port}"
                    or self.headers.get("Origin") or self.headers.get("Transfer-Encoding")
                    or self.headers.get("Content-Type")!="application/json"
                    or not secrets.compare_digest(self.headers.get("Authorization","").encode(),("Bearer "+key).encode())):
                return self.send_error(403)
            try:
                size=int(self.headers.get("Content-Length","0"))
                if not 1<=size<=1_405_000:
                    raise ValueError
                packet=json.loads(self.rfile.read(size))
                result=review.accept(packet)
            except (ValueError,TypeError,KeyError,Empty):
                return self.send_error(400)
            body=json.dumps(result,ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class Loopback(HTTPServer):
        def get_request(self):
            sock,addr=super().get_request()
            sock.settimeout(5)
            return sock,addr

    with Loopback(("127.0.0.1",0),Handler) as server:
        server.timeout=.5
        # The supervisor consumes the first line in memory. Never persist this key.
        log(port=server.server_port,key=key)
        log(scope=task.scope,model=visual.codex_backend.configured_model(),goal=task.goal,**task._source)
        worker=Thread(target=review.run,daemon=True)
        worker.start()
        while worker.is_alive():
            server.handle_request()


def extension_review(store,task,review,serve,*,retain=False):
    """Release the tab before the independent, bounded technical lookup."""
    if not retain:
        return serve(task,review,log)
    from zhizao import m2_visual_catalog, m2_visual_receipt
    review.sink=m2_visual_receipt.Pending(store,task)
    def confirm():
        pending=review.sink
        if not pending.commit(review):
            return False
        log(visual_version=pending.version,**({"excerpt":True} if pending.excerpt else {}))
        return True
    if serve(task,review,log,confirm=confirm) is True and review.sink.version:
        pending=review.sink
        if not pending.excerpt:
            m2_visual_catalog.investigate(pending,cancelled=review.cancelled.is_set,progress=log)
        return pending.version


class Batch:
    """Immutable row sequence. A saved candidate or confirmed empty page advances it."""
    def __init__(self,store,revision,sheet_id,indices,limit,decide,catalog):
        from zhizao import m2_interfaces, m2_purchase, m2_visual_receipt, m2_requirements, m2_discovery
        self.store=store
        self.revision,self.sheet_id,self.limit,self.decide=revision,sheet_id,limit,decide
        self.position=0
        self.versions={}
        self.excerpts=set()
        self.previous_excerpts={}
        self.empty=[]
        self.attempted=set()
        self.catalog=catalog
        self.last_review=None
        state=store.read()
        record=state.get("purchase") or {}
        pins=m2_interfaces.pins(store)
        if (type(revision) is not int or revision!=state["revision"] or revision!=record.get("revision")
                or record.get("offline") or "JD" not in record.get("platforms",[])
                or any((state.get(k) or {}).get("status")=="running" for k in ("work","purchase_job"))
                or not isinstance(indices,list) or not 1<=len(indices)<=64
                or any(type(i) is not int or i<0 or i>=len(record["items"]) for i in indices)
                or len(set(indices))!=len(indices)):
            raise ValueError("需要当前空闲工程的京东清单和不重复的物料行")
        sheet=m2_purchase.view(store,state,m1.current(store,state))[1]
        if not sheet or sheet["id"]!=sheet_id:
            raise ValueError("采购单已变化")
        rows=[]
        conflicts=[]
        history=[]
        empty=[]
        for i in indices:
            item=record["items"][i]
            row=sheet["items"][i]
            part=item.get("part")
            if (item["name"]!=row["name"] or not any(c["platform"]=="JD" for c in row["channels"])
                    or part and sum(v.get("part")==part for v in record["items"])!=1):
                raise ValueError("清单行不唯一或未启用京东")
            saved=row.get("visual_review")
            if ((saved and (saved["review"]["status"]!="mismatch" or item.get("specified")
                            or saved.get("retry_allowed") is False))
                    or ((row.get("study") or {}).get("review") or {}).get("status")=="verified"):
                continue
            archived=row.get("visual_history")
            if archived and archived["conflicts"] and not archived["retry_allowed"]:
                continue
            query=m2_discovery.keywords(row.get("next_query",row["query"]))
            if not query or m2_requirements._SENSITIVE.search(query):
                raise ValueError("需要清单中可公开的检索词")
            entry=(i,part,query,m2_visual_receipt._receipt(store,i))
            self.previous_excerpts[i]=m2_visual_receipt._receipt(store,i,excerpt=True)
            if archived and not archived["conflicts"]:
                history.append(entry)
            elif row.get("visual_empty"):
                empty.append((row["visual_empty"]["observed_at"],entry))
            elif saved or archived:
                conflicts.append(entry)
            else:
                rows.append(entry)
        # Only an explicit refresh of a fully screened list can revisit
        # non-conflicting history. No extra entry is added to the grant.
        self.rows=tuple(rows+conflicts+[r for _,r in sorted(empty,key=lambda pair:pair[0])] or history)
        self.queries=tuple(r[2] for r in self.rows)
        self.generation=state.get("_generation",0)
        self.pins=pins
        self.guard()

    def guard(self):
        from zhizao import m2_interfaces
        if (self.store.read().get("_generation",0)!=self.generation
                or m2_interfaces.pins(self.store)!=self.pins):
            raise visual._StaleScope()

    def note_empty(self):
        from zhizao import m2_visual_empty
        if not self.last_review or self.position!=len(self.versions)+len(self.empty)+1:
            raise ValueError("当前批次没有待确认的空结果")
        index,_,_,previous=self.rows[self.position-1]
        m2_visual_empty.remember(self.store,self.last_review.task,index,previous)
        self.empty.append(index)
        log(batch_empty=index+1,position=self.position,count=len(self.rows),
            **({"terminal":True} if self.position==len(self.rows) else {}))

    def next_row(self):
        from zhizao import m2_visual_receipt,m2_visual_catalog
        self.guard()
        if self.position!=len(self.versions)+len(self.empty) or self.position>=len(self.rows):
            raise ValueError("当前物料尚未回读，不能跳行")
        i,part,query,previous=self.rows[self.position]
        def decide(*args,**kwargs):
            self.attempted.add(i)
            return self.decide(*args,**kwargs)
        task=visual.VisualTask.from_purchase(self.store,revision=self.revision,sheet_id=self.sheet_id,
            part=part or None,row_index=None if part else i,environment="JD",limit=self.limit,
            decide=decide,retain=True,check=self.guard)
        pending=m2_visual_receipt.Pending(self.store,task)
        if (pending.index!=i or task.goal["query"]!=query or pending.previous!=previous
                or pending.previous_excerpt!=self.previous_excerpts[i]):
            raise ValueError("待查物料的搜索词或候选已变化")
        review=Review(task)
        review.sink=pending
        self.last_review=review
        self.position+=1
        log(batch_row=i+1,position=self.position,count=len(self.rows))

        def confirm():
            pending=review.sink
            if review is not self.last_review or not pending.commit(review):
                return False
            self.versions[str(i)]=pending.version
            if pending.excerpt:
                self.excerpts.add(i)
            else:
                self.excerpts.discard(i)
            log(batch_saved=i+1,position=self.position,count=len(self.rows),version=pending.version,
                **({"excerpt":True} if pending.excerpt else {}))
            if not pending.excerpt and self.catalog is not None:
                self.catalog.submit(m2_visual_catalog.investigate,pending,cancelled=review.cancelled.is_set)
            return True
        return task,review,confirm


def batch_review(store,*,revision,sheet_id,indices,serve,limit=18,decide=visual.model,catalog=True,continuous=False):
    from concurrent.futures import ThreadPoolExecutor
    # Technical lookups may proceed alongside the next public-page review.
    # Only this single worker may consult the catalog, never the browser tab.
    with ThreadPoolExecutor(max_workers=1) as executor:
        batch=Batch(store,revision,sheet_id,indices,limit,decide,executor if catalog else None)
        if type(continuous) is not bool or continuous and (len(batch.rows)<2 or len(batch.rows)!=len(indices)):
            raise ValueError("连续选型的物料行已变化，请按新清单确认")
        if batch.rows:
            task,review,confirm=batch.next_row()
            serve(task,review,log,confirm=confirm,batch=batch,**({"continuous":True} if continuous else {}))
        if len(batch.versions)>len(batch.excerpts) and catalog:
            log(batch_catalog=True)
    latest=batch.last_review
    result=(latest.outcome or {}) if latest else {}
    reason=("complete" if len(batch.versions)+len(batch.empty)==len(batch.rows) else
            "quota" if result.get("reason")=="QuotaUnavailable" else
            "attention" if result.get("status")=="waiting_user" else
            "scope" if result.get("status")=="stale_scope" else "interrupted")
    return dict(status="batch",total=len(batch.rows),attempted=len(batch.attempted),versions=batch.versions,reason=reason,
                **({"empty":batch.empty} if batch.empty else {}))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--project",type=Path,required=True)
    where=p.add_mutually_exclusive_group(required=True)
    where.add_argument("--part")
    where.add_argument("--batch",type=json.loads,help="工作台本次授权的京东采购行号列表，从 0 开始")
    where.add_argument("--row-index",type=int,help="无零件编号的物料按清单行号指定，从 0 开始")
    p.add_argument("--revision",required=True,type=int)
    p.add_argument("--sheet",required=True)
    p.add_argument("--site",required=True,choices=["JD","Taobao"])
    p.add_argument("--limit",type=int,default=18)
    p.add_argument("--extension",action="store_true",help="在项目的专用浏览器中使用只读选型扩展（仅京东）")
    p.add_argument("--retain",action="store_true",help="扩展终次确认后，保存本行可复核的商家候选")
    p.add_argument("--continuous",action="store_true",help="在配对页面明确显示本批延长时限，仅限多行逐项选型")
    args=p.parse_args()
    if args.continuous and args.batch is None:
        p.error("连续选型需要本次授权的多行清单")
    if args.extension and args.site!="JD":
        p.error("浏览器扩展目前仅支持京东")
    if args.retain and not args.extension:
        p.error("保存候选需要专用扩展终次确认")
    store=m1.Store(args.project)
    if args.batch is not None:
        if not args.retain or not args.extension or args.site!="JD":
            p.error("整单选型需要京东只读扩展和保存候选")
        from visual_loopback import serve_extension
        log(batch_result=batch_review(store,revision=args.revision,sheet_id=args.sheet,
            indices=args.batch,serve=serve_extension,limit=args.limit,continuous=args.continuous))
        sys.exit(0)
    task=visual.VisualTask.from_purchase(store,revision=args.revision,sheet_id=args.sheet,
                                       part=args.part,row_index=args.row_index,environment=args.site,limit=args.limit,
                                       retain=args.retain)
    if args.extension:
        from visual_loopback import serve_extension
        review=Review(task)
        extension_review(store,task,review,serve_extension,retain=args.retain)
    else:
        serve(task)
