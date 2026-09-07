"""Return one game's status, resolved config, and spend so far."""

from __future__ import annotations

import json
import os
from typing import Any

import boto3

from api.cors import cors_headers
from api.step_functions import reconcile_status


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Look up a game's META item by path parameter `gameId`, reconciling its status."""
    game_id = event["pathParameters"]["gameId"]
    table = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    item = table.get_item(Key={"PK": f"GAME#{game_id}", "SK": "META"}).get("Item")
    if item is None:
        return _response(event, 404, {"message": f"Game {game_id} not found."})

    status = reconcile_status(
        boto3.client("stepfunctions"), os.environ["STATE_MACHINE_ARN"], game_id, item["status"]
    )
    if status != item["status"]:
        table.update_item(
            Key={"PK": f"GAME#{game_id}", "SK": "META"},
            UpdateExpression="SET #status = :status",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":status": status},
        )

    return _response(
        event,
        200,
        {
            "gameId": game_id,
            "status": status,
            "resolvedConfig": item["resolvedConfig"],
            "totalSpendUsd": float(item["totalSpendUsd"]),
            "createdAt": item["createdAt"],
            "createdBy": item["createdBy"],
        },
    )


def _response(event: dict[str, Any], status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": cors_headers(event),
        "body": json.dumps(body, default=float),
    }
