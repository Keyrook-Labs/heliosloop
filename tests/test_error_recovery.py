"""Wave 13: Graceful ConversationRelay error-frame recovery on Apollo MOCR loops."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_app
from server.config import Settings


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        db_path=str(tmp_path / "helios_err.db"),
        audio_dir=str(Path(__file__).resolve().parent.parent / "audio"),
        web_dist=str(tmp_path / "no-dist"),
        twilio_validate_signature=False,
        tick_seconds=0.0,
        time_scale=0.0,
    )


def _drain_text(ws) -> str:
    tokens: list[str] = []
    while True:
        frame = ws.receive_json()
        if frame.get("type") == "text":
            tokens.append(str(frame.get("token", "")))
            if frame.get("last"):
                return "".join(tokens)


def test_helios_error_frame_speaks_in_character_recovery_and_throttles_storm(tmp_path):
    app = create_app(_settings(tmp_path))
    with TestClient(app) as client:
        with client.websocket_connect("/ws/sim") as ws:
            ws.send_json({
                "type": "setup",
                "sessionId": "VX-SIM-err",
                "callSid": "SIM-err-loop",
                "from": "flight-sim",
                "to": "helios-loop",
                "customParameters": {"simulator": "true"},
            })
            # Drain opening crisis segments (CAPCOM distress + EECOM master alarm)
            _drain_text(ws)
            _drain_text(ws)

            # Fire a Twilio ConversationRelay error frame with a sensitive URL/phone
            ws.send_json({
                "type": "error",
                "code": 64101,
                "description": "S-band STT drop on +12065550199 https://secret.example/x",
            })
            spoken = _drain_text(ws)
            assert "static on the downlink" in spoken.lower() or "say again" in spoken.lower()

            # Immediate duplicate inside 3s cooldown is throttled (no TTS storm)
            ws.send_json({"type": "error", "code": 64101, "description": "duplicate storm"})

        audit = client.get("/api/sessions/SIM-err-loop/audit").json()
        assert audit["wire"]["summary"]["latency"]["error_recoveries"] == 1
        assert "2065550199" not in str(audit)
        assert "secret.example" not in str(audit)


def test_helios_error_frame_redacts_tail_credentials_before_truncation(tmp_path):
    app = create_app(_settings(tmp_path))
    with TestClient(app) as client:
        with client.websocket_connect("/ws/sim") as ws:
            ws.send_json({
                "type": "setup",
                "sessionId": "VX-SIM-err-tail",
                "callSid": "SIM-err-tail",
                "from": "flight-sim",
                "to": "helios-loop",
                "customParameters": {"simulator": "true"},
            })
            _drain_text(ws)
            _drain_text(ws)
            pad = "S-band carrier jitter " + ("z" * 80)
            ws.send_json({
                "type": "error",
                "code": 64109,
                "description": f"{pad} VX1234567890abcdef1234567890abcd AIzaSyFakeHeliosKey9876543210987 www.private.example/tok",
            })
            _drain_text(ws)
        audit = client.get("/api/sessions/SIM-err-tail/audit").json()
        raw = str(audit)
        assert "VX1234567890" not in raw
        assert "AIzaSyFakeHeliosKey" not in raw
        assert "private.example" not in raw

