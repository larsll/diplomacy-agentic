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
        write_frame(event["gameId"], event["frame"])
    return {"written": True}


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
