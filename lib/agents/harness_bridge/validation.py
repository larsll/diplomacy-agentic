"""Engine-Lambda invocation for order legality checks, plus partial-sheet salvage."""

import json
import logging
import os
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import boto3

from agents.runtime_bridge.client import RuntimeModelInvocation
from orchestration.frame_writer import write_frames

from ._common import _log_event
from .messages import _send_confirmation, _uniform_error_results, _uniform_success_results
from .token_usage import add_token_usage


class EngineFailureError(RuntimeError):
    """The engine Lambda failed for a reason other than the orders being illegal.

    A crash, timeout or invalid game state is an infrastructure failure: it must not be fed back
    to the model as its mistake or counted as an ``ILLEGAL_ORDER`` degradation.
    """


def _illegal_order_detail(response: Mapping[str, Any], fallback: str) -> str | None:
    """The engine's rejection message, or None when the engine accepted the orders.

    Raises ``EngineFailureError`` when the engine failed with anything but ``IllegalOrderError``.
    """
    if not response.get("FunctionError"):
        return None
    payload = json.loads(response["Payload"].read())
    if payload.get("errorType") != "IllegalOrderError":
        raise EngineFailureError(
            f"Engine {payload.get('errorType') or response['FunctionError']}: "
            f"{payload.get('errorMessage') or 'no message'}"
        )
    return str(payload.get("errorMessage") or fallback)


def _validate_orders(game_state: Mapping[str, Any], power: str, orders: Any) -> str | None:
    """Validate submitted orders via the engine Lambda; return an error detail, or None if legal."""
    response = boto3.client("lambda").invoke(
        FunctionName=os.environ["ENGINE_FUNCTION_NAME"],
        Payload=json.dumps(
            {"action": "validate_orders", "state": game_state, "power": power, "orders": orders}
        ).encode("utf-8"),
    )
    return _illegal_order_detail(response, "Submitted orders are illegal.")


def _validate_retreat_orders(game_state: Mapping[str, Any], power: str, orders: Any) -> str | None:
    """Validate submitted retreat orders via the engine Lambda."""
    response = boto3.client("lambda").invoke(
        FunctionName=os.environ["ENGINE_FUNCTION_NAME"],
        Payload=json.dumps(
            {
                "action": "validate_retreat_orders",
                "state": game_state,
                "power": power,
                "orders": orders,
            }
        ).encode("utf-8"),
    )
    return _illegal_order_detail(response, "Submitted retreat orders are illegal.")


def _validate_builds_orders(game_state: Mapping[str, Any], power: str, orders: Any) -> str | None:
    """Validate submitted build orders via the engine Lambda."""
    response = boto3.client("lambda").invoke(
        FunctionName=os.environ["ENGINE_FUNCTION_NAME"],
        Payload=json.dumps(
            {
                "action": "validate_adjustment_orders",
                "state": game_state,
                "power": power,
                "orders": orders,
            }
        ).encode("utf-8"),
    )
    return _illegal_order_detail(response, "Submitted build orders are illegal.")


def _validate_partial(
    game_state: Mapping[str, Any], power: str, orders: list[Any], action: str
) -> list[dict[str, Any]]:
    """Ask the engine to validate each order independently and return per-order outcomes.

    Returns ``[{"order": <order>, "error": <str | None>}]`` (one entry per input order, same
    order). An engine/Lambda failure is treated as "no salvage possible" by returning an
    empty list, so the caller falls back to the normal degrade path.
    """
    try:
        response = boto3.client("lambda").invoke(
            FunctionName=os.environ["ENGINE_FUNCTION_NAME"],
            Payload=json.dumps(
                {"action": action, "state": game_state, "power": power, "orders": orders}
            ).encode("utf-8"),
        )
        if response.get("FunctionError"):
            return []
        results = json.loads(response["Payload"].read()).get("results")
        return results if isinstance(results, list) else []
    except Exception as error:  # noqa: BLE001 - salvage is best-effort; never break the turn
        _log_event(
            logging.WARNING,
            "Partial validation unavailable; falling back to full degrade",
            power=power,
            action=action,
            error=repr(error),
        )
        return []


def _rejected_entries(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build the ADR 0010 rejected-entry records from engine validation results.

    Each rejected order carries the engine's own validation error as ``reason``,
    its engine-derived intent ``classification`` (``UNKNOWN`` when the engine
    could not classify it), and the normalized ``outcome: "INVALID"``.
    """
    return [
        {
            "order": entry["order"],
            "reason": entry.get("error") or "Illegal order.",
            "attributedTo": "AGENT",
            "classification": entry.get("classification", "UNKNOWN"),
            "outcome": "INVALID",
        }
        for entry in results
        if entry.get("error") is not None
    ]


def _salvage_valid_orders(
    game_id: str,
    power: str,
    phase: str,
    stage: str,
    orders: list[Any],
    action: str,
    game_state: Mapping[str, Any],
    *,
    harness_arn: str,
    model_id: str | None,
    provider: str | None = None,
    memory_window_years: int | None = None,
    additional_instructions: str | None = None,
    reasoning_config: dict[str, Any] | None = None,
    timeout_s: int,
    tool_calls: list[dict[str, Any]],
    submit_orders_tool_id: str,
    error_detail: str,
    warnings: list[str] | None = None,
    model_invocations: list[RuntimeModelInvocation] | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Split a rejected order sheet into valid/rejected and, if anything survives, return a
    salvage result for the caller to adjudicate.

    Returns a ``(salvaged, rejected)`` tuple. ``salvaged`` is ``None`` when nothing survives
    (so the caller keeps its existing degrade) or when partial validation was unavailable -- but
    ``rejected`` is always populated with the ADR 0010 rejected-entry records, so the caller can
    persist every rejected agent order even when the whole sheet is illegal. Only invoked on the
    final illegal-order attempt, after the normal correction retries have already failed to fix
    the sheet.

    Per ADR 0009, a partially illegal sheet is still one reason-coded ``DEGRADED_EVENT`` (this
    is what fed both the Replay UI and the compliance metric): ``reason="ILLEGAL_ORDER"`` and a
    ``fallback="SALVAGE"`` value distinct from the all-or-nothing ``HOLD``/``DISBAND`` fallbacks,
    carrying the salvaged/rejected orders on the same frame rather than a separate frame type.

    When a subset is salvaged, the Harness session's pending ``submit_orders`` tool use is
    resolved with a success result describing what was salvaged and what was rejected, so
    the agent's in-session tool use is left in a coherent state. When nothing survives, the
    pending tool use is closed with an error result instead.
    """
    results = _validate_partial(game_state, power, orders, action)
    salvaged = [entry["order"] for entry in results if entry.get("error") is None]
    rejected = _rejected_entries(results)
    if not salvaged:
        # Without a result the session records the call as "Tool was interrupted", which models
        # then read as a technical failure.
        _send_confirmation(
            harness_arn=harness_arn,
            game_id=game_id,
            power=power,
            model_id=model_id,
            provider=provider,
            memory_window_years=memory_window_years,
            additional_instructions=additional_instructions,
            reasoning_config=reasoning_config,
            timeout_s=timeout_s,
            tool_calls=tool_calls,
            tool_results=_uniform_error_results(
                tool_calls, f"{error_detail} This submission was rejected and will not be applied."
            ),
            model_invocations=model_invocations,
        )
        return None, rejected
    _log_event(
        logging.INFO,
        "Salvaged legal orders from an otherwise-illegal sheet",
        gameId=game_id,
        power=power,
        stage=stage,
        salvagedCount=len(salvaged),
        rejectedCount=len(rejected),
    )
    payload: dict[str, Any] = {
        "power": power,
        "reason": "ILLEGAL_ORDER",
        "fallback": "SALVAGE",
        "stage": stage,
        "detail": (f"{len(salvaged)} order(s) salvaged, {len(rejected)} rejected."),
        "orders": salvaged,
        "rejected": rejected,
        **({"warnings": warnings} if warnings else {}),
    }
    add_token_usage(payload, model_invocations)
    confirmation_text = (
        f"Partial sheet accepted: {len(salvaged)} order(s) salvaged, {len(rejected)} rejected."
    )
    _send_confirmation(
        harness_arn=harness_arn,
        game_id=game_id,
        power=power,
        model_id=model_id,
        provider=provider,
        memory_window_years=memory_window_years,
        additional_instructions=additional_instructions,
        reasoning_config=reasoning_config,
        timeout_s=timeout_s,
        tool_calls=tool_calls,
        tool_results=_uniform_success_results(tool_calls, submit_orders_tool_id, confirmation_text),
        model_invocations=model_invocations,
    )
    add_token_usage(payload, model_invocations)
    write_frames(
        game_id,
        [
            {
                "type": "DEGRADED_EVENT",
                "phase": phase,
                "timestamp": datetime.now(UTC).isoformat(),
                "payload": payload,
            }
        ],
    )
    return {"power": power, "orders": salvaged, "rejected": rejected}, rejected
