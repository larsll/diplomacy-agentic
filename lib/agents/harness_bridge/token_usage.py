"""Token and call-count Runtime telemetry attached to authoritative outcome frames."""

from collections.abc import Iterable
from contextvars import ContextVar
from typing import Any

from agents.runtime_bridge.client import RuntimeModelInvocation


class ModelInvocationLog(list[RuntimeModelInvocation]):
    """Completed Runtime calls for one logical turn, plus calls that returned no usage.

    A failed call (timeout, throttling, provider error) never yields usage metadata, so it
    cannot appear in the list itself. ``failed_calls`` stays ``None`` until a Runtime reports
    the count, which keeps unmeasured turns distinguishable from "zero failures".
    """

    def __init__(self, invocations: Iterable[RuntimeModelInvocation] = ()) -> None:
        super().__init__(invocations)
        self.failed_calls: int | None = None
        # In-process throttling retries spent by this turn (see ``client._invoke_once``).
        self.throttling_retries = 0
        self.model_id: str | None = None
        self.provider: str | None = None


_TURN_LOG: ContextVar[ModelInvocationLog | None] = ContextVar("turn_invocation_log", default=None)


def start_turn_log() -> ModelInvocationLog:
    """Begin the current turn's log and remember it, so the safety net can report spent tokens."""
    log = ModelInvocationLog()
    _TURN_LOG.set(log)
    return log


def current_turn_log() -> ModelInvocationLog | None:
    return _TURN_LOG.get()


def clear_turn_log() -> None:
    _TURN_LOG.set(None)


def aggregate_token_usage(
    invocations: list[RuntimeModelInvocation] | None,
) -> dict[str, Any] | None:
    """Sum token counts from all Runtime calls contributing to one outcome frame."""
    if invocations is None:
        return None
    failed_calls = getattr(invocations, "failed_calls", None)
    if not invocations and not failed_calls:
        return None
    model_id = invocations[0].model_id if invocations else getattr(invocations, "model_id", None)
    provider = (invocations[0].provider if invocations else None) or getattr(
        invocations, "provider", None
    )
    return {
        "modelCallCount": len(invocations),
        "inputTokens": sum(invocation.input_tokens for invocation in invocations),
        "outputTokens": sum(invocation.output_tokens for invocation in invocations),
        "cacheReadInputTokens": sum(
            invocation.cache_read_input_tokens for invocation in invocations
        ),
        "cacheWriteInputTokens": sum(
            invocation.cache_write_input_tokens for invocation in invocations
        ),
        **({"modelId": model_id} if model_id else {}),
        **({"provider": provider} if provider else {}),
        **({"failedCallCount": failed_calls} if failed_calls is not None else {}),
    }


def add_token_usage(
    payload: dict[str, Any], invocations: list[RuntimeModelInvocation] | None
) -> None:
    """Attach measured Runtime tokens when this outcome involved Runtime model calls."""
    token_usage = aggregate_token_usage(invocations)
    if token_usage is not None:
        payload["tokenUsage"] = token_usage
