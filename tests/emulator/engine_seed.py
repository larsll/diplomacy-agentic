"""Engine Lambda handler for emulator games that start from a scripted board.

Deployed in place of the engine's own handler when a scenario sets ``startingBoard``. Every action
is the real engine's; only ``initialize`` returns the scenario's board (shipped next to this module
as ``emulator_start_board.json``) instead of the standard 1901 position, so a short game can reach a
solo victory or an elimination that a real game needs years to reach.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from engine.adjudicator import lambda_handler as engine_handler

_BOARD: dict[str, Any] = json.loads(
    Path(__file__).with_name("emulator_start_board.json").read_text()
)


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    if event.get("action") == "initialize":
        return _BOARD
    return engine_handler(event, context)
