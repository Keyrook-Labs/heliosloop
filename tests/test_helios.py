"""HELIOS LOOP backend test suite: TwiML, signatures, physics, DSKY, interrupts, bilingual CAPCOM, persistence, e2e."""
from __future__ import annotations

import json
import math
import struct
import wave
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from server import crew
from server.app import create_app
from server.audio_gen import generate
from server.config import Settings
from server.db import Store
from server.llm import DialogueEngine, build_system_prompt, history_messages
from server.relay import AppContext, ConsoleHub, FlightLoopSession
from server.spacecraft import MET_START, Spacecraft, format_met
from server.twilio_io import RateLimiter, build_twiml, compute_signature, validate_signature

BASE = "https://helios.test"
AUTH = "test_auth_token_0123456789abcdef"


# --------------------------------------------------------------------- fixtures
@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        db_path=str(tmp_path / "helios.db"),
        audio_dir=str(tmp_path / "audio"),
        web_dist=str(tmp_path / "no-dist"),
        public_base_url=BASE,
        time_scale=0.0,
        tick_seconds=0.0,
        end_delay_scale=0.0,
        twilio_validate_signature=False,
        twilio_auth_token=AUTH,
    )


@pytest.fixture
def ctx(settings: Settings):
    store = Store(settings.db_path)
    c = AppContext(settings=settings, store=store, hub=ConsoleHub(), engine=DialogueEngine(settings))
    yield c
    for s in list(c.sessions.values()):
        s.stop()
    store.close()


class Wire:
    def __init__(self) -> None:
        self.frames: list[dict] = []

    async def __call__(self, frame: dict) -> None:
        self.frames.append(frame)

    def of(self, t: str) -> list[dict]:
        return [f for f in self.frames if f["type"] == t]

    def texts(self) -> str:
        return "".join(f["token"] for f in self.of("text"))

    def clear(self) -> None:
        self.frames.clear()


async def open_session(ctx, sid="CA0001", caller="+15550001111", transport="relay", **extra):
    wire = Wire()
    s = FlightLoopSession(ctx, wire, BASE, transport=transport)
    await s.handle({"type": "setup", "callSid": sid, "from": caller, "to": "+15550009999", "customParameters": {}, **extra})
    await s.wait_idle()
    return s, wire


async def say(s: FlightLoopSession, text: str, lang: str = "en-US") -> None:
    await s.handle({"type": "prompt", "voicePrompt": text, "lang": lang, "last": True})
    await s.wait_idle()


async def keys(s: FlightLoopSession, seq: str) -> None:
    for d in seq:
        await s.handle({"type": "dtmf", "digit": d})
        await s.wait_idle()


async def readback(s: FlightLoopSession) -> None:
    """Step 1 of two-person control: quote the snapshot FIDO put on the loop."""
    await say(s, f"FIDO, confirm TEI burn, snapshot {s.authz.snapshot.number}")


# ------------------------------------------------------------------------ TwiML
def _relay(xml: str) -> ET.Element:
    root = ET.fromstring(xml)
    node = root.find("./Connect/ConversationRelay")
    assert node is not None
    return node


def test_twiml_conversation_relay_attributes(settings):
    node = _relay(build_twiml(settings, BASE, "hello", "+15550001111"))
    assert node.get("reportInputDuringAgentSpeech") == "any"
    assert node.get("dtmfDetection") == "true"
    assert node.get("interruptible") == "true"
    assert node.get("partialPrompts") == "true"
    assert node.get("partialPromptOnHangup") == "false"
    assert node.get("events") == "speaker-events"
    assert node.get("welcomeGreetingInterruptible") == "any"
    assert node.get("url") == "wss://helios.test/ws/relay"


def test_twiml_declares_en_us_and_fr_fr_neural2_voices(settings):
    node = _relay(build_twiml(settings, BASE, "hello", "+1"))
    langs = {l.get("code"): l for l in node.findall("Language")}
    assert set(langs) == {"en-US", "fr-FR"}
    assert langs["en-US"].get("voice").startswith("en-US-Neural2-")
    assert langs["fr-FR"].get("voice") == "fr-FR-Neural2-A"
    assert all(l.get("ttsProvider") == "Google" for l in langs.values())


def test_twiml_escapes_untrusted_caller_values(settings):
    xml = build_twiml(settings, BASE, 'Welcome "FLIGHT" <&>', 'evil"&<caller>')
    node = _relay(xml)
    assert node.get("welcomeGreeting") == 'Welcome "FLIGHT" <&>'
    assert node.find("Parameter").get("value") == 'evil"&<caller>'


def test_twiml_endpoint_greets_returning_caller(settings):
    with TestClient(create_app(settings)) as client:
        client.app.state.ctx.store.register_call("+15557770000", "CA-old")
        client.app.state.ctx.store.record_outcome("+15557770000", "los", "Loss of signal at MET 104:19:00.")
        r = client.post("/twiml/voice", data={"From": "+15557770000", "CallSid": "CA-new"})
        assert r.status_code == 200
        assert "application/xml" in r.headers["content-type"]
        assert "Welcome back, FLIGHT" in _relay(r.text).get("welcomeGreeting")


# ------------------------------------------------------------------- signatures
def test_signature_matches_twilio_sdk_validator():
    from twilio.request_validator import RequestValidator

    params = {"CallSid": "CA1", "From": "+15550001111", "To": "+15550009999"}
    url = BASE + "/twiml/voice"
    expected = RequestValidator(AUTH).compute_signature(url, params)
    assert compute_signature(AUTH, url, params) == expected
    assert validate_signature(AUTH, url, params, expected)
    assert not validate_signature(AUTH, url, {**params, "From": "+1999"}, expected)


def test_signature_accepts_default_port_variant():
    url = "https://helios.test/twiml/voice"
    sig = compute_signature(AUTH, "https://helios.test:443/twiml/voice", {"a": "1"})
    assert validate_signature(AUTH, url, {"a": "1"}, sig)
    assert not validate_signature("", url, {"a": "1"}, sig)


def test_twiml_endpoint_enforces_hmac_sha1(settings):
    settings.twilio_validate_signature = True
    with TestClient(create_app(settings)) as client:
        data = {"From": "+15550001111", "CallSid": "CA9"}
        assert client.post("/twiml/voice", data=data).status_code == 403
        assert client.post("/twiml/voice", data=data, headers={"X-Twilio-Signature": "bogus"}).status_code == 403
        sig = compute_signature(AUTH, BASE + "/twiml/voice", data)
        ok = client.post("/twiml/voice", data=data, headers={"X-Twilio-Signature": sig})
        assert ok.status_code == 200 and "<ConversationRelay" in ok.text


def test_relay_websocket_rejects_unsigned_handshake(settings):
    settings.twilio_validate_signature = True
    with TestClient(create_app(settings)) as client:
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("/ws/relay") as ws:
                ws.receive_text()
        assert exc.value.code == 1008
        sig = compute_signature(AUTH, "wss://helios.test/ws/relay", {})
        with client.websocket_connect("/ws/relay", headers={"X-Twilio-Signature": sig}) as ws:
            ws.send_json({"type": "setup", "callSid": "CA-signed", "from": "+15550001111", "customParameters": {}})
            first = ws.receive_json()
            assert first["type"] in ("play", "text", "language", "config")


# ---------------------------------------------------------------------- physics
def test_initial_spacecraft_state():
    c = Spacecraft()
    d = c.to_dict()
    assert d["met_str"] == "104:12:08" == format_met(MET_START)
    assert d["o2"] == pytest.approx(41.6) and d["bus_b"] == pytest.approx(26.1)
    assert d["outcome"] == "active" and d["master_alarm"] is True
    assert d["trajectory"] == "drift"
    assert [s["code"] for s in d["ledger"]] == ["2102", "2508", "3742"]


def test_unresolved_faults_degrade_all_four_subsystems():
    c = Spacecraft()
    c.advance(60)
    assert c.o2 == pytest.approx(41.6 - 0.11 * 60)
    assert c.bus_b == pytest.approx(26.1 - 0.010 * 60)
    assert c.co2 == pytest.approx(7.4 + 0.016 * 60)
    assert c.dv_margin == pytest.approx(58.0 - 0.06 * 60)
    assert format_met(c.met) == "104:13:08"


def test_physics_is_deterministic_regardless_of_step_slicing():
    a, b = Spacecraft(), Spacecraft()
    a.advance(90)
    for _ in range(180):
        b.advance(0.5)
    assert a.to_dict() == b.to_dict()


def test_o2_depletion_causes_loss_of_signal():
    c = Spacecraft()
    events = c.advance(500)
    assert c.outcome == "los" and c.los_reason == "o2"
    assert "los:o2" in events
    assert c.outcome_label() == "LOSS OF SIGNAL"
    assert "oxygen" in c.debrief()


def test_bus_b_redline_loss_when_load_never_shed():
    c = Spacecraft()
    c.execute_code("2102")
    c.rig_scrubber()
    c.advance(600)
    assert c.outcome == "los" and c.los_reason == "bus_b"
    assert c.bus_b < 21.0


def test_co2_redline_loss_without_scrubber_bypass():
    c = Spacecraft()
    c.execute_code("2102")
    c.execute_code("2508")
    c.advance(600)
    assert c.outcome == "los" and c.los_reason == "co2"


def test_caution_and_warning_events_fire_once():
    c = Spacecraft()
    first = c.advance(160)  # O2 crosses 25% caution
    assert "caution:o2" in first
    again = c.advance(5)
    assert "caution:o2" not in again
    later = c.advance(100)
    assert "warning:o2" in later


# ------------------------------------------------------------------------- DSKY
def test_code_2102_isolates_cryo2_and_stops_leak():
    c = Spacecraft()
    r = c.execute_code("2102")
    assert r.ok and r.kind == "executed" and c.cryo_isolated
    o2 = c.o2
    c.advance(60)
    assert o2 - c.o2 == pytest.approx(0.004 * 60)
    assert c.dv_rate == 0.0
    assert c.execute_code("2102").kind == "already"


def test_code_2508_sheds_bus_b_and_recovers_voltage():
    c = Spacecraft()
    before = c.bus_b
    r = c.execute_code("2508")
    assert r.ok and c.bus_shed
    assert c.bus_b == pytest.approx(before + 1.2)
    c.advance(30)
    assert c.bus_b == pytest.approx(27.4)


def test_code_3742_refuses_before_cryo_and_bus_stabilized():
    c = Spacecraft()
    r = c.execute_code("3742")
    assert not r.ok and r.kind == "interlock"
    assert r.missing == ["CRYO-2 OPEN", "BUS-B UNSTABLE", "NO CAPCOM GO"]
    assert not c.tei_executed and c.outcome == "active"


def test_code_3742_needs_capcom_go_even_when_faults_safed():
    c = Spacecraft()
    c.execute_code("2102")
    c.execute_code("2508")
    r = c.execute_code("3742")
    assert r.kind == "interlock" and r.missing == ["NO CAPCOM GO"]
    assert not c.capcom_confirm()  # crew will not GO with LiOH mismatch
    c.rig_scrubber()
    assert c.capcom_confirm()
    ok = c.execute_code("3742")
    assert ok.ok and c.outcome == "splashdown" and c.trajectory == "free_return"
    assert c.outcome_label() == "CREW SAFE · SPLASHDOWN NOMINAL"


def test_invalid_and_incomplete_codes_raise_opr_err():
    c = Spacecraft()
    stress = c.stress
    r = c.execute_code("9999")
    assert not r.ok and r.kind == "opr_err" and "NOT RECOGNIZED" in r.message
    r2 = c.execute_code("21")
    assert r2.kind == "opr_err" and "INCOMPLETE" in r2.message
    assert c.opr_errors == 2 and c.stress == stress + 2


async def test_dtmf_2102_via_agc_loop_plays_confirm_and_updates_state(ctx):
    s, wire = await open_session(ctx)
    wire.clear()
    await keys(s, "4")
    assert s.loop == 4
    assert any(f["source"].endswith("/audio/loop_switch.wav") for f in wire.of("play"))
    await keys(s, "21")
    assert s.dsky["buffer"] == "21"
    await keys(s, "02#")
    assert s.craft.cryo_isolated
    plays = [f["source"].rsplit("/", 1)[-1] for f in wire.of("play")]
    assert "dsky_confirm.wav" in plays
    assert "Verb 21, noun 02" in wire.texts()
    assert any(f["type"] == "config" and f["language"]["voice"] == ctx.settings.voice_agc for f in wire.frames)


async def test_dtmf_invalid_code_plays_reject_and_lights_opr_err(ctx):
    s, wire = await open_session(ctx)
    await keys(s, "4")
    wire.clear()
    await keys(s, "1234#")
    assert s.dsky["opr_err"] is True
    assert wire.of("play")[0]["source"].endswith("dsky_reject.wav")
    assert "Operator error" in wire.texts()
    assert s.craft.opr_errors == 1


async def test_dtmf_star_clears_buffer_then_returns_to_previous_loop(ctx):
    s, _ = await open_session(ctx)
    await keys(s, "2")
    await keys(s, "4")
    await keys(s, "37")
    await keys(s, "*")
    assert s.dsky["buffer"] == "" and s.loop == 4
    await keys(s, "*")
    assert s.loop == 2


async def test_dtmf_fifth_digit_overflows_to_opr_err(ctx):
    s, wire = await open_session(ctx)
    await keys(s, "4")
    wire.clear()
    await keys(s, "21025")
    assert s.dsky["opr_err"] and s.dsky["buffer"] == ""
    assert wire.of("play")[0]["source"].endswith("dsky_reject.wav")


async def test_dtmf_3742_out_of_order_refused_through_relay(ctx):
    s, wire = await open_session(ctx)
    await keys(s, "4")
    wire.clear()
    await keys(s, "3742#")
    assert not s.craft.tei_executed
    assert s.dsky["last"]["kind"] == "interlock"
    assert "Program alarm" in wire.texts()


# -------------------------------------------------------------------- interrupt
def test_spoken_prefix_slicing():
    full = "FLIGHT, EECOM. Master alarm. Cryo Tank 2 pressure is falling hard."
    assert crew.spoken_prefix(full, "FLIGHT, EECOM. Master") == ("FLIGHT, EECOM. Master", "alarm. Cryo Tank 2 pressure is falling hard.")
    assert crew.spoken_prefix(full, "FLIGHT, EECOM") == ("FLIGHT, EECOM.", "Master alarm. Cryo Tank 2 pressure is falling hard.")
    assert crew.spoken_prefix(full, "flight, eecom. master alarm")[1].startswith("Cryo Tank 2")
    spoken, tail = crew.spoken_prefix(full, "Flight EECOM master alarm cryo")  # punctuation differs: word alignment
    assert spoken.endswith("Cryo") and tail.startswith("Tank 2")
    assert crew.spoken_prefix(full, "") == ("", full)
    assert crew.spoken_prefix(full, full) == (full, "")


async def test_interrupt_rolls_back_unread_telemetry_and_persists(ctx):
    s, wire = await open_session(ctx)
    entry = s.last_agent
    assert entry["speaker"] == "EECOM" and "verb 21, noun 02" in entry["text"]
    heard = "FLIGHT, EECOM. Master alarm. Cryo Tank 2 pressure is falling hard"
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": heard, "durationUntilInterruptMs": 2380})
    rows = {r["id"]: r for r in ctx.store.transcript(s.session_id)}
    assert rows[entry["id"]]["text"] == heard + ","
    assert rows[entry["id"]]["rolled_back_tail"].startswith("O2 reserve 41.6 percent")
    ev = ctx.store.events(s.session_id, "interrupt")[0]["payload"]
    assert ev["utteranceUntilInterrupt"] == heard and ev["durationUntilInterruptMs"] == 2380
    # codes she never got to say are not "learned"
    assert "2102" not in s.learned and "2508" not in s.learned


async def test_interrupt_makes_eecom_snap_to_command(ctx):
    s, wire = await open_session(ctx)
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "FLIGHT, EECOM. Master", "durationUntilInterruptMs": 600})
    wire.clear()
    await say(s, "Bus B voltage")
    assert wire.texts().startswith("Copy, FLIGHT. Bus B at")
    wire.clear()
    await say(s, "Bus B voltage")
    assert not wire.texts().startswith("Copy, FLIGHT.")


async def test_interrupt_broadcasts_rollback_to_console(ctx):
    s, _ = await open_session(ctx)

    class FakeWS:
        def __init__(self):
            self.sent = []

        async def send_json(self, f):
            self.sent.append(f)

    ws = FakeWS()
    ctx.hub.add(s.session_id, ws)
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "FLIGHT, EECOM.", "durationUntilInterruptMs": 400})
    kinds = [f["type"] for f in ws.sent]
    assert "rollback" in kinds and "wire" in kinds
    rb = next(f for f in ws.sent if f["type"] == "rollback")
    assert rb["spoken"] == "FLIGHT, EECOM." and rb["tail"].startswith("Master alarm")


# --------------------------------------------------------------------- bilingual
async def test_capcom_first_contact_switches_to_fr_fr(ctx):
    s, wire = await open_session(ctx)
    wire.clear()
    await say(s, "CAPCOM")
    lang = wire.of("language")
    assert lang and lang[-1] == {"type": "language", "ttsLanguage": "fr-FR", "transcriptionLanguage": "fr-FR"}
    assert "cartouches d'hydroxyde de lithium" in wire.texts()
    assert any(f["source"].endswith("comm_beep.wav") for f in wire.of("play"))
    assert s.claire_lang == "fr-FR" and s.claire_rattled
    fr_rows = [r for r in ctx.store.transcript(s.session_id) if r["lang"] == "fr-FR"]
    assert fr_rows and fr_rows[-1]["speaker"] == "HELIOS"


async def test_speaking_french_calms_claire(ctx):
    s, wire = await open_session(ctx)
    await say(s, "CAPCOM")
    stress = s.craft.stress
    wire.clear()
    await say(s, "Claire, respire. Doucement, je t'écoute.", lang="fr-FR")
    assert not s.claire_rattled and s.claire_lang == "fr-FR"
    assert s.craft.stress == stress - 2
    assert "Je respire" in wire.texts()
    assert not wire.of("language")  # already in fr-FR, no redundant switch


async def test_english_request_switches_claire_back_to_en_us(ctx):
    s, wire = await open_session(ctx)
    await say(s, "CAPCOM")
    wire.clear()
    await say(s, "Claire, English please")
    assert wire.of("language")[-1]["ttsLanguage"] == "en-US"
    assert s.claire_lang == "en-US" and not s.claire_rattled
    assert "Back in English" in wire.texts()


async def test_capcom_go_requires_scrubber_bypass(ctx):
    s, wire = await open_session(ctx)
    await say(s, "CAPCOM")
    wire.clear()
    await say(s, "Are you go for the burn?")
    assert not s.craft.capcom_go and "Négatif" in wire.texts()
    await say(s, "Construisez l'adaptateur pour les cartouches", lang="fr-FR")
    assert s.craft.scrubber_rigged and s.craft.co2_rate < 0
    wire.clear()
    await say(s, "Helios, confirm you are go for TEI")
    assert s.craft.capcom_go and "GO" in wire.texts()


def test_detect_french_and_language_requests():
    assert crew.detect_french("Claire, respire, doucement")
    assert crew.detect_french("C'est bien, construisez l'adaptateur")
    assert crew.detect_french("anything", stt_lang="fr-FR")
    assert not crew.detect_french("EECOM, give me Bus B status")
    assert not crew.detect_french("Claire, English please, oui")
    assert crew.wants_english("in English please") and crew.wants_french("speak French")


def test_parse_loop_switch_callsigns_numbers_and_remainders():
    assert crew.parse_loop_switch("EECOM, FLIGHT, give me Bus B") == (1, "give me Bus B")
    assert crew.parse_loop_switch("patch me through to FIDO") [0] == 2
    assert crew.parse_loop_switch("loop three") == (3, "")
    assert crew.parse_loop_switch("Claire, rig the scrubber")[0] == 3
    assert crew.parse_loop_switch("Okay AGC")[0] == 4
    assert crew.parse_loop_switch("what is the O2 reserve") == (0, "what is the O2 reserve")


# ------------------------------------------------------------------ persistence
async def test_returning_caller_gets_debrief_memory(ctx):
    s, _ = await open_session(ctx, sid="CA-first", caller="+15551230000")
    s.craft.advance(600)
    await s._loss_of_signal()
    rec = ctx.store.get_caller("+15551230000")
    assert rec["last_outcome"] == "los" and "Loss of signal" in rec["debrief"]
    s.stop()
    s2, wire2 = await open_session(ctx, sid="SIM-second", caller="+15551230000", transport="sim")
    text = wire2.texts()
    assert "Welcome back, FLIGHT. Shift 2" in text
    assert "Same signature as your last shift" in text
    assert ctx.store.get_caller("+15551230000")["calls"] == 2


async def test_session_state_restored_on_reconnect(ctx):
    s, _ = await open_session(ctx, sid="CA-recon")
    await keys(s, "4")
    await keys(s, "2102#")
    s.stop()
    s2, wire = await open_session(ctx, sid="CA-recon", connectionType="reconnect", reconnectAttempt=1)
    assert s2.craft.cryo_isolated and s2.loop == 4
    assert "Loop restored" in wire.texts()
    assert ctx.store.get_caller("+15550001111")["calls"] == 1


def test_sqlite_uses_wal_journal(settings):
    store = Store(settings.db_path)
    assert store.journal_mode().lower() == "wal"
    store.close()


# ---------------------------------------------------------------- REST & limits
def test_health_endpoint(settings):
    with TestClient(create_app(settings)) as client:
        body = client.get("/api/health").json()
        assert body["ok"] and body["provider"] == "mock" and body["db_journal_mode"] == "wal"
        assert body["twilio"]["webrtc"] is False


def test_webrtc_token_disabled_then_rate_limited(settings):
    settings.token_rate_per_min = 3
    with TestClient(create_app(settings)) as client:
        codes = [client.get("/api/twilio/token").status_code for _ in range(5)]
        assert codes == [503, 503, 503, 429, 429]


def test_webrtc_token_minted_when_configured(settings):
    settings.twilio_account_sid = "AC" + "0" * 32
    settings.twilio_api_key_sid = "SK" + "0" * 32
    settings.twilio_api_key_secret = "s" * 40
    settings.twilio_twiml_app_sid = "AP" + "0" * 32
    with TestClient(create_app(settings)) as client:
        r = client.get("/api/twilio/token")
        assert r.status_code == 200
        token = r.json()["token"]
        assert token.count(".") == 2 and r.json()["identity"].startswith("flight-")


def test_outbound_call_is_key_gated_and_e164_validated(settings):
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/call/outbound", json={"to": "+14155550100"}).status_code == 403
    settings.console_api_key = "k3y"
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/call/outbound", json={"to": "+14155550100"}).status_code == 401
        h = {"X-Console-Api-Key": "k3y"}
        assert client.post("/api/call/outbound", json={"to": "4155550100"}, headers=h).status_code == 422
        assert client.post("/api/call/outbound", json={"to": "+14155550100"}, headers=h).status_code == 503


def test_rate_limiter_window():
    rl = RateLimiter(2, window=10)
    assert rl.allow("a", 0) and rl.allow("a", 1) and not rl.allow("a", 2)
    assert rl.allow("b", 2)
    assert rl.allow("a", 11.5)


def test_console_live_feed_requires_key_when_configured(settings):
    settings.console_api_key = "k3y"
    with TestClient(create_app(settings)) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/console/live") as ws:
                ws.receive_json()
        with client.websocket_connect("/ws/console/live", subprotocols=["helios.v1", "auth.k3y"]) as ws:
            assert ws.receive_json()["type"] == "live_hello"
        with client.websocket_connect("/ws/console/live", headers={"X-Console-Api-Key": "k3y"}) as ws:
            assert ws.receive_json()["type"] == "live_hello"


# --------------------------------------------------------------------- LLM layer
def test_llm_provider_without_key_falls_back_to_mock(settings):
    settings.llm_provider = "anthropic"
    assert DialogueEngine(settings).provider == "mock"
    settings.llm_provider = "openai"
    settings.openai_api_key = "sk-test"
    eng = DialogueEngine(settings)
    assert eng.provider == "openai" and eng.model == "gpt-4.1-mini"
    settings.llm_provider = "anthropic"
    settings.anthropic_api_key = "sk-ant"
    assert DialogueEngine(settings).model == "claude-haiku-4-5"


def test_system_prompt_carries_telemetry_language_and_snap():
    craft = Spacecraft().to_dict()
    plan = crew.TurnPlan(3, "status", "Claire?", "fr-FR", craft, snap=True, actions={"rigged": True})
    prompt = build_system_prompt(plan, rattled=False)
    assert "Reply ONLY in French" in prompt and "cut you off" in prompt
    assert "O2 41.6%" in prompt and '"rigged": true' in prompt
    hist = [
        {"loop": 1, "kind": "agent", "text": "EECOM opening"},
        {"loop": 1, "kind": "caller", "text": "status"},
        {"loop": 2, "kind": "caller", "text": "other loop"},
        {"loop": 1, "kind": "agent", "text": "O2 41.6"},
    ]
    assert history_messages(hist, 1) == [{"role": "user", "content": "status"}, {"role": "assistant", "content": "O2 41.6"}]


async def test_llm_provider_failure_streams_mock_fallback(settings):
    settings.llm_provider = "openai"
    settings.openai_api_key = "sk-test"
    import httpx

    def boom(request):
        return httpx.Response(500, json={"error": "down"})

    eng = DialogueEngine(settings, client=httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    plan = crew.TurnPlan(1, "bus", "bus", "en-US", Spacecraft().to_dict())
    text = "".join([t async for t in eng.stream(plan, False, [])])
    assert text.startswith("Bus B at 26.1 volts")
    await eng.aclose()


# ------------------------------------------------------------------------- audio
def _goertzel(samples, freq, rate):
    k = 2 * math.cos(2 * math.pi * freq / rate)
    s1 = s2 = 0.0
    for x in samples:
        s1, s2 = x + k * s1 - s2, s1
    return s1 * s1 + s2 * s2 - k * s1 * s2


def test_audio_gen_writes_five_cues_with_quindar_tone(tmp_path):
    paths = generate(tmp_path)
    assert sorted(p.name for p in paths) == sorted(
        ["master_alarm.wav", "comm_beep.wav", "dsky_confirm.wav", "dsky_reject.wav", "loop_switch.wav"]
    )
    with wave.open(str(tmp_path / "comm_beep.wav")) as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2
        rate = w.getframerate()
        raw = w.readframes(int(rate * 0.2))
    samples = [v / 32768 for v in struct.unpack(f"<{len(raw) // 2}h", raw)]
    assert _goertzel(samples, 2525, rate) > 50 * _goertzel(samples, 1000, rate)


# --------------------------------------------------------------------- end-to-end
async def test_full_rescue_playthrough_session(ctx):
    s, wire = await open_session(ctx, sid="CA-rescue", caller="+15550004242")
    s.craft.advance(20)
    await say(s, "EECOM, what do I do")
    assert "verb 21, noun 02" in wire.texts()
    await keys(s, "4")
    await keys(s, "2102#")
    await keys(s, "2508#")
    await keys(s, "3742#")
    assert s.dsky["last"]["missing"] == ["NO CAPCOM GO"]
    await say(s, "FIDO, give me the burn")
    assert "verb 37, noun 42, gimbal 314" in wire.texts()
    await say(s, "CAPCOM")
    await say(s, "Claire, calme-toi. Construis l'adaptateur pour les cartouches.", lang="fr-FR")
    assert s.craft.scrubber_rigged
    await say(s, "Helios, êtes-vous prêts pour l'allumage TEI?", lang="fr-FR")
    assert s.craft.capcom_go
    await readback(s)
    await keys(s, "4")
    wire.clear()
    await keys(s, "3742#")
    await s._end_task
    assert s.craft.outcome == "splashdown" and s.craft.trajectory == "free_return"
    assert "Allumage terminé" in wire.texts()
    end = wire.of("end")[0]
    assert json.loads(end["handoffData"])["reasonCode"] == "splashdown"
    assert ctx.store.get_caller("+15550004242")["best_outcome"] == "splashdown"
    assert ctx.store.load_session("CA-rescue")["outcome"] == "splashdown"


def test_end_to_end_simulator_over_websockets_with_console_feed(settings):
    with TestClient(create_app(settings)) as client:
        with client.websocket_connect("/ws/sim") as relay:
            relay.send_json({"type": "setup", "callSid": "SIM-e2e", "from": "browser:test", "customParameters": {"callerId": "browser:test"}})
            frames = []
            while sum(1 for f in frames if f["type"] == "text" and f["last"]) < 2:
                frames.append(relay.receive_json())
            assert frames[0]["type"] == "text"  # sim gets the welcome greeting the TwiML would speak
            assert any(f["type"] == "play" and f["source"].endswith("master_alarm.wav") for f in frames)
            with client.websocket_connect("/ws/console/SIM-e2e") as console:
                snap = console.receive_json()
                assert snap["type"] == "snapshot" and snap["craft"]["met_str"] == "104:12:08"
                assert any(e["speaker"] == "EECOM" for e in snap["transcript"])
                relay.send_json({"type": "dtmf", "digit": "4"})
                seen = []
                for _ in range(40):
                    f = console.receive_json()
                    seen.append(f)
                    if f["type"] == "state" and f["loop"] == 4:
                        break
                assert any(f["type"] == "wire" and f["dir"] == "in" and f["frame"]["type"] == "dtmf" for f in seen)
                for d in "2102#":
                    relay.send_json({"type": "dtmf", "digit": d})
                for _ in range(80):
                    f = console.receive_json()
                    if f["type"] == "dsky":
                        assert f["result"]["ok"] and f["result"]["code"] == "2102"
                        break
                else:
                    pytest.fail("no dsky frame")
        r = client.get("/api/sessions/SIM-e2e").json()
        assert r["craft"]["cryo_isolated"] is True
        reset = client.post("/api/sessions/SIM-e2e/reset").json()
        assert reset["ok"] and reset["craft"]["cryo_isolated"] is False
        assert client.get("/api/sessions/SIM-nope").status_code == 404


def test_twiml_after_speaks_failover_on_relay_error(settings):
    with TestClient(create_app(settings)) as client:
        ok = client.post("/twiml/after", data={"CallSid": "CA-after-ok"})
        assert ok.status_code == 200
        assert "<Hangup/>" in ok.text and "<Say>" not in ok.text
        err = client.post(
            "/twiml/after",
            data={"CallSid": "CA-after-err", "ErrorCode": "64101", "ErrorMessage": "WebSocket closed"},
        )
        assert err.status_code == 200
        assert "<Say>" in err.text and "voice relay dropped" in err.text.lower() and "<Hangup/>" in err.text
