"""Scenario 02 (RCS Quad-C stuck thruster): physics, V37 N41, voice flow, scenario switching, e2e."""
from __future__ import annotations

import json
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict

import pytest
from fastapi.testclient import TestClient

from server import crew
from server.app import create_app
from server.llm import build_system_prompt
from server.rcs import ROLL_ACCEL, ROLL_NULLED, ROLL_REDLINE, ROLL_START, RcsSpacecraft
from server.scenarios import SCENARIOS, craft_from_dict, new_craft, parse_scenario
from server.spacecraft import Spacecraft
from server.twilio_io import build_twiml, compute_signature
from test_helios import AUTH, BASE, Wire, ctx, keys, open_session, say, settings  # noqa: F401 (fixtures)

S2 = {"customParameters": {"scenario": "2"}}


def stabilised() -> RcsSpacecraft:
    c = RcsSpacecraft()
    c.take_the_loop()
    c.isolate_manifold_c()
    return c


async def open_rcs(ctx, sid="CA-rcs", **kw):
    return await open_session(ctx, sid=sid, **S2, **kw)


async def barge_in(s, heard: str, order: str, lang: str = "en-US") -> None:
    """What Twilio sends when FLIGHT talks over an agent: interrupt, then the transcribed prompt."""
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": heard, "durationUntilInterruptMs": 1900})
    await say(s, order, lang)


async def advance(s, seconds: float) -> None:
    await s._handle_events(s.craft.advance(seconds))
    await s.wait_idle()


# -------------------------------------------------------------------- catalogue
def test_scenario_catalogue_and_parsing():
    assert [SCENARIOS[n].title for n in (1, 2)] == ["CRYO O2 BUS DROP", "RCS QUAD-C STUCK THRUSTER"]
    assert [parse_scenario(v) for v in (2, "2", " 2 ", 1, "1", "", None, "3", "abc")] == [2, 2, 2, 1, 1, 1, 1, 1, 1]
    assert type(new_craft()) is Spacecraft and type(new_craft("2")) is RcsSpacecraft


def test_craft_round_trips_with_its_scenario():
    for n in (1, 2):
        c = new_craft(n)
        c.advance(12)
        again = craft_from_dict(asdict(c))
        assert type(again) is type(c) and again.to_dict() == c.to_dict()
    assert craft_from_dict({"o2": 30.0}).scenario == 1  # sessions saved before v1.3


# ---------------------------------------------------------------------- physics
def test_stuck_jet_drives_roll_up_and_propellant_down():
    c = RcsSpacecraft()
    d = c.to_dict()
    assert d["scenario"] == 2 and d["jet_stuck"] and d["roll_rate"] == ROLL_START
    c.advance(60)
    assert c.roll_rate == pytest.approx(ROLL_START + ROLL_ACCEL * 60)
    assert c.rcs_prop < d["rcs_prop"] - 10 and c.he_c < d["he_c"] - 500
    assert c.he_abd == d["he_abd"]  # only Charlie bleeds: the telemetry settles GNC vs FIDO
    assert c.history["roll_rate"][-1] > c.history["roll_rate"][0]


def test_rcs_physics_is_deterministic_regardless_of_step_slicing():
    a, b = RcsSpacecraft(), RcsSpacecraft()
    a.advance(90)
    for _ in range(180):
        b.advance(0.5)
    assert a.to_dict() == b.to_dict()


def test_roll_redline_at_12_deg_per_s_is_loss_of_signal():
    c = RcsSpacecraft()
    events = c.advance(600)
    assert c.outcome == "los" and c.los_reason == "roll_rate" and "los:roll_rate" in events
    assert c.roll_rate == ROLL_REDLINE and c.master_alarm
    assert "warning:roll_rate" in events and "gimbal lock" in crew.los_line(c.los_reason).text
    assert "12 degrees" in c.debrief()


def test_isolating_manifold_c_freezes_the_roll_but_does_not_null_it():
    c = RcsSpacecraft()
    c.advance(40)
    assert c.isolate_manifold_c() and not c.isolate_manifold_c()
    roll, prop, he = c.roll_rate, c.rcs_prop, c.he_c
    c.advance(120)
    assert (c.roll_rate, c.rcs_prop, c.he_c) == (roll, prop, he)  # vacuum: no damping without the aux bank
    assert c.outcome == "active"


# ------------------------------------------------------------------------- DSKY
@pytest.mark.parametrize(
    "cut_in, isolated, missing",
    [
        (False, False, ["NO FLIGHT CUT-IN", "MANIFOLD C OPEN"]),
        (True, False, ["MANIFOLD C OPEN"]),
        (False, True, ["NO FLIGHT CUT-IN"]),
    ],
)
def test_v37n41_interlocks(cut_in, isolated, missing):
    c = RcsSpacecraft()
    if cut_in:
        c.take_the_loop()
    if isolated:
        c.isolate_manifold_c()
    r = c.execute_code("3741")
    assert not r.ok and r.kind == "interlock" and r.missing == missing and not c.aux_bank
    assert "RCS transfer interlock" in crew.agc_readback(r.to_dict())


def test_v37n41_damps_roll_below_half_a_degree_per_second():
    c = stabilised()
    r = c.execute_code("3741")
    assert r.ok and r.kind == "executed" and c.aux_bank and c.outcome == "active"
    assert "Verb 37, noun 41" in crew.agc_readback(r.to_dict())
    events = c.advance(30)
    assert events == ["recovered:rcs"] and c.outcome == "recovered"
    assert c.roll_rate < ROLL_NULLED and round(c.roll_rate, 2) < ROLL_NULLED
    assert c.outcome_label() == "ATTITUDE RECOVERED · RATES NULLED"
    assert not c.master_alarm and c.to_dict()["rates_nulled"]
    assert c.execute_code("3741").kind == "complete"


def test_each_scenario_accepts_only_its_own_codes():
    rcs, cryo = RcsSpacecraft(), Spacecraft()
    for code in ("2102", "2508", "3742"):
        assert rcs.execute_code(code).kind == "opr_err"
    assert cryo.execute_code("3741").kind == "opr_err"
    assert rcs.opr_errors == 3 and cryo.opr_errors == 1


# ------------------------------------------------------------------ voice intent
@pytest.mark.parametrize(
    "text, intent",
    [
        ("Isolate Manifold C.", "isolate"),
        ("close quad Charlie now", "isolate"),
        ("isolate manifold see", "isolate"),  # speech-to-text homophone
        ("Don't wait, isolate C manifold", "isolate"),
        ("isolez le collecteur C", "isolate"),
        ("don't isolate Charlie", "hold"),
        ("Should we isolate Charlie?", "status"),
        ("shut manifold alpha", "wrong_quad"),
        ("isolate the manifold", "which"),
        ("what do I do?", "recommend"),
    ],
)
def test_rcs_intents(text, intent):
    assert crew.classify_rcs(1, text) == intent


def test_loop_one_answers_to_gnc_only_in_scenario_02():
    assert crew.parse_loop_switch("GNC, FLIGHT. Status.", 2) == (1, "Status.")
    assert crew.parse_loop_switch("GNC, FLIGHT. Status.", 1)[0] == 0
    assert crew.parse_loop_switch("EECOM, status", 2)[0] == 0
    assert crew.parse_loop_switch("EECOM, status", 1)[0] == 1
    assert crew.loops_for(2)[1].callsign == "GNC" and crew.loops_for(1)[1].callsign == "EECOM"


# ------------------------------------------------------------------------ relay
async def test_scenario_02_opens_with_conflicting_gnc_and_fido_reports(ctx):
    s, wire = await open_rcs(ctx)
    rows = [r for r in ctx.store.transcript(s.session_id) if r["kind"] == "agent"]
    assert [(r["speaker"], r["loop"]) for r in rows] == [("GNC", 1), ("FIDO", 2), ("GNC", 1)]
    assert "isolate Manifold C" in rows[0]["text"] and "Do not isolate Charlie" in rows[1]["text"]
    assert "3741" in s.learned and s.view()["loop_info"]["callsign"] == "GNC"
    assert s.view()["dsky"]["prog"] == "00" and s.view()["craft"]["scenario"] == 2
    voices = [f["language"]["voice"] for f in wire.of("config")]
    assert ctx.settings.voice_gnc in voices and ctx.settings.voice_fido in voices


async def test_cutting_fido_off_rolls_back_only_what_was_unheard(ctx):
    s, _ = await open_rcs(ctx)
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "Negative, FLIGHT, FIDO disagrees. My tracking", "durationUntilInterruptMs": 2400})
    gnc, fido, gnc2 = [r for r in ctx.store.transcript(s.session_id) if r["kind"] == "agent"]
    assert not gnc["rolled_back_tail"]  # fully heard before FIDO started
    assert fido["text"].endswith("My tracking") and "Do not isolate" in fido["rolled_back_tail"]
    assert gnc2["text"] == "" and gnc2["rolled_back_tail"].startswith("Charlie's helium")
    assert "3741" in s.learned


async def test_cut_in_counts_only_when_a_voice_order_follows(ctx):
    s, _ = await open_rcs(ctx)
    # A keypad press that interrupts speech is not a voice barge-in.
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "FLIGHT, GNC.", "durationUntilInterruptMs": 300})
    await keys(s, "4")
    await say(s, "GNC, status")
    assert not s.craft.flight_cut_in
    # Speaking without talking over anyone is not one either.
    await say(s, "Status")
    assert not s.craft.flight_cut_in
    await barge_in(s, "GNC.", "Status")
    assert s.craft.flight_cut_in


async def test_voice_isolation_then_dsky_transfer_recovers_attitude(ctx):
    s, wire = await open_rcs(ctx, caller="+15550002222")
    await barge_in(s, "Negative, FLIGHT, FIDO disagrees.", "CAPCOM, FLIGHT. Isolate Manifold C.")
    assert s.craft.flight_cut_in and s.craft.manifold_c_isolated and s.loop == 3
    assert "Manifold C closed" in wire.texts()
    await say(s, "FIDO, confirm your rates")
    assert "vent call was wrong" in wire.texts()
    await keys(s, "4")
    wire.clear()
    await keys(s, "3741#")
    assert s.craft.aux_bank and s.view()["dsky"]["prog"] == "41"
    assert any(f["source"].endswith("dsky_confirm.wav") for f in wire.of("play"))
    assert s.craft.outcome == "active"  # the roll still has to damp out
    wire.clear()
    await advance(s, 30)
    await s._end_task
    assert s.craft.outcome == "recovered" and s.craft.roll_rate < 0.5
    assert "Rates nulled" in wire.texts() and "stars stopped" in wire.texts()
    assert json.loads(wire.of("end")[0]["handoffData"])["reasonCode"] == "recovered"
    assert ctx.store.get_caller("+15550002222")["best_outcome"] == "recovered"


async def test_wrong_manifold_is_refused_and_costs_stress(ctx):
    s, wire = await open_rcs(ctx)
    stress = s.craft.stress
    wire.clear()
    await say(s, "Isolate Manifold A")
    assert "Quad Alpha is healthy" in wire.texts()
    assert not s.craft.manifold_c_isolated and s.craft.stress == stress + 1


async def test_interlock_refusal_through_the_relay(ctx):
    s, wire = await open_rcs(ctx)
    await keys(s, "4")
    wire.clear()
    await keys(s, "3741#")
    assert s.dsky["last"]["missing"] == ["NO FLIGHT CUT-IN", "MANIFOLD C OPEN"]
    assert "RCS transfer interlock" in wire.texts()
    assert any(f["source"].endswith("dsky_reject.wav") for f in wire.of("play"))


async def test_capcom_answers_in_french_about_the_manifold(ctx):
    s, wire = await open_rcs(ctx)
    wire.clear()
    await say(s, "CAPCOM, isolez le collecteur C", lang="fr-FR")
    assert s.craft.manifold_c_isolated and "Collecteur C fermé" in wire.texts()
    assert wire.of("language")[-1]["ttsLanguage"] == "fr-FR"


async def test_redline_ends_the_call_and_next_shift_hears_the_same_signature(ctx):
    s, wire = await open_rcs(ctx, sid="CA-rcs-1", caller="+15550003333")
    wire.clear()
    await advance(s, 400)
    await s._end_task
    assert s.craft.outcome == "los" and "gimbal lock" in wire.texts()
    s.stop()
    _, again = await open_rcs(ctx, sid="CA-rcs-2", caller="+15550003333")
    assert "Same signature as your last shift" in again.texts()
    _, other = await open_session(ctx, sid="CA-cryo-3", caller="+15550003333")
    assert "Same signature" not in other.texts()  # the last loss was not a cryo fault


async def test_reset_and_reconnect_keep_the_scenario(ctx):
    s, _ = await open_rcs(ctx, sid="CA-keep")
    await barge_in(s, "FLIGHT, GNC.", "Isolate Manifold C")
    s.stop()
    again, wire = await open_session(ctx, sid="CA-keep", connectionType="reconnect")  # no scenario parameter
    assert again.craft.scenario == 2 and again.craft.manifold_c_isolated
    assert "GNC. Loop restored" in wire.texts()
    await again.reset()
    await again.wait_idle()
    assert again.craft.scenario == 2 and not again.craft.manifold_c_isolated and not again.craft.flight_cut_in


@pytest.mark.parametrize("scenario, spoken", [("1", "EECOM, status"), ("2", "GNC, status")])
async def test_redline_crossed_during_a_spoken_turn_still_closes_the_mission(ctx, scenario, spoken):
    """The turn's own clock advance can end the mission; it must still say so, record it and hang up."""
    s, wire = await open_session(ctx, sid=f"CA-late-{scenario}", caller=f"+1555000900{scenario}", customParameters={"scenario": scenario})
    if scenario == "1":
        s.craft.o2 = 0.5
    else:
        s.craft.roll_rate = 11.9
    ctx.settings.time_scale = 1.0
    s._last_tick = time.monotonic() - 20
    wire.clear()
    await say(s, spoken)
    await s._end_task
    assert s.craft.outcome == "los" and "Loss of signal" in wire.texts()
    assert wire.of("end") and ctx.store.get_caller(f"+1555000900{scenario}")["last_outcome"] == "los"


# ---------------------------------------------------------------- edge services
def test_twiml_carries_the_scenario_parameter_and_gnc_voice(settings):
    one = ET.fromstring(build_twiml(settings, BASE, "hi", "+1")).find("./Connect/ConversationRelay")
    two = ET.fromstring(build_twiml(settings, BASE, "hi", "+1", 2)).find("./Connect/ConversationRelay")
    params = lambda node: {p.get("name"): p.get("value") for p in node.findall("Parameter")}  # noqa: E731
    assert params(one) == {"callerId": "+1"} and params(two) == {"callerId": "+1", "scenario": "2"}
    assert one.get("voice") == settings.voice_eecom and two.get("voice") == settings.voice_gnc
    assert "Manifold C" in two.get("hints") and "Manifold C" not in one.get("hints")


@pytest.mark.parametrize("path, data", [("/twiml/voice?scenario=2", {}), ("/twiml/voice", {"scenario": "2"})])
def test_signed_twiml_webhook_selects_scenario_02(settings, path, data):
    settings.twilio_validate_signature = True
    form = {"From": "+15550001111", "CallSid": "CA2", **data}
    with TestClient(create_app(settings)) as client:
        sig = compute_signature(AUTH, BASE + path, form)
        r = client.post(path, data=form, headers={"X-Twilio-Signature": sig})
        assert r.status_code == 200
        node = ET.fromstring(r.text).find("./Connect/ConversationRelay")
        assert "tumbling" in node.get("welcomeGreeting")
        assert any(p.get("name") == "scenario" for p in node.findall("Parameter"))


def test_llm_prompt_for_scenario_02_knows_only_v37n41():
    plan = crew.TurnPlan(1, "status", "status?", "en-US", RcsSpacecraft().to_dict())
    prompt = build_system_prompt(plan, rattled=False)
    assert "GNC Sam Ibarra" in prompt and "only 3741 exists" in prompt and "roll 3.0 deg/s" in prompt
    assert "2102" not in prompt


def test_rcs_rescue_over_real_websockets_with_ticker_driven_recovery(settings):
    """End to end on /ws/sim with the live clock: the background ticker finishes the mission."""
    settings.tick_seconds = 0.02
    settings.time_scale = 40.0  # 1 wall second = 40 mission seconds
    with TestClient(create_app(settings)) as client:
        with client.websocket_connect("/ws/sim") as relay, client.websocket_connect("/ws/console/SIM-rcs") as console:
            relay.send_json({"type": "setup", "callSid": "SIM-rcs", "from": "browser:t", "customParameters": {"scenario": "2"}})
            relay.send_json({"type": "interrupt", "utteranceUntilInterrupt": "FLIGHT, GNC.", "durationUntilInterruptMs": 500})
            relay.send_json({"type": "prompt", "voicePrompt": "Isolate Manifold C", "lang": "en-US", "last": True})
            for d in "43741#":
                relay.send_json({"type": "dtmf", "digit": d})
            for _ in range(3000):
                frame = console.receive_json()
                if frame["type"] == "outcome":
                    break
            assert frame["type"] == "outcome" and frame["outcome"] == "recovered"
        record = client.get("/api/sessions/SIM-rcs/debrief").json()
        assert record["grade"] in ("NOMINAL RECOVERY", "MARGINAL") and record["scenario"] == 2
        reset = client.post("/api/sessions/SIM-rcs/reset").json()
        assert reset["craft"]["scenario"] == 2 and reset["craft"]["aux_bank"] is False


@pytest.mark.parametrize("order", [
    "GNC, should we isolate Manifold C", "Isolate Charlie?", "Isolate Manifold A or Manifold C",
    "Can we isolate Manifold C", "Check Manifold C isolation", "Confirm Manifold C is closed",
])
async def test_uncertain_or_mixed_quad_call_does_not_close_charlie(ctx, order):
    s, _ = await open_rcs(ctx)
    await say(s, order)
    assert s.craft.jet_stuck and not s.craft.manifold_c_isolated


async def test_fido_acknowledges_rcs_hold_instead_of_recommending_a_valve_change(ctx):
    s, wire = await open_rcs(ctx)
    wire.clear()
    await say(s, "FIDO, hold off on Manifold C")
    assert s.craft.jet_stuck and "holding off on Manifold C" in wire.texts()


@pytest.mark.parametrize(("loop", "callsign"), [(1, "GNC"), (2, "FIDO")])
async def test_rcs_error_recovery_never_directs_flight_to_the_tei_burn(ctx, loop, callsign):
    s, wire = await open_rcs(ctx)
    await keys(s, str(loop))
    wire.clear()
    await s.handle({"type": "error", "description": "link lost"})
    await s.wait_idle()
    assert callsign in wire.texts() and "3741" in wire.texts()
    assert "3-7-4-2" not in wire.texts() and "EECOM" not in wire.texts()


async def test_recovery_on_a_voice_tick_closes_before_transcript_io(ctx):
    s, wire = await open_rcs(ctx)
    s.craft.take_the_loop()
    s.craft.isolate_manifold_c()
    s.craft.execute_code("3741")
    ctx.settings.time_scale = 1
    s._last_tick -= 15
    wire.clear()
    await say(s, "GNC, status")
    await s._end_task
    assert s.craft.outcome == "recovered" and len(wire.of("end")) == 1
    assert s.history[-2]["speaker"] == "GNC" and s.history[-1]["speaker"] == "HELIOS"
    assert not any(e["kind"] == "caller" for e in s.history)
