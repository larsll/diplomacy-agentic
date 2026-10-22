"""Manually stop a running game's execution and record it in the replay transcript."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from typing import Any

import boto3

from api.authz import CREATOR, require_role
from api.cors import cors_headers
from api.step_functions import execution_arn
from orchestration.frame_writer import write_frame
from orchestration.game_finalizer import finalize_game


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Stop the game's Step Functions execution and write a final ABORTED frame."""
    if (denied := require_role(event, {CREATOR})) is not None:
        return denied
    game_id = event["pathParameters"]["gameId"]
    games_table = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    item = games_table.get_item(Key={"PK": f"GAME#{game_id}", "SK": "META"}).get("Item")
    if item is None:
        return _response(event, 404, {"message": f"Game {game_id} not found."})
    if item["status"] != "RUNNING":
        return _response(event, 409, {"message": f"Game {game_id} is not running."})

    boto3.client("stepfunctions").stop_execution(
        executionArn=execution_arn(os.environ["STATE_MACHINE_ARN"], game_id),
        cause="Manually aborted via API.",
    )
    games_table.update_item(
        Key={"PK": f"GAME#{game_id}", "SK": "META"},
        UpdateExpression="SET #status = :status",
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={":status": "ABORTED"},
    )
    write_frame(
        game_id,
        {
            "type": "ABORTED",
            "phase": "N/A",
            "timestamp": datetime.now(UTC).isoformat(),
            "payload": {"reason": "Manually aborted via API."},
        },
    )
    finalize_game(game_id, "ABORTED")
    return _response(event, 200, {"gameId": game_id, "status": "ABORTED"})


def _response(event: dict[str, Any], status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": cors_headers(event),
        "body": json.dumps(body),
    }
