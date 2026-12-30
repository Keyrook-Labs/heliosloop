"""Real-time turn-taking and barge-in latency telemetry for HELIOS LOOP.

Tracks per-turn TTFT (speech-end prompt to first outbound text token), total turn
duration (prompt to final text token), and barge-in cutover latency (interrupt frame
receipt through task cancellation and heard-only transcript rollback completion),
computing deterministic p50 and p95 percentiles for live sessions, debriefs, and audits.
"""
from __future__ import annotations

import math
from typing import Any

MAX_SAMPLES = 256


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile in milliseconds (rounded to 0.1 ms), or None when empty."""
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    rank = max(1, math.ceil((p / 100.0) * len(ordered)))
    return round(ordered[min(len(ordered) - 1, rank - 1)], 1)


def _metric_summary(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"count": 0, "last_ms": None, "p50_ms": None, "p95_ms": None}
    return {
        "count": len(values),
        "last_ms": round(float(values[-1]), 1),
        "p50_ms": percentile(values, 50),
        "p95_ms": percentile(values, 95),
    }


def empty_latency_summary() -> dict[str, Any]:
    return {
        "ttft": _metric_summary([]),
        "turn": _metric_summary([]),
        "barge_in_cutover": _metric_summary([]),
        "error_recoveries": 0,
        "silence_reprompts": 0,
    }


class VoiceLatencyTracker:
    """Bounded per-session voice timing series with deterministic p50/p95 summaries."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        raw = data if isinstance(data, dict) else {}
        self.ttft_ms: list[float] = self._clean(raw.get("ttft_ms"))
        self.turn_ms: list[float] = self._clean(raw.get("turn_ms"))
        self.barge_in_cutover_ms: list[float] = self._clean(raw.get("barge_in_cutover_ms"))
        self.error_recoveries: int = max(0, int(raw.get("error_recoveries", 0) or 0))
        self.silence_reprompts: int = max(0, int(raw.get("silence_reprompts", 0) or 0))

    @staticmethod
    def _clean(items: Any) -> list[float]:
        if not isinstance(items, list):
            return []
        out: list[float] = []
        for x in items[-MAX_SAMPLES:]:
            try:
                v = float(x)
            except (TypeError, ValueError):
                continue
            if math.isfinite(v) and v >= 0.0:
                out.append(round(v, 3))
        return out

    def _push(self, bucket: list[float], ms: float) -> float:
        clamped = round(max(0.0, float(ms)), 3)
        bucket.append(clamped)
        if len(bucket) > MAX_SAMPLES:
            del bucket[:-MAX_SAMPLES]
        return clamped

    def record_ttft(self, ms: float) -> float:
        return self._push(self.ttft_ms, ms)

    def record_turn(self, ms: float) -> float:
        return self._push(self.turn_ms, ms)

    def record_barge_in_cutover(self, ms: float) -> float:
        return self._push(self.barge_in_cutover_ms, ms)

    def record_error_recovery(self) -> int:
        self.error_recoveries += 1
        return self.error_recoveries

    def record_silence_reprompt(self) -> int:
        self.silence_reprompts += 1
        return self.silence_reprompts

    def summary(self) -> dict[str, Any]:
        return {
            "ttft": _metric_summary(self.ttft_ms),
            "turn": _metric_summary(self.turn_ms),
            "barge_in_cutover": _metric_summary(self.barge_in_cutover_ms),
            "error_recoveries": self.error_recoveries,
            "silence_reprompts": self.silence_reprompts,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "ttft_ms": list(self.ttft_ms),
            "turn_ms": list(self.turn_ms),
            "barge_in_cutover_ms": list(self.barge_in_cutover_ms),
            "error_recoveries": self.error_recoveries,
            "silence_reprompts": self.silence_reprompts,
        }
