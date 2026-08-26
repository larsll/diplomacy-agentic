"""Persist structured replay frames without losing nested game-state data."""

from __future__ import annotations

import os
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

import boto3


def lambda_handler(event: Mapping[str, Any], _context: Any) -> dict[str, bool]:
    """Write one immutable, caller-sequenced replay frame."""
    frame = event["frame"]
    boto3.resource("dynamodb").Table(os.environ["FRAMES_TABLE_NAME"]).put_item(
        Item={
            "PK": f"GAME#{event['gameId']}",
            "SK": frame["sk"],
            "type": frame["type"],
            "phase": frame["phase"],
            "timestamp": frame["timestamp"],
            "payload": _to_dynamodb_value(frame["payload"]),
        },
        ConditionExpression="attribute_not_exists(PK) AND attribute_not_exists(SK)",
    )
    return {"written": True}


def _to_dynamodb_value(value: Any) -> Any:
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, Mapping):
        return {key: _to_dynamodb_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_to_dynamodb_value(item) for item in value]
    return value
