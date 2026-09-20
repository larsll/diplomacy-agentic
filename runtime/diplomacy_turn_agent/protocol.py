"""The JSON boundary between turn Lambdas and the stateless Strands Runtime."""

import json
from dataclasses import dataclass
from typing import Any

SCHEMA_VERSION = "1.0"


@dataclass(frozen=True)
class RuntimeRequest:
    logical_turn_id: str
    prompt: str
    role: str
    stage: str


def parse_request(payload: object) -> RuntimeRequest:
    if not isinstance(payload, dict) or payload.get("schemaVersion") != SCHEMA_VERSION:
        raise ValueError("unsupported Runtime request schema")
    required_strings = ("logicalTurnId", "prompt", "role", "stage")
    if not all(
        isinstance(payload.get(field), str) and payload[field] for field in required_strings
    ):
        raise ValueError("Runtime request fields must be non-empty strings")
    return RuntimeRequest(
        logical_turn_id=payload["logicalTurnId"],
        prompt=payload["prompt"],
        role=payload["role"],
        stage=payload["stage"],
    )


def response_json(
    *, tool_calls: list[dict[str, Any]], text_output: str, model_invocations: list[dict[str, Any]]
) -> str:
    return json.dumps(
        {
            "schemaVersion": SCHEMA_VERSION,
            "toolCalls": tool_calls,
            "textOutput": text_output,
            "modelInvocations": model_invocations,
        }
    )
