"""Tests for HELIOS LOOP v1.9.0 voice latency telemetry and /api/preflight readiness."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from server.app import VERSION, create_app
from server.config import Settings
from server.telemetry import VoiceLatencyTracker, percentile


def _settings(tmp_path: Path, **over) -> Settings:
    over.setdefault("twilio_validate_signature", False)
    return Settings(
        db_path=str(tmp_path / "helios.db"),
        audio_dir=str(Path(__file__).resolve().parent.parent / "audio"),
        web_dist=str(tmp_path / "no-dist"),
        tick_seconds=0.0,
        time_scale=0.0,
        **over,
    )


def test_percentile_and_tracker_roundtrip():
    assert percentile([], 50) is None
    assert percentile([10.0, 20.0, 30.0, 40.0, 50.0], 50) == 30.0
    assert percentile([10.0, 20.0, 30.0, 40.0, 50.0], 95) == 50.0

    tracker = VoiceLatencyTracker()
    for v in (12.4, 18.2, 24.6):
        tracker.record_ttft(v)
    tracker.record_turn(65.0)
    tracker.record_barge_in_cutover(4.2)

    restored = VoiceLatencyTracker(tracker.to_dict())
    summary = restored.summary()
    assert summary["ttft"]["count"] == 3
    assert summary["ttft"]["p50_ms"] == 18.2
    assert summary["ttft"]["p95_ms"] == 24.6
    assert summary["turn"]["last_ms"] == 65.0
    assert summary["barge_in_cutover"]["count"] == 1
    assert summary["barge_in_cutover"]["p50_ms"] == 4.2


def test_preflight_is_secret_free_and_checks_readiness(tmp_path: Path):
    secret_sid = "AC" + "12345678" * 4
    secret_tok = "tok_" + "secretvalue" * 3
    secret_llm = "sk-" + "ant-test-" + "9" * 24
    secret_console = "console-secret-key-998877"
    settings = _settings(
        tmp_path,
        public_base_url="https://heliosloop.example",
        twilio_validate_signature=True,
        twilio_account_sid=secret_sid,
        twilio_auth_token=secret_tok,
        anthropic_api_key=secret_llm,
        llm_provider="anthropic",
        console_api_key=secret_console,
    )
    with TestClient(create_app(settings)) as client:
        res = client.get("/api/preflight")
        assert res.status_code == 200
        body = res.json()
        raw = json.dumps(body)
        for secret in (secret_sid, secret_tok, secret_llm, secret_console):
            assert secret not in raw
        assert body["version"] == VERSION == "2.0.0"
        assert body["live_ready"] is True
        assert body["status"] == "live-ready"
        assert body["checks"]["sqlite_write"]["ready"] is True
        assert body["checks"]["audio_cues"]["ready"] is True
        assert body["checks"]["twilio_webhook_signature"]["ready"] is True


def test_ws_sim_records_ttft_turn_and_barge_in_cutover_in_debrief_and_audit(tmp_path: Path):
    with TestClient(create_app(_settings(tmp_path))) as client:
        with client.websocket_connect("/ws/sim") as ws:
            ws.send_json({"type": "setup", "callSid": "SIM-LAT-1", "from": "browser:test", "customParameters": {"scenario": "1"}})
            # Drain initial frames until setup turn settles
            for _ in range(12):
                frame = ws.receive_json()
                if frame.get("type") == "text" and frame.get("last"):
                    break
            ws.send_json({"type": "prompt", "voicePrompt": "EECOM status report", "lang": "en-US", "last": True})
            spoken_tokens = []
            for _ in range(40):
                frame = ws.receive_json()
                if frame.get("type") == "text":
                    spoken_tokens.append(frame.get("token", ""))
                    if frame.get("last"):
                        break
            first_words = "".join(spoken_tokens).strip().split()[:3]
            ws.send_json({
                "type": "interrupt",
                "utteranceUntilInterrupt": " ".join(first_words),
                "durationUntilInterruptMs": 450,
            })
            ws.send_json({"type": "prompt", "voicePrompt": "Copy, hold there", "lang": "en-US", "last": True})
            for _ in range(30):
                frame = ws.receive_json()
                if frame.get("type") == "text" and frame.get("last"):
                    break

        debrief = client.get("/api/sessions/SIM-LAT-1/debrief").json()
        lat = debrief["wire"]["latency"]
        assert lat["ttft"]["count"] >= 1
        assert lat["turn"]["count"] >= 1
        assert lat["barge_in_cutover"]["count"] >= 1
        assert lat["barge_in_cutover"]["p50_ms"] is not None

        audit = client.get("/api/sessions/SIM-LAT-1/audit").json()
        assert audit["wire"]["summary"]["latency"]["ttft"]["count"] >= 1
        assert audit["wire"]["summary"]["latency"]["barge_in_cutover"]["count"] >= 1
