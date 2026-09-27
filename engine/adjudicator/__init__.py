"""JSON-facing wrapper around the vendored pydip adjudication engine."""

from collections.abc import Mapping
from typing import Any

from ._types import (
    STANDARD_POWERS,
    IllegalOrderError,
    InvalidGameStateError,
)
from .adjustments import (
    adjudicate_adjustments,
    available_build_locations,
    calculate_adjustment_counts,
    validate_adjustment_orders,
    validate_adjustment_orders_partial,
)
from .classification import (
    DEFENSIVE,
    HIGH,
    LOW,
    MEDIUM,
    OFFENSIVE,
    UNKNOWN,
    classify_order,
    complexity_for_orders,
)
from .movement import (
    adjudicate_movement,
    validate_order,
    validate_orders,
    validate_orders_partial,
)
from .retreats import (
    adjudicate_retreats,
    validate_retreat_orders,
    validate_retreat_orders_partial,
)
from .standings import (
    compute_standings,
    initialize_standard_game,
    select_active_powers,
    select_adjustment_powers,
    select_retreat_powers,
)

__all__ = [
    "STANDARD_POWERS",
    "IllegalOrderError",
    "InvalidGameStateError",
    "lambda_handler",
    "initialize_standard_game",
    "validate_order",
    "validate_orders",
    "validate_orders_partial",
    "validate_retreat_orders",
    "validate_retreat_orders_partial",
    "validate_adjustment_orders",
    "validate_adjustment_orders_partial",
    "classify_order",
    "OFFENSIVE",
    "DEFENSIVE",
    "UNKNOWN",
    "HIGH",
    "LOW",
    "MEDIUM",
    "complexity_for_orders",
    "adjudicate_movement",
    "adjudicate_retreats",
    "adjudicate_adjustments",
    "select_retreat_powers",
    "select_active_powers",
    "select_adjustment_powers",
    "compute_standings",
    "calculate_adjustment_counts",
    "available_build_locations",
]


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
        return {"results": validate_orders_partial(event["state"], event["power"], event["orders"])}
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
        return {"items": select_retreat_powers(event["state"], event["runtimes"])}
    if action == "select_adjustment_powers":
        return {"items": select_adjustment_powers(event["state"], event["runtimes"])}
    if action == "select_active_powers":
        return select_active_powers(event["state"], event["runtimes"])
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
