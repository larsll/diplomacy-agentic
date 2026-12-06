"""Builds-phase turn handler, including the build-forfeiture confirmation flow (issue #33)."""

import enum
import functools
import logging
from datetime import UTC, datetime
from typing import Any

from agents.adapter_types import AgentMalformedOutputError, AgentTimeoutError
from agents.runtime_bridge.client import RuntimeModelInvocation
from orchestration.frame_writer import write_frames
from orchestration.negotiation_context import diary_recorded

from ._common import (
    _additional_instructions,
    _log_event,
    _memory_window_years,
    _reasoning_config,
    _timeout_detail,
)
from .client import _invoke_once
from .context import _render_turn_context
from .degrade import _write_builds_degraded
from .messages import (
    _continue_messages,
    _no_tool_use_correction_message,
    _send_confirmation,
    _tool_result_message,
    _uniform_error_results,
    _uniform_success_results,
)
from .order_shape import with_order_shape_hint
from .recovery import _recover_build_unit_type, _recover_missing_build_type, _recover_orders_fixed
from .token_usage import add_token_usage, start_turn_log
from .validation import _salvage_valid_orders, _validate_builds_orders


class _ForfeitOutcome(enum.Enum):
    """Distinguishes why `_confirm_build_forfeiture` returned no override orders."""

    CONFIRMED = "confirmed"  # the agent explicitly re-submitted an empty sheet


class _ForfeitFailure:
    """The re-ask itself timed out, was malformed, or had no legal salvage.

    Carries the re-ask's *own* detail/warnings so a caller's final DEGRADED_EVENT reflects what
    actually happened on this confirmation call, not a stale error from the pre-confirmation
    attempt that prompted the re-ask in the first place. ``rejected`` holds the ADR 0010
    rejected-entry records for the (all-invalid) sheet so they can be persisted on the final
    DEGRADED_EVENT instead of disappearing behind the aggregate detail.
    """

    def __init__(
        self,
        detail: str,
        warnings: list[str] | None = None,
        rejected: list[dict[str, Any]] | None = None,
    ) -> None:
        self.detail = detail
        self.warnings = warnings or []
        self.rejected = rejected or []


def _maybe_confirm_build_forfeiture(
    event: dict[str, Any],
    game_id: str,
    power: str,
    phase: str,
    model_invocations: list[RuntimeModelInvocation],
) -> dict[str, Any] | _ForfeitOutcome | _ForfeitFailure | None:
    """Issue #33: gate the build-forfeit re-ask on a non-empty quota before delegating.

    Returns ``None`` (no re-ask) when the quota is zero or unspecified, so a power with
    nothing to build can forfeit an empty sheet without an extra confirmation round-trip.
    """
    required_count = event.get("requiredCount")
    if not (isinstance(required_count, int) and required_count > 0):
        return None
    return _confirm_build_forfeiture(event, game_id, power, phase, model_invocations)


def _write_confirmed_forfeit(
    game_id: str,
    power: str,
    phase: str,
    model_invocations: list[RuntimeModelInvocation],
) -> dict[str, Any]:
    """Record an explicitly confirmed forfeiture as a clean empty submission, not a degrade.

    The agent chose to forfeit on the re-ask, which is the same outcome as a first-attempt
    empty sheet that was then confirmed, so it must not surface as a TIMEOUT/MALFORMED_OUTPUT.
    """
    payload: dict[str, Any] = {"power": power, "orders": []}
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
    return {"power": power, "orders": []}


def _confirm_build_forfeiture(
    event: dict[str, Any],
    game_id: str,
    power: str,
    phase: str,
    model_invocations: list[RuntimeModelInvocation],
) -> dict[str, Any] | _ForfeitOutcome | _ForfeitFailure:
    """Issue #33: make one confirmation ask before silently forfeiting a build quota.

    Returns a normal ``{"power", "orders"}`` result when the agent re-submits a legal
    non-empty subset of builds on this final confirmation call; ``_ForfeitOutcome.CONFIRMED``
    when the agent explicitly re-submits an empty list (that re-ask's own tool use is
    resolved here before returning); or a ``_ForfeitFailure`` (carrying this re-ask's own
    detail/warnings) when the re-ask itself times out, returns malformed or no
    ``submit_orders`` output, or replaces the sheet with an all-invalid one. Nothing is
    explicitly confirmed in the ``_ForfeitFailure`` case, so callers must not treat it the
    same as a silent forfeit.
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
            provider=event.get("provider"),
            memory_window_years=_memory_window_years(event),
            additional_instructions=_additional_instructions(event),
            reasoning_config=_reasoning_config(event),
            messages=messages,
            timeout_s=event["config"]["timing"]["modelCallTimeoutSeconds"],
            model_invocations=model_invocations,
        )
    except (AgentTimeoutError, AgentMalformedOutputError):
        return _ForfeitFailure("Build forfeiture could not be confirmed; the re-ask failed.")
    submit_orders_call = next((c for c in tool_calls if c["name"] == "submit_orders"), None)
    if submit_orders_call is None or "orders" not in submit_orders_call["input"]:
        return _ForfeitFailure(
            "Build forfeiture could not be confirmed; the re-ask did not call submit_orders."
        )
    orders = submit_orders_call["input"]["orders"]
    orders, type_warnings = _recover_missing_build_type(power, orders)
    orders, unit_type_warnings = _recover_build_unit_type(power, orders)
    order_warnings = type_warnings + unit_type_warnings
    if not orders:
        # Agent explicitly confirms the forfeiture; resolve this re-ask's own tool use.
        _send_confirmation(
            harness_arn=event["harnessArn"],
            game_id=game_id,
            power=power,
            model_id=event.get("modelId"),
            provider=event.get("provider"),
            memory_window_years=_memory_window_years(event),
            additional_instructions=_additional_instructions(event),
            reasoning_config=_reasoning_config(event),
            timeout_s=event["config"]["timing"]["modelCallTimeoutSeconds"],
            tool_calls=tool_calls,
            tool_results=_uniform_success_results(
                tool_calls, submit_orders_call["id"], "Forfeiture confirmed; no builds submitted."
            ),
            model_invocations=model_invocations,
        )
        return _ForfeitOutcome.CONFIRMED
    error_detail = _validate_builds_orders(event["gameState"], power, orders)
    if error_detail is None:
        payload: dict[str, Any] = {"power": power, "orders": orders}
        if order_warnings:
            payload["warnings"] = order_warnings
        _send_confirmation(
            harness_arn=event["harnessArn"],
            game_id=game_id,
            power=power,
            model_id=event.get("modelId"),
            provider=event.get("provider"),
            memory_window_years=_memory_window_years(event),
            additional_instructions=_additional_instructions(event),
            reasoning_config=_reasoning_config(event),
            timeout_s=event["config"]["timing"]["modelCallTimeoutSeconds"],
            tool_calls=tool_calls,
            tool_results=_uniform_success_results(
                tool_calls, submit_orders_call["id"], "Build orders accepted and applied."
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
    salvaged, rejected = _salvage_valid_orders(
        game_id,
        power,
        phase,
        "BUILDS",
        orders,
        "validate_adjustment_orders_partial",
        event["gameState"],
        harness_arn=event["harnessArn"],
        model_id=event.get("modelId"),
        provider=event.get("provider"),
        memory_window_years=_memory_window_years(event),
        additional_instructions=_additional_instructions(event),
        reasoning_config=_reasoning_config(event),
        timeout_s=event["config"]["timing"]["modelCallTimeoutSeconds"],
        tool_calls=tool_calls,
        submit_orders_tool_id=submit_orders_call["id"],
        error_detail=error_detail,
        warnings=order_warnings,
        model_invocations=model_invocations,
    )
    if salvaged is not None:
        return salvaged
    return _ForfeitFailure(error_detail, order_warnings, rejected)


def _write_builds_blocked(
    game_id: str, power: str, phase: str, required_count: int
) -> dict[str, Any]:
    """Record that a power is owed builds but every home supply center is occupied.

    No model call is made: nothing legal can be built, so asking (and then re-asking to confirm
    the forfeiture) only costs tokens and can spuriously degrade the turn. The resolution's
    ``WAIVE`` outcome tells the models about it in the next phase.
    """
    _log_event(
        logging.INFO,
        "Skipping builds turn: no unoccupied home supply center",
        gameId=game_id,
        power=power,
        phase=phase,
        requiredCount=required_count,
    )
    write_frames(
        game_id,
        [
            {
                "type": "ORDER_SUBMITTED",
                "phase": phase,
                "timestamp": datetime.now(UTC).isoformat(),
                "payload": {
                    "power": power,
                    "orders": [],
                    "blockedReason": "NO_FREE_HOME_CENTER",
                    "requiredCount": required_count,
                },
            }
        ],
    )
    return {"power": power, "orders": []}


def _builds_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run one power's builds turn end-to-end: invoke, validate, persist."""
    event = {**event, "harnessArn": event.get("runtimeArn") or event["harnessArn"]}
    stateless = False
    game_id = event["gameId"]
    power = event["power"]
    game_state = event["gameState"]
    phase = game_state["phase"]
    required_count = event.get("requiredCount")
    if (
        isinstance(required_count, int)
        and required_count > 0
        and "availableBuildLocations" in event
        and not event["availableBuildLocations"]
    ):
        return _write_builds_blocked(game_id, power, phase, required_count)
    retry_limit = event["config"]["timing"]["orderRetryLimit"]
    timeout_s = event["config"]["timing"]["modelCallTimeoutSeconds"]
    already_shown = diary_recorded(game_id, power, phase)
    messages: list[dict[str, Any]] = [
        {
            "role": "user",
            "content": [
                {
                    "text": _render_turn_context(
                        {**event, "phase": "builds", "diaryRecorded": already_shown}
                    )
                }
            ],
        }
    ]
    model_invocations: list[RuntimeModelInvocation] = start_turn_log()
    write_degraded = functools.partial(_write_builds_degraded, required_count=required_count)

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
            # Issue #33: a timeout forfeits the build quota; make one confirmation ask first.
            confirmed = _maybe_confirm_build_forfeiture(
                event, game_id, power, phase, model_invocations
            )
            if isinstance(confirmed, dict):
                return confirmed
            if confirmed is _ForfeitOutcome.CONFIRMED:
                return _write_confirmed_forfeit(game_id, power, phase, model_invocations)
            return write_degraded(
                game_id,
                power,
                phase,
                "TIMEOUT",
                _timeout_detail(timeout_s),
                model_invocations=model_invocations,
            )
        except AgentMalformedOutputError as error:
            if attempt == retry_limit:
                # Issue #33: a final malformed output forfeits the build quota.
                confirmed = _maybe_confirm_build_forfeiture(
                    event, game_id, power, phase, model_invocations
                )
                if isinstance(confirmed, dict):
                    return confirmed
                if confirmed is _ForfeitOutcome.CONFIRMED:
                    return _write_confirmed_forfeit(game_id, power, phase, model_invocations)
                return write_degraded(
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

        # Check for submit_orders call
        submit_orders_call = next(
            (call for call in tool_calls if call["name"] == "submit_orders"), None
        )
        if submit_orders_call is None or "orders" not in submit_orders_call["input"]:
            detail = (
                "You did not call submit_orders this turn. Call submit_orders with your "
                "BUILD orders (up to the number you are owed) or exactly the number of DISBAND "
                "orders you must make."
            )
            if attempt == retry_limit:
                # Issue #33: a final no-tool sheet forfeits the build quota.
                confirmed = _maybe_confirm_build_forfeiture(
                    event, game_id, power, phase, model_invocations
                )
                if isinstance(confirmed, dict):
                    return confirmed
                if confirmed is _ForfeitOutcome.CONFIRMED:
                    return _write_confirmed_forfeit(game_id, power, phase, model_invocations)
                return write_degraded(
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
            forfeiture_already_confirmed = False
            if not orders:
                confirmed = _maybe_confirm_build_forfeiture(
                    event, game_id, power, phase, model_invocations
                )
                if isinstance(confirmed, dict):
                    return confirmed
                if isinstance(confirmed, _ForfeitFailure):
                    return write_degraded(
                        game_id,
                        power,
                        phase,
                        "MALFORMED_OUTPUT",
                        confirmed.detail,
                        warnings=confirmed.warnings,
                        model_invocations=model_invocations,
                    )
                # _confirm_build_forfeiture already resolved the re-ask's own toolUse; do not
                # send a second, stale confirmation replaying the original tool_calls below.
                forfeiture_already_confirmed = confirmed is _ForfeitOutcome.CONFIRMED
            payload: dict[str, Any] = {"power": power, "orders": orders}
            if order_warnings:
                payload["warnings"] = order_warnings
            if not forfeiture_already_confirmed:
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
                        tool_calls, submit_orders_call["id"], "Build orders accepted and applied."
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
                "BUILDS",
                orders,
                "validate_adjustment_orders_partial",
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
            # Issue #33: before silently forfeiting a non-empty build quota, make one
            # confirmation ask so the agent can re-submit a legal subset or confirm.
            confirmed = _maybe_confirm_build_forfeiture(
                event, game_id, power, phase, model_invocations
            )
            if isinstance(confirmed, dict):
                return confirmed
            if confirmed is _ForfeitOutcome.CONFIRMED:
                return _write_confirmed_forfeit(game_id, power, phase, model_invocations)
            # Issue #53 follow-up: a re-ask's own illegal resubmission must degrade with its own
            # detail/warnings, not the stale ones from the pre-confirmation attempt that
            # prompted the re-ask.
            if isinstance(confirmed, _ForfeitFailure):
                return write_degraded(
                    game_id,
                    power,
                    phase,
                    "ILLEGAL_ORDER",
                    confirmed.detail,
                    warnings=confirmed.warnings,
                    rejected=confirmed.rejected,
                    model_invocations=model_invocations,
                )
            return write_degraded(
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
                            {"text": with_order_shape_hint(error_detail, "BUILDS", raw_orders)}
                            if call["id"] == submit_orders_call["id"]
                            else {"text": "Not evaluated: build order for this turn was rejected."}
                        ],
                    }
                    for call in tool_calls
                ],
            ),
            stateless=stateless,
        )
    # Unreachable: the loop above always returns on or before the final attempt.
    raise AssertionError("builds_turn_handler loop exited without returning")
