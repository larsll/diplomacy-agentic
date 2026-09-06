"""Shared helpers for mapping a game ID to its Step Functions execution and status.

The game state machine's execution name is always the game ID (set by `create_game.py`), so the
execution ARN can be reconstructed deterministically without persisting it.
"""

from __future__ import annotations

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
    stepfunctions: Any, state_machine_arn: str, game_id: str, stored_status: str
) -> str:
    """Return the up-to-date status for a game whose stored status is still `RUNNING`.

    The state machine never writes back to the Games table when it finishes on its own (only
    `abort_game.py` does, for manual aborts), so a `RUNNING` game must be reconciled against its
    actual Step Functions execution status on read.
    """
    if stored_status != "RUNNING":
        return stored_status
    execution = stepfunctions.describe_execution(
        executionArn=execution_arn(state_machine_arn, game_id)
    )
    return _TERMINAL_STATUS_MAP.get(execution["status"], stored_status)
