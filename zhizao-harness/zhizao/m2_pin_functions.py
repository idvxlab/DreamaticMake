"""Check annotated controller-pin capabilities against the active firmware plan.

Only consume m2_control_fit's single-variant, labelled rows and unique pins.
All results are advisory. Even an exact match still needs board verification.
"""
from __future__ import annotations

import re

from .m6_control import _drive


_PIN = re.compile(r"gp(?:io)?([0-9]{1,3})(?![0-9])(?:引脚)?(.*)")
_PULL = {
    "pin_pull_up": re.compile(r"(?:(?:内部|内置|片内)上拉(?:电阻)?|internalpull[-_]?up(?:resistor)?|pin\.pull_up)"),
    "pin_pull_down": re.compile(r"(?:(?:内部|内置|片内)下拉(?:电阻)?|internalpull[-_]?down(?:resistor)?|pin\.pull_down)"),
}
_FREQ = re.compile(
    r"(?:pwm(?:输出|信号)?(?:频率(?:范围)?|帧频(?:范围)?)|pwm(?:output)?frequency(?:range)?|"
    r"pwm(?:输出)?固定频率|固定pwm频率|fixedpwmfrequency|"
    r"pwm(?:输出)?(?:最[高低大小]频率|频率[上下]限))"
    r"(?:\(([^()]+)\)|\[([^\[\]]+)\])?"
)


def reference(control, pins):
    """Derive pin pulls and carrier frequency from the same inputs as m6_control."""
    assigned = dict(pins)
    targets = []
    gate = control.get("enable")
    if isinstance(gate, dict) and type(gate.get("pin")) is int and assigned.get(gate["pin"]) == "gpio_input":
        mode = gate.get("mode")
        if mode in ("once_low", "while_low", "toggle_low", "while_high"):
            targets.append((gate["pin"], "pin_pull_down" if mode == "while_high" else "pin_pull_up", None))
    for output in control.get("outputs") or []:
        pin = output.get("pin")
        if (type(pin) is not int or assigned.get(pin) != "gpio_pwm"
                or output.get("kind") not in ("servo", "pwm")):
            continue
        try:
            hz = _drive(output)[0]
        except (TypeError, KeyError, ValueError, OverflowError):
            continue
        targets.append((pin, "pin_pwm_frequency", hz))
    return targets


def _pull(fields, kind, denied, *, supported=None):
    feature = _PULL[kind]
    states = []
    for label, raw in fields:
        value = raw.replace(" ", "").casefold()
        suffix = label.removeprefix("输入").removeprefix("是否支持").removesuffix("是否支持")
        if feature.fullmatch(suffix):
            states.append(denied(value))
        elif not label and (match := feature.search(value)):
            # Keep qualifiers and inconsistent claims unresolved, e.g. a
            # restriction applying only in sleep mode or on selected variants.
            states.append(denied(value[:match.start()] + value[match.end():]))
    if states:
        if supported is not None and all(s is False for s in states):
            supported.add(kind)
        return {"status": "resize" if all(s is True for s in states) else "check"}


def _frequency(fields, hz, parse_range):
    spans = []
    for label, raw in fields:
        match = _FREQ.fullmatch(label)
        if not match:
            continue
        unit = match[1] or match[2] or ""
        fixed = re.match(r"^(?:固定为?|仅支持|仅限|fixed(?:at)?)\s*", raw, re.I)
        lower = any(s in label for s in ("最低", "最小", "下限"))
        upper = any(s in label for s in ("最高", "最大", "上限"))
        # A single example frequency cannot rule out other supported rates.
        single = bool(lower or upper or fixed or "固定" in label or label.startswith("fixed"))
        span = parse_range(raw[fixed.end():] if fixed else raw, "frequency", unit, single=single)
        if span and single and span[0] != span[1]:
            span = None
        if span and (lower or upper):
            span = (span[0], None) if lower else (None, span[1])
        spans.append(span)
    if spans:
        row = dict(status="check", required_min=hz, required_max=hz)
        if None not in spans:
            lows = {a for a, _ in spans if a is not None}
            highs = {b for _, b in spans if b is not None}
            if len(lows) > 1 or len(highs) > 1 or lows and highs and max(lows) > min(highs):
                return row
            if lows:
                row["min"] = next(iter(lows))
            if highs:
                row["max"] = next(iter(highs))
            if hz < row.get("min", hz) or hz > row.get("max", hz):
                row["status"] = "resize"
        return row


def review(rows, targets, *, parse_range, denied, covered=None):
    """Only an explicit, unambiguous denial of a used function is a conflict."""
    by_pin = {}
    for label, value in rows:
        if match := _PIN.fullmatch(label):
            by_pin.setdefault(int(match[1]), []).append((match[2], value))
    signals = []
    for pin, kind, hz in targets:
        fields = by_pin.get(pin, ())
        supported = set()
        if kind in _PULL:
            data = _pull(fields, kind, denied, supported=supported)
        else:
            data = _frequency(fields, hz, parse_range)
            if data and "min" in data and "max" in data and data["status"] == "check":
                supported.add(kind)
        if covered is not None and kind in supported:
            covered.add((pin, kind))
        if data:
            signals.append(dict(pin=pin, kind=kind, **data))
    return signals


def descriptions(target):
    for pin, kind, hz in target.get("functions", ())[:8]:
        yield note(dict(pin=pin, kind=kind, required_min=hz, status="check"))


def note(signal):
    """Render normalized values only. No seller text reaches the summary."""
    kind = signal["kind"]
    if kind in _PULL:
        pull = "上拉" if kind == "pin_pull_up" else "下拉"
        extra = "，商家标注不支持" if signal["status"] == "resize" else ""
        return f"GPIO{signal['pin']} 需要内部{pull}{extra}"
    if kind == "pin_pwm_frequency":
        text = f"GPIO{signal['pin']} PWM 需要 {signal['required_min']:g} Hz"
        if "min" in signal and "max" in signal:
            lo, hi = signal["min"], signal["max"]
            span = f"{lo:g}" if lo == hi else f"{lo:g}–{hi:g}"
            text += f"，商家标注 {span} Hz"
        elif "min" in signal:
            text += f"，商家标注最低 {signal['min']:g} Hz"
        elif "max" in signal:
            text += f"，商家标注最高 {signal['max']:g} Hz"
        return text
