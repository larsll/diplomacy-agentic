"""``_safety_net`` wrapper and every ``_write_*_degraded`` DEGRADED_EVENT writer."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from agents.adapter_types import (
    AgentBusyError,
    AgentTimeoutError,
    BedrockThrottlingError,
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderPolicyViolationError,
)
from agents.runtime_bridge.client import RuntimeModelInvocation
from orchestration.frame_writer import write_frames

from ._common import _log_event
from .token_usage import add_token_usage, aggregate_token_usage, clear_turn_log, current_turn_log


def _token_usage(
    model_invocations: list[RuntimeModelInvocation] | None,
) -> dict[str, Any] | None:
    return aggregate_token_usage(model_invocations)


def _safety_net(
    core: Callable[[dict[str, Any], Any], dict[str, Any]],
    degrade: Callable[..., dict[str, Any]],
    *,
    requires_power: bool = True,
    degrade_extras: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> Callable[[dict[str, Any], Any], dict[str, Any]]:
    """Wrap a turn handler so an uncaught exception degrades the turn instead of 500-ing.

    Step Functions' ``States.ALL`` catch currently hardcodes ``reason: "TIMEOUT"`` for *any*
    Lambda failure, which conflates a real timeout with, e.g., a stray ``KeyError`` (issue #32).
    This closes that gap at the source: ``BedrockThrottlingError`` and ``AgentTimeoutError`` are
    re-raised untouched (so a throttling error that outlived the in-process retries reaches the Step
    Functions Catch, and the handler's own TIMEOUT degrade is preserved). Any other unexpected
    exception is logged and degraded with a distinct
    ``UNEXPECTED_ERROR`` reason so it is never again mislabelled as a timeout. ``AgentBusyError``
    (the Runtime agent still held by an abandoned call) degrades immediately as ``AGENT_BUSY``:
    it is neither a timeout nor throttling, and retrying it only adds load. Provider
    configuration and authentication failures degrade as ``PROVIDER_NOT_CONFIGURED`` and
    ``PROVIDER_AUTH_FAILED``; retrying cannot fix them and no other provider is ever substituted. A
    provider usage-policy rejection degrades as ``PROVIDER_POLICY_VIOLATION`` with the stage's
    normal fallback.

    ``narrator_turn_handler`` has no ``power`` (it runs once per season, not per power) and its
    degrade helper takes ``previousSummary`` instead - set ``requires_power=False`` to call
    ``degrade(game_id, phase, reason, previous_summary, detail)`` for that shape.
    """

    def wrapper(event: dict[str, Any], context: Any) -> dict[str, Any]:
        clear_turn_log()
        try:
            return core(event, context)
        except (BedrockThrottlingError, AgentTimeoutError):
            raise
        except Exception as error:
            game_id = event.get("gameId")
            phase = event.get("gameState", {}).get("phase")
            power = event.get("power")
            if game_id is None or phase is None or (requires_power and power is None):
                # Cannot write a meaningful frame without these - let the existing SFN catch
                # handle it rather than raising a second, confusing error here.
                raise
            if isinstance(error, AgentBusyError):
                reason, detail = "AGENT_BUSY", str(error)
                level, message = logging.WARNING, "Runtime agent busy, degrading turn to fallback"
            elif isinstance(error, ProviderConfigurationError):
                reason, detail = "PROVIDER_NOT_CONFIGURED", str(error)
                level, message = logging.ERROR, "Provider not configured, degrading turn"
            elif isinstance(error, ProviderAuthenticationError):
                reason, detail = "PROVIDER_AUTH_FAILED", str(error)
                level, message = logging.ERROR, "Provider rejected credential, degrading turn"
            elif isinstance(error, ProviderPolicyViolationError):
                reason, detail = "PROVIDER_POLICY_VIOLATION", str(error)
                level, message = logging.WARNING, "Provider policy rejection, degrading turn"
            else:
                reason, detail = "UNEXPECTED_ERROR", f"Unexpected error: {error!r}"
                level, message = logging.ERROR, "Unexpected error degrading turn to fallback"
            _log_event(level, message, gameId=game_id, power=power, phase=phase, error=repr(error))
            # Calls already made before the failure were paid for even though the turn degraded.
            spent = {"model_invocations": log} if (log := current_turn_log()) is not None else {}
            if requires_power:
                extras = degrade_extras(event) if degrade_extras else {}
                return degrade(game_id, power, phase, reason, detail, **extras, **spent)
            previous_summary = event.get("previousSummary") or ""
            return degrade(game_id, phase, reason, previous_summary, detail, **spent)

    return wrapper


def _write_orders_degraded(
    game_id: str,
    power: str,
    phase: str,
    reason: str,
    detail: str = "",
    warnings: list[str] | None = None,
    rejected: list[dict[str, Any]] | None = None,
    model_invocations: list[RuntimeModelInvocation] | None = None,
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
    if rejected:
        payload["rejected"] = rejected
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
    return {"power": power, "orders": []}


def _write_negotiation_degraded(
    game_id: str,
    power: str,
    phase: str,
    reason: str,
    detail: str = "",
    model_invocations: list[RuntimeModelInvocation] | None = None,
    round_number: int | None = None,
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
                    **({"round": round_number} if round_number is not None else {}),
                    **({"tokenUsage": usage} if (usage := _token_usage(model_invocations)) else {}),
                },
            }
        ],
    )
    return {"written": 0, "ready": False}


def _write_retreats_degraded(
    game_id: str,
    power: str,
    phase: str,
    reason: str,
    detail: str = "",
    rejected: list[dict[str, Any]] | None = None,
    model_invocations: list[RuntimeModelInvocation] | None = None,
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
                    **({"rejected": rejected} if rejected else {}),
                    **({"tokenUsage": usage} if (usage := _token_usage(model_invocations)) else {}),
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
    rejected: list[dict[str, Any]] | None = None,
    model_invocations: list[RuntimeModelInvocation] | None = None,
    required_count: int | None = None,
) -> dict[str, Any]:
    # A power owed builds forfeits them (SKIP); a power owed disbands is disbanded by the rules'
    # civil-disorder default (DISBAND). Without a count, fall back to the label for builds.
    fallback = "DISBAND" if isinstance(required_count, int) and required_count < 0 else "SKIP"
    _log_event(
        logging.WARNING,
        f"Degrading builds turn to {fallback}",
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
        "fallback": fallback,
        "stage": "BUILDS",
        "detail": detail,
    }
    if warnings:
        payload["warnings"] = warnings
    if rejected:
        payload["rejected"] = rejected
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
    return {"power": power, "orders": []}


def _write_narrator_degraded(
    game_id: str,
    phase: str,
    reason: str,
    previous_summary: str,
    detail: str = "",
    model_invocations: list[RuntimeModelInvocation] | None = None,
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
                    **({"tokenUsage": usage} if (usage := _token_usage(model_invocations)) else {}),
                },
            }
        ],
    )
    return {"narrativeSummary": previous_summary, "narration": ""}


def _write_diary_degraded(
    game_id: str,
    power: str,
    phase: str,
    reason: str,
    detail: str = "",
    model_invocations: list[RuntimeModelInvocation] | None = None,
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
                    **({"tokenUsage": usage} if (usage := _token_usage(model_invocations)) else {}),
                },
            }
        ],
    )
    return {"written": False}
