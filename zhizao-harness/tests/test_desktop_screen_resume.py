"""Re-entry is for the original approved list, never for replaying a click."""
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from zhizao.m2_desktop_proof import refine_after_mismatch, resumable_query


class ScreenResume(unittest.TestCase):
    routes=("滑动轴承","直线轴承","导轨滑块")

    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name)
        self.store=SimpleNamespace(base=base,meta=base/".m1")
        folder=self.store.meta/"desktop-selection"
        folder.mkdir(parents=True)
        self.file=folder/("b"*32+".json")
        self.task=SimpleNamespace(_desktop_item=1,_desktop_queries=self.routes,
            _source=dict(environment="Taobao",revision=3,sheet_id="sheet",part="rail"))

    def receipt(self,stage="obscured",query=None,steps=None,**overrides):
        self.task._desktop_queries=self.routes
        if steps is None:
            steps=["search_sent","loading","observe_screen"]
            if stage=="obscured":
                steps.extend(("opening","listing_refused"))
        now=datetime.now(timezone.utc).isoformat()
        events=[dict(kind="progress",stage=s) if isinstance(s,str) else s for s in steps]
        events.append(dict(kind="result",stage=stage))
        row=dict(project=self.store.base.name,revision=3,id="sheet",item=1,part="rail",
                 platform="Taobao",run_id=self.file.stem,query=query or self.routes[0],
                 status="stopped",stage=stage,batch=dict(status="interrupted"),
                 started_at=now,finished_at=now,events=events)
        self.file.write_text(json.dumps(dict(row,**overrides)),encoding="utf8")

    def rejected(self):
        self.assertFalse(refine_after_mismatch(self.store,self.task))
        self.assertEqual(self.task._desktop_queries,self.routes)
        for q in self.routes:
            self.assertEqual(resumable_query(self.store,self.task,q),"")

    def test_only_original_query_after_hover_refusal_or_visual_block(self):
        for stage in ("obscured","screen_blocked"):
            for query in self.routes:
                with self.subTest(stage=stage,query=query):
                    self.receipt(stage,query)
                    self.assertEqual(refine_after_mismatch(self.store,self.task),query!=self.routes[0])
                    self.assertEqual(self.task._desktop_queries,
                                     (query,)+tuple(q for q in self.routes if q!=query))
                    for q in self.routes:
                        self.assertEqual(resumable_query(self.store,self.task,q),q if q==query else "")

    def test_wait_redraw_and_resume_do_not_require_another_submission(self):
        self.receipt(steps=["resume_results","screen_scope","observe_screen","wait_results",
                            "observe_screen","reobserve_titles","observe_screen","opening","listing_refused"])
        self.assertEqual(resumable_query(self.store,self.task,self.routes[0]),self.routes[0])

    def test_never_infer_a_withheld_click_from_intent_or_an_earlier_refusal(self):
        for steps in (["observe_screen","opening","listing_refused"],
                      ["search_sent","observe_screen","opening"],
                      ["search_sent","observe_screen","opening","listing_clicked"],
                      ["search_sent","observe_screen","opening","listing_clicked","listing_refused"],
                      ["search_sent","opening","listing_refused"],
                      ["search_sent","observe_screen","opening","listing_refused","opening"],
                      ["search_sent","observe_screen","opening","detail","listing_refused"],
                      ["search_sent","observe_screen","opening","listing_refused","identity_check"],
                      ["search_sent","refine","submit","observe_screen","opening","listing_refused"]):
            with self.subTest(steps=steps):
                self.receipt(query=self.routes[1],steps=steps)
                self.rejected()

    def test_manual_or_platform_interruption_never_becomes_a_visual_resume(self):
        for reason in ("signin","verification","account_abnormal","restricted","user_input",
                       "focus_changed","pause","cancelled","browser_prompt","page_error",
                       dict(kind="operator",stage="resume"),dict(kind="handoff",stage="obscured")):
            for stage in ("obscured","screen_blocked"):
                with self.subTest(reason=reason,stage=stage):
                    steps=[reason,"search_sent","observe_screen"]
                    if stage=="obscured":
                        steps.extend(("opening","listing_refused"))
                    self.receipt(stage,self.routes[1],steps)
                    self.rejected()

    def test_reentry_requires_matching_interrupted_workbench_record(self):
        for change in (dict(batch=None),dict(batch=dict(status="blocked")),
                       dict(batch=dict(status="interrupted",pausing=True)),
                       dict(batch=dict(status="interrupted",probe=True)),
                       dict(observation="operator"),dict(platform="JD"),dict(part="other"),
                       dict(revision=4),dict(item=0),dict(status="cancelled"),
                       dict(steps=["submit","observe_screen"]),
                       dict(steps=["search_sent","opening","observe_screen"]),
                       dict(steps=["search_sent"]),dict(events=[None])):
            with self.subTest(change=change):
                self.receipt("screen_blocked",self.routes[2],**change)
                self.rejected()
