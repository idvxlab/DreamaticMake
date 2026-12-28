"""Ranking hints cannot authorize a search, prove a specification or leak to the model."""
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from zhizao.m2_desktop_proof import recent_unresolved,resumable_query,refine_after_mismatch
from test_desktop_selection import Script, TITLE, QUERY, BOX, row, Hold
from desktop_selection import MAX_MODEL_STEPS


class Novelty(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=SimpleNamespace(base=Path(tmp.name), meta=Path(tmp.name)/".m1")
        self.dir=self.store.meta/"desktop-selection"
        self.dir.mkdir(parents=True)
        self.f=Script()
        self.task=self.f.task
        self.task._source.update(revision=1,part="rail",sheet_id="sheet")
        self.task._desktop_queries=(QUERY,)
        self.task.scope="a"*64

    def write(self, **change):
        now=datetime.now(timezone.utc).isoformat()
        observed=dict(title=TITLE,query=QUERY,url=self.f.product,scope=self.task.scope,
                      rows=[],observed_at=now)
        observed.update(change.pop("observed",{}))
        event=dict(project=self.store.base.name,revision=1,id="sheet",part="rail",item=0,platform="JD",
                   scope=self.task.scope,run_id=uuid4().hex,status="candidate",stage="assessed",
                   finished_at=now,reviewed=[observed])
        event.update(change)
        (self.dir/(event["run_id"]+".json")).write_text(json.dumps(event),encoding="utf8")

    def test_bound_to_exact_sheet_part_platform_and_unresolved_review(self):
        for invalid in [dict(project="other"),dict(revision=2),dict(part="board"),dict(id="new"),
                        dict(platform="Taobao"),dict(scope="b"*64),dict(reviewed=[[]]),
                        dict(status="running"),dict(finished_at=None),dict(observed=dict(rows=[{}])),
                        dict(observed=dict(query="unrelated")),dict(observed=dict(url="https://other.invalid")),
                        dict(observed=dict(observed_at=(datetime.now(timezone.utc)-timedelta(days=2)).isoformat()))]:
            self.write(**invalid)
        self.assertEqual(recent_unresolved(self.store,self.task),())
        self.write()
        self.write()
        hints=recent_unresolved(self.store,self.task)
        self.assertEqual(len(hints),1)
        self.assertEqual(hints[0][1],self.f.product)

    def test_unmodelled_line_cannot_leak_to_next_item(self):
        self.task._source.update(part="",line=7)
        self.write(part="",item=7)
        self.assertFalse(recent_unresolved(self.store,self.task))
        self.write(part="",item=6)
        self.assertTrue(recent_unresolved(self.store,self.task))

    def test_reentry_requires_corresponding_recent_unblocked_submission(self):
        self.task._desktop_item=0
        stamp=datetime.now(timezone.utc)
        event=dict(started_at=(stamp-timedelta(minutes=3)).isoformat(),query=QUERY,
                   status="stopped",stage="changes",batch={"position":1},events=[dict(stage="search_sent")])
        self.write(**event)
        self.assertEqual(resumable_query(self.store,self.task,QUERY),QUERY)
        self.assertFalse(resumable_query(self.store,self.task,"其他"))
        for patch_ in [dict(events=[]),dict(stage="verification"),dict(stage="restricted"),
                       dict(batch=None),dict(query="其他"),dict(observation="gate"),
                       dict(finished_at=(stamp-timedelta(days=3)).isoformat())]:
            for path in self.dir.glob("*.json"):
                path.unlink()
            self.write(**dict(event,**patch_))
            self.assertFalse(resumable_query(self.store,self.task,QUERY))
        self.write(**dict(event,started_at=stamp.isoformat(),stage="account_abnormal"))
        self.assertFalse(resumable_query(self.store,self.task,QUERY))

    def test_refinement_uses_only_existing_routes_for_a_failed_switch(self):
        self.task._desktop_item=0
        self.task._desktop_queries=(QUERY,"直线轴承 8mm")
        self.write(query=QUERY,batch={},status="stopped",stage="different_variant",
                   events=[dict(stage="variant_check",message="网页不可信型号 ZX9")])
        self.assertTrue(refine_after_mismatch(self.store,self.task))
        self.assertEqual(self.task._desktop_queries,("直线轴承 8mm",QUERY))
        self.assertFalse(refine_after_mismatch(self.store,self.task))

    def test_interrupted_refinement_cannot_add_a_route_or_justify_resubmission(self):
        self.task._desktop_item=0
        self.task._desktop_queries=(QUERY,"直线轴承 8mm")
        self.write(query="直线轴承 8mm",batch={},status="stopped",stage="timeout",
                   events=[dict(stage="search_focus")])
        self.assertTrue(refine_after_mismatch(self.store,self.task))
        self.assertEqual(self.task._desktop_queries[0],"直线轴承 8mm")
        self.assertFalse(resumable_query(self.store,self.task,"直线轴承 8mm"))
        self.task._desktop_queries=(QUERY,"线性轴承")
        self.assertFalse(refine_after_mismatch(self.store,self.task))

    def test_compare_fresh_before_revisiting_previous_inconclusive_card(self):
        for reject in [False,True]:
            with self.subTest(reject=reject):
                f=Script()
                f.view="results"
                f.runner.recent=((TITLE,f.product),)
                other=row("直线轴承 组合单元 R12",(300,430,570,490),50005,product="https://item.jd.com/123.html")
                cards=[f.card,other]
                seen=[]
                def choose(kind,data,picture):
                    seen.append(data["options"])
                    return {"index":0 if reject and len(seen)==1 else 1},{}
                f.runner.model=choose
                with patch.object(f.runner,"result_page",return_value=(BOX,f.results,cards)), \
                     patch.object(f.runner,"open_title"), patch.object(f.runner,"picture_rows"), \
                     patch.object(f.runner,"browse_more",side_effect=AssertionError("would skip deferred")):
                    chosen=f.runner.shortlist()
                self.assertEqual(seen,[[other.name],[TITLE]] if reject else [[other.name]])
                self.assertEqual(chosen,f.card if reject else other)
                self.assertEqual(f.runner.query,QUERY)
                self.assertFalse(f.runner.reviewed)

    def test_short_budget_does_not_open_an_unreviewable_candidate(self):
        f=self.f
        f.task._desktop_survey=True
        f.runner.steps=MAX_MODEL_STEPS-5
        self.assertTrue(f.runner.enough_for_visit())
        f.runner.steps+=1
        self.assertFalse(f.runner.enough_for_visit())
        f.view="results"
        with self.assertRaisesRegex(Hold,"review_limit"):
            f.runner.shortlist()
        self.assertFalse(f.actions)
        self.assertFalse(f.calls)
