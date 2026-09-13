"""Model-quirk order repair: recover common malformed submit_orders fields."""

from collections.abc import Callable, Mapping
from typing import Any


def _recover_move_destination(power: str, orders: Any) -> tuple[list[Any], list[str]]:
    """Recover a MOVE order's destination from a common model mistake.

    Some models (observed: Gemma) confuse `submit_orders`'s `destination` field with
    `send_messages`'s `to` field, or with a `target` field, or garble the key name entirely
    (observed: `destination-province`, `unitType sinusoid`) and put the real destination there
    instead - recover it rather than discarding an otherwise well-formed move. Anything still
    missing a destination is left as-is here; `_validate_orders` will reject it and the normal
    illegal-order retry loop asks the model to resubmit, rather than this function silently
    guessing HOLD.
    """
    normalized: list[Any] = []
    warnings: list[str] = []
    for order in orders:
        if (
            isinstance(order, Mapping)
            and order.get("type") == "MOVE"
            and order.get("destination") in (None, "None")
        ):
            alias_key = None
            recovered = None
            for key in ("to", "target"):
                if order.get(key) not in (None, "None"):
                    alias_key = key
                    recovered = order[key]
                    break
            if recovered is None:
                for key, value in order.items():
                    if key in ("location", "type", "destination", "source"):
                        continue
                    if "destination" in key.lower() and value not in (None, "None"):
                        alias_key = key
                        recovered = value
                        break
            if recovered not in (None, "None"):
                warnings.append(
                    f"{power}'s MOVE order for the unit at '{order.get('location')}' used "
                    f"'{alias_key}' instead of 'destination'; treated as MOVE to '{recovered}'."
                )
                order = {
                    "location": order.get("location"),
                    "type": "MOVE",
                    "destination": recovered,
                }
        normalized.append(order)
    return normalized, warnings


def _recover_missing_build_type(power: str, orders: Any) -> tuple[list[Any], list[str]]:
    """Recover a build-phase order's missing 'type' field.

    Some models (observed: qwen.qwen3-32b) omit the 'type' key entirely for BUILD orders,
    e.g. `{"unitType": "ARMY", "location": "Moscow"}` with no 'type' at all - this fails
    validation with a generic "Your None order ... is illegal" and, unlike a rejected build,
    doesn't prompt the model to retry with a fix; observed responses instead retry with an
    empty order list, silently forfeiting an available build. The only two order types valid
    during a builds turn are BUILD and DISBAND, so infer 'BUILD' when 'unitType' is present
    (DISBAND orders never carry it) and 'DISBAND' otherwise.
    """
    normalized: list[Any] = []
    warnings: list[str] = []
    for order in orders:
        if isinstance(order, Mapping) and order.get("type") is None:
            inferred = "BUILD" if order.get("unitType") is not None else "DISBAND"
            warnings.append(
                f"{power}'s order for '{order.get('location')}' was missing 'type'; treated as "
                f"{inferred}."
            )
            order = {**order, "type": inferred}
        normalized.append(order)
    return normalized, warnings


def _recover_build_unit_type(power: str, orders: Any) -> tuple[list[Any], list[str]]:
    """Recover a BUILD order's unitType from a common model mistake.

    Some models (observed: Gemma, google.gemma-4-31b) emit a corrupted key name for the
    'unitType' field (e.g. literally 'unitType softmax') instead of 'unitType' itself, leaving
    the real 'unitType' key missing/None. Since the exact garbage key text isn't stable, scan
    the order's other keys for one whose value is a valid unit type and adopt it, rather than
    discarding an otherwise well-formed build.

    Observed (google.gemma-4-26b-a4b, game 169e23fa): the sibling value can also arrive as a
    single-element list (``"unitType:": ["FLEET"]``) - a valid unit type wrapped in a list -
    so accept a list/tuple whose element is a valid unit type as well.
    """
    normalized: list[Any] = []
    warnings: list[str] = []
    for order in orders:
        if (
            isinstance(order, Mapping)
            and order.get("type") == "BUILD"
            and order.get("unitType") not in ("ARMY", "FLEET")
        ):
            alias_key, recovered = None, None
            for key, value in order.items():
                if key in ("location", "type", "unitType"):
                    continue
                if value in ("ARMY", "FLEET"):
                    alias_key, recovered = key, value
                    break
                if (
                    isinstance(value, list | tuple)
                    and len(value) == 1
                    and value[0] in ("ARMY", "FLEET")
                ):
                    alias_key, recovered = key, value[0]
                    break
            if recovered is not None:
                warnings.append(
                    f"{power}'s BUILD order for '{order.get('location')}' used "
                    f"'{alias_key}' instead of 'unitType'; treated as BUILD {recovered}."
                )
                order = {
                    "location": order.get("location"),
                    "type": "BUILD",
                    "unitType": recovered,
                }
        normalized.append(order)
    return normalized, warnings


def _recover_orders_fixed(
    submit_orders_call: Mapping[str, Any],
    orders: Any,
    error_detail: str,
    validate: Callable[[Any], str | None],
) -> tuple[Any, str | None]:
    """If validation failed but the model also supplied an 'orders_fixed' sibling key, try it.

    Some cheap models (observed: Gemma) corrupt the 'orders' array's JSON mid-generation but
    self-correct into a separate 'orders_fixed' key instead of fixing 'orders' in place - give
    that a chance before spending a retry attempt on it.
    """
    orders_fixed = submit_orders_call["input"].get("orders_fixed")
    if orders_fixed is None:
        return orders, error_detail
    fixed_error = validate(orders_fixed)
    if fixed_error is not None:
        return orders, error_detail
    return orders_fixed, None
