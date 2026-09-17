"""AgentCore Harness invocation: client construction, session identity, and stream parsing."""

import json
import logging
from collections.abc import Iterable, Mapping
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

from ._common import (
    _DEFAULT_MODEL_CALL_TIMEOUT_SECONDS,
    _log_event,
    _model_catalog_by_id,
    _record_invocation_usage,
    _usage_from_metadata,
)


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


def _extract_prompt_text(messages: list[dict[str, Any]]) -> str:
    """Pull the plain instruction text out of a request's user-role content blocks.

    `requestMessages` in the "Invoking harness" log already carries this, but buried inside
    nested content-block JSON (and, for a toolUse/toolResult turn, alongside those blocks) - a
    flat, human-readable field lets you read "what we actually told the model to do" directly
    from a CloudWatch Logs Insights result without hand-parsing the raw structure.
    """
    texts = [
        block["text"]
        for message in messages
        if message.get("role") == "user"
        for block in message.get("content", [])
        if "text" in block
    ]
    return "\n---\n".join(texts)


def _invoke_once(
    *,
    harness_arn: str,
    game_id: str,
    power: str,
    model_id: str | None,
    messages: list[dict[str, Any]],
    timeout_s: int = _DEFAULT_MODEL_CALL_TIMEOUT_SECONDS,
    phase: str | None = None,
) -> list[dict[str, Any]]:
    """Call invoke_harness once and return its tool calls, raising on infra/protocol failures.

    Every invocation here also records its token usage and computed cost (a `USAGE_REPORTED`
    frame plus an atomic `totalSpendUsd` increment) - `phase` labels the record; pass it for
    all call sites so the record is attributable.
    """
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
        promptText=_extract_prompt_text(messages),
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

    # Record usage even when the reply is malformed/no-tool-use: the model still spent
    # tokens and the account still owes the provider, so the spend must still be captured.
    usage: dict[str, int] | None = None
    latency_ms: int | float | None = None
    try:
        tool_calls, text_output, usage, latency_ms = _collect_tool_calls(response["stream"])
    except (KeyError, TypeError, ValueError) as error:
        _record_invocation_usage(game_id, phase, power, model_id, usage, latency_ms)
        raise AgentMalformedOutputError(
            f"Harness returned malformed tool use: {error!r}"
        ) from error
    if not tool_calls:
        _record_invocation_usage(game_id, phase, power, model_id, usage, latency_ms)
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
        usage=usage,
        latencyMs=latency_ms,
    )
    _record_invocation_usage(game_id, phase, power, model_id, usage, latency_ms)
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


def _collect_tool_calls(
    stream: Iterable[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], str, dict[str, int] | None, int | float | None]:
    """Parse the Harness stream into (tool_calls, text_output, usage, latency_ms).

    `usage` and `latency_ms` come from the stream's terminal `metadata` event (the Harness
    reports `usage.{input,output}Tokens`, `usage.cache{Read,Write}InputTokens`,
    `metrics.latencyMs`). If the provider/model does not report a `metadata` event both are
    None - callers must record usage even when it is absent so every invocation is accounted
    for (with `costComputed: false` when there is nothing to price).
    """
    tool_calls: dict[int, dict[str, str]] = {}
    text_output = ""
    usage: dict[str, int] | None = None
    latency_ms: int | float | None = None
    for event in stream:
        if "metadata" in event:
            event_usage = _usage_from_metadata(event["metadata"])
            if event_usage is not None:
                usage = event_usage
            metrics = event.get("metadata", {}).get("metrics", {})
            latency = metrics.get("latencyMs") if isinstance(metrics, Mapping) else None
            if isinstance(latency, int | float) and not isinstance(latency, bool):
                latency_ms = latency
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
    ], text_output, usage, latency_ms
