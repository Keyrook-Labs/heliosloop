"""A terminal outcome is on record and the call is hung up, whatever FLIGHT does over the sign-off."""
from __future__ import annotations

import asyncio
import json

import pytest

from server import crew
from server.relay import FlightLoopSession
from test_helios import BASE, Wire, ctx, keys, open_session, readback, say, settings  # noqa: F401 (fixtures)


class HeldWire(Wire):
    """Stops the stream on the first token containing ``hold``, as if Twilio were still playing it."""

    def __init__(self) -> None:
        super().__init__()
        self.hold = ""
        self.mid = asyncio.Event()

    async def __call__(self, frame: dict) -> None:
        await super().__call__(frame)
        if self.hold and self.hold in str(frame.get("token", "")):
            self.hold = ""
            self.mid.set()
            await asyncio.Event().wait()  # only a cancel gets past this


async def open_held(ctx, sid: str, **setup) -> tuple[FlightLoopSession, HeldWire]:
    wire = HeldWire()
    s = FlightLoopSession(ctx, wire, BASE, transport="relay")
    await s.handle({"type": "setup", "callSid": sid, "from": "+15550001111", "customParameters": {}, **setup})
    await s.wait_idle()
    return s, wire


async def ready_to_burn(s: FlightLoopSession) -> None:
    await keys(s, "4")
    await keys(s, "2102#2508#")
    await say(s, "CAPCOM")
    await say(s, "Claire, rig the scrubber adapter")
    await say(s, "Claire, are you go for TEI?")
    await readback(s)
    await keys(s, "4")


async def press_until_speaking(s: FlightLoopSession, wire: HeldWire, sequence: str, hold: str) -> None:
    wire.hold = hold
    wire.clear()
    for digit in sequence:
        await s.handle({"type": "dtmf", "digit": digit})
    await asyncio.wait_for(wire.mid.wait(), 2)


def assert_recorded_and_hung_up(ctx, s: FlightLoopSession, wire: Wire, outcome: str) -> None:
    [event] = ctx.store.events(s.session_id, "outcome")
    assert event["payload"]["outcome"] == outcome
    assert ctx.store.get_caller("+15550001111")["last_outcome"] == outcome
    assert ctx.store.load_session(s.session_id)["outcome"] == outcome
    [end] = wire.of("end")
    assert json.loads(end["handoffData"])["reasonCode"] == outcome
    assert s.ended and wire.frames[-1]["type"] == "end"


async def test_barge_in_on_the_readback_after_3742_still_records_and_hangs_up(ctx):
    ctx.settings.end_delay_scale = 1.0  # a real call: `end` would wait about 15 s for the sign-off
    s, wire = await open_held(ctx, "CA-bargein")
    await ready_to_burn(s)
    await press_until_speaking(s, wire, "3742#", "AGC.")
    # Mid-readback: the outcome is already on record, the call still up.
    assert [e["payload"]["outcome"] for e in ctx.store.events(s.session_id, "outcome")] == ["splashdown"]
    assert not wire.of("end")

    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "AGC. Verb 37", "durationUntilInterruptMs": 700})
    await asyncio.wait_for(s._end_task, 2)  # at once, not after the playback delay

    assert_recorded_and_hung_up(ctx, s, wire, "splashdown")
    assert "splashdown" not in wire.texts()  # the rest of the sign-off was cut
    cut = ctx.store.events(s.session_id, "interrupt")[-1]["payload"]
    assert cut["speaker"] == "AGC" and cut["spoken"] == "AGC. Verb 37," and cut["tail"].startswith("noun")  # only the first chunk had gone out


async def test_a_prompt_over_the_readback_neither_cancels_the_sign_off_nor_the_end_frame(ctx):
    s, wire = await open_session(ctx, sid="CA-talkover")
    await ready_to_burn(s)
    wire.clear()
    await keys(s, "3742")
    await s.handle({"type": "dtmf", "digit": "#"})
    await s.handle({"type": "prompt", "voicePrompt": "Houston is go, great work", "last": True})
    await s.handle({"type": "dtmf", "digit": "1"})
    await s.wait_idle()
    await s._end_task
    assert_recorded_and_hung_up(ctx, s, wire, "splashdown")
    assert crew.splashdown_line(s.claire_lang).text in wire.texts() and "Loop closed" not in wire.texts()


async def test_barge_in_on_the_scenario_02_recovery_still_hangs_up(ctx):
    ctx.settings.end_delay_scale = 1.0
    s, wire = await open_held(ctx, "CA-rcs-cut", customParameters={"scenario": "2"})
    s.craft.take_the_loop()
    s.craft.isolate_manifold_c()
    await keys(s, "4")
    await keys(s, "3741#")
    wire.hold, _ = "FLIGHT, GNC.", wire.clear()
    await s._handle_events(s.craft.advance(30))
    await asyncio.wait_for(wire.mid.wait(), 2)
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "FLIGHT, GNC.", "durationUntilInterruptMs": 400})
    await asyncio.wait_for(s._end_task, 2)
    assert_recorded_and_hung_up(ctx, s, wire, "recovered")


async def test_barge_in_on_loss_of_signal_still_hangs_up(ctx):
    ctx.settings.end_delay_scale = 1.0
    s, wire = await open_held(ctx, "CA-los-cut")
    wire.hold, _ = "EECOM.", wire.clear()
    await s._handle_events(s.craft.advance(600))
    await asyncio.wait_for(wire.mid.wait(), 2)
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "EECOM.", "durationUntilInterruptMs": 300})
    await asyncio.wait_for(s._end_task, 2)
    assert_recorded_and_hung_up(ctx, s, wire, "los")


async def test_outcome_is_recorded_even_if_the_call_drops_and_a_reconnect_hangs_up(ctx):
    s, wire = await open_session(ctx, sid="CA-drop")
    await ready_to_burn(s)
    wire.clear()
    await keys(s, "3742")
    await s.handle({"type": "dtmf", "digit": "#"})
    s.stop()  # the socket closed before a single token went out
    assert [e["payload"]["outcome"] for e in ctx.store.events("CA-drop", "outcome")] == ["splashdown"]

    again, after = await open_session(ctx, sid="CA-drop", connectionType="reconnect")
    await again._end_task
    assert after.of("end") and "Loop closed" in after.texts()
    assert len(ctx.store.events("CA-drop", "outcome")) == 1


async def test_reconnect_restores_the_latest_tick_before_the_next_periodic_save(ctx):
    old, _ = await open_session(ctx)
    old.craft.advance(3)
    current, _ = await open_session(ctx, connectionType="reconnect")
    assert current.craft.met == old.craft.met
    assert current.craft.o2 == old.craft.o2


async def test_old_socket_cannot_overwrite_a_reconnected_mission(ctx):
    old, wire = await open_session(ctx)
    current, _ = await open_session(ctx, connectionType="reconnect")
    await keys(current, "42102#")
    wire.clear()
    await say(old, "EECOM, status")
    old.stop()  # old run_relay finally runs after the replacement has flown a command
    assert ctx.sessions[current.session_id] is current
    assert ctx.store.load_session(current.session_id)["state"]["craft"]["cryo_isolated"]
    assert not wire.frames


async def test_reconnect_during_pro_cannot_execute_on_the_retired_socket(ctx):
    old, _ = await open_session(ctx)
    await ready_to_burn(old)
    await keys(old, "3742")
    paused, resume = asyncio.Event(), asyncio.Event()

    async def slow_console():
        paused.set()
        await resume.wait()

    old.send_state = slow_console
    pro = asyncio.create_task(old.handle({"type": "dtmf", "digit": "#"}))
    await asyncio.wait_for(paused.wait(), 2)
    current, _ = await open_session(ctx, connectionType="reconnect")
    resume.set()
    await pro
    assert not ctx.store.events(current.session_id, "authorization")
    assert not ctx.store.events(current.session_id, "outcome")
    assert current.craft.outcome == "active"


async def test_second_setup_cannot_rebind_the_same_socket(ctx):
    s, _ = await open_session(ctx)
    sid = s.session_id
    await s.handle({"type": "setup", "callSid": "CA-other"})
    assert s.session_id == sid and ctx.sessions == {sid: s}
    assert ctx.store.load_session("CA-other") is None


async def test_late_frames_after_end_cannot_rewrite_the_sign_off_or_audit(ctx):
    s, wire = await open_session(ctx)
    await s._handle_events(s.craft.advance(600))
    await s._end_task
    transcript = ctx.store.transcript(s.session_id)
    last_wire = ctx.store.last_wire_id(s.session_id)
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": ""})
    await say(s, "Flight, say again")
    await s.handle({"type": "dtmf", "digit": "4"})
    assert ctx.store.transcript(s.session_id) == transcript
    assert ctx.store.last_wire_id(s.session_id) == last_wire
    assert_recorded_and_hung_up(ctx, s, wire, "los")


async def test_reset_clears_the_hang_up_so_the_next_attempt_can_close_again(ctx):
    s, wire = await open_session(ctx, sid="CA-again")
    for _ in range(2):
        await ready_to_burn(s)
        wire.clear()
        await keys(s, "3742#")
        await s._end_task
        assert wire.of("end")
        await s.reset()
        await s.wait_idle()
    assert len(ctx.store.events("CA-again", "outcome")) == 2


@pytest.mark.parametrize("heard", ["", "Allumage terminé nous", "something Twilio spelled differently"])
async def test_an_interrupt_after_the_words_were_sent_cuts_the_wait_short(ctx, heard):
    """Twilio plays audio well after the tokens arrive: a late barge-in still hangs up at once."""
    ctx.settings.end_delay_scale = 1.0
    s, wire = await open_session(ctx, sid=f"CA-late-{len(heard)}")
    await ready_to_burn(s)
    await keys(s, "3742#")
    assert not wire.of("end")
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": heard, "durationUntilInterruptMs": 5000})
    await asyncio.wait_for(s._end_task, 2)
    assert wire.of("end")


async def test_a_late_interrupt_that_quotes_older_speech_does_not_cut_the_sign_off(ctx):
    ctx.settings.end_delay_scale = 1.0
    s, wire = await open_session(ctx, sid="CA-older")
    await ready_to_burn(s)
    await keys(s, "3742#")
    before = ctx.store.transcript(s.session_id)
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "FLIGHT, EECOM. Master alarm.", "durationUntilInterruptMs": 900})
    await asyncio.sleep(0.05)
    assert not wire.of("end") and not s._end_task.done()
    assert ctx.store.transcript(s.session_id) == before


async def speaker(s, value):
    await s.handle({"type": "info", "name": "agentSpeaking", "value": value})


async def test_late_playback_can_outlast_estimate_and_span_two_segments(ctx):
    ctx.settings.end_delay_scale = 0.01
    s, wire = await open_session(ctx)
    await s._handle_events(s.craft.advance(600))
    await s.wait_idle()
    await asyncio.sleep(0)
    await speaker(s, "on")
    await asyncio.sleep(0.2)  # beyond even the 16s capped estimate, scaled down
    assert not wire.of("end")
    await speaker(s, "off")
    await asyncio.sleep(0.02)
    await speaker(s, "on")
    await asyncio.sleep(0.18)
    assert not wire.of("end")
    await speaker(s, "off")
    await asyncio.wait_for(s._end_task, 1)
    assert_recorded_and_hung_up(ctx, s, wire, "los")


async def test_late_playback_off_shortens_the_estimate_without_repeating_the_debrief(ctx):
    ctx.settings.end_delay_scale = 1
    s, wire = await open_session(ctx)
    await s._handle_events(s.craft.advance(600))
    await s.wait_idle()
    await asyncio.sleep(0)
    await speaker(s, "on")
    await say(s, "Roger, Houston")
    assert "Loop closed" not in wire.texts()
    await speaker(s, "off")
    await asyncio.wait_for(s._end_task, 1)
    assert_recorded_and_hung_up(ctx, s, wire, "los")


async def test_missing_playback_off_has_a_bounded_fallback(ctx):
    s, wire = await open_session(ctx)
    s._speaker_end_grace_sec = 0.05
    await speaker(s, "on")
    await s._handle_events(s.craft.advance(600))
    await asyncio.wait_for(s._end_task, 1)
    assert_recorded_and_hung_up(ctx, s, wire, "los")


@pytest.mark.parametrize("reset", [True, False], ids=["reset", "disconnect"])
async def test_retiring_a_closing_attempt_leaves_no_waiters_or_stray_end(ctx, reset):
    ctx.settings.end_delay_scale = 1
    s, wire = await open_session(ctx)
    await speaker(s, "on")
    before = asyncio.all_tasks()
    await s._handle_events(s.craft.advance(600))
    await s.wait_idle()
    await asyncio.sleep(0)
    closing = s._end_task
    assert closing and not closing.done()
    if reset:
        await s.reset()
        await s.wait_idle()
        assert s.craft.outcome == "active" and not s.ended
    else:
        s.stop()
        await asyncio.gather(closing, return_exceptions=True)
    assert closing.done() and not wire.of("end")
    assert not (asyncio.all_tasks() - before)


async def test_reset_cancels_blocked_signoff_before_clearing_partial(ctx):
    s, wire = await open_held(ctx, "CA-reset-signoff")
    await s.handle({"type": "prompt", "last": False, "voicePrompt": "Flight"})
    wire.hold = "EECOM."
    await s._handle_events(s.craft.advance(600))
    await asyncio.wait_for(wire.mid.wait(), 1)
    closing = s._closing

    async def check_order(frame):
        if frame["type"] == "partial_prompt":
            assert closing.done() and s._end_task.done()

    s.broadcast = check_order
    await s.reset()
    await s.wait_idle()
    assert not wire.of("end") and not s._partial_active
    await s._handle_events(s.craft.advance(600))
    await s._end_task
    assert len(wire.of("end")) == 1


async def test_pro_in_flight_cannot_execute_on_the_reset_attempt(ctx):
    s, _ = await open_session(ctx)
    await keys(s, "42102")
    paused, resume = asyncio.Event(), asyncio.Event()
    original = s.send_state

    async def slow_console():
        paused.set()
        await resume.wait()

    s.send_state = slow_console
    pro = asyncio.create_task(s.handle({"type": "dtmf", "digit": "#"}))
    await asyncio.wait_for(paused.wait(), 1)
    s.send_state = original
    await s.reset()
    resume.set()
    await pro
    await s.wait_idle()
    assert not s.craft.cryo_isolated and s.dsky["last"] is None
