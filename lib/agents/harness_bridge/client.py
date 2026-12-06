"""AgentCore Harness invocation: client construction, session identity, and stream parsing."""

import json
import logging
import time
from collections.abc import Iterable, Mapping
from functools import cache
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, ReadTimeoutError

from agents.adapter_types import (
    AgentBusyError,
    AgentMalformedOutputError,
    AgentTimeoutError,
    BedrockThrottlingError,
    ModelDeadlineError,
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderPolicyViolationError,
)
from agents.runtime_bridge.client import RuntimeModelInvocation, invoke_runtime_once

from ._common import (
    _DEFAULT_MODEL_CALL_TIMEOUT_SECONDS,
    _log_event,
    _model_catalog_entry,
    _timeout_detail,
)
from .token_usage import ModelInvocationLog

# Keep in step with `THROTTLING_RETRY_ATTEMPTS` in cdk/lib/orchestration-stack.ts, which tells the
# Catch-written DEGRADED_EVENT how many attempts failed once this budget is exhausted.
THROTTLING_RETRY_ATTEMPTS = 4
THROTTLING_BACKOFF_S = 2.0
THROTTLING_BACKOFF_RATE = 2.0


@cache
def _agentcore_client(read_timeout_s: int) -> Any:
    # boto3's default read_timeout (60s) is shorter than a real model call can take (observed
    # >90s for some models/thinking modes), so the client silently abandons the Harness's
    # streaming response mid-generation. That abrupt disconnect is what causes the harness-side
    # "Failed to detach context" OpenTelemetry errors (GeneratorExit thrown into its still-
    # running event loop) - an explicit read_timeout matching the caller's own budget avoids it.
    # One attempt only: an SDK re-send of a timed-out or 5xx call would start another model turn.
    return boto3.client(
        "bedrock-agentcore",
        config=Config(
            read_timeout=read_timeout_s, connect_timeout=10, retries={"total_max_attempts": 1}
        ),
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
    model_invocations: list[RuntimeModelInvocation] | None = None,
    stage: str = "TURN",
    provider: str | None = None,
    memory_window_years: int | None = None,
    additional_instructions: str | None = None,
    reasoning_config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Call the agent and return its tool calls, retrying a throttled model in-process.

    Retrying here (rather than in Step Functions) lets every failed attempt be counted in the
    turn's ``failed_calls``, so recovered throttling shows up as technical retries. The budget is
    per turn when ``model_invocations`` is a ``ModelInvocationLog``; once it is spent the
    ``BedrockThrottlingError`` propagates and the state's Catch writes the degraded frame. A
    CONFIRMATION call is never retried: its failure is ignored by the caller.
    """
    log = model_invocations if isinstance(model_invocations, ModelInvocationLog) else None
    local_retries = 0
    while True:
        failed_before = (log.failed_calls or 0) if log is not None else 0
        try:
            return _invoke_attempt(
                harness_arn=harness_arn,
                game_id=game_id,
                power=power,
                model_id=model_id,
                messages=messages,
                timeout_s=timeout_s,
                model_invocations=model_invocations,
                stage=stage,
                provider=provider,
                memory_window_years=memory_window_years,
                additional_instructions=additional_instructions,
                reasoning_config=reasoning_config,
            )
        except BedrockThrottlingError as error:
            if log is not None and (log.failed_calls or 0) == failed_before:
                # The Runtime did not report the failed call (or this is the legacy Harness).
                log.failed_calls = failed_before + 1
            used = log.throttling_retries if log is not None else local_retries
            if stage == "CONFIRMATION" or used >= THROTTLING_RETRY_ATTEMPTS:
                raise
            if log is not None:
                log.throttling_retries += 1
            else:
                local_retries += 1
            delay = THROTTLING_BACKOFF_S * THROTTLING_BACKOFF_RATE**used
            _log_event(
                logging.WARNING,
                "Model throttled or timed out; retrying in-process",
                gameId=game_id,
                power=power,
                stage=stage,
                error=type(error).__name__,
                retry=used + 1,
                delaySeconds=delay,
            )
            time.sleep(delay)


def _invoke_attempt(
    *,
    harness_arn: str,
    game_id: str,
    power: str,
    model_id: str | None,
    messages: list[dict[str, Any]],
    timeout_s: int = _DEFAULT_MODEL_CALL_TIMEOUT_SECONDS,
    model_invocations: list[RuntimeModelInvocation] | None = None,
    stage: str = "TURN",
    provider: str | None = None,
    memory_window_years: int | None = None,
    additional_instructions: str | None = None,
    reasoning_config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Call invoke_harness once and return its tool calls, raising on infra/protocol failures."""
    if ":runtime/" in harness_arn:
        result = invoke_runtime_once(
            runtime_arn=harness_arn,
            game_id=game_id,
            power=power,
            stage=stage,
            logical_turn_id=f"{game_id}:{power}:runtime-call",
            messages=messages,
            timeout_s=timeout_s,
            model_id=model_id,
            provider=provider,
            memory_window_years=memory_window_years,
            additional_instructions=additional_instructions,
            reasoning_config=reasoning_config,
        )
        if result.model_invocations:
            # Import locally to avoid a client <-> usage module import cycle.
            from agents.runtime_bridge.usage import account_invocation_costs

            assumptions = account_invocation_costs(game_id, result.model_invocations)
            if assumptions:
                _log_event(
                    logging.WARNING,
                    "Runtime usage cost assumptions applied",
                    gameId=game_id,
                    power=power,
                    assumptions=assumptions,
                )
        if model_invocations is not None:
            model_invocations.extend(result.model_invocations)
            if isinstance(model_invocations, ModelInvocationLog):
                if result.failed_model_calls is not None:
                    model_invocations.failed_calls = (
                        model_invocations.failed_calls or 0
                    ) + result.failed_model_calls
                model_invocations.model_id = model_invocations.model_id or model_id
                model_invocations.provider = model_invocations.provider or provider
        if result.stop_reason == "provider_not_configured":
            raise ProviderConfigurationError("Provider is not configured for this deployment")
        if result.stop_reason == "provider_auth_failed":
            raise ProviderAuthenticationError("Provider rejected the configured credentials")
        if result.stop_reason == "provider_policy_violation":
            raise ProviderPolicyViolationError(
                "Provider rejected the request as a policy violation"
            )
        if result.stop_reason == "model_unavailable":
            raise BedrockThrottlingError("Model was temporarily unavailable inside the Runtime")
        if result.stop_reason == "deadline_exceeded":
            raise ModelDeadlineError(_timeout_detail(timeout_s))
        if result.stop_reason == "agent_busy":
            raise AgentBusyError("Runtime agent was still busy with an earlier request")
        if result.stop_reason == "max_tokens":
            raise AgentMalformedOutputError(
                "Model exhausted its output token limit before completing a tool call. "
                "Keep reasoning brief and invoke the required tool."
            )
        if stage == "CONFIRMATION":
            return result.tool_calls
        if not result.tool_calls:
            raise AgentMalformedOutputError(
                f"Runtime returned no tool use. Output was: {result.text_output or '(empty)'!r}"
            )
        return result.tool_calls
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
        provider=provider,
        actorId=invoke_kwargs["actorId"],
        runtimeSessionId=invoke_kwargs["runtimeSessionId"],
        promptText=_extract_prompt_text(messages),
        requestMessages=messages,
    )
    if model_id:
        catalog_entry = _model_catalog_entry(provider, model_id)
        bedrock_model_config: dict[str, Any] = {"modelId": model_id}
        # The catalog stores the exact object that belongs at bedrockModelConfig.additionalParams,
        # already shaped per model's apiFormat (nested additionalModelRequestFields for
        # Claude/converse_stream, flat reasoning for responses). Forward it with no re-wrapping.
        additional_params = (
            reasoning_config["params"]
            if reasoning_config is not None
            else catalog_entry.get("additionalParams")
        )
        if additional_params:
            bedrock_model_config["additionalParams"] = additional_params
        # Non-Anthropic models (e.g. NVIDIA Nemotron) aren't served over the Converse API and
        # need the catalog to say so explicitly; omit the field to keep the harness's default.
        api_format = catalog_entry.get("apiFormat")
        if api_format:
            bedrock_model_config["apiFormat"] = api_format
        if "maxTokens" in catalog_entry:
            bedrock_model_config["maxTokens"] = catalog_entry["maxTokens"]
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
