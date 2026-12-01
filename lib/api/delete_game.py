"""Delete a game and all of its associated data from DynamoDB."""

from __future__ import annotations

import json
import os
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

from api.authz import CREATOR, require_role
from api.cors import cors_headers
from api.step_functions import reconcile_game, stop_execution


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Delete a game's frames, counters, usage records and META item after verifying ownership.

    Only stopped games may be deleted (``COMPLETED``, ``FAILED``, ``ABORTED``,
    ``BUDGET_STOPPED``), or a ``HUNG`` one, whose execution is stopped first.  A game that is
    still genuinely ``RUNNING`` — its Step Functions execution is in flight and not yet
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
    # Functions execution: a terminal-but-unwritten game is deletable, but a genuinely
    # in-flight execution is not. A stalled (HUNG) one is deletable once it is stopped.
    stepfunctions = boto3.client("stepfunctions")
    state_machine_arn = os.environ["STATE_MACHINE_ARN"]
    status = reconcile_game(games_table, stepfunctions, state_machine_arn, meta)
    if status == "RUNNING":
        return _response(
            event, 409, {"message": "Game is still running. Abort it before deleting."}
        )
    if status == "HUNG":
        stop_execution(stepfunctions, state_machine_arn, game_id, cause="Game deleted via API.")

    # Everything else goes first and META last: a failed delete leaves the game visible, so
    # deleting it again finishes the job.
    frames_table = boto3.resource("dynamodb").Table(os.environ["FRAMES_TABLE_NAME"])
    deleted_frames = _delete_partition(frames_table, game_id)
    _delete_partition(games_table, game_id, keep_sort_key="META")
    games_table.delete_item(Key={"PK": f"GAME#{game_id}", "SK": "META"})

    return _response(
        event, 200, {"gameId": game_id, "deleted": True, "deletedFrames": deleted_frames}
    )


def _delete_partition(table: Any, game_id: str, *, keep_sort_key: str | None = None) -> int:
    """Delete every item under the game's partition (except ``keep_sort_key``), page by page."""
    key_condition = Key("PK").eq(f"GAME#{game_id}")
    query_kwargs: dict[str, Any] = {"KeyConditionExpression": key_condition}
    deleted = 0
    while True:
        page = table.query(**query_kwargs)
        items = [item for item in page.get("Items", []) if item["SK"] != keep_sort_key]
        if items:
            with table.batch_writer() as batch:
                for item in items:
                    batch.delete_item(Key={"PK": item["PK"], "SK": item["SK"]})
            deleted += len(items)
        if "LastEvaluatedKey" not in page:
            return deleted
        query_kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def _response(event: dict[str, Any], status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": cors_headers(event),
        "body": json.dumps(body),
    }
