"""Stop games cleanly after a completed turn reaches its configured spend limit."""

from __future__ import annotations

import os
from decimal import Decimal
from typing import Any

import boto3
from botocore.exceptions import ClientError

from orchestration.frame_writer import write_frame
from orchestration.game_finalizer import finalize_game


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, bool]:
    """Atomically mark a running game as budget-stopped when its spend limit is reached."""
    game_id = event["gameId"]
    table = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    key = {"PK": f"GAME#{game_id}", "SK": "META"}
    item = table.get_item(Key=key, ConsistentRead=True).get("Item")
    if item is None:
        raise ValueError(f"Game {game_id} not found.")

    max_spend = Decimal(str(item["resolvedConfig"]["budget"]["maxSpendUsd"]))
    total_spend = Decimal(str(item["totalSpendUsd"]))
    if total_spend < max_spend:
        return {"budgetStopped": False}

    try:
        table.update_item(
            Key=key,
            UpdateExpression="SET #status = :stopped",
            ConditionExpression="#status = :running AND totalSpendUsd >= :maxSpend",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":stopped": "BUDGET_STOPPED",
                ":running": "RUNNING",
                ":maxSpend": max_spend,
            },
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return {"budgetStopped": False}
        raise

    write_frame(
        game_id,
        {
            "type": "BUDGET_STOPPED",
            "phase": event["phase"],
            "timestamp": event["timestamp"],
            "payload": {
                "totalSpendUsd": float(total_spend),
                "maxSpendUsd": float(max_spend),
            },
        },
    )
    finalize_game(game_id, "BUDGET_STOPPED")
    return {"budgetStopped": True}
