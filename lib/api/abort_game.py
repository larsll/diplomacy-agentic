"""Manually stop a running game's execution and record it in the replay transcript."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from typing import Any

import boto3

from api.authz import CREATOR, require_role
from api.cors import cors_headers
from api.step_functions import reconcile_game, stop_execution
from orchestration.game_finalizer import finalize_game, write_terminal_frame


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Stop the game's Step Functions execution and write a final ABORTED frame.

    The ABORTED frame is written before the status changes, and ``finalize_game`` then sets the
    status and stats together, so a failed abort can simply be retried: it completes whichever
    step is missing and never leaves a terminal status without its frame.
    """
    if (denied := require_role(event, {CREATOR})) is not None:
        return denied
    game_id = event["pathParameters"]["gameId"]
    games_table = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    item = games_table.get_item(Key={"PK": f"GAME#{game_id}", "SK": "META"}).get("Item")
    if item is None:
        return _response(event, 404, {"message": f"Game {game_id} not found."})
    # The stored status can be stale: a game that finished on its own stays RUNNING until read.
    stepfunctions = boto3.client("stepfunctions")
    state_machine_arn = os.environ["STATE_MACHINE_ARN"]
    status = reconcile_game(games_table, stepfunctions, state_machine_arn, item)
    if status not in ("RUNNING", "HUNG"):
        return _response(event, 409, {"message": f"Game {game_id} is not running ({status})."})

    write_terminal_frame(
        game_id,
        {
            "type": "ABORTED",
            "phase": "N/A",
            "timestamp": datetime.now(UTC).isoformat(),
            "payload": {"reason": "Manually aborted via API."},
        },
    )
    stop_execution(stepfunctions, state_machine_arn, game_id, cause="Manually aborted via API.")
    if not finalize_game(game_id, "ABORTED"):
        current = games_table.get_item(
            Key={"PK": f"GAME#{game_id}", "SK": "META"}, ConsistentRead=True
        ).get("Item")
        final_status = current["status"] if current else "deleted"
        if final_status != "ABORTED":
            return _response(
                event, 409, {"message": f"Game {game_id} is not running ({final_status})."}
            )
    return _response(event, 200, {"gameId": game_id, "status": "ABORTED"})


def _response(event: dict[str, Any], status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": cors_headers(event),
        "body": json.dumps(body),
    }
