"""Stop games cleanly after a completed turn reaches its configured spend limit."""

from __future__ import annotations

import os
from decimal import Decimal
from typing import Any

import boto3

from orchestration.game_finalizer import finalize_game, write_terminal_frame


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, bool]:
    """Mark a running game as budget-stopped when its spend limit is reached."""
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

    if item["status"] not in ("RUNNING", "HUNG"):
        return {"budgetStopped": False}

    # Frame first, then status and stats together: an interrupted attempt that Step Functions
    # retries (it retries Lambda service errors) finds the game still running and completes
    # the missing step, instead of reporting "not stopped" and letting the game play on.
    write_terminal_frame(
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
    return {"budgetStopped": finalize_game(game_id, "BUDGET_STOPPED")}
