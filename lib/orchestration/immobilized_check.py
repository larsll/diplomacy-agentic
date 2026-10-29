"""Abort a game when a power produced no valid response for consecutive seasons.

Run at the end of every Spring and Fall season (after the diary), the check reads the frames
written since the previous check, so the Winter builds and diary frames fall into the following
Spring window. A power is *immobilized* in that season when it had at least one agent invocation
(negotiation, orders, retreats, builds or diary) and every one of them degraded. Invocations that
ran no model (a blocked build) and salvaged order sheets count as responses, not failures.

``timing.maxImmobilizedSeasons`` consecutive immobilized seasons abort the game; ``0`` disables
the check. The cursor and per-power streaks live on the game's META item (``immobility``).
"""

from __future__ import annotations

import os
import re
from collections import defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from orchestration.frame_writer import write_frame
from orchestration.game_finalizer import finalize_game

DEFAULT_MAX_IMMOBILIZED_SEASONS = 1
END_REASON = "IMMOBILIZED_POWER"
_RESPONSE_FRAME_TYPES = {
    "MESSAGE",
    "ORDER_SUBMITTED",
    "DIARY_ENTRY",
    "NEGOTIATION_READY",
    "NEGOTIATION_PASS",
}
_SEASON = re.compile(r"^(\d+)-(SPRING|FALL|WINTER)")


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, bool]:
    """Abort the game if a power has been immobilized for too many consecutive seasons."""
    game_id = event["gameId"]
    games = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    key = {"PK": f"GAME#{game_id}", "SK": "META"}
    item = games.get_item(Key=key, ConsistentRead=True).get("Item")
    if item is None:
        raise ValueError(f"Game {game_id} not found.")
    limit = int(
        item.get("resolvedConfig", {})
        .get("timing", {})
        .get("maxImmobilizedSeasons", DEFAULT_MAX_IMMOBILIZED_SEASONS)
    )
    if limit <= 0:
        return {"aborted": False}

    previous = item.get("immobility") or {}
    cursor = int(previous.get("cursor", 0))
    streaks = {power: int(count) for power, count in (previous.get("streaks") or {}).items()}
    sequence = games.get_item(Key={"PK": f"GAME#{game_id}", "SK": "SEQ"}, ConsistentRead=True)
    end_sequence = int(sequence.get("Item", {}).get("nextFrameSequence", cursor))

    outcomes = _season_outcomes(game_id, cursor, set(item["resolvedConfig"]["powers"]))
    failures: dict[str, list[dict[str, Any]]] = {}
    for power, outcome in outcomes.items():
        if outcome["responses"] or not outcome["failures"]:
            streaks[power] = 0
            continue
        streaks[power] = streaks.get(power, 0) + 1
        failures[power] = outcome["failures"]

    tripped = sorted(power for power in failures if streaks[power] >= limit)
    if tripped:
        power = tripped[0]
        return {"aborted": _abort(game_id, event, power, streaks[power], limit, failures[power])}

    games.update_item(
        Key=key,
        UpdateExpression="SET immobility = :immobility",
        ExpressionAttributeValues={":immobility": {"cursor": end_sequence, "streaks": streaks}},
    )
    return {"aborted": False}


def _season_outcomes(game_id: str, cursor: int, powers: set[str]) -> dict[str, dict[str, Any]]:
    outcomes: dict[str, dict[str, Any]] = defaultdict(lambda: {"responses": 0, "failures": []})
    for frame in _frames_after(game_id, cursor):
        payload = frame.get("payload")
        # RESOLUTION frames carry a list of order outcomes, not a dict.
        if not isinstance(payload, dict):
            continue
        frame_type = frame.get("type")
        power = payload.get("from") if frame_type == "MESSAGE" else payload.get("power")
        if power not in powers:
            continue
        if frame_type == "DEGRADED_EVENT":
            if payload.get("fallback") == "SALVAGE":
                outcomes[power]["responses"] += 1
            else:
                outcomes[power]["failures"].append(
                    {
                        "stage": payload.get("stage"),
                        "reason": payload.get("reason"),
                        "phase": frame.get("phase"),
                    }
                )
        elif frame_type in _RESPONSE_FRAME_TYPES and "blockedReason" not in payload:
            outcomes[power]["responses"] += 1
    return outcomes


def _frames_after(game_id: str, cursor: int) -> Iterator[dict[str, Any]]:
    table = boto3.resource("dynamodb").Table(os.environ["FRAMES_TABLE_NAME"])
    condition = Key("PK").eq(f"GAME#{game_id}") & Key("SK").gt(f"FRAME#{cursor:05d}")
    response = table.query(KeyConditionExpression=condition, ConsistentRead=True)
    while True:
        yield from response.get("Items", [])
        if "LastEvaluatedKey" not in response:
            return
        response = table.query(
            KeyConditionExpression=condition,
            ConsistentRead=True,
            ExclusiveStartKey=response["LastEvaluatedKey"],
        )


def _abort(
    game_id: str,
    event: dict[str, Any],
    power: str,
    seasons: int,
    limit: int,
    failures: list[dict[str, Any]],
) -> bool:
    games = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    try:
        games.update_item(
            Key={"PK": f"GAME#{game_id}", "SK": "META"},
            UpdateExpression="SET #status = :aborted",
            ConditionExpression="#status = :running",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":aborted": "ABORTED", ":running": "RUNNING"},
        )
    except ClientError as error:
        # A manual abort (or other terminal write) got there first.
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise

    first_phase = str(failures[0].get("phase") or event["phase"])
    match = _SEASON.match(first_phase) or _SEASON.match(str(event["phase"]))
    season = f"{match.group(1)}-{match.group(2)}" if match else None
    write_frame(
        game_id,
        {
            "type": "GAME_ABORTED",
            "phase": event["phase"],
            "timestamp": event.get("timestamp") or datetime.now(UTC).isoformat(),
            "payload": {
                "reason": END_REASON,
                "power": power,
                "season": season,
                "consecutiveSeasons": seasons,
                "maxImmobilizedSeasons": limit,
                "failures": [
                    {"stage": item["stage"], "reason": item["reason"]} for item in failures
                ],
            },
        },
    )
    finalize_game(game_id, "ABORTED", end_reason=END_REASON)
    return True
