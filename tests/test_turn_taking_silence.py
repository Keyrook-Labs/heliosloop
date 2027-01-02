"""Volatile Flight captions and mission-aware silence checks."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import Settings
from server.relay import FlightLoopSession
from test_helios import ctx, keys, open_session, say, settings

DRILL = {"type": "info", "event": "silence_timeout"}


def _console_frame(ws, kind):
    while (msg := ws.receive_json())["type"] != kind:
        pass
    return msg


def test_partial_prompt_is_redacted_volatile_and_clears_on_final_and_hangup(settings, monkeypatch):
    secret = "private-console-key-for-test"
    settings.twilio_auth_token = secret
    app = create_app(settings)
    on_prompt = AsyncMock()
    monkeypatch.setattr(FlightLoopSession, "on_prompt", on_prompt)
    sid = "SIM-partial"
    phone = "+1 (206) 555-0199"
    account_sid = "AC" + "fedcba98" * 4
    call_sid = "CA" + "1234abcd" * 4
    url = "https://example.invalid/private"
    bare_url = "other.example/private"
    raw = f"Flight checking in {phone} {account_sid} {call_sid} {secret} {url} {bare_url}"
    with TestClient(app) as client:
        with client.websocket_connect(f"/ws/console/{sid}") as console:
            with client.websocket_connect("/ws/sim") as relay:
                relay.send_json({"type": "setup", "callSid": sid})
                _console_frame(console, "snapshot")
                relay.send_json({"type": "prompt", "last": False, "voicePrompt": raw})
                caption = _console_frame(console, "partial_prompt")
                assert caption["text"].startswith("Flight checking in")
                assert "[PHONE REDACTED]" in caption["text"]
                assert "[redacted-url]" in caption["text"]
                assert all(value not in str(caption) for value in (phone, "0199", account_sid, call_sid, "abcd", secret, url, bare_url))
                on_prompt.assert_not_called()
                assert all(row["frame"]["type"] != "prompt" for row in app.state.ctx.store.wire_log(sid))
                assert all(row["kind"] != "caller" for row in app.state.ctx.store.transcript(sid))

                relay.send_json({"type": "prompt", "last": True, "voicePrompt": "EECOM status"})
                assert console.receive_json() == {"type": "partial_prompt", "session_id": sid, "text": ""}
                frame = _console_frame(console, "wire")
                assert frame["frame"]["voicePrompt"] == "EECOM status"

                relay.send_json({"type": "prompt", "last": False, "voicePrompt": "Wait, Flight here"})
                assert _console_frame(console, "partial_prompt")["text"] == "Wait, Flight here"
            assert _console_frame(console, "hangup")["session_id"] == sid
        on_prompt.assert_awaited_once_with("EECOM status", "")
        response = client.get(f"/api/sessions/{sid}/audit")
        assert response.status_code == 200
        assert "Flight checking in" not in response.text
        assert "Wait, Flight here" not in response.text


@pytest.mark.parametrize("timed", [False, True], ids=["drill", "timer"])
@pytest.mark.parametrize(
    ("scenario", "loop", "language", "expected"),
    [
        (1, 1, "en-US", ("EECOM", "41.6 percent", "26.1 volts", "2102", "2508")),
        (2, 1, "en-US", ("GNC", "3.0 degrees per second", "isolate Manifold Charlie")),
        (1, 3, "fr-FR", ("ici Claire", "vous m'entendez", "CO2 monte toujours")),
    ],
    ids=["eecom", "gnc", "claire-fr"],
)
async def test_mission_radio_check_through_drill_or_timer(ctx, timed, scenario, loop, language, expected):
    ctx.settings.silence_reprompt_seconds = 0.15 if timed else 0.0
    session, wire = await open_session(ctx, "SIM-CHK", transport="sim", customParameters={"scenario": str(scenario)})
    if loop == 3:
        await keys(session, "3")
        assert session.claire_lang == "fr-FR"
        # Exercise the radio check's language switch from another downlink voice.
        await session._ensure_lang("en-US")
    wire.clear()
    if timed:
        async with asyncio.timeout(2):
            while session.latency.silence_reprompts == 0:
                await asyncio.sleep(0.01)
    else:
        await session.handle(DRILL)
    await session.wait_idle()
    assert session.latency.summary()["silence_reprompts"] == 1
    assert wire.frames[0]["type"] == "play"
    assert wire.frames[0]["source"].endswith("/comm_beep.wav")
    assert all(part in wire.texts() for part in expected)
    assert session.history[-1]["lang"] == language
    if language == "fr-FR":
        assert wire.of("language")[0]["ttsLanguage"] == "fr-FR"


def test_drill_endpoint_exports_actual_checks_and_caps_duplicates(settings):
    with TestClient(create_app(settings)) as client:
        sid = "SIM-audit-CHK"
        with client.websocket_connect(f"/ws/console/{sid}") as console, client.websocket_connect("/ws/sim") as relay:
            relay.send_json({"type": "setup", "callSid": sid})
            _console_frame(console, "snapshot")
            for count in (1, 2):
                relay.send_json(DRILL)
                assert _console_frame(console, "state")["voice_latency"]["silence_reprompts"] == count
            relay.send_json(DRILL)
            relay.send_json({"type": "prompt", "last": False, "voicePrompt": "Flight here"})
            assert _console_frame(console, "partial_prompt")["text"] == "Flight here"
        audit = client.get(f"/api/sessions/{sid}/audit").json()
        assert audit["schema"] == "heliosloop.audit/v1"
        assert audit["wire"]["summary"]["latency"]["silence_reprompts"] == 2


async def test_timer_stops_at_two_and_restarts_after_flight(ctx):
    ctx.settings.silence_reprompt_seconds = 0.15
    session, wire = await open_session(ctx, "SIM-timed-cap", transport="sim")
    async with asyncio.timeout(2):
        while session.latency.silence_reprompts < 2:
            await asyncio.sleep(0.01)
    await session.wait_idle()
    await asyncio.sleep(0.18)
    assert wire.texts().count("Radio check.") == 2

    await session.handle({"type": "prompt", "last": False, "voicePrompt": "Flight starting to speak"})
    await session.handle(DRILL)
    assert session.latency.silence_reprompts == 2
    await say(session, "EECOM status")
    async with asyncio.timeout(2):
        while session.latency.silence_reprompts < 3:
            await asyncio.sleep(0.01)
    await session.wait_idle()
    assert wire.texts().count("Radio check.") == 3


@pytest.mark.parametrize(
    "input_frame",
    [{"type": "dtmf", "digit": "1"}, {"type": "interrupt", "utteranceUntilInterrupt": "", "durationUntilInterruptMs": 50}],
    ids=["key", "cut-in"],
)
async def test_flight_key_or_interrupt_clears_caption_and_reopens_cap(ctx, input_frame):
    session, _ = await open_session(ctx, "SIM-check-input", transport="sim")
    for _ in range(3):
        await session.handle(DRILL)
        await session.wait_idle()
    assert session.latency.silence_reprompts == 2

    session.broadcast = AsyncMock()
    await session.handle({"type": "prompt", "last": False, "voicePrompt": "Copy"})
    await session.handle(input_frame)
    await session.wait_idle()
    session.broadcast.assert_any_await({"type": "partial_prompt", "text": ""})
    await session.handle(DRILL)
    await session.wait_idle()
    assert session.latency.silence_reprompts == 3


async def test_reset_rearms_timer_stop_cancels_it_and_outcome_blocks_checks(ctx):
    ctx.settings.silence_reprompt_seconds = 0.15
    session, wire = await open_session(ctx, "SIM-check-reset", transport="sim")
    original_timer = session._silence_timer
    await session.handle({"type": "prompt", "last": False, "voicePrompt": "Copy"})
    session.broadcast = AsyncMock()
    await session.reset()
    await session.wait_idle()
    session.broadcast.assert_any_await({"type": "partial_prompt", "text": ""})
    assert session._silence_timer is not original_timer
    assert original_timer.cancelled()
    assert session.latency.silence_reprompts == 0

    session.craft.outcome = "los"
    await session.handle(DRILL)
    await asyncio.sleep(0.18)
    assert session.latency.silence_reprompts == 0

    await session.reset()
    await session.wait_idle()
    timer = session._silence_timer
    wire.clear()
    session.stop()
    with pytest.raises(asyncio.CancelledError):
        await timer
    assert not wire.frames


def test_silence_interval_defaults_and_explicit_overrides(monkeypatch):
    monkeypatch.delenv("HELIOS_TICK_SECONDS", raising=False)
    monkeypatch.delenv("HELIOS_SILENCE_REPROMPT_SEC", raising=False)
    assert Settings.from_env().silence_reprompt_seconds == 16.0
    monkeypatch.setenv("HELIOS_TICK_SECONDS", "0")
    assert Settings.from_env().silence_reprompt_seconds == 0.0
    assert Settings(tick_seconds=0.0).silence_reprompt_seconds == 0.0
    monkeypatch.setenv("HELIOS_SILENCE_REPROMPT_SEC", "0.15")
    assert Settings.from_env().silence_reprompt_seconds == 0.15
    assert Settings(tick_seconds=0.0, silence_reprompt_seconds=0.15).silence_reprompt_seconds == 0.15


async def test_live_speaker_events_gate_radio_check_and_closing_end(ctx):
    ctx.settings.silence_reprompt_seconds = 0.15
    ctx.settings.end_delay_scale = 1.0
    session, wire = await open_session(ctx, "CA" + "f1" * 16, transport="relay")
    session._speaker_end_grace_sec = 0.25
    wire.clear()

    # 1. Active agent/client speaker events pause silence radio checks until both stop.
    await session.handle({"type": "info", "name": "agentSpeaking", "value": "on"})
    await session.handle({"type": "info", "name": "clientSpeaking", "value": "on"})
    await asyncio.sleep(0.22)
    assert session.latency.silence_reprompts == 0
    await session.handle({"type": "info", "name": "agentSpeaking", "value": "off"})
    await asyncio.sleep(0.22)
    assert session.latency.silence_reprompts == 0
    await session.handle({"type": "info", "name": "clientSpeaking", "value": "off"})
    async with asyncio.timeout(2):
        while session.latency.silence_reprompts == 0:
            await asyncio.sleep(0.01)
    await session.wait_idle()
    assert session.latency.silence_reprompts == 1

    # 2. Mission closing waits for live agentSpeaking="off" before sending ConversationRelay end.
    await session.handle({"type": "info", "name": "agentSpeaking", "value": "on"})
    session.craft.outcome = "los"
    async def closing():
        await session.say([__import__("server.crew", fromlist=["Segment"]).Segment("Signal lost on Helios Seven.")], 1)
    session._close_mission(closing, "Signal lost on Helios Seven.")
    await asyncio.sleep(0.08)
    assert not wire.of("end")
    await session.handle({"type": "info", "name": "agentSpeaking", "value": "off"})
    assert session._end_task is not None
    await asyncio.wait_for(session._end_task, 1.0)
    assert wire.of("end")



async def test_malformed_partial_flags_never_execute_or_persist_orders(ctx):
    s, _ = await open_session(ctx, customParameters={"scenario": "2"})
    for last in ("false", None, 0, [], {}):
        await s.handle({"type": "prompt", "last": last, "voicePrompt": "Isolate Manifold C"})
        await s.wait_idle()
    assert not s.craft.manifold_c_isolated
    assert not any(r["frame"]["type"] == "prompt" for r in ctx.store.wire_log(s.session_id))
