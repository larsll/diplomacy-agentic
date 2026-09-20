"""Token-only Runtime telemetry attached to authoritative outcome frames."""

from typing import Any

from agents.runtime_bridge.client import RuntimeModelInvocation


def aggregate_token_usage(invocations: list[RuntimeModelInvocation]) -> dict[str, int] | None:
    """Sum token counts from all Runtime calls contributing to one outcome frame."""
    if not invocations:
        return None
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
    }


def add_token_usage(
    payload: dict[str, Any], invocations: list[RuntimeModelInvocation]
) -> None:
    """Attach measured Runtime tokens when this outcome involved Runtime model calls."""
    token_usage = aggregate_token_usage(invocations)
    if token_usage is not None:
        payload["tokenUsage"] = token_usage