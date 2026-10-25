"""Write the `stats` block and terminal status for games that have stopped.

Stats are computed from the game's replay frames at write-time so the Games
table stays the single source of truth for listing and filtering:

- ``frameCount`` — total number of replay frames;
- ``turnCount`` — number of distinct phases that had negotiation activity (a
  ``MESSAGE``, ``NEGOTIATION_READY`` or ``NEGOTIATION_PASS`` frame); negotiation frames carry the
  season's movement phase, not a phase name of their own;
- ``endReason`` — the GAME_END reason (SOLO_VICTORY, LAST_POWER_STANDING,
  TURN_LIMIT) when the game ended naturally, otherwise the terminal status
  (BUDGET_STOPPED, ABORTED, FAILED, HUNG), or ``IMMOBILIZED_POWER`` for an automatic abort;
- ``winners`` — the GAME_END winners (absent for non-GAME_END endings);
- ``endedAt`` — the timestamp of the game's final frame.

Terminal paths that finalize a game directly (budget stop, manual abort) call
``finalize_game``; natural completion and failures are finalized lazily on the
read path (``api.step_functions.reconcile_status``), which is the existing
write-back location for status. ``finalize_game`` is idempotent: it writes
stats only once and never clobbers an existing stats block.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError


def _pk_condition(game_id: str) -> Any:
    return Key("PK").eq(f"GAME#{game_id}")


def _scan_frames(game_id: str) -> Iterator[dict[str, Any]]:
    """Yield all of the game's replay frames (paginated)."""
    table = boto3.resource("dynamodb").Table(os.environ["FRAMES_TABLE_NAME"])
    response = table.query(KeyConditionExpression=_pk_condition(game_id))
    while True:
        yield from response.get("Items", [])
        if "LastEvaluatedKey" not in response:
            return
        response = table.query(
            KeyConditionExpression=_pk_condition(game_id),
            ExclusiveStartKey=response["LastEvaluatedKey"],
        )


def compute_stats(game_id: str, *, end_reason: str) -> dict[str, Any]:
    """Compute the stats block from the game's frames.

    Returns an empty dict when the game has no frames (nothing to summarize;
    the caller should not write a stats block in that case).
    """
    frame_count = 0
    negotiations: set[str] = set()
    last_timestamp: str | None = None
    game_end: dict[str, Any] | None = None
    for frame in _scan_frames(game_id):
        frame_count += 1
        phase = frame.get("phase")
        if isinstance(phase, str) and frame.get("type") in (
            "MESSAGE",
            "NEGOTIATION_READY",
            "NEGOTIATION_PASS",
        ):
            negotiations.add(phase)
        timestamp = frame.get("timestamp")
        if isinstance(timestamp, str) and (last_timestamp is None or timestamp > last_timestamp):
            last_timestamp = timestamp
        if frame.get("type") == "GAME_END":
            game_end = frame
    if frame_count == 0:
        return {}
    stats: dict[str, Any] = {
        "frameCount": frame_count,
        "turnCount": len(negotiations),
        "endReason": end_reason,
        "endedAt": last_timestamp,
    }
    if game_end is not None:
        payload = game_end.get("payload") or {}
        # a natural GAME_END carries its own reason (SOLO_VICTORY/LAST_POWER_STANDING/TURN_LIMIT);
        # that's more informative than the terminal status (COMPLETED) passed in by the caller.
        if isinstance(payload.get("reason"), str) and payload["reason"]:
            stats["endReason"] = payload["reason"]
        if isinstance(payload.get("winners"), list) and payload["winners"]:
            stats["winners"] = list(payload["winners"])
    return stats


def finalize_game(game_id: str, status: str, *, end_reason: str | None = None) -> None:
    """Write the terminal status and stats block to the game's META item.

    ``end_reason`` overrides the stats ``endReason`` (default: the status), e.g. an automatic
    abort records ``IMMOBILIZED_POWER`` while the status stays ``ABORTED``.

    A no-op when the game has no frames or when stats were already written
    (re-finalization must never clobber an existing stats block).
    """
    games_table = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    if games_table.get_item(Key={"PK": f"GAME#{game_id}", "SK": "META"}) is None:
        return
    stats = compute_stats(game_id, end_reason=end_reason or status)
    if not stats:
        return
    try:
        games_table.update_item(
            Key={"PK": f"GAME#{game_id}", "SK": "META"},
            UpdateExpression="SET #status = :status, stats = :stats",
            ConditionExpression="attribute_not_exists(stats)",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":status": status, ":stats": stats},
        )
    except ClientError as error:
        # a concurrent finalize_game call already wrote stats first; that write wins.
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise


def latest_activity_iso(game_id: str) -> str | None:
    """Return the most recent frame ``timestamp`` for a game, or its ``createdAt``.

    Used by hung detection (``api.step_functions``) to know how recently a still-running
    game produced output. Falls back to the game's ``createdAt`` when it has no frames yet,
    and to ``None`` when neither is available (callers treat ``None`` as "not stalled").
    """
    games_table = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    meta = games_table.get_item(Key={"PK": f"GAME#{game_id}", "SK": "META"}).get("Item")
    latest: str | None = None
    if meta and isinstance(meta.get("createdAt"), str):
        latest = meta["createdAt"]
    for frame in _scan_frames(game_id):
        timestamp = frame.get("timestamp")
        if isinstance(timestamp, str) and (latest is None or timestamp > latest):
            latest = timestamp
    return latest
