"""Persist structured replay frames without losing nested game-state data."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

import boto3

# Catch errors that really are a deadline or exhausted throttling; the state machine labels every
# Catch ``TIMEOUT``, so any other error type is relabelled ``UNEXPECTED_ERROR`` here.
_TIMEOUT_ERRORS = frozenset(
    {"BedrockThrottlingError", "ModelDeadlineError", "States.Timeout", "Sandbox.Timedout"}
)

# Lambda errors that its own in-process retry loop retried before the state's Catch saw them.
_RETRIED_MODEL_ERRORS = frozenset({"BedrockThrottlingError", "ModelDeadlineError"})


def lambda_handler(event: Mapping[str, Any], _context: Any) -> dict[str, bool]:
    """Allocate sequence numbers and write one or more immutable replay frames."""
    if "frames" in event:
        write_frames(event["gameId"], event["frames"])
    else:
        write_frame(event["gameId"], _with_infra_failure_usage(event["frame"], event))
    return {"written": True}


def _with_infra_failure_usage(
    frame: Mapping[str, Any], event: Mapping[str, Any]
) -> Mapping[str, Any]:
    """Attach `tokenUsage` to a Step Functions Catch frame so retry statistics can count it.

    The turn Lambda raised before writing an outcome frame, so the Runtime's own failed-call
    count is lost. Only a throttled or timed-out model call (`BedrockThrottlingError`,
    `ModelDeadlineError`) is retried (in the turn Lambda, 4 retries before it propagates), so such a
    failure is 1 + 4 failed attempts and any other error is 1. This is a lower bound on failed
    Runtime calls.
    """
    infra_failure = event.get("infraFailure")
    payload = frame.get("payload")
    if not isinstance(infra_failure, Mapping) or not isinstance(payload, Mapping):
        return frame
    if "tokenUsage" in payload:
        return frame
    error_type = infra_failure.get("errorType")
    attempts = 1
    if error_type in _RETRIED_MODEL_ERRORS:
        attempts += int(infra_failure.get("retryAttempts", 0))
    usage: dict[str, Any] = {
        "modelCallCount": 0,
        "inputTokens": 0,
        "outputTokens": 0,
        "cacheReadInputTokens": 0,
        "cacheWriteInputTokens": 0,
        "failedCallCount": attempts,
    }
    if infra_failure.get("modelId"):
        usage["modelId"] = infra_failure["modelId"]
    if infra_failure.get("provider"):
        usage["provider"] = infra_failure["provider"]
    cause = _readable_cause(payload.get("detail"))
    label = _infra_failure_label(error_type, int(infra_failure.get("retryAttempts", 0)))
    detail = f"{label}: {cause}" if cause else label
    reason = payload.get("reason")
    if reason == "TIMEOUT" and error_type not in _TIMEOUT_ERRORS:
        reason = "UNEXPECTED_ERROR"
    return {
        **frame,
        "payload": {**payload, "reason": reason, "detail": detail, "tokenUsage": usage},
    }


def _readable_cause(cause: Any) -> str | None:
    """The error message from a Lambda failure blob, without its stack trace and request ID."""
    if not isinstance(cause, str) or not cause:
        return None
    try:
        parsed = json.loads(cause)
    except ValueError:
        return cause
    if isinstance(parsed, Mapping) and isinstance(parsed.get("errorMessage"), str):
        return str(parsed["errorMessage"])
    return cause


def _infra_failure_label(error_type: Any, retry_attempts: int) -> str:
    """Plain-language reason for a Catch-written frame, whose raw cause is an AWS error blob."""
    if error_type == "BedrockThrottlingError":
        return f"Model stayed throttled after {retry_attempts} retries"
    if error_type == "ModelDeadlineError":
        return f"Model call limit was reached on all {retry_attempts + 1} attempts"
    if error_type == "States.Timeout":
        return "Turn exceeded the Step Functions task timeout"
    if error_type == "Sandbox.Timedout":
        return "Turn exceeded the Lambda timeout"
    if error_type == "Lambda.TooManyRequestsException":
        return "Lambda was out of concurrent capacity (429) before the turn could start"
    return f"Turn failed before it could record a result ({error_type})"


def write_frame(game_id: str, frame: Mapping[str, Any]) -> None:
    """Persist one replay frame using an atomically allocated sequence number."""
    write_frames(game_id, [frame])


def write_frames(game_id: str, frames: Sequence[Mapping[str, Any]]) -> None:
    """Reserve contiguous sequence numbers and persist a batch of replay frames."""
    if not frames:
        return
    game_key = f"GAME#{game_id}"
    counter = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    final_sequence = int(
        counter.update_item(
            Key={"PK": game_key, "SK": "SEQ"},
            UpdateExpression="ADD nextFrameSequence :count",
            ExpressionAttributeValues={":count": len(frames)},
            ReturnValues="UPDATED_NEW",
        )["Attributes"]["nextFrameSequence"]
    )
    first_sequence = final_sequence - len(frames) + 1
    table = boto3.resource("dynamodb").Table(os.environ["FRAMES_TABLE_NAME"])
    with table.batch_writer() as batch:
        for offset, frame in enumerate(frames):
            batch.put_item(
                Item={
                    "PK": game_key,
                    "SK": f"FRAME#{first_sequence + offset:05d}",
                    "type": frame["type"],
                    "phase": frame["phase"],
                    "timestamp": frame["timestamp"],
                    "payload": _to_dynamodb_value(frame["payload"]),
                }
            )


def _to_dynamodb_value(value: Any) -> Any:
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, Mapping):
        return {key: _to_dynamodb_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_to_dynamodb_value(item) for item in value]
    return value
