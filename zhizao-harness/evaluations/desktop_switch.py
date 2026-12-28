"""Native switch test. Isolated Chrome, loopback fixture, no external store or saved credentials."""
from __future__ import annotations
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from pathlib import Path
import json,sys,uuid
from threading import Thread,Event
from time import monotonic
from types import SimpleNamespace
from urllib.parse import parse_qs,urlsplit,quote

from desktop_routes import ROOT,launch,win
from desktop_window import Window,exclusive
from desktop_selection import Selection
from zhizao import m2_desktop_review, m2_requirements

def run(real):
    # The adapter is installed on this test instance only. All pointer events,
    # focus checks, contact sheets and readbacks go through the production driver.
    path="/"+uuid.uuid4().hex
    html=(ROOT/"tests/fixtures/desktop-switch.html").read_bytes()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            if self.path!=path or self.headers.get("Host")!=host:
                return self.send_error(404)
            self.send_response(200)
            self.send_header('Content-Type','text/html;charset=utf-8')
            self.send_header('Content-Length',str(len(html)))
            self.send_header('Content-Security-Policy',
              "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(html)
    srv=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    host='127.0.0.1:'+str(srv.server_port)
    origin="http://"+host
    Thread(target=srv.serve_forever,daemon=True).start()
    started=monotonic()
    stages=[]
    def log(e):
        print(e["stage"],e["message"],flush=True)
        stages.append(e["stage"])
        if e["type"]=="handoff":
            raise win.Hold(e["stage"])
    def planned(kind,data,image):
        answer={"shortlist":{"index":1},
          "choose":{"index":2,"current":1},
          "read":{"action":"read","heading":"R8","rows":[{"field":"内径","value":"8 mm"},{"field":"外径","value":"15 mm"}]},
          "crosscheck":{"selectedColumn":"R8","indices":[1,2],"conflict":False}}[kind]
        return answer,{}
    def check():
        if monotonic()-started>(400 if real else 65): raise win.Hold("timeout")
    def translate():
        bounds,address,rows=snapshot()
        if address.split("?",1)[0]!=origin+path:raise win.Hold("unknown_origin")
        query=parse_qs(urlsplit(address).query)
        if query.get("product")==["1"]:
            url="https://item.taobao.com/item.htm?id=123&skuId="+query["skuId"][0]
        elif query.get("q"):
            url="https://s.taobao.com/search?q="+quote(query['q'][0])
        else: url="https://www.taobao.com/"
        return bounds,url,rows
    home=ROOT/".runs"/"p01-local"/uuid.uuid4().hex
    home.parent.mkdir(exist_ok=True,parents=True)
    try:
        with exclusive(),launch(origin+path,home) as (hwnd,bound):
            window=Window(hwnd,win.owner(hwnd),"Taobao",bound)
            snapshot=window.reader.snapshot
            window.reader.snapshot=translate
            item=dict(name="直线轴承",line=1,part="guide",query="直线轴承",urls=[],detail="",specified="",
                      specs=[dict(value="内径 8 mm",basis="user")])
            task=SimpleNamespace(goal={"query":"直线轴承","requirements":["内径=8 mm"]},
                _fit_context=m2_requirements.build(item),check=check,_source={"environment":"Taobao","revision":2},
                scope="local-fixture")
            job=Selection(task,window,log,SimpleNamespace(check=check,resume=Event()),
                          model=m2_desktop_review.infer if real else planned)
            try:
                data=job.run()
            except win.Hold:
                box,address,rows=snapshot()
                if address.startswith(origin+path):
                    print([(r.role,r.name[:30],r.box,r.props[:60]) for r in rows if r.role in (50004,50000,50020)][:16])
                raise
            end=parse_qs(urlsplit(snapshot()[1]).query)
            assert end.get("skuId")==["8"] and end.get("specs")==["yes"],end
            assert stages.count("submit")==stages.count("switch")==1
            assert any(row["field"]=="内径" and row["value"].replace(" ","")=="8mm" for row in data["rows"])
            assert data["decision"]["recommended"] and data["variant"].startswith("R8")
            print(json.dumps(dict(test="loopback",model=real,variant=data["variant"],rows=data["rows"],
              usage=data["usage"],seconds=round(monotonic()-started,1)),ensure_ascii=False))
    finally:
        srv.shutdown()
        srv.server_close()

if __name__=="__main__":
    run("--model" in sys.argv)
