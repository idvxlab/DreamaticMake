"""Opt-in real model check. Rendered fixture only, no browser, seller or project."""
import json
import os
from pathlib import Path
import sys
from time import monotonic

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"tools"),str(ROOT/"tests")]
from PIL import Image, ImageDraw, ImageFont
from test_desktop_selection import Script, Selection
from zhizao import codex_backend, m2_desktop_review


def sample():
    fixture=Script(selected=2)
    fixture.task._desktop_navigation=True
    fixture.task._desktop_survey=True
    fixture.pin_results=lambda view:(7,)
    def back(pin,view):
        assert pin==(7,) and view[1]==fixture.url
        fixture.actions.append("back")
        fixture.view="results"
        return True
    fixture.return_results=back
    font_path=Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts"/"msyh.ttc"
    sections=[["精密导向系列", "产品结构和尺寸见下方表格 ↓"],
              ["产品规格表 · R8", "内径      8 mm", "外径      15 mm", "以上为本规格全部参数"]]
    scrolls=[]
    def picture(area):
        left,top,right,bottom=area
        pic=Image.new("RGB",(right-left,bottom-top),"white")
        draw=ImageDraw.Draw(pic)
        if fixture.view=="results":
            draw.text((4,6),fixture.card.name,font=ImageFont.truetype(str(font_path),15),fill="#20262e")
        elif fixture.view=="detail":
            label="R6" if top<390 else "R8"
            draw.rectangle((0,0,pic.width-1,pic.height-1),outline="#c41b08" if label=="R8" else "#ccc",width=3)
            draw.text((18,7),label,font=ImageFont.truetype(str(font_path),17),fill="#222")
        elif fixture.view=="specs":
            for i,line in enumerate(sections[min(len(scrolls),1)]):
                draw.text((40,50+68*i),line,font=ImageFont.truetype(str(font_path),27),fill="#192339")
        else:
            raise AssertionError("Unexpected crop")
        return pic
    fixture.picture=picture
    deliver=fixture.deliver
    def send(view,action,**kw):
        if action=="scroll":
            scrolls.append(fixture.view)
        deliver(view,action,**kw)
    fixture.deliver=send
    trace=[]
    def decide(kind,data,picture):
        decision,usage=m2_desktop_review.infer(kind,data,picture)
        trace.append((kind,decision.get("action",decision.get("index"))))
        print(trace[-1],decision,flush=True)
        return decision,usage
    start=monotonic()
    job=Selection(fixture.task,fixture,fixture.events.append,fixture,
                  model=decide,delay=fixture.advance,clock=lambda:fixture.now)
    try:
        result=job.run()
        print(json.dumps(dict(trace=trace,inputs=fixture.actions,rows=result.get("rows",[]),
                              verdict=result["decision"]["status"]),ensure_ascii=False))
        assert ("navigate_results","open") in trace
        assert ("navigate_specs","scroll") in trace and ("navigate_specs","review") in trace
        assert scrolls.count("specs")==1 and fixture.actions.count("submit")==1
        assert any(c["field"]=="内径" and c["value"].replace(" ","")=="8mm" for c in result["rows"])
    finally:
        print(json.dumps(dict(model=codex_backend.configured_model(),elapsed=round(monotonic()-start,2),
                              usage=job.usage)))


if __name__=="__main__":
    sample()
