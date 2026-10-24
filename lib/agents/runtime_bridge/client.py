"""Typed client for the stateless Diplomacy Strands AgentCore Runtime."""

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, ReadTimeoutError

from agents.adapter_types import (
    AgentMalformedOutputError,
    AgentTimeoutError,
    BedrockThrottlingError,
)

_SCHEMA_VERSION = "1.0"


@dataclass(frozen=True)
class RuntimeModelInvocation:
    """Measured usage for one Bedrock model call made inside the Runtime."""

    invocation_id: str
    model_id: str
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int
    cache_write_input_tokens: int
    latency_ms: int


@dataclass(frozen=True)
class RuntimeModelAttempt:
    """An observed model stream invocation, even when no usage was returned."""

    invocation_id: str
    model_id: str
    retry_reason: str | None = None


@dataclass(frozen=True)
class RuntimeInvocation:
    """A validated direct-Runtime response for one request."""

    tool_calls: list[dict[str, Any]]
    text_output: str
    model_invocations: list[RuntimeModelInvocation]
    stop_reason: str | None = None
    model_attempts: list[RuntimeModelAttempt] = field(default_factory=list)


@cache
def _agentcore_runtime_client(read_timeout_s: int) -> Any:
    return boto3.client(
        "bedrock-agentcore",
        config=Config(read_timeout=read_timeout_s, connect_timeout=10),
    )


def invoke_runtime_once(
    *,
    runtime_arn: str,
    game_id: str,
    power: str,
    stage: str,
    logical_turn_id: str,
    messages: list[dict[str, Any]],
    timeout_s: int,
    model_id: str | None = None,
    on_model_attempts: Callable[[list[RuntimeModelAttempt]], None] | None = None,
    retry_reason: str | None = None,
) -> RuntimeInvocation:
    """Invoke the Runtime once and validate its JSON protocol response."""
    payload = {
        "schemaVersion": _SCHEMA_VERSION,
        "logicalTurnId": logical_turn_id,
        "messages": messages,
        "role": power,
        "stage": stage,
        "actorId": _runtime_actor_id(game_id, power),
        "timeoutSeconds": timeout_s,
        **({"modelId": model_id} if model_id else {}),
        **({"retryReason": retry_reason} if retry_reason else {}),
    }
    try:
        response = _agentcore_runtime_client(timeout_s).invoke_agent_runtime(
            agentRuntimeArn=runtime_arn,
            runtimeSessionId=_runtime_session_id(game_id, power),
            contentType="application/json",
            accept="application/json",
            payload=json.dumps(payload).encode("utf-8"),
        )
    except ReadTimeoutError as error:
        raise AgentTimeoutError("AgentCore Runtime invocation timed out") from error
    except ClientError as error:
        error_code = error.response["Error"]["Code"]
        if error_code in {"ThrottlingException", "TooManyRequestsException"}:
            raise BedrockThrottlingError("AgentCore Runtime invocation was throttled") from error
        if error_code in {"ModelTimeoutException", "TimeoutException"}:
            raise AgentTimeoutError("AgentCore Runtime invocation timed out") from error
        raise

    try:
        return _parse_runtime_response(
            _response_bytes(response), on_model_attempts=on_model_attempts
        )
    except (KeyError, TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AgentMalformedOutputError(
            f"AgentCore Runtime returned malformed response: {error!r}"
        ) from error


def _response_bytes(response: Mapping[str, Any]) -> bytes:
    """Read the SDK's JSON response stream without accepting text/event-stream output."""
    if response.get("contentType") != "application/json":
        raise ValueError(f"expected application/json, got {response.get('contentType')!r}")
    body = response["response"]
    if hasattr(body, "read"):
        value = body.read()
        if not isinstance(value, bytes):
            raise TypeError("Runtime response body must yield bytes")
        return value
    if not isinstance(body, Iterable):
        raise TypeError("Runtime response must be iterable")
    chunks = list(body)
    if not all(isinstance(chunk, bytes) for chunk in chunks):
        raise TypeError("Runtime response chunks must be bytes")
    return b"".join(chunks)


def _parse_runtime_response(
    body: bytes,
    *,
    on_model_attempts: Callable[[list[RuntimeModelAttempt]], None] | None = None,
) -> RuntimeInvocation:
    payload = json.loads(body.decode("utf-8"))
    if not isinstance(payload, dict) or payload.get("schemaVersion") != _SCHEMA_VERSION:
        raise ValueError("unsupported Runtime response schema")
    attempts = payload.get("modelAttempts", [])
    if not isinstance(attempts, list):
        raise TypeError("modelAttempts must be a list")
    model_attempts = [_parse_model_attempt(item) for item in attempts]
    if on_model_attempts is not None:
        # Persist observed calls even if the model's tool response below is malformed.
        on_model_attempts(model_attempts)

    tool_calls = payload["toolCalls"]
    if not isinstance(tool_calls, list):
        raise TypeError("toolCalls must be a list")
    normalized_calls = [_parse_tool_call(tool_call) for tool_call in tool_calls]

    text_output = payload.get("textOutput", "")
    if not isinstance(text_output, str):
        raise TypeError("textOutput must be a string")

    invocations = payload["modelInvocations"]
    if not isinstance(invocations, list):
        raise TypeError("modelInvocations must be a list")
    stop_reason = payload.get("stopReason")
    if stop_reason not in (None, "max_tokens", "model_unavailable"):
        raise ValueError(f"unsupported Runtime stopReason: {stop_reason!r}")
    return RuntimeInvocation(
        tool_calls=normalized_calls,
        text_output=text_output,
        model_invocations=[_parse_model_invocation(item) for item in invocations],
        stop_reason=stop_reason,
        model_attempts=model_attempts,
    )


def _parse_model_attempt(value: object) -> RuntimeModelAttempt:
    if not isinstance(value, dict):
        raise TypeError("model attempt must be an object")
    if not all(
        isinstance(value.get(field), str) and value[field] for field in ("invocationId", "modelId")
    ):
        raise TypeError("model attempt identifiers must be non-empty strings")
    reason = value.get("retryReason")
    if reason is not None and reason not in ("CONTENT", "TECHNICAL", "UNKNOWN"):
        reason = "UNKNOWN"
    return RuntimeModelAttempt(
        invocation_id=value["invocationId"], model_id=value["modelId"], retry_reason=reason
    )


def _parse_tool_call(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError("tool call must be an object")
    identifier = value["id"]
    name = value["name"]
    tool_input = value["input"]
    if (
        not isinstance(identifier, str)
        or not isinstance(name, str)
        or not isinstance(tool_input, dict)
    ):
        raise TypeError("tool call requires string id/name and object input")
    return {"id": identifier, "name": name, "input": tool_input}


def _parse_model_invocation(value: object) -> RuntimeModelInvocation:
    if not isinstance(value, dict):
        raise TypeError("model invocation must be an object")
    string_fields = ("invocationId", "modelId")
    integer_fields = (
        "inputTokens",
        "outputTokens",
        "cacheReadInputTokens",
        "cacheWriteInputTokens",
        "latencyMs",
    )
    if not all(isinstance(value.get(field), str) and value[field] for field in string_fields):
        raise TypeError("model invocation identifiers must be non-empty strings")
    if not all(isinstance(value.get(field), int) and value[field] >= 0 for field in integer_fields):
        raise TypeError("model invocation measurements must be non-negative integers")
    return RuntimeModelInvocation(
        invocation_id=value["invocationId"],
        model_id=value["modelId"],
        input_tokens=value["inputTokens"],
        output_tokens=value["outputTokens"],
        cache_read_input_tokens=value["cacheReadInputTokens"],
        cache_write_input_tokens=value["cacheWriteInputTokens"],
        latency_ms=value["latencyMs"],
    )


def _runtime_session_id(game_id: str, power: str) -> str:
    value = f"GAME-{_sanitize_runtime_id(game_id)}-{_sanitize_runtime_id(power)}"
    return value if len(value) >= 33 else f"{value}-{('X' * (33 - len(value)))}"


def _runtime_actor_id(game_id: str, power: str) -> str:
    value = f"GAME-{_sanitize_runtime_id(game_id)}-POWER-{_sanitize_runtime_id(power)}"
    return value if len(value) >= 33 else f"{value}-{('X' * (33 - len(value)))}"


def _sanitize_runtime_id(value: str) -> str:
    sanitized = "".join(character if character.isalnum() else "-" for character in str(value))
    return sanitized.strip("-") or "unknown"
