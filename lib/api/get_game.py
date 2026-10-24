"""Return one game's status, resolved config, and spend so far."""

from __future__ import annotations

import json
import os
from decimal import Decimal
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

from api.authz import CREATOR, VIEWER, require_role
from api.cors import cors_headers
from api.step_functions import reconcile_status
from orchestration.game_finalizer import finalize_game


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Look up a game's META item by path parameter `gameId`, reconciling its status."""
    if (denied := require_role(event, {CREATOR, VIEWER})) is not None:
        return denied
    game_id = event["pathParameters"]["gameId"]
    table = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    item = table.get_item(Key={"PK": f"GAME#{game_id}", "SK": "META"}).get("Item")
    if item is None:
        return _response(event, 404, {"message": f"Game {game_id} not found."})

    status = reconcile_status(
        boto3.client("stepfunctions"),
        os.environ["STATE_MACHINE_ARN"],
        game_id,
        item["status"],
        on_terminal=lambda gid, mapped: finalize_game(gid, mapped),
        on_hung=lambda gid: finalize_game(gid, "HUNG"),
    )
    if status != item["status"]:
        # finalize_game already wrote status+stats together unless this game has no frames
        # yet (nothing to summarize); write status directly so it doesn't stay stuck on RUNNING.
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
            "spendBreakdown": _spend_breakdown(game_id),
            "createdAt": item["createdAt"],
            "createdBy": item["createdBy"],
        },
    )


def _spend_breakdown(game_id: str) -> dict[str, Any]:
    """Aggregate one embedded usage record per logical turn from replay frames."""
    table_name = os.environ.get("FRAMES_TABLE_NAME")
    if not table_name:
        return {"total": _empty_spend(), "byPower": {}, "byPhase": {}}
    table = boto3.resource("dynamodb").Table(table_name)
    query_kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("PK").eq(f"GAME#{game_id}") & Key("SK").begins_with("FRAME#")
    }
    seen_turn_ids: set[str] = set()
    total = _empty_spend()
    by_power: dict[str, dict[str, float | int]] = {}
    by_phase: dict[str, dict[str, float | int]] = {}
    while True:
        response = table.query(**query_kwargs)
        for frame in response["Items"]:
            payload = frame.get("payload", {})
            usage = payload.get("usage") if isinstance(payload, dict) else None
            if not isinstance(usage, dict):
                continue
            turn_id = usage.get("logicalTurnId")
            if not isinstance(turn_id, str) or turn_id in seen_turn_ids:
                continue
            seen_turn_ids.add(turn_id)
            power = payload.get("power", "NARRATOR")
            if not isinstance(power, str):
                power = "NARRATOR"
            phase = frame["phase"]
            for aggregate in (
                total,
                by_power.setdefault(power, _empty_spend()),
                by_phase.setdefault(phase, _empty_spend()),
            ):
                _add_usage(aggregate, usage)
        if "LastEvaluatedKey" not in response:
            break
        query_kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]
    return {"total": total, "byPower": by_power, "byPhase": by_phase}


def _empty_spend() -> dict[str, float | int]:
    return {
        "logicalTurns": 0,
        "invocations": 0,
        "inputTokens": 0,
        "outputTokens": 0,
        "cacheReadInputTokens": 0,
        "cacheWriteInputTokens": 0,
        "latencyMs": 0,
        "costUsd": 0.0,
    }


def _add_usage(aggregate: dict[str, float | int], usage: dict[str, Any]) -> None:
    aggregate["logicalTurns"] += 1
    aggregate["invocations"] += len(usage.get("invocations", []))
    for field in (
        "inputTokens",
        "outputTokens",
        "cacheReadInputTokens",
        "cacheWriteInputTokens",
        "latencyMs",
    ):
        value = usage.get(field, 0)
        if isinstance(value, int | float | Decimal):
            aggregate[field] += float(value) if isinstance(value, Decimal) else value
    cost = usage.get("costUsd")
    if isinstance(cost, int | float | Decimal):
        aggregate["costUsd"] += float(cost)


def _response(event: dict[str, Any], status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": cors_headers(event),
        "body": json.dumps(body, default=float),
    }
