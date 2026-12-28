"""Read one explicitly oriented, device-end plug overmold section in mm.

The caller binds the row to a selected variant. A section is neither the
connector type, a cable diameter nor a verdict on insertion or clearance.
"""
import math
import re
import unicodedata


_SUBJECT = (
    r"(?:(?:usb\s*)?(?:设备端|板端|控制板端)\s*插头\s*包胶(?:截面)?(?:尺寸)?"
    r"|(?:usb )?(?:device|board)(?:[ -](?:end|side))? plug over-?mou?ld"
    r"(?: cross[ -]section)?(?: dimensions| size)?)"
)
_BY = r"\s*[×x*]\s*"
_ORDER = rf"(?:宽{_BY}高|w{_BY}h|width{_BY}height)"
_AXES = rf"(?:\(\s*{_ORDER}\s*\)|{_ORDER})"
_LABEL = re.compile(rf"{_SUBJECT}(?:\s*({_AXES}))?")
_NUMBER = r"((?:0|[1-9][0-9]*)(?:\.[0-9]+)?)"
_MM = r"(?:mm|毫米)"
_PAIR = rf"{_NUMBER}\s*{_MM}?{_BY}{_NUMBER}\s*{_MM}"
_NAMED = re.compile(
    rf"(宽|w|width)\s*{_NUMBER}\s*{_MM}?{_BY}(高|h|height)\s*{_NUMBER}\s*{_MM}"
)
_SOURCE = re.compile(r"参数表(?:第[1-9][0-9]*行)?|详情图[1-9][0-9]*")
_ROW = re.compile(r"([^:|=]+?)(?::\s*\||[:|=])([^:|=]+)")


def _clean(value):
    if not isinstance(value, str) or len(value) > 560 or len(value.splitlines()) > 1:
        return ""
    # Normalize full-width punctuation and ㎜ without turning e.g. footnotes
    # or superscripts into part of a measurement.
    text = "".join(unicodedata.normalize("NFKC", c) if "！" <= c <= "～" or c == "㎜" else c
                   for c in value)
    return " ".join(text.casefold().split())


def rating(label, value):
    """Require width first and height second. Never sort axes to obtain a fit."""
    subject = _LABEL.fullmatch(_clean(label))
    if not subject:
        return None
    text = _clean(value)
    if subject[1]:
        pair = re.fullmatch(_PAIR, text)
    elif named := _NAMED.fullmatch(text):
        if (named[1], named[3]) not in (("宽", "高"), ("w", "h"), ("width", "height")):
            return None
        pair = named[2], named[4]
    else:
        pair = re.fullmatch(rf"{_PAIR}\s*{_AXES}", text)
    if not pair:
        return None
    width, height = map(float, pair.groups() if isinstance(pair, re.Match) else pair)
    if all(math.isfinite(n) and n > 0 for n in (width, height)):
        return dict(kind="plug_section", key="plug_overmold", value=[width, height], unit="mm")


def from_line(line):
    """Parse a whole table row, including a colon followed by an HTML cell boundary."""
    row = _ROW.fullmatch(_clean(line))
    return rating(row[1], row[2]) if row else None


def from_field(field, manufacturer=False):
    """Reparse the original row. A normalized claim alone is not evidence."""
    if not isinstance(field, dict):
        return None
    if manufacturer:
        parsed = from_line(field.get("excerpt"))
        values = field.get("value")
        if (parsed and isinstance(values, list) and all(type(n) in (int, float) for n in values)
                and all(field.get(k) == v for k, v in parsed.items())):
            return parsed
        return None
    source, unit = field.get("source"), field.get("unit", "")
    if (not isinstance(source, str) or not _SOURCE.fullmatch(source)
            or not isinstance(unit, str) or unit and not re.fullmatch(_MM, _clean(unit))):
        return None
    label, value = _clean(field.get("name")), _clean(field.get("value"))
    quote = _clean(field.get("quote"))
    reading = (value + " " + _clean(unit)).strip()
    parsed = rating(label, reading)
    if not parsed or not quote.startswith(label):
        return None
    # Some parameter images separate the two cells with whitespace alone.
    original = re.sub(r"^(?::\s*\||[:|=])\s*", "", quote[len(label):].strip())
    if (original.replace(" ", "") == reading.replace(" ", "")
            and rating(label, original) == parsed):
        return parsed
