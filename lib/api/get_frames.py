"""Paginated replay-frame reader used by the Replay viewer."""

from __future__ import annotations

import base64
import json
import os
from typing import Any, cast

import boto3
from boto3.dynamodb.conditions import Key

from api.authz import CREATOR, VIEWER, require_role
from api.cors import cors_headers

_DEFAULT_PAGE_SIZE = 200


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Query one game's frames in play order, starting after an optional cursor."""
    if (denied := require_role(event, {CREATOR, VIEWER})) is not None:
        return denied
    game_id = event["pathParameters"]["gameId"]
    params = event.get("queryStringParameters") or {}
    table = boto3.resource("dynamodb").Table(os.environ["FRAMES_TABLE_NAME"])
    query_kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("PK").eq(f"GAME#{game_id}") & Key("SK").begins_with("FRAME#"),
        "Limit": int(params.get("limit", _DEFAULT_PAGE_SIZE)),
    }
    if params.get("cursor"):
        query_kwargs["ExclusiveStartKey"] = _decode_cursor(params["cursor"])

    result = table.query(**query_kwargs)
    frames = [
        {
            "sequence": item["SK"].removeprefix("FRAME#"),
            "type": item["type"],
            "phase": item["phase"],
            "timestamp": item["timestamp"],
            "payload": item["payload"],
        }
        for item in result["Items"]
    ]
    body: dict[str, Any] = {"frames": frames}
    if "LastEvaluatedKey" in result:
        body["nextCursor"] = _encode_cursor(result["LastEvaluatedKey"])
    return {
        "statusCode": 200,
        "headers": cors_headers(event),
        "body": json.dumps(body, default=float),
    }


def _encode_cursor(key: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(key).encode()).decode()


def _decode_cursor(cursor: str) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(base64.urlsafe_b64decode(cursor.encode()).decode()))
