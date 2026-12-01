"""Persist structured replay frames without losing nested game-state data."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

import boto3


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
    count is lost. Only `BedrockThrottlingError` is retried (in the turn Lambda, 4 retries before it
    propagates), so a throttling failure is 1 + 4 failed attempts and any other error is 1. This is
    a lower bound on failed Runtime calls.
    """
    infra_failure = event.get("infraFailure")
    payload = frame.get("payload")
    if not isinstance(infra_failure, Mapping) or not isinstance(payload, Mapping):
        return frame
    if "tokenUsage" in payload:
        return frame
    attempts = 1
    if infra_failure.get("errorType") == "BedrockThrottlingError":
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
    return {**frame, "payload": {**payload, "tokenUsage": usage}}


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
