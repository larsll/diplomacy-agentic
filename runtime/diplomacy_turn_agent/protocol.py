"""The JSON boundary between turn Lambdas and the stateless Strands Runtime."""

import json
from dataclasses import dataclass
from typing import Any

SCHEMA_VERSION = "1.0"


@dataclass(frozen=True)
class RuntimeRequest:
    logical_turn_id: str
    prompt: str | list[dict[str, Any]]
    role: str
    stage: str
    actor_id: str
    model_id: str | None = None
    timeout_seconds: int | None = None
    retry_reason: str | None = None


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
    timeout_seconds = payload.get("timeoutSeconds")
    retry_reason = payload.get("retryReason")
    if retry_reason is not None and retry_reason not in ("CONTENT", "TECHNICAL", "UNKNOWN"):
        retry_reason = "UNKNOWN"
    if timeout_seconds is not None and (
        not isinstance(timeout_seconds, int)
        or isinstance(timeout_seconds, bool)
        or timeout_seconds < 1
    ):
        raise ValueError("Runtime request timeoutSeconds must be a positive integer")
    return RuntimeRequest(
        logical_turn_id=payload["logicalTurnId"],
        prompt=prompt,
        role=payload["role"],
        stage=payload["stage"],
        actor_id=payload["actorId"],
        model_id=model_id,
        timeout_seconds=timeout_seconds,
        retry_reason=retry_reason,
    )


def response_json(
    *,
    tool_calls: list[dict[str, Any]],
    text_output: str,
    model_invocations: list[dict[str, Any]],
    stop_reason: str | None = None,
    model_attempts: list[dict[str, str]] | None = None,
) -> str:
    return json.dumps(
        {
            "schemaVersion": SCHEMA_VERSION,
            "toolCalls": tool_calls,
            "textOutput": text_output,
            "modelInvocations": model_invocations,
            **({"modelAttempts": model_attempts} if model_attempts is not None else {}),
            **({"stopReason": stop_reason} if stop_reason is not None else {}),
        }
    )
