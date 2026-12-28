"""Scenario 02: Service Module RCS Quad-C jet stuck on.

A thruster on Quad C fails open. The stack rolls faster and faster while Quad C
burns its helium and propellant. FLIGHT has to cut into a GNC/FIDO argument,
order Manifold C isolated by voice, then key V37 N41 to hand attitude control to
the auxiliary thruster bank, which nulls the roll. Vacuum has no damping: after
isolation the roll holds steady until the auxiliary bank fires.

Same fixed-step, deterministic integration as ``spacecraft.Spacecraft``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar

from .spacecraft import BUS_NOMINAL, DskyResult, Spacecraft, format_met

ROLL_START = 3.0  # deg/s
ROLL_ACCEL = 0.05  # deg/s gained per s while the jet is stuck on
ROLL_REDLINE = 12.0  # gimbal lock
ROLL_DAMP = 0.35  # deg/s removed per s by the auxiliary bank
ROLL_FLOOR = 0.2  # deadband of the auxiliary bank
ROLL_NULLED = 0.5  # recovery: roll damped below this
ROLL_SETTLED = 0.4  # declared here, so the readout never rounds up to 0.50
PROP_START = 62.0  # % RCS propellant
PROP_LEAK = 0.18  # % per s through the stuck jet
PROP_AUX = 0.06  # % per s while the auxiliary bank damps
PROP_REDLINE = 20.0  # too little left to damp and hold entry attitude
HE_START = 3250.0  # Quad C helium source pressure, psi
HE_LEAK = 9.0  # psi per s while the jet is open
HE_ABD = 4100.0  # healthy quads A, B, D
O2_PSI_REGULATED = 902.0  # cryo heaters hold healthy tanks at operating pressure

RCS_THRESHOLDS = {  # (caution, warning)
    "roll_rate": (5.0, 8.0),  # higher is worse
    "rcs_prop": (45.0, 30.0),
    "he_c": (2600.0, 2000.0),
    "he_abd": (2600.0, 2000.0),
}

RCS_CODES: dict[str, dict[str, str]] = {
    "3741": {"verb": "37", "noun": "41", "label": "XFER TO AUX RCS BANK", "source": "GNC"},
}

WRONG_QUADS = ("A", "B", "D")


def rcs_level(channel: str, value: float) -> str:
    caution, warning = RCS_THRESHOLDS[channel]
    if channel == "roll_rate":
        if value >= warning:
            return "warning"
        return "caution" if value >= caution else "nominal"
    if value <= warning:
        return "warning"
    return "caution" if value <= caution else "nominal"


@dataclass
class RcsSpacecraft(Spacecraft):
    CHANNELS: ClassVar[tuple[str, ...]] = tuple(RCS_THRESHOLDS)
    CODES: ClassVar[dict[str, dict[str, str]]] = RCS_CODES
    STEP_KEYS: ClassVar[tuple[str, str, str]] = ("cut_in", "manifold_c", "3741")

    scenario: int = 2
    o2: float = 86.0
    bus_b: float = 27.3
    co2: float = 5.1
    cabin_temp: float = 72.0
    stress: int = 5
    roll_rate: float = ROLL_START
    rcs_prop: float = PROP_START
    he_c: float = HE_START
    he_abd: float = HE_ABD
    roll_peak: float = ROLL_START
    flight_cut_in: bool = False
    manifold_c_isolated: bool = False
    aux_bank: bool = False

    @property
    def o2_psi(self) -> float:
        return O2_PSI_REGULATED

    def _own_margins(self) -> dict[str, float]:
        return {"he_c": round(self.he_c, 0)}

    # ----------------------------------------------------------------- rates
    @property
    def jet_stuck(self) -> bool:
        return not self.manifold_c_isolated

    @property
    def damping(self) -> bool:
        return self.aux_bank and self.roll_rate > ROLL_FLOOR

    def rates(self) -> dict[str, float]:
        active = self.outcome == "active"
        roll = ROLL_ACCEL if self.jet_stuck else (-ROLL_DAMP if self.damping else 0.0)
        prop = -PROP_LEAK if self.jet_stuck else (-PROP_AUX if self.damping else 0.0)
        return {
            "roll_rate": roll if active else 0.0,
            "rcs_prop": prop if active else 0.0,
            "he_c": -HE_LEAK if active and self.jet_stuck else 0.0,
            "he_abd": 0.0,
        }

    def levels(self) -> dict[str, str]:
        return {k: rcs_level(k, getattr(self, k)) for k in RCS_THRESHOLDS}

    def redlines(self) -> dict[str, float]:
        return {"roll_rate": ROLL_REDLINE, "rcs_prop": PROP_REDLINE, "he_c": 0.0, "he_abd": 0.0}

    @property
    def trajectory(self) -> str:
        return "free_return" if self.outcome == "recovered" else "drift"

    # --------------------------------------------------------------- physics
    def _step(self, h: float) -> None:
        if self.jet_stuck:
            self.roll_rate = min(ROLL_REDLINE, self.roll_rate + ROLL_ACCEL * h)
            self.rcs_prop = max(0.0, self.rcs_prop - PROP_LEAK * h)
            self.he_c = max(0.0, self.he_c - HE_LEAK * h)
        elif self.damping:
            self.roll_rate = max(ROLL_FLOOR, self.roll_rate - ROLL_DAMP * h)
            self.rcs_prop = max(0.0, self.rcs_prop - PROP_AUX * h)
        self.roll_peak = max(self.roll_peak, self.roll_rate)

    def _check_redlines(self) -> str:
        reason = ""
        if self.roll_rate >= ROLL_REDLINE - 1e-9:
            reason = "roll_rate"
        elif self.rcs_prop <= PROP_REDLINE:
            reason = "rcs_prop"
        if reason:
            self.outcome = "los"
            self.los_reason = reason
            self._sample()
        return reason

    def _check_recovery(self) -> list[str]:
        if not (self.aux_bank and self.roll_rate <= ROLL_SETTLED + 1e-9):
            return []
        self.outcome = "recovered"
        self.completed_at["recovered"] = self.met
        self.stress = max(0, self.stress - 3)
        self._sample()
        return ["recovered:rcs"]

    # -------------------------------------------------------------- commands
    def take_the_loop(self) -> bool:
        """FLIGHT barged in on the GNC/FIDO argument and gave a voice order."""
        if self.flight_cut_in or self.outcome != "active":
            return False
        self.flight_cut_in = True
        self.completed_at["cut_in"] = self.met
        return True

    def isolate_manifold_c(self) -> bool:
        if self.manifold_c_isolated or self.outcome != "active":
            return False
        self.manifold_c_isolated = True
        self.alarm_ack = True
        self.completed_at["manifold_c"] = self.met
        self.stress = max(0, self.stress - 1)
        return True

    def wrong_manifold(self) -> None:
        """A healthy quad was named. GNC stops the crew before the valves move."""
        self.stress = min(10, self.stress + 1)

    def execute_code(self, code: str) -> DskyResult:
        code = (code or "").strip()
        rejected = self._screen_code(code)
        if rejected:
            return rejected
        label = self.CODES[code]["label"]
        if self.aux_bank:
            return DskyResult(True, code, "already", label, "AUX BANK ALREADY HAS ATTITUDE")
        missing = []
        if not self.flight_cut_in:
            missing.append("NO FLIGHT CUT-IN")
        if not self.manifold_c_isolated:
            missing.append("MANIFOLD C OPEN")
        if missing:
            self.stress = min(10, self.stress + 1)
            return DskyResult(False, code, "interlock", label, "PROG ALARM · " + " / ".join(missing), missing)
        self.aux_bank = True
        self.alarm_ack = True
        self.completed_at["3741"] = self.met
        return DskyResult(True, code, "executed", label, "ATTITUDE TRANSFERRED TO AUX BANK · RATES DAMPING")

    # ---------------------------------------------------------------- views
    def ledger(self) -> list[dict[str, Any]]:
        def status(done: bool, ready: bool) -> str:
            return "done" if done else ("ready" if ready else "blocked")

        per_min = self.rates()["he_c"] * 60
        he_trend = f"rate {per_min:+.0f}/min" if per_min else "STEADY"
        return [
            {
                "step": "01",
                "title": "Cut In, Take the Loop",
                "code": "",
                "tag": "BARGE-IN",
                "status": status(self.flight_cut_in, True),
                "checkpoint": f"GNC / FIDO SPLIT · ROLL {self.roll_rate:.1f}°/s",
            },
            {
                "step": "02",
                "title": "Isolate Manifold C",
                "code": "",
                "tag": "VOICE ORDER",
                "status": status(self.manifold_c_isolated, True),
                "checkpoint": f"He C {self.he_c:.0f} psi · {he_trend}",
            },
            {
                "step": "03",
                "title": "Aux Bank Transfer",
                "code": "3741",
                "status": status(self.aux_bank, self.flight_cut_in and self.manifold_c_isolated),
                "checkpoint": f"ROLL {self.roll_rate:.2f}°/s → < {ROLL_NULLED} · RCS {self.rcs_prop:.0f}%",
            },
        ]

    def outcome_label(self) -> str:
        if self.outcome == "recovered":
            return "ATTITUDE RECOVERED · RATES NULLED"
        return super().outcome_label()

    def debrief(self) -> str:
        met = format_met(self.met)
        if self.outcome == "recovered":
            xfer = format_met(self.completed_at.get("3741", self.met))
            errors = f"{self.opr_errors} operator error{'' if self.opr_errors == 1 else 's'}"
            return (
                f"Attitude recovered. Aux bank transfer at MET {xfer}, roll nulled to {self.roll_rate:.2f} degrees a second "
                f"with {self.rcs_prop:.0f} percent RCS propellant, {errors}."
            )
        if self.outcome == "los":
            cause = {
                "roll_rate": "roll rate crossed 12 degrees a second with the Quad C jet stuck on",
                "rcs_prop": "RCS propellant ran out before the roll was nulled",
            }.get(self.los_reason, "the stack was lost")
            return f"Loss of signal at MET {met}: {cause}."
        open_items = [s["title"] for s in self.ledger() if s["status"] != "done"]
        return f"Shift ended at MET {met} with {', '.join(open_items) or 'the roll still damping'} still open."

    def to_dict(self) -> dict[str, Any]:
        d = super().to_dict()
        d.update(
            jet_stuck=self.jet_stuck and self.outcome == "active",
            rates_nulled=self.outcome == "recovered",
            roll_peak=round(self.roll_peak, 3),
        )
        return d


__all__ = ["RcsSpacecraft", "RCS_CODES", "BUS_NOMINAL"]
