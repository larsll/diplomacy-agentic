"""Return one game's status, resolved config, and spend so far."""

from __future__ import annotations

import json
import os
from typing import Any, cast

import boto3
from boto3.dynamodb.conditions import Attr, Key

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
            "spendBreakdown": _spend_breakdown(game_id),
            "createdAt": item["createdAt"],
            "createdBy": item["createdBy"],
        },
    )


# ---------------------------------------------------------------------------
# Spend breakdown
# ---------------------------------------------------------------------------


def _spend_breakdown(game_id: str) -> dict[str, Any]:
    """Aggregate all USAGE_REPORTED frames for a game into per-power and per-phase summaries."""
    frames_table = boto3.resource("dynamodb").Table(os.environ["FRAMES_TABLE_NAME"])
    usage_frames = _query_usage_frames(frames_table, game_id)

    by_power: dict[str, dict[str, float]] = {}
    by_phase: dict[str, dict[str, float]] = {}
    total = {"invocations": 0, "inputTokens": 0, "outputTokens": 0,
             "cacheReadInputTokens": 0, "cacheWriteInputTokens": 0, "costUsd": 0.0}

    for frame in usage_frames:
        payload = cast(dict[str, Any], frame["payload"])
        power = cast(str, payload.get("power", "unknown"))
        phase = cast(str, frame.get("phase", "unknown"))
        cost = float(payload.get("costUsd", 0))
        inv = 1
        in_t = int(payload.get("inputTokens", 0))
        out_t = int(payload.get("outputTokens", 0))
        cr_t = int(payload.get("cacheReadInputTokens", 0))
        cw_t = int(payload.get("cacheWriteInputTokens", 0))

        for bucket in (by_power.setdefault(power, _empty_bucket()),
                       by_phase.setdefault(phase, _empty_bucket())):
            bucket["invocations"] += inv
            bucket["inputTokens"] += in_t
            bucket["outputTokens"] += out_t
            bucket["cacheReadInputTokens"] += cr_t
            bucket["cacheWriteInputTokens"] += cw_t
            bucket["costUsd"] += cost

        total["invocations"] += inv
        total["inputTokens"] += in_t
        total["outputTokens"] += out_t
        total["cacheReadInputTokens"] += cr_t
        total["cacheWriteInputTokens"] += cw_t
        total["costUsd"] += cost

    return {"byPower": by_power, "byPhase": by_phase, "total": total}


def _empty_bucket() -> dict[str, float]:
    return {"invocations": 0, "inputTokens": 0, "outputTokens": 0,
            "cacheReadInputTokens": 0, "cacheWriteInputTokens": 0, "costUsd": 0.0}


def _query_usage_frames(
    table: boto3.resources.base.ServiceResource, game_id: str
) -> list[dict[str, Any]]:
    """Paginate through all USAGE_REPORTED frames for a game."""
    frames: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("PK").eq(f"GAME#{game_id}") & Key("SK").begins_with("FRAME#"),
        "FilterExpression": Attr("type").eq("USAGE_REPORTED"),
    }
    while True:
        result = table.query(**kwargs)
        frames.extend(result["Items"])
        if "LastEvaluatedKey" not in result:
            break
        kwargs["ExclusiveStartKey"] = result["LastEvaluatedKey"]
    return frames


def _response(event: dict[str, Any], status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": cors_headers(event),
        "body": json.dumps(body, default=float),
    }
