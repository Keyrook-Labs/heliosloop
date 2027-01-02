"""Two-person control: voice readback and keypad authorization bound to one telemetry snapshot."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.authz import SNAPSHOT_TTL, Snapshot, TwoPerson, is_readback, quoted_snapshot, quotes
from server.spacecraft import Spacecraft
from test_helios import ctx, keys, open_session, readback, say, settings  # noqa: F401 (fixtures)


def ready_craft() -> Spacecraft:
    c = Spacecraft()
    c.advance(42)
    c.execute_code("2102")
    c.execute_code("2508")
    c.rig_scrubber()
    c.capcom_confirm()
    return c


async def ready_session(ctx, sid="CA-two", **setup):
    """Interlocks green: FIDO has just put a snapshot on the loop."""
    s, wire = await open_session(ctx, sid=sid, **setup)
    await keys(s, "4")
    await keys(s, "2102#2508#")
    await say(s, "CAPCOM")
    await say(s, "Claire, rig the scrubber adapter")
    wire.clear()
    await say(s, "Claire, are you go for TEI?")
    return s, wire


async def burn(s):
    await keys(s, "4")
    await keys(s, "3742#")


# ------------------------------------------------------------------- snapshot
def test_a_snapshot_is_immutable_and_its_id_hashes_its_content():
    c = ready_craft()
    a = Snapshot.capture(c, "s1")
    assert a.id.startswith("SNAP-T042-") and a.number == "042" and a.line().startswith(a.id + " · CO2 ")
    with pytest.raises(AttributeError):
        a.co2 = 0.0  # type: ignore[misc]
    assert Snapshot.capture(c, "s1") == a
    c.co2 += 0.1
    assert Snapshot.capture(c, "s1").id != a.id and Snapshot.capture(ready_craft(), "s2").id != a.id


@pytest.mark.parametrize(
    "channel, delta, reason",
    [
        ("co2", 0.6, "CABIN CO2 DRIFTED"),
        ("bus_b", -0.4, "BUS B DRIFTED"),
        ("o2", -1.6, "O2 RESERVE DRIFTED"),
        ("dv_margin", -1.1, "DELTA-V DRIFTED"),
        ("co2", -3.0, ""),  # scrubbing only helps
        ("bus_b", 0.9, ""),
    ],
)
def test_only_unsafe_drift_past_tolerance_voids_a_snapshot(channel, delta, reason):
    c = ready_craft()
    snap = Snapshot.capture(c, "s")
    setattr(c, channel, getattr(c, channel) + delta)
    assert snap.stale_reason(c).startswith(reason) and bool(snap.stale_reason(c)) == bool(reason)


def test_a_snapshot_goes_stale_with_age_and_with_procedure_changes():
    c = ready_craft()
    snap = Snapshot.capture(c, "s")
    c.met += SNAPSHOT_TTL + 1
    assert snap.stale_reason(c) == "OLDER THAN 90 SECONDS"
    other = ready_craft()
    snap = Snapshot.capture(other, "s")
    other.capcom_go = False
    assert snap.stale_reason(other) == "PROCEDURE STATE CHANGED"


@pytest.mark.parametrize(
    "said, number",
    [
        ("confirm TEI burn, snapshot 042", "042"),
        ("Confirm the burn on snapshot zero four two", "042"),
        ("readback TEI, snapshot Tango zero four two", "042"),
        ("copy burn, snapshot forty two", "42"),
        ("authorize burn snap shot number T-042", "042"),
        ("confirm the burn, verb 37 noun 42", ""),  # the noun is not a snapshot number
        ("je confirme l'allumage, instantané zéro quatre deux", "042"),
    ],
)
def test_the_quoted_snapshot_number(said, number):
    assert quoted_snapshot(said) == number


@pytest.mark.parametrize(
    "said, yes",
    [
        ("Confirm TEI burn, snapshot zero four two", True),
        ("Readback: burn verb 37 noun 42, snapshot 042", True),
        ("FIDO, confirm gimbal 314 for the TEI burn.", False),  # a question for FIDO, not a readback
        ("Is the burn on snapshot 042 confirmed?", False),
        ("What's in the snapshot?", False),
    ],
)
def test_what_counts_as_a_readback(said, yes):
    assert is_readback(said) is yes


@pytest.mark.parametrize(
    "quoted, current, same",
    [("042", "042", True), ("42", "042", True), ("0423742", "042", True), ("043", "042", False), ("047", "004", False), ("4", "042", False)],
)
def test_which_numbers_name_a_snapshot(quoted, current, same):
    assert quotes(quoted, current) is same


def test_authorization_is_bound_to_the_snapshot_that_was_read_back():
    c, two = ready_craft(), TwoPerson()
    assert two.refusal(c, "caller") == "NO VOICE READBACK"
    first = two.propose(c, "s")
    assert two.read_back("confirm TEI burn snapshot 043", c, 7) == "WRONG SNAPSHOT NUMBER"
    assert two.read_back("confirm TEI burn", c, 7) == "SNAPSHOT NUMBER NOT QUOTED"
    assert two.read_back(f"confirm TEI burn snapshot {first.number}", c, 7) == ""
    assert two.refusal(c, "caller") == "" and two.readback["turn"] == 7
    assert two.refusal(c, "co-pilot", "SNAP-T001-0000") == "STALE SNAPSHOT"
    two.propose(c, "s")  # a newer snapshot voids the readback
    assert two.refusal(c, "caller") == "NO VOICE READBACK"
    two.read_back(f"confirm TEI burn snapshot {two.snapshot.number}", c, 9)
    c.bus_b -= 1
    assert two.refusal(c, "caller") == "STALE SNAPSHOT, BUS B DRIFTED PAST TOLERANCE"
    c.bus_b += 1
    seal = two.authorize(c, "caller")
    assert seal["snapshot_id"] == two.snapshot.id and seal["readback_hash"] == two.readback["hash"] and seal["match_verified"]
    again = TwoPerson(json.loads(json.dumps(two.to_dict())))  # survives persistence
    assert again.view(c) == two.view(c) and again.view(c)["status"] == "sealed"


# ----------------------------------------------------------------- on the loop
async def test_crew_go_puts_a_snapshot_on_the_loop_for_readback(ctx):
    s, wire = await ready_session(ctx)
    snap = s.authz.snapshot
    assert "Two-person control" in wire.texts() and "Read back: confirm TEI burn, snapshot" in wire.texts()
    assert s.view()["authz"]["status"] == "awaiting_readback" and s.view()["authz"]["snapshot"]["id"] == snap.id
    assert s.view()["authz"]["copilot"] is False
    assert ctx.store.events(s.session_id, "snapshot")[0]["payload"]["snapshot_id"] == snap.id


async def test_the_snapshot_also_arrives_when_a_keypad_code_turns_the_last_interlock_green(ctx):
    s, wire = await open_session(ctx, sid="CA-go-first")
    await say(s, "CAPCOM")
    await say(s, "Claire, rig the scrubber adapter")
    await say(s, "Claire, are you go for TEI?")
    assert s.craft.capcom_go and s.authz.snapshot is None
    await keys(s, "4")
    await keys(s, "2102#")
    assert s.authz.snapshot is None
    wire.clear()
    await keys(s, "2508#")
    assert s.authz.snapshot and "Snapshot Tango" in wire.texts()


async def test_resetting_a_stored_session_clears_the_seal(ctx, settings):
    s, _ = await ready_session(ctx, sid="CA-stored-seal")
    await readback(s)
    await burn(s)
    await s._end_task
    s.stop()
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/sessions/CA-stored-seal/reset").status_code == 200
        assert client.get("/api/sessions/CA-stored-seal/debrief").json()["authorization"] is None
    assert ctx.store.load_session("CA-stored-seal")["state"]["authz"] == {}


async def test_after_a_refusal_the_readback_is_heard_on_the_agc_loop(ctx):
    s, wire = await ready_session(ctx)
    await burn(s)
    assert s.loop == 4 and not s.craft.tei_executed
    wire.clear()
    await say(s, f"confirm TEI burn, snapshot {s.authz.snapshot.number}")
    assert s.authz.readback and "Readback matches" in wire.texts() and "press 4 for the AGC" in wire.texts()
    await keys(s, "3742#")
    assert s.craft.tei_executed


async def test_the_readback_is_stamped_with_its_snapshot_and_voice_turn(ctx):
    s, _ = await ready_session(ctx)
    await readback(s)
    [event] = ctx.store.events(s.session_id, "readback_confirmed")
    spoken = [r for r in ctx.store.transcript(s.session_id) if r["kind"] == "caller"][-1]
    assert event["payload"]["snapshot_id"] == s.authz.snapshot.id and event["payload"]["turn"] == spoken["id"]
    assert "snapshot" in spoken["text"]


async def test_the_burn_is_refused_without_a_readback(ctx):
    s, wire = await ready_session(ctx)
    wire.clear()
    await burn(s)
    assert not s.craft.tei_executed and s.craft.outcome == "active"
    assert s.dsky["last"]["message"] == "PROG ALARM · TWO-PERSON: NO VOICE READBACK"
    assert "Two-person control. No voice readback." in wire.texts() and "Quote the snapshot" in wire.texts()
    assert any(f["source"].endswith("dsky_reject.wav") for f in wire.of("play"))


async def test_readback_then_keypad_seals_and_flies_the_burn(ctx):
    s, wire = await ready_session(ctx)
    await readback(s)
    assert "Readback matches Tango" in wire.texts() and s.view()["authz"]["status"] == "awaiting_dtmf"
    wire.clear()
    await burn(s)
    await s._end_task
    seal = s.view()["authz"]["seal"]
    assert s.craft.outcome == "splashdown" and seal["snapshot_id"] == s.authz.snapshot.id and seal["via"] == "caller"
    assert "Two-person seal verified" in wire.texts()
    [logged] = ctx.store.events(s.session_id, "authorization")
    assert logged["payload"]["seal"] == seal["seal"]


async def test_asking_fido_again_keeps_a_good_readback(ctx):
    s, wire = await ready_session(ctx)
    await readback(s)
    bound = s.authz.snapshot.id
    wire.clear()
    await say(s, "FIDO, confirm gimbal 314 for the TEI burn.")
    assert s.authz.snapshot.id == bound and s.authz.readback and "Readback matches" in wire.texts()


async def test_drift_before_the_keypad_rejects_the_stale_snapshot_and_asks_again(ctx):
    s, wire = await ready_session(ctx)
    await readback(s)
    first = s.authz.snapshot.id
    s.craft.bus_b -= 0.5
    wire.clear()
    await burn(s)
    assert not s.craft.tei_executed
    assert s.dsky["last"]["missing"] == ["STALE SNAPSHOT, BUS B DRIFTED PAST TOLERANCE"]
    assert "Stale snapshot" in wire.texts() and "Snapshot Tango" in wire.texts()
    assert s.authz.snapshot.id != first and s.authz.readback is None
    await readback(s)
    await burn(s)
    assert s.craft.tei_executed


async def test_a_stale_readback_gets_a_fresh_snapshot(ctx):
    s, wire = await ready_session(ctx)
    first = s.authz.snapshot
    s.craft.met += 120
    wire.clear()
    await say(s, f"confirm TEI burn, snapshot {first.number}")
    assert s.authz.readback is None and s.authz.snapshot.id != first.id and "Snapshot Tango" in wire.texts()


async def test_a_hold_voids_the_readback(ctx):
    s, _ = await ready_session(ctx)
    await readback(s)
    await say(s, "Cancel the burn")
    assert s.authz.snapshot is None and s.authz.readback is None
    await burn(s)
    assert not s.craft.tei_executed and ctx.store.events(s.session_id, "revoked")


async def test_a_spoken_hold_on_the_agc_loop_still_voids_the_readback(ctx):
    s, wire = await ready_session(ctx)
    await readback(s)
    await keys(s, "4")
    wire.clear()
    await say(s, "Cancel the burn")
    assert "holding off on the TEI burn" in wire.texts() and s.authz.readback is None
    await keys(s, "3742#")
    assert not s.craft.tei_executed


async def test_final_hold_beats_pro_already_queued_on_the_socket(ctx):
    s, _ = await ready_session(ctx)
    await readback(s)
    await keys(s, "43742")
    hold = {"type": "prompt", "voicePrompt": "Cancel the burn"}
    await s.handle({**hold, "last": False})
    assert s.authz.readback  # a partial hypothesis cannot revoke
    await s.handle({**hold, "last": True})
    await s.handle({"type": "dtmf", "digit": "#"})  # no yield for the spoken reply
    await s.wait_idle()
    assert not s.craft.tei_executed
    assert s.dsky["last"]["missing"] == ["NO VOICE READBACK"]
    assert len(ctx.store.events(s.session_id, "revoked")) == 1


async def test_hold_is_durable_before_console_io_or_copilot_authorization(ctx):
    s, _ = await ready_session(ctx)
    await s.require_second_authorizer()
    await readback(s)
    snapshot_id = s.authz.snapshot.id
    refusals = []

    async def during_broadcast(frame):
        if frame["type"] == "wire" and frame["dir"] == "in":
            assert ctx.store.load_session(s.session_id)["state"]["authz"]["readback"] is None
            refusals.append(await s.authorize_copilot("3742#", snapshot_id))

    s.broadcast = during_broadcast
    await say(s, "FIDO, abort the burn")
    assert refusals == ["NO VOICE READBACK"]
    assert not s.craft.tei_executed


async def test_a_negated_readback_is_a_hold(ctx):
    s, wire = await ready_session(ctx)
    wire.clear()
    await say(s, f"Do not confirm the TEI burn, snapshot {s.authz.snapshot.number}")
    assert s.authz.readback is None and "state unchanged" in wire.texts()


async def test_the_snapshot_and_seal_survive_a_reconnect_and_reset_clears_them(ctx):
    s, _ = await ready_session(ctx, sid="CA-keep-two")
    await readback(s)
    before = s.view()["authz"]
    s.stop()
    again, _ = await open_session(ctx, sid="CA-keep-two", connectionType="reconnect")
    assert again.view()["authz"] == before
    await again.reset()
    await again.wait_idle()
    assert again.view()["authz"]["status"] == "idle" and not again.authz.second_required


# ------------------------------------------------------------ second authorizer
async def test_two_person_mode_refuses_the_callers_own_keypad(ctx):
    s, wire = await ready_session(ctx)
    token = await s.require_second_authorizer()
    assert token and token not in json.dumps(s.view())
    await readback(s)
    assert "Second authorizer, key verb 37" in wire.texts()
    await burn(s)
    assert not s.craft.tei_executed and s.dsky["last"]["missing"] == ["SECOND AUTHORIZER REQUIRED"]
    assert s.authz.readback  # the readback stays good for the co-pilot


async def test_the_co_pilot_authorizes_the_snapshot_that_was_read_back(ctx):
    s, wire = await ready_session(ctx)
    await s.require_second_authorizer()
    snapshot_id = s.authz.snapshot.id
    assert await s.authorize_copilot("3742#", snapshot_id) == "NO VOICE READBACK"
    await s.wait_idle()
    await readback(s)
    assert await s.authorize_copilot("3742", snapshot_id) == "KEY 3742 THEN PRO (#)"
    assert await s.authorize_copilot("3742#", "SNAP-T000-0000") == "STALE SNAPSHOT"
    await s.wait_idle()
    assert s.authz.snapshot.id == snapshot_id and s.authz.readback  # stale pad did not reset this attempt
    wire.clear()
    assert await s.authorize_copilot("3742#", s.authz.snapshot.id) == ""
    await s.wait_idle()
    await s._end_task
    seal = s.authz.seal
    assert s.craft.outcome == "splashdown" and seal["via"] == "co-pilot" and seal["mode"] == "two-person"
    assert wire.of("end")
    assert await s.authorize_copilot("3742#", snapshot_id) == "NO BURN TO AUTHORIZE"


def test_the_console_is_told_when_the_caller_hangs_up(settings):
    with TestClient(create_app(settings)) as client:
        with client.websocket_connect("/ws/console/live") as console:
            assert console.receive_json()["sessions"] == []
            with client.websocket_connect("/ws/relay") as phone:
                phone.send_json({"type": "setup", "callSid": "CA-bye", "from": "+15550001111", "customParameters": {}})
                phone.receive_json()
            console.send_text("ping")  # answered after anything already queued, so the loop below cannot hang
            frames = []
            while len(frames) < 500 and (not frames or frames[-1].get("type") not in ("hangup", "pong")):
                text = console.receive_text()
                frames.append({"type": "pong"} if text == "pong" else json.loads(text))
            assert frames[-1]["type"] == "hangup" and frames[-1]["session_id"].startswith("CALL-")


def test_co_pilot_link_over_http_and_websockets(settings):
    with TestClient(create_app(settings)) as client:
        with client.websocket_connect("/ws/sim") as relay:
            relay.send_json({"type": "setup", "callSid": "SIM-copilot", "from": "browser:t", "customParameters": {}})
            relay.receive_json()
            assert client.get("/api/copilot/not-a-token").status_code == 404
            link = client.post("/api/sessions/SIM-copilot/copilot").json()
            assert link["path"] == f"/#copilot={link['token']}"
            view = client.get(f"/api/copilot/{link['token']}").json()
            assert view["session"] == "SIM-copilot" and view["authz"]["mode"] == "two-person" and not view["ready"]
            early = client.post(f"/api/copilot/{link['token']}/authorize", json={"digits": "3742#", "snapshot_id": "x"})
            assert early.status_code == 409 and early.json()["error"] == "INTERLOCKS NOT GREEN"
            assert client.post(f"/api/copilot/{link['token']}/authorize", content=b"[1]").status_code == 409
        assert client.get(f"/api/copilot/{link['token']}").status_code == 404  # the call is over


@pytest.mark.parametrize("key, sent, status", [("", None, 403), ("k3y", None, 401), ("k3y", "nope", 401), ("k3y", "k3y", 200)])
def test_live_calls_need_the_console_key_to_mint_a_co_pilot_link(settings, key, sent, status):
    settings.console_api_key = key
    with TestClient(create_app(settings)) as client:
        with client.websocket_connect("/ws/relay") as phone:
            phone.send_json({"type": "setup", "callSid": "CA-live-two", "from": "+15550001111", "customParameters": {}})
            phone.receive_json()
            r = client.post("/api/sessions/CA-live-two/copilot", headers={"X-Console-Api-Key": sent} if sent else {})
            assert r.status_code == status


@pytest.mark.parametrize(("words", "number"), [
    ("one four one", "141"), ("nineteen", "19"), ("zero twenty-one", "021"),
    ("fourteen", "14"), ("one hundred five", ""), ("042 or snapshot 043", ""),
])
def test_readback_uses_whole_number_words_and_one_unambiguous_quote(words, number):
    assert quoted_snapshot("confirm TEI burn snapshot " + words) == number


@pytest.mark.parametrize("suffix", ["99", "3741", "37420"])
def test_extra_digits_are_not_a_snapshot_match(suffix):
    assert not quotes("042" + suffix, "042")


async def test_question_on_already_selected_fido_loop_is_not_a_readback(ctx):
    s, _ = await ready_session(ctx)
    await keys(s, "2")
    await say(s, f"FIDO, can you confirm the burn on snapshot {s.authz.snapshot.number}")
    assert not s.authz.readback
    await say(s, f"Confirm TEI burn snapshot {s.authz.snapshot.number}?")
    assert not s.authz.readback


@pytest.mark.parametrize("order", [
    "Cancel 3742", "Cancel my readback", "Abort, abort!", "Hold, confirm TEI burn snapshot 000",
])
async def test_short_or_repeated_cancel_is_synchronous_before_pro(ctx, order):
    s, _ = await ready_session(ctx)
    await readback(s)
    await keys(s, "43742")
    await s.handle({"type": "prompt", "voicePrompt": order, "last": True})
    assert s.authz.readback is None and s.authz.snapshot is None
    await s.handle({"type": "dtmf", "digit": "#"})
    await s.wait_idle()
    assert not s.craft.tei_executed and not ctx.store.events(s.session_id, "authorization")


async def test_retired_authorizer_cannot_commit_on_a_disconnected_session(ctx):
    s, _ = await ready_session(ctx)
    await readback(s)
    snapshot_id = s.authz.snapshot.id
    assert await s.authorize_copilot("3742#", snapshot_id) == "NO BURN TO AUTHORIZE"
    await s.require_second_authorizer()
    s.stop()
    assert await s.authorize_copilot("3742#", snapshot_id) == "NO BURN TO AUTHORIZE"
    assert not s.craft.tei_executed


def test_pad_token_is_a_fragment_and_header_and_expires_on_reset(settings):
    with TestClient(create_app(settings)) as client, client.websocket_connect("/ws/sim") as relay:
        relay.send_json({"type": "setup", "callSid": "SIM-pad"})
        relay.receive_json()
        endpoint = "/api/sessions/SIM-pad/copilot"
        minted = client.post(endpoint)
        assert minted.headers["cache-control"] == "no-store"
        link = minted.json()
        assert link["url"] == settings.public_base_url + "/#copilot=" + link["token"]
        headers = {"x-copilot-token": link["token"]}
        assert client.get("/api/copilot").status_code == 404
        assert client.get("/api/copilot", headers=headers).json()["session"] == "SIM-pad"
        assert client.post("/api/copilot/authorize", headers=headers, json={}).status_code == 409
        assert client.post("/api/sessions/SIM-pad/reset").is_success
        assert client.post(endpoint).json()["token"] != link["token"]
        assert client.get("/api/copilot", headers=headers).status_code == 404
        assert client.post("/api/copilot/authorize", headers=headers, json={}).status_code == 404


async def test_link_is_validated_after_an_in_flight_authorization_body(settings):
    from fastapi import HTTPException

    app = create_app(settings)
    async with app.router.lifespan_context(app):
        s, _ = await ready_session(app.state.ctx)
        token = await s.require_second_authorizer()
        await readback(s)
        old_snapshot = s.authz.snapshot.id

        class DelayedRequest:
            headers = {"x-copilot-token": token}
            client = None

            async def json(self):
                await s.reset()
                await s.require_second_authorizer()
                return {"digits": "3742#", "snapshot_id": old_snapshot}

        authorize = next(r.endpoint for r in app.routes if r.path == "/api/copilot/authorize")
        with pytest.raises(HTTPException) as ex:
            await authorize(DelayedRequest())
        assert ex.value.status_code == 404
        assert not s.craft.tei_executed
