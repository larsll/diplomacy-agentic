"""Invoke an AgentCore Harness and collect its structured tool-use response."""

from __future__ import annotations

import enum
import json
import logging
import os
import re
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from functools import cache, lru_cache
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, ReadTimeoutError

from agents.adapter_types import (
    AgentMalformedOutputError,
    AgentTimeoutError,
    BedrockThrottlingError,
)
from orchestration.frame_writer import write_frames
from orchestration.negotiation_context import load_inbox
from orchestration.negotiation_writer import evaluate_negotiation_turn

logger = logging.getLogger(__name__)
logger.setLevel(os.environ.get("LOG_LEVEL", "INFO"))


def _log_event(level: int, message: str, **fields: Any) -> None:
    # Lambda's default text formatter only renders attributes referenced in its format string, so
    # logger.info(msg, extra={...}) silently drops the extra dict in CloudWatch - inline the
    # fields into the message text itself so they always show up.
    logger.log(level, "%s %s", message, json.dumps(fields, default=str))


_MODEL_CATALOG_PATH = Path(__file__).parent.parent / "config" / "model-catalog.json"
# Bounds how many in-session corrections a negotiation turn gets before falling back to SKIP -
# keeps a single confused model from looping indefinitely on one power's turn.
_MAX_TOOL_CORRECTION_ATTEMPTS = 2
# Bounds re-asks for the best-effort diary and narrator turns (issue #43): unlike order-critical
# handlers these are not game-blocking, but a single confused model response should not silently
# produce an empty diary or blank narration. 2 retries (3 total attempts) matches the negotiation
# handler's correction budget and keeps latency bounded for a non-critical phase.
_MAX_DIARY_NARRATOR_RETRY_ATTEMPTS = 2
# A diary summary shorter than this (after stripping whitespace) is treated as a degenerate
# near-empty answer (e.g. gemma returning summary="." / plan=":") - rejected and re-asked rather
# than persisted, so "empty" diaries are not written to the frame log (issue #43 follow-up).
_MIN_DIARY_SUMMARY_LENGTH = 10
# Falls back to this when a handler has no config.timing.modelCallTimeoutSeconds to thread
# through (e.g. the generic lambda_handler path, only exercised directly by tests today) -
# matches the config default.
_DEFAULT_MODEL_CALL_TIMEOUT_SECONDS = 90


@cache
def _agentcore_client(read_timeout_s: int) -> Any:
    # boto3's default read_timeout (60s) is shorter than a real model call can take (observed
    # >90s for some models/thinking modes), so the client silently abandons the Harness's
    # streaming response mid-generation. That abrupt disconnect is what causes the harness-side
    # "Failed to detach context" OpenTelemetry errors (GeneratorExit thrown into its still-
    # running event loop) - an explicit read_timeout matching the caller's own budget avoids it.
    return boto3.client(
        "bedrock-agentcore", config=Config(read_timeout=read_timeout_s, connect_timeout=10)
    )


@lru_cache(maxsize=1)
def _model_catalog_by_id() -> Mapping[str, Mapping[str, Any]]:
    catalog = json.loads(_MODEL_CATALOG_PATH.read_text(encoding="utf-8"))
    return {entry["modelId"]: entry for entry in catalog}


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run one Harness turn with private per-game, per-power memory identity."""
    tool_calls = _invoke_once(
        harness_arn=event["harnessArn"],
        game_id=event["gameId"],
        power=event["power"],
        model_id=event.get("modelId"),
        messages=[{"role": "user", "content": [{"text": _render_turn_context(event)}]}],
    )
    submit_orders = next((call for call in tool_calls if call["name"] == "submit_orders"), None)
    diary_entry = next((call for call in tool_calls if call["name"] == "diary_entry"), None)
    narrate = next((call for call in tool_calls if call["name"] == "narrate"), None)
    result: dict[str, Any] = {"toolCalls": tool_calls}
    if submit_orders is not None:
        result["submitOrders"] = submit_orders
    if diary_entry is not None:
        result["diaryEntry"] = diary_entry
    if narrate is not None:
        result["narration"] = narrate
    return result


def negotiation_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run one power's negotiation turn end-to-end: load inbox, invoke, validate, persist.

    Consolidates what was previously three chained Step Functions Tasks (load context, invoke
    Harness, write messages) into one Lambda invocation, and replaces the old "raise on any
    malformed tool call" behavior with a proper Converse toolResult loop: an invalid
    send_messages/unknown tool call gets fed back to the Harness in the same session so it can
    correct itself, instead of failing the whole turn on the first mistake.
    """
    game_id = event["gameId"]
    power = event["power"]
    phase = event["gameState"]["phase"]
    round_number = event.get("round", 1)
    max_messages = event["config"]["timing"]["maxMessagesPerAgentPerRound"]
    timeout_s = event["config"]["timing"]["modelCallTimeoutSeconds"]
    inbox = load_inbox(game_id, power, phase, round_number)
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"text": _render_turn_context({**event, "inbox": inbox})}]}
    ]

    for attempt in range(_MAX_TOOL_CORRECTION_ATTEMPTS + 1):
        try:
            tool_calls = _invoke_once(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power=power,
                model_id=event.get("modelId"),
                messages=messages,
                timeout_s=timeout_s,
            )
        except AgentTimeoutError:
            return _write_negotiation_degraded(game_id, power, phase, "TIMEOUT")
        except AgentMalformedOutputError as error:
            if attempt == _MAX_TOOL_CORRECTION_ATTEMPTS:
                return _write_negotiation_degraded(
                    game_id,
                    power,
                    phase,
                    "MALFORMED_OUTPUT",
                    str(error),
                )
            messages = _no_tool_use_correction_message(str(error))
            continue

        timestamp = datetime.now(UTC).isoformat()
        result = evaluate_negotiation_turn(
            power, phase, round_number, timestamp, tool_calls, max_messages
        )
        if result.all_valid:
            write_frames(game_id, result.frames)
            written = sum(1 for frame in result.frames if frame["type"] == "MESSAGE")
            _send_confirmation(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power=power,
                model_id=event.get("modelId"),
                timeout_s=timeout_s,
                tool_calls=tool_calls,
                tool_results=[
                    {
                        "toolUseId": tool_result.tool_use_id,
                        "status": tool_result.status,
                        "content": [{"text": tool_result.text}],
                    }
                    for tool_result in result.tool_results
                ],
            )
            return {"written": written, "ready": result.ready}
        if attempt == _MAX_TOOL_CORRECTION_ATTEMPTS:
            detail = "; ".join(r.text for r in result.tool_results if r.status == "error")
            return _write_negotiation_degraded(game_id, power, phase, "MALFORMED_OUTPUT", detail)
        # The Harness/strands session doesn't reliably persist the assistant's toolUse turn
        # before this immediately-following invoke, so it must be replayed alongside the
        # toolResult - but not the earlier context/history, which the session does retain.
        messages = _tool_result_message(
            tool_calls,
            [
                {
                    "toolUseId": tool_result.tool_use_id,
                    "status": tool_result.status,
                    "content": [{"text": tool_result.text}],
                }
                for tool_result in result.tool_results
            ],
        )
    # Unreachable: the loop above always returns on or before the final attempt.
    raise AssertionError("negotiation_turn_handler loop exited without returning")


def _safety_net(
    core: Callable[[dict[str, Any], Any], dict[str, Any]],
    degrade: Callable[..., dict[str, Any]],
) -> Callable[[dict[str, Any], Any], dict[str, Any]]:
    """Wrap a turn handler so an uncaught exception degrades the turn instead of 500-ing.

    Step Functions' ``States.ALL`` catch currently hardcodes ``reason: "TIMEOUT"`` for *any*
    Lambda failure, which conflates a real timeout with, e.g., a stray ``KeyError`` (issue #32).
    This closes that gap at the source: ``BedrockThrottlingError`` and ``AgentTimeoutError`` are
    re-raised untouched (preserving the SFN ``addRetry`` on throttling and the handler's own
    TIMEOUT degrade), while any other unexpected exception is logged and degraded with a distinct
    ``UNEXPECTED_ERROR`` reason so it is never again mislabelled as a timeout.
    """

    def wrapper(event: dict[str, Any], context: Any) -> dict[str, Any]:
        try:
            return core(event, context)
        except (BedrockThrottlingError, AgentTimeoutError):
            raise
        except Exception as error:
            game_id = event.get("gameId")
            power = event.get("power")
            phase = event.get("gameState", {}).get("phase")
            if None in (game_id, power, phase):
                # Cannot write a meaningful frame without these - let the existing SFN catch
                # handle it rather than raising a second, confusing error here.
                raise
            _log_event(
                logging.ERROR,
                "Unexpected error degrading turn to fallback",
                gameId=game_id,
                power=power,
                phase=phase,
                error=repr(error),
            )
            detail = f"Unexpected error: {error!r}"
            return degrade(game_id, power, phase, "UNEXPECTED_ERROR", detail)

    return wrapper


def _orders_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run one power's orders turn end-to-end: invoke, validate via the engine, persist.

    Consolidates what was previously a Step Functions Map itemProcessor chain (invoke Harness,
    extract orders, validate via the engine Lambda, write frames - retried by starting a brand
    new, disconnected Harness invocation) into one Lambda invocation with an in-session Converse
    toolResult correction loop, mirroring negotiation_turn_handler: a missing or illegal
    submit_orders call is fed back to the Harness as a toolResult confirming success/failure in
    the same session, so it can correct itself instead of starting over with no memory of why.
    """
    game_id = event["gameId"]
    power = event["power"]
    game_state = event["gameState"]
    phase = game_state["phase"]
    retry_limit = event["config"]["timing"]["orderRetryLimit"]
    timeout_s = event["config"]["timing"]["modelCallTimeoutSeconds"]
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"text": _render_turn_context({**event, "phase": "orders"})}]}
    ]

    for attempt in range(retry_limit + 1):
        try:
            tool_calls = _invoke_once(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power=power,
                model_id=event.get("modelId"),
                messages=messages,
                timeout_s=timeout_s,
            )
        except AgentTimeoutError:
            return _write_orders_degraded(game_id, power, phase, "TIMEOUT")
        except AgentMalformedOutputError as error:
            if attempt == retry_limit:
                return _write_orders_degraded(game_id, power, phase, "MALFORMED_OUTPUT", str(error))
            messages = _no_tool_use_correction_message(str(error))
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
                return _write_orders_degraded(game_id, power, phase, "MALFORMED_OUTPUT", detail)
            messages = _tool_result_message(tool_calls, _uniform_error_results(tool_calls, detail))
            continue

        orders = submit_orders_call["input"]["orders"]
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
            confirmation_text = "Orders accepted and applied."
            if order_warnings:
                confirmation_text += " " + " ".join(order_warnings)
            _send_confirmation(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power=power,
                model_id=event.get("modelId"),
                timeout_s=timeout_s,
                tool_calls=tool_calls,
                tool_results=_uniform_success_results(
                    tool_calls, submit_orders_call["id"], confirmation_text
                ),
            )
            return {"power": power, "orders": orders}
        if attempt == retry_limit:
            salvaged = _salvage_valid_orders(
                game_id, power, phase, "ORDERS", orders, "validate_orders_partial", game_state,
                harness_arn=event["harnessArn"],
                model_id=event.get("modelId"),
                timeout_s=timeout_s,
                tool_calls=tool_calls,
                submit_orders_tool_id=submit_orders_call["id"],
                warnings=order_warnings,
            )
            if salvaged is not None:
                return salvaged
            return _write_orders_degraded(
                game_id, power, phase, "ILLEGAL_ORDER", error_detail, warnings=order_warnings
            )
        messages = _tool_result_message(
            tool_calls,
            [
                {
                    "toolUseId": call["id"],
                    "status": "error",
                    "content": [
                        {"text": error_detail}
                        if call["id"] == submit_orders_call["id"]
                        else {"text": "Not evaluated: submit_orders for this turn was rejected."}
                    ],
                }
                for call in tool_calls
            ],
        )
    # Unreachable: the loop above always returns on or before the final attempt.
    raise AssertionError("orders_turn_handler loop exited without returning")


def _retreats_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run one power's retreats turn end-to-end: invoke, validate via the engine, persist.

    Consolidates what was previously a Step Functions Map itemProcessor chain
    (invoke Harness, extract retreat orders, validate via the engine Lambda,
    write frames - retried by starting a brand new, disconnected Harness
    invocation) into one Lambda invocation with an in-session Converse
    toolResult correction loop, mirroring negotiation_turn_handler.
    """
    game_id = event["gameId"]
    power = event["power"]
    game_state = event["gameState"]
    phase = game_state["phase"]
    retry_limit = event["config"]["timing"]["orderRetryLimit"]
    timeout_s = event["config"]["timing"]["modelCallTimeoutSeconds"]
    messages: list[dict[str, Any]] = [
        {
            "role": "user",
            "content": [{"text": _render_turn_context({**event, "phase": "retreats"})}],
        }
    ]

    for attempt in range(retry_limit + 1):
        try:
            tool_calls = _invoke_once(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power=power,
                model_id=event.get("modelId"),
                messages=messages,
                timeout_s=timeout_s,
            )
        except AgentTimeoutError:
            return _write_retreats_degraded(game_id, power, phase, "TIMEOUT")
        except AgentMalformedOutputError as error:
            if attempt == retry_limit:
                return _write_retreats_degraded(
                    game_id, power, phase, "MALFORMED_OUTPUT", str(error)
                )
            messages = _no_tool_use_correction_message(str(error))
            continue

        # Check for submit_orders call
        submit_orders_call = next(
            (call for call in tool_calls if call["name"] == "submit_orders"), None
        )
        if submit_orders_call is None or "orders" not in submit_orders_call["input"]:
            detail = (
                "You did not call submit_orders this turn. Call submit_orders with exactly one "
                "RETREAT or DISBAND order for every unit you control."
            )
            if attempt == retry_limit:
                return _write_retreats_degraded(game_id, power, phase, "MALFORMED_OUTPUT", detail)
            messages = _tool_result_message(tool_calls, _uniform_error_results(tool_calls, detail))
            continue

        orders = submit_orders_call["input"]["orders"]
        error_detail = _validate_retreat_orders(game_state, power, orders)
        if error_detail is not None:
            orders, error_detail = _recover_orders_fixed(
                submit_orders_call,
                orders,
                error_detail,
                lambda candidate: _validate_retreat_orders(game_state, power, candidate),
            )
            if error_detail is None:
                _log_event(
                    logging.INFO,
                    "Recovered retreat orders from orders_fixed",
                    gameId=game_id,
                    power=power,
                    orders=orders,
                )
        if error_detail is None:
            write_frames(
                game_id,
                [
                    {
                        "type": "ORDER_SUBMITTED",
                        "phase": phase,
                        "timestamp": datetime.now(UTC).isoformat(),
                        "payload": {"power": power, "orders": orders},
                    }
                ],
            )
            _send_confirmation(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power=power,
                model_id=event.get("modelId"),
                timeout_s=timeout_s,
                tool_calls=tool_calls,
                tool_results=_uniform_success_results(
                    tool_calls, submit_orders_call["id"], "Retreat orders accepted and applied."
                ),
            )
            return {"power": power, "orders": orders}
        if attempt == retry_limit:
            salvaged = _salvage_valid_orders(
                game_id,
                power,
                phase,
                "RETREATS",
                orders,
                "validate_retreat_orders_partial",
                game_state,
                harness_arn=event["harnessArn"],
                model_id=event.get("modelId"),
                timeout_s=timeout_s,
                tool_calls=tool_calls,
                submit_orders_tool_id=submit_orders_call["id"],
            )
            if salvaged is not None:
                return salvaged
            return _write_retreats_degraded(game_id, power, phase, "ILLEGAL_ORDER", error_detail)
        messages = _tool_result_message(
            tool_calls,
            [
                {
                    "toolUseId": call["id"],
                    "status": "error",
                    "content": [
                        {"text": error_detail}
                        if call["id"] == submit_orders_call["id"]
                        else {"text": "Not evaluated: retreat order for this turn was rejected."}
                    ],
                }
                for call in tool_calls
            ],
        )
    # Unreachable: the loop above always returns on or before the final attempt.
    raise AssertionError("retreats_turn_handler loop exited without returning")


class _ForfeitOutcome(enum.Enum):
    """Distinguishes why `_confirm_build_forfeiture` returned no override orders."""

    CONFIRMED = "confirmed"  # the agent explicitly re-submitted an empty sheet
    FAILED = "failed"  # the re-ask itself timed out, was malformed, or had no legal salvage


def _maybe_confirm_build_forfeiture(
    event: dict[str, Any], game_id: str, power: str, phase: str
) -> dict[str, Any] | _ForfeitOutcome | None:
    """Issue #33: gate the build-forfeit re-ask on a non-empty quota before delegating.

    Returns ``None`` (no re-ask) when the quota is zero or unspecified, so a power with
    nothing to build can forfeit an empty sheet without an extra confirmation round-trip.
    """
    required_count = event.get("requiredCount")
    if not (isinstance(required_count, int) and required_count > 0):
        return None
    return _confirm_build_forfeiture(event, game_id, power, phase)


def _confirm_build_forfeiture(
    event: dict[str, Any], game_id: str, power: str, phase: str
) -> dict[str, Any] | _ForfeitOutcome:
    """Issue #33: make one confirmation ask before silently forfeiting a build quota.

    Returns a normal ``{"power", "orders"}`` result when the agent re-submits a legal
    non-empty subset of builds on this final confirmation call; ``_ForfeitOutcome.CONFIRMED``
    when the agent explicitly re-submits an empty list (that re-ask's own tool use is
    resolved here before returning); or ``_ForfeitOutcome.FAILED`` when the re-ask itself
    times out, returns malformed or no ``submit_orders`` output, or replaces the sheet with
    an all-invalid one. Nothing is explicitly confirmed in the ``FAILED`` case, so callers
    must not treat it the same as a silent forfeit.
    """
    retry_reason = (
        "Are you sure you want to forfeit your build(s)? Re-submit your BUILD "
        "orders, or submit an empty list to confirm the forfeiture."
    )
    messages = [
        {
            "role": "user",
            "content": [
                {
                    "text": _render_turn_context(
                        {
                            **event,
                            "phase": "builds",
                            "retryReason": retry_reason,
                            "retryErrorType": "ConfirmBuildForfeiture",
                        }
                    )
                }
            ],
        }
    ]
    try:
        tool_calls = _invoke_once(
            harness_arn=event["harnessArn"],
            game_id=game_id,
            power=power,
            model_id=event.get("modelId"),
            messages=messages,
            timeout_s=event["config"]["timing"]["modelCallTimeoutSeconds"],
        )
    except (AgentTimeoutError, AgentMalformedOutputError):
        return _ForfeitOutcome.FAILED
    submit_orders_call = next((c for c in tool_calls if c["name"] == "submit_orders"), None)
    if submit_orders_call is None or "orders" not in submit_orders_call["input"]:
        return _ForfeitOutcome.FAILED
    orders = submit_orders_call["input"]["orders"]
    orders, _ = _recover_missing_build_type(power, orders)
    orders, _ = _recover_build_unit_type(power, orders)
    if not orders:
        # Agent explicitly confirms the forfeiture; resolve this re-ask's own tool use.
        _send_confirmation(
            harness_arn=event["harnessArn"],
            game_id=game_id,
            power=power,
            model_id=event.get("modelId"),
            timeout_s=event["config"]["timing"]["modelCallTimeoutSeconds"],
            tool_calls=tool_calls,
            tool_results=_uniform_success_results(
                tool_calls, submit_orders_call["id"], "Forfeiture confirmed; no builds submitted."
            ),
        )
        return _ForfeitOutcome.CONFIRMED
    if _validate_builds_orders(event["gameState"], power, orders) is None:
        write_frames(
            game_id,
            [
                {
                    "type": "ORDER_SUBMITTED",
                    "phase": phase,
                    "timestamp": datetime.now(UTC).isoformat(),
                    "payload": {"power": power, "orders": orders},
                }
            ],
        )
        _send_confirmation(
            harness_arn=event["harnessArn"],
            game_id=game_id,
            power=power,
            model_id=event.get("modelId"),
            timeout_s=event["config"]["timing"]["modelCallTimeoutSeconds"],
            tool_calls=tool_calls,
            tool_results=_uniform_success_results(
                tool_calls, submit_orders_call["id"], "Build orders accepted and applied."
            ),
        )
        return {"power": power, "orders": orders}
    salvaged = _salvage_valid_orders(
        game_id,
        power,
        phase,
        "BUILDS",
        orders,
        "validate_adjustment_orders_partial",
        event["gameState"],
        harness_arn=event["harnessArn"],
        model_id=event.get("modelId"),
        timeout_s=event["config"]["timing"]["modelCallTimeoutSeconds"],
        tool_calls=tool_calls,
        submit_orders_tool_id=submit_orders_call["id"],
    )
    if salvaged is not None:
        return salvaged
    return _ForfeitOutcome.FAILED


def _builds_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run one power's builds turn end-to-end: invoke, validate, persist."""
    game_id = event["gameId"]
    power = event["power"]
    game_state = event["gameState"]
    phase = game_state["phase"]
    retry_limit = event["config"]["timing"]["orderRetryLimit"]
    timeout_s = event["config"]["timing"]["modelCallTimeoutSeconds"]
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"text": _render_turn_context({**event, "phase": "builds"})}]}
    ]

    for attempt in range(retry_limit + 1):
        try:
            tool_calls = _invoke_once(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power=power,
                model_id=event.get("modelId"),
                messages=messages,
                timeout_s=timeout_s,
            )
        except AgentTimeoutError:
            # Issue #33: a timeout forfeits the build quota; make one confirmation ask first.
            confirmed = _maybe_confirm_build_forfeiture(event, game_id, power, phase)
            if isinstance(confirmed, dict):
                return confirmed
            return _write_builds_degraded(game_id, power, phase, "TIMEOUT")
        except AgentMalformedOutputError as error:
            if attempt == retry_limit:
                # Issue #33: a final malformed output forfeits the build quota.
                confirmed = _maybe_confirm_build_forfeiture(event, game_id, power, phase)
                if isinstance(confirmed, dict):
                    return confirmed
                return _write_builds_degraded(game_id, power, phase, "MALFORMED_OUTPUT", str(error))
            messages = _no_tool_use_correction_message(str(error))
            continue

        # Check for submit_orders call
        submit_orders_call = next(
            (call for call in tool_calls if call["name"] == "submit_orders"), None
        )
        if submit_orders_call is None or "orders" not in submit_orders_call["input"]:
            detail = (
                "You did not call submit_orders this turn. Call submit_orders with exactly one "
                "BUILD or DISBAND order for every unit you control."
            )
            if attempt == retry_limit:
                # Issue #33: a final no-tool sheet forfeits the build quota.
                confirmed = _maybe_confirm_build_forfeiture(event, game_id, power, phase)
                if isinstance(confirmed, dict):
                    return confirmed
                return _write_builds_degraded(game_id, power, phase, "MALFORMED_OUTPUT", detail)
            messages = _tool_result_message(tool_calls, _uniform_error_results(tool_calls, detail))
            continue

        orders = submit_orders_call["input"]["orders"]
        orders, type_warnings = _recover_missing_build_type(power, orders)
        orders, unit_type_warnings = _recover_build_unit_type(power, orders)
        order_warnings = type_warnings + unit_type_warnings
        error_detail = _validate_builds_orders(game_state, power, orders)
        if error_detail is not None:
            orders, error_detail = _recover_orders_fixed(
                submit_orders_call,
                orders,
                error_detail,
                lambda candidate: _validate_builds_orders(game_state, power, candidate),
            )
            if error_detail is None:
                _log_event(
                    logging.INFO,
                    "Recovered build orders from orders_fixed",
                    gameId=game_id,
                    power=power,
                    orders=orders,
                )
        if error_detail is None:
            # Issue #33: an empty build sheet is a silent forfeiture of the quota;
            # make one confirmation ask before accepting it. Only an explicit empty
            # re-confirmation falls through to the silent-forfeit write below; a re-ask
            # that itself fails (timeout/malformed/no-tool/all-invalid) must not be
            # mistaken for an explicit confirmation.
            if not orders:
                confirmed = _maybe_confirm_build_forfeiture(event, game_id, power, phase)
                if isinstance(confirmed, dict):
                    return confirmed
                if confirmed is _ForfeitOutcome.FAILED:
                    return _write_builds_degraded(
                        game_id,
                        power,
                        phase,
                        "MALFORMED_OUTPUT",
                        "Build forfeiture could not be confirmed; the re-ask failed.",
                    )
            payload: dict[str, Any] = {"power": power, "orders": orders}
            if order_warnings:
                payload["warnings"] = order_warnings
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
            _send_confirmation(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power=power,
                model_id=event.get("modelId"),
                timeout_s=timeout_s,
                tool_calls=tool_calls,
                tool_results=_uniform_success_results(
                    tool_calls, submit_orders_call["id"], "Build orders accepted and applied."
                ),
            )
            return {"power": power, "orders": orders}
        if attempt == retry_limit:
            salvaged = _salvage_valid_orders(
                game_id,
                power,
                phase,
                "BUILDS",
                orders,
                "validate_adjustment_orders_partial",
                game_state,
                harness_arn=event["harnessArn"],
                model_id=event.get("modelId"),
                timeout_s=timeout_s,
                tool_calls=tool_calls,
                submit_orders_tool_id=submit_orders_call["id"],
                warnings=order_warnings,
            )
            if salvaged is not None:
                return salvaged
            # Issue #33: before silently forfeiting a non-empty build quota, make one
            # confirmation ask so the agent can re-submit a legal subset or confirm.
            confirmed = _maybe_confirm_build_forfeiture(event, game_id, power, phase)
            if isinstance(confirmed, dict):
                return confirmed
            return _write_builds_degraded(
                game_id, power, phase, "ILLEGAL_ORDER", error_detail, warnings=order_warnings
            )
        messages = _tool_result_message(
            tool_calls,
            [
                {
                    "toolUseId": call["id"],
                    "status": "error",
                    "content": [
                        {"text": error_detail}
                        if call["id"] == submit_orders_call["id"]
                        else {"text": "Not evaluated: build order for this turn was rejected."}
                    ],
                }
                for call in tool_calls
            ],
        )
    # Unreachable: the loop above always returns on or before the final attempt.
    raise AssertionError("builds_turn_handler loop exited without returning")


def narrator_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run the narrator's turn end-to-end: invoke, write a NARRATION frame, persist.

    Mirrors the other *_turn_handlers: a timeout is resolved immediately into a DEGRADED_EVENT
    frame, while a malformed reply or a missing narrate call is re-asked up to
    _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS times before degrading to SKIP. The game's running
    narrative summary carries forward unchanged on any failure.

    The narrator fires at the start of each season (recapping the season that just ended and
    setting the stage for the one about to begin). The success path returns both the updated
    running summary (``narrativeSummary``) and a readable recap (``narration``) that the
    negotiation turns for the new season inject into each power's context, so agents plan with
    the same picture a viewer just saw.
    """
    game_id = event["gameId"]
    phase = event["gameState"]["phase"]
    timeout_s = event["config"]["timing"]["modelCallTimeoutSeconds"]
    previous_summary = event.get("previousSummary") or ""
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"text": _render_turn_context({**event, "phase": "narrate"})}]}
    ]

    for attempt in range(_MAX_DIARY_NARRATOR_RETRY_ATTEMPTS + 1):
        try:
            tool_calls = _invoke_once(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power="NARRATOR",
                model_id=event.get("modelId"),
                messages=messages,
                timeout_s=timeout_s,
            )
        except AgentTimeoutError:
            return _write_narrator_degraded(game_id, phase, "TIMEOUT", previous_summary)
        except AgentMalformedOutputError as error:
            if attempt == _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS:
                return _write_narrator_degraded(
                    game_id, phase, "MALFORMED_OUTPUT", previous_summary, str(error)
                )
            messages = _no_tool_use_correction_message(str(error))
            continue

        narrate_call = next((call for call in tool_calls if call["name"] == "narrate"), None)
        if narrate_call is None:
            detail = (
                "You did not call narrate this turn. Call narrate with an overview of the "
                "season that just ended, per-country notes, opportunities, and a summary."
            )
            if attempt == _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS:
                return _write_narrator_degraded(
                    game_id, phase, "MALFORMED_OUTPUT", previous_summary, detail
                )
            messages = _tool_result_message(tool_calls, _uniform_error_results(tool_calls, detail))
            continue

        narrate_input = narrate_call["input"]
        payload = {
            "overview": narrate_input.get("overview"),
            "countries": narrate_input.get("countries", []),
            "opportunities": narrate_input.get("opportunities", []),
            "summary": narrate_input.get("summary"),
        }
        write_frames(
            game_id,
            [
                {
                    "type": "NARRATION",
                    "phase": phase,
                    "timestamp": datetime.now(UTC).isoformat(),
                    "payload": payload,
                }
            ],
        )
        return {
            "narrativeSummary": narrate_input.get("summary") or previous_summary,
            "narration": _render_narration_recap(payload),
        }
    # Unreachable: the loop above always returns on or before the final attempt.
    return _write_narrator_degraded(game_id, phase, "MALFORMED_OUTPUT", previous_summary)


def diary_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run one power's diary turn end-to-end: invoke, write a DIARY_ENTRY frame, persist.

    Best-effort like narrator_turn_handler: a timeout degrades immediately to SKIP, while a
    malformed reply, a missing diary_entry call, or a degenerate near-empty summary (shorter
    than _MIN_DIARY_SUMMARY_LENGTH) is re-asked up to _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS times
    before degrading. A missed diary entry never blocks the game.
    """
    game_id = event["gameId"]
    power = event["power"]
    phase = event["gameState"]["phase"]
    timeout_s = event["config"]["timing"]["modelCallTimeoutSeconds"]
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"text": _render_turn_context({**event, "phase": "diary"})}]}
    ]

    for attempt in range(_MAX_DIARY_NARRATOR_RETRY_ATTEMPTS + 1):
        try:
            tool_calls = _invoke_once(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power=power,
                model_id=event.get("modelId"),
                messages=messages,
                timeout_s=timeout_s,
            )
        except AgentTimeoutError:
            return _write_diary_degraded(game_id, power, phase, "TIMEOUT")
        except AgentMalformedOutputError as error:
            if attempt == _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS:
                return _write_diary_degraded(
                    game_id, power, phase, "MALFORMED_OUTPUT", str(error)
                )
            messages = _no_tool_use_correction_message(str(error))
            continue

        diary_call = next((call for call in tool_calls if call["name"] == "diary_entry"), None)
        if diary_call is None:
            detail = (
                "You did not call diary_entry this turn. Call diary_entry with a brief "
                "summary of what happened this turn and your plan for the next turn."
            )
            if attempt == _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS:
                return _write_diary_degraded(game_id, power, phase, "MALFORMED_OUTPUT", detail)
            messages = _tool_result_message(tool_calls, _uniform_error_results(tool_calls, detail))
            continue

        # Reject a degenerate near-empty summary (e.g. "." / ":") so it is not persisted as an
        # "empty" diary - the model is re-asked to produce a real sentence.
        summary = str(diary_call["input"].get("summary", "")).strip()
        if len(summary) < _MIN_DIARY_SUMMARY_LENGTH:
            detail = (
                f"Your diary summary was too brief ({len(summary)} characters). Call "
                "diary_entry again with a summary of at least "
                f"{_MIN_DIARY_SUMMARY_LENGTH} characters: what happened this turn and your "
                "plan for the next turn."
            )
            if attempt == _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS:
                return _write_diary_degraded(game_id, power, phase, "MALFORMED_OUTPUT", detail)
            messages = _tool_result_message(tool_calls, _uniform_error_results(tool_calls, detail))
            continue

        write_frames(
            game_id,
            [
                {
                    "type": "DIARY_ENTRY",
                    "phase": phase,
                    "timestamp": datetime.now(UTC).isoformat(),
                    "payload": {
                        "power": power,
                        "summary": diary_call["input"].get("summary", ""),
                        "plan": diary_call["input"].get("plan", ""),
                    },
                }
            ],
        )
        return {"written": True}
    # Unreachable: the loop above always returns on or before the final attempt.
    return _write_diary_degraded(game_id, power, phase, "MALFORMED_OUTPUT")


def _uniform_error_results(tool_calls: list[dict[str, Any]], detail: str) -> list[dict[str, Any]]:
    """Build an "error" toolResult for every call in a turn, e.g. when none was submit_orders."""
    return [
        {"toolUseId": call["id"], "status": "error", "content": [{"text": detail}]}
        for call in tool_calls
    ]


def _uniform_success_results(
    tool_calls: list[dict[str, Any]], accepted_call_id: str, accepted_text: str
) -> list[dict[str, Any]]:
    """Build a "success" toolResult for every call, crediting the one that was actually applied."""
    return [
        {
            "toolUseId": call["id"],
            "status": "success",
            "content": [
                {"text": accepted_text}
                if call["id"] == accepted_call_id
                else {"text": "Not evaluated: this turn's action already succeeded."}
            ],
        }
        for call in tool_calls
    ]


def _send_confirmation(
    *,
    harness_arn: str,
    game_id: str,
    power: str,
    model_id: str | None,
    tool_calls: list[dict[str, Any]],
    tool_results: list[dict[str, Any]],
    timeout_s: int = _DEFAULT_MODEL_CALL_TIMEOUT_SECONDS,
) -> None:
    """Send a final toolResult turn so the Harness session records this turn's outcome.

    Fire-and-forget: the turn's work is already validated and persisted, so a timeout or
    malformed reply here is not fatal to the caller - it would only leave the model's own
    session memory of "did this succeed?" incomplete for its next turn.
    """
    try:
        _invoke_once(
            harness_arn=harness_arn,
            game_id=game_id,
            power=power,
            model_id=model_id,
            messages=_tool_result_message(tool_calls, tool_results),
            timeout_s=timeout_s,
        )
    except (AgentTimeoutError, AgentMalformedOutputError, ClientError) as error:
        # Any failure here (including the harness's streaming "maximum token limit"
        # EventStreamError/ClientError) must never propagate: the caller has already
        # written this turn's frames, so a confirmation-call failure degrading the turn
        # would clobber work that was already valid and persisted.
        _log_event(
            logging.WARNING,
            "Confirmation call failed (ignored; turn already persisted)",
            gameId=game_id,
            power=power,
            error=repr(error),
        )


def _no_tool_use_correction_message(detail: str) -> list[dict[str, Any]]:
    """Build a corrective turn for when the Harness returned no tool-use content at all.

    Some models (observed: gpt-oss-120b) sometimes describe the intended submit_orders call as
    prose/JSON text instead of invoking it - there's no toolUse block to reply to as a toolResult
    here, so send a plain corrective instruction instead and give the model one more attempt
    rather than spending zero of the configured retry budget on this failure mode.
    """
    return [
        {
            "role": "user",
            "content": [
                {
                    "text": (
                        f"{detail} You must invoke the tool directly via tool-calling - do not "
                        "write the call or its arguments as plain text or inside a code block."
                    )
                }
            ],
        }
    ]


def _tool_result_message(
    tool_calls: list[dict[str, Any]], tool_results: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Build one toolUse/toolResult turn pair, without replaying any earlier history.

    The Harness/strands session doesn't reliably have the assistant's toolUse turn recorded
    yet by the time this immediately-following invoke starts (observed as a Bedrock
    ValidationException: "toolResult blocks... exceeds toolUse blocks of previous turn"), so it
    must be replayed here alongside the toolResult - but the earlier context/history the
    session does retain must not be resent, or it ends up duplicated.
    """
    return [
        {
            "role": "assistant",
            "content": [
                {"toolUse": {"toolUseId": call["id"], "name": call["name"], "input": call["input"]}}
                for call in tool_calls
            ],
        },
        {"role": "user", "content": [{"toolResult": result} for result in tool_results]},
    ]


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


def _validate_orders(game_state: Mapping[str, Any], power: str, orders: Any) -> str | None:
    """Validate submitted orders via the engine Lambda; return an error detail, or None if legal."""
    response = boto3.client("lambda").invoke(
        FunctionName=os.environ["ENGINE_FUNCTION_NAME"],
        Payload=json.dumps(
            {"action": "validate_orders", "state": game_state, "power": power, "orders": orders}
        ).encode("utf-8"),
    )
    if not response.get("FunctionError"):
        return None
    payload = json.loads(response["Payload"].read())
    return str(payload.get("errorMessage") or "Submitted orders are illegal.")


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
    if not response.get("FunctionError"):
        return None
    payload = json.loads(response["Payload"].read())
    return str(payload.get("errorMessage") or "Submitted retreat orders are illegal.")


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
    if not response.get("FunctionError"):
        return None
    payload = json.loads(response["Payload"].read())
    return str(payload.get("errorMessage") or "Submitted build orders are illegal.")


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
    timeout_s: int,
    tool_calls: list[dict[str, Any]],
    submit_orders_tool_id: str,
    warnings: list[str] | None = None,
) -> dict[str, Any] | None:
    """Split a rejected order sheet into valid/rejected and, if anything survives, return a
    salvage result for the caller to adjudicate.

    Returns ``None`` when nothing survives (so the caller keeps its existing degrade) or when
    partial validation was unavailable. Only invoked on the final illegal-order attempt, after
    the normal correction retries have already failed to fix the sheet.

    Per ADR 0009, a partially illegal sheet is still one reason-coded ``DEGRADED_EVENT`` (this
    is what fed both the Replay UI and the compliance metric): ``reason="ILLEGAL_ORDER"`` and a
    ``fallback="SALVAGE"`` value distinct from the all-or-nothing ``HOLD``/``DISBAND`` fallbacks,
    carrying the salvaged/rejected orders on the same frame rather than a separate frame type.

    When a subset is salvaged, the Harness session's pending ``submit_orders`` tool use is
    resolved with a success result describing what was salvaged and what was rejected, so
    the agent's in-session tool use is left in a coherent state.
    """
    results = _validate_partial(game_state, power, orders, action)
    salvaged = [entry["order"] for entry in results if entry.get("error") is None]
    rejected = [
        {"order": entry["order"], "reason": entry.get("error") or "Illegal order."}
        for entry in results
        if entry.get("error") is not None
    ]
    if not salvaged:
        return None
    _log_event(
        logging.INFO,
        "Salvaged legal orders from an otherwise-illegal sheet",
        gameId=game_id,
        power=power,
        stage=stage,
        salvagedCount=len(salvaged),
        rejectedCount=len(rejected),
    )
    write_frames(
        game_id,
        [
            {
                "type": "DEGRADED_EVENT",
                "phase": phase,
                "timestamp": datetime.now(UTC).isoformat(),
                "payload": {
                    "power": power,
                    "reason": "ILLEGAL_ORDER",
                    "fallback": "SALVAGE",
                    "stage": stage,
                    "detail": (
                        f"{len(salvaged)} order(s) salvaged, {len(rejected)} rejected."
                    ),
                    "orders": salvaged,
                    "rejected": rejected,
                    **({"warnings": warnings} if warnings else {}),
                },
            }
        ],
    )
    confirmation_text = (
        f"Partial sheet accepted: {len(salvaged)} order(s) salvaged, "
        f"{len(rejected)} rejected."
    )
    _send_confirmation(
        harness_arn=harness_arn,
        game_id=game_id,
        power=power,
        model_id=model_id,
        timeout_s=timeout_s,
        tool_calls=tool_calls,
        tool_results=_uniform_success_results(
            tool_calls, submit_orders_tool_id, confirmation_text
        ),
    )
    return {"power": power, "orders": salvaged, "rejected": rejected}


def _write_orders_degraded(
    game_id: str,
    power: str,
    phase: str,
    reason: str,
    detail: str = "",
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    _log_event(
        logging.WARNING,
        "Degrading orders turn to HOLD",
        gameId=game_id,
        power=power,
        phase=phase,
        reason=reason,
        detail=detail,
        warnings=warnings,
    )
    payload: dict[str, Any] = {
        "power": power,
        "reason": reason,
        "fallback": "HOLD",
        "stage": "ORDERS",
        "detail": detail,
    }
    if warnings:
        payload["warnings"] = warnings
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
    return {"power": power, "orders": []}


def _write_negotiation_degraded(
    game_id: str, power: str, phase: str, reason: str, detail: str = ""
) -> dict[str, Any]:
    _log_event(
        logging.WARNING,
        "Degrading negotiation turn to SKIP",
        gameId=game_id,
        power=power,
        phase=phase,
        reason=reason,
        detail=detail,
    )
    write_frames(
        game_id,
        [
            {
                "type": "DEGRADED_EVENT",
                "phase": phase,
                "timestamp": datetime.now(UTC).isoformat(),
                "payload": {
                    "power": power,
                    "reason": reason,
                    "fallback": "SKIP",
                    "stage": "NEGOTIATION",
                    "detail": detail,
                },
            }
        ],
    )
    return {"written": 0, "ready": False}


def _write_retreats_degraded(
    game_id: str, power: str, phase: str, reason: str, detail: str = ""
) -> dict[str, Any]:
    _log_event(
        logging.WARNING,
        "Degrading retreats turn to DISBAND",
        gameId=game_id,
        power=power,
        phase=phase,
        reason=reason,
        detail=detail,
    )
    write_frames(
        game_id,
        [
            {
                "type": "DEGRADED_EVENT",
                "phase": phase,
                "timestamp": datetime.now(UTC).isoformat(),
                "payload": {
                    "power": power,
                    "reason": reason,
                    "fallback": "DISBAND",
                    "stage": "RETREATS",
                    "detail": detail,
                },
            }
        ],
    )
    return {"power": power, "orders": []}


def _write_builds_degraded(
    game_id: str,
    power: str,
    phase: str,
    reason: str,
    detail: str = "",
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    _log_event(
        logging.WARNING,
        "Degrading builds turn to DISBAND",
        gameId=game_id,
        power=power,
        phase=phase,
        reason=reason,
        detail=detail,
        warnings=warnings,
    )
    payload: dict[str, Any] = {
        "power": power,
        "reason": reason,
        "fallback": "DISBAND",
        "stage": "BUILDS",
        "detail": detail,
    }
    if warnings:
        payload["warnings"] = warnings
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
    return {"power": power, "orders": []}


def _write_narrator_degraded(
    game_id: str, phase: str, reason: str, previous_summary: str, detail: str = ""
) -> dict[str, Any]:
    _log_event(
        logging.WARNING,
        "Degrading narrator turn to SKIP",
        gameId=game_id,
        phase=phase,
        reason=reason,
        detail=detail,
    )
    write_frames(
        game_id,
        [
            {
                "type": "DEGRADED_EVENT",
                "phase": phase,
                "timestamp": datetime.now(UTC).isoformat(),
                "payload": {
                    "power": "NARRATOR",
                    "reason": reason,
                    "fallback": "SKIP",
                    "stage": "NARRATION",
                    "detail": detail,
                },
            }
        ],
    )
    return {"narrativeSummary": previous_summary, "narration": ""}


def _write_diary_degraded(
    game_id: str, power: str, phase: str, reason: str, detail: str = ""
) -> dict[str, Any]:
    _log_event(
        logging.WARNING,
        "Degrading diary turn to SKIP",
        gameId=game_id,
        power=power,
        phase=phase,
        reason=reason,
        detail=detail,
    )
    write_frames(
        game_id,
        [
            {
                "type": "DEGRADED_EVENT",
                "phase": phase,
                "timestamp": datetime.now(UTC).isoformat(),
                "payload": {
                    "power": power,
                    "reason": reason,
                    "fallback": "SKIP",
                    "stage": "DIARY",
                    "detail": detail,
                },
            }
        ],
    )
    return {"written": False}


def _invoke_once(
    *,
    harness_arn: str,
    game_id: str,
    power: str,
    model_id: str | None,
    messages: list[dict[str, Any]],
    timeout_s: int = _DEFAULT_MODEL_CALL_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Call invoke_harness once and return its tool calls, raising on infra/protocol failures."""
    invoke_kwargs: dict[str, Any] = {
        "harnessArn": harness_arn,
        "runtimeSessionId": _agentcore_session_id(game_id, power),
        "actorId": _agentcore_actor_id(game_id, power),
        "messages": messages,
    }
    _log_event(
        logging.INFO,
        "Invoking harness",
        gameId=game_id,
        power=power,
        modelId=model_id,
        actorId=invoke_kwargs["actorId"],
        runtimeSessionId=invoke_kwargs["runtimeSessionId"],
        requestMessages=messages,
    )
    if model_id:
        bedrock_model_config: dict[str, Any] = {"modelId": model_id}
        catalog_entry = _model_catalog_by_id().get(model_id, {})
        # The catalog stores the exact object that belongs at bedrockModelConfig.additionalParams,
        # already shaped per model's apiFormat (nested additionalModelRequestFields for
        # Claude/converse_stream, flat reasoning for responses). Forward it with no re-wrapping.
        additional_params = catalog_entry.get("additionalParams")
        if additional_params:
            bedrock_model_config["additionalParams"] = additional_params
        # Non-Anthropic models (e.g. NVIDIA Nemotron) aren't served over the Converse API and
        # need the catalog to say so explicitly; omit the field to keep the harness's default.
        api_format = catalog_entry.get("apiFormat")
        if api_format:
            bedrock_model_config["apiFormat"] = api_format
        invoke_kwargs["model"] = {"bedrockModelConfig": bedrock_model_config}
    try:
        response = _agentcore_client(timeout_s).invoke_harness(**invoke_kwargs)
    except ReadTimeoutError as error:
        raise AgentTimeoutError("AgentCore Harness invocation timed out") from error
    except ClientError as error:
        error_code = error.response["Error"]["Code"]
        if error_code in {"ThrottlingException", "TooManyRequestsException"}:
            raise BedrockThrottlingError("AgentCore Harness invocation was throttled") from error
        if error_code in {"ModelTimeoutException", "TimeoutException"}:
            raise AgentTimeoutError("AgentCore Harness invocation timed out") from error
        raise

    try:
        tool_calls, text_output = _collect_tool_calls(response["stream"])
    except (KeyError, TypeError, ValueError) as error:
        raise AgentMalformedOutputError(
            f"Harness returned malformed tool use: {error!r}"
        ) from error
    if not tool_calls:
        raise AgentMalformedOutputError(
            f"Harness returned no tool use. Output was: {text_output or '(empty)'!r}"
        )
    _log_event(
        logging.INFO,
        "Harness returned tool calls",
        gameId=game_id,
        power=power,
        toolCalls=tool_calls,
        textOutput=text_output,
    )
    return tool_calls


def _agentcore_session_id(game_id: str, power: str) -> str:
    # Per-power (not shared per-game) so a single power's harness calls can be filtered/traced
    # independently - update scripts/inspect_agentcore_memory.py's _session_id in lockstep.
    value = f"GAME-{_sanitize_agentcore_id(game_id)}-{_sanitize_agentcore_id(power)}"
    return _ensure_min_length(value)


def _agentcore_actor_id(game_id: str, power: str) -> str:
    value = f"GAME-{_sanitize_agentcore_id(game_id)}-POWER-{_sanitize_agentcore_id(power)}"
    return _ensure_min_length(value)


def _ensure_min_length(value: str, minimum_length: int = 33) -> str:
    if len(value) >= minimum_length:
        return value
    return f"{value}-{('X' * (minimum_length - len(value)))}"


def _sanitize_agentcore_id(value: str) -> str:
    sanitized = "".join(ch if ch.isalnum() else "-" for ch in str(value))
    sanitized = sanitized.strip("-")
    return sanitized or "unknown"


def _render_turn_context(event: Mapping[str, Any]) -> str:
    if event.get("phase") == "orders":
        return _render_orders_context(event)
    if event.get("phase") == "retreats":
        return _render_retreats_context(event)
    if event.get("phase") == "builds":
        return _render_builds_context(event)
    if event.get("phase") == "diary":
        return _render_diary_context(event)
    if event.get("phase") == "narrate":
        return _render_narrate_context(event)
    round_number = int(event.get("round", 1))
    game_phase = event["gameState"]["phase"]
    inbox = event.get("inbox", [])
    notice = "Negotiation is open; no orders have been executed."
    if round_number > 1:
        notice = (
            "Other powers are still negotiating. Any orders submitted earlier have not been "
            "executed. Continue negotiating using the received messages below."
        )
    messages = "\n".join(
        f"{message['from']} -> {message['to']}: {message['body']}" for message in inbox
    )
    if not messages:
        messages = "(none)"
    # The season narration is constant for the season and public (derived from board state only)
    # - show it once, in round 1, alongside the board state, so each power plans with the same
    # sportscaster recap a viewer just read. Resending it every round would only burn tokens.
    narration = event.get("narration")
    narration_block = (
        f"The announcer's recap of the season that just ended (public - shared with every "
        f"power):\n{narration}\n\n"
        if narration
        else ""
    )
    # Board state doesn't change during negotiation (only adjudication changes it, which happens
    # after this phase ends) and the Harness's own session already has it from round 1 - resending
    # it every round only burns tokens.
    board_state = (
        narration_block
        + _describe_order_outcomes(event["gameState"].get("orderOutcomes"))
        + "\n\nCurrent authoritative game state:\n"
        + json.dumps(event["gameState"], sort_keys=True)
        if round_number == 1
        else ""
    )
    return (
        f"{game_phase} Negotiation round {round_number}. {notice}\n"
        "Use send_messages for private or public press - you may include multiple messages in "
        "a single call. Call end_negotiation once you have nothing more to say this round - it "
        "only signals readiness and does not submit any orders. submit_orders is for the "
        "separate orders phase later; calling it now will not record or execute your orders, "
        "so you must still call submit_orders again once the orders phase begins.\n\n"
        f"Received messages:\n{messages}" + board_state
    )


def _render_orders_context(event: Mapping[str, Any]) -> str:
    notice = (
        "Negotiation has ended. You must call submit_orders now with one order for every unit "
        "you control - calling end_negotiation or submit_orders during negotiation did not "
        "submit anything, this is a new, required call."
    )
    retry_reason = event.get("retryReason")
    if retry_reason:
        notice = (
            f"Your previous submission was rejected: {retry_reason} Call submit_orders again "
            "with a corrected, fully legal order set for every unit you control."
        )
    outcomes = _describe_order_outcomes(event["gameState"].get("orderOutcomes"))
    return f"{notice}{outcomes}\n\nCurrent authoritative game state:\n" + json.dumps(
        event["gameState"], sort_keys=True
    )


def _render_retreats_context(event: Mapping[str, Any]) -> str:
    notice = (
        "One or more of your units was dislodged. Call submit_orders now with exactly one "
        "RETREAT (with 'destination') or DISBAND order for each dislodged unit."
    )
    retry_reason = event.get("retryReason")
    if retry_reason:
        notice = (
            f"Your previous submission was rejected: {retry_reason} Call submit_orders again "
            "with a corrected, fully legal retreat order for every dislodged unit you control."
        )
    outcomes = _describe_order_outcomes(event["gameState"].get("orderOutcomes"))
    return f"{notice}{outcomes}\n\nCurrent authoritative game state:\n" + json.dumps(
        event["gameState"], sort_keys=True
    )


def _describe_order_outcomes(order_outcomes: Iterable[Mapping[str, Any]] | None) -> str:
    """Render the previous phase's per-order results as compact, authoritative text.

    pydip resolves every order simultaneously; a unit that didn't move often bounced against
    another unit (including one of the same power's own) rather than failing due to a reporting
    error, so spell that out explicitly instead of leaving models to infer it from a state diff.
    """
    if not order_outcomes:
        return ""
    lines = []
    for outcome in order_outcomes:
        location = outcome.get("location")
        destination = outcome.get("destination")
        order_type = outcome.get("type")
        result = outcome.get("result")
        target = f"{location} -> {destination}" if destination else location
        lines.append(f"  {outcome.get('power')}: {order_type} {target} ({result})")
    return (
        "\n\nResults of the previous phase's orders (authoritative - do not second-guess):\n"
        + "\n".join(lines)
    )


def _describe_build_location(location: Mapping[str, Any]) -> str:
    territory = location["territory"]
    fleet_coasts = location.get("fleet")
    if not fleet_coasts:
        return f"{territory} (ARMY only, location='{territory}')"
    if len(fleet_coasts) == 1:
        return (
            f"{territory} (ARMY at location='{territory}' or FLEET at location='{fleet_coasts[0]}')"
        )
    coasts = ", ".join(f"'{coast}'" for coast in fleet_coasts)
    return f"{territory} (ARMY at location='{territory}' or FLEET at one of: {coasts})"


def _render_builds_context(event: Mapping[str, Any]) -> str:
    required_count = event.get("requiredCount")
    if required_count is not None and int(required_count) > 0:
        available_locations = event.get("availableBuildLocations") or []
        if available_locations:
            locations_text = "; ".join(
                _describe_build_location(location) for location in available_locations
            )
            location_notice = (
                f"You can build at the following unoccupied home supply center(s): "
                f"{locations_text}. Any other location is illegal for a build this phase."
            )
        else:
            location_notice = (
                "All of your home supply centers are currently occupied, so you cannot "
                "build this phase."
            )
        notice = (
            f"It is your winter adjustment phase. You may BUILD up to {required_count} new "
            f"unit(s). {location_notice} Call submit_orders with your BUILD orders (each needs "
            "'unitType' and 'location'), or an empty order list to forfeit some or all of "
            "your builds."
        )
    elif required_count is not None and int(required_count) < 0:
        notice = (
            f"It is your winter adjustment phase. You must DISBAND {abs(int(required_count))} "
            "unit(s). Call submit_orders with that many DISBAND orders (each needs 'location')."
        )
    else:
        notice = (
            "It is your winter adjustment phase. Call submit_orders now with BUILD (with "
            "'unitType' and 'location') or DISBAND orders for the required number of units."
        )
    retry_reason = event.get("retryReason")
    if retry_reason and event.get("retryErrorType") == "ConfirmBuildForfeiture":
        notice = retry_reason
    elif retry_reason:
        notice = (
            f"Your previous submission was rejected: {retry_reason} Call submit_orders again "
            "with a corrected, fully legal set of build/disband orders."
        )
    outcomes = _describe_order_outcomes(event["gameState"].get("orderOutcomes"))
    return f"{notice}{outcomes}\n\nCurrent authoritative game state:\n" + json.dumps(
        event["gameState"], sort_keys=True
    )


def _render_diary_context(event: Mapping[str, Any]) -> str:
    outcomes = _describe_order_outcomes(event["gameState"].get("orderOutcomes"))
    return (
        "The movement phase has resolved. Before the next round of negotiation begins, call "
        "diary_entry to privately record what happened and your plan for next steps. This is "
        f"never seen by other powers.{outcomes}\n\n"
        "Resolved game state:\n" + json.dumps(event["gameState"], sort_keys=True)
    )


def _previous_season_label(phase: str) -> str:
    """Return the human-readable name of the season that ended just before `phase`.

    Phase strings look like '1901-FALL-MOVEMENT' or '1901-WINTER-ADJUSTMENT'. The season about
    to begin is the phase's own season; the season that just ended is the one before it in the
    cycle Spring -> Fall -> Winter -> (next year) Spring.
    """
    match = re.match(r"^(\d+)-(SPRING|FALL|WINTER)", phase)
    if not match:
        return "(the season that just ended)"
    year = int(match.group(1))
    current = match.group(2)
    if current == "SPRING":
        return f"Winter {year - 1}"
    if current == "FALL":
        return f"Spring {year}"
    return f"Fall {year}"


def _render_narrate_context(event: Mapping[str, Any]) -> str:
    previous_summary = event.get("previousSummary") or "(the game has just begun)"
    phase = event["gameState"]["phase"]
    is_welcome = bool(event.get("isWelcome")) or not str(previous_summary).strip()
    if is_welcome:
        intro = (
            "The game is about to begin. This is the opening season, so there is no previous "
            "season to recap yet - write a short welcome to the game instead. Introduce the "
            "board, the seven powers, and the openings that look most promising.\n\n"
        )
    else:
        recap_season = _previous_season_label(phase)
        intro = (
            f"The season that just ended is {recap_season}. A new season is about to begin. "
            "Call narrate with a sportscaster-style recap of the season that just ended "
            "(an overview, one entry per country, forward-looking opportunities, and an "
            "updated running summary), written for a general audience watching the game unfold.\n\n"
        )
    return (
        intro
        + "Ground every claim only in the board state and the running summary below. Never "
        "reveal information a viewer could not infer from the board state itself, such as "
        "private messages, negotiations, or a power's hidden plans.\n\n"
        f"Running summary of the game so far:\n{previous_summary}\n\n"
        "Current board state (authoritative - reflects every change from the season that just "
        "ended):\n" + json.dumps(event["gameState"], sort_keys=True)
    )


def _render_narration_recap(payload: Mapping[str, Any]) -> str:
    """Render a NARRATION payload as compact readable text for injection into negotiation context.

    This is what each power sees at the start of a season before negotiating - the same picture
    a viewer just read, used only as context for planning. It is derived entirely from public
    board state, so surfacing it to every power leaks nothing private.
    """
    parts: list[str] = []
    if payload.get("overview"):
        parts.append(f"Overview: {payload['overview']}")
    countries = payload.get("countries") or []
    if countries:
        lines = "\n".join(
            f"  {entry.get('power')}: {entry.get('note')}"
            for entry in countries
            if isinstance(entry, Mapping)
        )
        if lines:
            parts.append("Per power:\n" + lines)
    opportunities = payload.get("opportunities") or []
    if opportunities:
        bullets = "\n".join(f"  - {opportunity}" for opportunity in opportunities)
        parts.append("Opportunities to watch:\n" + bullets)
    if payload.get("summary"):
        parts.append(f"Running summary: {payload['summary']}")
    return "\n\n".join(part for part in parts if part)


def _collect_tool_calls(
    stream: Iterable[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], str]:
    tool_calls: dict[int, dict[str, str]] = {}
    text_output = ""
    for event in stream:
        if "contentBlockStart" in event:
            block = event["contentBlockStart"]
            tool_use = block["start"].get("toolUse")
            if tool_use:
                tool_calls[block["contentBlockIndex"]] = {
                    "id": tool_use["toolUseId"],
                    "name": tool_use["name"],
                    "input": "",
                }
        if "contentBlockDelta" in event:
            block = event["contentBlockDelta"]
            delta = block["delta"]
            tool_use = delta.get("toolUse")
            if tool_use and block["contentBlockIndex"] in tool_calls:
                tool_calls[block["contentBlockIndex"]]["input"] += tool_use.get("input", "")
            text = delta.get("text")
            if text:
                text_output += text
    return [
        {
            "id": tool_call["id"],
            "name": tool_call["name"],
            # No-argument tools (e.g. end_negotiation) never receive a contentBlockDelta,
            # leaving input as "" - treat that as an empty object rather than a parse error.
            "input": json.loads(tool_call["input"] or "{}"),
        }
        for _, tool_call in sorted(tool_calls.items())
    ], text_output


# Public Lambda entry points (referenced by name in cdk/lib/orchestration-stack.ts). Each is the
# underscore-prefixed core above wrapped in the safety net, so an unexpected error degrades the
# turn instead of 500-ing and being mislabelled TIMEOUT by the Step Functions States.ALL catch.
# Placed here - after the _write_*_degraded helpers they reference - so the assignments resolve
# at import time.
orders_turn_handler: Callable[[dict[str, Any], Any], dict[str, Any]] = _safety_net(
    _orders_turn_handler, _write_orders_degraded
)
retreats_turn_handler: Callable[[dict[str, Any], Any], dict[str, Any]] = _safety_net(
    _retreats_turn_handler, _write_retreats_degraded
)
builds_turn_handler: Callable[[dict[str, Any], Any], dict[str, Any]] = _safety_net(
    _builds_turn_handler, _write_builds_degraded
)
