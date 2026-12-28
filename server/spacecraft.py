"""Deterministic Helios-4 spacecraft physics engine (Scenario 01, Cryo O2 bus drop).

``Spacecraft`` is also the base class for other scenarios (see ``rcs.py``).
Pure Python, no I/O. Every mutation goes through ``advance(dt)`` (time-based
drift) or a command method (``execute_code``, ``rig_scrubber``,
``capcom_confirm``). Integration runs in fixed 0.5 s sub-steps so identical
inputs always give identical telemetry, regardless of how the caller slices
time.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, ClassVar

MET_START = 104 * 3600 + 12 * 60 + 8  # MET 104:12:08
STEP = 0.5
HISTORY_LEN = 64
SAMPLE_EVERY = 5.0  # mission seconds between sparkline samples

# Per-second rates.
O2_LEAK_RATE = 0.11  # % per s while Cryo Tank 2 vents
O2_CREW_RATE = 0.004  # % per s metabolic draw once isolated
BUS_SAG_RATE = 0.010  # V per s while Fuel Cell 2 short loads Main Bus B
BUS_RECOVER_RATE = 0.15  # V per s after load shed
BUS_NOMINAL = 27.4
BUS_SHED_STEP = 1.2  # immediate recovery when non-essential load drops off
CO2_RISE_RATE = 0.016  # mmHg per s without the LiOH bypass
CO2_SCRUB_RATE = 0.05  # mmHg per s once the bypass is rigged
CO2_FLOOR = 2.0
DV_DRIFT_RATE = 0.06  # m/s of margin lost per s while the venting O2 pushes the stack

# Redlines.
O2_REDLINE = 0.0
BUS_REDLINE = 21.0
CO2_REDLINE = 15.0
DV_REDLINE = 0.0
TEI_DV_REQUIRED = 38.4  # m/s consumed by the free-return TEI burn

# Margins reported on the flight director debrief. They never decide the outcome here.
O2_PSI_PER_PERCENT = 20.0  # venting tank: pressure tracks remaining quantity
CABIN_COOL_POWERED = 0.01  # degF per s while the sagging bus still feeds the heaters
CABIN_COOL_SHED = 0.025  # degF per s once the heater load is shed
ROLL_VENTING = 0.4  # deg/s of vent torque the autopilot cannot fully null
ROLL_TRIMMED = 0.1
PROP_TRIM_RATE = 0.01  # % per s of RCS propellant spent countering the vent

SUCCESS_OUTCOMES = ("splashdown", "recovered")

# (caution, warning) thresholds. For O2/bus/dv lower is worse; for CO2 higher is worse.
THRESHOLDS = {
    "o2": (25.0, 15.0),
    "bus_b": (24.0, 22.5),
    "co2": (10.0, 13.0),
    "dv_margin": (25.0, 10.0),
}

CODES: dict[str, dict[str, str]] = {
    "2102": {"verb": "21", "noun": "02", "label": "ISOLATE CRYO-2", "source": "EECOM"},
    "2508": {"verb": "25", "noun": "08", "label": "SHED BUS-B LOAD", "source": "EECOM"},
    "3742": {"verb": "37", "noun": "42", "label": "EXECUTE TEI BURN", "source": "FIDO"},
}


def format_met(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:03d}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def level(channel: str, value: float) -> str:
    caution, warning = THRESHOLDS[channel]
    if channel == "co2":
        if value >= warning:
            return "warning"
        return "caution" if value >= caution else "nominal"
    if value <= warning:
        return "warning"
    return "caution" if value <= caution else "nominal"


@dataclass
class DskyResult:
    ok: bool
    code: str
    kind: str  # executed | already | opr_err | interlock | complete
    label: str = ""
    message: str = ""
    missing: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Spacecraft:
    # Channels with caution/warning levels and sparkline history.
    CHANNELS: ClassVar[tuple[str, ...]] = tuple(THRESHOLDS)
    CODES: ClassVar[dict[str, dict[str, str]]] = CODES
    # completed_at keys for ledger steps 01-03, so the debrief can time-stamp the checklist.
    STEP_KEYS: ClassVar[tuple[str, str, str]] = ("2102", "2508", "3742")

    scenario: int = 1
    met: float = float(MET_START)
    o2: float = 41.6
    bus_b: float = 26.1
    co2: float = 7.4
    dv_margin: float = 58.0
    cabin_temp: float = 70.0
    roll_rate: float = ROLL_VENTING
    rcs_prop: float = 68.0
    initial: dict[str, float] = field(default_factory=dict)
    stress: int = 4
    cryo_isolated: bool = False
    bus_shed: bool = False
    scrubber_rigged: bool = False
    capcom_go: bool = False
    tei_executed: bool = False
    alarm_ack: bool = False
    outcome: str = "active"  # active | splashdown | los
    los_reason: str = ""
    opr_errors: int = 0
    alarms_fired: list[str] = field(default_factory=list)
    history: dict[str, list[float]] = field(default_factory=dict)
    sample_acc: float = 0.0
    completed_at: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.history:
            self.history = {k: [round(getattr(self, k), 2)] for k in self.CHANNELS}
        if not self.initial:
            self.initial = self.margins()

    @property
    def o2_psi(self) -> float:
        return self.o2 * O2_PSI_PER_PERCENT

    def margins(self) -> dict[str, float]:
        """Margins the debrief compares start to finish: five common ones, then this scenario's own."""
        return {
            "o2_psi": round(self.o2_psi, 1),
            "bus_b": round(self.bus_b, 2),
            "cabin_temp": round(self.cabin_temp, 1),
            "roll_rate": round(self.roll_rate, 2),
            "rcs_prop": round(self.rcs_prop, 1),
            **self._own_margins(),
        }

    def _own_margins(self) -> dict[str, float]:
        return {"co2": round(self.co2, 2), "dv_margin": round(self.dv_margin, 1)}

    # ----------------------------------------------------------------- rates
    @property
    def o2_rate(self) -> float:
        return -(O2_CREW_RATE if self.cryo_isolated else O2_LEAK_RATE)

    @property
    def bus_rate(self) -> float:
        if not self.bus_shed:
            return -BUS_SAG_RATE
        return BUS_RECOVER_RATE if self.bus_b < BUS_NOMINAL else 0.0

    @property
    def co2_rate(self) -> float:
        if not self.scrubber_rigged:
            return CO2_RISE_RATE
        return -CO2_SCRUB_RATE if self.co2 > CO2_FLOOR else 0.0

    @property
    def dv_rate(self) -> float:
        return 0.0 if self.cryo_isolated or self.tei_executed else -DV_DRIFT_RATE

    @property
    def trajectory(self) -> str:
        return "free_return" if self.tei_executed else "drift"

    @property
    def master_alarm(self) -> bool:
        if self.outcome == "los":
            return True
        if self.outcome in SUCCESS_OUTCOMES:
            return False
        return (not self.alarm_ack) or any(v == "warning" for v in self.levels().values())

    def levels(self) -> dict[str, str]:
        return {k: level(k, getattr(self, k)) for k in THRESHOLDS}

    # --------------------------------------------------------------- physics
    def advance(self, dt: float) -> list[str]:
        """Advance mission time by ``dt`` seconds. Returns emitted events."""
        events: list[str] = []
        if dt <= 0 or self.outcome != "active":
            return events
        remaining = float(dt)
        while remaining > 1e-9 and self.outcome == "active":
            h = min(STEP, remaining)
            remaining -= h
            self.met += h
            self._step(h)
            self.sample_acc += h
            if self.sample_acc >= SAMPLE_EVERY:
                self.sample_acc -= SAMPLE_EVERY
                self._sample()
            events.extend(self._check_thresholds())
            los = self._check_redlines()
            if los:
                events.append(f"los:{los}")
            else:
                events.extend(self._check_recovery())
        return events

    def _step(self, h: float) -> None:
        """Integrate one fixed sub-step of this scenario's physics."""
        self.o2 = max(0.0, self.o2 + self.o2_rate * h)
        self.bus_b = min(BUS_NOMINAL, self.bus_b + self.bus_rate * h)
        self.co2 += self.co2_rate * h
        if self.scrubber_rigged:
            self.co2 = max(CO2_FLOOR, self.co2)
        self.dv_margin = max(0.0, self.dv_margin + self.dv_rate * h)
        self.cabin_temp -= (CABIN_COOL_SHED if self.bus_shed else CABIN_COOL_POWERED) * h
        self.roll_rate = ROLL_TRIMMED if self.cryo_isolated else ROLL_VENTING
        if not self.cryo_isolated:
            self.rcs_prop = max(0.0, self.rcs_prop - PROP_TRIM_RATE * h)

    def _check_recovery(self) -> list[str]:
        """Scenarios that finish on their own (rates damping out) report it here."""
        return []

    def _sample(self) -> None:
        for k in self.CHANNELS:
            series = self.history.setdefault(k, [])
            series.append(round(getattr(self, k), 2))
            if len(series) > HISTORY_LEN:
                del series[: len(series) - HISTORY_LEN]

    def _check_thresholds(self) -> list[str]:
        out: list[str] = []
        for k, lv in self.levels().items():
            if lv == "nominal":
                continue
            tag = f"{lv}:{k}"
            if tag not in self.alarms_fired:
                self.alarms_fired.append(tag)
                out.append(tag)
        return out

    def _check_redlines(self) -> str:
        reason = ""
        if self.o2 <= O2_REDLINE:
            reason = "o2"
        elif self.bus_b < BUS_REDLINE:
            reason = "bus_b"
        elif self.co2 >= CO2_REDLINE:
            reason = "co2"
        elif self.dv_margin <= DV_REDLINE:
            reason = "dv_margin"
        if reason:
            self.outcome = "los"
            self.los_reason = reason
            self._sample()
        return reason

    # -------------------------------------------------------------- commands
    def _screen_code(self, code: str) -> DskyResult | None:
        """Reject keypad input no procedure in this scenario can accept."""
        if self.outcome != "active":
            return DskyResult(False, code, "complete", message="MISSION CLOSED")
        if code in self.CODES:
            return None
        self.opr_errors += 1
        self.stress = min(10, self.stress + 1)
        msg = "OPR ERR · INCOMPLETE VERB/NOUN" if len(code) != 4 or not code.isdigit() else "OPR ERR · VERB/NOUN NOT RECOGNIZED"
        return DskyResult(False, code, "opr_err", message=msg)

    def execute_code(self, code: str) -> DskyResult:
        code = (code or "").strip()
        rejected = self._screen_code(code)
        if rejected:
            return rejected
        label = self.CODES[code]["label"]
        if code == "2102":
            if self.cryo_isolated:
                return DskyResult(True, code, "already", label, "CRYO-2 VALVE ALREADY CLOSED")
            self.cryo_isolated = True
            self.alarm_ack = True
            self.completed_at["2102"] = self.met
            return DskyResult(True, code, "executed", label, "CRYO-2 ISOLATION VALVE CLOSED · O2 LEAK ARRESTED")
        if code == "2508":
            if self.bus_shed:
                return DskyResult(True, code, "already", label, "BUS-B ALREADY SHED")
            self.bus_shed = True
            self.alarm_ack = True
            self.bus_b = min(BUS_NOMINAL, self.bus_b + BUS_SHED_STEP)
            self.completed_at["2508"] = self.met
            return DskyResult(True, code, "executed", label, "BUS-B NON-ESSENTIAL LOAD SHED · VOLTAGE RECOVERING")
        # 3742: TEI burn, guarded by interlocks.
        missing = []
        if not self.cryo_isolated:
            missing.append("CRYO-2 OPEN")
        if not self.bus_shed:
            missing.append("BUS-B UNSTABLE")
        if not self.capcom_go:
            missing.append("NO CAPCOM GO")
        if missing:
            self.stress = min(10, self.stress + 1)
            return DskyResult(False, code, "interlock", label, "PROG ALARM · TEI INTERLOCK: " + " / ".join(missing), missing)
        if self.dv_margin < 1.0:
            return DskyResult(False, code, "interlock", label, "PROG ALARM · DELTA-V MARGIN EXHAUSTED", ["DV MARGIN"])
        self.tei_executed = True
        self.roll_rate = ROLL_TRIMMED
        self.alarm_ack = True
        self.completed_at["3742"] = self.met
        self.outcome = "splashdown"
        self.stress = max(0, self.stress - 3)
        self._sample()
        return DskyResult(True, code, "executed", label, "TEI BURN COMPLETE · FREE-RETURN CORRIDOR ACQUIRED")

    def rig_scrubber(self) -> bool:
        if self.scrubber_rigged or self.outcome != "active":
            return False
        self.scrubber_rigged = True
        self.completed_at["lioh"] = self.met
        self.stress = max(0, self.stress - 1)
        return True

    def capcom_confirm(self) -> bool:
        """CAPCOM polls the crew for a GO on the TEI burn; needs breathable air first."""
        if self.scrubber_rigged and self.outcome == "active":
            if not self.capcom_go:
                self.completed_at["capcom_go"] = self.met
            self.capcom_go = True
        return self.capcom_go

    # ---------------------------------------------------------------- views
    def ledger(self) -> list[dict[str, Any]]:
        def status(done: bool, ready: bool) -> str:
            return "done" if done else ("ready" if ready else "blocked")

        return [
            {
                "step": "01",
                "title": "Isolate Cryo-2",
                "code": "2102",
                "status": status(self.cryo_isolated, True),
                "checkpoint": f"O2 {self.o2:.1f}% · rate {self.o2_rate * 60:+.2f}%/min",
            },
            {
                "step": "02",
                "title": "Shed Bus-B",
                "code": "2508",
                "status": status(self.bus_shed, True),
                "checkpoint": f"BUS-B {self.bus_b:.1f} V · floor {BUS_REDLINE:.1f} V",
            },
            {
                "step": "03",
                "title": "Execute TEI Burn",
                "code": "3742",
                "status": status(self.tei_executed, self.cryo_isolated and self.bus_shed and self.capcom_go),
                "checkpoint": (
                    f"ΔV margin {self.dv_margin:.1f} m/s · CAPCOM {'GO' if self.capcom_go else 'NO-GO'}"
                    f" · LiOH {'RIGGED' if self.scrubber_rigged else 'MISMATCH'}"
                ),
            },
        ]

    def outcome_label(self) -> str:
        if self.outcome == "splashdown":
            return "CREW SAFE · SPLASHDOWN NOMINAL"
        if self.outcome == "los":
            return "LOSS OF SIGNAL"
        return "CRISIS ACTIVE"

    def debrief(self) -> str:
        met = format_met(self.met)
        if self.outcome == "splashdown":
            return f"Splashdown nominal. TEI burn at MET {met} with {self.dv_margin:.1f} meters per second margin, {self.opr_errors} operator errors."
        if self.outcome == "los":
            cause = {
                "o2": "oxygen reserve ran dry with Cryo Tank 2 still venting",
                "bus_b": "Main Bus B collapsed below 21 volts",
                "co2": "cabin CO2 crossed the 15 millimeter redline",
                "dv_margin": "delta-V margin bled out before the burn",
            }.get(self.los_reason, "the stack was lost")
            return f"Loss of signal at MET {met}: {cause}."
        open_items = [s["title"] for s in self.ledger() if s["status"] != "done"]
        return f"Shift ended at MET {met} with {', '.join(open_items) or 'no items'} still open."

    def rates(self) -> dict[str, float]:
        return {"o2": self.o2_rate, "bus_b": self.bus_rate, "co2": self.co2_rate, "dv_margin": self.dv_rate}

    def redlines(self) -> dict[str, float]:
        return {"o2": O2_REDLINE, "bus_b": BUS_REDLINE, "co2": CO2_REDLINE, "dv_margin": DV_REDLINE}

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.update(
            met_str=format_met(self.met),
            o2_psi=round(self.o2_psi, 1),
            levels=self.levels(),
            master_alarm=self.master_alarm,
            trajectory=self.trajectory,
            rates={k: round(v, 4) for k, v in self.rates().items()},
            ledger=self.ledger(),
            outcome_label=self.outcome_label(),
            redlines=self.redlines(),
        )
        for k in (*self.CHANNELS, "cabin_temp", "roll_rate", "rcs_prop"):
            d[k] = round(d[k], 3)
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Spacecraft":
        names = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in names})
