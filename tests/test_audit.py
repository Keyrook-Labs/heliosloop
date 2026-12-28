"""Redacted wire-log audit export (heliosloop.audit/v1): redaction, both scenarios, auth and headers."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app import VERSION, create_app
from server.audit import SCHEMA, audit_filename, build_audit, configured_secrets, redact, redact_text
from server.spacecraft import Spacecraft
from test_helios import ctx, keys, open_session, say, settings  # noqa: F401 (fixtures)

CALLER = "+14155550142"
CALLEE = "+18005550199"
ACCOUNT_SID = "AC" + "9f" * 16
API_KEY_SID = "SK" + "7c" * 16
LLM_KEY = "sk-ant-api03-Zz9_not-a-real-key"
KEY = "flight-director-key"
TWILIO_SETUP = {
    "to": CALLEE,
    "accountSid": ACCOUNT_SID,
    "forwardedFrom": CALLEE,
    "callerName": "Jane Q. Flight",
    "customParameters": {"callerId": CALLER},
}


def export(settings, sid: str, headers: dict | None = None):
    with TestClient(create_app(settings)) as client:
        return client.get(f"/api/sessions/{sid}/audit", headers=headers or {})


def frames_of(doc: dict, kind: str) -> list[dict]:
    return [f["frame"] for f in doc["wire"]["frames"] if f["type"] == kind]


# -------------------------------------------------------------------- redaction
@pytest.mark.parametrize(
    "raw, masked",
    [
        ("+14155550142", "•••• 0142"),
        ("+1 (415) 555-0142", "•••• 0142"),
        ("(415) 555-0142", "•••• 0142"),
        ("call 415-555-0142 now", "call •••• 0142 now"),
        ("415.555.0142", "•••• 0142"),
        ("4155550142.", "•••• 0142."),
        ("555-0142", "•••• 0142"),
        ("+33 6 12 34 56 78", "•••• 5678"),
        ("06 12 34 56 78", "•••• 5678"),
        ("0044 20 7946 0958", "•••• 0958"),
        ("sip:+14155550142@carrier.example", "sip:•••• 0142@carrier.example"),
        ("client:+14155550142", "client:•••• 0142"),
        ("tel:4155550142", "tel:•••• 0142"),
    ],
)
def test_phone_numbers_keep_only_their_last_four_digits(raw, masked):
    assert redact_text(raw) == masked
    assert redact_text(masked) == masked


@pytest.mark.parametrize(
    "text",
    [
        "MET 104:12:08",
        "FIDO. Free-return TEI is verb 37, noun 42, gimbal 314. Burn needs 38.4 meters per second, margin is 57.4.",
        "Charlie helium 2498 psi, RCS prop 47 percent, roll 7.18.",
        "4 2102# 2508# 4 3742#",
        "SIM-012345678901",
        "browser:3f9a1b2c4d",
        "browser:1735815699",
        "CA0123456789abcdef0123456789abcdef",  # a call SID identifies the call, it is not a credential
        "http://192.168.100.200:8000/audio/comm_beep.wav",
        "Quindar 2525/2475 Hz, en-US-Neural2-F",
        "2026-12-29T05:40:00+00:00",
        "desk-lamp risk-free task-force ACKNOWLEDGED SKIP",
    ],
)
def test_mission_text_is_not_mistaken_for_numbers_or_keys(text):
    assert redact_text(text) == text


@pytest.mark.parametrize(
    "raw, masked",
    [
        (ACCOUNT_SID, "AC••••"),
        (API_KEY_SID, "SK••••"),
        (f"key {LLM_KEY}.", "key sk-••••."),
        ("sk-proj-AbC123_def", "sk-••••"),
        ("token 0123456789abcdef0123456789abcdef", "token ••••"),
        ("eyJhbGciOiJIUzI1NiJ9.eyJqdGkiOiJ4In0.c2lnbmF0dXJl", "••••"),
        ("Authorization: Bearer abc.def-123456", "Authorization: Bearer ••••"),
        ("https://flight:hunter22@host.example/x", "https://••••@host.example/x"),
        ("wss://host/ws?key=hunter22&x=1", "wss://host/ws?key=••••&x=1"),
    ],
)
def test_twilio_and_llm_credentials_are_masked(raw, masked):
    assert redact_text(raw) == masked


def test_configured_secrets_are_masked_by_value_whatever_their_shape(settings):
    settings.twilio_api_key_secret = "Qx7_plain_secret_without_a_prefix"
    settings.console_api_key = KEY
    settings.twilio_phone_number = CALLEE
    said = f"secret {settings.twilio_api_key_secret} key {KEY} dial {CALLEE}"
    assert redact_text(said, configured_secrets(settings)) == "secret •••• key •••• dial •••• 0199"
    settings.console_api_key = "k3y"  # too short to mask by value without eating ordinary words
    assert "k3y" not in [v for v, _ in configured_secrets(settings)]


def test_redact_reads_key_names_and_leaves_spoken_tokens_alone():
    out = redact(
        {
            "accountSid": "not-even-sid-shaped",
            "from": 14155550142,
            "To": CALLEE,
            "callerName": "Jane Q. Flight",
            "customParameters": {"callerId": CALLER, "list": [CALLER, {"authToken": "x1"}]},
            "token": "FLIGHT, EECOM.",  # the spoken text of a `text` frame, not a credential
            "nan": float("nan"),
            "last": True,
            CALLER: 1,
        }
    )
    assert out == {
        "accountSid": "••••",
        "from": "•••• 0142",
        "To": "•••• 0199",
        "callerName": "••••",
        "customParameters": {"callerId": "•••• 0142", "list": ["•••• 0142", {"authToken": "••••"}]},
        "token": "FLIGHT, EECOM.",
        "nan": None,
        "last": True,
        "•••• 0142": 1,
    }
    assert redact({"from": "client:flight", "to": "helios-loop"}) == {"from": "client:flight", "to": "helios-loop"}


def test_a_number_split_across_streamed_tokens_and_a_barge_in_is_still_masked():
    def row(n: int, direction: str, **frame) -> dict:
        return {"id": n, "ts": float(n), "met": "104:12:08", "dir": direction, "frame": frame}

    recorded = [
        row(1, "out", type="text", token="Call me on +1 415 ", last=False),
        row(2, "out", type="text", token="555 ", last=False),
        row(3, "out", type="text", token="0142 today.", last=False),
        row(4, "out", type="text", token="", last=True),
        row(5, "in", type="interrupt", utteranceUntilInterrupt="Call me on +1 415 555", durationUntilInterruptMs=900),
        row(6, "out", type="text", token="Reply cut off mid-stream, 415 ", last=False),
        row(7, "out", type="text", token="555 0142", last=False),
        row(8, "in", type="prompt", voicePrompt="copy", last=True),
    ]
    doc = build_audit(
        session_id="SIM-x", transport="sim", caller_id="browser:x", live=False,
        craft=Spacecraft(), events=[], wire={}, recorded=recorded,
    )
    tokens = [f["token"] for f in frames_of(doc, "text")]
    assert tokens == ["Call me on •••• 0142", "", " today.", "", "Reply cut off mid-stream, •••• 0142", ""]
    assert frames_of(doc, "interrupt")[0]["utteranceUntilInterrupt"] == "Call me on •••• 0142"
    assert doc["wire"]["summary"]["frames"] == len(recorded)
    assert not re.search(r"415|555", json.dumps(doc["wire"]))


# ------------------------------------------------------------- scenario exports
async def test_cryo_o2_audit_export_is_complete_and_redacted(ctx, settings):
    s, _ = await open_session(ctx, sid="CA-audit1", caller=CALLER, **TWILIO_SETUP)
    s.craft.advance(20)
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "FLIGHT, EECOM. Master", "durationUntilInterruptMs": 2400})
    await say(s, "EECOM, what do I do")
    await say(s, "FIDO, log my callback number 415-555-0142.")
    await s.handle({"type": "error", "description": f"64101 account {ACCOUNT_SID} rejected {LLM_KEY}"})
    await keys(s, "4")
    await keys(s, "2102#")
    await keys(s, "2508#")
    await say(s, "CAPCOM")
    await say(s, "Claire, construis l'adaptateur pour les cartouches.", lang="fr-FR")
    await say(s, "Helios, êtes-vous prêts pour l'allumage TEI?", lang="fr-FR")
    await keys(s, "4")
    await keys(s, "3742#")
    await s._end_task
    s.stop()

    r = export(settings, "CA-audit1")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    assert r.headers["content-disposition"] == 'attachment; filename="heliosloop-audit-scenario01-CA-audit1.json"'
    assert r.headers["cache-control"] == "no-store"
    for secret in ("4155550142", "415-555-0142", "8005550199", ACCOUNT_SID, LLM_KEY, "Jane Q."):
        assert secret not in r.text

    doc = r.json()
    assert doc["schema"] == SCHEMA == "heliosloop.audit/v1" and doc["server_version"] == VERSION
    assert doc["session"] == {"id": "CA-audit1", "transport": "pstn", "caller_id": "•••• 0142", "live": False}
    assert doc["mission"]["scenario"] == 1 and doc["mission"]["scenario_title"] == "CRYO O2 BUS DROP"
    assert doc["verdict"]["grade"] == "NOMINAL RECOVERY" and doc["verdict"]["outcome"] == "splashdown"

    margins = {m["key"]: m for m in doc["margins"]}
    assert set(margins) == {"o2_psi", "bus_b", "cabin_temp", "roll_rate", "rcs_prop", "co2", "dv_margin"}
    assert margins["o2_psi"]["initial"] == 832.0 > margins["o2_psi"]["final"]
    assert [(p["vn"], p["done"], p["met"]) for p in doc["procedure_steps"]] == [
        ("V21 N02", True, "104:12:28"),
        ("V25 N08", True, "104:12:28"),
        ("V37 N42", True, "104:12:28"),
    ]
    assert [(c["vn"], c["ok"]) for c in doc["dsky"]["commands"]] == [("V21 N02", True), ("V25 N08", True), ("V37 N42", True)]
    assert doc["dsky"]["keystrokes"] == "4 2102# 2508# 4 3742#" and doc["dsky"]["keys"] == 17
    assert len(doc["barge_ins"]) == 1 and doc["timeline"][-1]["text"] == "CREW SAFE · SPLASHDOWN NOMINAL"

    summary, log = doc["wire"]["summary"], doc["wire"]["frames"]
    assert {"setup", "prompt", "interrupt", "language", "dtmf", "end", "text", "play", "config", "error"} <= {f["type"] for f in log}
    assert (summary["setup"], summary["prompt"], summary["interrupt"], summary["dtmf"], summary["end"]) == (1, 5, 1, 17, 1)
    assert summary["frames"] == len(log) == summary["in"] + summary["out"]
    assert [f["seq"] for f in log] == list(range(1, len(log) + 1))
    assert log[0]["type"] == "setup" and all(f["met"] for f in log)
    switches = [(x["from_lang"], x["to_lang"]) for x in summary["language_switches"]]
    assert switches[0] == ("en-US", "fr-FR") and len(switches) == summary["language"]
    assert all(log[x["seq"] - 1]["type"] == "language" for x in summary["language_switches"])

    setup = frames_of(doc, "setup")[0]
    assert setup["from"] == "•••• 0142" and setup["to"] == setup["forwardedFrom"] == "•••• 0199"
    assert setup["accountSid"] == "AC••••" and setup["callerName"] == "••••"
    assert setup["customParameters"] == {"callerId": "•••• 0142"} and setup["callSid"] == "CA-audit1"
    assert any(p["voicePrompt"] == "FIDO, log my callback number •••• 0142." for p in frames_of(doc, "prompt"))
    assert frames_of(doc, "error")[0]["description"] == "64101 account AC•••• rejected sk-••••"
    assert "FLIGHT, EECOM. Master alarm." in "".join(f["token"] for f in frames_of(doc, "text"))

    # Non-speech frames are already redacted at rest.
    stored = json.dumps([r["frame"] for r in ctx.store.wire_log("CA-audit1") if r["frame"]["type"] in ("setup", "error")])
    assert CALLER not in stored and ACCOUNT_SID not in stored and LLM_KEY not in stored


async def test_rcs_quad_c_audit_export_records_v37n41(ctx, settings):
    s, _ = await open_session(ctx, sid="CA-audit2", caller=CALLER, **{**TWILIO_SETUP, "customParameters": {"scenario": "2", "callerId": CALLER}})
    s.craft.advance(20)
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "Negative, FLIGHT,", "durationUntilInterruptMs": 900})
    await say(s, "Isolate Manifold C")
    await keys(s, "4")
    await keys(s, "9999#")
    await keys(s, "3741#")
    await s._handle_events(s.craft.advance(30))
    await s.wait_idle()
    await s._end_task
    s.stop()

    r = export(settings, "CA-audit2")
    assert r.status_code == 200
    assert r.headers["content-disposition"] == 'attachment; filename="heliosloop-audit-scenario02-CA-audit2.json"'
    assert CALLER not in r.text and ACCOUNT_SID not in r.text
    doc = r.json()
    assert doc["mission"]["scenario_title"] == "RCS QUAD-C STUCK THRUSTER" and doc["mission"]["procedure"] == "EP-7 · SM RCS JET ON"
    verdict = doc["verdict"]
    assert (verdict["grade"], verdict["grade_reasons"], verdict["outcome"]) == ("MARGINAL", ["1 DSKY REJECT"], "recovered")
    assert [(c["vn"], c["ok"]) for c in doc["dsky"]["commands"]] == [("V99 N99", False), ("V37 N41", True)]
    assert [(p["vn"], p["done"]) for p in doc["procedure_steps"]] == [("BARGE-IN", True), ("VOICE ORDER", True), ("V37 N41", True)]
    assert all(p["met"] for p in doc["procedure_steps"])
    margins = {m["key"]: m for m in doc["margins"]}
    assert margins["roll_rate"]["initial"] == 3.0 and margins["roll_rate"]["final"] < 0.5
    assert margins["rcs_prop"]["initial"] == 62.0 > margins["rcs_prop"]["final"] and "he_c" in margins
    summary = doc["wire"]["summary"]
    assert (summary["setup"], summary["prompt"], summary["interrupt"], summary["dtmf"], summary["end"]) == (1, 1, 1, 11, 1)
    assert summary["language_switches"] == [] and summary["chars_rolled_back"] > 0
    assert "".join(f["digit"] for f in frames_of(doc, "dtmf")) == "49999#3741#"


async def test_audit_covers_the_current_attempt_and_keeps_the_setup_frame(ctx, settings):
    s, _ = await open_session(ctx, sid="CA-audit3")
    await keys(s, "4")
    await keys(s, "2102#")
    await s.reset()
    await s.wait_idle()
    await say(s, "EECOM, status")
    s.stop()
    doc = export(settings, "CA-audit3").json()
    assert doc["dsky"]["commands"] == [] and doc["wire"]["summary"]["dtmf"] == 0
    assert doc["wire"]["summary"]["setup"] == 1 and doc["wire"]["frames"][0]["type"] == "setup"
    assert doc["wire"]["summary"]["prompt"] == 1

    with TestClient(create_app(settings)) as client:  # reset of a stored session
        assert client.post("/api/sessions/CA-audit3/reset").status_code == 200
        again = client.get("/api/sessions/CA-audit3/audit").json()
    assert [f["type"] for f in again["wire"]["frames"]] == ["setup"]


def test_live_simulator_session_exports_while_connected(settings):
    with TestClient(create_app(settings)) as client:
        with client.websocket_connect("/ws/sim") as relay:
            relay.send_json({"type": "setup", "callSid": "SIM-live", "from": "browser:t", "customParameters": {}})
            relay.receive_json()
            doc = client.get("/api/sessions/SIM-live/audit").json()
            assert doc["session"] == {"id": "SIM-live", "transport": "sim", "caller_id": "browser:t", "live": True}
            assert doc["wire"]["frames"][0]["frame"]["from"] == "browser:t"
        assert client.get("/api/sessions/SIM-live/audit").json()["session"]["live"] is False


# -------------------------------------------------------------- auth and header
async def test_audit_requires_the_console_key_for_every_session_when_configured(ctx, settings):
    for sid in ("CA-locked", "SIM-locked"):
        s, _ = await open_session(ctx, sid=sid)
        await say(s, f"EECOM, the console key is {KEY}")
        s.stop()
    settings.console_api_key = KEY
    with TestClient(create_app(settings)) as client:
        for sid in ("CA-locked", "SIM-locked"):
            url = f"/api/sessions/{sid}/audit"
            missing = client.get(url)
            assert missing.status_code == 401 and "wire" not in missing.text
            wrong = client.get(url, headers={"X-Console-Api-Key": "guess"})
            assert wrong.status_code == 403 and "wire" not in wrong.text
            assert client.get(url, headers={"X-Console-Api-Key": "clé".encode("latin-1")}).status_code == 403
            ok = client.get(url, headers={"X-Console-Api-Key": KEY})
            assert ok.status_code == 200 and ok.json()["session"]["id"] == sid
            assert KEY not in ok.text
        assert client.get("/api/sessions/CA-nope/audit").status_code == 401  # no existence oracle
        assert client.get("/api/sessions/CA-nope/audit", headers={"X-Console-Api-Key": KEY}).status_code == 404
        # A non-ASCII header is a wrong key on the other gated routes too, not a server error.
        assert client.get("/api/sessions/CA-locked/debrief", headers={"X-Console-Api-Key": "clé".encode("latin-1")}).status_code == 401


async def test_audit_is_open_without_a_configured_key_and_404s_unknown_sessions(ctx, settings):
    s, _ = await open_session(ctx, sid="CA-open")  # same rule as the other session APIs
    s.stop()
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/sessions/CA-open/audit").status_code == 200
        assert client.get("/api/sessions/SIM-nope/audit").status_code == 404


def test_client_chosen_session_ids_cannot_break_the_download_header(settings):
    assert audit_filename(1, 'x"\r\nSet-Cookie: a=b') == "heliosloop-audit-scenario01-x-Set-Cookie-a-b.json"
    assert audit_filename(2, "é/..") == "heliosloop-audit-scenario02-session.json"
    with TestClient(create_app(settings)) as client:
        with client.websocket_connect("/ws/sim") as relay:
            relay.send_json({"type": "setup", "callSid": 'SIM-"é', "from": "browser:t", "customParameters": {}})
            relay.receive_json()
            r = client.get("/api/sessions/SIM-%22%C3%A9/audit")
    assert r.status_code == 200
    assert r.headers["content-disposition"] == 'attachment; filename="heliosloop-audit-scenario01-SIM.json"'


def test_ws_sim_rejects_non_sim_session_ids(settings):
    """Browser simulator sockets cannot claim or hijack real Twilio CallSids."""
    from starlette.websockets import WebSocketDisconnect

    with TestClient(create_app(settings)) as client:
        with client.websocket_connect("/ws/sim") as relay:
            relay.send_json({"type": "setup", "callSid": "CA-real-call-123", "from": "browser:t", "customParameters": {}})
            with pytest.raises(WebSocketDisconnect) as exc:
                relay.receive_json()
            assert exc.value.code == 1008
        assert client.get("/api/sessions/CA-real-call-123").status_code == 404


# --------------------------------------------------------------------- version
def test_server_and_web_versions_match(settings):
    web = Path(__file__).resolve().parent.parent / "web"
    package = json.loads((web / "package.json").read_text())
    lock = json.loads((web / "package-lock.json").read_text())
    assert VERSION == package["version"] == lock["version"] == lock["packages"][""]["version"] == "1.5.0"
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/health").json()["version"] == "1.5.0"
