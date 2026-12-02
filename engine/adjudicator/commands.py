"""pydip command construction and legality checks for movement-phase orders."""

import re
from collections.abc import Mapping
from typing import Any

from pydip.map.territory import LandTerritory
from pydip.player.command.command import (
    ConvoyMoveCommand,
    ConvoyTransportCommand,
    HoldCommand,
    MoveCommand,
    SupportCommand,
)
from pydip.player.helpers import (
    territory_is_convoy_compatible,
    unit_can_enter,
    unit_can_support,
    unit_type_can_enter,
)
from pydip.player.player import Player
from pydip.player.unit import Unit, UnitTypes

from ._types import IllegalOrderError

_MOVEMENT_ORDER_TYPES = {"HOLD", "MOVE", "CONVOY_MOVE", "SUPPORT", "CONVOY_TRANSPORT"}


def _build_command(
    game_map: Any,
    players: Mapping[str, Player],
    power: str,
    order: Mapping[str, Any],
) -> Any:
    player = players[power]
    # A malformed order may omit "type" (issue #71). Fail with a clear message instead of
    # leaking a bare KeyError("type") — whose str() is just "type" — into the rejection reason.
    order_type = order.get("type")
    if order_type is None:
        raise IllegalOrderError("Order is missing required field: type")
    unit = _find_own_unit(player, power, order["location"])

    if order_type not in _MOVEMENT_ORDER_TYPES:
        raise IllegalOrderError(
            f"'{order_type}' is not a valid order type during the movement phase. "
            f"Valid types are: {', '.join(sorted(_MOVEMENT_ORDER_TYPES))}."
        )

    if order_type == "HOLD":
        return HoldCommand(player, unit)
    if order.get("destination") is None:
        raise IllegalOrderError(_missing_destination_message(order_type, order))
    if order_type == "MOVE":
        destination = order["destination"]
        if unit.unit_type == UnitTypes.FLEET:
            destination = _resolve_fleet_destination(game_map, destination)
        _check_destination_reachable(game_map, unit, destination)
        return MoveCommand(player, unit, destination)
    if order_type == "CONVOY_MOVE":
        return ConvoyMoveCommand(player, unit, order["destination"])

    if order.get("source") is None:
        raise IllegalOrderError(
            f"Your {order_type} order for the unit at '{order['location']}' is missing 'source': "
            "set it to the territory of the unit being supported or convoyed."
        )
    supported_unit = _find_unit(game_map, players, order["source"])
    destination = order["destination"]
    if order_type == "SUPPORT":
        # Mirror the MOVE branch: a fleet's bare single-coast destination means its coast node.
        if supported_unit.unit_type == UnitTypes.FLEET:
            destination = _resolve_fleet_destination(game_map, destination)
        _check_support_reachable(game_map, unit, supported_unit, destination)
        return SupportCommand(player, unit, supported_unit, destination)
    return ConvoyTransportCommand(player, unit, supported_unit, destination)


def _missing_destination_message(order_type: str, order: Mapping[str, Any]) -> str:
    prefix = (
        f"Your {order_type} order for the unit at '{order['location']}' is missing 'destination'."
    )
    source = order.get("source")
    if order_type == "SUPPORT":
        return (
            f"{prefix} To support a move, set 'destination' to the territory the unit at "
            f"'{source}' is moving into; to support it holding, set 'destination' to '{source}'."
        )
    if order_type == "CONVOY_TRANSPORT":
        return (
            f"{prefix} Set 'destination' to the territory the convoyed army at '{source}' is "
            "moving into."
        )
    return f"{prefix} Set 'destination' to the territory the unit should move into."


def _find_own_unit(player: Player, power: str, location: str) -> Unit:
    """Look up one of the power's own units, raising a specific error naming its real units."""
    try:
        return player.find_unit(location)
    except StopIteration:
        occupied = ", ".join(sorted(unit.position for unit in player.units)) or "none"
        message = (
            f"{power} has no unit at '{location}'. {power}'s units are currently at: {occupied}."
        )
        prefixed = re.match(r"^(?:ARMY|FLEET)\s*(?:/|\bat\b)\s*(.+)$", str(location), re.IGNORECASE)
        if prefixed:
            message += (
                f" 'location' must be the territory name alone, '{prefixed.group(1)}'; "
                "the unit type is not part of it."
            )
        raise IllegalOrderError(message) from None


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


def _find_unit(game_map: Any, players: Mapping[str, Player], location: str) -> Unit:
    # A fleet on a single-coast territory sits at "<Territory> Coast"; accept the bare name too.
    for candidate in (location, _resolve_fleet_destination(game_map, location)):
        found = next(
            (
                unit
                for player in players.values()
                for unit in player.units
                if unit.position == candidate
            ),
            None,
        )
        if found is not None:
            return found
    raise IllegalOrderError(f"No unit found at '{location}' to support or convoy.")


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
