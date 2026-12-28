"""Opt-in classic Nano target for a verified one-button, one-servo signal plan.

No edits to a project or serial-port access. An alternate board must be
requalified for mechanical fit, voltage, connectors and physical servo travel.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
from string import Template


def _int(v, low, high, label):
    if type(v) is not int or not low <= v <= high:
        raise ValueError(f"{label} 需为 {low}–{high} 的整数")
    return v


def adapt(firmware, *, button_pin, servo_pin):
    """Accept an existing timing contract, independent of product and part names."""
    button, servo = (_int(p, 2, 12, "Nano 数字引脚") for p in (button_pin, servo_pin))
    if button == servo:
        raise ValueError("按钮和舵机信号不能共用引脚")
    gate, outputs = firmware["enable"], firmware["outputs"]
    if (not firmware.get("generated") or len(outputs) != 1 or outputs[0]["kind"] != "servo"
            or gate.get("mode") != "once_low" or gate.get("dry_contact") is not True
            or gate.get("cycles") != 1):
        raise ValueError("仅支持一个常开干接点、低有效、单次往返的位置舵机")
    channel = outputs[0]
    hz, period, lo, hi = channel["drive"]
    _int(period, 400, 600_000, "周期 ms")
    _int(lo, 544, 2399, "最小脉宽 µs")
    _int(hi, lo+1, 2400, "最大脉宽 µs")
    law, offset, reverse = channel.get("time_law"), channel.get("sine_phase"), channel.get("reverse", False)
    joint = channel["joint_evidence"]
    if (hz != 50 or law not in (None, "rest_ends") or type(offset) not in (int, float)
            or not math.isfinite(offset) or abs(offset) > 1 or type(reverse) is not bool
            or joint.get("kind") != "rotate" or joint.get("law") != "sine"
            or joint.get("timing") != "pass" or joint.get("cycles") != 1
            or joint.get("expected_period_ms") != period or joint.get("phase") != offset
            or joint.get("time_law") != law):
        raise ValueError("需已核对的 50 Hz 旋转关节和单周期正弦时序")
    io, digest = firmware["virtual_io"], firmware["source_sha256"]
    if (io.get("status") != "pass" or io.get("source_sha256") != digest
            or io.get("button_pin") != gate["pin"] or io.get("cycles") != 1
            or io.get("motion_ms") != period or io.get("period_ms") != period
            or len(io["channels"]) != 1 or channel["pin"] == gate["pin"]):
        raise ValueError("原控制计划和时序验收不一致")
    observed = io["channels"][0]
    if ([observed[k] for k in ("pin", "frequency_hz", "min_us", "max_us")] != [channel["pin"], hz, lo, hi]
            or not observed["stopped"]):
        raise ValueError("原舵机通道的信号范围或停发状态不一致")
    home = _int(io["home_ms"], 20, 10_000, "起点保持 ms")
    delays = {r["signal_start_ms"]-r["press_at_ms"] for r in io["stages"] if r.get("bursts") == 1}
    if len(delays) != 1:
        raise ValueError("无法从原验收取得一致的按键触发延时")
    debounce = _int(delays.pop(), 5, 200, "按键延时 ms")
    value = int((hi-lo)*(1-math.cos(2*math.pi*offset))/2+.5)
    start = hi-value if reverse else lo+value
    if observed["start_us"] != start or observed["home_us"] != start:
        raise ValueError("回到起点的脉宽与关节相位或方向不符")
    return dict(board="Arduino Nano A000005", fqbn="arduino:avr:nano:cpu=atmega328",
                controller=firmware["controller"], input_part=gate["part"], output_part=channel["part"],
                button_pin=button, servo_pin=servo, debounce_ms=debounce, period_ms=period,
                home_ms=home, frequency_hz=hz, low_us=lo, high_us=hi, start_us=start, phase=offset,
                rest_ends=law == "rest_ends", reverse=reverse, stages=io["stages"],
                uploaded=False, tested_on_board=False, mechanical_calibration="pending",
                source_sha256=digest)


_SKETCH = Template(r'''// Classic 16 MHz ATmega328P Nano. Never power a servo from GPIO.
// Verify signal voltage and unloaded travel before coupling any mechanism.
#include <Arduino.h>
#include <Servo.h>
#include <math.h>
#if !defined(ARDUINO_AVR_NANO) || !defined(__AVR_ATmega328P__) || F_CPU != 16000000UL
#error Select the classic ATmega328P Arduino Nano 16 MHz board profile
#endif
constexpr uint8_t BUTTON_PIN = $button_pin, SIGNAL_PIN = $servo_pin;
constexpr uint32_t DEBOUNCE_MS = $debounce_ms, PERIOD_MS = $period_ms, HOME_MS = $home_ms;
constexpr int LO_US = $low_us, HI_US = $high_us, START_US = $start_us;
constexpr float OFFSET = $phase;
constexpr bool EASE = $rest_ends, REVERSE = $reverse;
Servo actuator;
bool rawDown = false, down = false, armed = false, running = false;
uint32_t changedAt = 0, startedAt = 0, lastCommand = 0;

int pulseFor(uint32_t ms) {
  if (ms == 0 || ms >= PERIOD_MS) return START_US;
  float phase = (float)ms / PERIOD_MS;
  if (EASE) {
    const float edge = phase < .5f ? phase : 1.f-phase;
    if (edge < .25f) {
      const float y = 4.f * edge;
      const float u = .25f * y*y*y * (6.f + y*(-8.f + 3.f*y));
      phase = phase < .5f ? u : 1.f-u;
    }
  }
  const float fraction = .5f * (1.f - cosf(6.28318530718f * (phase + OFFSET)));
  const int delta = (int)((HI_US - LO_US)*fraction + .5f);
  return REVERSE ? HI_US - delta : LO_US + delta;
}

void setup() {
  digitalWrite(SIGNAL_PIN, LOW);
  pinMode(SIGNAL_PIN, OUTPUT);
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  rawDown = down = digitalRead(BUTTON_PIN) == LOW;
  changedAt = millis();
}

void loop() {
  const uint32_t now = millis();
  const bool level = digitalRead(BUTTON_PIN) == LOW;
  if (level != rawDown) { rawDown = level; changedAt = now; }
  if ((uint32_t)(now - changedAt) >= DEBOUNCE_MS) {
    if (!rawDown && !running) armed = true;
    if (down != rawDown) {
      down = rawDown;
      if (down && armed && !running) {
        armed = false;
        running = true;
        startedAt = lastCommand = now;
        // Preload before enabling pulses to avoid a default midpoint excursion.
        actuator.writeMicroseconds(START_US);
        noInterrupts();
        actuator.attach(SIGNAL_PIN);
        actuator.writeMicroseconds(START_US);
        // AVR Servo 1.3.0 owns Timer1. Seed its first compare 100 us ahead
        // so initial OCR1A=0 cannot defer the first frame by a timer wrap.
        OCR1A = TCNT1 + 200U;
        TIFR1 = _BV(OCF1A);
        interrupts();
      }
    }
  }
  if (!running) return;
  const uint32_t elapsed = now - startedAt;
  if (elapsed >= PERIOD_MS + HOME_MS) {
    // Disable only between pulses, never queue another cycle while held.
    noInterrupts();
    if (digitalRead(SIGNAL_PIN) == LOW) {
      actuator.detach();
      digitalWrite(SIGNAL_PIN, LOW);
      running = false;
    }
    interrupts();
  } else if ((uint32_t)(now - lastCommand) >= 5) {
    lastCommand = now;
    actuator.writeMicroseconds(pulseFor(elapsed));
  }
}
''')


def sketch(plan):
    values = {k:int(v) for k,v in plan.items() if type(v) in (int, bool)}
    values.update(phase=repr(float(plan["phase"])))
    return _SKETCH.substitute(values)


def export(release, dest, *, button_pin, servo_pin):
    """Read a sealed revision, write a separate proposal without bootloader or upload."""
    from .m1_store import Store
    release = Path(release).resolve()
    project = release.parent.parent
    if release.parent.name != "deliveries" or not (project/".m1"/"state.json").is_file():
        raise ValueError("请选择已有工程的正式交付目录")
    store = Store(project)
    state = store.read()
    data = json.loads((release/"systems.json").read_bytes())
    rev = data["revision"]
    if (store.at(state, rev) != release or data["project"] != project.name
            or not store.verify(state, rev)["ok"]):
        raise ValueError("工程发布记录与控制计划不符")
    fw = data["firmware"]
    if (fw["source"] != "main.py" or sha256((release/"main.py").read_bytes()).hexdigest() != fw["source_sha256"]
            or sha256((release/"assembly.step").read_bytes()).hexdigest() != fw["motion_assembly_sha256"]):
        raise ValueError("控制计划、程序或运动模型的版本不符")
    plan = adapt(fw, button_pin=button_pin, servo_pin=servo_pin)
    code = sketch(plan).encode("ascii")
    plan.update(project=data["project"], revision=rev, previous_target=fw["target"],
                assembly_sha256=fw["motion_assembly_sha256"], sketch_sha256=sha256(code).hexdigest())
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=False)
    (dest/"nano_once").mkdir()
    (dest/"nano_once"/"nano_once.ino").write_bytes(code)
    (dest/"plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return plan


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从已发布的单按钮位置舵机时序生成独立 Nano 草案，不烧录")
    parser.add_argument("release", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--button", type=int, required=True)
    parser.add_argument("--servo", type=int, required=True)
    options = parser.parse_args()
    export(options.release, options.output, button_pin=options.button, servo_pin=options.servo)
