"""Negation guard: an order FLIGHT said *not* to fly must never move the spacecraft.

``negated_order`` runs before any keyword can trigger a command. It is deterministic
and errs toward holding: a wrongly held order is repeated in two seconds, a wrongly
flown one cannot be taken back.
"""
from __future__ import annotations

import re

# Reassurance and poll phrasing that contains a "no" but negates no order.
_IDIOMS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(p), r)
    for p, r in (
        (r"\bgo(?:\s*/\s*|\s+or\s+|[\s-]+)no[\s-]?go\b", "go"),
        (r"\b(?:do not|don't|no need to) (?:worry|panic|delay|hesitate|stop)\b(?: to| and| about it)?", " "),
        (r"\b(?:do not|don't) wait\b(?! (?:on|for|until|till|to see))(?: to| and)?", " "),
        (r"\b(?:do not|don't) forget(?: to)?\b", " "),
        (r"\b(?:no problem|no worries|no sweat|no time to (?:waste|lose)|without delay|no delay)\b", " "),
        (r"\b(?:do not|don't|can't|cannot) (?:copy|hear|read)\b|\bnegative copy\b|\bno joy\b", " "),  # "say again"
        (r"\b(?:why (?:don't|do not)|can't|cannot|shouldn't) (?:you|we)(?: just)?\b|\bwhy not\b", " "),  # a suggestion
        (r"\b(?:can't|cannot) wait to\b", " "),
        (r"\b(?:ne (?:t' ?|vous )?|t' ?)inqui[eè]te[sz]? pas\b|\bne paniqu\w+ pas\b|\bn' ?(?:aie[sz]?|ayez) pas peur\b", " "),
        (r"\b(?:pas de (?:panique|probl[eè]me|souci)|c'est pas grave|pas grave|n' ?oubli\w+ pas(?: de)?)\b", " "),
    )
)
_CUE = re.compile(
    r"\b(?:do not|don'?t|never|not|no|negative|cancel\w*|abort\w*|stop\w*|wait\w*|hold(?:ing)?|belay\w*|stand(?:ing)? down|"
    r"avoid\w*|refrain|cannot|can't|won't|shouldn't|mustn't|wouldn't|delay\w*|postpone\w*|forget\w*|skip\w*|quit\w*|pause\w*|instead of|rather than|hands off|"
    r"scrub(?= (?:the|that|this|it|tei|burn)\b)|leave(?=[^,.]*\balone\b)|"
    r"ne|pas|jamais|non(?!-)|arr[eê]te[zrs]?|annule[zrs]?|attend\w*|stoppe[zrs]?|laisse[zr]? tomber)\b|\bn'"
)
# A negation still looking for its verb: "Do not, under any circumstances, build it".
_DANGLING = re.compile(r"(?:\b(?:do not|don't|never|not)|\bunder no circumstances)\W*$")
# Speech-to-text puts a full stop wherever FLIGHT paused: "Do not. Build the adapter."
_DANGLING_ACROSS = re.compile(r"(?:\b(?:do not|don't|never)|\bunder no circumstances)\s*$")
_VERBS = (
    r"rig\w*|buil[dt]\w*|construct\w*|mak(?:e|ing)|fabricat\w*|install\w*|tap(?:e|ed|ing)|fit(?:ted|ting)?|configur\w*|"
    r"burn\w*|execut\w*|ignit\w*|fir(?:e|ed|ing)|isolat\w*|close[sd]?|closing|shut\w*|secur\w*|open\w*|purg\w*|shed\w*|"
    r"transfer\w*|do (?:it|that)|go ahead|go|poll|proceed\w*|continu\w*|start\w*|kill\w*|cut off|"
    r"construis\w*|fabriqu\w*|bricol\w*|branch\w*|scotch\w*|allum\w*|isole[zrs]?|ferm\w*|coupe[zrs]?|lance[zrs]?|faites|fais|touche[zrs]?"
)
# Objects that are an order on their own: "hold off on the adapter".
_OBJECTS = (
    r"adapt\w*|bypass\w*|lioh|lithium|scrubber|filter|canisters?|cartridges?|filtre|cartouches?|"
    r"manifold|quad|collecteur|charlie|tei|burn|allumage|pouss[ée]e|purge|3742|snap ?shot|read ?back"
)
_COMMAND = re.compile(rf"\b(?:{_VERBS}|{_OBJECTS})\b")
# "it isn't rigged" and "we have no adapter" report the state of things; they order nothing.
_PARTICIPLE = re.compile(r"(?:rigged|built|installed|made|fitted|taped|bypassed|isolated|closed|shut|shed|executed|vented|purged|configured)$")
_REPORTING = re.compile(r"(?:\b(?:is|are|was|were|be|been|has|have|had)\b|\b(?:isn|aren|wasn|hasn|haven)'t|'s|'re)(?: (?:not|still|yet|been))*\s*$")
_LACKING = re.compile(r"\b(?:there(?:'s| is| are)|we(?: have|'ve)|you(?: have|'ve)|i(?: have|'ve)|got|have|has) no (?:[\w-]+ )?$")
_RETRACT = re.compile(r"\b(?:belay (?:that|my last)|cancel that|scratch that|strike that|disregard|never ?mind|not yet|annule[zr]? (?:ça|cela|ca))\b")
_FLAT_NO = re.compile(r"^\W*(?:no|non|nope|negative|no way|not a chance|(?:absolutely|definitely) not)\W*$")  # "...the adapter? Negative."
_CUE_ONLY = re.compile(
    r"^\W*(?:(?:flight|claire|capcom|eecom|gnc|fido|helios|okay|ok|actually|no|negative)\W+)*"
    r"(?:stop|abort|cancel|belay|hold|stand down|wait|do not|don't)(?: (?:that|it|everything|my last|the last|on|up|off|one))*\W*$"
)
_SENTENCE = re.compile(r"[.!?;]+")
# "stop the CO2 by rigging it" orders the rigging: a "by ...ing" method starts its own clause.
_CLAUSE = re.compile(r",|:|—|–| - |\b(?:but|instead(?! of)|however|mais|plut[oô]t)\b|\bby(?= \w+ing\b)")

# How the acknowledgment names what is being held, most specific first: (key, words, English, French).
_TARGETS: tuple[tuple[str, str, str, str], ...] = (
    ("purge", r"purg", "the fuel cell purge", "pas de purge"),
    ("lioh", r"lioh|lithium|scrubber|adapt|bypass|filt|cartouche|cartridge|canister", "the LiOH adapter", "on ne touche pas à l'adaptateur"),
    ("manifold", r"manifold|quad|collecteur|charlie", "Manifold C isolation", "on ne ferme pas le collecteur C"),
    ("transfer", r"\baux|transfer", "the aux bank transfer", "pas de transfert"),
    ("burn", r"burn|\btei\b|ignit|engine|allum|pouss|\bgo\b|\bpoll\b|3742|snap ?shot|read ?back", "the TEI burn", "pas d'allumage"),
    ("bus", r"\bbus\b|\bload\b|fuel cell|shed", "the Bus B load shed", "on garde le bus B"),
    ("cryo", r"cryo|\btank\b|valve|vent", "the Cryo-2 isolation", "on ne touche pas au cryo"),
)
ORDER = "order"  # held, but no particular system named


def _normalise(text: str) -> str:
    t = (text or "").lower().replace("\u2019", "'").replace("n'", "n' ")
    t = re.sub(r"(?<=[a-z])n' ", "n'", t)  # only French elision splits: "don't" and "can't" stay whole
    for pattern, replacement in _IDIOMS:
        t = pattern.sub(replacement, t)
    return re.sub(r"\s+", " ", t).strip()


def _target(*where: str) -> str:
    for text in where:
        for key, words, _, _ in _TARGETS:
            if re.search(words, text):
                return key
    return ORDER


def negated_order(text: str) -> str:
    """What FLIGHT just said not to do (a key for ``held_name``), or "" when nothing is negated."""
    t = _normalise(text)
    ordered = False  # a command has been heard, so a later "belay that" refers to it
    previous = ""  # the sentence before, in case its "don't" is still looking for a verb
    for sentence in filter(str.strip, _SENTENCE.split(t)):
        carried = bool(previous and _DANGLING_ACROSS.search(previous))
        previous = sentence.strip()
        for clause in _CLAUSE.split(sentence):
            clause = clause.strip()
            if _CUE_ONLY.match(clause):
                return _target(t)
            if ordered and (_RETRACT.search(clause) or _FLAT_NO.match(clause)):
                return _target(t)
            for m in _COMMAND.finditer(clause):
                before = clause[: m.start()]
                if (_PARTICIPLE.search(m.group()) and _REPORTING.search(before)) or _LACKING.search(before):
                    continue
                # The cue has to come first, but may look ahead: "leave the adapter alone".
                cue = _CUE.search(clause)
                if carried or (cue and cue.start() < m.start()):
                    return _target(clause, t)
                ordered = True
            carried = carried or bool(_DANGLING.search(clause))
    if ordered and _RETRACT.search(t):
        return _target(t)
    return ""


def held_name(key: str, lang: str = "en-US") -> str:
    """"the LiOH adapter", or the French clause Claire uses. "" for an unnamed order."""
    french = lang.startswith("fr")
    return next((fr if french else en for k, _, en, fr in _TARGETS if k == key), "")


def hold_line(key: str, lang: str = "en-US") -> str:
    name = held_name(key, lang)
    if lang.startswith("fr"):
        return f"Compris, FLIGHT. {name[0].upper() + name[1:] if name else 'On attend'} — rien ne change."
    return f"Copy Flight, holding off on {name} — state unchanged." if name else "Copy Flight, holding — state unchanged."


__all__ = ["negated_order", "held_name", "hold_line", "ORDER"]
