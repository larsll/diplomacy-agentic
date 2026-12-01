"""Render a deployed game's replay frames as a step-by-step, human-readable report.

Intended for physically replaying a game on a board: prints each phase's starting
position, the negotiation messages exchanged, the orders submitted (and any
degraded/fallback events), then the resolved outcome of each order once the next
board state is known.

Usage: PYTHONPATH=lib python -m scripts.report_game --stage dev --game-id <game-id>

(`PYTHONPATH=lib` is needed because agents/api/config live under `lib/` — see pyproject.toml.)
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from typing import Any

import boto3

from scripts.run_smoke_game import _physical_resource_id

_UNIT_LABEL = {"ARMY": "A", "FLEET": "F"}


def fetch_frames(
    frames_table_name: str, game_id: str, region: str | None = None
) -> list[dict[str, Any]]:
    """Fetch a game's frames in phase order (DynamoDB sort key order)."""
    table = boto3.resource("dynamodb", region_name=region).Table(frames_table_name)
    items: list[dict[str, Any]] = []
    query: dict[str, Any] = {
        "KeyConditionExpression": "PK = :pk",
        "ExpressionAttributeValues": {":pk": f"GAME#{game_id}"},
    }
    while True:
        response = table.query(**query)
        items.extend(response.get("Items", []))
        if "LastEvaluatedKey" not in response:
            break
        query["ExclusiveStartKey"] = response["LastEvaluatedKey"]
    return items


def _format_order(order: Mapping[str, Any]) -> str:
    """Render one order; tolerates malformed orders (e.g. salvaged-away ones lacking fields)."""
    order_type = order.get("type", "?")
    location = order.get("location", "?")
    if order_type == "HOLD":
        return f"{location} Hold"
    if order_type == "MOVE":
        return f"{location} -> {order.get('destination')}"
    if order_type == "CONVOY_MOVE":
        return f"{location} -> {order.get('destination')} (via convoy)"
    if order_type == "RETREAT":
        return f"{location} -> {order.get('destination')} RETREAT"
    if order_type == "SUPPORT":
        return f"{location} Support {order.get('source')} -> {order.get('destination')}"
    if order_type == "CONVOY_TRANSPORT":
        return f"{location} Convoy {order.get('source')} -> {order.get('destination')}"
    if order_type == "BUILD":
        unit_type = order.get("unitType", "?")
        return f"{location} BUILD {_UNIT_LABEL.get(unit_type, unit_type)}"
    if order_type == "WAIVE":
        return f"WAIVE x{order.get('count', 1)}"
    return f"{location} {order_type}"


def _format_units(units: Sequence[Mapping[str, str]]) -> list[str]:
    by_power: dict[str, list[str]] = {}
    for unit in units:
        label = f"{_UNIT_LABEL.get(unit['type'], unit['type'])} {unit['location']}"
        by_power.setdefault(unit["power"], []).append(label)
    return [f"  {power}: {', '.join(labels)}" for power, labels in sorted(by_power.items())]


def _resolved_line(outcome: Mapping[str, Any]) -> str:
    """One line per order, using the result the engine recorded in the RESOLUTION frame."""
    unit_type = outcome.get("unitType")
    prefix = f"{_UNIT_LABEL.get(unit_type, unit_type)} " if unit_type else ""
    if outcome.get("type") in ("BUILD", "WAIVE"):
        prefix = ""
    return (
        f"{outcome.get('power', '?')}: {prefix}{_format_order(outcome)} ({outcome.get('result')})"
    )


def build_report(frames: Sequence[Mapping[str, Any]]) -> str:
    """Render frames (in phase order) as a step-by-step text report."""
    lines: list[str] = []
    for frame in frames:
        frame_type = frame["type"]
        payload = frame["payload"]
        if frame_type == "BOARD_STATE":
            lines.append("=" * 78)
            lines.append(f"PHASE: {payload['phase']}")
            lines.append("=" * 78)
            lines.append("Units:")
            lines.extend(_format_units(payload["units"]))
            centers = {
                power: len(territories) for power, territories in payload["supplyCenters"].items()
            }
            lines.append(
                "Supply centers: "
                + ", ".join(f"{power}={count}" for power, count in sorted(centers.items()))
            )
            lines.append("")
        elif frame_type == "MESSAGE":
            lines.append(f"  [{payload['from']} -> {payload['to']}] {payload['body']}")
        elif frame_type == "NEGOTIATION_READY":
            lines.append(f"  [{payload['power']} ready via {payload['via']}]")
        elif frame_type == "NEGOTIATION_PASS":
            lines.append(f"  [{payload['power']} passed: no message, not ready]")
        elif frame_type == "ORDER_SUBMITTED":
            orders_text = "; ".join(_format_order(order) for order in payload["orders"])
            lines.append(f"  {payload['power']} orders: {orders_text}")
            if payload.get("blockedReason") == "NO_FREE_HOME_CENTER":
                lines.append(
                    f"  !! {payload['power']} owed {payload.get('requiredCount')} build(s) but "
                    "every home supply center is occupied"
                )
            for warning in payload.get("warnings", []):
                lines.append(f"  !! {warning}")
        elif frame_type == "DEGRADED_EVENT":
            if payload.get("fallback") == "SALVAGE":
                orders_text = "; ".join(_format_order(order) for order in payload.get("orders", []))
                lines.append(
                    f"  !! {payload['power']} salvaged orders ({payload.get('stage', '')}): "
                    f"{orders_text}"
                )
                for rejected in payload.get("rejected", []):
                    lines.append(
                        f"    rejected: {_format_order(rejected.get('order', {}))} \u2014 "
                        f"{rejected.get('reason', '')}"
                    )
            else:
                lines.append(
                    f"  !! {payload['power']} degraded ({payload['reason']}), "
                    f"fallback={payload['fallback']}: {payload.get('detail', '')}"
                )
        elif frame_type == "RESOLUTION":
            lines.append("-- Adjudication result --")
            outcomes = payload if isinstance(payload, list) else []
            lines.extend(f"  {_resolved_line(outcome)}" for outcome in outcomes)
            lines.append("")
        elif frame_type == "NARRATION":
            lines.append(f"  [narrator] {payload.get('overview', '')}")
            for entry in payload.get("countries", []):
                lines.append(f"    {entry.get('power', '')}: {entry.get('note', '')}")
            for opportunity in payload.get("opportunities", []):
                lines.append(f"    watch: {opportunity}")
            if payload.get("summary"):
                lines.append(f"    summary: {payload['summary']}")
        elif frame_type == "DIARY_ENTRY":
            lines.append(f"  [{payload['power']} diary] {payload.get('summary', '')}")
            lines.append(f"    plan: {payload.get('plan', '')}")
        elif frame_type == "ELIMINATION":
            lines.append(f"  !! ELIMINATED: {', '.join(payload.get('powers', []))}")
        elif frame_type == "GAME_END":
            standings_text = ", ".join(
                f"{entry['power']}={entry['supplyCenters']}"
                for entry in payload.get("standings", [])
            )
            lines.append(
                f"-- GAME END ({payload.get('reason', '')}): winner(s) "
                f"{', '.join(payload.get('winners', []))} -- final standings: {standings_text}"
            )
        elif frame_type == "GAME_ABORTED":
            lines.append(
                f"-- GAME ABORTED ({payload.get('reason', '')}): {payload.get('power', '')} "
                f"immobilized for {payload.get('consecutiveSeasons', '')} season(s), "
                f"last {payload.get('season', '')}"
            )
        elif frame_type == "ABORTED":
            lines.append(f"-- GAME ABORTED: {payload.get('reason', '')}")
        elif frame_type == "BUDGET_STOPPED":
            lines.append(
                f"-- BUDGET STOPPED (${payload.get('totalSpendUsd', '')} of "
                f"${payload.get('maxSpendUsd', '')})"
            )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", default="dev")
    parser.add_argument("--region", default="eu-central-1")
    parser.add_argument("--game-id", required=True)
    args = parser.parse_args()

    frames_table_name = _physical_resource_id(
        f"AiDiplomacy-Data-{args.stage}", "Frames", "AWS::DynamoDB::Table", args.region
    )
    frames = fetch_frames(frames_table_name, args.game_id, args.region)
    print(build_report(frames))


if __name__ == "__main__":
    main()
