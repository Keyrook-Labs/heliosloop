"""Flight Director post-incident debrief, built only from the server's own records.

``build_debrief`` is pure: it takes the spacecraft, the session's audit events
and its wire counters, and returns the record the console renders, prints and
copies. Nothing here is estimated on the client.
"""
from __future__ import annotations

from typing import Any

from .scenarios import SCENARIOS
from .spacecraft import MET_START, SUCCESS_OUTCOMES, Spacecraft, format_met
from .telemetry import empty_latency_summary

# key, teletype label, decimals, telemetry channel that grades it ("" = not graded)
COMMON_MARGINS = (
    ("o2_psi", "O2 PSI", 0, "o2"),
    ("bus_b", "BUS B VOLTS", 1, "bus_b"),
    ("cabin_temp", "CABIN TEMP F", 1, ""),
    ("roll_rate", "ROLL RATE DEG/S", 2, "roll_rate"),
    ("rcs_prop", "RCS PROP %", 1, "rcs_prop"),
)
OWN_MARGINS = {
    1: (("co2", "CABIN CO2 MMHG", 1, "co2"), ("dv_margin", "DELTA-V M/S", 1, "dv_margin")),
    2: (("he_c", "QUAD C HELIUM PSI", 0, "he_c"),),
}
CHANNEL_NAMES = {
    "o2": "O2 RESERVE",
    "bus_b": "MAIN BUS B",
    "co2": "CABIN CO2",
    "dv_margin": "DELTA-V MARGIN",
    "roll_rate": "ROLL RATE",
    "rcs_prop": "RCS PROP",
    "he_c": "QUAD C HELIUM",
    "he_abd": "QUADS A/B/D HELIUM",
}
GRADING_RULE = "NOMINAL: recovered, every margin outside caution, no DSKY rejects. MARGINAL: recovered without all of that. ABORT: loss of signal."
_ACTIONS = {
    "cut_in": ("FLIGHT", "CUT IN AND TOOK THE LOOP"),
    "lioh": ("CAPCOM", "LiOH BYPASS RIGGED BY CREW"),
    "capcom_go": ("CAPCOM", "CREW GO FOR TEI"),
    "manifold_c": ("CREW", "MANIFOLD C ISOLATED, QUAD C JET QUIET"),
}


def keyed_number_positions(keys: list[tuple[str, Any]]) -> set[int]:
    """Which keypresses spell a phone number rather than loop keys or a VERB/NOUN entry.

    ``keys`` holds (digit, comm loop) pairs, the loop being None when unknown. ``#``, ``*``
    and moving on or off the DSKY end a run; switching between voice loops does not, or a
    number keyed there would fall apart. Seven or more digits are a number, except a run
    of loop keys 1-4 pressed off the DSKY.
    """
    hidden: set[int] = set()
    run: list[int] = []

    def close() -> None:
        digits = "".join(keys[i][0] for i in run)
        loop = keys[run[0]][1] if run else None
        if len(digits) >= 7 and (loop == 4 or set(digits) - set("1234") or (loop is None and len(digits) >= 10)):
            hidden.update(run)
        run.clear()

    for i, (digit, loop) in enumerate(keys):
        if run and (digit in ("", "#", "*") or (loop == 4) != (keys[run[0]][1] == 4)):
            close()
        if digit and digit in "0123456789":
            run.append(i)
    close()
    return hidden


def mask_keyed_numbers(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copies of the events with a number keyed on the pad hidden, in the keystrokes and in the DSKY log."""
    pressed = [i for i, e in enumerate(events) if e["type"] == "dtmf"]
    keys = [(str(events[i]["payload"].get("digit", "")), events[i]["payload"].get("loop")) for i in pressed]
    hidden = {pressed[n] for n in keyed_number_positions(keys)}
    out, keyed = [], False
    for i, e in enumerate(events):
        if e["type"] == "dtmf":
            if str(e["payload"].get("digit", "")) in tuple("0123456789"):
                keyed = i in hidden  # the DSKY entries that follow, up to the next digit, are its digits
            if i in hidden:
                e = {**e, "payload": {**e["payload"], "digit": "\u2022"}}
        elif e["type"] == "dsky" and keyed and e["payload"].get("code"):
            e = {**e, "payload": {**e["payload"], "code": "\u2022" * len(str(e["payload"]["code"]))}}
        out.append(e)
    return out


def since_reset(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Only the current attempt: everything after the last mission reset."""
    last = max((i for i, e in enumerate(events) if e["type"] == "reset"), default=-1)
    return events[last + 1 :]


def grade_mission(craft: Spacecraft, dsky_rejects: int) -> tuple[str, list[str]]:
    if craft.outcome == "los":
        return "ABORT", [f"LOSS OF SIGNAL: {CHANNEL_NAMES.get(craft.los_reason, craft.los_reason.upper())} REDLINE"]
    if craft.outcome not in SUCCESS_OUTCOMES:
        return "IN PROGRESS", []
    reasons = [f"{CHANNEL_NAMES[k]} IN {lv.upper()}" for k, lv in craft.levels().items() if lv != "nominal"]
    peak = getattr(craft, "roll_peak", 0.0)
    if peak >= 8.0:
        reasons.append(f"ROLL PEAKED AT {peak:.1f} DEG/S")
    if dsky_rejects:
        reasons.append(f"{dsky_rejects} DSKY REJECT{'S' if dsky_rejects > 1 else ''}")
    return ("MARGINAL" if reasons else "NOMINAL RECOVERY"), reasons


def _vn(code: str) -> str:
    if len(code) == 4 and code.isdigit():
        return f"V{code[:2]} N{code[2:]}"
    return f"'{code}'" if code else "EMPTY"


def _dtmf_string(events: list[dict[str, Any]]) -> tuple[str, int]:
    """Keystrokes as dialled: loop keys stand alone, a DSKY entry stays together up to # or *."""
    groups: list[str] = []
    entry = ""
    count = 0
    for e in events:
        if e["type"] != "dtmf":
            continue
        count += 1
        digit, loop = e["payload"].get("digit", ""), e["payload"].get("loop")
        if loop != 4:
            groups.append(digit)
            continue
        entry += digit
        if digit in "#*":
            groups.append(entry)
            entry = ""
    if entry:
        groups.append(entry)
    return " ".join(groups), count


_BARGE_IN = {"voice": "VOICE BARGE-IN", "keypad": "KEYPAD INTERRUPT", "": "BARGE-IN"}


def _interrupt_methods(events: list[dict[str, Any]]) -> list[str]:
    """For each interrupt, in order: "voice" or "keypad" by the input that followed it, "" if none yet."""
    methods: list[str] = []
    open_cut = False
    for e in events:
        if e["type"] == "interrupt":
            methods.append("")
            open_cut = True
        elif open_cut and e["type"] in ("voice_cut", "dtmf"):
            methods[-1] = "voice" if e["type"] == "voice_cut" else "keypad"
            open_cut = False
    return methods


def _audit_line(event: dict[str, Any], method: str = "") -> tuple[str, str] | None:
    kind, p = event["type"], event["payload"]
    if kind == "interrupt":
        secs = float(p.get("durationUntilInterruptMs", 0)) / 1000
        return "FLIGHT", f"{_BARGE_IN[method]}: {p.get('speaker', 'LOOP')} CUT AT {secs:.1f} S, {p.get('chars', 0)} CHARS UNHEARD"
    if kind == "action":
        if p.get("action") == "wrong_manifold":
            return "GNC", f"STOPPED ISOLATION OF HEALTHY QUAD {p.get('quad', '?')}"
        return _ACTIONS.get(p.get("action", ""))
    if kind == "snapshot":
        return "FIDO", f"TWO-PERSON SNAPSHOT PROPOSED: {p.get('snapshot', '')}"
    if kind == "readback_confirmed":
        return "FLIGHT", f"STEP 1 VOICE READBACK BOUND TO {p.get('snapshot_id', '')} · HASH {p.get('hash', '')}"
    if kind == "revoked":
        return "FLIGHT", "HOLD CALLED: SNAPSHOT AND READBACK VOIDED"
    if kind == "authorization":
        return "CO-PILOT" if p.get("via") == "co-pilot" else "DSKY", f"STEP 2 DTMF AUTHORIZATION MATCHES {p.get('snapshot_id', '')} · SEAL {p.get('seal', '')}"
    if kind == "dsky":
        result = {"executed": "EXECUTED", "already": "ALREADY SET"}.get(p.get("kind", ""), "REJECTED")
        return "DSKY", f"{_vn(str(p.get('code', '')))} PRO, {result}: {p.get('message', '')}"
    if kind == "outcome":
        return "MOCR", str(p.get("label") or p.get("outcome", "")).upper()
    return None


def build_debrief(
    *,
    session_id: str,
    transport: str,
    craft: Spacecraft,
    events: list[dict[str, Any]],
    wire: dict[str, float],
    latency: dict[str, Any] | None = None,
) -> dict[str, Any]:
    scenario = SCENARIOS[craft.scenario]
    events = mask_keyed_numbers(since_reset(events))
    elapsed = max(0, int(craft.met - MET_START))
    dsky = [
        {
            "met": p.get("met", ""),
            "code": str(p.get("code", "")),
            "vn": _vn(str(p.get("code", ""))),
            "ok": bool(p.get("ok")),
            "kind": p.get("kind", ""),
            "message": p.get("message", ""),
        }
        for p in (e["payload"] for e in events if e["type"] == "dsky")
    ]
    methods = _interrupt_methods(events)
    barge_ins = [
        {
            "met": p.get("met", ""),
            "speaker": p.get("speaker", ""),
            "method": method,
            "duration_ms": int(p.get("durationUntilInterruptMs", 0) or 0),
            "chars": int(p.get("chars", len(p.get("tail", "")))),
        }
        for p, method in zip((e["payload"] for e in events if e["type"] == "interrupt"), methods)
    ]
    grade, reasons = grade_mission(craft, sum(1 for d in dsky if not d["ok"]))

    levels = craft.levels()
    final = craft.margins()
    margins = [
        {
            "key": key,
            "label": label,
            "digits": digits,
            "initial": craft.initial.get(key, final[key]),
            "final": final[key],
            "level": levels.get(channel, "nominal"),
        }
        for key, label, digits, channel in (*COMMON_MARGINS, *OWN_MARGINS[craft.scenario])
    ]

    checklist = []
    for step, done_key in zip(craft.ledger(), craft.STEP_KEYS):
        at = craft.completed_at.get(done_key)
        checklist.append(
            {
                "step": step["step"],
                "title": step["title"],
                "code": step["code"],
                "vn": _vn(step["code"]) if step["code"] else step.get("tag", ""),
                "done": step["status"] == "done",
                "met": format_met(at) if at is not None else "",
            }
        )

    audit = [{"met": format_met(MET_START), "source": "MOCR", "text": f"MASTER ALARM: {scenario.title}"}]
    pending = iter(methods)
    for e in events:
        line = _audit_line(e, next(pending) if e["type"] == "interrupt" else "")
        if line:
            audit.append({"met": e["payload"].get("met", ""), "source": line[0], "text": line[1]})

    seal = next((e["payload"] for e in reversed(events) if e["type"] == "authorization"), None)
    keystrokes, key_count = _dtmf_string(events)
    ttft_count = int(wire.get("ttft_count", 0))
    if craft.outcome == "active":
        open_items = ", ".join(c["title"] for c in checklist if not c["done"]) or "rates still damping"
        summary = f"Crisis still active at MET {format_met(craft.met)}. Open: {open_items}."
    else:
        summary = craft.debrief()

    return {
        "mission": "HELIOS-4",
        "session_id": session_id,
        "transport": transport,
        "scenario": craft.scenario,
        "scenario_title": scenario.title,
        "procedure": scenario.procedure,
        "met_start": format_met(MET_START),
        "met": format_met(craft.met),
        "elapsed": f"{elapsed // 3600:02d}:{elapsed % 3600 // 60:02d}:{elapsed % 60:02d}",
        "outcome": craft.outcome,
        "outcome_label": craft.outcome_label(),
        "grade": grade,
        "grade_reasons": reasons,
        "grading_rule": GRADING_RULE,
        "summary": summary,
        "margins": margins,
        "checklist": checklist,
        "audit": audit,
        "dsky": dsky,
        "dtmf": keystrokes,
        "dtmf_keys": key_count,
        "barge_ins": barge_ins,
        "authorization": {k: v for k, v in seal.items() if k != "met"} if seal else None,
        "opr_errors": craft.opr_errors,
        "wire": {
            **{k: int(wire.get(k, 0)) for k in ("in", "out", "prompt", "interrupt", "dtmf", "text", "play", "language", "config", "end")},
            "ttft_ms_avg": round(wire.get("ttft_ms_sum", 0) / ttft_count, 1) if ttft_count else None,
            "chars_rolled_back": sum(b["chars"] for b in barge_ins),
            "latency": latency if isinstance(latency, dict) else empty_latency_summary(),
        },
    }
