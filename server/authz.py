"""Two-person control for the TEI burn.

A burn needs two acts bound to one immutable telemetry snapshot: a spoken
readback that quotes the snapshot, then the keypad authorization ``3742#``.
In two-person mode the keypad act must come from a second authorizer. Telemetry
drifting past tolerance, age, or a newer snapshot voids the readback. Pure and
deterministic apart from the wall-clock stamp on the seal.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

from .audit import digits_of
from .spacecraft import MET_START, Spacecraft, format_met

CRITICAL_CODE = "3742"
SNAPSHOT_TTL = 90.0  # mission seconds a snapshot may be flown on
GIMBAL = 314
# How far each channel may move the unsafe way before a snapshot is stale. Improvement never voids it.
DRIFT_LIMITS = (
    ("co2", "CABIN CO2", 0.5, 1),
    ("bus_b", "BUS B", 0.3, -1),
    ("o2", "O2 RESERVE", 1.5, -1),
    ("dv_margin", "DELTA-V", 1.0, -1),
)
FLAGS = ("cryo_isolated", "bus_shed", "scrubber_rigged", "capcom_go")
VIA_NAMES = {"caller": "FLIGHT CALLER KEYPAD", "co-pilot": "SECOND AUTHORIZER (CO-PILOT)"}

_SNAPSHOT_WORD = re.compile(r"\b(?:read ?back|snap ?shot|snap|tango|instantan[ée])\b", re.I)
_CONFIRM = re.compile(r"\b(?:confirm\w*|read ?back|copy|affirm\w*|authori[sz]\w*|approv\w*|concur\w*|verif\w*|go|confirme\w*)\b", re.I)
_BURN = re.compile(r"\b(?:burn|tei|allumage|3742|37\D{0,8}42|thirty[- ]seven)\b", re.I)
_QUESTION = re.compile(r"^\W*(?:should|shall|do (?:we|i|you)|is|are|why|what|which|would|if|can|could|did)\b", re.I)
_NUMBER_WORD = (
    r"(?:\d+|zero|oh|o|one|two|three|four|five|fife|six|seven|eight|nine|niner|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
    r"z[ée]ro|un|deux|trois|quatre|cinq|sept|huit|neuf)"
)
_QUOTED = re.compile(
    rf"\b(?:snap ?shot|snap|tango|instantan[ée])\b[\s,:#-]*(?:number\b[\s,:-]*)?(?:tango\b[\s,:-]*)?(?:t[\s-]?(?=\d))?"
    rf"((?:{_NUMBER_WORD}\b[\s,-]*)+)",
    re.I,
)


def short_hash(*parts: Any, groups: int = 3) -> str:
    """``9F3A:21C4:D0E1``: grouped, so no export pattern can mistake it for a number."""
    digest = hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest().upper()
    return ":".join(digest[i : i + 4] for i in range(0, groups * 4, 4))


def burn_ready(craft: Spacecraft) -> bool:
    """Every physical interlock on ``3742`` is green; two-person control is what remains."""
    return (
        craft.scenario == 1
        and craft.outcome == "active"
        and craft.cryo_isolated
        and craft.bus_shed
        and craft.capcom_go
        and craft.dv_margin >= 1.0
    )


def quoted_snapshot(text: str) -> str:
    """The snapshot number FLIGHT quoted ("042" from "snapshot zero four two"), else ""."""
    matches = list(_QUOTED.finditer(text or ""))
    if len(matches) != 1:
        return ""
    m = matches[0]
    if re.match(r"(?:hundred|thousand|cent|mille)\b", text[m.end():], re.I):
        return ""  # do not treat "one hundred" as snapshot 001
    return digits_of(re.findall(rf"\b{_NUMBER_WORD}\b", m.group(1), re.I))[0]


def quotes(quoted: str, number: str) -> bool:
    """"042" or "42" name snapshot 042, and so does "042" run into the verb and noun."""
    return quoted in (number, str(int(number)), number + CRITICAL_CODE)


def is_readback(text: str) -> bool:
    """A confirmation that reads the burn back against a snapshot (questions are not)."""
    return bool(_SNAPSHOT_WORD.search(text) and _CONFIRM.search(text) and _BURN.search(text) and not _QUESTION.match(text) and "?" not in text)


@dataclass(frozen=True)
class Snapshot:
    """The telemetry a burn is authorized against. Immutable; its id carries a hash of its content."""

    id: str
    number: str  # mission seconds since the alarm, as read aloud
    met: float
    o2: float
    bus_b: float
    co2: float
    dv_margin: float
    gimbal: int
    flags: dict[str, bool]
    digest: str

    @classmethod
    def capture(cls, craft: Spacecraft, session_id: str, after: int = -1) -> "Snapshot":
        number = f"{max(int(craft.met - MET_START), after + 1):03d}"
        values = {k: round(getattr(craft, k), 1) for k, *_ in DRIFT_LIMITS}
        flags = {k: bool(getattr(craft, k)) for k in FLAGS}
        digest = short_hash(session_id, number, round(craft.met, 1), values, GIMBAL, flags, groups=4)
        return cls(f"SNAP-T{number}-{digest[:4]}", number, craft.met, gimbal=GIMBAL, flags=flags, digest=digest, **values)

    def stale_reason(self, craft: Spacecraft) -> str:
        """Why this snapshot can no longer authorize a burn, or ""."""
        if any(bool(getattr(craft, k)) != v for k, v in self.flags.items()):
            return "PROCEDURE STATE CHANGED"
        for key, name, limit, unsafe in DRIFT_LIMITS:
            if (getattr(craft, key) - getattr(self, key)) * unsafe > limit:
                return f"{name} DRIFTED PAST TOLERANCE"
        if craft.met - self.met > SNAPSHOT_TTL:
            return f"OLDER THAN {SNAPSHOT_TTL:.0f} SECONDS"
        return ""

    def line(self) -> str:
        return (
            f"{self.id} · CO2 {self.co2:.1f} mmHg · BUS B {self.bus_b:.1f} V · "
            f"ΔV {self.dv_margin:.1f} m/s · GIMBAL {self.gimbal}°"
        )


class TwoPerson:
    """One attempt's authorization: the current snapshot, its voice readback and the seal."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        data = data or {}
        snap = data.get("snapshot")
        self.snapshot: Snapshot | None = Snapshot(**snap) if snap else None
        self.readback: dict[str, Any] | None = data.get("readback")
        self.seal: dict[str, Any] | None = data.get("seal")
        self.second_required: bool = bool(data.get("second_required"))
        self.last_number: int = int(data.get("last_number", -1))

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot": asdict(self.snapshot) if self.snapshot else None,
            "readback": self.readback,
            "seal": self.seal,
            "second_required": self.second_required,
            "last_number": self.last_number,
        }

    def propose(self, craft: Spacecraft, session_id: str) -> Snapshot:
        """A fresh snapshot. It voids any earlier readback."""
        self.snapshot = Snapshot.capture(craft, session_id, self.last_number)
        self.last_number = int(self.snapshot.number)
        self.readback = None
        return self.snapshot

    def revoke(self) -> bool:
        """FLIGHT called a hold: the snapshot and its readback are dead."""
        live = self.seal is None and self.snapshot is not None
        if live:
            self.snapshot = self.readback = None
        return live

    def read_back(self, text: str, craft: Spacecraft, turn: int) -> str:
        """Step 1. Returns "" when the readback is bound to the current snapshot, else why not."""
        snap = self.snapshot
        if snap is None:
            return "NO SNAPSHOT PROPOSED"
        if reason := snap.stale_reason(craft):
            return reason
        quoted = quoted_snapshot(text)
        if not quoted:
            return "SNAPSHOT NUMBER NOT QUOTED"
        if not quotes(quoted, snap.number):
            return "WRONG SNAPSHOT NUMBER"
        self.readback = {
            "snapshot_id": snap.id,
            "hash": short_hash(snap.id, " ".join(text.lower().split()), turn),
            "turn": turn,
            "met": format_met(craft.met),
        }
        return ""

    def refusal(self, craft: Spacecraft, via: str, snapshot_id: str = "") -> str:
        """Why the keypad authorization is refused, or "" when it matches the readback's snapshot."""
        snap = self.snapshot
        if snap is None or self.readback is None or self.readback["snapshot_id"] != snap.id:
            return "NO VOICE READBACK"
        if snapshot_id and snapshot_id != snap.id:
            return "STALE SNAPSHOT"
        if reason := snap.stale_reason(craft):
            return f"STALE SNAPSHOT, {reason}"
        if self.second_required and via != "co-pilot":
            return "SECOND AUTHORIZER REQUIRED"
        return ""

    def authorize(self, craft: Spacecraft, via: str) -> dict[str, Any]:
        """Step 2. Seal the burn; call only after ``refusal`` returned ""."""
        snap, readback = self.snapshot, self.readback
        assert snap and readback
        at = {"met": format_met(craft.met), "utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        self.seal = {
            "snapshot_id": snap.id,
            "snapshot": snap.line(),
            "snapshot_digest": snap.digest,
            "readback_hash": readback["hash"],
            "readback_turn": readback["turn"],
            "readback_met": readback["met"],
            "code": CRITICAL_CODE,
            "via": via,
            "via_name": VIA_NAMES[via],
            "mode": "two-person" if via == "co-pilot" else "single-caller",
            "auth_met": at["met"],
            "auth_utc": at["utc"],
            "match_verified": True,
            "seal": short_hash(snap.digest, readback["hash"], via, at),
        }
        return self.seal

    def view(self, craft: Spacecraft) -> dict[str, Any]:
        """What the console shows. No secrets: the co-pilot token never appears here."""
        stale = self.snapshot.stale_reason(craft) if self.snapshot and not self.seal else ""
        if self.seal:
            status = "sealed"
        elif self.snapshot is None:
            status = "idle"
        elif stale:
            status = "stale"
        else:
            status = "awaiting_dtmf" if self.readback else "awaiting_readback"
        return {
            "status": status,
            "mode": "two-person" if self.second_required else "single-caller",
            "snapshot": {"id": self.snapshot.id, "number": self.snapshot.number, "line": self.snapshot.line()} if self.snapshot else None,
            "readback": {k: self.readback[k] for k in ("hash", "turn", "met")} if self.readback else None,
            "seal": self.seal,
            "stale_reason": stale,
        }
