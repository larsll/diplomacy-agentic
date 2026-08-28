"""JSON-facing wrapper around the vendored pydip adjudication engine."""

from collections.abc import Iterable, Mapping
from typing import Any

from pydip.map.map import OwnershipMap
from pydip.map.predefined import vanilla_dip
from pydip.map.territory import LandTerritory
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
    return [harness for harness in harnesses if harness["power"] in dislodged_powers]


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
    items = [harness for harness in harnesses if harness["power"] not in eliminated]
    result: dict[str, Any] = {"items": items, "eliminated": eliminated}
    if len(items) == 1:
        result["soloWinner"] = items[0]["power"]
    return result


def compute_standings(state: Mapping[str, Any]) -> dict[str, Any]:
    """Rank every standard power by supply-center count, for a game-end report."""
    supply_centers = state.get("supplyCenters", {})
    standings = sorted(
        (
            {"power": power, "supplyCenters": len(supply_centers.get(power, []))}
            for power in STANDARD_POWERS
        ),
        key=lambda entry: (-entry["supplyCenters"], entry["power"]),
    )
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
            **harness,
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
    eligible = ownership_map.home_territories[player_name] & ownership_map.owned_territories[
        player_name
    ] - occupied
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
        try:
            unit = player.find_unit(order["location"])
            if order["type"] == "RETREAT":
                command = RetreatMoveCommand(retreat_map, player, unit, order["destination"])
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
    submitted = 0
    for order in orders:
        try:
            if order["type"] == "BUILD":
                if required_count <= 0:
                    raise IllegalOrderError(f"{power} is not permitted to build this phase.")
                unit = Unit(_UNIT_TO_PYDIP[order["unitType"]], order["location"])
                AdjustmentCreateCommand(updated_ownership, player, unit)
            elif order["type"] == "DISBAND":
                if required_count >= 0:
                    raise IllegalOrderError(f"{power} is not required to disband this phase.")
                AdjustmentDisbandCommand(player, player.find_unit(order["location"]))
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
        submitted += 1
        if submitted > abs(required_count):
            raise IllegalOrderError(
                f"Too many adjustment orders submitted for {power}: permitted "
                f"{abs(required_count)}, received {submitted}."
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

    return {
        **dict(state),
        "phase": _phase_after_movement(state["phase"], bool(dislodged)),
        "units": _serialize_units(active_units),
        "dislodged": sorted(dislodged, key=lambda item: (item["power"], item["location"])),
    }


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
    return {
        **dict(state),
        "phase": _phase_after_retreats(state["phase"]),
        "units": _serialize_units(resolved_units),
        "dislodged": [],
    }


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
    return {
        **dict(state),
        "phase": _phase_after_adjustments(state["phase"]),
        "units": _serialize_units(resolved_units),
        "supplyCenters": {
            _POWER_FROM_PYDIP[player_name]: sorted(territories)
            for player_name, territories in updated_ownership.owned_territories.items()
        },
        "dislodged": [],
        "adjustmentCounts": {
            _POWER_FROM_PYDIP[player_name]: count
            for player_name, count in adjustment_counts.items()
        },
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


def _build_command(
    game_map: Any,
    players: Mapping[str, Player],
    power: str,
    order: Mapping[str, Any],
) -> Any:
    player = players[power]
    unit = player.find_unit(order["location"])
    order_type = order["type"]

    if order_type == "HOLD":
        return HoldCommand(player, unit)
    if order_type == "MOVE":
        destination = order["destination"]
        if unit.unit_type == UnitTypes.FLEET:
            destination = _resolve_fleet_destination(game_map, destination)
        return MoveCommand(player, unit, destination)
    if order_type == "CONVOY_MOVE":
        return ConvoyMoveCommand(player, unit, order["destination"])

    supported_unit = _find_unit(players, order["source"])
    if order_type == "SUPPORT":
        return SupportCommand(player, unit, supported_unit, order["destination"])
    if order_type == "CONVOY_TRANSPORT":
        return ConvoyTransportCommand(player, unit, supported_unit, order["destination"])
    raise IllegalOrderError(f"Unknown order type: {order_type}")


def _find_unit(players: Mapping[str, Player], location: str) -> Unit:
    return next(
        unit for player in players.values() for unit in player.units if unit.position == location
    )


def _resolve_fleet_destination(game_map: Any, destination: str) -> str:
    """Normalize a bare, single-coast land-territory name to its coast for fleet moves.

    Fleets must enter the `<Territory> Coast` node rather than the plain land-territory
    node. Multi-coast territories (e.g. Spain, Bulgaria, St. Petersburg) are left
    unchanged since the caller must disambiguate which coast to enter.
    """
    territory = game_map.name_map.get(destination)
    if isinstance(territory, LandTerritory) and len(territory.coasts) == 1:
        return territory.coasts[0].name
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
