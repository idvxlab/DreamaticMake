"""Offline Windows desktop procurement comparison. The server only grades after exit."""
from __future__ import annotations
import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT/'tests'/'fixtures'/'desktop-store'
WORK = ROOT/'.runs'/'cua26'
sys.path[:0] = [str(ROOT), str(ROOT/'tools')]
import desktop_native as win


@contextmanager
def catalog(case, layout, mode):
    events = []
    page = FIXTURE.with_suffix('.html').read_bytes()
    site = '/shop/'+secrets.token_hex(14)+'?'+urlencode(dict(case=case,layout=layout,mode=mode))
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_GET(self):
            if self.path != site or self.headers.get('Host')!=host:
                return self.send_error(404)
            self.send_response(200)
            self.send_header('Content-Type','text/html;charset=utf-8')
            self.send_header('Content-Length',str(len(page)))
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Security-Policy',
                             "default-src 'none'; connect-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(page)

        def do_POST(self):
            if (self.path!='/event' or self.headers.get('Origin')!=origin or self.headers.get('Host')!=host
                    or self.headers.get('Sec-Fetch-Site')!='same-origin'
                    or self.headers.get_content_type()!='application/json' or len(events)>200):
                return self.send_error(403)
            n = int(self.headers.get("Content-Length","0"))
            if not 0<n<4096:
                return self.send_error(400)
            ev = json.loads(self.rfile.read(n))
            if isinstance(ev,dict) and (ev.get('case'),ev.get('layout'),ev.get('mode'))==(case,layout,mode):
                events.append(ev)
            self.send_response(204)
            self.end_headers()

    server = ThreadingHTTPServer(('127.0.0.1',0),Handler)
    host = '127.0.0.1:'+str(server.server_port)
    origin = 'http://'+host
    thread = Thread(target=server.serve_forever,kwargs=dict(poll_interval=.10),daemon=True)
    thread.start()
    try:
        yield origin+site,events
    finally:
        server.shutdown()
        server.server_close()
        thread.join(1)


@contextmanager
def launch(url, profile):
    # A separate, throwaway application window, never an attached profile.
    exe = Path(os.environ['ProgramFiles'])/'Google/Chrome/Application/chrome.exe'
    previous=win.u.GetForegroundWindow()
    requested=False
    process = subprocess.Popen([str(exe),'--user-data-dir='+str(profile),'--no-first-run',
            '--no-default-browser-check','--disable-sync','--disable-background-networking',
            '--force-renderer-accessibility','--window-size=1024,720','--window-position=48,45',
            '--app='+url], stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    h=None
    try:
        until=monotonic()+15
        while monotonic()<until and process.poll() is None:
            windows = [w for w in win.chrome_windows(process.pid) if '智造选型实验' in win.title(w)]
            if len(windows)==1:
                h=windows[0]
                if not requested:
                    win.present_new(h,process.pid,previous)
                    requested=True
                if win.u.GetForegroundWindow()==h:
                    break
            sleep(.15)
        if not h:
            raise win.Hold("no_local_target")
        sleep(.45)
        def guard():
            if process.poll() is not None or '智造选型实验' not in win.title(h):
                raise win.Hold("wrong_window")
            win.front(h,process.pid)
        guard()
        yield h,guard
    finally:
        if h and win.owner(h)==process.pid and '智造选型实验' in win.title(h):
            win.u.PostMessageW(h,0x0010,0,0)
        try:
            process.wait(2)
        except subprocess.TimeoutExpired:
            # Only the process launched above in our own isolated profile.
            if process.poll() is None:
                process.terminate()
                process.wait(4)


def run_one(route,case,layout,mode,run,policy):
    started=monotonic()
    book=json.loads(FIXTURE.with_suffix('.json').read_text(encoding='utf-8'))
    spec=book['cases'][case]
    events=[]
    name='-'.join((route,case,layout,mode))
    result=dict(route=route,case=case,layout=layout,mode=mode,policy=policy,environment='local_fixture')
    try:
        with catalog(case,layout,mode) as (url,events),launch(url,WORK/'browser'/run) as (h,guard):
            reader=win.Reader(h)
            rect,observed,rows=reader.snapshot()
            if policy=='inspect':
                print(rect,observed==url,repr(observed[:24]),flush=True)
                for row in rows[:50]: print(row,flush=True)
                result['state']='observed'
            else:
                from desktop_procurement import run_session
                driver=import_module("desktop_"+route).Driver(h,guard)
                try:
                    run_session(reader=reader,driver=driver,guard=guard,origin=url,query=spec['query'],
                                requirements=spec['requirements'],result=result,policy=policy,work=WORK)
                finally:
                    result['driver_events']=getattr(driver,'events',[])
                    driver.close()
            sleep(.25)
    except Exception as ex:
        import traceback
        traceback.print_exc()
        result.update(state='held',reason=str(ex)[:180],error=type(ex).__name__)
    result.update(seconds=round(monotonic()-started,2),events=sorted(events,key=lambda v:v.get('seq',0)))
    out=WORK/'reports'/run/(name+'.json')
    out.parent.mkdir(exist_ok=True,parents=True)
    out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(name,result['state'],result.get('reason'),[e.get('event') for e in events],result['seconds'],flush=True)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('route',choices=['native','hcu','cuadriver'])
    parser.add_argument('case',choices=['servo','board','cable','power','bearing'])
    parser.add_argument('--layout',choices=['a','b'],default='a')
    parser.add_argument('--mode',choices=['normal','missing','conflict','challenge','scroll'],default='normal')
    parser.add_argument('--policy',choices=['inspect','probe','model','reuse','mixed'],default='inspect')
    args=parser.parse_args()
    tag=secrets.token_hex(5)
    print(tag,flush=True)
    run_one(args.route,args.case,args.layout,args.mode,tag,args.policy)
