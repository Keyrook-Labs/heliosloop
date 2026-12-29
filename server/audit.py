"""Redacted mission wire log and telemetry audit: the ``heliosloop.audit/v1`` export.

Redaction happens here, before anything leaves the server. Phone numbers keep
their last four digits; ``accountSid``, Twilio SIDs and tokens, LLM keys and the
server's own configured secrets are masked. Invisible characters cannot split
any of them past the patterns. ``build_audit`` is pure: it takes
the records behind the flight director debrief plus the recorded
ConversationRelay frames.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from .config import Settings
from .debrief import build_debrief
from .spacecraft import Spacecraft

SCHEMA = "heliosloop.audit/v1"
MASK = "••••"
MIN_SECRET_LEN = 6  # masking a shorter configured value would eat ordinary words
WIRE_TYPES = ("setup", "prompt", "interrupt", "dtmf", "text", "play", "language", "config", "end")
# Caller and agent speech is stored as sent, like the transcript, and redacted on export, where a
# number split across streamed tokens can be seen whole. Other frames are redacted before writing.
SPEECH_FRAMES = ("prompt", "interrupt", "text")

# Key names are compared lower-cased with punctuation stripped.
_IDENTITY_KEYS = frozenset({"from", "to", "caller", "callerid", "called", "callee", "forwardedfrom", "phone", "phonenumber"})
_SECRET_KEYS = frozenset(
    {"accountsid", "authtoken", "apikey", "apikeysid", "apisecret", "apikeysecret", "secret", "password",
     "authorization", "signature", "xtwiliosignature", "consolekey", "consoleapikey", "accesstoken", "jwt"}
)
_NAME_KEYS = frozenset({"callername"})

# Credential shapes. Where a pattern has a group ``s``, only that part is masked.
_CREDENTIALS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<![A-Za-z0-9])AC[0-9a-fA-F]{8,}"), "AC" + MASK),  # account SID
    (re.compile(r"(?<![A-Za-z0-9])SK[0-9a-fA-F]{8,}"), "SK" + MASK),  # API key SID
    (re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{4,}"), "sk-" + MASK),  # LLM API keys
    (re.compile(r"(?<![A-Za-z0-9])[0-9a-f]{32}(?![A-Za-z0-9])"), MASK),  # bare auth token
    (re.compile(r"(?<![A-Za-z0-9])eyJ[\w-]{4,}\.[\w-]{4,}\.[\w-]*"), MASK),  # JWT access token
    (re.compile(r"(?i)\bbearer\s+(?P<s>[\w.~+/=-]{8,})"), MASK),
    (re.compile(r"://(?P<s>[^/\s:@\"']+:[^/\s@\"']+)@"), MASK),  # URL user:password
    (re.compile(r"(?i)[?&](?:key|token|auth|auth_token|api_key|apikey|access_token|signature)=(?P<s>[^&\s\"'<>]+)"), MASK),
)
# Telemetry, MET stamps (104:12:08), DSKY keystrokes and session ids must not match.
_PHONE = re.compile(
    r"\+\d(?:[\s().-]{0,2}\d){6,14}(?!\d)"  # +1 (415) 555-0100
    r"|(?<![\w.+-])(?<!browser:)(?:"  # a simulator caller id is random hex, sometimes all digits
    r"(?:1[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-]?)\d{3}[\s.-]?\d{4}"  # 415-555-0100
    r"|00(?:[\s.-]?\d){8,15}"  # 0044 20 7946 0958
    r"|(?=0(?:[\s.-]?\d){8})0\d{1,4}(?:[\s.-]\d{2,4}){2,4}"  # 06 12 34 56 78
    r"|\d{3}-\d{4}(?!-)"  # 555-0100
    r"|\d{7,15}"  # 5550100
    r")(?!\w)"
)

# Planted inside a number or a key, a character that renders as nothing splits it past every pattern.
# These are the invisible ones outside Unicode's format (Cf) and control (Cc) categories.
_IGNORABLE = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u3164\ufe00-\ufe0f\uffa0\ufff0-\ufff8\U000e0000-\U000e0fff]"
)

Secrets = tuple[tuple[str, str], ...]  # (configured value, replacement)
Span = tuple[int, int, str]  # (start, end, replacement)


def _mask_phone(value: str) -> str:
    return f"{MASK} {re.sub(r'[^0-9]', '', value)[-4:]}"


def _mask_credential(value: str) -> str:
    return next((p for p in ("AC", "SK", "sk-") if value.startswith(p)), "") + MASK


def configured_secrets(settings: Settings) -> Secrets:
    """Every credential and number this server holds, so it can be masked by value."""
    credentials = (
        settings.twilio_account_sid,
        settings.twilio_auth_token,
        settings.twilio_api_key_sid,
        settings.twilio_api_key_secret,
        settings.twilio_twiml_app_sid,
        settings.anthropic_api_key,
        settings.openai_api_key,
        settings.console_api_key,
    )
    pairs = [(v, _mask_credential(v)) for v in credentials if len(v) >= MIN_SECRET_LEN]
    number = settings.twilio_phone_number
    if len(number) >= MIN_SECRET_LEN:
        pairs.append((number, _mask_phone(number)))
    return tuple(pairs)


def _as_displayed(text: str) -> tuple[str, list[int]]:
    """``text`` as a reader sees it, and the index in ``text`` that each of its characters came from.

    Invisible characters are dropped, compatibility forms (full width and the like) are folded
    and every dash reads as ``-``.
    """
    view: list[str] = []
    origin: list[int] = []
    for i, char in enumerate(text):
        if _IGNORABLE.match(char) or (unicodedata.category(char) in ("Cf", "Cc") and char not in "\t\n\r"):
            continue
        for c in unicodedata.normalize("NFKC", char):
            view.append("-" if c == "\u2212" or unicodedata.category(c) == "Pd" else c)
            origin.append(i)
    return "".join(view), origin


def _matches(text: str, configured: Secrets) -> list[Span]:
    spans: list[Span] = []
    for value, mask in configured:
        at = text.find(value) if value else -1
        while at >= 0:
            spans.append((at, at + len(value), mask))
            at = text.find(value, at + len(value))
    for pattern, mask in _CREDENTIALS:
        group = "s" if "s" in pattern.groupindex else 0
        spans += [(*m.span(group), mask) for m in pattern.finditer(text)]
    spans += [(*m.span(), _mask_phone(m.group())) for m in _PHONE.finditer(text)]
    return spans


def find_spans(text: str, configured: Secrets = ()) -> list[Span]:
    """Merged spans of ``text`` to mask, found by reading it both as displayed and as written.

    Offsets are into ``text`` itself, so only the masked parts of it change.
    """
    spans: list[Span] = []
    view, origin = _as_displayed(text)
    if view != text:
        values = tuple((_as_displayed(value)[0], mask) for value, mask in configured)
        spans = [(origin[s], origin[e - 1] + 1, mask) for s, e, mask in _matches(view, values)]
    spans += _matches(text, configured)
    merged: list[Span] = []
    for start, end, mask in sorted(spans, key=lambda s: (s[0], -s[1])):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]), merged[-1][2])
        else:
            merged.append((start, end, mask))
    return merged


def apply_spans(chunks: list[str], spans: list[Span]) -> list[str]:
    """Mask spans found in ``"".join(chunks)`` while keeping the chunk boundaries."""
    out: list[str] = []
    offset = 0
    for chunk in chunks:
        end, cursor, piece = offset + len(chunk), offset, ""
        for start, stop, mask in spans:
            if stop <= offset or start >= end:
                continue
            if start >= cursor:  # the mask goes in the chunk where the span begins
                piece += chunk[cursor - offset : start - offset] + mask
            cursor = min(stop, end)
        out.append(piece + chunk[cursor - offset :])
        offset = end
    return out


def redact_text(text: str, configured: Secrets = ()) -> str:
    return apply_spans([text], find_spans(text, configured))[0]


def redact(value: Any, configured: Secrets = (), key: str = "") -> Any:
    """Redact a JSON-like value recursively. Key names catch what patterns cannot."""
    if isinstance(value, dict):
        return {redact_text(str(k), configured): redact(v, configured, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v, configured, key) for v in value]
    if value is None or isinstance(value, bool) or value == "":
        return value
    if isinstance(value, float) and not math.isfinite(value):
        return None  # NaN and Infinity are not JSON
    name = re.sub(r"[^a-z]", "", key.lower())
    if name in _SECRET_KEYS:
        return _mask_credential(str(value))
    if name in _NAME_KEYS:
        return MASK
    if name in _IDENTITY_KEYS:
        text = str(value)
        if sum(c.isdigit() for c in text) >= 7 and not text.startswith(("client:", "browser:")):
            return _mask_phone(text)
    return redact_text(value, configured) if isinstance(value, str) else value


# ------------------------------------------------------------------ wire log
def _attempt_rows(rows: list[dict[str, Any]], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Frames of the current attempt (the debrief's scope), always led by the call's setup frame."""
    cut = max((e["payload"].get("wire_id", 0) for e in events if e["type"] == "reset"), default=0)
    current = [r for r in rows if r["id"] > cut]
    if not any(r["frame"].get("type") == "setup" for r in current):
        current = [r for r in rows if r["id"] <= cut and r["frame"].get("type") == "setup"][-1:] + current
    return current


def _language_switches(rows: list[dict[str, Any]]) -> dict[int, tuple[str, str]]:
    """Row id → (from, to) for every outbound frame that changed the call's language."""
    lang, switches = "en-US", {}
    for r in rows:
        kind = r["frame"].get("type")
        if kind == "setup":
            lang = "en-US"  # a new relay connection starts in English
        elif kind == "language" and r["dir"] == "out":
            to = r["frame"].get("ttsLanguage") or lang
            if to != lang:
                switches[r["id"]] = (lang, to)
                lang = to
    return switches


def _redact_heard(heard: str, spoken: list[tuple[str, list[Span]]], configured: Secrets) -> str:
    """Mask a barge-in's heard text with the spans of the whole reply: it can stop mid-number."""
    view, origin = _as_displayed(heard)  # Twilio need not echo the invisible characters we sent
    for full, spans in reversed(spoken):
        full_view, full_origin = _as_displayed(full)
        at = full_view.find(view) if view else -1
        if at >= 0:
            inside: list[Span] = []
            for start, stop, mask in spans:
                hit = [origin[k] for k, i in enumerate(full_origin[at : at + len(view)]) if start <= i < stop]
                if hit:
                    inside.append((hit[0], hit[-1] + 1, mask))
            return apply_spans([heard], inside)[0]
    return redact_text(heard, configured)


def _redact_speech(rows: list[dict[str, Any]], configured: Secrets) -> list[dict[str, Any]]:
    """Copies of the frames with each streamed reply redacted as one utterance."""
    frames = [dict(r["frame"]) for r in rows]
    streaming: list[int] = []  # indexes of the text frames in the reply still open
    spoken: list[tuple[str, list[Span]]] = []

    def close_reply() -> None:
        if not streaming:
            return
        tokens = [str(frames[i].get("token", "")) for i in streaming]
        full = "".join(tokens)
        spans = find_spans(full, configured)
        for i, token in zip(streaming, apply_spans(tokens, spans)):
            frames[i]["token"] = token
        spoken.append((full, spans))
        streaming.clear()

    for i, (row, frame) in enumerate(zip(rows, frames)):
        kind = frame.get("type")
        if row["dir"] == "out" and kind == "text":
            streaming.append(i)
            if frame.get("last"):
                close_reply()
        elif row["dir"] == "in" and kind in ("prompt", "interrupt"):
            close_reply()  # a reply cut off mid-stream never sends last=true
            if kind == "interrupt" and "utteranceUntilInterrupt" in frame:
                frame["utteranceUntilInterrupt"] = _redact_heard(str(frame["utteranceUntilInterrupt"]), spoken, configured)
    close_reply()
    return frames


# -------------------------------------------------------------------- export
def build_audit(
    *,
    session_id: str,
    transport: str,
    caller_id: str,
    live: bool,
    craft: Spacecraft,
    events: list[dict[str, Any]],
    wire: dict[str, float],
    recorded: list[dict[str, Any]],  # Store.wire_log rows
    configured: Secrets = (),
    server_version: str = "",
) -> dict[str, Any]:
    debrief = build_debrief(session_id=session_id, transport=transport, craft=craft, events=events, wire=wire)
    rows = _attempt_rows(recorded, events)
    log = [
        {"seq": n, "ts": r["ts"], "met": r["met"], "dir": r["dir"], "type": str(f.get("type", "")), "frame": f}
        for n, (r, f) in enumerate(zip(rows, _redact_speech(rows, configured)), 1)
    ]
    counts = Counter(x["type"] for x in log)
    switches = _language_switches(recorded)
    summary = {
        "frames": len(log),
        "in": sum(x["dir"] == "in" for x in log),
        "out": sum(x["dir"] == "out" for x in log),
        **{kind: counts[kind] for kind in WIRE_TYPES},
        "language_switches": [
            {"seq": x["seq"], "met": x["met"], "from_lang": switches[r["id"]][0], "to_lang": switches[r["id"]][1]}
            for x, r in zip(log, rows)
            if r["id"] in switches
        ],
        "ttft_ms_avg": debrief["wire"]["ttft_ms_avg"],
        "chars_rolled_back": debrief["wire"]["chars_rolled_back"],
    }
    document = {
        "schema": SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "server_version": server_version,
        "session": {"id": session_id, "transport": transport, "caller_id": caller_id, "live": live},
        "mission": {k: debrief[k] for k in ("mission", "scenario", "scenario_title", "procedure", "met_start", "met", "elapsed")},
        "verdict": {k: debrief[k] for k in ("grade", "grade_reasons", "grading_rule", "outcome", "outcome_label", "summary")},
        "margins": debrief["margins"],
        "procedure_steps": debrief["checklist"],
        "dsky": {"commands": debrief["dsky"], "keystrokes": debrief["dtmf"], "keys": debrief["dtmf_keys"], "opr_errors": debrief["opr_errors"]},
        "barge_ins": debrief["barge_ins"],
        "timeline": debrief["audit"],
        "wire": {
            "protocol": "Twilio ConversationRelay",
            "scope": "current attempt since the last mission reset, plus the call's setup frame",
            "summary": summary,
            "frames": log,
        },
        "redaction": {
            "applied": "server-side",
            "phone_numbers": "last four digits kept",
            "credentials": "accountSid, Twilio SIDs and tokens, LLM API keys and configured secrets masked",
        },
    }
    return redact(document, configured)


def audit_filename(scenario: int, session_id: str) -> str:
    """Safe for a Content-Disposition header whatever the client called its session."""
    safe = re.sub(r"[^A-Za-z0-9_-]+", "-", session_id).strip("-")[:64]
    return f"heliosloop-audit-scenario{scenario:02d}-{safe or 'session'}.json"
