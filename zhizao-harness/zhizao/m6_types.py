"""Bounded declarations shared by the M6 validators. No planner-supplied code or paths."""
from hashlib import sha256
import json
import math
import re


MAX_PATTERN_SAMPLES = 4
MAX_SHAFT_SAMPLES = 2
MAX_FIT_SAMPLES = MAX_PATTERN_SAMPLES + MAX_SHAFT_SAMPLES


def obj(value, allowed, label):
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        raise ValueError(f"{label} 应为对象")
    extra = set(value) - set(allowed.split())
    if extra:
        raise ValueError(f"{label} 包含未知字段 " + ", ".join(sorted(extra))[:120])
    return value


def seq(value, limit, label, minimum=0):
    if not isinstance(value, list) or not minimum <= len(value) <= limit:
        raise ValueError(f"{label} 应为 {minimum} 到 {limit} 项的列表")
    return value


def num(value, label, low=0, high=1000000, *, integer=False):
    if (type(value) not in (float, int) or integer and type(value) is not int
            or not low <= value <= high or not math.isfinite(value)):
        raise ValueError(f"{label} 超出允许范围 {low} 到 {high}" + ("，须为整数" if integer else ""))
    return value


def ident(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}", value):
        raise ValueError("需要简短、稳定的零件或端口 ID")
    return value


def label(value, limit=180):
    if (not isinstance(value, str) or not value.strip() or len(value)>limit
            or any(ord(c)<32 for c in value)):
        raise ValueError(f"请使用不超过 {limit} 字的单行说明")
    return value.strip()


def store(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)+"\n", encoding="utf-8")


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def check(rows, key, name, tested, detail, parts, value=None, unit=""):
    if tested is not None and type(tested) is not bool:
        raise ValueError("检查结论须为真假或待核对")
    rows.append(dict(id="system/"+key, name=name, parts=sorted(set(parts)),
                     status="pending" if tested is None else "pass" if tested else "fail",
                     detail=detail, value=value, unit=unit))
