"""Page bookmarks refer to the physical pages of a pinned assembly manual."""
import json
import re
import unicodedata
from urllib.parse import quote

from .reuse import digest, file_hash


PAGE = r"(?:官方)?(?:装配)?(?:手册的?)?第?(-?\d+)页"
RESUME = r"(?:明天|下次|现在|接下来)?(?:我)?(?:要|应该|该)?从(?:哪(?:一)?页|哪里|哪儿|哪)继续"


class ManualPageError(ValueError):
    """A bookmark error can be corrected independently of an engineering draft."""


def manual_intent(request, active):
    if not active.get("artifacts", {}).get("manual"):
        return None
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", request))
    question = text.endswith("?")
    text = text.rstrip("。.!?")
    if re.fullmatch(RESUME, text) or text in ("手册书签", "手册看到哪一页了", "上次看到第几页", "继续看手册"):
        return {"action": "next"}
    statement = re.sub(r"[,。;]" + RESUME + r"$", "", text)
    if question and statement == text:
        return None
    text = statement
    for mode, verb in (
        ("done", r"(?:已(?:经)?|刚(?:刚)?)?(?:完成|做完|装完|看完)(?:了)?"),
        ("reading", r"(?:目前|现在)?(?:正(?:在)?(?:看到|读到|看|读|做到)|看到|读到|翻到|停在)(?:了)?"),
    ):
        match = re.fullmatch(r"(?:我)?" + verb + PAGE + r"了?", text)
        if match is None:
            match = re.fullmatch(PAGE + r"(?:我)?" + verb + r"了?", text)
        if match:
            return {"action": "manual_page", "mode": mode, "page": int(match[1])}
    return None


def _artifact(folder, relative):
    path = (folder / relative).resolve()
    if not path.is_relative_to(folder.resolve()) or not path.is_file():
        raise ManualPageError("交付中找不到锁定的手册或来源索引，请运行 verify 检查该版本。")
    return path


def source(folder, active):
    artifacts = active.get("artifacts", {})
    manual, inventory = artifacts.get("manual"), artifacts.get("inventory")
    if not manual or not inventory:
        raise ManualPageError("当前版本没有按页编目的装配手册。")
    index_file = _artifact(folder, inventory)
    expected = active.get("hashes", {}).get(inventory)
    if expected and file_hash(index_file) != expected:
        raise ManualPageError("手册来源索引与发布摘要不符，请运行 verify 检查该版本。")
    index = json.loads(index_file.read_text(encoding="utf-8-sig"))
    item = next((i for i in index.get("files", []) if i.get("path") == manual), {})
    if _artifact(folder, manual).stat().st_size != item.get("bytes"):
        raise ManualPageError("手册文件长度与锁定的来源不符，请运行 verify 检查该版本。")
    pages = index.get("metrics", {}).get("manual_pages")
    fingerprint = active.get("hashes", {}).get(manual) or item.get("git_blob")
    if not fingerprint or not index.get("variant") or type(pages) is not int or pages < 1:
        raise ManualPageError("此交付缺少手册版次、工程选项或已核实的 PDF 页数。")
    key = digest([active.get("kind"), fingerprint, pages, index["variant"], active.get("params", {})])
    return key, pages, quote(manual, safe="/")


def carry_bookmark(folder, active, record):
    saved = record.get("manual_bookmark")
    if saved:
        try:
            current_key = source(folder, active)[0]
        except ManualPageError:
            current_key = None
        if saved.get("source") != current_key:
            del record["manual_bookmark"]


def position(project, record, active, mode="show", page=None):
    if mode not in ("show", "reading", "done"):
        raise ManualPageError("手册操作可选 show、reading 或 done。")
    folder = project / record["delivery"]
    key, pages, link = source(folder, active)
    stored = record.get("manual_bookmark") or {}
    matches = stored.get("source") == key
    if mode == "show":
        if page is not None:
            raise ManualPageError("查看书签请使用 manual show；保存页码请使用 manual reading 或 manual done。")
        mode, page = (stored["mode"], stored["page"]) if matches else ("unmarked", None)
    elif type(page) is not int or not 1 <= page <= pages:
        raise ManualPageError(f"本版手册共 {pages} 页，请指定 1 至 {pages} 之间的物理页码。")
    else:
        record["manual_bookmark"] = {"source": key, "mode": mode, "page": page, "revision": record["revision"]}
    if page is None:
        first = next((s for s in active["steps"] if s["id"] not in record["completed"] and s.get("manual_pages")), None)
        resume = first["manual_pages"][0] if first else None
    else:
        resume = page + 1 if mode == "done" else page
        if resume > pages:
            resume = None
    step = next((s for s in active["steps"] if resume and s.get("manual_pages")
                 and s["manual_pages"][0] <= resume <= s["manual_pages"][1]), None)
    chapter = step["title"] if step else ("未编入装配步骤的手册页" if resume else None)
    result = {"mode": mode, "saved_page": page, "page_count": pages, "resume_page": resume,
              "chapter": chapter, "step_id": step["id"] if step else None,
              "link": f"{link}#page={resume or page or 1}"}
    if mode == "done" and resume is None:
        result["message"] = f"已记录手册最后一页（第 {pages} 页）。整机装配步骤和实测仍按各自记录验收。"
    elif mode == "unmarked" and stored and not matches:
        result["message"] = "此前的书签属于其他手册版次或工程选项。"
    return result, step
