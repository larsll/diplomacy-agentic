"""Orders-phase turn handler: invoke, validate via the engine, persist."""

import logging
from datetime import UTC, datetime
from typing import Any

from agents.adapter_types import AgentMalformedOutputError, AgentTimeoutError
from agents.runtime_bridge.client import RuntimeModelInvocation
from orchestration.frame_writer import write_frames
from orchestration.negotiation_context import load_messages_for_round

from ._common import (
    _additional_instructions,
    _log_event,
    _memory_window_years,
    _reasoning_config,
    _timeout_detail,
)
from .client import _invoke_once
from .context import _render_turn_context
from .degrade import _write_orders_degraded
from .messages import (
    _continue_messages,
    _no_tool_use_correction_message,
    _send_confirmation,
    _tool_result_message,
    _uniform_error_results,
    _uniform_success_results,
)
from .order_shape import with_order_shape_hint
from .recovery import _recover_move_destination, _recover_orders_fixed
from .token_usage import add_token_usage, start_turn_log
from .validation import _salvage_valid_orders, _validate_orders


def _orders_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run one power's orders turn end-to-end: invoke, validate via the engine, persist.

    Consolidates what was previously a Step Functions Map itemProcessor chain (invoke Harness,
    extract orders, validate via the engine Lambda, write frames - retried by starting a brand
    new, disconnected Harness invocation) into one Lambda invocation with an in-session Converse
    toolResult correction loop, mirroring negotiation_turn_handler: a missing or illegal
    submit_orders call is fed back to the Harness as a toolResult confirming success/failure in
    the same session, so it can correct itself instead of starting over with no memory of why.
    """
    event = {**event, "harnessArn": event.get("runtimeArn") or event["harnessArn"]}
    stateless = False
    game_id = event["gameId"]
    power = event["power"]
    game_state = event["gameState"]
    phase = game_state["phase"]
    retry_limit = event["config"]["timing"]["orderRetryLimit"]
    timeout_s = event["config"]["timing"]["modelCallTimeoutSeconds"]
    negotiation_round = event.get("negotiationRound")
    inbox = (
        load_messages_for_round(game_id, power, phase, negotiation_round)
        if negotiation_round is not None
        else []
    )
    messages: list[dict[str, Any]] = [
        {
            "role": "user",
            "content": [
                {"text": _render_turn_context({**event, "phase": "orders", "inbox": inbox})}
            ],
        }
    ]
    model_invocations: list[RuntimeModelInvocation] = start_turn_log()

    for attempt in range(retry_limit + 1):
        try:
            tool_calls = _invoke_once(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power=power,
                model_id=event.get("modelId"),
                provider=event.get("provider"),
                memory_window_years=_memory_window_years(event),
                additional_instructions=_additional_instructions(event),
                reasoning_config=_reasoning_config(event),
                messages=messages,
                timeout_s=timeout_s,
                model_invocations=model_invocations,
            )
        except AgentTimeoutError:
            return _write_orders_degraded(
                game_id,
                power,
                phase,
                "TIMEOUT",
                _timeout_detail(timeout_s),
                model_invocations=model_invocations,
            )
        except AgentMalformedOutputError as error:
            if attempt == retry_limit:
                return _write_orders_degraded(
                    game_id,
                    power,
                    phase,
                    "MALFORMED_OUTPUT",
                    str(error),
                    model_invocations=model_invocations,
                )
            messages = _continue_messages(
                messages, _no_tool_use_correction_message(str(error)), stateless=stateless
            )
            continue

        submit_orders_call = next(
            (call for call in tool_calls if call["name"] == "submit_orders"), None
        )
        if submit_orders_call is None or "orders" not in submit_orders_call["input"]:
            detail = (
                "You did not call submit_orders this turn. Call submit_orders with exactly one "
                "order for every unit you control."
            )
            if attempt == retry_limit:
                return _write_orders_degraded(
                    game_id,
                    power,
                    phase,
                    "MALFORMED_OUTPUT",
                    detail,
                    model_invocations=model_invocations,
                )
            messages = _continue_messages(
                messages,
                _tool_result_message(tool_calls, _uniform_error_results(tool_calls, detail)),
                stateless=stateless,
            )
            continue

        orders = submit_orders_call["input"]["orders"]
        raw_orders = orders
        orders, order_warnings = _recover_move_destination(power, orders)
        error_detail = _validate_orders(game_state, power, orders)
        if error_detail is not None:
            orders, error_detail = _recover_orders_fixed(
                submit_orders_call,
                orders,
                error_detail,
                lambda candidate: _validate_orders(game_state, power, candidate),
            )
            if error_detail is None:
                _log_event(
                    logging.INFO,
                    "Recovered orders from orders_fixed",
                    gameId=game_id,
                    power=power,
                    orders=orders,
                )
        if error_detail is None:
            payload: dict[str, Any] = {"power": power, "orders": orders}
            if order_warnings:
                payload["warnings"] = order_warnings
            _log_event(
                logging.INFO,
                "Orders accepted",
                gameId=game_id,
                power=power,
                orders=orders,
                warnings=order_warnings,
            )
            confirmation_text = "Orders accepted and applied."
            if order_warnings:
                confirmation_text += " " + " ".join(order_warnings)
            _send_confirmation(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power=power,
                model_id=event.get("modelId"),
                provider=event.get("provider"),
                memory_window_years=_memory_window_years(event),
                additional_instructions=_additional_instructions(event),
                reasoning_config=_reasoning_config(event),
                timeout_s=timeout_s,
                tool_calls=tool_calls,
                tool_results=_uniform_success_results(
                    tool_calls, submit_orders_call["id"], confirmation_text
                ),
                model_invocations=model_invocations,
            )
            add_token_usage(payload, model_invocations)
            write_frames(
                game_id,
                [
                    {
                        "type": "ORDER_SUBMITTED",
                        "phase": phase,
                        "timestamp": datetime.now(UTC).isoformat(),
                        "payload": payload,
                    }
                ],
            )
            return {"power": power, "orders": orders}
        if attempt == retry_limit:
            salvaged, rejected = _salvage_valid_orders(
                game_id,
                power,
                phase,
                "ORDERS",
                orders,
                "validate_orders_partial",
                game_state,
                harness_arn=event["harnessArn"],
                model_id=event.get("modelId"),
                provider=event.get("provider"),
                memory_window_years=_memory_window_years(event),
                additional_instructions=_additional_instructions(event),
                reasoning_config=_reasoning_config(event),
                timeout_s=timeout_s,
                tool_calls=tool_calls,
                submit_orders_tool_id=submit_orders_call["id"],
                error_detail=error_detail,
                warnings=order_warnings,
                model_invocations=model_invocations,
            )
            if salvaged is not None:
                return salvaged
            return _write_orders_degraded(
                game_id,
                power,
                phase,
                "ILLEGAL_ORDER",
                error_detail,
                warnings=order_warnings,
                rejected=rejected,
                model_invocations=model_invocations,
            )
        messages = _continue_messages(
            messages,
            _tool_result_message(
                tool_calls,
                [
                    {
                        "toolUseId": call["id"],
                        "status": "error",
                        "content": [
                            {"text": with_order_shape_hint(error_detail, "ORDERS", raw_orders)}
                            if call["id"] == submit_orders_call["id"]
                            else {
                                "text": "Not evaluated: submit_orders for this turn was rejected."
                            }
                        ],
                    }
                    for call in tool_calls
                ],
            ),
            stateless=stateless,
        )
    # Unreachable: the loop above always returns on or before the final attempt.
    raise AssertionError("orders_turn_handler loop exited without returning")
