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
        self.last_frame=None
        self.outcomes=[]

    def record(self,decision,variant,*,has_specs):
        self.evaluations.append(dict(
            variant=variant,status=decision["status"],
            has_variant_specs=has_specs,
            unknown=[c["label"] for c in decision["constraints"]
                     if c.get("status")=="unknown" and views.public(c.get("label"),110)][:6],
            incompatible=[c["label"] for c in decision["constraints"]
                          if c.get("status")=="fail" and views.public(c.get("label"),110)][:4]))
        self.outcomes.append("reviewed" if has_specs else "no_variant_specs")
        self.previous="reviewed"

    def skipped(self,reason):
        # Only the controller can add an observation. Do not carry page text,
        # rejected card names, URLs, or a model's free-form account diagnosis.
        if reason not in ("identity_unclear","choice_unclear","switch_unconfirmed","duplicate","conflicting_specs"):
            raise Hold("unconfirmed")
        self.outcomes.append(reason)
        self.previous="returned"

    @staticmethod
    def frame(query,nodes):
        # Layout and ranking changes invalidate click targets, but they don't
        # make the same merchandise a new opportunity to scroll or wait.
        # The same listing can expose different variants in its title.
        return query,frozenset((n.product,views.plain(n.name)) for n in nodes)

    def progress(self,frame):
        prior=self.last_frame
        return dict(last_visit=self.outcomes[-1] if self.outcomes else None,
                    outcomes={key:self.outcomes.count(key) for key in sorted(set(self.outcomes))},
                    remaining_visits=max(0,self.max_landings-len(self.outcomes)),
                    same_list=frame==prior,
                    changed_query=bool(prior and prior[0]!=frame[0]),
                    waits_on_list=self.waited.get(frame,0),scrolled_here=frame in self.scrolled)

    @staticmethod
    def _read(answer,allowed):
        action=answer.get("action") if isinstance(answer,dict) else None
        if not isinstance(action,str) or action not in allowed:
            raise Hold("unconfirmed")
        return action

    def list_action(self,job,frame,options,nodes,picture,*,can_scroll,screen=False,scroll_only=0):
        allowed=["finish","blocked"] if screen else ["finish"]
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
                     allowed=allowed,previous=self.previous,reviewed=list(self.evaluations),
                     progress=self.progress(frame),
                     prior_without_specs=[i for i,n in enumerate(options,1) if job.seen_without_specs(n)],
                     next_query=routes[0] if routes else "",remaining_calls=job.model_budget-job.steps)
        if screen:
            context["scroll_only"]=scroll_only
        answer=job.ask("navigate_screen" if screen else "navigate_results",context,picture)
        action=self._read(answer,allowed)
        index=answer.get("index")
        if (set(answer)!={"action","index"} or type(index)!=int or
                (not 1<=index<=len(options) if action=="open" else index!=0)):
            raise Hold("unconfirmed")
        return action,index

    def commit(self,frame,action):
        # Only count decisions after checking that the picture still matches.
        self.previous=action
        self.last_frame=frame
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
