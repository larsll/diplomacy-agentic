"""Game initialization, per-phase power selection, and standings computation."""

from collections.abc import Iterable, Mapping
from typing import Any

from pydip.map.predefined import vanilla_dip

from ._types import _POWER_FROM_PYDIP, STANDARD_POWERS
from .adjustments import available_build_locations, calculate_adjustment_counts
from .serialization import _serialize_units


def initialize_standard_game() -> dict[str, Any]:
    """Return the standard 1901 starting position as JSON-compatible state."""
    ownership = vanilla_dip.generate_starting_ownership_map()
    units = vanilla_dip.generate_starting_player_units()
    return {
        "map": "standard",
        "phase": "1901-SPRING-MOVEMENT",
        "units": _serialize_units(units),
        "supplyCenters": {
            _POWER_FROM_PYDIP[power]: sorted(territories)
            for power, territories in ownership.owned_territories.items()
        },
        "dislodged": [],
    }


def select_retreat_powers(
    state: Mapping[str, Any], harnesses: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Return the harness entries for powers with at least one dislodged unit."""
    dislodged_powers = {unit["power"] for unit in state.get("dislodged", [])}
    return [dict(harness) for harness in harnesses if harness["power"] in dislodged_powers]


def select_active_powers(
    state: Mapping[str, Any], harnesses: Iterable[Mapping[str, Any]]
) -> dict[str, Any]:
    """Drop harness entries for powers newly holding zero supply centers (eliminated).

    A power that has already been dropped from a prior call never reappears here, since
    supply-center counts only change (and never recover for an eliminated power) during
    adjustments; ``harnesses`` is expected to be the still-active roster carried forward
    from the previous check.
    """
    harnesses = list(harnesses)
    supply_centers = state.get("supplyCenters", {})
    eliminated = [
        harness["power"] for harness in harnesses if not supply_centers.get(harness["power"])
    ]
    items = [dict(harness) for harness in harnesses if harness["power"] not in eliminated]
    result: dict[str, Any] = {"items": items, "eliminated": eliminated}
    if len(items) == 1:
        result["soloWinner"] = items[0]["power"]
    return result


def select_adjustment_powers(
    state: Mapping[str, Any], harnesses: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Return the harness entries for powers that must build or disband this phase."""
    counts = calculate_adjustment_counts(state)
    return [
        {
            **dict(harness),
            "requiredCount": count,
            "availableBuildLocations": available_build_locations(state, harness["power"])
            if count > 0
            else [],
        }
        for harness in harnesses
        for count in [counts.get(harness["power"], 0)]
        if count != 0
    ]


def compute_standings(state: Mapping[str, Any]) -> dict[str, Any]:
    """Rank every standard power by supply-center count, for a game-end report."""
    supply_centers = state.get("supplyCenters", {})
    ranking = sorted(
        ((power, len(supply_centers.get(power, []))) for power in STANDARD_POWERS),
        key=lambda item: (-item[1], item[0]),
    )
    standings = [{"power": power, "supplyCenters": count} for power, count in ranking]
    top_count = standings[0]["supplyCenters"]
    winners = [entry["power"] for entry in standings if entry["supplyCenters"] == top_count]
    return {"standings": standings, "winners": winners}
