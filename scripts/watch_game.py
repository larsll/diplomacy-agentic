"""Continuously poll a running (or finished) game's frames and print new events as they land.

Usage: PYTHONPATH=lib python -m scripts.watch_game --stage dev --game-id <game-id>

(`PYTHONPATH=lib` is needed because agents/api/config live under `lib/` — see pyproject.toml.)
"""

from __future__ import annotations

import argparse
import time
from datetime import UTC, datetime
from typing import Any

import boto3

from scripts.run_smoke_game import _physical_resource_id

_TERMINAL_STATUSES = {"SUCCEEDED", "FAILED", "TIMED_OUT", "ABORTED"}
_UNIT_LABEL = {"ARMY": "A", "FLEET": "F"}


def _format_order(order: dict[str, Any]) -> str:
    order_type = order.get("type", "?")
    location = order.get("location", "?")
    if order_type == "BUILD":
        unit_value = order.get("unitType")
        unit_type = (
            _UNIT_LABEL.get(str(unit_value), "UNIT") if isinstance(unit_value, str) else "UNIT"
        )
        return f"BUILD {unit_type} {location}"
    if order_type == "DISBAND":
        return f"DISBAND {location}"
    if order_type == "HOLD":
        return f"HOLD {location}"
    if order_type == "MOVE":
        return f"MOVE {location} -> {order.get('destination')}"
    if order_type == "SUPPORT":
        return f"SUPPORT {location} -> {order.get('destination')}"
    return f"{order_type} {location}"


def _describe_line(frame: dict[str, Any]) -> str:
    frame_type = frame["type"]
    payload = frame.get("payload") or {}
    payload_map = payload if isinstance(payload, dict) else {}
    if frame_type == "BOARD_STATE":
        return f"PHASE: {payload_map['phase']}"
    if frame_type == "MESSAGE":
        return f"  [{payload_map['from']} -> {payload_map['to']}] {payload_map['body']}"
    if frame_type == "ORDER_SUBMITTED":
        orders = "; ".join(_format_order(order) for order in payload_map.get("orders", []))
        submitted_orders = payload_map.get("orders", [])
        if orders:
            return f"  {payload_map['power']} submitted {len(submitted_orders)} order(s): {orders}"
        return f"  {payload_map['power']} submitted {len(submitted_orders)} order(s)"
    if frame_type == "DEGRADED_EVENT":
        return (
            f"  !! {payload_map['power']} degraded ({payload_map['reason']}), "
            f"fallback={payload_map['fallback']}"
        )
    if frame_type == "RESOLUTION":
        return "  -- adjudicating --"
    if frame_type == "NARRATION":
        parts = [f"  [narrator] {payload_map.get('overview', '')}"]
        for entry in payload_map.get("countries", []):
            parts.append(f"{entry.get('power', '')}: {entry.get('note', '')}")
        return " | ".join(parts)
    if frame_type == "DIARY_ENTRY":
        return f"  [{payload_map['power']} diary] {payload_map.get('summary', '')}"
    if frame_type == "ELIMINATION":
        return f"  !! ELIMINATED: {', '.join(payload_map.get('powers', []))}"
    if frame_type == "GAME_END":
        return (
            f"-- GAME END ({payload_map.get('reason', '')}): "
            f"winner(s) {', '.join(payload_map.get('winners', []))}"
        )
    if frame_type == "GAME_ABORTED":
        return (
            f"-- GAME ABORTED ({payload_map.get('reason', '')}): {payload_map.get('power', '')} "
            f"immobilized for {payload_map.get('consecutiveSeasons', '')} season(s), "
            f"last {payload_map.get('season', '')}"
        )
    if frame_type == "BUDGET_STOPPED":
        return (
            f"-- BUDGET STOPPED (${payload_map.get('totalSpendUsd', '')} of "
            f"${payload_map.get('maxSpendUsd', '')})"
        )
    return f"  [{frame_type}] {payload_map}"


def _query_after(table: Any, game_id: str, last_sk: str) -> list[dict[str, Any]]:
    """Every frame after ``last_sk`` in sort-key order, following DynamoDB's pagination."""
    query: dict[str, Any] = {
        "KeyConditionExpression": "PK = :pk AND SK > :sk",
        "ExpressionAttributeValues": {":pk": f"GAME#{game_id}", ":sk": last_sk},
    }
    items: list[dict[str, Any]] = []
    while True:
        response = table.query(**query)
        items.extend(response.get("Items", []))
        if "LastEvaluatedKey" not in response:
            return sorted(items, key=lambda item: item["SK"])
        query["ExclusiveStartKey"] = response["LastEvaluatedKey"]


def watch(
    frames_table_name: str,
    game_id: str,
    stepfunctions: Any,
    execution_arn: str | None,
    poll_interval: int,
    region: str | None = None,
) -> None:
    table = boto3.resource("dynamodb", region_name=region).Table(frames_table_name)
    last_sk = "#"

    def print_new_frames() -> None:
        nonlocal last_sk
        items = _query_after(table, game_id, last_sk)
        for item in items:
            timestamp = datetime.now(UTC).strftime("%H:%M:%S")
            print(f"[{timestamp}] {_describe_line(item)}")
        if items:
            last_sk = items[-1]["SK"]

    last_status = None
    while True:
        print_new_frames()
        status = None
        if execution_arn is not None:
            status = stepfunctions.describe_execution(executionArn=execution_arn)["status"]
            if status != last_status:
                print(f"[{datetime.now(UTC).strftime('%H:%M:%S')}] execution status={status}")
                last_status = status
        if status in _TERMINAL_STATUSES:
            # Frames written after the last query but before the execution ended (GAME_END).
            print_new_frames()
            return
        time.sleep(poll_interval)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", default="dev")
    parser.add_argument("--region", default="eu-central-1")
    parser.add_argument("--game-id", required=True)
    parser.add_argument("--poll-interval", type=int, default=10)
    args = parser.parse_args()

    frames_table_name = _physical_resource_id(
        f"AiDiplomacy-Data-{args.stage}", "Frames", "AWS::DynamoDB::Table", args.region
    )
    state_machine_arn = _physical_resource_id(
        f"AiDiplomacy-Orchestration-{args.stage}",
        "GameStateMachine",
        "AWS::StepFunctions::StateMachine",
        args.region,
    )
    stepfunctions = boto3.client("stepfunctions", region_name=args.region)
    execution_arn = state_machine_arn.replace(":stateMachine:", ":execution:") + f":{args.game_id}"

    print(f"watching gameId={args.game_id} (frames table={frames_table_name})")
    try:
        watch(
            frames_table_name,
            args.game_id,
            stepfunctions,
            execution_arn,
            args.poll_interval,
            args.region,
        )
    except KeyboardInterrupt:
        print("stopped watching (game may still be running)")


if __name__ == "__main__":
    main()
