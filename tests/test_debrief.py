"""Flight Director debrief: grading, margins, chronological audit, wire stats, REST access."""
from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_app
from server.debrief import build_debrief, grade_mission, since_reset
from server.rcs import RcsSpacecraft
from server.spacecraft import Spacecraft
from test_helios import ctx, keys, open_session, readback, say, settings  # noqa: F401 (fixtures)

FIVE = ["O2 PSI", "BUS B VOLTS", "CABIN TEMP F", "ROLL RATE DEG/S", "RCS PROP %"]


def record(s) -> dict:
    return build_debrief(session_id=s.session_id, transport=s.mode, craft=s.craft, events=s.ctx.store.events(s.session_id), wire=s.wire_stats)


def margins(d: dict) -> dict[str, dict]:
    return {m["label"]: m for m in d["margins"]}


def test_grades_cover_all_four_states():
    c = Spacecraft()
    assert grade_mission(c, 0) == ("IN PROGRESS", [])
    c.execute_code("2102")
    c.execute_code("2508")
    c.rig_scrubber()
    c.capcom_confirm()
    c.execute_code("3742")
    assert grade_mission(c, 0) == ("NOMINAL RECOVERY", [])
    assert grade_mission(c, 2) == ("MARGINAL", ["2 DSKY REJECTS"])
    c.o2 = 12.0
    assert grade_mission(c, 0) == ("MARGINAL", ["O2 RESERVE IN WARNING"])
    lost = RcsSpacecraft()
    lost.advance(600)
    assert grade_mission(lost, 0) == ("ABORT", ["LOSS OF SIGNAL: ROLL RATE REDLINE"])


def test_a_late_rcs_save_is_marginal_because_the_roll_peaked():
    c = RcsSpacecraft()
    c.advance(120)  # 9 deg/s before anyone acts
    c.take_the_loop()
    c.isolate_manifold_c()
    c.execute_code("3741")
    c.advance(60)
    grade, reasons = grade_mission(c, 0)
    assert grade == "MARGINAL" and "ROLL PEAKED AT 9.0 DEG/S" in reasons


async def test_cryo_debrief_audits_the_whole_rescue(ctx):
    s, _ = await open_session(ctx, sid="CA-db1")
    s.craft.advance(20)
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "FLIGHT, EECOM. Master", "durationUntilInterruptMs": 2400})
    await say(s, "EECOM, what do I do")
    await keys(s, "4")
    await keys(s, "2102#")
    await keys(s, "2508#")
    await say(s, "CAPCOM")
    await say(s, "Claire, construis l'adaptateur pour les cartouches.", lang="fr-FR")
    await say(s, "Helios, êtes-vous prêts pour l'allumage TEI?", lang="fr-FR")
    await readback(s)
    await keys(s, "4")
    await keys(s, "3742#")
    await s._end_task
    d = record(s)

    assert d["scenario"] == 1 and d["procedure"] == "EP-4 · SM CRYO FAULT"
    assert d["grade"] == "NOMINAL RECOVERY" and d["outcome"] == "splashdown"
    assert d["met_start"] == "104:12:08" and d["elapsed"] == "00:00:20"
    m = margins(d)
    assert [k for k in m][:5] == FIVE
    assert m["O2 PSI"]["initial"] == 832.0 and m["O2 PSI"]["final"] < 832.0
    assert m["BUS B VOLTS"]["final"] > m["BUS B VOLTS"]["initial"] - 1
    assert m["CABIN TEMP F"]["initial"] == 70.0 and m["CABIN TEMP F"]["final"] < 70.0
    assert [(c["vn"], c["done"]) for c in d["checklist"]] == [("V21 N02", True), ("V25 N08", True), ("V37 N42", True)]
    assert all(c["met"] == "104:12:28" for c in d["checklist"])
    assert [x["vn"] for x in d["dsky"]] == ["V21 N02", "V25 N08", "V37 N42"] and all(x["ok"] for x in d["dsky"])
    assert d["dtmf"] == "4 2102# 2508# 4 3742#" and d["dtmf_keys"] == 17
    assert len(d["barge_ins"]) == 1 and d["barge_ins"][0]["speaker"] == "EECOM" and d["barge_ins"][0]["chars"] > 100
    assert d["barge_ins"][0]["method"] == "voice"
    text = [a["text"] for a in d["audit"]]
    assert text[0] == "MASTER ALARM: CRYO O2 BUS DROP" and text[-1] == "CREW SAFE · SPLASHDOWN NOMINAL"
    order = ["BARGE-IN", "V21 N02", "V25 N08", "LiOH", "GO FOR TEI", "V37 N42"]
    at = [next(i for i, t in enumerate(text) if needle in t) for needle in order]
    assert at == sorted(at)
    w = d["wire"]
    assert w["prompt"] == 5 and w["interrupt"] == 1 and w["dtmf"] == 17 and w["end"] == 1
    seal = d["authorization"]
    assert seal["match_verified"] and seal["via"] == "caller" and seal["mode"] == "single-caller"
    assert all(any(step in t for t in text) for step in ("TWO-PERSON SNAPSHOT", "STEP 1 VOICE READBACK", "STEP 2 DTMF AUTHORIZATION"))
    assert w["in"] == 1 + 5 + 1 + 17 and w["language"] >= 1 and w["play"] > 5 and w["ttft_ms_avg"] is not None
    assert w["chars_rolled_back"] == d["barge_ins"][0]["chars"]


async def test_rcs_debrief_lists_voice_steps_and_v37n41(ctx):
    s, _ = await open_session(ctx, sid="CA-db2", customParameters={"scenario": "2"})
    s.craft.advance(20)
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "Negative, FLIGHT,", "durationUntilInterruptMs": 900})
    await say(s, "Isolate Manifold C")
    await keys(s, "4")
    await keys(s, "9999#")
    await keys(s, "3741#")
    await s._handle_events(s.craft.advance(30))
    await s.wait_idle()
    await s._end_task
    d = record(s)

    assert d["scenario_title"] == "RCS QUAD-C STUCK THRUSTER" and d["grade"] == "MARGINAL"
    assert d["grade_reasons"] == ["1 DSKY REJECT"]
    m = margins(d)
    assert m["ROLL RATE DEG/S"]["initial"] == 3.0 and m["ROLL RATE DEG/S"]["final"] < 0.5
    assert m["RCS PROP %"]["final"] < m["RCS PROP %"]["initial"] == 62.0
    assert m["O2 PSI"]["initial"] == m["O2 PSI"]["final"] == 902.0
    assert "QUAD C HELIUM PSI" in m
    assert [(c["vn"], c["done"]) for c in d["checklist"]] == [("BARGE-IN", True), ("VOICE ORDER", True), ("V37 N41", True)]
    assert [(x["vn"], x["ok"]) for x in d["dsky"]] == [("V99 N99", False), ("V37 N41", True)]
    text = " | ".join(a["text"] for a in d["audit"])
    assert "CUT IN AND TOOK THE LOOP" in text and "MANIFOLD C ISOLATED" in text and "ATTITUDE RECOVERED" in text


async def test_debrief_tells_voice_barge_ins_from_keypad_interrupts(ctx):
    s, _ = await open_session(ctx, sid="CA-db4")
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "FLIGHT, EECOM.", "durationUntilInterruptMs": 500})
    await keys(s, "4")  # the interrupt came from the keypad
    await keys(s, "*")
    await s.handle({"type": "interrupt", "utteranceUntilInterrupt": "EECOM on loop,", "durationUntilInterruptMs": 400})
    await say(s, "Bus B voltage")  # this one was spoken
    d = record(s)
    assert [b["method"] for b in d["barge_ins"]] == ["keypad", "voice"]
    text = " | ".join(a["text"] for a in d["audit"])
    assert "KEYPAD INTERRUPT: EECOM" in text and "VOICE BARGE-IN: EECOM" in text


async def test_debrief_covers_only_the_attempt_since_the_last_reset(ctx):
    s, _ = await open_session(ctx, sid="CA-db3")
    await keys(s, "4")
    await keys(s, "2102#")
    await s.reset()
    await s.wait_idle()
    d = record(s)
    assert d["dsky"] == [] and d["dtmf"] == "" and d["grade"] == "IN PROGRESS"
    assert [a["source"] for a in d["audit"]] == ["MOCR"]
    assert d["wire"]["dtmf"] == 0 and d["summary"].startswith("Crisis still active")
    assert since_reset([{"type": "dsky"}, {"type": "reset"}, {"type": "action"}]) == [{"type": "action"}]


def test_debrief_endpoint_serves_live_and_stored_sessions_and_gates_real_calls(settings):
    settings.console_api_key = "k3y"
    with TestClient(create_app(settings)) as client:
        with client.websocket_connect("/ws/sim") as relay:
            relay.send_json({"type": "setup", "callSid": "SIM-db", "from": "browser:t", "customParameters": {}})
            relay.receive_json()
            live = client.get("/api/sessions/SIM-db/debrief")
            assert live.status_code == 200 and live.json()["transport"] == "sim"
        stored = client.get("/api/sessions/SIM-db/debrief").json()
        assert stored["grade"] == "IN PROGRESS" and stored["wire"]["out"] > 0
        assert client.get("/api/sessions/CA-real/debrief").status_code == 401
        assert client.get("/api/sessions/CA-real/debrief", headers={"X-Console-Api-Key": "k3y"}).status_code == 404


def test_server_record_matches_the_typescript_interface():
    """The console types this record by hand in web/src/lib/debrief.ts; keep the two in step."""
    source = (Path(__file__).resolve().parent.parent / "web/src/lib/debrief.ts").read_text()
    body = source[source.index("export interface Debrief {") : source.index("export async function fetchDebrief")]
    top = set(re.findall(r"^  (\w+):", body, re.M))
    wire = set(re.findall(r"^    (\w+):", body, re.M))
    for craft in (Spacecraft(), RcsSpacecraft()):
        d = build_debrief(session_id="x", transport="sim", craft=craft, events=[], wire={})
        assert set(d) == top
        assert set(d["wire"]) == wire
