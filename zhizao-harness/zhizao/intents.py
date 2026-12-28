"""Recognize complete, unambiguous editing commands; open-ended text goes to the planner."""
import re
import unicodedata
from .context import tokens

FIELDS = {
    "handheld_fan": {"握把长度": "grip_length", "手柄长度": "grip_length", "握把宽度": "grip_width", "手柄宽度": "grip_width"},
    "plate": {"板宽": "width", "板长": "height", "板厚": "thickness", "厚度": "thickness", "孔径": "hole_d"},
    "fan_duct": {"壁厚": "wall", "出风口宽": "outlet_width", "出风口高": "outlet_height",
                 "出口宽度": "outlet_width", "出口高度": "outlet_height", "偏移": "offset", "风道长度": "length"},
    "linear_axis": {"行程": "travel", "导轨间隙": "clearance", "每侧间隙": "clearance"},
}
NUM = r"(-?\d+(?:\.\d+)?)"
UNIT = r"(毫米|mm|厘米|cm)?"
PITCH_EDIT = r"(?:我量了(?:一下)?[,，]?\s*)?(?:请)?(?:把|将)?孔(?:心)?距\s*(?:改成|改为|设为|实测为|是|=)\s*" + NUM + r"\s*" + UNIT
RELEASE = r"(?:当前|这个|这|本|最新)(?:工程|项目|交付|版本|版)(?:的交付物)?"
ARCHIVE = r"(?:一?个)?(?:zip(?:压缩)?包?|离线(?:压缩)?包|压缩包)"
PACK = re.compile(
    r"(?:请)?(?:帮我)?(?:"
    r"(?:把|将)" + RELEASE + r"(?:打包|(?:打包成|打成|导出(?:成|为)?|压缩成)" + ARCHIVE + r")"
    r"|(?:打包|导出|压缩)" + RELEASE + r"(?:(?:的|为|成)?" + ARCHIVE + r")?"
    r"|(?:导出(?:成|为)?|打包成|打成|打)" + ARCHIVE + r"|打包"
    r"|给我(?:一?个)?" + RELEASE + r"的" + ARCHIVE + r")(?:给我)?"
    r"(?:[,。](?:我)?(?:想|要)?(?:带到|拿到|拿去|带去)(?:工作台的?)?(?:离线)?电脑(?:上)?(?:打开|使用|看))?"
)


def mm(number, unit):
    return float(number) * (10 if unit in ("cm", "厘米") else 1)


def decision(action, kind="", note="", changes=None, step_ids=None, owned=None):
    return dict(action=action, kind=kind, changes=changes or [], owned=owned or [],
                step_ids=step_ids or [], note=note)


def new_plate(text):
    # A complete short dimension list is common when transcribing a caliper or datasheet.
    # Any extra constraint that we did not parse sends the entire message to planning.
    prefix = re.fullmatch(r"(?:请)?(?:帮我)?(?:我想|我要)?(?:做|制作|打印)(?:一[块个张])?\s*(.*)", text)
    if not prefix:
        return None
    segments = [s.strip() for s in re.split(r"[,，;；。]", prefix[1]) if s.strip()]
    if not segments:
        return None
    pair = NUM + r"\s*[x×*]\s*" + NUM + r"\s*" + UNIT
    form = re.fullmatch(r"(?:" + pair + r"\s*(?:的)?\s*)?四孔(?:安装|转接)?板", segments[0])
    if not form:
        return None
    values = {}
    if form[1]:
        values.update(width=mm(form[1], form[3]), height=mm(form[2], form[3]))
    for s in segments[1:]:
        details = re.fullmatch(r"(外形|尺寸|长宽|孔距|孔中心距|孔心距)\s*(?:为|是|=)?\s*" + pair, s)
        if details:
            fields = ("pitch_x", "pitch_y") if details[1].startswith("孔") else ("width", "height")
            update = {k: mm(v, details[4]) for k, v in zip(fields, (details[2], details[3]))}
        else:
            field = re.fullmatch(r"(板厚|厚度|厚|孔径|通孔直径)\s*(?:为|是|=)?\s*" + NUM + r"\s*" + UNIT, s)
            if not field:
                return None
            update = {"hole_d" if "孔" in field[1] else "thickness": mm(field[2], field[3])}
        if values.keys() & update.keys():
            return None
        values.update(update)
    if set(values) != {"width", "height", "pitch_x", "pitch_y", "thickness", "hole_d"}:
        return None
    return decision("design", "plate", "按给定外形、厚度、四孔中心距及孔径生成，单位为毫米。",
                    [{"name": k, "value": v} for k, v in values.items()])


def stock_report(text, context):
    value = re.fullmatch(r"(?:物料有个更新[:：]\s*)?(?:那套|这套|那个|这个)?(.+?)"
                         r"(?:我)(?:已经有|手头有|已有)\s*(\d+|[一两二三四五六七八九十])\s*(?:套|个|根|块|颗|只|片)"
                         r"(?:了)?(?:[。，,]\s*(?:请)?从待买数里扣掉)?(?:[，,]\s*(?:其他东西照旧|其余不变|其他不变))?", text)
    if not value or not context.get("kind") or context.get("pending"):
        return None
    item = value[1]
    if re.search(r"如果|可能|估计|是不是|不确定|没有|要是|不想|型号不", item):
        return None
    query = tokens(item) - {"usb","一个","这个","那套","手头"}
    if not query:
        return None
    rated = [(len(query & tokens(" ".join(str(r.get(k) or "") for k in ("name","model","id")))), r["id"])
             for r in context["parts"]]
    rated.sort(reverse=True)
    if not rated or not rated[0][0] or (len(rated) > 1 and rated[0][0] == rated[1][0]):
        return None
    # Pointed SKU, voltage and fastener designations may not conflict with the match.
    record = next(r for r in context["parts"] if r["id"] == rated[0][1])
    labels = str(record.get("model") or "") + " " + str(record.get("name") or "")
    if not re.search(r"(?:^|[:：]\s*)(?:那套|这套|那个|这个)", text) and not any(
            term and str(term).casefold() in item.casefold() for term in (record.get("model"), record.get("name"), record["id"])):
        return None
    if any(code.casefold() not in labels.casefold() for code in re.findall(r"(?<![A-Za-z])(?:M\d+|\d+(?:\.\d+)?\s*V|[A-Za-z]+[-#]?\d+[A-Za-z0-9-]*)", item, re.I)):
        return None
    n = int(value[2]) if value[2].isdigit() else {"两":2, **dict(zip("一二三四五六七八九十", range(1, 11)))}[value[2]]
    action = "shopping" if "待买" in text else "design"
    return decision(action, context["kind"], text, owned=[{"item": rated[0][1], "qty": n}])


def local_intent(message, context):
    normalized = unicodedata.normalize("NFKC", message).lower().strip()
    text = normalized.strip("。!?！?")
    # Preserve question marks so that asking about an export cannot initiate one.
    if PACK.fullmatch(re.sub(r"\s+", "", normalized).rstrip("。!.")):
        return decision("pack")
    if text in {"进度", "查看进度", "状态", "做到哪一步了", "现在做到哪一步了", "输出文件在哪", "交付物在哪"}:
        return decision("status")
    if text in {"下一步", "下一步怎么做", "现在该做什么", "接下来做什么", "从哪开始"}:
        return decision("next")
    if re.fullmatch(r"(?:我拿着刚打完的[^,，。]{1,24}[,，]\s*)?(?:下一步|接下来)(?:我)?(?:该|要)?(?:干什么|做什么|怎么做)", text):
        return decision("next")
    if text in {"采购清单", "还缺什么", "买什么", "需要买什么", "我还需要买什么", "购物清单"}:
        return decision("shopping")
    if not context.get("kind") and not context.get("pending"):
        return new_plate(text)
    owned = stock_report(text, context)
    if owned:
        return owned
    pending = context.get("pending") or {}
    if context.get("kind") == "plate":
        if pending.get("type") == "clarify" and isinstance(pending.get("request"), str):
            previous = unicodedata.normalize("NFKC", pending["request"]).lower().strip().strip("。!?！?")
            old = re.fullmatch(PITCH_EDIT, previous)
            reply = re.fullmatch(r"(?:哦[,，]\s*)?(?:是)?(左右|横向|x|前后|纵向|y|两边|两个)(?:方向)?\s*(?:" + NUM +
                                 r"\s*" + UNIT + r")?(?:[,，]\s*(前后|左右|另一方向|其他|其余)(?:的)?(?:不动|不变))?", text)
            if old and reply:
                v = mm(reply[2], reply[3]) if reply[2] else mm(old[1], old[2])
                axes = ("pitch_x", "pitch_y") if reply[1] in ("两边", "两个") else (
                    ("pitch_x",) if reply[1] in ("左右", "横向", "x") else ("pitch_y",))
                if {"左右": "pitch_x", "前后": "pitch_y"}.get(reply[4]) in axes:
                    return None
                return decision("design", "plate", message, [{"name": k, "value": v} for k in axes])
        if not pending and re.fullmatch(PITCH_EDIT, text):
            p = context["params"]
            return decision("clarify", "plate", f"要改左右孔距（现为 {p['pitch_x']:g} mm）、前后孔距（现为 {p['pitch_y']:g} mm），还是两个方向？")
    if pending or not context.get("kind"):
        return None
    kind = context["kind"]
    done = re.fullmatch(r"(?:我)?(?:已|已经)?完成(?:了)?(?:第\s*)?(\d+)\s*(?:步)?", text)
    if done and 1 <= int(done[1]) <= len(context["steps"]):
        ident = context["steps"][int(done[1]) - 1]["id"]
        return decision("progress", kind, message, step_ids=[ident])
    text = re.sub(r"^(?:请)?(?:把|将)?", "", text)
    verb = r"\s*(?:改为|改成|改到|设为|实测为|实测是|是|=)\s*"
    end = r"(?:[,，]?\s*(?:其余|其他)(?:都)?不变)?"
    for label, key in FIELDS.get(kind, {}).items():
        m = re.fullmatch(re.escape(label) + verb + NUM + r"\s*" + UNIT + end, text)
        if m:
            return decision("design", kind, message, [{"name": key, "value": mm(*m.groups())}])
    m = re.fullmatch(r"(孔距|孔心距|出口|出风口)" + verb + NUM + r"\s*[×x*]\s*" + NUM + r"\s*" + UNIT + end, text)
    if m:
        labels = {("plate", "孔距"): ("pitch_x", "pitch_y"), ("plate", "孔心距"): ("pitch_x", "pitch_y"),
                  ("fan_duct", "出口"): ("outlet_width", "outlet_height"),
                  ("fan_duct", "出风口"): ("outlet_width", "outlet_height")}.get((kind, m[1]))
        if labels:
            return decision("design", kind, message,
                            [{"name": k, "value": mm(v, m[4])} for k, v in zip(labels, m.groups()[1:3])])
    # Exact part id or unambiguous name, plus explicit count. Preserve all other clauses.
    m = re.fullmatch(r"(?:我)?(?:已有|已经有|手里有)\s*(\d+)\s*(?:个|颗|套|只|片|块|根)?\s*(.+)", text)
    if m:
        wanted = m[2].strip()
        matches = [r["id"] for r in context["parts"]
                   if any(wanted == str(r.get(k, "")).lower() for k in ("id", "name", "model"))]
        if len(matches) == 1:
            return decision("design", kind, message, owned=[{"item": matches[0], "qty": int(m[1])}])
    return None
