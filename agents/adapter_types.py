"""Shared response and error types for model adapters."""

from dataclasses import dataclass
from typing import Any


class AgentMalformedOutputError(ValueError):
    """Raised when a model response does not contain the required tool use."""


class AgentTimeoutError(TimeoutError):
    """Raised when a model invocation exceeds its configured timeout."""


class BedrockThrottlingError(RuntimeError):
    """Raised when Bedrock throttles an AgentCore Harness invocation."""


@dataclass(frozen=True)
class AgentResponse:
    """Normalized structured result from a model invocation."""

    tool_calls: list[dict[str, Any]]
    raw_usage: dict[str, int]
    latency_ms: int
