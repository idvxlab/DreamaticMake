"""Opt-in: real vision model on a simulated storefront. Reads an engineering brief, never updates its bill."""
import argparse
import base64
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from zhizao import m1, m2_purchase, m2_visual_agent


def emit(**entry):
    print(json.dumps(entry,ensure_ascii=False),flush=True)


class Bench:
    def __init__(self,exe,folder,scope,reverse,stock_change=False):
        self.folder=folder
        source=ROOT/"tests"/"fixtures"/"visual-sourcing.html"
        html=source.read_text(encoding="utf-8").replace("__SCOPE__",scope).replace("__REVERSE__",json.dumps(reverse))
        html=html.replace("__STOCK_CHANGE__",json.dumps(stock_change))
        fixture=folder/"fixture.html"
        fixture.write_text(html,encoding="utf-8")
        self.proc=subprocess.Popen([str(exe),str(fixture),str(folder/"webview")],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,encoding="utf-8-sig",errors="strict",
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        self.frames=0
        self.saw_delisting=False
        try:
            self.ready=self.receive()
        except BaseException:
            self.close()
            raise

    def receive(self):
        line=self.proc.stdout.readline(2_000_000)
        if not line.endswith("\n"):
            raise RuntimeError("验收窗口没有返回完整消息")
        return json.loads(line.lstrip("\ufeff"))

    def call(self,**data):
        self.proc.stdin.buffer.write((json.dumps(data,ensure_ascii=False)+"\n").encode("utf-8"))
        self.proc.stdin.buffer.flush()
        return self.receive()

    def observe(self):
        frame=self.call(action="observe")
        if frame.get("meta",{}).get("product")=="sold" and frame["meta"].get("stockUpdated") is True:
            self.saw_delisting=True
        self.frames+=1
        if "png" in frame:
            # Only ever synthetic pages. The production controller never saves screenshots.
            (self.folder/f"local-{self.frames:02}.png").write_bytes(base64.b64decode(frame["png"],validate=True))
        return frame

    def act(self,command):
        reply=self.call(action="act",command=command)
        time.sleep(0.18)
        return reply

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            self.proc.wait(5)
        self.proc.stdout.close()


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--exe",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--project",type=Path,required=True)
    p.add_argument("--part",required=True)
    p.add_argument("--reverse",action="store_true")
    p.add_argument("--stock-change",action="store_true",help="First apparent match has been delisted")
    args=p.parse_args()
    st=m1.Store(args.project.resolve())
    state=st.read()
    sheet=m2_purchase.view(st,state,m1.current(st,state))[1]
    task=m2_visual_agent.VisualTask.from_purchase(st,revision=state["revision"],sheet_id=sheet["id"],
        part=args.part,environment="simulation",progress=lambda row:emit(turn=row))
    emit(source=st.base.name,revision=state["revision"],part=args.part,query=task.goal["query"],
         constraints=task.goal["requirements"],check_only=task.goal.get("check_only",[]),
         simulation=True,model=m2_visual_agent.codex_backend.configured_model())
    folder=args.out.resolve()
    folder.mkdir(parents=True,exist_ok=False)
    bench=Bench(args.exe.resolve(),folder,task.scope,args.reverse,args.stock_change)
    started=time.monotonic()
    try:
        if not bench.ready.get("ready"):
            raise RuntimeError(str(bench.ready)[:180])
        result=task.run(bench)
        result.update(stock_change=args.stock_change,reverse=args.reverse,saw_delisting=bench.saw_delisting,
                      elapsed_s=round(time.monotonic()-started,2),turns=task.budget_used)
        (folder/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
        emit(outcome={k:v for k,v in result.items() if k!="trace"})
        evidence=result.get("evidence",{})
        assert result["status"]=="candidate" and evidence["variant"]=="P10 薄壳"
        assert set(evidence["quotes"])=={"P10 薄壳 "+x for x in
          ("机身厚度 12 mm","供电电压 5 V","逻辑电平 3.3 V","可控总摆角 90°","控制方式 位置控制","接线方式 免焊插头")}
        assert any(turn["action"]=="wait" for turn in result["trace"])
        if args.stock_change:
            assert bench.saw_delisting
        assert not any(turn["result"]=="denied" for turn in result["trace"])
    finally:
        bench.close()


if __name__=="__main__":
    main()
