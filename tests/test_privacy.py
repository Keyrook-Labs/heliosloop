"""v1.8: caller data on the live console feed and in the JSON export. SID fixtures are built at run time."""
from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.audit import PHONE_REDACTED, mask_caller, redact_text
from server.debrief import mask_keyed_numbers
from test_helios import ctx, keys, open_session, say, settings  # noqa: F401 (fixtures)

HEX = "0123456789abcdef" * 2
CALL_SID = "CA" + HEX[::-1]
ACCOUNT_SID = "AC" + HEX
KEY_SID = "SK" + HEX
CALLER = "+14155550142"
CALLEE = "+18005550199"
SPOKEN = "five five five zero one nine nine"
MASKED_REF = "CA…" + CALL_SID[-4:]
# Everything that would identify the caller or the account if it survived.
LEAKS = (CALL_SID, ACCOUNT_SID, KEY_SID, CALLER, "4155550142", "415-555-0142", CALLEE, "8005550199",
         SPOKEN, "5 5 5 0 1 9 9", "4 1 5 5 5 5 0 1 9 9", "4155550199", "5550199")


class Subscriber:
    def __init__(self) -> None:
        self.frames: list[dict] = []

    async def send_json(self, frame: dict) -> None:
        self.frames.append(json.loads(json.dumps(frame)))

    def text(self) -> str:
        return json.dumps(self.frames, ensure_ascii=False)


def assert_clean(text: str) -> None:
    for leak in LEAKS:
        assert leak not in text, leak


@pytest.mark.parametrize(
    "said",
    [
        SPOKEN,
        "5 5 5 0 1 9 9",
        "4 1 5 5 5 5 0 1 9 9",
        "4155550199",
        "555 0199",
        "(415) 555-0199",
        "+14155550199",
        "five, five, five. zero one nine nine",
        "four one five double five zero one nine nine",
        "five five five oh one niner niner",
        "four fifteen five fifty five oh one ninety nine",
        "Five-Five-Five-Zero-One-Nine-Nine",
        "five five five and zero one nine nine",
        "five five five uh zero one, um, nine nine",
        "555.0199",
        "415 - 555 - 0199",
        "415, 555, 0199",
        "(415) - 555 - 0199",
        "415  555  0199",
        "555 - 0199",
        "555\u200b01\u200d99",
        "5\ufe0f5\u31645\U000e00300\U000e007f1\u200c9\u20609",
        "5\ufe0f\u20e35\ufe0f\u20e35\ufe0f\u20e30199",
        "fi\u200bve fi\ufe0fve fi\u3164ve ze\U000e0061ro one nine nine",
    ],
)
def test_spoken_spaced_and_split_numbers_are_masked(said):
    out = redact_text(f"call me on {said} tonight")
    assert re.fullmatch(r"call me on \(?•••• 0\d{3} tonight|call me on •••• 0\d{3} tonight", out), out


@pytest.mark.parametrize(
    "sid, masked",
    [(CALL_SID, MASKED_REF), (ACCOUNT_SID, "AC••••"), (KEY_SID, "SK••••"), (CALL_SID[:2] + "\u200b" + CALL_SID[2:], MASKED_REF)],
)
def test_twilio_sids_are_masked(sid, masked):
    assert redact_text(sid) == masked


@pytest.mark.parametrize(
    "text",
    [
        "verb twenty one noun zero two", "one two three four five six", "verb 37, noun 42, gimbal 314, 38.4",
        "2026-12-29", "MOCR 1971-1972", "104:12:08", "CALL-1a2b-qhzkwmbtrcxe", "gimbal 314, 38.4 m/s, 3250 psi",
    ],
)
def test_mission_numbers_survive(text):
    assert redact_text(text) == text


def test_caller_ids_on_the_console_keep_two_digits():
    assert mask_caller(CALLER) == "+1 ••• ••• ••42"
    assert mask_caller("+33612345678") == "+•• ••• ••• ••78"
    assert mask_caller("client:flight") == "client:flight"


async def test_live_feed_never_carries_the_callers_number_or_call_sid(ctx):
    """An unauthenticated /ws/console/live subscriber, from setup through a spoken and keyed callback."""
    feed = Subscriber()
    ctx.hub.add("live", feed)
    s, wire = await open_session(ctx, sid=CALL_SID, caller=CALLER, to=CALLEE, accountSid=ACCOUNT_SID,
                                 forwardedFrom=CALLEE, customParameters={"callerId": CALLER})
    for line in (f"EECOM, my callback number is {SPOKEN}", "or 5 5 5 0 1 9 9", "4 1 5 5 5 5 0 1 9 9", f"call {CALLER} on {KEY_SID}"):
        await say(s, line)
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "Copy", "durationUntilInterruptMs": 100})
    await s.handle({"type": "error", "description": f"64101 {CALL_SID} {ACCOUNT_SID} {CALLER}"})
    await keys(s, "4")
    await keys(s, "4155550199#")
    await s.send_snapshot()
    await s.send_state()

    text = feed.text()
    assert_clean(text)
    assert PHONE_REDACTED in text and "+1 ••• ••• ••42" in text and MASKED_REF in text
    ref = s.console_id
    assert ref.startswith(f"CALL-{CALL_SID[-4:]}-") and {f["session_id"] for f in feed.frames} == {ref}
    snap = next(f for f in feed.frames if f["type"] == "snapshot")
    assert snap["session"] == {**snap["session"], "id": ref, "call_sid": MASKED_REF, "caller_id": "+1 ••• ••• ••42"}
    # The keypad log stops showing digits once they stop looking like a VERB/NOUN.
    digits = [f["frame"]["digit"] for f in feed.frames if f["type"] == "wire" and f["frame"].get("type") == "dtmf"]
    assert digits[-5:-1] == ["•", "•", "•", "•"] and "".join(digits).count("5") <= 3
    # The caller's own audio path is untouched: Twilio still gets exactly what the server said.
    assert wire.of("text")


async def test_a_number_streamed_across_tokens_never_reaches_the_feed_in_pieces(ctx):
    feed = Subscriber()
    s, _ = await open_session(ctx, sid=CALL_SID, caller=CALLER)
    ctx.hub.add("live", feed)
    reply = ["Copy, your number is +1 ", "415 555 ", "01", "42. Five ", "five five ", "zero one nine nine. ", "Burn needs 38.4 ", "meters."]
    for token in reply:
        await s.send({"type": "text", "token": token, "last": False, "interruptible": True})
    await s.send({"type": "text", "token": "", "last": True, "interruptible": True})
    shown = "".join(f["frame"]["token"] for f in feed.frames)
    assert shown == f"Copy, your number is {PHONE_REDACTED}. Burn needs 38.4 meters."  # adjacent numbers share a mask
    for frame in feed.frames:
        assert not re.search(r"415|555|0142|five", frame["frame"]["token"], re.I)


async def test_live_socket_and_session_apis_are_masked_and_the_ref_still_works(settings, ctx):
    settings.console_api_key = ""
    with TestClient(create_app(settings)) as client:
        with client.websocket_connect("/ws/relay") as phone:
            phone.send_json({"type": "setup", "callSid": CALL_SID, "from": CALLER, "to": CALLEE, "accountSid": ACCOUNT_SID, "customParameters": {}})
            phone.receive_json()
            phone.send_json({"type": "prompt", "voicePrompt": f"my number is {SPOKEN}", "last": True})
            phone.receive_json()
            with client.websocket_connect("/ws/console/live") as console:
                hello = console.receive_json()
                [view] = hello["sessions"]
                ref = view["session"]["id"]
                assert view["session"]["call_sid"] == MASKED_REF and view["session"]["caller_id"] == "+1 ••• ••• ••42"
                assert_clean(json.dumps(hello))
            with client.websocket_connect(f"/ws/console/{ref}") as one:
                snap = one.receive_json()
                assert snap["type"] == "snapshot" and snap["session_id"] == ref
                assert_clean(json.dumps(snap))
            for path in (f"/api/sessions/{ref}", f"/api/sessions/{ref}/debrief", f"/api/sessions/{CALL_SID}"):
                body = client.get(path).text
                assert_clean(body)
            assert client.get(f"/api/sessions/{ref}/debrief").json()["session_id"] == ref
        assert_clean(client.get(f"/api/sessions/{ref}").text)  # and once the call is over
        assert client.get(f"/api/sessions/{ref}/audit").status_code == 200
        assert client.get("/api/sessions/CALL-none-zzzzzzzzzzzz").status_code == 404


async def test_json_export_masks_spoken_keyed_and_split_numbers(ctx, settings):
    s, _ = await open_session(ctx, sid=CALL_SID, caller=CALLER, to=CALLEE, accountSid=ACCOUNT_SID)
    for line in (f"my callback number is {SPOKEN}", "or 5 5 5 0 1 9 9", "4 1 5 5 5 5 0 1 9 9",
                 "5\ufe0f5\u31645\u200b0\U000e00301\u200d9\u20609", f"{CALL_SID} {ACCOUNT_SID} {KEY_SID}"):
        await say(s, f"EECOM, {line}")
    await say(s, "EECOM, take this down, five five five")  # the caller pauses mid-number
    await say(s, "zero one nine nine")
    await keys(s, "4")
    await keys(s, "4155550199#")
    s.stop()
    with TestClient(create_app(settings)) as client:
        r = client.get(f"/api/sessions/{CALL_SID}/audit")
    assert r.status_code == 200
    assert_clean(r.text)
    assert "five five five" not in r.text and "zero one nine nine" not in r.text
    doc = r.json()
    assert doc["session"]["id"] == MASKED_REF and doc["session"]["caller_id"] == "•••• 0142"
    assert r.headers["content-disposition"].endswith(f'-CA-{CALL_SID[-4:]}.json"')
    pressed = "".join(f["frame"]["digit"] for f in doc["wire"]["frames"] if f["type"] == "dtmf")
    assert pressed == "•" * 11 + "#"  # frames carry no loop number, so the loop key is hidden with the rest
    assert doc["dsky"]["keystrokes"] == "4 " + "•" * 10 + "#"
    assert not any(re.search(r"\d", c["code"]) for c in doc["dsky"]["commands"])  # overflow codes spell the number too


async def test_a_number_keyed_across_loop_switches_is_still_a_number(ctx, settings):
    feed = Subscriber()
    ctx.hub.add("live", feed)
    s, _ = await open_session(ctx, sid=CALL_SID, caller=CALLER)
    await keys(s, "2125550199")  # keys 1-4 hop between voice loops while the rest ride along
    digits = "".join(f["frame"]["digit"] for f in feed.frames if f["type"] == "wire" and f["frame"].get("type") == "dtmf")
    assert digits == "2125" + "•" * 6
    s.stop()
    with TestClient(create_app(settings)) as client:
        doc = client.get(f"/api/sessions/{CALL_SID}/audit").json()
    assert doc["dsky"]["keystrokes"] == " ".join("•" * 10)
    assert "".join(f["frame"]["digit"] for f in doc["wire"]["frames"] if f["type"] == "dtmf") == "•" * 10


async def test_the_missions_own_keys_reach_the_feed_unmasked(ctx):
    feed = Subscriber()
    ctx.hub.add("live", feed)
    s, _ = await open_session(ctx, sid=CALL_SID, caller=CALLER)
    await keys(s, "123")  # loop keys, then the AGC by voice
    await say(s, "AGC")
    await keys(s, "2102#2508#4*")
    digits = "".join(f["frame"]["digit"] for f in feed.frames if f["type"] == "wire" and f["frame"].get("type") == "dtmf")
    assert digits == "1232102#2508#4*" and s.craft.cryo_isolated and s.craft.bus_shed


async def test_only_the_servers_own_keystroke_line_skips_the_phone_patterns(ctx, settings):
    """A frame that merely names a field ``keystrokes`` is redacted like any other."""
    s, _ = await open_session(ctx, sid=CALL_SID, caller=CALLER)
    await s.handle({"type": "error", "keystrokes": "4155550142", "description": "x"})
    for loop_key in "123123123123":
        await keys(s, loop_key)
    s.stop()
    with TestClient(create_app(settings)) as client:
        r = client.get(f"/api/sessions/{CALL_SID}/audit")
    assert_clean(r.text)
    assert r.json()["dsky"]["keystrokes"] == " ".join("123123123123")


async def test_a_returning_callers_memory_reaches_the_feed_masked(ctx):
    """The view of a second call carries the caller's number and the previous CallSid."""
    first, _ = await open_session(ctx, sid="CA" + "1a" * 16, caller=CALLER)
    first.craft.advance(600)
    await first._loss_of_signal()
    first.stop()
    feed = Subscriber()
    ctx.hub.add("live", feed)
    second, _ = await open_session(ctx, sid=CALL_SID, caller=CALLER)
    shown = second.console(second.view())["returning"]
    assert (shown["caller_id"], shown["last_session"]) == ("+1 ••• ••• ••42", "CA…1a1a")
    assert_clean(feed.text())
    assert "1a" * 16 not in feed.text()


def test_keyed_masking_leaves_the_missions_own_keys_alone():
    def events(keys_: str, loop: int) -> list[dict]:
        out = []
        for k in keys_:
            out.append({"type": "dtmf", "payload": {"digit": k, "loop": loop}})
        return out

    def shown(evts: list[dict]) -> str:
        return "".join(e["payload"]["digit"] for e in mask_keyed_numbers(evts))

    assert shown(events("2102#2508#3742#", 4)) == "2102#2508#3742#"
    assert shown(events("123123123", 1)) == "123123123"  # loop keys
    assert shown(events("5550199", 1)) == "•" * 7
    assert shown(events("2143214321", 4)) == "•" * 10


async def test_relay_logs_never_include_raw_session_or_exception_credentials(ctx, caplog):
    s, _ = await open_session(ctx, sid=CALL_SID)
    secret = "AIza" + "synthetic" * 4
    await s.handle({"type": "error", "description": "fault " + secret})
    await s.wait_idle()

    async def fail():
        raise ValueError(secret)

    await s._guard(fail())
    assert s.console_id in caplog.text and "ValueError" in caplog.text
    assert CALL_SID not in caplog.text and secret not in caplog.text


def test_scrub_gemini_partial_hypotheses_and_twilio_session_or_app_ids():
    from server.audit import redact_partial_prompt

    for text in ("AIza" + "partial", "VX" + "ab" * 16, "AP" + "cd" * 16):
        assert text not in redact_partial_prompt("Flight " + text)
    for prefix in ("VX", "AP"):
        assert "abcd" not in redact_text(prefix + "abcd" * 8)


def test_after_webhook_redacts_both_diagnostic_fields(settings, caplog):
    key = "AIza" + "synthetic" * 4
    with TestClient(create_app(settings)) as client:
        result = client.post("/twiml/after", data={"ErrorCode": key, "ErrorMessage": CALL_SID})
    assert "<Hangup/>" in result.text
    assert "conversation relay error" in caplog.text
    assert key not in caplog.text and CALL_SID not in caplog.text
