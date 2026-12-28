"""Turn a user-supplied product page into a scoped, read-only component check."""
import re
from .research import URL
from .sourcing import canonical_offer


def _part(text, rows):
    wanted = text.casefold()
    scores = {}
    for row in rows:
        for field in ("id", "model", "name"):
            term = str(row.get(field) or "").casefold()
            if term and re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", wanted):
                scores[row["id"]] = max(scores.get(row["id"], 0), len(term))
    if not scores:
        return None
    best = [k for k, v in scores.items() if v == max(scores.values())]
    return best[0] if len(best) == 1 else None


def product_intent(request, active, pending):
    rows = [r for r in active.get("bom", []) if r.get("action") == "buy"]
    if not rows:
        return None
    urls = [canonical_offer(m[0].rstrip(".,;)")) for m in URL.finditer(request)]
    urls = [u for u in urls if "url" in u]
    saved = (pending or {}).get("offer")
    if len(urls) == 1 and re.search(r"核对|核实|能用|适配|看[看下]|帮我看|检查|能买|链接|刷新|重查", request):
        target = {"url": urls[0]["url"], "variant": ""}
    elif not urls and saved:
        target = dict(saved)
    else:
        return None
    body = URL.sub(" ", request)
    variant = re.search(r"(?:规格|选项|变体|我选(?:的是|了)?)\s*[为是：:=]?\s*([^。；，,！？?\n]{1,80})", body)
    if variant:
        target["variant"] = variant[1].strip(" ‘“”’'\u0022")
    ident = _part(body, rows)
    if ident is None and len(rows) == 1:
        ident = rows[0]["id"]
    if ident is None:
        if saved and not urls:
            return None
        choices = "、".join(f"{r['name']}（{r['id']}）" for r in rows[:12])
        return {"action": "clarify", "offer": target, "note": "要用这个商品替换哪一件？请回复零件名称或 ID。当前有 " + choices}
    return {"action": "design", "kind": active["kind"], "changes": [], "owned": [],
            "refresh": bool(re.search(r"重新核|重新查|重查|刷新", request)),
            "note": "核对指定商品和选项。", "offer": {**target, "item": ident}}
