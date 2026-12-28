"""Procedural 1971 MOCR hardware cues, rendered with the standard library only.

Run: ``python -m server.audio_gen [out_dir]``. Output is deterministic
(seeded noise), 16 kHz / 16-bit mono PCM WAV, which both browsers and
Twilio ``play`` accept.
"""
from __future__ import annotations

import math
import random
import struct
import sys
import wave
from pathlib import Path

RATE = 16000


def _tone(freq: float, dur: float, amp: float = 0.5, shape: str = "sine", ramp: float = 0.005) -> list[float]:
    n = int(RATE * dur)
    out = []
    r = max(1, int(RATE * ramp))
    for i in range(n):
        ph = 2 * math.pi * freq * i / RATE
        if shape == "square":
            # band-limited square: first three odd harmonics keep it crisp, not harsh
            v = math.sin(ph) + math.sin(3 * ph) / 3 + math.sin(5 * ph) / 5
            v *= 0.8
        else:
            v = math.sin(ph)
        env = min(1.0, i / r, (n - 1 - i) / r) if n > 2 * r else 1.0
        out.append(v * amp * env)
    return out


def _silence(dur: float) -> list[float]:
    return [0.0] * int(RATE * dur)


def _click(rng: random.Random, dur: float = 0.012, amp: float = 0.7) -> list[float]:
    n = int(RATE * dur)
    return [rng.uniform(-1, 1) * amp * math.exp(-i / (n / 5)) for i in range(n)]


def _hiss(rng: random.Random, dur: float, amp: float = 0.05) -> list[float]:
    n = int(RATE * dur)
    out, prev = [], 0.0
    for i in range(n):
        prev = 0.6 * prev + 0.4 * rng.uniform(-1, 1)  # gentle low-pass, telephone-band hiss
        env = min(1.0, i / 80, (n - 1 - i) / 80) if n > 160 else 1.0
        out.append(prev * amp * env)
    return out


def _mix(a: list[float], b: list[float]) -> list[float]:
    n = max(len(a), len(b))
    return [(a[i] if i < len(a) else 0.0) + (b[i] if i < len(b) else 0.0) for i in range(n)]


def master_alarm() -> list[float]:
    out: list[float] = []
    for _ in range(5):
        out += _tone(1000, 0.11, 0.42, "square") + _tone(1450, 0.11, 0.42, "square")
    return out + _silence(0.05)


def comm_beep(rng: random.Random) -> list[float]:
    # Quindar pair: 2525 Hz key-down intro tone, 2475 Hz release tone, 250 ms each.
    tones = _tone(2525, 0.25, 0.32) + _silence(0.06) + _tone(2475, 0.25, 0.32)
    return _mix(tones, _hiss(rng, len(tones) / RATE, 0.035))


def dsky_confirm(rng: random.Random) -> list[float]:
    return _click(rng) + _silence(0.03) + _tone(1200, 0.07, 0.38) + _silence(0.04) + _tone(1600, 0.09, 0.38) + _silence(0.03)


def dsky_reject(rng: random.Random) -> list[float]:
    return _click(rng) + _tone(220, 0.26, 0.5, "square") + _silence(0.07) + _tone(220, 0.26, 0.5, "square") + _silence(0.03)


def loop_switch(rng: random.Random) -> list[float]:
    return _click(rng, 0.01, 0.8) + _silence(0.035) + _click(rng, 0.008, 0.5) + _mix(_tone(660, 0.06, 0.25), _hiss(rng, 0.14, 0.09))


def _write(path: Path, samples: list[float]) -> None:
    peak = max(1e-9, max(abs(s) for s in samples))
    scale = min(1.0, 0.9 / peak)
    frames = b"".join(struct.pack("<h", int(max(-1.0, min(1.0, s * scale)) * 32767)) for s in samples)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(frames)


def generate(out_dir: str | Path) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(1971)
    cues = {
        "master_alarm.wav": master_alarm(),
        "comm_beep.wav": comm_beep(rng),
        "dsky_confirm.wav": dsky_confirm(rng),
        "dsky_reject.wav": dsky_reject(rng),
        "loop_switch.wav": loop_switch(rng),
    }
    paths = []
    for name, samples in cues.items():
        p = out / name
        _write(p, samples)
        paths.append(p)
    return paths


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parent.parent / "audio")
    for p in generate(target):
        print(f"wrote {p} ({p.stat().st_size} bytes)")
