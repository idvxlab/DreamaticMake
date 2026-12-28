"""Select the evidence a question needs without resending an entire printer BOM."""
import re
from urllib.parse import quote


def pending_turn(previous, request, reason, kind):
    turn = {"request":request, "reason":reason, "type":kind}
    if previous:
        history = list(previous.get("earlier_turns", []))
        last = {key:previous.get(key) for key in ("request", "reason", "type")}
        if last != turn:
            history.append(last)
        if history:
            turn["earlier_turns"] = history
    return turn


def tokens(text):
    text = str(text).lower()
    words = set(re.findall(r"[a-z0-9][a-z0-9_.-]+", text))
    for word in re.findall(r"[\u3400-\u9fff]+", text):
        words.update(word[i:i+2] for i in range(len(word) - 1))
    return words


def select(rows, query, fields, limit, include_unmatched=False):
    terms = tokens(query)
    ranked = []
    for i, row in enumerate(rows):
        score = 0
        for weight, field in enumerate(reversed(fields), 1):
            score += weight * len(terms & tokens(row.get(field, "")))
        if score or include_unmatched:
            ranked.append((-score, i, row))
    ranked.sort(key=lambda item: item[:2])
    return [row for _, _, row in ranked[:limit]]


def find_pages(active, request):
    manual = active.get("artifacts", {}).get("manual")
    if (not manual or not re.search(r"几页|哪[几一]?[页章]|哪一节|手册页|page number", request, re.I)
            or re.search(r"改[为成到]|生成|换成|做一台|再帮|另外", request)):
        return []
    query = re.sub(r"装配手册|手册|哪一?[页章]|第?几页|应该|请问", " ", request)
    steps = select(active["steps"], query, ("title", "instruction"), 2)
    results = []
    for step in steps:
        if not step.get("manual_pages"):
            continue
        start, end = step["manual_pages"]
        page = start
        for match in re.finditer(r"第\s*(\d+)\s*页(?:起|要求)([^。；]+)", step["instruction"]):
            phrase = match[2]
            if start <= int(match[1]) <= end and (tokens(query) & tokens(phrase) or "皮带" in query and "穿带" in phrase):
                page = int(match[1])
                break
        results.append({"title": step["title"], "instruction": step["instruction"], "pages": [start, end],
                        "link": quote(manual, safe="/") + f"#page={page}"})
    return results


def planner_context(ctx, active, request):
    if active.get("design_inputs"):
        ctx["design_inputs"] = active["design_inputs"]
    steps = active.get("steps", [])
    history = ctx.get("observations", [])
    if history:
        current = {o["check"]: o for o in history if o["revision"] == ctx["revision"]}
        ctx["observations"] = list(current.values())
        ctx["earlier_observation_count"] = len(history) - len(ctx["observations"])
    ctx["steps"] = [{k: v for k, v in s.items() if k in ("id","title","instruction","parts","manual_pages")} for s in steps]
    if len(ctx["parts"]) > 20:
        ctx["part_count"] = len(ctx["parts"])
        ctx["parts"] = select(ctx["parts"], request, ("name", "model", "spec", "id"), 12)
    ctx["checks"] = [{k: v for k, v in c.items() if k in ("name", "status", "basis", "value", "unit")}
                     for c in active.get("checks", [])]
    return ctx
