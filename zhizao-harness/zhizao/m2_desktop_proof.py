"""Keep a completed, independently checked SKU separate from later navigation.

Only the local review worker can issue these observations. They contain public
product fields, never the browser picture, user data or a verdict. The UI's
reviewed list is only a locator; display text cannot create engineering evidence.
"""
from datetime import datetime
import json
import re

from . import m2_desktop_review as review, m2_desktop_views as view
from .m1_rules import digest
from .m1_store import _check, _directory, _encode, _write

# Transport capacity, not a target. Mirror maxReviewed in desktop-workbench.cjs.
MAX_REVIEWED=6
_LATER_FAILURES={"identity","different_variant","unconfirmed","review_limit","changes"}
_FIELDS=("scope","observed_at","variant","heading","query","url","rows")


def eligible(result):
    return (not result.get("observation") and
            ((result.get("status")=="candidate" and result.get("stage")=="assessed")
             or (result.get("status")=="stopped" and result.get("stage") in _LATER_FAILURES)))


def _recent_batch(store,task):
    from .m2_desktop_plan import _load, _time, fresh
    source=getattr(task,"_source",{})
    index=getattr(task,"_desktop_item",None)
    if (source.get("environment") not in ("JD","Taobao") or type(index) is not int or index<0
            or not getattr(task,"_desktop_queries",())):
        return ""
    folder=store.meta/"desktop-selection"
    if not folder.exists():
        return ""
    _check(folder,directory=True)
    last=None
    for path in folder.glob("*.json"):
        r=_load(folder,path.stem)
        if (r.get("project")!=store.base.name or r.get("revision")!=source.get("revision")
                or r.get("id")!=source.get("sheet_id") or r.get("item")!=index
                or (r.get("part") or "")!=(source.get("part") or "")
                or r.get("platform")!=source.get("environment") or not r.get("finished_at")):
            continue
        if not last or _time(r.get("started_at"))>_time(last.get("started_at")):
            last=r
    if (not last or last.get("status")!="stopped" or last.get("observation")
            or last.get("query") not in task._desktop_queries
            or not isinstance(last.get("batch"),dict) or not fresh(dict(observed_at=last["finished_at"]))
            or not isinstance(last.get("events"),list)):
        return ""
    return last


def _screen_interruption(last):
    """Only authorize re-observing the list on explicit batch re-entry.

    An 'opening' event is intent, not proof that the click was withheld.
    Require the worker's refusal immediately after the intent. Neither
    screen outcome can stand in for a platform or operator handoff.
    """
    from .m2_desktop_guard import HANDOFF, HARD_STOPS
    stage=last.get("stage")
    batch=last["batch"]
    events=last["events"]
    if (stage not in ("obscured","screen_blocked") or batch.get("status")!="interrupted"
            or batch.get("pausing") or batch.get("probe") or not events
            or not isinstance(events[-1],dict) or events[-1].get("kind")!="result"
            or events[-1].get("stage")!=stage):
        return False
    steps=[]
    for event in events[:-1]:
        if not isinstance(event,dict) or event.get("kind")!="progress":
            return False
        name=event.get("stage")
        if (not isinstance(name,str) or name in HANDOFF or name in HARD_STOPS
                or name in ("pause","recheck","resumed","verification_timeout","signin_timeout")):
            return False
        steps.append(name)
    tail=["observe_screen"]
    if stage=="obscured":
        tail.extend(("opening","listing_refused"))
    if steps[-len(tail):]!=tail:
        return False
    # Look only at the current query. A previous search followed by a new
    # refine/submit or an unconfirmed visit cannot justify this re-entry.
    for name in reversed(steps[:-len(tail)]):
        if name in ("search_sent","resume_results"):
            return True
        if name not in ("loading","screen_scope","observe_screen","reobserve_titles",
                        "wait_results","browse_results"):
            return False
    return False


def refine_after_mismatch(store,task):
    """Try the next existing engineering route, never words from a failed SKU."""
    routes=getattr(task,"_desktop_queries",())
    if len(routes)<2:
        return False
    last=_recent_batch(store,task)
    if not last:
        return False
    stages={e["stage"] for e in last["events"] if isinstance(e,dict) and isinstance(e.get("stage"),str)}
    lookup_interrupted=(last.get("stage") in ("timeout","changes","results_unreadable","edge_scope","target_changed")
                        and stages.intersection(("search_focus","search_sent","resume_results")))
    if last.get("stage")=="different_variant" and "variant_check" in stages and last["query"]==routes[0]:
        task._desktop_queries=routes[1:]+routes[:1]
    elif last["query"]!=routes[0] and (lookup_interrupted or _screen_interruption(last)):
        # Prioritize only a current approved route, without carrying over any
        # product, address, evidence or text outside the existing route set.
        task._desktop_queries=tuple(sorted(routes,key=lambda q:q!=last["query"]))
    else:
        return False
    return True


def resumable_query(store,task,query):
    """An interrupted results capture can resume only its own recent search."""
    last=_recent_batch(store,task)
    if not last or last.get("query")!=query:
        return ""
    if last.get("stage") in ("obscured","screen_blocked"):
        return query if _screen_interruption(last) else ""
    if last.get("stage") not in ("changes","results_unreadable","edge_scope","target_changed"):
        return ""
    return query if any(isinstance(e,dict) and e.get("stage") in ("search_sent","resume_results")
                        for e in last["events"]) else ""


def recent_unresolved(store,task):
    """Shortlist hints only. No measurements, search terms or actions are replayed."""
    from .m2_desktop_plan import _load, _time, fresh
    source=getattr(task,"_source",{})
    platform=source.get("environment")
    if platform not in ("JD","Taobao") or not source.get("sheet_id") or not getattr(task,"scope",None):
        return ()
    folder=store.meta/"desktop-selection"
    if not folder.exists():
        return ()
    _check(folder,directory=True)
    latest=[]
    for path in folder.glob("*.json"):
        run=_load(folder,path.stem)
        if (run.get("scope")!=task.scope or run.get("project")!=store.base.name
                or run.get("platform")!=platform or run.get("id")!=source["sheet_id"]
                or run.get("revision")!=source["revision"]
                or (run.get("part") or "")!=(source.get("part") or "")
                or (not source.get("part") and run.get("item")!=source.get("line",0)-1)
                or not run.get("finished_at") or not eligible(run)
                or not isinstance(run.get("reviewed"),list)):
            continue
        for row in run["reviewed"][:MAX_REVIEWED]:
            if (not isinstance(row,dict) or row.get("scope")!=task.scope or row.get("rows")!=[]
                    or row.get("query") not in task._desktop_queries or not fresh(row)
                    or not view.public(row.get("title")) or not isinstance(row.get("url"),str)
                    or not row["url"] or view.canonical(row["url"],platform)!=row["url"]):
                continue
            latest.append((_time(row["observed_at"]),view.plain(row["title"]),row["url"]))
    return tuple(dict.fromkeys((title,url) for _,title,url in sorted(latest,reverse=True)))[:9]


def _value(source,scope,row):
    if (not isinstance(row,dict) or not isinstance(scope,str) or not re.fullmatch("[0-9a-f]{64}",scope)
            or row.get("scope")!=scope or not isinstance(row.get("rows"),list)
            or not row["rows"] or review.valid_rows(row["rows"])!=row["rows"]
            or not view.public(row.get("query"),96)
            or not review.column_matches(row.get("heading"),row.get("variant"))
            or not isinstance(row.get("url"),str) or not row["url"]
            or view.canonical(row["url"],source["platform"])!=row["url"]
            or not isinstance(row.get("observed_at"),str)):
        return None
    data={**{k:source.get(k) for k in ("project","revision","id","part","platform")},
          **{k:row[k] for k in _FIELDS}}
    if not data["part"]:
        # An unmodelled supply is identified by its position only within
        # this exact sheet. VisualTask.scope also covers its full need digest.
        index=source.get("item")
        if type(index) is not int or index<0:
            return
        data.update(item=index,part="")
    return data


def record(store,task,result):
    if not eligible(result) or not result.get("reviewed"):
        return
    source=task._source
    if source.get("environment") not in ("JD","Taobao"):
        return
    origin=dict(project=store.base.name,revision=source["revision"],part=source.get("part"),
                platform=source["environment"],id=source["sheet_id"])
    if not origin["part"]:
        line=source.get("line")
        if (type(line) is not int or line<1 or not isinstance(source.get("binding"),str)
                or not re.fullmatch("[0-9a-f]{64}",source["binding"])):
            return
        origin.update(item=line-1,part="")
    index=getattr(task,"_desktop_item",None)
    if (type(index) is int and index>=0 and result.get("status")=="candidate"
            and result.get("stage")=="assessed" and origin.get("item",index)==index):
        for row in result["reviewed"][:MAX_REVIEWED]:
            opt=_option_value(dict(origin,item=index),task.scope,row)
            if opt and opt["query"] in task._desktop_queries:
                task.check()
                folder=_directory(store.meta/"desktop-option-proof")
                path=folder/(digest(opt)+".json")
                if not path.exists():
                    _write(path,_encode(opt))
    for row in result["reviewed"][:MAX_REVIEWED]:
        data=_value(origin,task.scope,row)
        if not data or data["query"] not in task._desktop_queries:
            continue
        task.check()
        folder=_directory(store.meta/"desktop-proof")
        path=folder/(digest(data)+".json")
        if not path.exists():
            _write(path,_encode(data))


def recover(store,run):
    """Reconstruct only the worker's separate measurements within this run."""
    if not eligible(run) or run.get("platform") not in ("JD","Taobao"):
        return
    rows=run.get("reviewed")
    if not isinstance(rows,list) or not 1<=len(rows)<=MAX_REVIEWED:
        return
    for row in rows:
        try:
            data=_value(run,run.get("scope"),row)
            if not data:
                continue
            first,at,last=[datetime.fromisoformat(stamp.replace("Z","+00:00"))
                           for stamp in (run["started_at"],data["observed_at"],run["finished_at"])]
            if not (first.tzinfo and at.tzinfo and last.tzinfo and first<=at<=last):
                continue
            fingerprint=digest(data)
            folder=store.meta/"desktop-proof"
            _check(folder,directory=True)
            path=folder/(fingerprint+".json")
            _check(path)
            if path.stat().st_size>65000 or json.loads(path.read_bytes())!=data:
                continue
            yield fingerprint,data
        except (OSError,TypeError,KeyError,AttributeError,ValueError,OverflowError,RecursionError):
            continue


def _option_value(source,scope,row):
    """A second, blind read of the selected option is a trial reference only."""
    if not isinstance(row,dict) or not isinstance(row.get("option_reference"),dict):
        return
    opt=row["option_reference"]
    variant=row.get("variant")
    if (not isinstance(scope,str) or not re.fullmatch("[0-9a-f]{64}",scope)
            or row.get("scope")!=scope or row.get("rows")!=[] or row.get("heading")
            or not view.public(variant,115) or not view.public(row.get("query"),96)
            or not isinstance(row.get("url"),str) or not row["url"]
            or view.canonical(row["url"],source.get("platform"))!=row["url"]
            or not isinstance(row.get("observed_at"),str)
            or type(source.get("item")) is not int or source["item"]<0
            or set(opt)!={"source","label","figure_id","group_id","index","count","marker","rows"}
            or opt["source"]!="selected_option" or opt["label"]!=variant
            or opt["marker"] not in ("check","border","fill")
            or type(opt["index"]) is not int or type(opt["count"]) is not int
            or not (2<=opt["count"]<=16 and 1<=opt["index"]<=opt["count"])
            or any(not isinstance(x,str) or not re.fullmatch("[0-9a-f]{64}",x)
                   for x in (opt["figure_id"],opt["group_id"]))):
        return
    from .m2_option_specs import explicit_rows
    rows=explicit_rows(variant)
    if not rows or opt["rows"]!=rows or review.valid_rows(rows)!=rows:
        return
    return {**{k:source.get(k) for k in ("project","revision","id","item","platform")},
            "part":source.get("part") or "",
            **{k:row[k] for k in ("scope","observed_at","variant","query","url","option_reference")}}


def recover_option(store,run):
    """Never synthesize a trial input from UI text or an incomplete observation."""
    if (run.get("status")!="candidate" or run.get("stage")!="assessed" or run.get("observation")
            or run.get("source")!="merchant" or run.get("platform") not in ("JD","Taobao")
            or run.get("project")!=store.base.name or not isinstance(run.get("reviewed"),list)
            or not 1<=len(run["reviewed"])<=MAX_REVIEWED):
        return
    for row in run["reviewed"]:
        try:
            data=_option_value(run,run.get("scope"),row)
            if not data:
                continue
            first,at,last=[datetime.fromisoformat(stamp.replace("Z","+00:00"))
                           for stamp in (run["started_at"],data["observed_at"],run["finished_at"])]
            if not (first.tzinfo and at.tzinfo and last.tzinfo and first<=at<=last):
                continue
            fingerprint=digest(data)
            folder=store.meta/"desktop-option-proof"
            _check(folder,directory=True)
            path=folder/(fingerprint+".json")
            _check(path)
            if path.stat().st_size<=32000 and json.loads(path.read_bytes())==data:
                yield fingerprint,data
        except (OSError,TypeError,KeyError,AttributeError,ValueError,OverflowError,RecursionError):
            continue
