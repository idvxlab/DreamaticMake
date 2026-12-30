"""Opt-in contract check for the Harness reader on its last public detail.

No input driver calls, screenshots, suggestions, logging of page text or evidence.
A developer must name the local project and the stopped workbench receipt.
"""
from datetime import datetime
import os
from pathlib import Path
import re
from types import SimpleNamespace
import unittest

from desktop_native import Node
from desktop_window import Window, exclusive
from desktop_option_groups import _key, _label, _plain
from desktop_visible_choice import viewport
from zhizao import m2_desktop_views as v
from zhizao.m2_desktop_guard import classify
from zhizao.m2_desktop_plan import _load, _time


def _classes(n):
    # Only boolean flags from a closed vocabulary. Never print ARIA values.
    flags=[]
    for key in ("readonly","selected","checked","pressed","expanded","modal","disabled","hidden"):
        m=re.search(key+r"\s*=\s*(true|false)?",n.props,re.I)
        if m:
            flags.append(key+"="+(m.group(1) or "other").lower())
    return ",".join(flags) or "none"


@unittest.skipUnless(os.name=="nt" and os.getenv("ZHIZAO_TEST_LAYOUT_RUN"),
                     "requires explicit on-screen diagnostic of a stopped desktop review")
class NativeLayout(unittest.TestCase):
    def test_last_public_landing(self):
        project=os.environ["ZHIZAO_TEST_LAYOUT_PROJECT"]
        self.assertTrue(bool(re.fullmatch("[A-Za-z0-9_-]+",project)))
        folder=Path(__file__).resolve().parents[1]/".runs"/"m1"/project/".m1"/"desktop-selection"
        rid=os.environ["ZHIZAO_TEST_LAYOUT_RUN"]
        end=_load(folder,rid)
        self.assertTrue(end.get("status")=="stopped" and end.get("project")==project and
                        end.get("route")=="Windows 原生" and end.get("platform")=="Taobao"
                        and end.get("browser") in ("chrome","edge") and not end.get("observation")
                        and end.get("stage") in ("screen_blocked","unconfirmed","changes")
                        and 0<=datetime.now().timestamp()-_time(end.get("finished_at"))<1800)
        self.assertTrue(all(_time(_load(folder,p.stem).get("started_at"))<=_time(end["started_at"])
                            for p in folder.glob("*.json")))
        events=end["events"]
        start=max(i for i,e in enumerate(events) if e["stage"]=="opening")
        self.assertTrue("detail" in [e["stage"] for e in events[start:]] and
                        all(e["kind"]=="progress" and e["stage"] in
                            ("opening","listing_clicked","detail","loading","observe_options","browse_options",
                             "wait_options","reobserve_options","variant_check","visible_options")
                            for e in events[start:-1]))
        name=re.search("「([^「」]+)」",events[start]["message"])
        self.assertTrue(bool(name))
        with exclusive():
            win=Window.attach("Taobao",lambda:None,end["browser"],resume=True)
            self.assertTrue(win.entry_detail)
            view=win.observe()
            box,url,rows=view
            self.assertEqual(classify(url,rows,"Taobao"),"detail")
            product=v.canonical(url,"Taobao")
            self.assertTrue(bool(product))
            card=Node(50005,name[1],(0,0,0,0),False,"",product)
            header=v.recipient(box,rows,card,url,"Taobao")
            self.assertTrue(header is not None)
            groups=[n for n in rows if n.role==50020 and _label(_key(n))
                    and n.box[1]>header.box[3] and abs(n.box[0]-header.box[0])<100]
            hints=[]
            job=SimpleNamespace(site="Taobao",bound_card=card,attached=True,navigation=True,window=win,
                                product=product,variant="")
            layout=viewport(job,view,header,reasons=hints)
            print("title-overlap",sum(n!=header and v.overlap(n.box,header.box) for n in rows))
            print("heading states",[(bool(_plain(box,n)),_classes(n)) for n in groups])
            print("layout",hints,"eligible",len(layout[1]) if layout else 0)
            self.assertTrue(layout is not None,"no independently verifiable option region")
            self.assertTrue(any(win.hit(n,n.center) for n in layout[1]),"all option targets obstructed")
