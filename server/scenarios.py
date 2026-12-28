"""Mission catalogue: one place that maps a scenario number to its spacecraft and titles."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .rcs import RCS_CODES, RcsSpacecraft
from .spacecraft import CODES, Spacecraft


@dataclass(frozen=True)
class Scenario:
    number: int
    title: str
    procedure: str
    craft: type[Spacecraft]


SCENARIOS: dict[int, Scenario] = {
    1: Scenario(1, "CRYO O2 BUS DROP", "EP-4 · SM CRYO FAULT", Spacecraft),
    2: Scenario(2, "RCS QUAD-C STUCK THRUSTER", "EP-7 · SM RCS JET ON", RcsSpacecraft),
}

ALL_CODES: dict[str, dict[str, str]] = {**CODES, **RCS_CODES}


def parse_scenario(value: Any) -> int:
    """Accept 2 / "2" for Scenario 02; anything else is the flagship Scenario 01."""
    return 2 if str(value).strip() == "2" else 1


def new_craft(scenario: int = 1) -> Spacecraft:
    return SCENARIOS[parse_scenario(scenario)].craft()


def craft_from_dict(data: dict[str, Any]) -> Spacecraft:
    return SCENARIOS[parse_scenario(data.get("scenario", 1))].craft.from_dict(data)
