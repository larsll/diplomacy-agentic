"""List games (most recent first) for the game history view.

Supports optional filters via query-string parameters (see ``_apply_filters``):
``status``, ``endReason``, ``createdFrom``, ``createdTo``, ``minTurns``,
``maxTurns``, ``minFrames``, ``minSpendUsd``, ``maxSpendUsd``.

Because HUNG status (and, for games whose stats have not yet been finalized,
the stats block itself) can only be discovered by reconciling each META item
against Step Functions at read time, all filtering is done in memory *after*
reconciliation rather than via a DynamoDB FilterExpression; only ordering
(newest first) is pushed down, via the ``ByCreatedAt`` GSI.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
from decimal import Decimal
from typing import Any, cast

import boto3
from boto3.dynamodb.conditions import Key

from api.authz import CREATOR, VIEWER, require_role
from api.cors import cors_headers
from api.step_functions import reconcile_status
from orchestration.game_finalizer import finalize_game

_PAGE_SIZE = 20


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Query the games table's ByCreatedAt GSI for META items, newest first."""
    if (denied := require_role(event, {CREATOR, VIEWER})) is not None:
        return denied
    table = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    query_kwargs: dict[str, Any] = {
        "IndexName": "ByCreatedAt",
        "KeyConditionExpression": Key("recordType").eq("GAME"),
        "ScanIndexForward": False,
        "Limit": _PAGE_SIZE,
    }
    cursor = (event.get("queryStringParameters") or {}).get("cursor")
    if cursor:
        query_kwargs["ExclusiveStartKey"] = _decode_cursor(cursor)

    result = table.query(**query_kwargs)
    stepfunctions = boto3.client("stepfunctions")
    state_machine_arn = os.environ["STATE_MACHINE_ARN"]
    games = [_reconciled_game(stepfunctions, state_machine_arn, item) for item in result["Items"]]
    filters = _parse_filters(event.get("queryStringParameters") or {})
    games = _apply_filters(games, filters)
    body: dict[str, Any] = {"games": games}
    if "LastEvaluatedKey" in result:
        body["nextCursor"] = _encode_cursor(result["LastEvaluatedKey"])
    return {
        "statusCode": 200,
        "headers": cors_headers(event),
        "body": json.dumps(body),
    }


def _reconciled_game(
    stepfunctions: Any, state_machine_arn: str, item: dict[str, Any]
) -> dict[str, Any]:
    """Reconcile one META item and return the API-shape record for the listing."""
    game_id = item["PK"].removeprefix("GAME#")
    stored = item["status"]
    status = reconcile_status(
        stepfunctions,
        state_machine_arn,
        game_id,
        stored,
        on_terminal=lambda gid, mapped: finalize_game(gid, mapped),
        on_hung=lambda gid: finalize_game(gid, "HUNG"),
    )
    if status != stored:
        _write_status(item, status)
    game: dict[str, Any] = {
        "gameId": game_id,
        "status": status,
        "createdAt": item["createdAt"],
        "createdBy": item["createdBy"],
        "totalSpendUsd": float(item["totalSpendUsd"]),
    }
    stats = item.get("stats")
    if isinstance(stats, dict) and stats:
        game["stats"] = _json_safe_stats(stats)
    return game


def _json_safe_stats(stats: dict[str, Any]) -> dict[str, Any]:
    """Convert DynamoDB's Decimal counts to plain ints so json.dumps doesn't choke on them."""
    return {
        key: int(value) if isinstance(value, Decimal) else value for key, value in stats.items()
    }


def _write_status(item: dict[str, Any], status: str) -> None:
    """Persist a reconciled status; never fail a listing over a write-back hiccup."""
    table = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    # listing must succeed even if the status write-back fails
    with contextlib.suppress(Exception):
        table.update_item(
            Key={"PK": item["PK"], "SK": "META"},
            UpdateExpression="SET #status = :status",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":status": status},
        )


_FILTER_KEYS = (
    "status",
    "endReason",
    "createdFrom",
    "createdTo",
    "minTurns",
    "maxTurns",
    "minFrames",
    "minSpendUsd",
    "maxSpendUsd",
)


def _parse_filters(params: dict[str, Any]) -> dict[str, Any]:
    """Collect the recognized filter params from the query string, ignoring cursor."""
    raw = {
        key: value
        for key, value in params.items()
        if key in _FILTER_KEYS and value is not None and value != ""
    }
    filters: dict[str, Any] = {}
    for key in ("status", "endReason", "createdFrom", "createdTo"):
        if key in raw and isinstance(raw[key], str):
            filters[key] = raw[key]
    for key in ("minTurns", "maxTurns", "minFrames", "minSpendUsd", "maxSpendUsd"):
        if key not in raw:
            continue
        try:
            filters[key] = float(raw[key])  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
    return filters


def _apply_filters(games: list[dict[str, Any]], filters: dict[str, Any]) -> list[dict[str, Any]]:
    """Apply the (already-parsed) in-memory filters to a list of listing records."""
    if not filters:
        return games

    def _stats(game: dict[str, Any]) -> dict[str, Any]:
        value = game.get("stats")
        return value if isinstance(value, dict) else {}

    def _num(value: Any) -> float | None:
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def keep(game: dict[str, Any]) -> bool:
        if "status" in filters and game["status"] != filters["status"]:
            return False
        if "endReason" in filters and _stats(game).get("endReason") != filters["endReason"]:
            return False
        if "createdFrom" in filters and game["createdAt"] < filters["createdFrom"]:
            return False
        if "createdTo" in filters and game["createdAt"] > filters["createdTo"]:
            return False
        turns = _num(_stats(game).get("turnCount"))
        if "minTurns" in filters and (turns or 0) < filters["minTurns"]:
            return False
        if "maxTurns" in filters and (turns is None or turns > filters["maxTurns"]):
            return False
        frames = _num(_stats(game).get("frameCount"))
        if "minFrames" in filters and (frames or 0) < filters["minFrames"]:
            return False
        spend = _num(game.get("totalSpendUsd"))
        if "minSpendUsd" in filters and (spend is None or spend < filters["minSpendUsd"]):
            return False
        if "maxSpendUsd" in filters:
            return spend is not None and spend <= filters["maxSpendUsd"]
        return True

    return [game for game in games if keep(game)]


def _encode_cursor(key: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(key).encode()).decode()


def _decode_cursor(cursor: str) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(base64.urlsafe_b64decode(cursor.encode()).decode()))
