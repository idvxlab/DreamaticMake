"""Match reviewed retail products to BOM requirements and combine shared packs."""
import json
import math
from pathlib import Path


CATALOG = json.loads(Path(__file__).with_name("purchase-products.json").read_text(encoding="utf-8"))
ASSEMBLIES = {(entry["name"], entry["spec"]): entry["components"] for entry in CATALOG["assemblies"]}
SLIDE_PRODUCTS = {(r["id"], r["name"], r["spec"]): r for r in
                  json.loads(Path(__file__).with_name("slide-cn.json").read_text(encoding="utf-8"))}


def reviewed_products(row):
    if not row["to_buy"]:
        return []
    local = SLIDE_PRODUCTS.get((row.get("id"), row["name"], row["spec"]))
    if local and not row["model"]:
        return [dict(name=local["name"], url=local["url"], seller="淘宝" if "taobao.com/" in local["url"] else "京东",
                     required=row["to_buy"], per_unit=1, unit=local["unit"], pack=local["pack"],
                     jd_sku=local["jd_sku"], evidence=local["evidence"],
                     note=local["spec"], reviewed_on="2026-12-07")]
    product = CATALOG["models"].get(row["source_id"])
    components = [(product, 1)] if product else []
    if not components and not row["model"]:
        components = ASSEMBLIES.get((row["name"], row["spec"]), [])
    return [dict(CATALOG["products"][code], per_unit=count, required=count * row["to_buy"],
                 reviewed_on=CATALOG["reviewed_on"]) for code, count in components]


def shopping_lines(items):
    combined = {}
    for row in items:
        for p in row["purchase_products"]:
            line = combined.setdefault(p["url"], {**p, "required": 0, "parts": []})
            line["parts"].append(row["name"])
            line["required"] += p["required"]
    for line in combined.values():
        if line.get("pack"):
            line["packs_needed"] = math.ceil(line["required"] / line["pack"])
    return list(combined.values())
