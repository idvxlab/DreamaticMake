"""Human entry point for a self-contained, immutable engineering delivery."""
from html import escape
import json
from pathlib import Path
from urllib.parse import quote, urlsplit

from .capabilities import catalog
from .sourcing import BUY, SKIP_PURCHASE

JD_CODES = json.loads(Path(__file__).with_name("slide-jd-qr.json").read_text(encoding="ascii"))


def h(x):
    return escape(str(x if x is not None else ""))


def local_link(folder, path, label):
    if not isinstance(path, str):
        return ""
    target = (folder / path).resolve()
    if not target.is_relative_to(folder.resolve()) or not target.is_file():
        return ""
    href = quote(target.relative_to(folder.resolve()).as_posix(), safe="/")
    return f'<a href="{href}">{h(label)}</a>'


def web_link(url, label, *, new_tab=True):
    if not isinstance(url, str) or any(c.isspace() for c in url):
        return ""
    try:
        u = urlsplit(url)
        if u.scheme != "https" or not u.hostname or u.username or u.password or u.port not in (None, 443):
            return ""
    except ValueError:
        return ""
    target = ' target="_blank" rel="noopener noreferrer"' if new_tab else ""
    return f'<a href="{h(url)}"{target}>{h(label)}</a>'


PLATFORM_LABELS = {"Taobao": "淘宝", "JD": "京东", "Amazon": "亚马逊"}


def purchasing_table(manifest, sourcing):
    rows = {r["id"]: r for r in sourcing.get("items", [])}
    totals = {p["url"]: p for p in sourcing.get("shopping_lines", [])}
    sources = {s["id"]: s for s in sourcing.get("sources", [])}
    buying, other = [], []
    methods = {"print": "打印", "make": "自制", "cut": "下料", "buy": "外购", "stock": "原材料",
               "owned": "已有", "reuse": "复用", "outsource": "外协"}
    for part in manifest["bom"]:
        row = rows.get(part.get("id"), {})
        unit = row.get("unit") or part.get("unit") or "件"
        label = h(part["name"])
        qty, owned = part["qty"], row.get("owned_qty", part.get("owned_qty", 0))
        action = part.get("action", "buy")
        need = row.get("to_buy")
        if not row:
            if action in SKIP_PURCHASE:
                need = 0
            elif action in BUY and isinstance(qty, (int, float)) and isinstance(owned, (int, float)):
                need = max(0, qty - owned)
        if need == 0:
            missing = part.get("remaining_qty", max(0, qty - owned))
            status = "已齐" if missing == 0 else f'{h(methods.get(action, action))} {h(missing)} {h(unit)}'
            if part.get("fit_review"):
                status = h(part["fit_review"])
            review = part.get("material_stock_review")
            if review:
                old_grade = review['grade'] or '材料未登记'
                status += (f"。R{h(review['revision'])} 登记了 {h(review['qty'])} {h(unit)}（{h(old_grade)}），"
                           f"本版要求 {h(review['required_grade'])}。请核对实物材料，按本版牌号登记或重印")
            other.append(f'<li><strong>{label}</strong> · {status}。共需 {h(qty)} {h(unit)}，已有 {h(owned)} {h(unit)}</li>')
            continue
        model, spec = part.get("model") or "", part.get("spec") or ""
        src = sources.get(row.get("source_id"), {})
        evidence = web_link(src.get("url"), "厂家规格") or web_link(row.get("source_hint"), "项目引用资料")
        specification = " ".join(filter(None, (h(model), h(spec) if spec != model else "", evidence)))
        direct = row.get("offer_checks", [])
        confirmed = any(v.get("selectedSkuVerified") for v in direct)
        options = []
        for v in direct:
            platform = PLATFORM_LABELS.get(v.get("platform"), "商品")
            result = "SKU 与型号已核对" if v.get("selectedSkuVerified") else "SKU 待核对"
            link = web_link(v.get("url"), f'{platform}指定商品')
            date = h((v.get("observed_at") or "")[:10])
            options.append(f'<div>{link}{h(v.get("variant"))} · {result} {date}</div>')
        for obs in row.get("offer_observations", []):
            platform = PLATFORM_LABELS.get(obs.get("platform"), "平台")
            for n, v in enumerate(obs.get("candidates", []), 1):
                status = {"variant_selection_needed": "含多规格", "product_page_model_observed": "页面提及型号",
                          "search_result": "搜索页候选"}.get(v.get("status"), "待核对")
                link = web_link(v.get("url"), f'{platform}候选 {n}')
                if link:
                    options.append(f'<div>{link}{status} · {h(v.get("title"))}</div>')
        products = []
        for p in row.get("purchase_products", []):
            link = web_link(p["url"], p["name"] + " · " + PLATFORM_LABELS.get(p["seller"], p["seller"]), new_tab=False)
            if not link:
                continue
            total = totals.get(p["url"], p)
            units = p.get("unit", "件")
            quantity = f'本项用 {h(p["required"])} {h(units)}'
            if len(total.get("parts", [])) > 1:
                quantity += f'，全单共 {h(total["required"])} {h(units)}'
            if p.get("pack", 0) > 1 and "packs_needed" in total:
                quantity += f'，{h(p["pack"])} {h(units)}/包，合购 {h(total["packs_needed"])} 包'
            condition = f' · {h(p["condition"])}' if p.get("condition") else ""
            phone = ""
            sku = p.get("jd_sku")
            if sku in JD_CODES:
                phone = (f'<details><summary>用京东 App 扫码打开</summary>'
                         f'<img width="156" height="156" alt="京东商品 {h(sku)}" src="data:image/png;base64,{JD_CODES[sku]}">'
                         f'<br><small>商品编号 {h(sku)} · {h(p.get("evidence",""))}</small></details>')
            products.append(f'<div class="product"><strong>{link}</strong><br><small>{quantity}{condition}。{h(p["note"])}</small>{phone}</div>')
        product_list = "".join(products) or '<strong>待补商品链接</strong><br><small>尚未找到规格吻合且可打开的订购详情页。</small>'
        evidence_state = ("已核对所选 SKU" if confirmed else "SKU 待核实") if direct else ""
        details = (f'<details><summary>商品核对记录（{len(options)}）</summary>{"".join(options)}</details>' if options else "")
        needed = f'{h(need)} {h(unit)}' if need is not None else "用量待核对"
        note = row.get("variant_note", row.get("selection_note"))
        packs = "".join(f'<div><small>{h(p["note"])} {web_link(p["url"], "商品页包装依据")}</small></div>'
                        for p in row.get("package_estimates", []))
        buying.append(f'<tr data-model="{int(bool(model))}" data-products="{int(bool(products))}" data-confirmed="{int(confirmed)}"><td><strong>{label}</strong><br>{specification}'
                      f'</td><td><b>{needed}</b><br><small>共需 {h(qty)}，已有 {h(owned)}</small>{packs}</td>'
                      f'<td>{product_list}{evidence_state}{details}'
                      f'{"" if products else "<small>"+h(note)+"</small>"}</td></tr>')
    controls = '''<div class="filters"><label>查找零件 <input id="part-search" type="search" placeholder="零件名、型号或规格"></label>
<label>选型状态 <select id="part-filter"><option value="all">全部待购零件</option><option value="model">已指定型号</option>
<option value="linked">有商品链接</option><option value="missing">待补商品链接</option><option value="confirmed">已核对所选 SKU</option></select></label>
<span id="part-count" aria-live="polite"></span></div>'''
    table = (f'{controls}<table id="purchase"><thead><tr><th>零件与规格</th><th>需购数量</th><th>直接购买 · 商品详情</th></tr></thead>'
             f'<tbody>{"".join(buying)}</tbody></table>') if buying else '<p>当前清单中没有待购零件。</p>'
    prepared = f'<details><summary>已备齐或自行制作的零件（{len(other)}）</summary><ul>{"".join(other)}</ul></details>' if other else ""
    if buying:
        count = sum(bool(r.get("purchase_products")) for r in rows.values() if r.get("to_buy"))
        table = (f'<p>共 {len(buying)} 项待购，{count} 项有商品详情链接。'
                 '同款配件在购买明细中合并，售价、库存及配送地区以商家页面为准。</p>' + table)
    return table + prepared


def parameter_list(kind, params):
    if not params:
        return ""
    catalog_fields = catalog().get(kind, {}).get("parameters", {})
    recipe_labels = {"recipe":"设计配方", "name":"名称", "parts":"零件", "steps":"装配步骤", "materials":"材料",
                     "size":"尺寸", "offset":"相对位置", "parent":"父零件", "approach":"装配方向偏移", "travel":"行程",
                     "min_wall":"最小壁厚", "holes":"孔", "cuts":"切除体", "diameter":"直径", "qty":"数量", "spec":"规格"}
    lengths = {"size", "offset", "approach", "travel", "min_wall", "diameter", "at"}

    def field(key, value):
        definition = catalog_fields.get(key, {})
        name = h(definition.get("description") or recipe_labels.get(key, key))
        unit = definition.get("unit", "mm" if kind == "recipe" and key in lengths else "")
        if isinstance(value, dict):
            children = "".join(field(k, v) for k, v in value.items())
            return f'<li><details><summary>{name}</summary><ul>{children}</ul></details></li>'
        if isinstance(value, list):
            if any(isinstance(v, (dict, list)) for v in value):
                children = "".join(field(str(v.get("name") or v.get("title") or n) if isinstance(v, dict) else str(n), v)
                                   for n, v in enumerate(value, 1))
                return f'<li><details><summary>{name}（{len(value)}）</summary><ul>{children}</ul></details></li>'
            value = " × ".join(map(str, value)) if key == "size" else "，".join(map(str, value))
        if value is None:
            value = "无"
        if isinstance(value, bool):
            value = "是" if value else "否"
        return f'<li>{name} · {h(value)} {h(unit)}</li>'

    return '<details><summary>本版参数</summary><ul>' + "".join(field(k, v) for k, v in params.items()) + '</ul></details>'


def render(folder, manifest, sourcing):
    art = manifest["artifacts"]
    main_links = " ".join(local_link(folder, art.get(k), label) for k, label in (
        ("viewer", "查看装配动画"), ("guide", "完整制作说明"), ("assembly", "下载装配 STEP"),
        ("recipe", "下载设计配方")))
    if art.get("firmware"):
        main_links += " " + local_link(folder, art["firmware"], "下载 UNO 控制程序")
    if art.get("wiring"):
        main_links += " " + local_link(folder, art.get("wiring"), "供电连接图")
    if art.get("joint_motion"):
        main_links += " " + local_link(folder, art["joint_motion"], "转动范围与干涉记录")
    if art.get("mounts"):
        main_links += " " + local_link(folder, art["mounts"], "安装孔对应关系与位置")
    research = ""
    if art.get("research"):
        evidence = json.loads((folder / "research.json").read_text(encoding="utf-8-sig"))
        rows = []
        for source in evidence.get("records", []):
            facts = "，".join(f"{k} {v}" for k, v in source.get("facts", {}).items())
            rows.append(f'<li>{web_link(source.get("url"), source.get("model"))} {h(facts)} <small>{h(source.get("section"))}</small></li>')
        research = '<section><h2>规划时查到的资料</h2><ul>' + "".join(rows) + '</ul>' + local_link(folder, "research.json", "来源、定位与待查线索") + '</section>'
    provided = sourcing.get("artifacts", [])
    if isinstance(provided, dict):
        provided = provided.values()
    purchases = " ".join(local_link(folder, f, Path(f).name) for f in provided if isinstance(f, str))
    material_links = " ".join(filter(None,[local_link(folder,art.get("materials"),"材料与加工报告"),
                                            local_link(folder,art.get("materials_data"),"材料条件与依据 JSON")]))
    study_section = ""
    if manifest.get("material_options",{}).get("linear_axis_bushings"):
        study_parts = " ".join(local_link(folder,f"materials-study/{name}-bushing-seat.step",title)
                               for name,title in (("base","底座耳孔研究 STEP"),("slider","滑块耳孔研究 STEP")))
        study_section = "<h3>衬套加工备选研究</h3><p>研究件的耳孔和附加衬套需重新验证。基线装配、打印文件和采购数量仍采用本版原设计。</p><p>"+study_parts+"</p>"
    steps = "".join(f'<li id="{h(s["id"])}"><strong>{h(s["title"])}</strong><p>{h(s.get("instruction"))}</p></li>'
                    for s in manifest["steps"])
    parts = purchasing_table(manifest, sourcing)
    purchase_basis = next((c["basis"] for c in manifest["checks"] if manifest["kind"] == "reference_printer" and
                           c.get("name") == "采购与打印" and c.get("basis")), "")
    purchase_note = f'<p id="purchase-review"><strong>采购与打印待确认</strong><br>{h(purchase_basis)}</p>' if purchase_basis else ""
    checks = "".join(f'<li>{h(c["name"])} · <b>{h(c.get("status"))}</b> {h(c.get("value"))} {h(c.get("unit"))}'
                     f'{("<p>" + h(c["basis"]) + "</p>") if c.get("basis") else ""}</li>'
                     for c in manifest["checks"] if not purchase_basis or c.get("basis") != purchase_basis)
    if purchase_basis:
        checks += '<li><a href="#purchase-review">采购与打印待确认事项</a></li>'
    changes = parameter_list(manifest["kind"], manifest["params"])
    requests = manifest.get("design_inputs", [])
    requirements = ('<details><summary>形成当前设计的用户要求</summary><ol>' +
                    ''.join('<li>' + h(t) + '</li>' for t in requests) + '</ol></details>') if len(requests) > 1 else ''
    references = ""
    if manifest["kind"] == "reference_printer":
        links = [local_link(folder, art.get(k), label) for k, label in (
            ("manual","官方装配手册 PDF"), ("reference_guide","按章节阅读图解"), ("storyboard","播放驱动装配图解"),
            ("drive_viewer","查看 A 驱动轴承组 3D 装配"),
            ("source_bom","上游物料表与选配项"),
            ("assembly","完整整机 STEP"), ("inventory","源文件清单与版本"), ("wiring","官方接线图"), ("firmware","固件配置"))]
        upstream = [web_link(url, url) for url in manifest.get("sources", []) if isinstance(url, str)]
        references = '<section><h2>上游设计与制作资料</h2><div class="source-links">' + " ".join(filter(None, links)) + '</div>'
        stl_folder = folder / "upstream" / "STLs"
        stls = [local_link(folder, p.relative_to(folder).as_posix(), p.relative_to(stl_folder).as_posix())
                for p in sorted(stl_folder.rglob("*")) if p.is_file() and p.suffix.lower() == ".stl"]
        if stls:
            references += f'<details><summary>上游可打印 STL（{len(stls)}）</summary><ul>' + ''.join(f'<li>{link}</li>' for link in stls) + '</ul></details>'
        if any(upstream):
            references += '<details><summary>公开来源</summary>' + ' '.join(upstream) + '</details>'
        references += '</section>'
    downloads = []
    for p in sorted(folder.rglob("*")) if manifest["kind"] != "reference_printer" else []:
        if p.relative_to(folder).parts[0]=="materials-study":
            continue
        if p.suffix.lower() in {".stl", ".3mf", ".step", ".pdf", ".svg"}:
            downloads.append(local_link(folder, p.relative_to(folder).as_posix(), p.name))
    change = manifest.get("impact", {})
    revision_note = ""
    if manifest.get("previous_delivery"):
        changed = "、".join(change.get("changed_parts", [])) or "无"
        review = "、".join(change.get("review", {})) or "无"
        kept = "、".join(change.get("carried", {})) or "无"
        revision_note = f'<section><h2>本次修改</h2><p>变动零件：{h(changed)}。沿用已完成步骤：{h(kept)}。需要复核的原步骤：{h(review)}。</p></section>'
    page = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>制作交付 · R{manifest["revision"]}</title>
<style>body{{max-width:64rem;margin:auto;padding:1.5rem;font:16px/1.65 system-ui,sans-serif;color:#18352d;background:#f8faf8}}h1,h2{{line-height:1.25}}section{{background:white;padding:1rem 1.4rem;margin:1.2rem 0;border:1px solid #dae4df;border-radius:.65rem;overflow:auto}}a{{color:#095e57;margin-right:1rem;overflow-wrap:anywhere}}td,th{{vertical-align:top;text-align:left;padding:.55rem;border-bottom:1px solid #ddd}}p{{margin:.4rem 0}}li{{margin:.45rem 0}}table{{border-collapse:collapse;width:100%}}.filters,.source-links{{display:flex;flex-wrap:wrap;gap:.6rem;align-items:center;margin:.7rem 0}}input,select{{font:inherit;max-width:100%}}summary{{cursor:pointer}}details{{margin:.4rem 0}}th:nth-child(2){{min-width:5.5em}}small{{color:#52645b}}@media(max-width:600px){{body{{padding:.45rem}}section{{padding:.8rem}}#purchase thead{{display:none}}#purchase tbody,#purchase tr:not([hidden]),#purchase td{{display:block}}#purchase tr{{border-bottom:1px solid #b8cbc5;padding:.45rem 0}}#purchase td{{border:0;padding:.15rem 0}}}}</style>
<h1>制作交付 · R{manifest["revision"]}</h1><p>{h(manifest.get("request") or manifest["kind"])}</p>
<p>{h(manifest.get("note"))}</p>{requirements}<p>{main_links}</p>{revision_note}{references}{research}
<section id="buy"><h2>准备材料和零件</h2><p>{purchases} {material_links}</p>{purchase_note}{study_section}{parts}</section>
<section><h2>制作和装配</h2><ol>{steps}</ol></section>
<section><h2>验证记录</h2><ul>{checks}</ul><p>实物试装和通电结果由操作者记录。</p></section>
{('<section><h2>模型及打印文件</h2>' + ' '.join(downloads) + changes + '</section>') if downloads or changes else ''}
<script>
const search=document.getElementById("part-search"), filter=document.getElementById("part-filter");
function findParts(){{
  const query=search.value.trim().toLowerCase(), rows=[...document.querySelectorAll("#purchase tbody tr")];
  for (const row of rows) {{
    const state=filter.value;
    row.hidden=!row.textContent.toLowerCase().includes(query) || (state==="model" && row.dataset.model!=="1") ||
      (state==="missing" && row.dataset.products==="1") || (state==="linked" && row.dataset.products!=="1") ||
      (state==="confirmed" && row.dataset.confirmed!=="1");
  }}
  document.getElementById("part-count").textContent="显示 "+rows.filter(r=>!r.hidden).length+" / "+rows.length+" 种";
}}
if(search && filter){{search.addEventListener("input",findParts);filter.addEventListener("change",findParts);findParts();}}
</script></html>'''
    (folder / "index.html").write_text(page, encoding="utf-8")
