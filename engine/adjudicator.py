"""JSON-facing wrapper around the vendored pydip adjudication engine."""

import functools
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydip.map.map import OwnershipMap
from pydip.map.predefined import vanilla_dip
from pydip.map.territory import CoastTerritory, LandTerritory
from pydip.player.command.adjustment_command import (
    AdjustmentCreateCommand,
    AdjustmentDisbandCommand,
)
from pydip.player.command.command import (
    ConvoyMoveCommand,
    ConvoyTransportCommand,
    HoldCommand,
    MoveCommand,
    SupportCommand,
)
from pydip.player.command.retreat_command import RetreatDisbandCommand, RetreatMoveCommand
from pydip.player.helpers import (
    territory_is_convoy_compatible,
    unit_can_enter,
    unit_can_support,
    unit_type_can_enter,
)
from pydip.player.player import Player
from pydip.player.unit import Unit, UnitTypes
from pydip.turn import resolve_adjustment, resolve_retreats, resolve_turn
from pydip.turn.adjustment import calculate_adjustments

STANDARD_POWERS = (
    "AUSTRIA",
    "ENGLAND",
    "FRANCE",
    "GERMANY",
    "ITALY",
    "RUSSIA",
    "TURKEY",
)

_POWER_TO_PYDIP = {power: power.title() for power in STANDARD_POWERS}
_POWER_FROM_PYDIP = {name: power for power, name in _POWER_TO_PYDIP.items()}
_UNIT_TO_PYDIP = {"ARMY": UnitTypes.TROOP, "FLEET": UnitTypes.FLEET}
_UNIT_FROM_PYDIP = {unit_type: name for name, unit_type in _UNIT_TO_PYDIP.items()}


class InvalidGameStateError(ValueError):
    """Raised when serialized game state cannot be reconstructed."""


class IllegalOrderError(ValueError):
    """Raised when an order is malformed or illegal in the current state."""


def lambda_handler(event: Mapping[str, Any], _context: Any) -> dict[str, Any]:
    """Dispatch JSON Lambda events to deterministic engine operations."""
    action = event.get("action")
    if action == "initialize":
        return initialize_standard_game()
    if action == "validate_order":
        validate_order(event["state"], event["power"], event["order"])
        return {"valid": True}
    if action == "validate_orders":
        validate_orders(event["state"], event["power"], event["orders"])
        return {"valid": True}
    if action == "validate_orders_partial":
        return {
            "results": validate_orders_partial(event["state"], event["power"], event["orders"])
        }
    if action == "validate_retreat_orders_partial":
        return {
            "results": validate_retreat_orders_partial(
                event["state"], event["power"], event["orders"]
            )
        }
    if action == "validate_adjustment_orders_partial":
        return {
            "results": validate_adjustment_orders_partial(
                event["state"], event["power"], event["orders"]
            )
        }
    if action == "adjudicate_movement":
        return adjudicate_movement(event["state"], event["orders"])
    if action == "adjudicate_retreats":
        return adjudicate_retreats(event["state"], event["orders"])
    if action == "adjudicate_adjustments":
        return adjudicate_adjustments(event["state"], event["orders"])
    if action == "select_retreat_powers":
        return {"items": select_retreat_powers(event["state"], event["harnesses"])}
    if action == "select_adjustment_powers":
        return {"items": select_adjustment_powers(event["state"], event["harnesses"])}
    if action == "select_active_powers":
        return select_active_powers(event["state"], event["harnesses"])
    if action == "compute_standings":
        return compute_standings(event["state"])
    if action == "validate_retreat_orders":
        validate_retreat_orders(event["state"], event["power"], event["orders"])
        return {"valid": True}
    if action == "validate_build_orders":
        validate_adjustment_orders(event["state"], event["power"], event["orders"])
        return {"valid": True}
    if action == "validate_adjustment_orders":
        validate_adjustment_orders(event["state"], event["power"], event["orders"])
        return {"valid": True}
    raise ValueError(f"Unknown adjudicator action: {action}")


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


def validate_order(state: Mapping[str, Any], power: str, order: Mapping[str, Any]) -> None:
    """Validate one movement-phase order using pydip's command constructors."""
    game_map, players = _reconstruct_position(state)
    try:
        _build_command(game_map, players, power, order)
    except (AssertionError, KeyError, StopIteration, TypeError) as error:
        raise IllegalOrderError(f"Illegal order for {power}: {order}") from error


def validate_orders(
    state: Mapping[str, Any], power: str, orders: Iterable[Mapping[str, Any]]
) -> None:
    """Validate every order a power submitted for the current movement phase."""
    game_map, players = _reconstruct_position(state)
    seen_units: set[Unit] = set()
    for order in orders:
        try:
            command = _build_command(game_map, players, power, order)
        except (AssertionError, KeyError, StopIteration, TypeError) as error:
            target = order.get("destination") or order.get("source")
            raise IllegalOrderError(
                f"Your {order.get('type')} order for the unit at '{order.get('location')}' "
                f"targeting '{target}' is illegal. Check that 'location' names a territory "
                "you occupy, that the destination is adjacent and legal for that unit type, "
                "and that any supported or convoyed unit is named correctly in 'source'."
            ) from error
        if command.unit in seen_units:
            raise IllegalOrderError(
                f"Multiple orders submitted for {power} unit at {command.unit.position}. "
                "Submit exactly one order per unit you control."
            )
        seen_units.add(command.unit)


def _normalize_orders_by_power(
    orders: Mapping[str, Iterable[Mapping[str, Any]]] | Iterable[Mapping[str, Any]],
) -> Mapping[str, Iterable[Mapping[str, Any]]]:
    """Accept either a {power: [orders]} mapping or a list of {power, orders} entries."""
    if isinstance(orders, Mapping):
        return orders
    return {entry["power"]: entry.get("orders", []) for entry in orders}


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


def calculate_adjustment_counts(state: Mapping[str, Any]) -> dict[str, int]:
    """Return each power's pending build (positive) or disband (negative) count."""
    _, players = _reconstruct_position(state)
    ownership_map = _reconstruct_ownership(state)
    units_by_player = {player.name: set(player.units) for player in players.values()}
    _, adjustment_counts = calculate_adjustments(ownership_map, units_by_player)
    return {
        _POWER_FROM_PYDIP[player_name]: count for player_name, count in adjustment_counts.items()
    }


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


def validate_retreat_orders(
    state: Mapping[str, Any], power: str, orders: Iterable[Mapping[str, Any]]
) -> None:
    """Validate one power's retreat-phase orders without resolving them."""
    retreat_map, players = _reconstruct_retreat_position(state)
    player = players[power]
    seen_units: set[Unit] = set()
    for order in orders:
        location = order.get("location")
        if not isinstance(location, str):
            raise IllegalOrderError(
                f"Your retreat order for {power} is missing a valid 'location'."
            )
        unit = _find_own_unit(player, power, location)
        retreat_options = retreat_map[player.name].get(unit)
        if retreat_options is None:
            raise IllegalOrderError(
                f"The unit at '{location}' was not dislodged this phase; it cannot retreat "
                "or disband."
            )
        try:
            if order["type"] == "RETREAT":
                destination = order["destination"]
                if destination not in retreat_options:
                    options = ", ".join(sorted(retreat_options)) if retreat_options else "none"
                    raise IllegalOrderError(
                        f"'{destination}' is not a legal retreat for the unit at '{location}'. "
                        f"Its retreat options are: {options}."
                    )
                command = RetreatMoveCommand(retreat_map, player, unit, destination)
            elif order["type"] == "DISBAND":
                command = RetreatDisbandCommand(retreat_map, player, unit)
            else:
                raise IllegalOrderError(f"Unknown retreat order type: {order['type']}")
        except IllegalOrderError:
            raise
        except (AssertionError, KeyError, StopIteration, TypeError) as error:
            raise IllegalOrderError(
                f"Your {order.get('type')} order for the dislodged unit at "
                f"'{order.get('location')}' is illegal. Check that 'location' names a unit of "
                "yours that was dislodged and, for RETREAT, that 'destination' is one of its "
                "listed retreat options."
            ) from error
        if command.unit in seen_units:
            raise IllegalOrderError(
                f"Multiple retreat orders submitted for {power} unit at {command.unit.position}. "
                "Submit exactly one retreat order per dislodged unit."
            )
        seen_units.add(command.unit)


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
    for submitted, order in enumerate(orders, start=1):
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


# Errors from pydip command construction that indicate one specific order is illegal.
_ORDER_ERROR_EXCEPTIONS = (IllegalOrderError, AssertionError, KeyError, StopIteration, TypeError)


def _per_order_result(order: Mapping[str, Any], check: Any) -> dict[str, Any]:
    """Run ``check`` (returning the resolved command or raising) and record the outcome.

    ``check`` raises one of ``_ORDER_ERROR_EXCEPTIONS`` when the single order is illegal;
    the message is captured so the caller can salvage the remaining valid orders. A
    duplicate-unit / over-quota rejection also arrives as an ``IllegalOrderError``.
    """
    try:
        check(order)
        return {"order": dict(order), "error": None}
    except _ORDER_ERROR_EXCEPTIONS as error:
        return {"order": dict(order), "error": str(error)}


def validate_orders_partial(
    state: Mapping[str, Any], power: str, orders: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Validate movement orders one at a time, returning a per-order outcome.

    Returns a list (same order as input) of ``{"order": ..., "error": <str | None>}``;
    ``error`` is ``None`` for a legal, non-duplicate order. Duplicate-unit policy is
    keep-first-drop-second: the first order for a unit is legal, any later order for the
    same unit is rejected with a "Multiple orders submitted" error.
    """
    game_map, players = _reconstruct_position(state)
    seen_units: set[Unit] = set()
    results: list[dict[str, Any]] = []
    for order in orders:
        def check(single: Mapping[str, Any]) -> Any:
            command = _build_command(game_map, players, power, single)
            if command.unit in seen_units:
                raise IllegalOrderError(
                    f"Multiple orders submitted for {power} unit at {command.unit.position}. "
                    "Submit exactly one order per unit you control."
                )
            seen_units.add(command.unit)
            return command

        results.append(_per_order_result(order, check))
    return results


def validate_retreat_orders_partial(
    state: Mapping[str, Any], power: str, orders: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Validate retreat orders one at a time, returning a per-order outcome.

    See ``validate_orders_partial`` for the return shape and the keep-first-drop-second
    duplicate-unit policy (one retreat order per dislodged unit).
    """
    retreat_map, players = _reconstruct_retreat_position(state)
    player = players[power]
    seen_units: set[Unit] = set()
    results: list[dict[str, Any]] = []
    for order in orders:
        def check(single: Mapping[str, Any]) -> Any:
            location = single.get("location")
            if not isinstance(location, str):
                raise IllegalOrderError(
                    f"Your retreat order for {power} is missing a valid 'location'."
                )
            unit = _find_own_unit(player, power, location)
            retreat_options = retreat_map[player.name].get(unit)
            if retreat_options is None:
                raise IllegalOrderError(
                    f"The unit at '{location}' was not dislodged this phase; it cannot "
                    "retreat or disband."
                )
            if single["type"] == "RETREAT":
                destination = single["destination"]
                if destination not in retreat_options:
                    options = ", ".join(sorted(retreat_options)) if retreat_options else "none"
                    raise IllegalOrderError(
                        f"'{destination}' is not a legal retreat for the unit at '{location}'. "
                        f"Its retreat options are: {options}."
                    )
                command = RetreatMoveCommand(retreat_map, player, unit, destination)
            elif single["type"] == "DISBAND":
                command = RetreatDisbandCommand(retreat_map, player, unit)
            else:
                raise IllegalOrderError(f"Unknown retreat order type: {single['type']}")
            if command.unit in seen_units:
                raise IllegalOrderError(
                    f"Multiple retreat orders submitted for {power} unit at "
                    f"{command.unit.position}. Submit exactly one retreat order per "
                    "dislodged unit."
                )
            seen_units.add(command.unit)
            return command

        results.append(_per_order_result(order, check))
    return results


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
                    f"Too many adjustment orders submitted for {power}: permitted "
                    f"{limit}."
                )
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


def adjudicate_movement(
    state: Mapping[str, Any],
    orders_by_power: Mapping[str, Iterable[Mapping[str, Any]]] | Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Resolve movement orders, defaulting every omitted unit to hold."""
    game_map, players = _reconstruct_position(state)
    commands_by_unit: dict[Unit, Any] = {}
    orders_by_power = _normalize_orders_by_power(orders_by_power)

    try:
        for power, orders in orders_by_power.items():
            for order in orders:
                command = _build_command(game_map, players, power, order)
                if command.unit in commands_by_unit:
                    raise IllegalOrderError(
                        f"Multiple orders submitted for {power} unit at {command.unit.position}"
                    )
                commands_by_unit[command.unit] = command
    except IllegalOrderError:
        raise
    except (AssertionError, KeyError, StopIteration, TypeError) as error:
        raise IllegalOrderError("At least one submitted order is illegal") from error

    for player in players.values():
        for unit in player.units:
            commands_by_unit.setdefault(unit, HoldCommand(player, unit))

    retreat_map = resolve_turn(game_map, list(commands_by_unit.values()))
    active_units: dict[str, set[Unit]] = {player.name: set() for player in players.values()}
    dislodged: list[dict[str, Any]] = []
    for player_name, unit_results in retreat_map.items():
        for unit, retreat_options in unit_results.items():
            if retreat_options is None:
                active_units[player_name].add(unit)
            else:
                dislodged.append(
                    {
                        **_serialize_unit(_POWER_FROM_PYDIP[player_name], unit),
                        "retreatOptions": sorted(retreat_options),
                    }
                )

    new_phase = _phase_after_movement(state["phase"], bool(dislodged))
    serialized_units = _serialize_units(active_units)
    sorted_dislodged = sorted(dislodged, key=lambda item: (item["power"], item["location"]))
    result = {
        **dict(state),
        "phase": new_phase,
        "units": serialized_units,
        "dislodged": sorted_dislodged,
        "orderOutcomes": _movement_order_outcomes(
            state, orders_by_power, serialized_units, sorted_dislodged
        ),
    }
    if new_phase.endswith("WINTER-ADJUSTMENT"):
        result["supplyCenters"] = _recompute_supply_centers(state, active_units)
    return result


def _order_outcome_text(
    power: str,
    order: Mapping[str, Any],
    prev_units: set[tuple[str, str, str]],
    new_units: set[tuple[str, str, str]],
    dislodged: Mapping[tuple[str, str], Mapping[str, Any]],
) -> str:
    """Describe whether one submitted movement-phase order succeeded, bounced, or was dislodged."""
    location = order["location"]
    unit_type = next((t for (p, t, loc) in prev_units if p == power and loc == location), None)
    if unit_type is None:
        return f"no unit found at '{location}'; order skipped"

    detail = dislodged.get((power, location))
    if order["type"] in ("MOVE", "CONVOY_MOVE"):
        destination = order["destination"]
        # Single-coast fleet destinations are serialized back as "<Territory> Coast".
        if (power, unit_type, destination) in new_units or (
            power,
            unit_type,
            f"{destination} Coast",
        ) in new_units:
            return "succeeded"
        if detail is not None:
            options = detail["retreatOptions"]
            retreat_text = ", ".join(options) if options else "none - must disband"
            return f"dislodged (retreat to: {retreat_text})"
        return f"bounced, holds at {location}"

    if detail is not None:
        options = detail["retreatOptions"]
        retreat_text = ", ".join(options) if options else "none - must disband"
        return f"dislodged (retreat to: {retreat_text})"
    return "held"


def _movement_order_outcomes(
    state: Mapping[str, Any],
    orders_by_power: Mapping[str, Iterable[Mapping[str, Any]]],
    new_units: Sequence[Mapping[str, Any]],
    dislodged: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Summarize every submitted movement-phase order's outcome, for models and the replay UI."""
    prev_units = {(u["power"], u["type"], u["location"]) for u in state["units"]}
    new_unit_keys = {(u["power"], u["type"], u["location"]) for u in new_units}
    dislodged_by_key = {(d["power"], d["location"]): d for d in dislodged}
    return [
        {
            **order,
            "power": power,
            "result": _order_outcome_text(
                power, order, prev_units, new_unit_keys, dislodged_by_key
            ),
        }
        for power, orders in orders_by_power.items()
        for order in orders
    ]


def adjudicate_retreats(
    state: Mapping[str, Any],
    orders_by_power: Mapping[str, Iterable[Mapping[str, Any]]] | Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Resolve retreats, defaulting every omitted dislodged unit to disband."""
    retreat_map, players = _reconstruct_retreat_position(state)
    commands_by_unit: dict[Unit, Any] = {}
    orders_by_power = _normalize_orders_by_power(orders_by_power)

    try:
        for power, orders in orders_by_power.items():
            player = players[power]
            for order in orders:
                unit = player.find_unit(order["location"])
                if unit in commands_by_unit:
                    raise IllegalOrderError(
                        f"Multiple retreat orders submitted for {power} unit at {unit.position}"
                    )
                if order["type"] == "RETREAT":
                    command = RetreatMoveCommand(retreat_map, player, unit, order["destination"])
                elif order["type"] == "DISBAND":
                    command = RetreatDisbandCommand(retreat_map, player, unit)
                else:
                    raise IllegalOrderError(f"Unknown retreat order type: {order['type']}")
                commands_by_unit[unit] = command

        for player_name, unit_results in retreat_map.items():
            player = players[_POWER_FROM_PYDIP[player_name]]
            for unit, retreat_options in unit_results.items():
                if retreat_options is not None:
                    commands_by_unit.setdefault(
                        unit, RetreatDisbandCommand(retreat_map, player, unit)
                    )
    except IllegalOrderError:
        raise
    except (AssertionError, KeyError, StopIteration, TypeError) as error:
        raise IllegalOrderError("At least one submitted retreat order is illegal") from error

    resolved_units = resolve_retreats(retreat_map, list(commands_by_unit.values()))
    new_phase = _phase_after_retreats(state["phase"])
    serialized_units = _serialize_units(resolved_units)
    result = {
        **dict(state),
        "phase": new_phase,
        "units": serialized_units,
        "dislodged": [],
        "orderOutcomes": _retreat_order_outcomes(orders_by_power, serialized_units),
    }
    if new_phase.endswith("WINTER-ADJUSTMENT"):
        result["supplyCenters"] = _recompute_supply_centers(state, resolved_units)
    return result


def _retreat_order_outcomes(
    orders_by_power: Mapping[str, Iterable[Mapping[str, Any]]],
    new_units: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Summarize every submitted retreat-phase order's outcome, for models and the replay UI."""
    new_unit_keys = {(u["power"], u["location"]) for u in new_units}
    outcomes: list[dict[str, Any]] = []
    for power, orders in orders_by_power.items():
        for order in orders:
            if order["type"] == "DISBAND":
                result = "disbanded"
            else:
                destination = order["destination"]
                # Single-coast fleet destinations are serialized back as "<Territory> Coast".
                result = (
                    "succeeded"
                    if (power, destination) in new_unit_keys
                    or (power, f"{destination} Coast") in new_unit_keys
                    else "failed"
                )
            outcomes.append({**order, "power": power, "result": result})
    return outcomes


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
        "orderOutcomes": _adjustment_order_outcomes(orders_by_power, serialized_units),
    }


def _adjustment_order_outcomes(
    orders_by_power: Mapping[str, Iterable[Mapping[str, Any]]],
    new_units: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Summarize every submitted build/disband order's outcome, for models and the replay UI."""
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
            outcomes.append({**order, "power": power, "result": result})
    return outcomes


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


_MOVEMENT_ORDER_TYPES = {"HOLD", "MOVE", "CONVOY_MOVE", "SUPPORT", "CONVOY_TRANSPORT"}


def _build_command(
    game_map: Any,
    players: Mapping[str, Player],
    power: str,
    order: Mapping[str, Any],
) -> Any:
    player = players[power]
    unit = _find_own_unit(player, power, order["location"])
    order_type = order["type"]

    if order_type not in _MOVEMENT_ORDER_TYPES:
        raise IllegalOrderError(
            f"'{order_type}' is not a valid order type during the movement phase. "
            f"Valid types are: {', '.join(sorted(_MOVEMENT_ORDER_TYPES))}."
        )

    if order_type == "HOLD":
        return HoldCommand(player, unit)
    if order_type == "MOVE":
        destination = order["destination"]
        if unit.unit_type == UnitTypes.FLEET:
            destination = _resolve_fleet_destination(game_map, destination)
        _check_destination_reachable(game_map, unit, destination)
        return MoveCommand(player, unit, destination)
    if order_type == "CONVOY_MOVE":
        return ConvoyMoveCommand(player, unit, order["destination"])

    supported_unit = _find_unit(players, order["source"])
    if order_type == "SUPPORT":
        _check_support_reachable(game_map, unit, supported_unit, order["destination"])
        return SupportCommand(player, unit, supported_unit, order["destination"])
    return ConvoyTransportCommand(player, unit, supported_unit, order["destination"])


def _find_own_unit(player: Player, power: str, location: str) -> Unit:
    """Look up one of the power's own units, raising a specific error naming its real units."""
    try:
        return player.find_unit(location)
    except StopIteration:
        occupied = ", ".join(sorted(unit.position for unit in player.units)) or "none"
        raise IllegalOrderError(
            f"{power} has no unit at '{location}'. {power}'s units are currently at: {occupied}."
        ) from None


def _check_destination_reachable(game_map: Any, unit: Unit, destination: str) -> None:
    """Give a specific reason when a MOVE destination is unknown or not adjacent.

    This only pre-empts the two most common and most explainable failure modes; any
    remaining legality issue (e.g. unit-type restrictions) still falls through to
    pydip's own assertion inside ``MoveCommand``, caught by the generic fallback message.
    """
    if destination not in game_map.name_map:
        raise IllegalOrderError(f"'{destination}' is not a valid territory name.")
    if destination == unit.position:
        return
    neighbors = sorted(game_map.adjacency.get(unit.position, set()))
    if destination not in neighbors:
        raise IllegalOrderError(
            f"'{destination}' is not adjacent to '{unit.position}'. "
            f"'{unit.position}' is adjacent to: {', '.join(neighbors) if neighbors else 'nowhere'}."
        )


def _check_support_reachable(
    game_map: Any, unit: Unit, supported_unit: Unit, destination: str
) -> None:
    """Give a specific reason when a SUPPORT order can't reach its destination.

    Distinguishes "the supported unit can't get there" from "the supporting unit can't
    reach that destination itself", which pydip's single bare assert does not.
    """
    if destination not in game_map.name_map:
        raise IllegalOrderError(f"'{destination}' is not a valid territory name.")
    destination_territory = game_map.name_map[destination]
    supported_territory = game_map.name_map[supported_unit.position]
    supported_can_reach = (
        destination == supported_unit.position
        or unit_can_enter(game_map, supported_unit, destination_territory)
        or (
            supported_unit.unit_type == UnitTypes.TROOP
            and territory_is_convoy_compatible(destination_territory)
            and territory_is_convoy_compatible(supported_territory)
        )
    )
    if not supported_can_reach:
        raise IllegalOrderError(
            f"The unit at '{supported_unit.position}' cannot be supported into "
            f"'{destination}': it cannot move there directly (or hold there), and "
            "it isn't a valid convoy route."
        )
    if not unit_can_support(game_map, unit, destination_territory):
        options = sorted(
            name
            for name in game_map.adjacency.get(unit.position, set())
            if unit_type_can_enter(unit.unit_type, game_map.name_map[name])
        )
        raise IllegalOrderError(
            f"The unit at '{unit.position}' cannot support a move into '{destination}'; "
            f"it can only support moves into: {', '.join(options) if options else 'nowhere'}."
        )


def _find_unit(players: Mapping[str, Player], location: str) -> Unit:
    try:
        return next(
            unit
            for player in players.values()
            for unit in player.units
            if unit.position == location
        )
    except StopIteration:
        raise IllegalOrderError(f"No unit found at '{location}' to support or convoy.") from None


def _resolve_fleet_destination(game_map: Any, destination: str) -> str:
    """Normalize a bare, single-coast land-territory name to its coast for fleet moves.

    Fleets must enter the `<Territory> Coast` node rather than the plain land-territory
    node. Multi-coast territories (e.g. Spain, Bulgaria, St. Petersburg) are left
    unchanged since the caller must disambiguate which coast to enter.
    """
    territory = game_map.name_map.get(destination)
    if isinstance(territory, LandTerritory) and len(territory.coasts) == 1:
        coast_name = territory.coasts[0].name
        if isinstance(coast_name, str):
            return coast_name
    return destination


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
