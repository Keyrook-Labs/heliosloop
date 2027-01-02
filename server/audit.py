"""Redacted mission wire log and telemetry audit: the ``heliosloop.audit/v1`` export.

Redaction happens here, before anything leaves the server. Phone numbers keep
their last four digits, whether written, spoken as number words or keyed on the
keypad; call SIDs read ``CA…last4``; ``accountSid``, other Twilio SIDs and tokens,
LLM keys and the server's own configured secrets are masked. Invisible characters
cannot split any of them past the patterns. The live console uses the same spans
with its own masks (``redact_console``). ``build_audit`` is pure: it takes the
records behind the flight director debrief plus the recorded ConversationRelay
frames.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Callable

from .config import Settings
from .debrief import build_debrief, keyed_number_positions
from .spacecraft import Spacecraft

SCHEMA = "heliosloop.audit/v1"
MASK = "••••"
PHONE_REDACTED = "[PHONE REDACTED]"
MIN_SECRET_LEN = 6  # masking a shorter configured value would eat ordinary words
WIRE_TYPES = ("setup", "prompt", "interrupt", "dtmf", "info", "text", "play", "language", "config", "end")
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
_CALL_KEYS = frozenset({"callsid", "parentcallsid"})

# Credential shapes. Where a pattern has a group ``s``, only that part is masked.
_CREDENTIALS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<![A-Za-z0-9])AC[0-9a-fA-F]{8,}"), "AC" + MASK),  # account SID
    (re.compile(r"(?<![A-Za-z0-9])SK[0-9a-fA-F]{8,}"), "SK" + MASK),  # API key SID
    (re.compile(r"(?<![A-Za-z0-9])(?:AP|VX)[0-9a-fA-F]{16,}"), MASK),
    (re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{4,}"), "sk-" + MASK),  # LLM API keys
    (re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{20,}"), "AIza" + MASK),  # Gemini API keys
    (re.compile(r"(?<![A-Za-z0-9])[0-9a-f]{32}(?![A-Za-z0-9])"), MASK),  # bare auth token
    (re.compile(r"(?<![A-Za-z0-9])eyJ[\w-]{4,}\.[\w-]{4,}\.[\w-]*"), MASK),  # JWT access token
    (re.compile(r"(?i)\bbearer\s+(?P<s>[\w.~+/=-]{8,})"), MASK),
    (re.compile(r"://(?P<s>[^/\s:@\"']+:[^/\s@\"']+)@"), MASK),  # URL user:password
    (re.compile(r"(?i)[?&](?:key|token|auth|auth_token|api_key|apikey|access_token|signature)=(?P<s>[^&\s\"'<>]+)"), MASK),
)
# What people and speech-to-text put between the groups of a number: "415 - 555 - 0142", "415, 555, 0142".
_SEP = r"(?:\s{0,2}[.,-]?\s{0,2})"
# A call SID names one caller's call. Four characters are enough to tell calls apart.
_CALL_SID = re.compile(r"(?<![A-Za-z0-9])CA[0-9a-fA-F]{8,}")
_CAPTION_URL = re.compile(
    r"(?i)\b(?:[a-z][\w+.-]*://|https?:/{0,2}|www\.|(?:[a-z0-9-]+\.)+[a-z]{2,}\b)[^\s<>]*"
)
_CAPTION_CREDENTIAL = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Z]{2}[0-9a-fA-F]{32}|(?:AC|CA|SK|AP|VX)[0-9a-fA-F]+|CA…[0-9a-fA-F]{4}|(?:sk-|AIza)[\w-]*|[0-9a-fA-F]{16,})"
)
# Telemetry, MET stamps (104:12:08), DSKY keystrokes and session ids must not match.
_PHONE = re.compile(
    r"\+\d(?:[\s().-]{0,2}\d){6,14}(?!\d)"  # +1 (415) 555-0100
    r"|(?<![\w.+-])(?<!browser:)(?:"  # a simulator caller id is random hex, sometimes all digits
    rf"(?:1{_SEP})?(?:\(\d{{3}}\){_SEP}|\d{{3}}{_SEP})\d{{3}}{_SEP}\d{{4}}"  # 415-555-0100
    r"|00(?:[\s.-]?\d){8,15}"  # 0044 20 7946 0958
    r"|(?=0(?:[\s.-]?\d){8})0\d{1,4}(?:[\s.-]\d{2,4}){2,4}"  # 06 12 34 56 78
    r"|\d{3}\s?-\s?\d{4}(?![\d-])"  # 555-0100
    r"|\d{3}[\s.]\d{4}(?![\d.:/-])"  # 555 0100, 555.0100
    r"|\d{7,15}"  # 5550100
    r")(?!\w)"
)

# Planted inside a number or a key, a character that renders as nothing splits it past every pattern.
# These are the invisible ones outside Unicode's format (Cf) and control (Cc) categories.
_IGNORABLE = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u2800\u3164\ufe00-\ufe0f\uffa0\ufff0-\ufff8\U000e0000-\U000e0fff]"
)

# A number read out a digit at a time: "five five five zero one nine nine", "5 5 5 0 1 9 9",
# "four fifteen double five", "zéro six douze". Speech-to-text writes all of these.
_UNITS = {
    "zero": 0, "oh": 0, "o": 0, "nought": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "fife": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "niner": 9, "zéro": 0, "un": 1, "une": 1, "deux": 2,
    "trois": 3, "quatre": 4, "cinq": 5, "sept": 7, "huit": 8, "neuf": 9,
}
_PAIRS = {
    **{w: n for n, w in enumerate("ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), 10)},
    **{w: n for n, w in enumerate("dix onze douze treize quatorze quinze seize".split(), 10)},
}
_TENS = {
    **{w: n * 10 for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)},
    **{w: n * 10 for n, w in enumerate("vingt trente quarante cinquante soixante".split(), 2)},
}
_REPEATS = {"double": 2, "triple": 3}
_HUNDRED = ("hundred", "cent")
_WORDS = sorted([*_UNITS, *_PAIRS, *_TENS, *_REPEATS, *_HUNDRED], key=len, reverse=True)
_NUMERAL = re.compile(rf"(?<!\w)(?:\d+|{'|'.join(_WORDS)})(?!\w)", re.I)
# What may sit between two digits of one number. A decimal point (38.4) ends it.
_GAP = re.compile(r"(?:[\s,()-]|\.(?=\s)|\b(?:dash|hyphen|and|then|uh|um|erm)\b)*", re.I)
MIN_PHONE_DIGITS = 7

Secrets = tuple[tuple[str, str], ...]  # (configured value, replacement)
Span = tuple[int, int, str]  # (start, end, replacement)


def _mask_phone(value: str) -> str:
    return f"{MASK} {re.sub(r'[^0-9]', '', value)[-4:]}"


def mask_call_sid(value: str) -> str:
    return f"CA…{value[-4:]}"


def mask_caller(value: str) -> str:
    """A caller id as the live console shows it: ``+1 ••• ••• ••42``."""
    digits = re.sub(r"[^0-9]", "", value)
    if len(digits) < MIN_PHONE_DIGITS or value.startswith(("client:", "browser:")):
        return redact_text(value, phone_mask=lambda _: PHONE_REDACTED)
    if len(digits) == 10 or (len(digits) == 11 and digits.startswith("1")):
        return f"+1 ••• ••• ••{digits[-2:]}"
    return f"+•• ••• ••• ••{digits[-2:]}"


def digits_of(words: list[str]) -> tuple[str, int]:
    """The digits a run of numerals spells, and how many of them were said one at a time."""
    digits, single, repeat = "", 0, 1
    for i, raw in enumerate(words):
        word = raw.lower()
        if word in _REPEATS:
            repeat, single = _REPEATS[word], single + 1
            continue
        if word.isdigit():
            said, single = word, single + (len(word) == 1)
        elif word in _UNITS:
            said, single = str(_UNITS[word]), single + 1
        elif word in _PAIRS:
            said, single = str(_PAIRS[word]), single + 1
        elif word in _TENS:  # "fifty five" is 55, "fifty" alone is 50
            unit = _UNITS.get(words[i + 1].lower()) if i + 1 < len(words) else None
            said, single = str(_TENS[word] // 10 if unit else _TENS[word]), single + 1
        else:
            said = "00"
        digits, repeat = digits + said * repeat, 1
    return digits, single


def _spoken_numbers(text: str) -> list[tuple[int, int, str]]:
    """(start, end, digits) of every run that reads like a phone number said digit by digit."""
    runs: list[list[re.Match[str]]] = []
    for m in _NUMERAL.finditer(text):
        if runs and _GAP.fullmatch(text, runs[-1][-1].end(), m.start()):
            runs[-1].append(m)
        else:
            runs.append([m])
    found = []
    for run in runs:
        digits, single = digits_of([m.group() for m in run])
        # Three single numerals at least: "2026-12-29" and "1971-1972" are not numbers anyone reads out.
        if len(digits) >= MIN_PHONE_DIGITS and single >= 3:
            found.append((run[0].start(), run[-1].end(), digits))
    return found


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
        settings.gemini_api_key,
        settings.console_api_key,
    )
    pairs = [(v, _mask_credential(v)) for v in credentials if len(v) >= MIN_SECRET_LEN]
    number = settings.twilio_phone_number
    if len(number) >= MIN_SECRET_LEN:
        pairs.append((number, _mask_phone(number)))
    return tuple(pairs)


PhoneMask = Callable[[str], str]


def _as_displayed(text: str) -> tuple[str, list[int]]:
    """``text`` as a reader sees it, and the index in ``text`` that each of its characters came from.

    Invisible characters and stray combining marks are dropped, compatibility forms (full width
    and the like) are folded and every dash reads as ``-``.
    """
    view: list[str] = []
    origin: list[int] = []
    for i, char in enumerate(text):
        if _IGNORABLE.match(char) or (unicodedata.category(char) in ("Cf", "Cc", "Mn", "Me") and char not in "\t\n\r"):
            continue
        for c in unicodedata.normalize("NFKC", char):
            view.append("-" if c == "\u2212" or unicodedata.category(c) == "Pd" else c)
            origin.append(i)
    return "".join(view), origin


def _matches(text: str, configured: Secrets, phone_mask: PhoneMask) -> list[Span]:
    spans: list[Span] = []
    for value, mask in configured:
        at = text.find(value) if value else -1
        while at >= 0:
            spans.append((at, at + len(value), mask))
            at = text.find(value, at + len(value))
    for pattern, mask in _CREDENTIALS:
        group = "s" if "s" in pattern.groupindex else 0
        spans += [(*m.span(group), mask) for m in pattern.finditer(text)]
    spans += [(*m.span(), mask_call_sid(m.group())) for m in _CALL_SID.finditer(text)]
    spans += [(*m.span(), phone_mask(m.group())) for m in _PHONE.finditer(text)]
    spans += [(start, end, phone_mask(digits)) for start, end, digits in _spoken_numbers(text)]
    return spans


def find_spans(text: str, configured: Secrets = (), phone_mask: PhoneMask = _mask_phone) -> list[Span]:
    """Merged spans of ``text`` to mask, found by reading it both as displayed and as written.

    Offsets are into ``text`` itself, so only the masked parts of it change.
    """
    spans: list[Span] = []
    view, origin = _as_displayed(text)
    if view != text:
        values = tuple((_as_displayed(value)[0], mask) for value, mask in configured)
        spans = [(origin[s], origin[e - 1] + 1, mask) for s, e, mask in _matches(view, values, phone_mask)]
    spans += _matches(text, configured, phone_mask)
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


def redact_text(text: str, configured: Secrets = (), phone_mask: PhoneMask = _mask_phone) -> str:
    return apply_spans([text], find_spans(text, configured, phone_mask))[0]


def redact(value: Any, configured: Secrets = (), key: str = "", console: bool = False) -> Any:
    """Redact a JSON-like value recursively. Key names catch what patterns cannot."""
    if isinstance(value, dict):
        return {redact_text(str(k), configured): redact(v, configured, str(k), console) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v, configured, key, console) for v in value]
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
        if sum(c.isdigit() for c in text) >= MIN_PHONE_DIGITS and not text.startswith(("client:", "browser:")):
            return mask_caller(text) if console else _mask_phone(text)
    if console and name in _CALL_KEYS and not str(value).startswith(("SIM-", "CA…")):
        return mask_call_sid(str(value))
    if not isinstance(value, str):
        return value
    return redact_text(value, configured, (lambda _: PHONE_REDACTED) if console else _mask_phone)


def open_number_at(text: str) -> int:
    """Where the end of a half-streamed reply starts to read like a number, else ``len(text)``."""
    cut = len(text)
    if text and not text[-1].isspace():  # a word still arriving may turn out to be a numeral
        cut = max(text.rfind(" "), text.rfind("\n")) + 1
    last: re.Match[str] | None = None
    for m in reversed(list(_NUMERAL.finditer(text, 0, cut))):
        if not _GAP.fullmatch(text, m.end(), cut if last is None else last.start()):
            break
        last = m
    if last is not None:
        cut = last.start()
    while cut and text[cut - 1] in "+( ":
        cut -= 1
    return cut


def redact_console(value: Any, configured: Secrets = ()) -> Any:
    """What a live console subscriber may see of a frame or a session view."""
    return redact(value, configured, console=True)


def redact_partial_prompt(text: str, configured: Secrets = ()) -> str:
    """Scrub live STT hypotheses, including an unfinished trailing number."""
    text, _ = _as_displayed(text)
    secrets = tuple((_as_displayed(value)[0], MASK) for value, _ in configured)
    text = _CAPTION_URL.sub("[redacted-url]", text)
    safe = _CAPTION_CREDENTIAL.sub(MASK, redact(text, secrets, console=True)).strip()
    cut = open_number_at(safe + " ")
    if cut < len(safe):
        safe = safe[:cut].rstrip() + " " + PHONE_REDACTED
    return " ".join(safe.split())


def redact_entry(entry: dict[str, Any], configured: Secrets = ()) -> dict[str, Any]:
    """A transcript line for the console. A barge-in can cut a number in two, so both halves are read as one."""
    text, tail = str(entry.get("text", "")), str(entry.get("rolled_back_tail", ""))
    chunks = [text, f" {tail}" if tail else ""]
    heard, unheard = apply_spans(chunks, find_spans("".join(chunks), configured, lambda _: PHONE_REDACTED))
    out = {k: v for k, v in entry.items() if k != "session_id"}
    out.update(text=heard, rolled_back_tail=unheard[1:] if unheard.startswith(" ") else unheard)
    return out


# ------------------------------------------------------------------ wire log
def safe_info(frame: dict[str, Any]) -> dict[str, str]:
    """Only the two subscribed speaker signals and the simulator drill carry data we use."""
    name, value = frame.get("name"), frame.get("value")
    if name in ("agentSpeaking", "clientSpeaking") and value in ("on", "off"):
        return {"type": "info", "name": name, "value": value}
    if frame.get("event") == "silence_timeout":
        return {"type": "info", "event": "silence_timeout"}
    return {"type": "info"}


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


def redact_heard(heard: str, spoken: list[tuple[str, list[Span]]], configured: Secrets, phone_mask: PhoneMask = _mask_phone) -> str:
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
    return redact_text(heard, configured, phone_mask)


def _redact_speech(rows: list[dict[str, Any]], configured: Secrets) -> list[dict[str, Any]]:
    """Copies of the frames with each streamed reply redacted as one utterance."""
    # Older recordings can contain arbitrary nested info payloads. Keep their sequence positions.
    frames = [safe_info(f) if f.get("type") == "info" else dict(f) for f in (r["frame"] for r in rows)]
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
                frame["utteranceUntilInterrupt"] = redact_heard(str(frame["utteranceUntilInterrupt"]), spoken, configured)
    close_reply()
    _redact_split_prompts(rows, frames, configured)
    _redact_keyed(rows, frames)
    return frames


def _redact_split_prompts(rows: list[dict[str, Any]], frames: list[dict[str, Any]], configured: Secrets) -> None:
    """A caller who pauses mid-number arrives as two prompts: read the caller's side as one utterance."""
    said = [
        i for i, (row, f) in enumerate(zip(rows, frames))
        if row["dir"] == "in" and f.get("type") == "prompt" and f.get("last", True) and isinstance(f.get("voicePrompt"), str)
    ]
    chunks = [(" " if n else "") + frames[i]["voicePrompt"] for n, i in enumerate(said)]
    for n, (i, chunk) in enumerate(zip(said, apply_spans(chunks, find_spans("".join(chunks), configured)))):
        frames[i]["voicePrompt"] = chunk[1:] if n and chunk.startswith(" ") else chunk


def _redact_keyed(rows: list[dict[str, Any]], frames: list[dict[str, Any]]) -> None:
    """A number keyed on the keypad arrives one ``dtmf`` frame per digit. A spoken turn ends a run."""
    keys: list[tuple[str, None]] = []
    at: list[int] = []  # index in ``frames`` of each key, -1 for a spoken turn
    for i, (row, f) in enumerate(zip(rows, frames)):
        if row["dir"] == "in" and f.get("type") in ("dtmf", "prompt"):
            keys.append((str(f.get("digit", "")) if f["type"] == "dtmf" else "#", None))
            at.append(i if f["type"] == "dtmf" else -1)
    for n in keyed_number_positions(keys):
        frames[at[n]]["digit"] = "\u2022"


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
    latency: dict[str, Any] | None = None,
) -> dict[str, Any]:
    debrief = build_debrief(session_id=session_id, transport=transport, craft=craft, events=events, wire=wire, latency=latency)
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
        "latency": debrief["wire"]["latency"],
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
        "authorization": debrief["authorization"],
        "timeline": debrief["audit"],
        "wire": {
            "protocol": "Twilio ConversationRelay",
            "scope": "current attempt since the last mission reset, plus the call's setup frame",
            "summary": summary,
            "frames": log,
        },
        "redaction": {
            "applied": "server-side",
            "phone_numbers": "last four digits kept, including numbers spoken as words or keyed on the keypad",
            "call_sids": "CA… and the last four characters",
            "credentials": "accountSid, Twilio SIDs and tokens, LLM API keys and configured secrets masked",
        },
    }
    out = redact(document, configured)
    # The server builds this line from keypad events, with numbers keyed there already hidden
    # (server/debrief.py); read as text, a run of loop keys would look like a phone number.
    out["dsky"]["keystrokes"] = debrief["dtmf"]
    return seal_audit(out)


def _canonical_audit_bytes(document: dict[str, Any]) -> bytes:
    payload = {k: v for k, v in document.items() if k != "integrity"}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def seal_audit(document: dict[str, Any]) -> dict[str, Any]:
    """Attach a canonical SHA-256 tamper-evident integrity digest to a redacted mission audit."""
    digest = hashlib.sha256(_canonical_audit_bytes(document)).hexdigest()
    return {**document, "integrity": {"algorithm": "SHA-256", "canonicalSha256": digest}}


def verify_audit_integrity(document: dict[str, Any]) -> bool:
    """Return True iff the mission audit matches its canonical SHA-256 digest."""
    integrity = document.get("integrity")
    if not isinstance(integrity, dict) or integrity.get("algorithm") != "SHA-256":
        return False
    expected = integrity.get("canonicalSha256")
    if not isinstance(expected, str) or len(expected) != 64:
        return False
    return hashlib.sha256(_canonical_audit_bytes(document)).hexdigest() == expected


def audit_filename(scenario: int, session_id: str) -> str:
    """Safe for a Content-Disposition header whatever the client called its session."""
    safe = re.sub(r"[^A-Za-z0-9_-]+", "-", session_id).strip("-")[:64]
    return f"heliosloop-audit-scenario{scenario:02d}-{safe or 'session'}.json"
