"""State (de)serialization, position reconstruction, and phase transitions."""

from collections.abc import Iterable, Mapping
from typing import Any

from pydip.map.map import OwnershipMap
from pydip.map.predefined import vanilla_dip
from pydip.player.player import Player
from pydip.player.unit import Unit
from pydip.turn.adjustment import calculate_adjustments

from ._types import (
    _POWER_FROM_PYDIP,
    _POWER_TO_PYDIP,
    _UNIT_FROM_PYDIP,
    _UNIT_TO_PYDIP,
    STANDARD_POWERS,
    InvalidGameStateError,
)


def _serialize_units(units_by_player: Mapping[str, Iterable[Unit]]) -> list[dict[str, str]]:
    units = [
        _serialize_unit(_POWER_FROM_PYDIP[player_name], unit)
        for player_name, player_units in units_by_player.items()
        for unit in player_units
    ]
    return sorted(units, key=lambda item: (item["power"], item["location"]))


def _serialize_unit(power: str, unit: Unit) -> dict[str, str]:
    return {
        "power": power,
        "type": _UNIT_FROM_PYDIP[unit.unit_type],
        "location": unit.position,
    }


def _recompute_supply_centers(
    state: Mapping[str, Any], units_by_player: Mapping[str, Iterable[Unit]]
) -> dict[str, list[str]]:
    """Return each power's supply centers after occupation-based ownership changes at Fall's end.

    Must run as soon as a Fall movement/retreat phase resolves into WINTER-ADJUSTMENT, not only
    later inside adjudicate_adjustments - otherwise the state seen by build-eligibility selection
    and the builds-phase prompt still shows stale ownership (e.g. a fleet now sitting on a
    coastal supply center it just captured, like Norway, not yet reflected as owned).
    """
    ownership_map = _reconstruct_ownership(state)
    updated_ownership, _ = calculate_adjustments(
        ownership_map, {name: set(units) for name, units in units_by_player.items()}
    )
    return {
        _POWER_FROM_PYDIP[player_name]: sorted(territories)
        for player_name, territories in updated_ownership.owned_territories.items()
    }


def _reconstruct_ownership(state: Mapping[str, Any]) -> OwnershipMap:
    try:
        owned_territories = {
            _POWER_TO_PYDIP[power]: set(state["supplyCenters"].get(power, []))
            for power in STANDARD_POWERS
        }
        return OwnershipMap(
            vanilla_dip.generate_supply_center_map(),
            owned_territories,
            vanilla_dip.generate_home_territories(),
        )
    except (AssertionError, KeyError, TypeError) as error:
        raise InvalidGameStateError("Invalid serialized supply-center state") from error


def _reconstruct_retreat_position(
    state: Mapping[str, Any],
) -> tuple[dict[str, dict[Unit, set[str] | None]], dict[str, Player]]:
    combined_state = {
        **dict(state),
        "units": [*state["units"], *state.get("dislodged", [])],
    }
    _, players = _reconstruct_position(combined_state)
    retreat_map: dict[str, dict[Unit, set[str] | None]] = {
        player.name: {unit: None for unit in player.units} for player in players.values()
    }
    try:
        for serialized_unit in state.get("dislodged", []):
            player = players[serialized_unit["power"]]
            unit = player.find_unit(serialized_unit["location"])
            retreat_map[player.name][unit] = set(serialized_unit["retreatOptions"])
    except (KeyError, StopIteration, TypeError) as error:
        raise InvalidGameStateError("Invalid serialized retreat state") from error
    return retreat_map, players


def _reconstruct_position(state: Mapping[str, Any]) -> tuple[Any, dict[str, Player]]:
    if state.get("map") != "standard":
        raise InvalidGameStateError("Only the standard map is supported")

    game_map = vanilla_dip.generate_map()
    configurations: dict[str, list[dict[str, Any]]] = {power: [] for power in STANDARD_POWERS}
    try:
        for unit in state["units"]:
            power = unit["power"]
            configurations[power].append(
                {
                    "territory_name": unit["location"],
                    "unit_type": _UNIT_TO_PYDIP[unit["type"]],
                }
            )
        players = {
            power: Player(_POWER_TO_PYDIP[power], game_map, configurations[power])
            for power in STANDARD_POWERS
        }
    except (AssertionError, KeyError, TypeError) as error:
        raise InvalidGameStateError("Invalid serialized unit state") from error
    return game_map, players


def _phase_after_movement(phase: str, has_retreats: bool) -> str:
    year, season, step = _parse_phase(phase)
    if step != "MOVEMENT" or season not in {"SPRING", "FALL"}:
        raise InvalidGameStateError(f"Expected a movement phase, got {phase}")
    if has_retreats:
        return f"{year}-{season}-RETREAT"
    if season == "SPRING":
        return f"{year}-FALL-MOVEMENT"
    return f"{year}-WINTER-ADJUSTMENT"


def _phase_after_retreats(phase: str) -> str:
    year, season, step = _parse_phase(phase)
    if step != "RETREAT" or season not in {"SPRING", "FALL"}:
        raise InvalidGameStateError(f"Expected a retreat phase, got {phase}")
    if season == "SPRING":
        return f"{year}-FALL-MOVEMENT"
    return f"{year}-WINTER-ADJUSTMENT"


def _phase_after_adjustments(phase: str) -> str:
    year, season, step = _parse_phase(phase)
    if season != "WINTER" or step != "ADJUSTMENT":
        raise InvalidGameStateError(f"Expected an adjustment phase, got {phase}")
    return f"{year + 1}-SPRING-MOVEMENT"


def _parse_phase(phase: str) -> tuple[int, str, str]:
    try:
        year_text, season, step = phase.split("-")
        return int(year_text), season, step
    except (AttributeError, TypeError, ValueError) as error:
        raise InvalidGameStateError(f"Invalid phase: {phase}") from error
