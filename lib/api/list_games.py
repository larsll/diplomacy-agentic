"""List games (most recent first) for the game history view."""

from __future__ import annotations

import base64
import json
import os
from typing import Any, cast

import boto3
from boto3.dynamodb.conditions import Attr

from api.cors import cors_headers
from api.step_functions import reconcile_status


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Scan the games table for META items, newest-created first."""
    table = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    scan_kwargs: dict[str, Any] = {"FilterExpression": Attr("SK").eq("META")}
    cursor = (event.get("queryStringParameters") or {}).get("cursor")
    if cursor:
        scan_kwargs["ExclusiveStartKey"] = _decode_cursor(cursor)

    result = table.scan(**scan_kwargs)
    stepfunctions = boto3.client("stepfunctions")
    state_machine_arn = os.environ["STATE_MACHINE_ARN"]
    games = sorted(
        (
            _reconciled_game(table, stepfunctions, state_machine_arn, item)
            for item in result["Items"]
        ),
        key=lambda game: game["createdAt"],
        reverse=True,
    )
    body: dict[str, Any] = {"games": games}
    if "LastEvaluatedKey" in result:
        body["nextCursor"] = _encode_cursor(result["LastEvaluatedKey"])
    return {
        "statusCode": 200,
        "headers": cors_headers(event),
        "body": json.dumps(body),
    }


def _reconciled_game(
    table: Any, stepfunctions: Any, state_machine_arn: str, item: dict[str, Any]
) -> dict[str, Any]:
    game_id = item["PK"].removeprefix("GAME#")
    status = reconcile_status(stepfunctions, state_machine_arn, game_id, item["status"])
    if status != item["status"]:
        table.update_item(
            Key={"PK": item["PK"], "SK": "META"},
            UpdateExpression="SET #status = :status",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":status": status},
        )
    return {
        "gameId": game_id,
        "status": status,
        "createdAt": item["createdAt"],
        "createdBy": item["createdBy"],
        "totalSpendUsd": float(item["totalSpendUsd"]),
    }


def _encode_cursor(key: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(key).encode()).decode()


def _decode_cursor(cursor: str) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(base64.urlsafe_b64decode(cursor.encode()).decode()))
