"""Compact deterministic text rendering for Diplomacy agent prompts."""

from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from pydip.map.predefined import vanilla_dip

from engine.adjudicator import STANDARD_POWERS

_UNIT_LABELS = {"ARMY": "A", "FLEET": "F"}


@lru_cache(maxsize=1)
def render_static_map(map_name: str = "standard") -> str:
    """Render the standard map adjacency graph in stable lexical order."""
    if map_name != "standard":
        raise ValueError("Only the standard map is supported")

    game_map = vanilla_dip.generate_map()
    return "\n".join(
        f"{territory}: {', '.join(sorted(game_map.adjacency[territory]))}"
        for territory in sorted(game_map.name_map)
    )


def render_dynamic_state(game_state: Mapping[str, Any]) -> str:
    """Render units, supply-center ownership, and dislodgements from JSON state."""
    if game_state.get("map") != "standard":
        raise ValueError("Only the standard map is supported")

    units_by_power: dict[str, list[str]] = {power: [] for power in STANDARD_POWERS}
    for unit in game_state.get("units", []):
        units_by_power[unit["power"]].append(f"{_UNIT_LABELS[unit['type']]} {unit['location']}")

    supply_centers = game_state.get("supplyCenters", {})
    lines = [f"Phase: {game_state['phase']}", "Units:"]
    lines.extend(f"{power}: {_render_values(units_by_power[power])}" for power in STANDARD_POWERS)
    lines.append("Supply centers:")
    lines.extend(
        f"{power}: {_render_values(supply_centers.get(power, []))}" for power in STANDARD_POWERS
    )
    lines.append("Dislodged:")

    dislodged = sorted(
        game_state.get("dislodged", []), key=lambda unit: (unit["power"], unit["location"])
    )
    if not dislodged:
        lines.append("None")
    else:
        lines.extend(
            f"{unit['power']}: {_UNIT_LABELS[unit['type']]} {unit['location']} -> "
            f"{_render_values(unit['retreatOptions'])}"
            for unit in dislodged
        )
    return "\n".join(lines)


def _render_values(values: list[str]) -> str:
    return ", ".join(sorted(values)) if values else "None"
