"""Flight-loop roster, intent parsing, and the deterministic (mock) crisis dialogue engine.

The intent layer is authoritative: it decides loop switches and spacecraft
actions. LLM providers only voice the result, so gameplay stays deterministic
with or without API keys.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .orders import hold_line, negated_order
from .scenarios import ALL_CODES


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

# Scenario 02 swaps EECOM for the officer who owns the reaction control system.
RCS_LOOPS: dict[int, Loop] = {
    **LOOPS,
    1: Loop(1, "gnc", "GNC", "GNC", "Sam Ibarra", "Guidance, Navigation & Control"),
}


def loops_for(scenario: int) -> dict[int, Loop]:
    return RCS_LOOPS if scenario == 2 else LOOPS


CALLSIGN_WORDS: dict[int, list[str]] = {
    1: ["eecom", "e com", "ecom", "ee com", "elena", "electrical"],
    2: ["fido", "marcus", "flight dynamics", "trajectory"],
    3: ["capcom", "cap com", "claire", "helios", "orbit", "crew", "commander"],
    4: ["agc", "dsky", "disky", "computer", "keypad", "guidance"],
}
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "1": 1, "2": 2, "3": 3, "4": 4, "un": 1, "deux": 2, "trois": 3, "quatre": 4}

RCS_CALLSIGN_WORDS: dict[int, list[str]] = {
    1: ["gnc", "g n c", "g and c", "sam", "navigation"],
    2: CALLSIGN_WORDS[2],
    3: CALLSIGN_WORDS[3],
    4: ["agc", "dsky", "disky", "computer", "keypad"],
}
_LOOP_NUM = re.compile(r"\b(?:loop|boucle|canal)\s+(one|two|three|four|un|deux|trois|quatre|[1-4])\b", re.I)


def _switch_patterns(words: dict[int, list[str]]) -> tuple[re.Pattern[str], re.Pattern[str]]:
    alt = "|".join(sorted({re.escape(w) for ws in words.values() for w in ws}, key=len, reverse=True))
    verb = re.compile(
        rf"\b(?:switch|patch|go|put|give|get|over|talk|connect|bring|back|loop|passe|passez|donne|donnez)\b[\w\s']{{0,24}}?\b({alt})\b",
        re.I,
    )
    leading = re.compile(rf"^\W*(?:(?:okay|ok|alright|roger|copy)[,\s]+)?({alt})\b[\s,.:;!-]*(?:(?:this is\s+)?flight\b[\s,.:;!-]*)?", re.I)
    return verb, leading


_PATTERNS = {1: (CALLSIGN_WORDS, *_switch_patterns(CALLSIGN_WORDS)), 2: (RCS_CALLSIGN_WORDS, *_switch_patterns(RCS_CALLSIGN_WORDS))}


def parse_loop_switch(text: str, scenario: int = 1) -> tuple[int, str]:
    """Return (target_loop or 0, remaining utterance)."""
    words, switch_verb, leading = _PATTERNS[2 if scenario == 2 else 1]

    def loop_for(word: str) -> int:
        w = word.lower()
        return next((num for num, ws in words.items() if w in ws), 0)

    t = (text or "").strip()
    m = _LOOP_NUM.search(t)
    if m:
        rest = (t[: m.start()] + t[m.end():]).strip(" ,.;:!-")
        return NUMBER_WORDS[m.group(1).lower()], rest
    m = leading.match(t)
    if m:
        return loop_for(m.group(1)), t[m.end():].strip()
    m = switch_verb.search(t)
    if m:
        rest = (t[: m.start()] + t[m.end():]).strip(" ,.;:!-")
        rest = re.sub(r"^(?:to|me|the|on|through)\b\s*", "", rest, flags=re.I)
        return loop_for(m.group(1)), rest
    return 0, t


_FR_STRONG = {
    "oui", "merci", "calme", "calmez", "calmez-vous", "respire", "respirez", "d'accord", "doucement",
    "français", "francais", "adaptateur", "cartouche", "cartouches", "filtre", "allez", "vas-y", "écoute",
    "ecoute", "écoutez", "bien", "parle", "parlez", "construis", "construisez", "fabrique", "fabriquez",
    "c'est", "ça", "prête", "prêts", "prêt", "allumage", "poussée", "bonjour", "salut", "bravo",
    "isolez", "fermez", "collecteur", "roulis", "propulseur",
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


# ------------------------------------------------------- Scenario 02 intents
_ISOLATE_VERB = r"(?:isolate|isole[zr]?|close|shut|secure|kill|cut off|ferme[zr]?|coupe[zr]?)"
_QUAD_C = re.compile(r"\b(?:manifold|quad|collecteur)[\s-]*(?:c|see|sea|charlie)\b|\bc[\s-]+(?:manifold|quad)\b|\bcharlie\b", re.I)
_OTHER_QUAD = re.compile(r"\b(?:manifold|quad|collecteur)[\s-]*(alpha|alfa|bravo|delta|a|b|d)\b", re.I)
_ANY_QUAD = re.compile(r"\b(?:manifold|quad|collecteur|jet|thruster)\b", re.I)
_QUESTION = re.compile(r"^\W*(?:should|shall|do (?:we|i)|is|are|why|what|which|would|if|faut[- ]il|est[- ]ce que)\b", re.I)


def quad_named(text: str) -> str:
    """The healthy quad named in ``text`` ("A", "B" or "D"), else ""."""
    m = _OTHER_QUAD.search(text or "")
    return m.group(1)[0].upper() if m else ""


def classify_rcs(loop: int, text: str) -> str:
    if loop not in (1, 2, 3):
        return "keypad_only"
    t = text or ""
    if negated_order(t):
        return "hold"
    question = _QUESTION.match(t) or "?" in t or re.match(r"^\W*(?:can|could|did|have) (?:we|you|I)\b", t, re.I)
    if not question and re.search(rf"\b{_ISOLATE_VERB}\b", t, re.I):
        if _QUAD_C.search(t) and quad_named(t):
            return "which"
        if _QUAD_C.search(t):
            return "isolate"
        if quad_named(t):
            return "wrong_quad"
        if _ANY_QUAD.search(t):
            return "which"
    if has("recommend", t):
        return "recommend"
    if loop == 3 and has("calm", t):
        return "calm"
    return "status"


def classify(loop: int, text: str, craft: dict[str, Any]) -> str:
    if craft.get("scenario") == 2:
        return classify_rcs(loop, text)
    if loop in (1, 2, 3) and negated_order(text):
        return "hold"  # decided before any keyword can move the spacecraft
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
        is_q = bool(_QUESTION.match(text or ""))
        rig_noun = bool(re.search(r"\b(adapter|adaptateur|bypass|filtre|cartouches?|canisters?)\b", text or "", re.I))
        co2_topic = has("co2", text)
        rig_verb = has("rig", text)
        if not is_q and ((co2_topic and rig_verb) or rig_noun):
            return "rig"
        if has("go", text):
            return "go"
        if not is_q and rig_verb and not craft.get("scrubber_rigged"):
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
    "3741": re.compile(r"(3741|verb\s*37\W+noun\s*41\b|v37\s*n41)", re.I),
}


def learned_codes(text: str) -> set[str]:
    return {code for code, rx in _LEARN.items() if rx.search(text or "")}


# ------------------------------------------------------------------- mock lines
def _f(v: float, digits: int = 1) -> str:
    return f"{v:.{digits}f}"


def _repeat_loss(returning: dict[str, Any] | None) -> bool:
    return bool(returning and returning.get("last_outcome") == "los" and returning.get("same_scenario", True))


def opening_lines(craft: dict[str, Any], returning: dict[str, Any] | None = None) -> list[tuple[int, Segment]]:
    """The first traffic after the master alarm, as (loop, line) pairs."""
    if craft.get("scenario") != 2:
        return [(1, Segment(opening_callout(craft, returning)))]
    prefix = "Same signature as your last shift, FLIGHT. " if _repeat_loss(returning) else ""
    # GNC and FIDO disagree on purpose: FLIGHT has to cut in. Each line opens differently so that
    # an interrupt's utteranceUntilInterrupt can only match the line that was actually playing.
    return [
        (1, Segment(
            f"{prefix}FLIGHT, GNC. Master alarm. Quad Charlie has a jet stuck on. Roll rate {_f(craft['roll_rate'])} degrees a second "
            f"and climbing, Charlie helium {craft['he_c']:.0f} psi and falling. Recommend isolate Manifold C, then verb 37, noun 41 "
            "to the aux bank. AGC is loop 4."
        )),
        (2, Segment(
            "Negative, FLIGHT, FIDO disagrees. My tracking reads a tank vent, not a jet. Do not isolate Charlie, "
            "you'll lose roll authority before midcourse. Hold it with the opposing jets."
        )),
        (1, Segment("Charlie's helium is the only one dropping, FLIGHT. Cut him off and make the call.")),
    ]


def opening_callout(craft: dict[str, Any], returning: dict[str, Any] | None = None) -> str:
    prefix = ""
    if _repeat_loss(returning):
        prefix = "Same signature as your last shift, FLIGHT. "
    return (
        f"{prefix}FLIGHT, EECOM. Master alarm. Cryo Tank 2 pressure is falling hard, O2 reserve {_f(craft['o2'])} percent and venting. "
        f"Main Bus B undervolt, {_f(craft['bus_b'])} volts and sagging, Fuel Cell 2 is shorted. "
        "Recommend verb 21, noun 02 on the AGC to isolate Cryo-2, then verb 25, noun 08 to shed Bus B. AGC is loop 4."
    )


def greeting(returning: dict[str, Any] | None, scenario: int = 1) -> str:
    officers = "GNC and FIDO" if scenario == 2 else "EECOM"
    if returning:
        calls = returning.get("calls", 1)
        debrief = returning.get("debrief") or "No debrief on file."
        return f"Welcome back, FLIGHT. Shift {calls + 1}. Last debrief: {debrief} Helios-4 is in trouble again. Stand by for {officers}."
    if scenario == 2:
        return "Helios Loop. You are FLIGHT on the Mission Control voice loop. Helios-4 is tumbling in lunar orbit. Stand by for GNC and FIDO."
    return "Helios Loop. You are FLIGHT on the Mission Control voice loop. Helios-4 is in lunar orbit and in trouble. Stand by for EECOM."


def checkin(loop: int, craft: dict[str, Any], lang: str = "en-US") -> list[Segment]:
    if loop == 1 and craft.get("scenario") == 2:
        return [Segment("GNC on loop, FLIGHT. Go.")]
    if loop == 2 and craft.get("scenario") == 2:
        return [Segment("FIDO, go ahead FLIGHT.")]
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


def _rcs_next_step(c: dict[str, Any]) -> str:
    if not c["manifold_c_isolated"]:
        return "Isolate Manifold C, then verb 37, noun 41, pound to hand attitude to the aux bank."
    if not c["aux_bank"]:
        gate = "" if c["flight_cut_in"] else " The AGC wants your cut-in first: talk over the loop."
        return f"Key verb 37, noun 41, then pound on the AGC.{gate}"
    return "The aux bank has attitude. Watch the rates come down."


def _rcs_reply(plan: TurnPlan) -> list[Segment]:
    c, a = plan.craft, plan.actions
    snap = "Copy, FLIGHT. " if plan.snap else ""
    roll = _f(c["roll_rate"])
    isolated, aux = c["manifold_c_isolated"], c["aux_bank"]
    trend = " and climbing" if not isolated else (", coming down" if aux else ", holding")
    if plan.loop == 4:
        return [Segment("AGC. Voice not accepted on loop 4. Key verb, noun, then pound. Star clears, star on empty returns.")]
    if plan.intent == "hold" and plan.loop in (2, 3):
        return [Segment(hold_line(plan.actions.get("hold", ""), plan.lang), plan.lang)]
    if plan.loop == 3:
        return [_rcs_claire(plan)]
    if plan.intent == "wrong_quad":
        name = {"A": "Alpha", "B": "Bravo", "D": "Delta"}.get(a.get("quad", ""), "That")
        return [Segment(f"{snap}Negative, FLIGHT. Quad {name} is healthy. Charlie is the one bleeding helium. Isolate Manifold C.")]
    if plan.intent == "which":
        return [Segment(f"{snap}Which manifold, FLIGHT? My board says Charlie.")]
    if plan.loop == 2:
        if a.get("isolated"):
            return [Segment(f"{snap}FIDO. Copy, your call. Charlie is isolating, roll holding at {roll}. I withdraw the vent call.")]
        if not isolated:
            return [Segment(f"{snap}FIDO. I still read a tank vent, FLIGHT. Close Charlie and I'm short a roll quad at midcourse.")]
        if not aux:
            return [Segment(f"{snap}FIDO. My vent call was wrong. Roll went flat at {roll} when Charlie closed. Concur GNC, go aux.")]
        return [Segment(f"{snap}FIDO. Rates coming down through {roll}. Midcourse attitude is recoverable.")]
    if a.get("isolated"):
        return [Segment(f"{snap}Manifold C closed. Charlie's jet is quiet, roll holding at {roll}. {_rcs_next_step(c)}")]
    if plan.intent == "isolate":
        return [Segment(f"{snap}Manifold C is already closed. {_rcs_next_step(c)}")]
    if plan.intent == "hold":
        tail = f"Charlie is still firing, roll {roll} and climbing." if not isolated else f"Roll {roll}{trend}."
        return [Segment(f"{hold_line(plan.actions.get('hold', ''))} {tail}")]
    if plan.intent == "recommend":
        return [Segment(f"{snap}{_rcs_next_step(c)}")]
    return [Segment(
        f"{snap}Roll {roll} degrees a second{trend}. Charlie helium {c['he_c']:.0f} psi, "
        f"RCS prop {c['rcs_prop']:.0f} percent. {_rcs_next_step(c)}"
    )]


def _rcs_claire(plan: TurnPlan) -> Segment:
    c, a = plan.craft, plan.actions
    roll = _f(c["roll_rate"])
    isolated, aux = c["manifold_c_isolated"], c["aux_bank"]
    if plan.lang == "fr-FR":
        if a.get("isolated"):
            text = f"Compris, FLIGHT. Collecteur C fermé. Le propulseur s'est tu, on tourne encore à {roll}."
        elif plan.intent in ("wrong_quad", "which"):
            text = "Négatif, FLIGHT. C'est le collecteur C qui fuit. Confirmez le collecteur C."
        elif aux:
            text = f"La banque auxiliaire allume. Le roulis descend à {roll}."
        elif isolated:
            text = f"Collecteur C fermé. On tourne à {roll}, en attente de la banque auxiliaire."
        else:
            text = f"Houston, on tourne à {roll} degrés par seconde! Quel collecteur on ferme?"
        return Segment(text, "fr-FR")
    if a.get("isolated"):
        return Segment(f"Copy, FLIGHT, Manifold C closed. The thruster's quiet, still rolling at {roll}.")
    if plan.intent in ("wrong_quad", "which"):
        return Segment("Negative, FLIGHT. Our panel shows Charlie bleeding down. Confirm Manifold C.")
    if aux:
        return Segment(f"Helios. Aux bank is firing, roll coming down through {roll}.")
    if isolated:
        return Segment(f"Helios. Charlie is closed, still rolling at {roll}. Standing by for the aux bank.")
    if plan.intent == "calm":
        return Segment(f"Copy, breathing. Watching the gimbal angles, roll is {roll}.")
    return Segment(f"Houston, Helios. We're rolling {roll} degrees a second and the Moon keeps sweeping past the window. Which manifold do we close?")


def mock_reply(plan: TurnPlan, claire_rattled: bool) -> list[Segment]:
    c = plan.craft
    if c.get("scenario") == 2:
        return _rcs_reply(plan)
    snap = "Copy, FLIGHT. " if plan.snap else ""
    if plan.intent == "hold":
        return [Segment(hold_line(plan.actions.get("hold", ""), plan.lang), plan.lang)]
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
    for raw, fixed in (("tei", "TEI"), ("o2", "O2"), ("cryo-2", "Cryo-2"), ("bus-b", "Bus B"), ("rcs", "RCS")):
        text = re.sub(rf"\b{re.escape(raw)}\b", fixed, text, flags=re.I)
    return text


def agc_readback(result: dict[str, Any]) -> str:
    code = result["code"]
    if result["kind"] in ("executed", "already"):
        spec = ALL_CODES[code]
        return f"AGC. Verb {spec['verb']}, noun {spec['noun']}. {_spoken_caps(result['message'])}"
    if result["kind"] == "interlock" and "TWO-PERSON" in result["message"]:
        return f"AGC. Program alarm. Two-person control. {result['missing'][0].capitalize()}."
    if result["kind"] == "interlock":
        name = "RCS transfer interlock" if code == "3741" else "TEI interlock"
        return f"AGC. Program alarm. {name}. " + ", ".join(m.title() for m in result["missing"]) + "."
    if result["kind"] == "complete":
        return "AGC. Mission closed."
    return "AGC. Operator error. Verb noun not recognized. Rekey."


_DIGIT_WORDS = "zero one two three four five six seven eight nine".split()


def spoken_snapshot(number: str) -> str:
    """"042" -> "zero four two", so every TTS voice reads it digit by digit."""
    return " ".join(_DIGIT_WORDS[int(d)] for d in number)


def proposal_line(number: str, co2: float, bus_b: float, dv_margin: float, gimbal: int) -> str:
    tango = spoken_snapshot(number)
    return (
        f"FIDO. Two-person control, FLIGHT. Snapshot Tango {tango}: cabin CO2 {co2:.1f}, Bus B {bus_b:.1f} volts, "
        f"delta-V {dv_margin:.1f}. TEI is verb 37, noun 42, gimbal {gimbal}. Read back: confirm TEI burn, snapshot {tango}."
    )


def readback_line(reason: str, number: str, second_required: bool) -> str:
    tango = spoken_snapshot(number) if number else ""
    if not reason:
        key = (
            "Second authorizer, key verb 37, noun 42 and pound."
            if second_required
            else "To authorize, press 4 for the AGC, then verb 37, noun 42 and pound."
        )
        return f"FIDO. Readback matches Tango {tango}. {key}"
    if reason == "SNAPSHOT NUMBER NOT QUOTED":
        return f"FIDO. Quote the snapshot, FLIGHT: confirm TEI burn, snapshot {tango}."
    return f"FIDO. Negative, FLIGHT. That is not the current snapshot. Current is Tango {tango}."


def splashdown_line(lang: str) -> Segment:
    if lang == "fr-FR":
        return Segment("Houston, Helios. Allumage terminé, nous rentrons à la maison. Merci, FLIGHT. Équipage sain et sauf.", "fr-FR")
    return Segment("Houston, Helios. Burn complete, we're on the free-return. Good work, FLIGHT. Crew safe, see you at splashdown.")


def recovery_lines(craft: dict[str, Any], lang: str) -> list[tuple[int, Segment]]:
    """Closing traffic for Scenario 02 once the auxiliary bank has nulled the roll."""
    gnc = Segment(f"FLIGHT, GNC. Rates nulled, {_f(craft['roll_rate'], 2)} degrees a second on the aux bank. Nice call.")
    if lang == "fr-FR":
        crew_line = Segment("Houston, Helios. C'est stable, les étoiles ne bougent plus. Merci, FLIGHT.", "fr-FR")
    else:
        crew_line = Segment("Houston, Helios. We're steady and the stars stopped moving. Thank you, FLIGHT.")
    return [(1, gnc), (3, crew_line)]


def los_line(reason: str) -> Segment:
    rcs = {"roll_rate": "roll past twelve degrees a second, gimbal lock", "rcs_prop": "RCS propellant exhausted"}
    if reason in rcs:
        return Segment(f"GNC. FLIGHT, {rcs[reason]}. We've lost the high-gain. Loss of signal. Call back in to fly it again.")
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
        "roll_rate": f"FLIGHT, GNC. Roll {_f(craft['roll_rate'])} degrees a second, we're closing on gimbal lock.",
        "rcs_prop": f"FLIGHT, GNC. RCS propellant down to {craft['rcs_prop']:.0f} percent.",
        "he_c": f"FLIGHT, GNC. Charlie helium {craft.get('he_c', 0):.0f} psi, that tank is nearly gone.",
    }.get(ch)
    return Segment(msg) if msg else None
