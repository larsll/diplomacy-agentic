"""Shared helpers for mapping a game ID to its Step Functions execution and status.

The game state machine's execution name is always the game ID (set by `create_game.py`), so the
execution ARN can be reconstructed deterministically without persisting it.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any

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
    on_terminal: Any = None,
    on_hung: Any = None,
) -> str:
    """Return the up-to-date status for a game whose stored status is still `RUNNING`.

    The state machine never writes back to the Games table when it finishes on its own, so a
    `RUNNING` game must be reconciled against its actual Step Functions execution status on read.

    Optional read-time side effects (both take ``(game_id, status)`` / ``(game_id)``):
    - ``on_terminal(game_id, status)`` — invoked when a `RUNNING` game maps to a terminal status
      (e.g. a crash where the execution reports FAILED/SUCCEEDED but no status was written back).
    - ``on_hung(game_id)`` — invoked when the execution is still in flight but no frames have
      arrived for long enough to consider the game hung (see ``_is_stalled``).

    Both callbacks are optional so this helper stays usable (and testable) without the DynamoDB
    write path.
    """
    if stored_status != "RUNNING":
        return stored_status
    execution = stepfunctions.describe_execution(
        executionArn=execution_arn(state_machine_arn, game_id)
    )
    mapped = _TERMINAL_STATUS_MAP.get(execution["status"], stored_status)
    if mapped != "RUNNING":
        if on_terminal is not None:
            on_terminal(game_id, mapped)
        return mapped
    if on_hung is not None and _is_stalled(game_id):
        on_hung(game_id)
        return "HUNG"
    return "RUNNING"


def _is_stalled(game_id: str) -> bool:
    """Return True if a still-running game has produced no frames for ``HUNG_AFTER_SECONDS``.

    Reads the most recent frame's timestamp (falling back to the game's ``createdAt``) and
    compares it to now. The threshold is configurable via the ``HUNG_AFTER_SECONDS`` env var
    (default 3600s). Any failure to determine last activity is treated as "not stalled" so a
    transient read error never marks a healthy game as hung.
    """
    from orchestration.game_finalizer import latest_activity_iso

    try:
        threshold = int(os.environ.get("HUNG_AFTER_SECONDS", "3600"))
        last_activity = latest_activity_iso(game_id)
        if last_activity is None:
            return False
        last_dt = datetime.fromisoformat(last_activity.replace("Z", "+00:00"))
        return datetime.now(UTC) - last_dt > timedelta(seconds=threshold)
    except (ValueError, KeyError):  # threshold unparseable, env/table missing, bad timestamp
        return False
