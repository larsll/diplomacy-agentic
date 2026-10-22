"""Delete a game and all of its associated data from DynamoDB."""

from __future__ import annotations

import json
import os
from typing import Any

import boto3

from api.authz import CREATOR, require_role
from api.cors import cors_headers
from api.step_functions import reconcile_status
from orchestration.game_finalizer import finalize_game


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Delete a game's META item and all frames after verifying ownership.

    Only stopped games may be deleted (``COMPLETED``, ``FAILED``, ``ABORTED``,
    ``BUDGET_STOPPED``, or ``HUNG``).  A game that is still genuinely
    ``RUNNING`` — its Step Functions execution is in flight and not yet
    stalled — must be aborted first, so the delete is rejected with 409.
    """
    if (denied := require_role(event, {CREATOR})) is not None:
        return denied
    game_id = event["pathParameters"]["gameId"]
    creator = event["requestContext"]["authorizer"]["claims"]["sub"]

    games_table = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    meta = games_table.get_item(Key={"PK": f"GAME#{game_id}", "SK": "META"}).get("Item")
    if meta is None:
        return _response(event, 404, {"message": "Game not found"})
    # "local-dev-user" is the fixed fake sub scripts/local_api_server.py stamps on games
    # created via its Cognito bypass; it can never be a real Cognito sub, so any
    # authenticated caller may clean those up.
    if meta.get("createdBy") not in (creator, "local-dev-user"):
        return _response(event, 403, {"message": "You can only delete your own games"})

    # A stored RUNNING status must be reconciled against the actual Step
    # Functions execution: a terminal-but-unwritten game (or a stalled/HUNG
    # one) is deletable, but a genuinely in-flight execution is not.
    if meta["status"] == "RUNNING":
        stepfunctions = boto3.client("stepfunctions")
        live_status = reconcile_status(
            stepfunctions,
            os.environ["STATE_MACHINE_ARN"],
            game_id,
            meta["status"],
            on_terminal=lambda gid, mapped: finalize_game(gid, mapped),
            on_hung=lambda gid: finalize_game(gid, "HUNG"),
        )
        if live_status == "RUNNING":
            return _response(
                event, 409, {"message": "Game is still running. Abort it before deleting."}
            )

    games_table.delete_item(Key={"PK": f"GAME#{game_id}", "SK": "META"})

    frames_table = boto3.resource("dynamodb").Table(os.environ["FRAMES_TABLE_NAME"])
    key_condition = boto3.dynamodb.conditions.Key("PK").eq(f"GAME#{game_id}")
    deleted_frames = 0
    while True:
        page = frames_table.query(KeyConditionExpression=key_condition)
        items = page.get("Items", [])
        if items:
            with frames_table.batch_writer() as batch:
                for item in items:
                    batch.delete_item(Key={"PK": item["PK"], "SK": item["SK"]})
            deleted_frames += len(items)
        if "LastEvaluatedKey" not in page:
            break

    return _response(
        event, 200, {"gameId": game_id, "deleted": True, "deletedFrames": deleted_frames}
    )


def _response(event: dict[str, Any], status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": cors_headers(event),
        "body": json.dumps(body),
    }
