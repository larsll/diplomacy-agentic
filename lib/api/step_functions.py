"""Shared helpers for mapping a game ID to its Step Functions execution and status.

The game state machine's execution name is always the game ID (set by `create_game.py`), so the
execution ARN can be reconstructed deterministically without persisting it.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from botocore.exceptions import ClientError

from orchestration.game_finalizer import finalize_game, latest_activity_iso

# A stored `HUNG` is reconciled too: older deployments persisted it although the execution kept
# running.
_RECONCILED_STATUSES = frozenset({"RUNNING", "HUNG"})
# The game is stored before its execution is started; a reader must not fail it in between.
_MISSING_EXECUTION_GRACE_SECONDS = 120
_TERMINAL_STATUS_MAP = {
    "SUCCEEDED": "COMPLETED",
    "FAILED": "FAILED",
    "TIMED_OUT": "FAILED",
    "ABORTED": "ABORTED",
}


def execution_arn(state_machine_arn: str, game_id: str) -> str:
    """Build a Step Functions execution ARN from the state machine ARN and the game ID."""
    _, _, service, region, account, resource = state_machine_arn.split(":", 5)
    _, state_machine_name = resource.split(":", 1)
    return f"arn:aws:{service}:{region}:{account}:execution:{state_machine_name}:{game_id}"


def reconcile_status(
    stepfunctions: Any,
    state_machine_arn: str,
    game_id: str,
    stored_status: str,
    *,
    created_at: str | None = None,
    on_terminal: Any = None,
) -> str:
    """Return the up-to-date status for a game whose stored status is still `RUNNING`.

    The state machine never writes back to the Games table when it finishes on its own, so a
    `RUNNING` game must be reconciled against its actual Step Functions execution status on read.
    A `HUNG` record written by an older deployment is reconciled the same way.

    `HUNG` is only ever returned, never persisted: the execution is still in flight and may yet
    produce frames, so the next read re-evaluates it. A game whose execution does not exist
    (`create_game` failed to start it) is `FAILED`, unless it is young enough that
    `create_game` may not have started it yet.

    ``on_terminal(game_id, status)`` is invoked when a stored `RUNNING` game maps to a terminal
    status (e.g. the execution reports FAILED/SUCCEEDED but no status was written back). It is
    optional so this helper stays usable (and testable) without the DynamoDB write path.
    """
    if stored_status not in _RECONCILED_STATUSES:
        return stored_status
    try:
        execution = stepfunctions.describe_execution(
            executionArn=execution_arn(state_machine_arn, game_id)
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ExecutionDoesNotExist":
            raise
        if _started_recently(created_at):
            return "RUNNING"
        mapped = "FAILED"
    else:
        mapped = _TERMINAL_STATUS_MAP.get(execution["status"], "RUNNING")
    if mapped != "RUNNING":
        if on_terminal is not None:
            on_terminal(game_id, mapped)
        return mapped
    return "HUNG" if _is_stalled(game_id) else "RUNNING"


def reconcile_game(
    table: Any, stepfunctions: Any, state_machine_arn: str, item: Mapping[str, Any]
) -> str:
    """Reconcile one META item against its execution and persist a terminal status.

    The write-back is conditional on the status that was read: a budget stop, abort or other
    terminal write that landed in between wins, and its status is returned instead.
    """
    game_id = str(item["PK"]).removeprefix("GAME#")
    stored = str(item["status"])
    finalized = False

    def finalize(gid: str, mapped: str) -> None:
        nonlocal finalized
        finalized = finalize_game(gid, mapped)

    status = reconcile_status(
        stepfunctions,
        state_machine_arn,
        game_id,
        stored,
        created_at=item.get("createdAt"),
        on_terminal=finalize,
    )
    if status in (stored, "RUNNING", "HUNG") or finalized:
        return status
    # finalize_game writes status and stats together; this covers a game with no frames yet.
    try:
        table.update_item(
            Key={"PK": item["PK"], "SK": "META"},
            UpdateExpression="SET #status = :status",
            ConditionExpression="#status = :stored",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":status": status, ":stored": stored},
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        current = table.get_item(Key={"PK": item["PK"], "SK": "META"}, ConsistentRead=True)
        return str(current.get("Item", {}).get("status", status))
    return status


def stop_execution(stepfunctions: Any, state_machine_arn: str, game_id: str, *, cause: str) -> None:
    """Stop the game's execution; one that is already stopped or never existed is fine."""
    try:
        stepfunctions.stop_execution(
            executionArn=execution_arn(state_machine_arn, game_id), cause=cause
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ExecutionDoesNotExist":
            raise


def _started_recently(created_at: str | None) -> bool:
    """Return True while `create_game` may still be about to start the execution."""
    if created_at is None:
        return False
    try:
        created = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    return datetime.now(UTC) - created < timedelta(seconds=_MISSING_EXECUTION_GRACE_SECONDS)


def _is_stalled(game_id: str) -> bool:
    """Return True if a still-running game has produced no frames for ``HUNG_AFTER_SECONDS``.

    Reads the most recent frame's timestamp (falling back to the game's ``createdAt``) and
    compares it to now. The threshold is configurable via the ``HUNG_AFTER_SECONDS`` env var
    (default 3600s). Any failure to determine last activity is treated as "not stalled" so a
    transient read error never marks a healthy game as hung.
    """
    try:
        threshold = int(os.environ.get("HUNG_AFTER_SECONDS", "3600"))
        last_activity = latest_activity_iso(game_id)
        if last_activity is None:
            return False
        last_dt = datetime.fromisoformat(last_activity.replace("Z", "+00:00"))
        return datetime.now(UTC) - last_dt > timedelta(seconds=threshold)
    except (ValueError, KeyError):  # threshold unparseable, env/table missing, bad timestamp
        return False
