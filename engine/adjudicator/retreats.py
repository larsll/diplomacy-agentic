"""Retreat-phase order validation and adjudication."""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydip.player.command.retreat_command import RetreatDisbandCommand, RetreatMoveCommand
from pydip.player.unit import Unit
from pydip.turn import resolve_retreats

from ._shared import _earlier_order_outcomes, _normalize_orders_by_power, _per_order_result
from ._types import _POWER_FROM_PYDIP, IllegalOrderError
from .commands import _find_own_unit
from .serialization import (
    _phase_after_retreats,
    _recompute_supply_centers,
    _reconstruct_retreat_position,
    _serialize_units,
)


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
            if single.get("type") is None:
                raise IllegalOrderError("Order is missing required field: type")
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

        result = _per_order_result(order, check)
        # Retreat/adjustment phases have no offensive/defensive intent to classify (ADR 0010):
        # the record carries classification explicitly as UNKNOWN rather than omitting it.
        result["classification"] = "UNKNOWN"
        results.append(result)
    return results


def adjudicate_retreats(
    state: Mapping[str, Any],
    orders_by_power: Mapping[str, Iterable[Mapping[str, Any]]] | Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Resolve retreats, defaulting every omitted dislodged unit to disband."""
    retreat_map, players = _reconstruct_retreat_position(state)
    commands_by_unit: dict[Unit, Any] = {}
    orders_by_power = _normalize_orders_by_power(orders_by_power)
    # Dislodged units the engine silently defaulted to disband, for SYSTEM_DEFAULT records.
    defaulted_disbands: dict[str, list[str]] = {}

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

        # A dislodged unit with no submitted retreat order is silently defaulted to disband by
        # the rules; surface it as a distinct SYSTEM_DEFAULT record (ADR 0010).
        for player_name, unit_results in retreat_map.items():
            player = players[_POWER_FROM_PYDIP[player_name]]
            for unit, retreat_options in unit_results.items():
                if retreat_options is None or unit in commands_by_unit:
                    continue
                commands_by_unit[unit] = RetreatDisbandCommand(retreat_map, player, unit)
                defaulted_disbands.setdefault(_POWER_FROM_PYDIP[player_name], []).append(
                    unit.position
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
        "earlierOrderOutcomes": _earlier_order_outcomes(state),
        "orderOutcomes": _retreat_order_outcomes(
            orders_by_power, serialized_units, defaulted_disbands
        ),
    }
    if new_phase.endswith("WINTER-ADJUSTMENT"):
        result["supplyCenters"] = _recompute_supply_centers(state, resolved_units)
    return result


def _retreat_order_outcomes(
    orders_by_power: Mapping[str, Iterable[Mapping[str, Any]]],
    new_units: Sequence[Mapping[str, Any]],
    defaulted_disbands: Mapping[str, Sequence[str]] | None = None,
) -> list[dict[str, Any]]:
    """Summarize every submitted retreat-phase order's outcome, for models and the replay UI.

    Every agent-submitted record is stamped ``attributedTo: "AGENT"`` and ``classification:
    "UNKNOWN"`` (retreats have no offensive/defensive intent, ADR 0010). Dislodged units the
    engine silently defaulted to disband are appended as distinct ``attributedTo:
    "SYSTEM_DEFAULT"`` records, never collapsed into the agent's records.
    """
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
            outcomes.append(
                {
                    **order,
                    "power": power,
                    "attributedTo": "AGENT",
                    "result": result,
                    "classification": "UNKNOWN",
                }
            )
    # A dislodged unit the engine silently defaulted to disband is a separate SYSTEM_DEFAULT
    # record (ADR 0010), never collapsed into (or lost behind) the agent's submitted records.
    for power, locations in sorted((defaulted_disbands or {}).items()):
        for location in sorted(locations):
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
