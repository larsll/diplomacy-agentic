"""Winter build/disband order validation and adjudication."""

import functools
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydip.map.map import OwnershipMap
from pydip.map.territory import CoastTerritory, LandTerritory
from pydip.player.command.adjustment_command import (
    AdjustmentCreateCommand,
    AdjustmentDisbandCommand,
)
from pydip.player.player import Player
from pydip.player.unit import Unit
from pydip.turn import resolve_adjustment
from pydip.turn.adjustment import calculate_adjustments

from ._shared import _earlier_order_outcomes, _normalize_orders_by_power, _per_order_result
from ._types import _POWER_FROM_PYDIP, _POWER_TO_PYDIP, _UNIT_TO_PYDIP, IllegalOrderError
from .commands import _find_own_unit
from .serialization import (
    _phase_after_adjustments,
    _reconstruct_ownership,
    _reconstruct_position,
    _serialize_units,
)


def calculate_adjustment_counts(state: Mapping[str, Any]) -> dict[str, int]:
    """Return each power's pending build (positive) or disband (negative) count."""
    _, players = _reconstruct_position(state)
    ownership_map = _reconstruct_ownership(state)
    units_by_player = {player.name: set(player.units) for player in players.values()}
    _, adjustment_counts = calculate_adjustments(ownership_map, units_by_player)
    return {
        _POWER_FROM_PYDIP[player_name]: count for player_name, count in adjustment_counts.items()
    }


def available_build_locations(state: Mapping[str, Any], power: str) -> list[dict[str, Any]]:
    """Return each unoccupied home supply center a power may build a new unit at.

    Each entry names the plain territory (for an ARMY build) and, if the territory is
    coastal, the coast node name(s) a FLEET build must target instead (multiple coasts
    for a divided-coast home center like St. Petersburg).
    """
    game_map, players = _reconstruct_position(state)
    ownership_map = _reconstruct_ownership(state)
    player_name = _POWER_TO_PYDIP[power]
    occupied = {
        game_map.relevant_name_for_territory(unit.position)
        for player in players.values()
        for unit in player.units
    }
    eligible = (
        ownership_map.home_territories[player_name]
        & ownership_map.owned_territories[player_name] - occupied
    )
    locations: list[dict[str, Any]] = []
    for territory_name in sorted(eligible):
        territory = game_map.name_map[territory_name]
        entry: dict[str, Any] = {"territory": territory_name, "army": territory_name}
        if isinstance(territory, LandTerritory) and territory.coasts:
            entry["fleet"] = [coast.name for coast in territory.coasts]
        locations.append(entry)
    return locations


def validate_adjustment_orders(
    state: Mapping[str, Any], power: str, orders: Iterable[Mapping[str, Any]]
) -> None:
    """Validate one power's winter build/disband orders without resolving them."""
    _, players = _reconstruct_position(state)
    ownership_map = _reconstruct_ownership(state)
    units_by_player = {player.name: set(player.units) for player in players.values()}
    updated_ownership, adjustment_counts = calculate_adjustments(ownership_map, units_by_player)
    player = players[power]
    required_count = adjustment_counts[player.name]
    submitted_count = 0
    for submitted, order in enumerate(orders, start=1):
        submitted_count = submitted
        try:
            if order["type"] == "BUILD":
                if required_count <= 0:
                    raise IllegalOrderError(f"{power} is not permitted to build this phase.")
                location = order.get("location")
                if not isinstance(location, str):
                    raise IllegalOrderError(
                        f"Your build order for {power} is missing a valid 'location'."
                    )
                _check_build_location(updated_ownership, player, power, location)
                unit_type = order.get("unitType")
                if unit_type not in _UNIT_TO_PYDIP:
                    raise IllegalOrderError(
                        f"Your BUILD order for {power} at '{location}' has an invalid "
                        f"'unitType' ({unit_type!r}); it must be exactly 'ARMY' or 'FLEET'."
                    )
                _check_fleet_build_face(updated_ownership, location, unit_type)
                unit = Unit(_UNIT_TO_PYDIP[unit_type], location)
                AdjustmentCreateCommand(updated_ownership, player, unit)
            elif order["type"] == "DISBAND":
                if required_count >= 0:
                    raise IllegalOrderError(f"{power} is not required to disband this phase.")
                unit = _find_own_unit(player, power, order["location"])
                AdjustmentDisbandCommand(player, unit)
            else:
                raise IllegalOrderError(f"Unknown adjustment order type: {order['type']}")
        except IllegalOrderError:
            raise
        except (AssertionError, KeyError, StopIteration, TypeError) as error:
            raise IllegalOrderError(
                f"Your {order.get('type')} order targeting '{order.get('location')}' is "
                "illegal. Check that the territory is a home supply center you control and "
                "unoccupied (for BUILD) or a unit you currently control (for DISBAND), and that "
                "you did not exceed your permitted build/disband count."
            ) from error
        if submitted > abs(required_count):
            raise IllegalOrderError(
                f"Too many adjustment orders submitted for {power}: permitted "
                f"{abs(required_count)}, received {submitted}."
            )
    # Unlike builds, which may be waived, a power over its supply-center count must disband
    # exactly that many units; a short sheet would be filled in alphabetically by the rules.
    if required_count < 0 and submitted_count < abs(required_count):
        raise IllegalOrderError(
            f"{power} must disband {abs(required_count)} unit(s) this phase but submitted "
            f"{submitted_count} DISBAND order(s). Submit a DISBAND order for each unit to remove."
        )


def validate_adjustment_orders_partial(
    state: Mapping[str, Any], power: str, orders: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Validate winter build/disband orders one at a time, returning a per-order outcome.

    Each per-order check runs against the *current* game state (pydip's command
    constructors do not mutate it), so later orders are not shadowed by earlier builds.
    The build/disband quota is enforced over the *valid* subset: once the number of
    valid orders reaches ``abs(requiredCount)``, any further order for the same type is
    rejected with a "Too many adjustment orders" error (keep-first policy).
    Duplicate targets are also rejected keep-first: at most one legal BUILD per supply
    center and at most one legal DISBAND per unit, mirroring the movement/retreat
    validators. (pydip itself keeps only the first command per unit, so both being
    reported legal here would overstate what adjudication will apply.) A build target
    is reserved by its canonical supply-center name (so "St. Petersburg North Coast"
    and "St. Petersburg South Coast" collide) only *after* pydip's command constructor
    accepts it, so an illegal build for a location does not block a later legal one.
    """
    _, players = _reconstruct_position(state)
    ownership_map = _reconstruct_ownership(state)
    units_by_player = {player.name: set(player.units) for player in players.values()}
    updated_ownership, adjustment_counts = calculate_adjustments(ownership_map, units_by_player)
    player = players[power]
    required_count = adjustment_counts[player.name]
    limit = abs(required_count)
    valid_so_far = 0
    built_locations: set[str] = set()
    disbanded_units: set[Unit] = set()
    results: list[dict[str, Any]] = []
    for order in orders:

        def check(single: Mapping[str, Any], quota: int) -> Any:
            if quota >= limit:
                raise IllegalOrderError(
                    f"Too many adjustment orders submitted for {power}: permitted {limit}."
                )
            if single.get("type") is None:
                raise IllegalOrderError("Order is missing required field: type")
            if single["type"] == "BUILD":
                if required_count <= 0:
                    raise IllegalOrderError(f"{power} is not permitted to build this phase.")
                location = single.get("location")
                if not isinstance(location, str):
                    raise IllegalOrderError(
                        f"Your build order for {power} is missing a valid 'location'."
                    )
                _check_build_location(updated_ownership, player, power, location)
                unit_type = single.get("unitType")
                if unit_type not in _UNIT_TO_PYDIP:
                    raise IllegalOrderError(
                        f"Your BUILD order for {power} at '{location}' has an invalid "
                        f"'unitType' ({unit_type!r}); it must be exactly 'ARMY' or 'FLEET'."
                    )
                _check_fleet_build_face(updated_ownership, location, unit_type)
                supply_center = _supply_center_name(updated_ownership, location)
                if supply_center in built_locations:
                    raise IllegalOrderError(
                        f"Multiple BUILD orders submitted for {power} at '{location}'. "
                        "Submit at most one build per supply center."
                    )
                unit = Unit(_UNIT_TO_PYDIP[unit_type], location)
                AdjustmentCreateCommand(updated_ownership, player, unit)
                built_locations.add(supply_center)
            elif single["type"] == "DISBAND":
                if required_count >= 0:
                    raise IllegalOrderError(f"{power} is not required to disband this phase.")
                unit = _find_own_unit(player, power, single["location"])
                if unit in disbanded_units:
                    raise IllegalOrderError(
                        f"Multiple DISBAND orders submitted for {power} targeting the unit "
                        f"at '{unit.position}'. Submit at most one disband per unit."
                    )
                AdjustmentDisbandCommand(player, unit)
                disbanded_units.add(unit)
            else:
                raise IllegalOrderError(f"Unknown adjustment order type: {single['type']}")

        result = _per_order_result(order, functools.partial(check, quota=valid_so_far))
        # Build/disband phase has no offensive/defensive intent to classify (ADR 0010):
        # the record carries classification explicitly as UNKNOWN rather than omitting it.
        result["classification"] = "UNKNOWN"
        results.append(result)
        if result["error"] is None:
            valid_so_far += 1
    return results


def _supply_center_name(ownership_map: OwnershipMap, location: str) -> str:
    """Canonicalize a build/territory name to its supply-center (parent land) name.

    Divided-coast build targets (e.g. "St. Petersburg North Coast") share one supply
    center with their siblings, so they must collide for build-duplicate detection.
    """
    territory = ownership_map.supply_map.game_map.name_map[location]
    if isinstance(territory, CoastTerritory):
        return str(territory.parent.name)
    return str(territory.name)


def _check_build_location(
    ownership_map: OwnershipMap, player: Player, power: str, location: str
) -> None:
    """Give a specific reason when a BUILD target isn't owned, isn't home, or is occupied."""
    if location not in ownership_map.supply_map.game_map.name_map:
        raise IllegalOrderError(f"'{location}' is not a valid territory name.")
    if not ownership_map.territory_is_owned(player.name, location):
        raise IllegalOrderError(f"{power} does not currently own the supply center '{location}'.")
    if not ownership_map.territory_is_home(player.name, location):
        raise IllegalOrderError(f"'{location}' is not one of {power}'s home supply centers.")
    if any(existing.position == location for existing in player.units):
        raise IllegalOrderError(
            f"{power} already has a unit at '{location}'; cannot build there while occupied."
        )


def _check_fleet_build_face(ownership_map: OwnershipMap, location: str, unit_type: str) -> None:
    """Explain that a FLEET build must name the coast, not the bare (land) territory."""
    territory = ownership_map.supply_map.game_map.name_map[location]
    if unit_type != "FLEET" or not isinstance(territory, LandTerritory):
        return
    if not territory.coasts:
        raise IllegalOrderError(
            f"'{location}' is landlocked, so a FLEET cannot be built there; build an ARMY."
        )
    coasts = " or ".join(f"'{coast.name}'" for coast in territory.coasts)
    raise IllegalOrderError(
        f"A FLEET must be built on a coast, not on the land territory '{location}'. "
        f"Resubmit the BUILD with location={coasts}, or build an ARMY at '{location}'."
    )


def adjudicate_adjustments(
    state: Mapping[str, Any],
    orders_by_power: Mapping[str, Iterable[Mapping[str, Any]]] | Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Resolve winter builds and disbands after recalculating supply ownership."""
    _, players = _reconstruct_position(state)
    ownership_map = _reconstruct_ownership(state)
    units_by_player = {player.name: set(player.units) for player in players.values()}
    updated_ownership, adjustment_counts = calculate_adjustments(ownership_map, units_by_player)
    commands: list[Any] = []
    command_counts = {player_name: 0 for player_name in adjustment_counts}
    orders_by_power = _normalize_orders_by_power(orders_by_power)

    try:
        for power, orders in orders_by_power.items():
            player = players[power]
            for order in orders:
                player_name = player.name
                required_count = adjustment_counts[player_name]
                if order["type"] == "BUILD":
                    if required_count <= 0:
                        raise IllegalOrderError(f"{power} is not permitted to build")
                    unit = Unit(_UNIT_TO_PYDIP[order["unitType"]], order["location"])
                    command = AdjustmentCreateCommand(updated_ownership, player, unit)
                elif order["type"] == "DISBAND":
                    if required_count >= 0:
                        raise IllegalOrderError(f"{power} is not required to disband")
                    command = AdjustmentDisbandCommand(player, player.find_unit(order["location"]))
                else:
                    raise IllegalOrderError(f"Unknown adjustment order type: {order['type']}")

                command_counts[player_name] += 1
                if command_counts[player_name] > abs(required_count):
                    raise IllegalOrderError(f"Too many adjustment orders submitted for {power}")
                commands.append(command)
    except IllegalOrderError:
        raise
    except (AssertionError, KeyError, StopIteration, TypeError) as error:
        raise IllegalOrderError("At least one submitted adjustment order is illegal") from error

    resolved_units = resolve_adjustment(
        updated_ownership, adjustment_counts, units_by_player, commands
    )
    serialized_units = _serialize_units(resolved_units)
    defaulted_disbands = _civil_disorder_disbands(
        units_by_player, resolved_units, commands, adjustment_counts
    )
    return {
        **dict(state),
        "phase": _phase_after_adjustments(state["phase"]),
        "units": serialized_units,
        "supplyCenters": {
            _POWER_FROM_PYDIP[player_name]: sorted(territories)
            for player_name, territories in updated_ownership.owned_territories.items()
        },
        "dislodged": [],
        "adjustmentCounts": {
            _POWER_FROM_PYDIP[player_name]: count
            for player_name, count in adjustment_counts.items()
        },
        "earlierOrderOutcomes": _earlier_order_outcomes(state),
        "orderOutcomes": _with_unbuilt_outcomes(
            state,
            adjustment_counts,
            orders_by_power,
            _adjustment_order_outcomes(orders_by_power, serialized_units, defaulted_disbands),
        ),
    }


def _civil_disorder_disbands(
    units_before: Mapping[str, set[Unit]],
    units_after: Mapping[str, set[Unit]],
    commands: Sequence[Any],
    adjustment_counts: Mapping[str, int],
) -> dict[str, list[str]]:
    """Locations pydip removed under its civil-disorder rule, per power.

    A power that owes disbands but submits too few has the shortfall removed in alphabetical
    order. A unit is only reported when no submitted disband order named it.
    """
    ordered = {
        (command.player.name, command.unit.position)
        for command in commands
        if isinstance(command, AdjustmentDisbandCommand)
    }
    defaulted: dict[str, list[str]] = {}
    for player_name, count in adjustment_counts.items():
        if count >= 0:
            continue
        removed = units_before[player_name] - units_after[player_name]
        locations = sorted(
            unit.position for unit in removed if (player_name, unit.position) not in ordered
        )
        if locations:
            defaulted[_POWER_FROM_PYDIP[player_name]] = locations
    return defaulted


def _adjustment_order_outcomes(
    orders_by_power: Mapping[str, Iterable[Mapping[str, Any]]],
    new_units: Sequence[Mapping[str, Any]],
    defaulted_disbands: Mapping[str, Sequence[str]] | None = None,
) -> list[dict[str, Any]]:
    """Summarize every submitted build/disband order's outcome, for models and the replay UI.

    Every submitted record is stamped ``attributedTo: "AGENT"`` and ``classification:
    "UNKNOWN"`` — the build phase has no offensive/defensive intent (ADR 0010). Units removed by
    the civil-disorder rule because the power submitted too few disbands are appended as distinct
    ``attributedTo: "SYSTEM_DEFAULT"`` records, never collapsed into the agent's records.
    """
    new_unit_keys = {(u["power"], u["type"], u["location"]) for u in new_units}
    outcomes: list[dict[str, Any]] = []
    for power, orders in orders_by_power.items():
        for order in orders:
            if order["type"] == "BUILD":
                location = order["location"]
                unit_type = order["unitType"]
                # Single-coast fleet build locations are serialized back as "<Territory> Coast".
                result = (
                    "succeeded"
                    if (power, unit_type, location) in new_unit_keys
                    or (power, unit_type, f"{location} Coast") in new_unit_keys
                    else "failed, no unit built"
                )
            else:
                result = "disbanded"
            outcomes.append(
                {
                    **order,
                    "power": power,
                    "attributedTo": "AGENT",
                    "result": result,
                    "classification": "UNKNOWN",
                }
            )
    for power, locations in sorted((defaulted_disbands or {}).items()):
        for location in locations:
            outcomes.append(
                {
                    "type": "DISBAND",
                    "location": location,
                    "power": power,
                    "attributedTo": "SYSTEM_DEFAULT",
                    "result": "disbanded",
                    "classification": "UNKNOWN",
                }
            )
    return outcomes


def _with_unbuilt_outcomes(
    state: Mapping[str, Any],
    adjustment_counts: Mapping[str, int],
    orders_by_power: Mapping[str, Iterable[Mapping[str, Any]]],
    outcomes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Append a ``WAIVE`` record for each polled power that was owed builds but did not use them.

    Without it a blocked power (every home supply center occupied) leaves no trace in the
    resolution, so neither the replay UI nor the next phase's model context can tell a skipped
    build from a missing one. ``count`` is the number of unused builds; the result says whether
    the power was blocked (no unoccupied home supply center left) or chose to waive them.
    """
    built = Counter(
        outcome["power"]
        for outcome in outcomes
        if outcome["type"] == "BUILD" and outcome["result"] == "succeeded"
    )
    waived: list[dict[str, Any]] = []
    for player_name, required_count in adjustment_counts.items():
        power = _POWER_FROM_PYDIP[player_name]
        unused = required_count - built[power]
        if power not in orders_by_power or required_count <= 0 or unused <= 0:
            continue
        blocked = len(available_build_locations(state, power)) <= built[power]
        waived.append(
            {
                "type": "WAIVE",
                "power": power,
                "count": unused,
                "attributedTo": "SYSTEM_DEFAULT" if blocked else "AGENT",
                "result": "blocked, no unoccupied home supply center" if blocked else "waived",
                "classification": "UNKNOWN",
            }
        )
    return [*outcomes, *waived]
