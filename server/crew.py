"""Flight-loop roster, intent parsing, and the deterministic (mock) crisis dialogue engine.

The intent layer is authoritative: it decides loop switches and spacecraft
actions. LLM providers only voice the result, so gameplay stays deterministic
with or without API keys.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .spacecraft import CODES


@dataclass(frozen=True)
class Loop:
    number: int
    key: str
    callsign: str
    speaker: str
    name: str
    role: str


LOOPS: dict[int, Loop] = {
    1: Loop(1, "eecom", "EECOM", "EECOM", "Elena Vance", "Electrical, Environmental & Consumables"),
    2: Loop(2, "fido", "FIDO", "FIDO", "Marcus Okafor", "Flight Dynamics Officer"),
    3: Loop(3, "capcom", "CAPCOM", "HELIOS", "Cmdr. Claire Laurent", "ESA Payload Commander aboard Helios-4"),
    4: Loop(4, "agc", "AGC", "AGC", "AGC-71 DSKY", "Guidance computer, keypad command channel"),
}

CALLSIGN_WORDS: dict[int, list[str]] = {
    1: ["eecom", "e com", "ecom", "ee com", "elena", "electrical"],
    2: ["fido", "marcus", "flight dynamics", "trajectory"],
    3: ["capcom", "cap com", "claire", "helios", "orbit", "crew", "commander"],
    4: ["agc", "dsky", "disky", "computer", "keypad", "guidance"],
}
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "1": 1, "2": 2, "3": 3, "4": 4, "un": 1, "deux": 2, "trois": 3, "quatre": 4}

_cs_alt = "|".join(sorted({re.escape(w) for ws in CALLSIGN_WORDS.values() for w in ws}, key=len, reverse=True))
_SWITCH_VERB = re.compile(
    rf"\b(?:switch|patch|go|put|give|get|over|talk|connect|bring|back|loop|passe|passez|donne|donnez)\b[\w\s']{{0,24}}?\b({_cs_alt})\b",
    re.I,
)
_LOOP_NUM = re.compile(r"\b(?:loop|boucle|canal)\s+(one|two|three|four|un|deux|trois|quatre|[1-4])\b", re.I)
_LEADING = re.compile(rf"^\W*(?:(?:okay|ok|alright|roger|copy)[,\s]+)?({_cs_alt})\b[\s,.:;!-]*(?:(?:this is\s+)?flight\b[\s,.:;!-]*)?", re.I)


def _loop_for_word(word: str) -> int:
    w = word.lower()
    for num, words in CALLSIGN_WORDS.items():
        if w in words:
            return num
    return 0


def parse_loop_switch(text: str) -> tuple[int, str]:
    """Return (target_loop or 0, remaining utterance)."""
    t = (text or "").strip()
    m = _LOOP_NUM.search(t)
    if m:
        rest = (t[: m.start()] + t[m.end():]).strip(" ,.;:!-")
        return NUMBER_WORDS[m.group(1).lower()], rest
    m = _LEADING.match(t)
    if m:
        return _loop_for_word(m.group(1)), t[m.end():].strip()
    m = _SWITCH_VERB.search(t)
    if m:
        rest = (t[: m.start()] + t[m.end():]).strip(" ,.;:!-")
        rest = re.sub(r"^(?:to|me|the|on|through)\b\s*", "", rest, flags=re.I)
        return _loop_for_word(m.group(1)), rest
    return 0, t


_FR_STRONG = {
    "oui", "merci", "calme", "calmez", "calmez-vous", "respire", "respirez", "d'accord", "doucement",
    "français", "francais", "adaptateur", "cartouche", "cartouches", "filtre", "allez", "vas-y", "écoute",
    "ecoute", "écoutez", "bien", "parle", "parlez", "construis", "construisez", "fabrique", "fabriquez",
    "c'est", "ça", "prête", "prêts", "prêt", "allumage", "poussée", "bonjour", "salut", "bravo",
}
_FR_WEAK = {"je", "tu", "vous", "nous", "est", "le", "la", "les", "des", "une", "pour", "avec", "et", "on", "va", "pas", "mais", "très"}


def detect_french(text: str, stt_lang: str = "") -> bool:
    if stt_lang.lower().startswith("fr"):
        return True
    t = (text or "").lower()
    if re.search(r"[àâçéèêëîïôûùüÿœ]", t):
        return True
    words = re.findall(r"[a-zàâçéèêëîïôûùüÿœ'-]+", t)
    strong = sum(1 for w in words if w in _FR_STRONG)
    weak = sum(1 for w in words if w in _FR_WEAK)
    if wants_english(t):
        return False
    return strong >= 1 or weak >= 3


def wants_english(text: str) -> bool:
    return bool(re.search(r"\b(english|anglais|in english)\b", text or "", re.I))


def wants_french(text: str) -> bool:
    return bool(re.search(r"\b(french|fran[cç]ais)\b", text or "", re.I))


_RE = {
    "cryo": r"\b(cryo|o2|oxygen|leak|tank|valve|vent\w*|pressure)\b",
    "bus": r"\b(bus|volt\w*|fuel cell|power|load|short|amps?)\b",
    "recommend": r"\b(recommend\w*|what do (?:we|i) do|options?|procedure|codes?|how do|next step|what now|steps?)\b",
    "burn": r"\b(burn|tei|trajectory|window|delta|dv|gimbal|free.?return|abort|home|earth|codes?)\b",
    "rig": r"\b(rig|build|construct|make|fabricate|install|tape|bypass|configure|fit|adapt\w*|construis\w*|fabriqu\w*|install\w*|bricol\w*|branch\w*|go ahead|do it|fais|faites|scotch)\b",
    "co2": r"\b(scrubber|co2|carbon|lithium|lioh|adapter|adaptateur|filtre|filter|cartouches?|canisters?|air)\b",
    "go": r"(\bgo\b|\bpoll\b|confirm\w*|\bready\b|pr[eê]te?s?|allumage|pouss[ée]e|feu vert|are you go|burn|\btei\b)",
    "calm": r"\b(calm\w*|breathe|respire\w*|easy|slow down|steady|doucement|ça va|ca va|i hear you|je t'entends)\b",
    "status": r"\b(status|telemetry|numbers|readings?|report|see|where are we|situation|how\b)",
}


def has(intent: str, text: str) -> bool:
    return bool(re.search(_RE[intent], text or "", re.I))


@dataclass
class Segment:
    text: str
    lang: str = "en-US"


@dataclass
class TurnPlan:
    """What happened this turn, handed to the dialogue engine (mock or LLM)."""

    loop: int
    intent: str
    utterance: str
    lang: str
    craft: dict[str, Any]
    snap: bool = False
    turn_index: int = 0
    actions: dict[str, Any] = field(default_factory=dict)
    returning: dict[str, Any] | None = None


def classify(loop: int, text: str, craft: dict[str, Any]) -> str:
    if loop == 1:
        if has("recommend", text):
            return "recommend"
        if has("cryo", text) and not has("bus", text):
            return "cryo"
        if has("bus", text) and not has("cryo", text):
            return "bus"
        return "status"
    if loop == 2:
        return "burn" if has("burn", text) else "status"
    if loop == 3:
        rig_noun = bool(re.search(r"\b(adapter|adaptateur|bypass|filtre|cartouches?|canisters?)\b", text or "", re.I))
        co2_topic = has("co2", text)
        rig_verb = has("rig", text)
        if (co2_topic and rig_verb) or rig_noun:
            return "rig"
        if has("go", text):
            return "go"
        if rig_verb and not craft.get("scrubber_rigged"):
            return "rig"
        if has("calm", text):
            return "calm"
        return "status"
    return "keypad_only"


# ----------------------------------------------------------------- spoken prefix
_WORD = re.compile(r"[\w'’-]+", re.U)


def spoken_prefix(full: str, heard: str) -> tuple[str, str]:
    """Split ``full`` into (spoken, unspoken tail) given Twilio's ``utteranceUntilInterrupt``."""
    full = full or ""
    heard = (heard or "").strip()
    if not heard:
        return "", full.strip()
    idx = -1
    if full.startswith(heard):
        idx = len(heard)
    else:
        pos = full.lower().find(heard.lower())
        if pos >= 0:
            idx = pos + len(heard)
    if idx < 0:
        n = len(_WORD.findall(heard))
        words = list(_WORD.finditer(full))
        idx = len(full) if n >= len(words) else words[n - 1].end() if n > 0 else 0
    while idx < len(full) and full[idx] in ".,;:!?…—-)\"'":
        idx += 1  # trailing punctuation belongs to the words already spoken
    return full[:idx].rstrip(), full[idx:].strip()


_LEARN = {
    "2102": re.compile(r"(2102|verb\s*21\W+noun\s*0?2\b|v21\s*n02)", re.I),
    "2508": re.compile(r"(2508|verb\s*25\W+noun\s*0?8\b|v25\s*n08)", re.I),
    "3742": re.compile(r"(3742|verb\s*37\W+noun\s*42\b|v37\s*n42)", re.I),
}


def learned_codes(text: str) -> set[str]:
    return {code for code, rx in _LEARN.items() if rx.search(text or "")}


# ------------------------------------------------------------------- mock lines
def _f(v: float, digits: int = 1) -> str:
    return f"{v:.{digits}f}"


def opening_callout(craft: dict[str, Any], returning: dict[str, Any] | None = None) -> str:
    prefix = ""
    if returning and returning.get("last_outcome") == "los":
        prefix = "Same signature as your last shift, FLIGHT. "
    return (
        f"{prefix}FLIGHT, EECOM. Master alarm. Cryo Tank 2 pressure is falling hard, O2 reserve {_f(craft['o2'])} percent and venting. "
        f"Main Bus B undervolt, {_f(craft['bus_b'])} volts and sagging, Fuel Cell 2 is shorted. "
        "Recommend verb 21, noun 02 on the AGC to isolate Cryo-2, then verb 25, noun 08 to shed Bus B. AGC is loop 4."
    )


def greeting(returning: dict[str, Any] | None) -> str:
    if returning:
        calls = returning.get("calls", 1)
        debrief = returning.get("debrief") or "No debrief on file."
        return f"Welcome back, FLIGHT. Shift {calls + 1}. Last debrief: {debrief} Helios-4 is in trouble again. Stand by for EECOM."
    return "Helios Loop. You are FLIGHT on the Mission Control voice loop. Helios-4 is in lunar orbit and in trouble. Stand by for EECOM."


def checkin(loop: int, craft: dict[str, Any], lang: str = "en-US") -> list[Segment]:
    if loop == 1:
        return [Segment("EECOM on loop, FLIGHT. Go.")]
    if loop == 2:
        return [Segment("FIDO, go ahead FLIGHT. I have the free-return solution up.")]
    if loop == 3:
        if lang == "fr-FR":
            return [Segment("Helios, je vous écoute, FLIGHT.", "fr-FR")]
        return [Segment("Houston, Helios. Go ahead, FLIGHT.")]
    return [Segment("AGC. Keypad entry. Verb, noun, then pound to proceed. Star clears.")]


def _next_eecom_code(c: dict[str, Any]) -> str:
    if not c["cryo_isolated"]:
        return "Isolate Cryo-2 first: verb 21, noun 02, then pound on the AGC."
    if not c["bus_shed"]:
        return "Next, shed Bus B: verb 25, noun 08, pound."
    return "Both my faults are safed. FIDO owns the burn from here."


def mock_reply(plan: TurnPlan, claire_rattled: bool) -> list[Segment]:
    c = plan.craft
    snap = "Copy, FLIGHT. " if plan.snap else ""
    if plan.loop == 1:
        if plan.intent == "cryo":
            if c["cryo_isolated"]:
                return [Segment(f"{snap}Cryo-2 is isolated. O2 holding at {_f(c['o2'])} percent, metabolic draw only.")]
            return [Segment(f"{snap}Cryo-2 still venting. O2 {_f(c['o2'])} percent, losing about {_f(-c['rates']['o2'] * 60)} a minute. Verb 21, noun 02 closes the valve.")]
        if plan.intent == "bus":
            if c["bus_shed"]:
                return [Segment(f"{snap}Bus B is shed and recovering, {_f(c['bus_b'])} volts.")]
            return [Segment(f"{snap}Bus B at {_f(c['bus_b'])} volts, redline 21. Verb 25, noun 08 drops the non-essential load.")]
        if plan.intent == "recommend":
            return [Segment(f"{snap}{_next_eecom_code(c)}")]
        parts = [
            f"{snap}O2 {_f(c['o2'])} percent{' and venting' if not c['cryo_isolated'] else ', holding'}.",
            f"Bus B {_f(c['bus_b'])} volts{', sagging' if not c['bus_shed'] else ', recovering'}.",
            f"Cabin CO2 {_f(c['co2'])} millimeters.",
            _next_eecom_code(c),
        ]
        return [Segment(" ".join(parts))]
    if plan.loop == 2:
        if c["tei_executed"]:
            return [Segment(f"{snap}FIDO confirms. You're in the free-return corridor, entry interface nominal.")]
        gates = []
        if not c["cryo_isolated"]:
            gates.append("the Cryo-2 venting")
        if not c["bus_shed"]:
            gates.append("Bus B")
        gate = f"I need {' and '.join(gates)} safed and a crew GO from CAPCOM. " if gates or not c["capcom_go"] else ""
        if gates == [] and not c["capcom_go"]:
            gate = "I need a crew GO from CAPCOM. "
        return [
            Segment(
                f"{snap}FIDO. Free-return TEI is verb 37, noun 42, gimbal 314. Burn needs {38.4} meters per second, "
                f"margin is {_f(c['dv_margin'])}{' and shrinking while we vent' if not c['cryo_isolated'] else ''}. {gate}".strip()
            )
        ]
    if plan.loop == 3:
        return _claire(plan, claire_rattled)
    return [Segment("AGC. Voice not accepted on loop 4. Key verb, noun, then pound. Star clears, star on empty returns.")]


def _claire(plan: TurnPlan, rattled: bool) -> list[Segment]:
    c = plan.craft
    a = plan.actions
    fr = plan.lang == "fr-FR"
    if a.get("first_contact") and rattled:
        return [
            Segment("Houston, Helios. FLIGHT, we have a problem with the aft bay, the gauge is—"),
            Segment(
                f"Jauge de pression de la baie arrière à dix-neuf psi et elle chute! Le CO2 est à {_f(c['co2'])}, "
                "et les cartouches d'hydroxyde de lithium ne correspondent pas, carrées contre rondes! Je ne peux pas les monter!",
                "fr-FR",
            ),
        ]
    if a.get("calmed") and fr:
        return [Segment("D'accord, FLIGHT. Merci. Je respire. Dites-moi quoi faire pour les cartouches.", "fr-FR")]
    if a.get("to_english"):
        return [Segment("Copy, FLIGHT. Back in English. Aft bay gauge reads nineteen psi, and the lithium hydroxide canisters are square, our scrubber ports are round.")]
    if a.get("rigged"):
        if fr:
            return [Segment(f"Compris. On fabrique l'adaptateur, sacs plastiques et ruban adhésif. Il est monté. Le CO2 commence à baisser, {_f(c['co2'])}.", "fr-FR")]
        return [Segment(f"Copy, rigging the bypass. Bags, hose, and tape. Adapter's on and drawing. CO2 {_f(c['co2'])} and coming down.")]
    if plan.intent == "rig" and c["scrubber_rigged"]:
        return [Segment("Le filtre tient, FLIGHT. Le CO2 baisse." if fr else f"Scrubber bypass is holding. CO2 {_f(c['co2'])}.", "fr-FR" if fr else "en-US")]
    if a.get("go_poll") is not None:
        if a["go_poll"]:
            if fr:
                return [Segment("Équipage prêt. Helios est GO pour l'allumage TEI, FLIGHT.", "fr-FR")]
            return [Segment("Crew is GO for TEI, FLIGHT. Helios standing by for the burn.")]
        if fr:
            return [Segment(f"Négatif, FLIGHT. Avec le CO2 à {_f(c['co2'])}, on ne peut pas. Il faut l'adaptateur du filtre d'abord.", "fr-FR")]
        return [Segment(f"Negative, FLIGHT. CO2 is {_f(c['co2'])}. We need the scrubber adapter before I give you a GO.")]
    if fr:
        if rattled:
            return [Segment(f"FLIGHT, le CO2 monte, {_f(c['co2'])}! Les cartouches ne rentrent pas!", "fr-FR")]
        return [Segment(f"Cabine stable, FLIGHT. CO2 à {_f(c['co2'])}. {'Filtre en place.' if c['scrubber_rigged'] else 'Il faut toujours adapter les cartouches.'}", "fr-FR")]
    if c["scrubber_rigged"]:
        return [Segment(f"Helios. Cabin CO2 {_f(c['co2'])}, scrubber bypass holding. {'Crew is GO.' if c['capcom_go'] else 'Ready to poll for the burn when you are.'}")]
    return [Segment(f"Helios. CO2 {_f(c['co2'])} and climbing. The LiOH canisters don't fit, square into round. Tell us to rig the bypass.")]


def _spoken_caps(message: str) -> str:
    """'TEI BURN COMPLETE · FREE-RETURN CORRIDOR ACQUIRED' -> 'TEI burn complete. Free-return corridor acquired.'"""
    parts = [p.strip().lower().capitalize() for p in message.split("·") if p.strip()]
    text = ". ".join(parts) + "."
    for raw, fixed in (("tei", "TEI"), ("o2", "O2"), ("cryo-2", "Cryo-2"), ("bus-b", "Bus B")):
        text = re.sub(rf"\b{re.escape(raw)}\b", fixed, text, flags=re.I)
    return text


def agc_readback(result: dict[str, Any]) -> str:
    code = result["code"]
    if result["kind"] in ("executed", "already"):
        spec = CODES[code]
        return f"AGC. Verb {spec['verb']}, noun {spec['noun']}. {_spoken_caps(result['message'])}"
    if result["kind"] == "interlock":
        return "AGC. Program alarm. TEI interlock. " + ", ".join(m.title() for m in result["missing"]) + "."
    if result["kind"] == "complete":
        return "AGC. Mission closed."
    return "AGC. Operator error. Verb noun not recognized. Rekey."


def splashdown_line(lang: str) -> Segment:
    if lang == "fr-FR":
        return Segment("Houston, Helios. Allumage terminé, nous rentrons à la maison. Merci, FLIGHT. Équipage sain et sauf.", "fr-FR")
    return Segment("Houston, Helios. Burn complete, we're on the free-return. Good work, FLIGHT. Crew safe, see you at splashdown.")


def los_line(reason: str) -> Segment:
    cause = {"o2": "O2 reserve depleted", "bus_b": "Main Bus B collapsed", "co2": "cabin CO2 past redline", "dv_margin": "delta-V margin gone"}.get(reason, "telemetry lost")
    return Segment(f"EECOM. FLIGHT, {cause}. We've lost the high-gain. Loss of signal. Call back in to fly it again.")


def caution_callout(event: str, craft: dict[str, Any]) -> Segment | None:
    lvl, ch = event.split(":", 1)
    if lvl != "warning":
        return None
    msg = {
        "o2": f"FLIGHT, EECOM. O2 below fifteen percent, {_f(craft['o2'])} and falling.",
        "bus_b": f"FLIGHT, EECOM. Bus B at {_f(craft['bus_b'])} volts, approaching redline.",
        "co2": f"FLIGHT, EECOM. Cabin CO2 {_f(craft['co2'])}, crew is close to the redline.",
        "dv_margin": f"FLIGHT, FIDO. Delta-V margin down to {_f(craft['dv_margin'])}.",
    }.get(ch)
    return Segment(msg) if msg else None
