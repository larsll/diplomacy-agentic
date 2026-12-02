"""Paginated replay-frame reader used by the Replay viewer."""

from __future__ import annotations

import json
import os
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

from api.authz import CREATOR, VIEWER, require_role
from api.cors import cors_headers
from api.cursor import InvalidCursorError, decode_cursor, encode_cursor

# DynamoDB returns at most 1 MB per query, so a larger page just means fewer round trips for the
# client: about 1,100 typical frames fit in one page, and 1,000 keeps the response well under
# Lambda's 6 MB payload limit.
_DEFAULT_PAGE_SIZE = 1000
_MAX_PAGE_SIZE = 1000


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Query one game's frames in play order, starting after an optional cursor."""
    if (denied := require_role(event, {CREATOR, VIEWER})) is not None:
        return denied
    game_id = event["pathParameters"]["gameId"]
    params = event.get("queryStringParameters") or {}
    table = boto3.resource("dynamodb").Table(os.environ["FRAMES_TABLE_NAME"])
    query_kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("PK").eq(f"GAME#{game_id}") & Key("SK").begins_with("FRAME#"),
        "Limit": _page_size(params),
    }
    if params.get("cursor"):
        try:
            start_key = decode_cursor(params["cursor"], key_attributes=frozenset({"PK", "SK"}))
            if start_key["PK"] != f"GAME#{game_id}" or not start_key["SK"].startswith("FRAME#"):
                raise InvalidCursorError("Invalid cursor")
        except InvalidCursorError as error:
            return {
                "statusCode": 400,
                "headers": cors_headers(event),
                "body": json.dumps({"message": str(error)}),
            }
        query_kwargs["ExclusiveStartKey"] = start_key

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
        body["nextCursor"] = encode_cursor(result["LastEvaluatedKey"])
    return {
        "statusCode": 200,
        "headers": cors_headers(event),
        "body": json.dumps(body, default=float),
    }


def _page_size(params: dict[str, Any]) -> int:
    try:
        requested = int(params.get("limit", _DEFAULT_PAGE_SIZE))
    except ValueError:
        return _DEFAULT_PAGE_SIZE
    return max(1, min(requested, _MAX_PAGE_SIZE))
