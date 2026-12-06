"""Typed client for the stateless Diplomacy Strands AgentCore Runtime."""

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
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
    """Measured usage for one model call made inside the Runtime."""

    invocation_id: str
    model_id: str
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int
    cache_write_input_tokens: int
    latency_ms: int
    # Absent on records from before provider identity existed; resolved only when unambiguous.
    provider: str | None = None


@dataclass(frozen=True)
class RuntimeInvocation:
    """A validated direct-Runtime response for one request."""

    tool_calls: list[dict[str, Any]]
    text_output: str
    model_invocations: list[RuntimeModelInvocation]
    stop_reason: str | None = None
    failed_model_calls: int | None = None


@cache
def _agentcore_runtime_client(read_timeout_s: int) -> Any:
    # InvokeAgentRuntime is not idempotent: every SDK re-send starts another model turn on the
    # same session. One attempt only; retry policy belongs to the handlers and Step Functions.
    return boto3.client(
        "bedrock-agentcore",
        config=Config(
            read_timeout=read_timeout_s, connect_timeout=10, retries={"total_max_attempts": 1}
        ),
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
    provider: str | None = None,
    memory_window_years: int | None = None,
    additional_instructions: str | None = None,
    reasoning_config: Mapping[str, Any] | None = None,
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
        **({"provider": provider} if provider else {}),
        **({"memoryWindowYears": memory_window_years} if memory_window_years else {}),
        **({"additionalInstructions": additional_instructions} if additional_instructions else {}),
        **(
            {
                "reasoningLevel": reasoning_config["level"],
                "reasoningParams": reasoning_config["params"],
            }
            if reasoning_config is not None
            else {}
        ),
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
        result = _parse_runtime_response(_response_bytes(response))
    except (KeyError, TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AgentMalformedOutputError(
            f"AgentCore Runtime returned malformed response: {error!r}"
        ) from error
    return _bind_provider(result, provider)


def _bind_provider(result: RuntimeInvocation, provider: str | None) -> RuntimeInvocation:
    """Attribute usage to the requested provider; a Runtime that reports another is malformed."""
    if provider is None:
        return result
    foreign = {
        item.provider for item in result.model_invocations if item.provider not in (None, provider)
    }
    if foreign:
        raise AgentMalformedOutputError("AgentCore Runtime reported usage for another provider")
    return replace(
        result,
        model_invocations=[
            item if item.provider else replace(item, provider=provider)
            for item in result.model_invocations
        ],
    )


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


def _parse_runtime_response(body: bytes) -> RuntimeInvocation:
    payload = json.loads(body.decode("utf-8"))
    if not isinstance(payload, dict) or payload.get("schemaVersion") != _SCHEMA_VERSION:
        raise ValueError("unsupported Runtime response schema")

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
    if stop_reason not in (
        None,
        "max_tokens",
        "model_unavailable",
        "deadline_exceeded",
        "agent_busy",
        "provider_not_configured",
        "provider_auth_failed",
        "provider_policy_violation",
    ):
        raise ValueError(f"unsupported Runtime stopReason: {stop_reason!r}")
    return RuntimeInvocation(
        tool_calls=normalized_calls,
        text_output=text_output,
        model_invocations=[_parse_model_invocation(item) for item in invocations],
        stop_reason=stop_reason,
        failed_model_calls=_parse_failed_model_calls(payload.get("failedModelCalls")),
    )


def _parse_failed_model_calls(value: object) -> int | None:
    # Retry telemetry is observational: an absent or invalid count is "unmeasured", never an error.
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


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
    provider = value.get("provider")
    if provider is not None and (not isinstance(provider, str) or not provider):
        raise TypeError("model invocation provider must be a non-empty string")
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
        provider=provider,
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
