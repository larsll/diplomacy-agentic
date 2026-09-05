"""Validate structured negotiation tool calls from one Harness turn."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from orchestration.frame_writer import write_frames

POWERS = {"AUSTRIA", "ENGLAND", "FRANCE", "GERMANY", "ITALY", "RUSSIA", "TURKEY"}
# Models sometimes address the whole table as "ALL" instead of the canonical "PUBLIC"
# recipient; treat it as an alias rather than rejecting an otherwise-valid broadcast.
_RECIPIENT_ALIASES = {"ALL": "PUBLIC"}


@dataclass
class ToolResult:
    """A Converse-style toolResult, one per toolUse block in the Harness's turn."""

    tool_use_id: str
    status: str  # "success" | "error"
    text: str


@dataclass
class NegotiationTurnResult:
    frames: list[dict[str, Any]]
    ready: bool
    tool_results: list[ToolResult]
    all_valid: bool


def evaluate_negotiation_turn(
    power: str,
    phase: str,
    timestamp: str,
    tool_calls: Sequence[Mapping[str, Any]],
    max_messages: int,
) -> NegotiationTurnResult:
    """Validate every tool call from one negotiation turn and build a toolResult for each.

    Every toolUse block from the turn must get a matching toolResult (Converse requires one
    per outstanding tool call), so invalid calls are reported per-call instead of raising - the
    caller feeds these back to the Harness for an in-session correction instead of failing the
    whole turn.
    """
    if power not in POWERS:
        raise ValueError(f"Unknown sending power: {power}")

    frames: list[dict[str, Any]] = []
    ready = False
    tool_results: list[ToolResult] = []
    sent_count = 0

    for tool_call in tool_calls:
        tool_use_id = tool_call["id"]
        tool_name = tool_call.get("name")
        # end_negotiation is the intended readiness signal; submit_orders is still accepted
        # here (models sometimes call it out of habit) but during negotiation it never
        # submits real orders, so treat it the same as end_negotiation.
        if tool_name in ("end_negotiation", "submit_orders"):
            ready = True
            frames.append(
                {
                    "type": "NEGOTIATION_READY",
                    "phase": phase,
                    "timestamp": timestamp,
                    "payload": {"power": power, "via": tool_name},
                }
            )
            tool_results.append(
                ToolResult(tool_use_id, "success", "Readiness noted for this round.")
            )
            continue
        if tool_name == "diary_entry":
            # Offered on every Harness turn; only meaningful during the dedicated diary phase.
            tool_results.append(
                ToolResult(tool_use_id, "success", "Not applicable during negotiation; ignored.")
            )
            continue
        if tool_name != "send_messages":
            tool_results.append(
                ToolResult(
                    tool_use_id,
                    "error",
                    f"Unknown tool '{tool_name}'. Valid tools this round: send_messages, "
                    "end_negotiation.",
                )
            )
            continue
        error = _validate_send_messages(power, tool_call.get("input"), max_messages - sent_count)
        if error:
            tool_results.append(ToolResult(tool_use_id, "error", error))
            continue
        messages = tool_call["input"]["messages"]
        sent_count += len(messages)
        for message in messages:
            frames.append(
                {
                    "type": "MESSAGE",
                    "phase": phase,
                    "timestamp": timestamp,
                    "payload": {"from": power, "to": message["to"], "body": message["body"]},
                }
            )
        tool_results.append(
            ToolResult(tool_use_id, "success", f"{len(messages)} message(s) delivered.")
        )

    all_valid = all(result.status == "success" for result in tool_results)
    return NegotiationTurnResult(
        frames=frames if all_valid else [],
        ready=ready if all_valid else False,
        tool_results=tool_results,
        all_valid=all_valid,
    )


def _validate_send_messages(power: str, message_input: Any, remaining_budget: int) -> str | None:
    """Return an error string describing what's wrong with a send_messages call, or None."""
    if not isinstance(message_input, Mapping) or not isinstance(
        message_input.get("messages"), list
    ):
        return "send_messages input must be an object with a 'messages' array."
    messages = message_input["messages"]
    if not messages:
        return "send_messages 'messages' array must not be empty."
    if len(messages) > remaining_budget:
        return (
            f"You sent {len(messages)} message(s) but only {remaining_budget} remain this "
            "round. Resubmit send_messages with fewer messages."
        )
    for index, message in enumerate(messages):
        if not isinstance(message, Mapping):
            return f"messages[{index}] must be an object with 'to' and 'body'."
        message_map = dict[str, Any](message)
        recipient_value = message_map.get("to")
        recipient = _RECIPIENT_ALIASES.get(str(recipient_value), recipient_value)
        body = message_map.get("body")
        if recipient not in POWERS | {"PUBLIC"} or recipient == power:
            return f"messages[{index}] has an invalid recipient: {recipient_value!r}."
        if not isinstance(body, str) or not body.strip():
            return f"messages[{index}] must have a non-empty 'body'."
        # Normalize the alias in place so the caller doesn't need to redo this resolution.
        message_map["to"] = recipient
        messages[index] = message_map
    return None


def lambda_handler(event: Mapping[str, Any], _context: Any) -> dict[str, int | bool]:
    """Legacy single-Task entry point: validate a negotiation turn and persist frames."""
    result = evaluate_negotiation_turn(
        power=event["power"],
        phase=event["phase"],
        timestamp=event["timestamp"],
        tool_calls=event["toolCalls"],
        max_messages=event["maxMessages"],
    )
    if not result.all_valid:
        errors = "; ".join(r.text for r in result.tool_results if r.status == "error")
        raise ValueError(errors)
    write_frames(event["gameId"], result.frames)
    written = sum(1 for frame in result.frames if frame["type"] == "MESSAGE")
    return {"written": written, "ready": result.ready}

