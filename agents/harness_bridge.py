"""Invoke an AgentCore Harness and collect its structured tool-use response."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

import boto3


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run one Harness turn with private per-game, per-power memory identity."""
    response = boto3.client("bedrock-agentcore").invoke_harness(
        harnessArn=event["harnessArn"],
        runtimeSessionId=_agentcore_session_id(event["gameId"]),
        actorId=_agentcore_actor_id(event["gameId"], event["power"]),
        messages=[
            {
                "role": "user",
                "content": [{"text": _render_turn_context(event)}],
            }
        ],
    )
    return {"toolCalls": _collect_tool_calls(response["stream"])}


def _agentcore_session_id(game_id: str) -> str:
    base = _sanitize_agentcore_id(game_id)
    value = f"GAME-{base}-SESSION"
    return _ensure_min_length(value)


def _agentcore_actor_id(game_id: str, power: str) -> str:
    value = f"GAME-{_sanitize_agentcore_id(game_id)}-POWER-{_sanitize_agentcore_id(power)}"
    return _ensure_min_length(value)


def _ensure_min_length(value: str, minimum_length: int = 33) -> str:
    if len(value) >= minimum_length:
        return value
    return f"{value}-{('X' * (minimum_length - len(value)))}"


def _sanitize_agentcore_id(value: str) -> str:
    sanitized = "".join(ch if ch.isalnum() else "-" for ch in str(value))
    sanitized = sanitized.strip("-")
    return sanitized or "unknown"


def _render_turn_context(event: Mapping[str, Any]) -> str:
    return "Current authoritative game state:\n" + json.dumps(event["gameState"], sort_keys=True)


def _collect_tool_calls(stream: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    tool_calls: dict[int, dict[str, str]] = {}
    for event in stream:
        if "contentBlockStart" in event:
            block = event["contentBlockStart"]
            tool_use = block["start"].get("toolUse")
            if tool_use:
                tool_calls[block["contentBlockIndex"]] = {
                    "id": tool_use["toolUseId"],
                    "name": tool_use["name"],
                    "input": "",
                }
        if "contentBlockDelta" in event:
            block = event["contentBlockDelta"]
            tool_use = block["delta"].get("toolUse")
            if tool_use and block["contentBlockIndex"] in tool_calls:
                tool_calls[block["contentBlockIndex"]]["input"] += tool_use.get("input", "")
    return [
        {"id": tool_call["id"], "name": tool_call["name"], "input": json.loads(tool_call["input"])}
        for _, tool_call in sorted(tool_calls.items())
    ]
