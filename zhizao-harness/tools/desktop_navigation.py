"""One visual decision per observation. No window, input or URL capability.

Only crops from the existing public-area reader reach the reviewer. A decision
is a proposal against that exact frame, never evidence or a purchase verdict.
"""
from __future__ import annotations

from desktop_native import Hold
from zhizao import m2_desktop_views as views
from zhizao.m2_desktop_proof import MAX_REVIEWED


class Navigation:
    # Safety ceilings for one line. An abandoned landing is not an inspected SKU.
    model_budget=30
    max_landings=9
    max_reviewed=MAX_REVIEWED

    def __init__(self):
        self.scrolled=set()
        self.waited={}
        self.previous="start"
        self.evaluations=[]

    def record(self,decision,variant):
        self.evaluations.append(dict(
            variant=variant,status=decision["status"],
            unknown=[c["label"] for c in decision["constraints"]
                     if c.get("status")=="unknown" and views.public(c.get("label"),110)][:6],
            incompatible=[c["label"] for c in decision["constraints"]
                          if c.get("status")=="fail" and views.public(c.get("label"),110)][:4]))
        self.previous="reviewed"

    @staticmethod
    def _read(answer,allowed):
        action=answer.get("action") if isinstance(answer,dict) else None
        if not isinstance(action,str) or action not in allowed:
            raise Hold("unconfirmed")
        return action

    def list_action(self,job,frame,options,nodes,picture,*,can_scroll):
        allowed=["finish"]
        if options:
            allowed.append("open")
        if can_scroll and frame not in self.scrolled:
            allowed.append("scroll")
        if self.waited.get(frame,0)<2:
            allowed.append("wait")
        routes=[q for q in job.queries if q not in job.tried]
        if routes:
            allowed.append("refine")
        context=dict(job.goal,options=[views.clean(n.name) for n in options],
                     page_text=[views.clean(n.name) for n in nodes] if not options else [],
                     allowed=allowed,previous=self.previous,reviewed=self.evaluations,
                     next_query=routes[0] if routes else "",remaining_calls=job.model_budget-job.steps)
        answer=job.ask("navigate_results",context,picture)
        action=self._read(answer,allowed)
        index=answer.get("index")
        if (set(answer)!={"action","index"} or type(index)!=int or
                (not 1<=index<=len(options) if action=="open" else index!=0)):
            raise Hold("unconfirmed")
        return action,index

    def commit(self,frame,action):
        # Only count decisions after checking that the picture still matches.
        self.previous=action
        if action=="scroll":
            self.scrolled.add(frame)
        if action=="wait":
            self.waited[frame]=self.waited.get(frame,0)+1

    def detail_action(self,job,picture,*,may_wait):
        allowed=["review","scroll"]
        if may_wait:
            allowed.append("wait")
        image=picture.copy()
        image.thumbnail((680,900))
        data=dict(job.goal,variant=job.variant,screen=len(job.page_reads),
                  allowed=allowed,remaining_calls=job.model_budget-job.steps)
        answer=job.ask("navigate_specs",data,image)
        action=self._read(answer,allowed)
        if set(answer)!={"action"}:
            raise Hold("unconfirmed")
        return action
