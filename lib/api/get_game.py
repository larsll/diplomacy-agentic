"""Return one game's status, resolved config, and spend so far."""

from __future__ import annotations

import json
import os
from decimal import Decimal
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

from agents.runtime_bridge.client import RuntimeModelInvocation
from agents.runtime_bridge.usage import compute_cost_usd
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
    """Aggregate the token telemetry on outcome frames once per logical turn.

    Cost is recomputed from the model catalog (as spend accounting does), so it is an estimate;
    the authoritative total is ``totalSpendUsd``. Turns whose model has no complete pricing are
    counted in ``unpricedLogicalTurns`` instead of silently lowering ``costUsd``.
    """
    table_name = os.environ.get("FRAMES_TABLE_NAME")
    if not table_name:
        return {"total": _empty_spend(), "byPower": {}, "byPhase": {}}
    table = boto3.resource("dynamodb").Table(table_name)
    query_kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("PK").eq(f"GAME#{game_id}") & Key("SK").begins_with("FRAME#")
    }
    # Later frames of the same logical turn repeat the same turn-level usage, so keep one.
    turns: dict[str, tuple[str, str, dict[str, Any]]] = {}
    while True:
        response = table.query(**query_kwargs)
        for frame in response["Items"]:
            payload = frame.get("payload", {})
            usage = payload.get("tokenUsage") if isinstance(payload, dict) else None
            if not isinstance(usage, dict) or not _count(usage, "modelCallCount"):
                # Failure-only turns (no completed call) cost nothing and are not spend turns.
                continue
            turns[_logical_turn_key(frame, payload)] = (
                _frame_actor(frame, payload),
                frame["phase"],
                usage,
            )
        if "LastEvaluatedKey" not in response:
            break
        query_kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]

    total = _empty_spend()
    by_power: dict[str, dict[str, float | int]] = {}
    by_phase: dict[str, dict[str, float | int]] = {}
    for power, phase, usage in turns.values():
        for aggregate in (
            total,
            by_power.setdefault(power, _empty_spend()),
            by_phase.setdefault(phase, _empty_spend()),
        ):
            _add_usage(aggregate, usage)
    return {"total": total, "byPower": by_power, "byPhase": by_phase}


def _logical_turn_key(frame: dict[str, Any], payload: dict[str, Any]) -> str:
    """Identify the agent request behind a frame (mirrors ``logicalTurnKey`` in the web app).

    A negotiation turn writes one MESSAGE frame per message plus a NEGOTIATION_READY frame, all
    carrying the same turn-level usage, so they share one key per power and round. READY frames
    written before they carried ``round`` fall back to a per-phase key.
    """
    if frame.get("type") == "MESSAGE":
        return f"{frame['phase']}:NEGOTIATION:{payload.get('from')}:{payload.get('round')}"
    if frame.get("type") == "NEGOTIATION_READY":
        if payload.get("round") is None:
            return f"{frame['phase']}:NEGOTIATION_READY:{payload.get('power')}"
        return f"{frame['phase']}:NEGOTIATION:{payload.get('power')}:{payload.get('round')}"
    return str(frame["SK"])


def _frame_actor(frame: dict[str, Any], payload: dict[str, Any]) -> str:
    actor = payload.get("from") if frame.get("type") == "MESSAGE" else payload.get("power")
    return actor if isinstance(actor, str) and frame.get("type") != "NARRATION" else "NARRATOR"


def _empty_spend() -> dict[str, float | int]:
    return {
        "logicalTurns": 0,
        "invocations": 0,
        "inputTokens": 0,
        "outputTokens": 0,
        "cacheReadInputTokens": 0,
        "cacheWriteInputTokens": 0,
        "costUsd": 0.0,
        "unpricedLogicalTurns": 0,
    }


_TOKEN_FIELDS = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheWriteInputTokens")


def _count(usage: dict[str, Any], field: str) -> int:
    value = usage.get(field, 0)
    return int(value) if isinstance(value, int | float | Decimal) else 0


def _add_usage(aggregate: dict[str, float | int], usage: dict[str, Any]) -> None:
    aggregate["logicalTurns"] += 1
    aggregate["invocations"] += _count(usage, "modelCallCount")
    for field in _TOKEN_FIELDS:
        aggregate[field] += _count(usage, field)
    model_id = usage.get("modelId")
    provider = usage.get("provider")
    cost = None
    if isinstance(model_id, str):
        # Cost is linear in tokens, so one pseudo-invocation of the turn's totals prices the turn.
        cost, _ = compute_cost_usd(
            [
                RuntimeModelInvocation(
                    invocation_id="",
                    model_id=model_id,
                    provider=provider if isinstance(provider, str) and provider else None,
                    input_tokens=_count(usage, "inputTokens"),
                    output_tokens=_count(usage, "outputTokens"),
                    cache_read_input_tokens=_count(usage, "cacheReadInputTokens"),
                    cache_write_input_tokens=_count(usage, "cacheWriteInputTokens"),
                    latency_ms=0,
                )
            ]
        )
    if cost is None:
        aggregate["unpricedLogicalTurns"] += 1
    else:
        aggregate["costUsd"] += float(cost)


def _response(event: dict[str, Any], status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": cors_headers(event),
        "body": json.dumps(body, default=float),
    }
