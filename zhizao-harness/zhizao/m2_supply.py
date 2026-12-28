"""Separate engineering references, domestic listings and actual availability."""
from . import m2_discovery, m2_purchase, m2_study


def policy(work):
    allowed=m2_purchase.scope(work.get("requests",[]),work.get("prior_platforms"))
    return dict(region="CN-mainland",allowed=allowed,search=bool(allowed and not work.get("offline")),
                first="按功能品类找大陆平台候选，再按同款参数比较。技术资料和模型绑定只支持工程参考。",
                supply="商品详情不证明现货、价格或可配送。缺证据时保留待核，不编造购买结论。")


def domestic(link):
    """Recognize only canonical product pages, never a keyword or a manufacturer URL."""
    if not isinstance(link,str) or not link:
        return None
    try:
        platform,canonical=m2_discovery.product_url(link)
    except (ValueError,TypeError):
        return None
    if platform in ("JD","Taobao") and link==canonical:
        return platform
    return None


def matched_listing(study,choice,allowed):
    """Caller checks the order, item binding, revision and engineering review."""
    platform=domestic(choice.get("url"))
    detail=choice.get("detail") or {}
    sku=detail.get("sku_review") or {}
    if (not platform or platform not in allowed or platform!=study.get("platform")
            or study.get("stage")!="read" or not study.get("verified")
            or not study.get("version") or not study.get("observed_at")
            or not detail.get("selected") or not detail.get("version")
            or (sku and sku.get("status") not in ("single","confirmed"))
            or m2_study.offer_expired(study,detail)):
        return None
    return platform


def summarize(items):
    external=[r for r in items if r["status"]!="self_supplied"]
    matched=sum(r.get("supply_status")=="domestic_listing" for r in external)
    references=sum(r.get("supply_status")=="design_reference" and r.get("desktop_reference") in ("JD","Taobao")
                   for r in external)
    missing=len(external)-matched
    notice=""
    if references:
        notice=(f"已按大陆平台同款标注试排 {references} 项，购买前仍须核对。"
                f"已核对同款规格 {matched}/{len(external)} 项，库存、价格和配送待核。")
    elif external:
        notice=(f"大陆平台已核对同款 {matched}/{len(external)} 项，库存、价格和配送待核。"
                if matched else "尚未核实大陆平台的对应款式，备料表仅供设计和试配。")
    return dict(region="CN-mainland",needs_check=missing,matched_listings=matched,desktop_references=references,
                self_supplied=len(items)-len(external),availability="unknown" if external else "not_required",
                summary=notice)
