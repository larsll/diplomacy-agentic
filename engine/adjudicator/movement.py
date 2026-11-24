"""Movement-phase order validation and adjudication."""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydip.player.command.command import HoldCommand
from pydip.player.unit import Unit
from pydip.turn.command_map import CommandMap
from pydip.turn.resolve import _init_resolution, _resolve, compute_retreats

from ._shared import _normalize_orders_by_power, _per_order_result
from ._types import _POWER_FROM_PYDIP, IllegalOrderError
from .classification import classify_order, complexity_for_orders
from .commands import _build_command
from .serialization import (
    _phase_after_movement,
    _recompute_supply_centers,
    _reconstruct_position,
    _serialize_unit,
    _serialize_units,
)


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


def validate_orders_partial(
    state: Mapping[str, Any], power: str, orders: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Validate movement orders one at a time, returning a per-order outcome.

    Returns a list (same order as input) of ``{"order": ..., "error": <str | None>,
    "classification": <OFFENSIVE | DEFENSIVE | UNKNOWN>, "complexity": <LOW | MEDIUM | HIGH>}``;
    ``error`` is ``None`` for a legal, non-duplicate order. ``classification`` records the
    order's intent per ADR 0010 (a function of the order's shape, not its legality).
    ``complexity`` records how many pieces and powers the order coordinates per ADR 0010
    (a function of the submitted order group and state, not its legality). Duplicate-unit
    policy is keep-first-drop-second: the first order for a unit is legal, any later order
    for the same unit is rejected with a "Multiple orders submitted" error.
    """
    game_map, players = _reconstruct_position(state)
    order_list = list(orders)
    # Every order here belongs to ``power``; pass it per-order so cross-power
    # detection (a foreign unit supporting this power's unit) still works via
    # ``state["units"]`` even though the submitter list is single-power.
    complexities = complexity_for_orders(order_list, powers=[power] * len(order_list), state=state)
    seen_units: set[Unit] = set()
    results: list[dict[str, Any]] = []
    for order, complexity in zip(order_list, complexities, strict=True):

        def check(single: Mapping[str, Any]) -> Any:
            command = _build_command(game_map, players, power, single)
            if command.unit in seen_units:
                raise IllegalOrderError(
                    f"Multiple orders submitted for {power} unit at {command.unit.position}. "
                    "Submit exactly one order per unit you control."
                )
            seen_units.add(command.unit)
            return command

        result = _per_order_result(order, check)
        result["classification"] = classify_order(order)
        result["complexity"] = complexity
        results.append(result)
    return results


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

    # Track the engine's silent default (a hold for any unit with no submitted order) so it
    # can be surfaced as a distinct SYSTEM_DEFAULT record (ADR 0010) instead of vanishing.
    defaulted_holds: dict[str, list[str]] = {}
    for player in players.values():
        for unit in player.units:
            if unit in commands_by_unit:
                continue
            commands_by_unit[unit] = HoldCommand(player, unit)
            defaulted_holds.setdefault(_POWER_FROM_PYDIP[player.name], []).append(unit.position)

    retreat_map, resolutions = _resolve_turn_with_resolutions(
        game_map, list(commands_by_unit.values())
    )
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
            state, orders_by_power, sorted_dislodged, resolutions, defaulted_holds
        ),
    }
    result.pop("earlierOrderOutcomes", None)
    if new_phase.endswith("WINTER-ADJUSTMENT"):
        result["supplyCenters"] = _recompute_supply_centers(state, active_units)
    return result


def _resolve_turn_with_resolutions(
    game_map: Any, commands: Sequence[Any]
) -> tuple[dict[str, dict[Unit, Any]], dict[str, bool]]:
    """Resolve a turn like ``pydip.turn.resolve_turn``, but also return each command's raw
    success/failure keyed by unit position - ``resolve_turn`` computes this internally but
    only returns the derived retreat map, discarding whether a SUPPORT held or a
    CONVOY_TRANSPORT got through, which movement outcomes need to report to models.
    """
    command_map = CommandMap(game_map, commands)
    _init_resolution()
    resolutions = {
        command.unit.position: _resolve(game_map, command_map, command) for command in commands
    }
    retreat_map = compute_retreats(game_map, command_map, commands, resolutions)
    return retreat_map, resolutions


def _order_outcome_text(
    power: str,
    order: Mapping[str, Any],
    prev_unit_types: Mapping[tuple[str, str], str],
    dislodged: Mapping[tuple[str, str], Mapping[str, Any]],
    resolutions: Mapping[str, bool],
) -> str:
    """Describe whether one submitted movement-phase order succeeded, bounced, or was dislodged."""
    location = order["location"]
    if (power, location) not in prev_unit_types:
        return f"no unit found at '{location}'; order skipped"

    detail = dislodged.get((power, location))
    if order["type"] in ("MOVE", "CONVOY_MOVE"):
        if resolutions[location]:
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
    if order["type"] == "SUPPORT":
        return "support given" if resolutions[location] else "support cut"
    if order["type"] == "CONVOY_TRANSPORT":
        return "convoy succeeded" if resolutions[location] else "convoy disrupted"
    return "held"


def _movement_order_outcomes(
    state: Mapping[str, Any],
    orders_by_power: Mapping[str, Iterable[Mapping[str, Any]]],
    dislodged: Sequence[Mapping[str, Any]],
    resolutions: Mapping[str, bool],
    defaulted_holds: Mapping[str, Sequence[str]] | None = None,
) -> list[dict[str, Any]]:
    """Summarize every submitted movement-phase order's outcome, for models and the replay UI.

    Every record a submitted agent produced is stamped ``attributedTo: "AGENT"``; ``source`` is
    left as the order's own territory (the supported or convoyed unit for SUPPORT and
    CONVOY_TRANSPORT). Units the engine silently defaulted to a hold (no order submitted) are
    appended as distinct ``attributedTo: "SYSTEM_DEFAULT"`` records (ADR 0010), never collapsed
    into the agent's records. Every record also carries the ordered unit's ``unitType`` taken
    from the pre-move board, overriding any value the agent supplied.
    """
    prev_unit_types = {(u["power"], u["location"]): u["type"] for u in state["units"]}
    dislodged_by_key = {(d["power"], d["location"]): d for d in dislodged}
    # Flatten every power's orders (preserving phase order) so complexity — which
    # is relational across the whole phase, including cross-power edges — can be
    # graded in one pass over the full coordination graph.
    flat_orders: list[Mapping[str, Any]] = []
    flat_powers: list[str] = []
    for power, orders in orders_by_power.items():
        for order in orders:
            flat_orders.append(order)
            flat_powers.append(power)
    complexities = complexity_for_orders(flat_orders, powers=flat_powers, state=state)
    outcomes: list[dict[str, Any]] = []
    for order, power, complexity in zip(flat_orders, flat_powers, complexities, strict=True):
        # The engine is authoritative for unitType: drop any agent-supplied value and stamp
        # the board's, so a wrong or missing agent field never reaches the record.
        record: dict[str, Any] = {k: v for k, v in order.items() if k != "unitType"}
        unit_type = prev_unit_types.get((power, order["location"]))
        if unit_type is not None:
            record["unitType"] = unit_type
        outcomes.append(
            {
                **record,
                "power": power,
                "attributedTo": "AGENT",
                "result": _order_outcome_text(
                    power, order, prev_unit_types, dislodged_by_key, resolutions
                ),
                # Intent (ADR 0010): a pure function of the order's shape, independent of the
                # outcome stamped above. Lets stats separate "defensive orders that landed"
                # from "offensive ones that bounced" without re-deriving intent.
                "classification": classify_order(order),
                # Complexity (ADR 0010): how many pieces and powers this order coordinates,
                # independent of the outcome above.
                "complexity": complexity,
            }
        )
    # A unit the engine silently defaulted to a hold is a separate SYSTEM_DEFAULT record,
    # never collapsed into (or lost behind) the agent's submitted records (ADR 0010).
    for power, locations in sorted((defaulted_holds or {}).items()):
        for location in sorted(locations):
            default_record: dict[str, Any] = {"type": "HOLD", "location": location}
            unit_type = prev_unit_types.get((power, location))
            if unit_type is not None:
                default_record["unitType"] = unit_type
            outcomes.append(
                {
                    **default_record,
                    "power": power,
                    "attributedTo": "SYSTEM_DEFAULT",
                    "result": "held",
                    "classification": "DEFENSIVE",
                    "complexity": "LOW",
                }
            )
    return outcomes
