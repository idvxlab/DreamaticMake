"""Ground physical progress in operator statements before applying a planner decision."""
import json
import re
import unicodedata

from .reuse import digest


DIGITS = "零一二三四五六七八九"
ORDINAL = re.compile(r"(?:第\s*([0-9一二两三四五六七八九十]+)\s*步|步骤\s*([0-9一二两三四五六七八九十]+))")
COMPLETED = re.compile(r"完[成毕]|(?:做|打|打印|装|锁|拧|接|拼|焊|清理|测|检查|确认)[好完妥]|搞定")
UNCERTAIN = re.compile(r"没|未|不算|不确定|不能|别|不要|如果|假如|要是|等到|等我|打算|计划|准备|将要|待会|"
                       r"明天|之后|以后|后再|的话|接下来|下一步|还要|要先|需要|想要|预计|就能|才能|快要|差点|"
                       r"是否|是不是|能否|怎样|如何|怎么|可否|何时|什么|好像|可能|请|"
                       r"(?:要|会|再|才能)(?:把|将|做|打|装|完成)|一旦|之前|[?吗]")


def step_number(text):
    if text.isdigit():
        return int(text)
    text = text.replace("两", "二")
    if "十" in text:
        tens, ones = text.split("十", 1)
        if len(tens) <= 1 and len(ones) <= 1 and all(c in DIGITS for c in tens + ones):
            return (DIGITS.index(tens) if tens else 1) * 10 + (DIGITS.index(ones) if ones else 0)
    return DIGITS.index(text) if len(text) == 1 and text in DIGITS else 0


def confirmed_steps(message, steps):
    text = unicodedata.normalize("NFKC", message)
    if re.search(r"(?:别|不用|不必|不要).{0,8}(?:记(?:录|下)?进度|标记|记(?:为|成)|算完成)", text):
        return []
    confirmed, denied = set(), set()
    # Each clause must identify its own step. Preserve the question mark until checked.
    for clause in re.findall(r"[^,;。!？?\n]+[?？]?", text):
        if not COMPLETED.search(clause):
            continue
        indices = [step_number(a or b) for a, b in ORDINAL.findall(clause)]
        named = {s["id"] for s in steps if s["title"] in clause or
                 re.search(r"(?<![\w-])" + re.escape(s["id"]) + r"(?![\w-])", clause, re.ASCII)}
        if re.search(r"(?:打印|打)[好完]", clause):
            named.update(s["id"] for s in steps if s["title"].startswith("打印") and
                         s["title"][2:].strip() and s["title"][2:].strip() in clause)
        if UNCERTAIN.search(clause):
            denied.update(named | {steps[n - 1]["id"] for n in indices if 1 <= n <= len(steps)})
            continue
        if any(not 1 <= n <= len(steps) for n in indices):
            raise ValueError(f"所报步骤超出范围，本版共有 {len(steps)} 步。")
        if not re.search(r"已|刚|了|完毕|搞定", clause):
            continue
        mentioned = named | {steps[n - 1]["id"] for n in indices}
        if len(mentioned) > 1 and not re.search(r"步(?:和|、|及|与)第", clause):
            continue
        confirmed.update(mentioned)
    return [s["id"] for s in steps if s["id"] in confirmed - denied]


def asks_next(message):
    return bool(re.search(r"(?:接下来|下一步|然后).{0,16}(?:哪|怎么|什么|先装|先做)|先装哪一?面", message))


def repeat_key(message, record):
    return digest([message, record])


def previous_field(work, message, record):
    if not asks_next(message) or "有" not in message or not COMPLETED.search(message):
        return None
    try:
        previous = json.loads((work / "last-field-next.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(previous, dict) and previous.get("key") == repeat_key(message, record):
        return {"action": "next", "field_replay": True}
    return None


def remember_field(work, message, record, active, reported, owned, write):
    # A single absolute count and confirmed steps may be read again. Every clause
    # must be accounted for; mixed edits, increments and unrelated questions miss.
    if len(owned) != 1 or not reported or not asks_next(message):
        return
    text = unicodedata.normalize("NFKC", message)
    if re.search(r"如果|打算|计划|换|调整|加|减|再做|多做|少做|多打|少打|再打|重新|重做|改|假如|又|另外|顺便|翻倍", text):
        return
    item = next((r for r in active["bom"] if r["id"] == owned[0]["item"]), {})
    item_words = (str(item.get("name", "")) + str(item.get("model", "")) + "带前后两面双护网的这套个 ").casefold()
    counts = []
    complete, resume = set(), False
    for clause in filter(None, (s.strip() for s in re.split(r"[,。;!?\n]", text))):
        count = re.fullmatch(r"(.{1,55}?)我(?:已经|手头|现)?有\s*([0-9一二两三四五六七八九十]+)\s*(?:套|个|件|根|颗|只|片)(?:了)?", clause)
        if count:
            if not item or set(count[1].casefold()) - set(item_words):
                return
            counts.append(step_number(count[2]))
        elif re.fullmatch(r"(?:接下来|下一步|然后)(?:我)?(?:该|应该)?(?:先装哪一?面|怎么做|做什么|先做什么)", clause):
            resume = True
        elif clause not in ("不用买", "不用再买", "不用买了", "不用再买了"):
            matches = confirmed_steps(clause, active["steps"])
            titles = "".join(s["title"] + s["id"] for s in active["steps"] if s["id"] in matches)
            words = titles + DIGITS + "0123456789 两十第步骤我已经刚打做完工装好成毕了"
            if not matches or set(clause) - set(words):
                return
            complete.update(matches)
    if resume and complete == set(reported) and counts == [owned[0]["qty"]]:
        try:
            write(work / "last-field-next.json", {"key": repeat_key(message, record), "owned": owned, "steps": reported})
        except OSError:
            pass  # Optional memo; the fabrication state has already been published.
