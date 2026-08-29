"""Invoke an AgentCore Harness and collect its structured tool-use response."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError, ReadTimeoutError

from agents.adapter_types import (
    AgentMalformedOutputError,
    AgentTimeoutError,
    BedrockThrottlingError,
)

_MODEL_CATALOG_PATH = Path(__file__).parent.parent / "config" / "model-catalog.json"


@lru_cache(maxsize=1)
def _model_catalog_by_id() -> Mapping[str, Mapping[str, Any]]:
    catalog = json.loads(_MODEL_CATALOG_PATH.read_text(encoding="utf-8"))
    return {entry["modelId"]: entry for entry in catalog}


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run one Harness turn with private per-game, per-power memory identity."""
    invoke_kwargs: dict[str, Any] = {
        "harnessArn": event["harnessArn"],
        "runtimeSessionId": _agentcore_session_id(event["gameId"]),
        "actorId": _agentcore_actor_id(event["gameId"], event["power"]),
        "messages": [
            {
                "role": "user",
                "content": [{"text": _render_turn_context(event)}],
            }
        ],
    }
    model_id = event.get("modelId")
    if model_id:
        bedrock_model_config: dict[str, Any] = {"modelId": model_id}
        # Additional inference fields (e.g. Claude's "thinking") vary per model family; look them
        # up from the catalog rather than hardcoding one model's fields for every model.
        catalog_entry = _model_catalog_by_id().get(model_id, {})
        additional_model_request_fields = catalog_entry.get("additionalModelRequestFields") or {}
        if additional_model_request_fields:
            bedrock_model_config["additionalParams"] = {
                "additionalModelRequestFields": additional_model_request_fields,
            }
        invoke_kwargs["model"] = {"bedrockModelConfig": bedrock_model_config}
    try:
        response = boto3.client("bedrock-agentcore").invoke_harness(**invoke_kwargs)
    except ReadTimeoutError as error:
        raise AgentTimeoutError("AgentCore Harness invocation timed out") from error
    except ClientError as error:
        error_code = error.response["Error"]["Code"]
        if error_code in {"ThrottlingException", "TooManyRequestsException"}:
            raise BedrockThrottlingError("AgentCore Harness invocation was throttled") from error
        if error_code in {"ModelTimeoutException", "TimeoutException"}:
            raise AgentTimeoutError("AgentCore Harness invocation timed out") from error
        raise

    try:
        tool_calls = _collect_tool_calls(response["stream"])
    except (KeyError, TypeError, ValueError) as error:
        raise AgentMalformedOutputError(
            f"Harness returned malformed tool use: {error!r}"
        ) from error
    if not tool_calls:
        raise AgentMalformedOutputError("Harness returned no tool use")
    submit_orders = next((call for call in tool_calls if call["name"] == "submit_orders"), None)
    diary_entry = next((call for call in tool_calls if call["name"] == "diary_entry"), None)
    narrate = next((call for call in tool_calls if call["name"] == "narrate"), None)
    result: dict[str, Any] = {"toolCalls": tool_calls}
    if submit_orders is not None:
        result["submitOrders"] = submit_orders
    if diary_entry is not None:
        result["diaryEntry"] = diary_entry
    if narrate is not None:
        result["narration"] = narrate
    return result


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
    if event.get("phase") == "orders":
        return _render_orders_context(event)
    if event.get("phase") == "retreats":
        return _render_retreats_context(event)
    if event.get("phase") == "builds":
        return _render_builds_context(event)
    if event.get("phase") == "diary":
        return _render_diary_context(event)
    if event.get("phase") == "narrate":
        return _render_narrate_context(event)
    round_number = int(event.get("round", 1))
    inbox = event.get("inbox", [])
    notice = "Negotiation is open; no orders have been executed."
    if round_number > 1:
        notice = (
            "Other powers are still negotiating. Any orders submitted earlier have not been "
            "executed. Continue negotiating using the received messages below."
        )
    messages = "\n".join(
        f"{message['from']} -> {message['to']}: {message['body']}" for message in inbox
    )
    if not messages:
        messages = "(none)"
    return (
        f"Negotiation round {round_number}. {notice}\n"
        "Use send_message for private or public press. Call end_negotiation once you have "
        "nothing more to say this round - it only signals readiness and does not submit any "
        "orders. submit_orders is for the separate orders phase later; calling it now will not "
        "record or execute your orders, so you must still call submit_orders again once the "
        "orders phase begins.\n\n"
        f"Received messages:\n{messages}\n\n"
        "Current authoritative game state:\n" + json.dumps(event["gameState"], sort_keys=True)
    )


def _render_orders_context(event: Mapping[str, Any]) -> str:
    notice = (
        "Negotiation has ended. You must call submit_orders now with one order for every unit "
        "you control - calling end_negotiation or submit_orders during negotiation did not "
        "submit anything, this is a new, required call."
    )
    retry_reason = event.get("retryReason")
    if retry_reason:
        notice = (
            f"Your previous submission was rejected: {retry_reason} Call submit_orders again "
            "with a corrected, fully legal order set for every unit you control."
        )
    return f"{notice}\n\nCurrent authoritative game state:\n" + json.dumps(
        event["gameState"], sort_keys=True
    )


def _render_retreats_context(event: Mapping[str, Any]) -> str:
    notice = (
        "One or more of your units was dislodged. Call submit_orders now with exactly one "
        "RETREAT (with 'destination') or DISBAND order for each dislodged unit."
    )
    retry_reason = event.get("retryReason")
    if retry_reason:
        notice = (
            f"Your previous submission was rejected: {retry_reason} Call submit_orders again "
            "with a corrected, fully legal retreat order for every dislodged unit you control."
        )
    return f"{notice}\n\nCurrent authoritative game state:\n" + json.dumps(
        event["gameState"], sort_keys=True
    )


def _describe_build_location(location: Mapping[str, Any]) -> str:
    territory = location["territory"]
    fleet_coasts = location.get("fleet")
    if not fleet_coasts:
        return f"{territory} (ARMY only, location='{territory}')"
    if len(fleet_coasts) == 1:
        return f"{territory} (ARMY at location='{territory}' or FLEET at location='{fleet_coasts[0]}')"
    coasts = ", ".join(f"'{coast}'" for coast in fleet_coasts)
    return f"{territory} (ARMY at location='{territory}' or FLEET at one of: {coasts})"


def _render_builds_context(event: Mapping[str, Any]) -> str:
    required_count = event.get("requiredCount")
    if required_count is not None and int(required_count) > 0:
        available_locations = event.get("availableBuildLocations") or []
        if available_locations:
            locations_text = "; ".join(
                _describe_build_location(location) for location in available_locations
            )
            location_notice = (
                f"You can build at the following unoccupied home supply center(s): "
                f"{locations_text}. Any other location is illegal for a build this phase."
            )
        else:
            location_notice = (
                "All of your home supply centers are currently occupied, so you cannot "
                "build this phase."
            )
        notice = (
            f"It is your winter adjustment phase. You may BUILD up to {required_count} new "
            f"unit(s). {location_notice} Call submit_orders with your BUILD orders (each needs "
            "'unitType' and 'location'), or an empty order list to forfeit some or all of "
            "your builds."
        )
    elif required_count is not None and int(required_count) < 0:
        notice = (
            f"It is your winter adjustment phase. You must DISBAND {abs(int(required_count))} "
            "unit(s). Call submit_orders with that many DISBAND orders (each needs 'location')."
        )
    else:
        notice = (
            "It is your winter adjustment phase. Call submit_orders now with BUILD (with "
            "'unitType' and 'location') or DISBAND orders for the required number of units."
        )
    retry_reason = event.get("retryReason")
    if retry_reason and event.get("retryErrorType") == "ConfirmBuildForfeiture":
        notice = retry_reason
    elif retry_reason:
        notice = (
            f"Your previous submission was rejected: {retry_reason} Call submit_orders again "
            "with a corrected, fully legal set of build/disband orders."
        )
    return f"{notice}\n\nCurrent authoritative game state:\n" + json.dumps(
        event["gameState"], sort_keys=True
    )


def _render_diary_context(event: Mapping[str, Any]) -> str:
    return (
        "The movement phase has resolved. Before the next round of negotiation begins, call "
        "diary_entry to privately record what happened and your plan for next steps. This is "
        "never seen by other powers.\n\n"
        "Resolved game state:\n" + json.dumps(event["gameState"], sort_keys=True)
    )


def _render_narrate_context(event: Mapping[str, Any]) -> str:
    previous_summary = event.get("previousSummary") or "(the game has just begun)"
    return (
        "A phase has just resolved. Call narrate with a short (2-4 sentence) news-bulletin "
        "summary of what happened this phase, written for a general audience watching the game "
        "unfold, and an updated running summary of the whole game so far that incorporates this "
        "phase's events.\n\n"
        f"Previous summary of the game so far:\n{previous_summary}\n\n"
        "This phase's resolution:\n" + json.dumps(event["resolution"], sort_keys=True) + "\n\n"
        "Current board state:\n" + json.dumps(event["gameState"], sort_keys=True)
    )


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
        {
            "id": tool_call["id"],
            "name": tool_call["name"],
            # No-argument tools (e.g. end_negotiation) never receive a contentBlockDelta,
            # leaving input as "" - treat that as an empty object rather than a parse error.
            "input": json.loads(tool_call["input"] or "{}"),
        }
        for _, tool_call in sorted(tool_calls.items())
    ]
