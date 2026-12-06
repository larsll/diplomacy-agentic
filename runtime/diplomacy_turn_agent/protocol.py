"""The JSON boundary between turn Lambdas and the stateless Strands Runtime."""

import json
from dataclasses import dataclass
from typing import Any

SCHEMA_VERSION = "1.0"
MAX_ADDITIONAL_INSTRUCTIONS_LENGTH = 5000


@dataclass(frozen=True)
class RuntimeRequest:
    logical_turn_id: str
    prompt: str | list[dict[str, Any]]
    role: str
    stage: str
    actor_id: str
    model_id: str | None = None
    provider: str | None = None
    timeout_seconds: int | None = None
    memory_window_years: int | None = None
    additional_instructions: str | None = None
    reasoning_level: str | None = None
    reasoning_params: dict[str, Any] | None = None


def parse_request(payload: object) -> RuntimeRequest:
    if not isinstance(payload, dict) or payload.get("schemaVersion") != SCHEMA_VERSION:
        raise ValueError("unsupported Runtime request schema")
    required_strings = ("logicalTurnId", "role", "stage", "actorId")
    if not all(
        isinstance(payload.get(field), str) and payload[field] for field in required_strings
    ):
        raise ValueError("Runtime request fields must be non-empty strings")
    if "messages" in payload:
        prompt = payload["messages"]
        if not isinstance(prompt, list) or not all(isinstance(message, dict) for message in prompt):
            raise ValueError("Runtime request messages must be a list of objects")
    else:
        prompt = payload.get("prompt")
        if not isinstance(prompt, str) or not prompt:
            raise ValueError("Runtime request prompt must be a non-empty string")
    model_id = payload.get("modelId")
    if model_id is not None and (not isinstance(model_id, str) or not model_id):
        raise ValueError("Runtime request modelId must be a non-empty string")
    provider = payload.get("provider")
    if provider is not None and (not isinstance(provider, str) or not provider):
        raise ValueError("Runtime request provider must be a non-empty string")
    timeout_seconds = payload.get("timeoutSeconds")
    if timeout_seconds is not None and (
        not isinstance(timeout_seconds, int)
        or isinstance(timeout_seconds, bool)
        or timeout_seconds < 1
    ):
        raise ValueError("Runtime request timeoutSeconds must be a positive integer")
    memory_window_years = payload.get("memoryWindowYears")
    if memory_window_years is not None and (
        not isinstance(memory_window_years, int)
        or isinstance(memory_window_years, bool)
        or memory_window_years < 1
    ):
        raise ValueError("Runtime request memoryWindowYears must be a positive integer")
    additional_instructions = payload.get("additionalInstructions")
    if additional_instructions is not None and (
        not isinstance(additional_instructions, str)
        or not additional_instructions.strip()
        or len(additional_instructions) > MAX_ADDITIONAL_INSTRUCTIONS_LENGTH
    ):
        raise ValueError(
            "Runtime request additionalInstructions must be a non-empty string of at most "
            f"{MAX_ADDITIONAL_INSTRUCTIONS_LENGTH} characters"
        )
    reasoning_level = payload.get("reasoningLevel")
    if reasoning_level is not None and (
        not isinstance(reasoning_level, str) or not reasoning_level.strip()
    ):
        raise ValueError("Runtime request reasoningLevel must be a non-empty string")
    reasoning_params = payload.get("reasoningParams")
    if reasoning_params is not None and (
        reasoning_level is None or not isinstance(reasoning_params, dict)
    ):
        raise ValueError("Runtime request reasoningParams requires a level and an object")
    return RuntimeRequest(
        logical_turn_id=payload["logicalTurnId"],
        prompt=prompt,
        role=payload["role"],
        stage=payload["stage"],
        actor_id=payload["actorId"],
        model_id=model_id,
        provider=provider,
        timeout_seconds=timeout_seconds,
        memory_window_years=memory_window_years,
        additional_instructions=additional_instructions,
        reasoning_level=reasoning_level,
        reasoning_params=reasoning_params,
    )


def response_json(
    *,
    tool_calls: list[dict[str, Any]],
    text_output: str,
    model_invocations: list[dict[str, Any]],
    stop_reason: str | None = None,
    failed_model_calls: int = 0,
) -> str:
    return json.dumps(
        {
            "schemaVersion": SCHEMA_VERSION,
            "toolCalls": tool_calls,
            "textOutput": text_output,
            "modelInvocations": model_invocations,
            "failedModelCalls": failed_model_calls,
            **({"stopReason": stop_reason} if stop_reason is not None else {}),
        }
    )
