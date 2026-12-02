"""Small helpers shared by the per-phase order-validation modules."""

from collections.abc import Iterable, Mapping
from typing import Any

from ._types import IllegalOrderError

# Errors from pydip command construction that indicate one specific order is illegal.
_ORDER_ERROR_EXCEPTIONS = (IllegalOrderError, AssertionError, KeyError, StopIteration, TypeError)


def _earlier_order_outcomes(state: Mapping[str, Any]) -> list[Any]:
    """Outcomes of this season's earlier adjudications, so a later one doesn't erase them."""
    return [*(state.get("earlierOrderOutcomes") or []), *(state.get("orderOutcomes") or [])]


def _normalize_orders_by_power(
    orders: Mapping[str, Iterable[Mapping[str, Any]]] | Iterable[Mapping[str, Any]],
) -> Mapping[str, Iterable[Mapping[str, Any]]]:
    """Accept either a {power: [orders]} mapping or a list of {power, orders} entries."""
    if isinstance(orders, Mapping):
        return orders
    return {entry["power"]: entry.get("orders", []) for entry in orders}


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
        return {"order": dict(order), "error": _readable_reason(order, error)}


def _readable_reason(order: Mapping[str, Any], error: Exception) -> str:
    """The reason shown to the model and in the Replay, never a bare ``'source'`` or ``''``."""
    if isinstance(error, KeyError) and error.args:
        return f"Order is missing required field: {error.args[0]}"
    message = str(error)
    if message:
        return message
    location = order.get("location")
    where = f" for the unit at '{location}'" if location else ""
    return f"The {order.get('type', 'unknown')} order{where} is not legal in this position."
