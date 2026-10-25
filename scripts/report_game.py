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


def fetch_frames(frames_table_name: str, game_id: str) -> list[dict[str, Any]]:
    """Fetch a game's frames in phase order (DynamoDB sort key order)."""
    table = boto3.resource("dynamodb").Table(frames_table_name)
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
    order_type = order["type"]
    location = order["location"]
    if order_type == "HOLD":
        return f"{location} Hold"
    if order_type == "MOVE":
        return f"{location} -> {order['destination']}"
    if order_type == "CONVOY_MOVE":
        return f"{location} -> {order['destination']} (via convoy)"
    if order_type == "SUPPORT":
        return f"{location} Support {order.get('source')} -> {order.get('destination')}"
    if order_type == "CONVOY_TRANSPORT":
        return f"{location} Convoy {order.get('source')} -> {order.get('destination')}"
    if order_type == "BUILD":
        return f"{location} BUILD {_UNIT_LABEL.get(order['unitType'], order['unitType'])}"
    return f"{location} {order_type}"


def _format_units(units: Sequence[Mapping[str, str]]) -> list[str]:
    by_power: dict[str, list[str]] = {}
    for unit in units:
        label = f"{_UNIT_LABEL.get(unit['type'], unit['type'])} {unit['location']}"
        by_power.setdefault(unit["power"], []).append(label)
    return [f"  {power}: {', '.join(labels)}" for power, labels in sorted(by_power.items())]


def _order_outcome(
    power: str,
    order: Mapping[str, Any],
    prev_units: set[tuple[str, str, str]],
    new_units: set[tuple[str, str, str]],
    dislodged: Mapping[tuple[str, str], Mapping[str, Any]],
) -> str:
    location = order["location"]
    if order["type"] == "BUILD":
        unit_type = order["unitType"]
        label = _UNIT_LABEL.get(unit_type, unit_type)
        if (power, unit_type, location) in new_units or (
            power,
            unit_type,
            f"{location} Coast",
        ) in new_units:
            result = "succeeded"
        else:
            result = "failed, no unit built"
        return f"{power}: {label} {location} BUILD ({result})"

    unit_type = next((t for (p, t, loc) in prev_units if p == power and loc == location), None)
    if unit_type is None:
        return f"{power}: {_format_order(order)} (no unit found at {location}, skipped)"

    label = _UNIT_LABEL.get(unit_type, unit_type)

    if order["type"] == "DISBAND":
        still_present = (power, unit_type, location) in new_units
        result = "failed, unit still on board" if still_present else "succeeded"
        return f"{power}: {label} {location} DISBAND ({result})"

    if order["type"] == "RETREAT":
        destination = order["destination"]
        if (power, unit_type, destination) in new_units or (
            power,
            unit_type,
            f"{destination} Coast",
        ) in new_units:
            result = "succeeded"
        else:
            result = "failed, unit destroyed (retreat contested)"
        return f"{power}: {label} {location} -> {destination} RETREAT ({result})"

    detail = dislodged.get((power, location))
    if order["type"] in ("MOVE", "CONVOY_MOVE"):
        destination = order["destination"]
        # Single-coast fleet destinations are serialized back as "<Territory> Coast".
        if (power, unit_type, destination) in new_units or (
            power,
            unit_type,
            f"{destination} Coast",
        ) in new_units:
            result = "succeeded"
        elif detail is not None:
            options = detail["retreatOptions"]
            retreat_text = ", ".join(options) if options else "none - must disband"
            result = f"DISLODGED (retreat to: {retreat_text})"
        else:
            result = f"bounced, holds at {location}"
        return f"{power}: {label} {location} -> {destination} ({result})"

    if detail is not None:
        options = detail["retreatOptions"]
        retreat_text = ", ".join(options) if options else "none - must disband"
        result = f"DISLODGED (retreat to: {retreat_text})"
    else:
        result = "held"
    return f"{power}: {label} {_format_order(order)} ({result})"


def build_report(frames: Sequence[Mapping[str, Any]]) -> str:
    """Render frames (in phase order) as a step-by-step text report."""
    lines: list[str] = []
    prev_board: Mapping[str, Any] | None = None
    pending_orders: dict[str, list[Mapping[str, Any]]] = {}

    def flush_outcome(new_board: Mapping[str, Any]) -> None:
        if prev_board is None or not pending_orders:
            return
        prev_units = {(u["power"], u["type"], u["location"]) for u in prev_board["units"]}
        # RETREAT/DISBAND orders target a dislodged unit's location, which was removed
        # from prev_board["units"] and only recorded in its "dislodged" list.
        prev_units |= {
            (d["power"], d["type"], d["location"]) for d in prev_board.get("dislodged", [])
        }
        new_units = {(u["power"], u["type"], u["location"]) for u in new_board["units"]}
        dislodged = {(d["power"], d["location"]): d for d in new_board.get("dislodged", [])}
        lines.append("-- Adjudication result --")
        for power in sorted(pending_orders):
            for order in pending_orders[power]:
                lines.append(f"  {_order_outcome(power, order, prev_units, new_units, dislodged)}")
        lines.append("")

    for frame in frames:
        frame_type = frame["type"]
        payload = frame["payload"]
        if frame_type == "BOARD_STATE":
            flush_outcome(payload)
            pending_orders = {}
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
            prev_board = payload
        elif frame_type == "MESSAGE":
            lines.append(f"  [{payload['from']} -> {payload['to']}] {payload['body']}")
        elif frame_type == "NEGOTIATION_READY":
            lines.append(f"  [{payload['power']} ready via {payload['via']}]")
        elif frame_type == "NEGOTIATION_PASS":
            lines.append(f"  [{payload['power']} passed: no message, not ready]")
        elif frame_type == "ORDER_SUBMITTED":
            pending_orders[payload["power"]] = payload["orders"]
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
                pending_orders[payload["power"]] = payload.get("orders", [])
                orders_text = "; ".join(_format_order(order) for order in payload.get("orders", []))
                lines.append(
                    f"  !! {payload['power']} salvaged orders ({payload.get('stage', '')}): "
                    f"{orders_text}"
                )
                for rejected in payload.get("rejected", []):
                    lines.append(
                        f"    rejected: {_format_order(rejected['order'])} \u2014 "
                        f"{rejected['reason']}"
                    )
            else:
                lines.append(
                    f"  !! {payload['power']} degraded ({payload['reason']}), "
                    f"fallback={payload['fallback']}: {payload.get('detail', '')}"
                )
        elif frame_type == "RESOLUTION":
            lines.append("-- Orders finalized, adjudicating --")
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
        elif frame_type == "BUDGET_STOPPED":
            lines.append(
                f"-- BUDGET STOPPED (${payload.get('totalSpendUsd', '')} of "
                f"${payload.get('maxSpendUsd', '')})"
            )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", default="dev", choices=["dev", "demo"])
    parser.add_argument("--region", default="eu-central-1")
    parser.add_argument("--game-id", required=True)
    args = parser.parse_args()

    frames_table_name = _physical_resource_id(
        f"AiDiplomacy-Data-{args.stage}", "Frames", "AWS::DynamoDB::Table", args.region
    )
    frames = fetch_frames(frames_table_name, args.game_id)
    print(build_report(frames))


if __name__ == "__main__":
    main()
